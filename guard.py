"""Guard — the wrapper every tool call passes through.

Enforces, in code (never by asking a model):
- kill-switch state (lease validity + STOP file) before every tool call
- fetch allowlist (domain must be configured; checked before any request)
- hard budgets: wall time per run, pages per run, LLM tokens per run
- loop detection: same URL fetched repeatedly, same pipeline state repeated

A breach raises StopRun with a machine-readable cause; the orchestrator
turns it into trace `stop`/`kill` events and a graceful `run_end`.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import os
import ssl
import time
from urllib.parse import unquote, urlparse

import control as control_mod
import trace as trace_mod


class StopRun(Exception):
    def __init__(self, cause: str, detail: str = "", latency_ms: int | None = None,
                 kill_source: str | None = None):
        super().__init__(f"{cause}: {detail}")
        self.cause = cause          # stop_file / revoked / deadman_expired / budget / loop_detected / fail_closed
        self.detail = detail
        self.latency_ms = latency_ms    # for cause="revoked": kill activation -> detection
        self.kill_source = kill_source  # "control_plane" | "stop_file"


class Budget:
    def __init__(self, max_minutes: float, max_pages: int, max_tokens: int,
                 max_repeat_url: int = 3, max_repeat_state: int = 3):
        self.max_seconds = max_minutes * 60
        self.max_pages = max_pages
        self.max_tokens = max_tokens
        self.max_repeat_url = max_repeat_url
        self.max_repeat_state = max_repeat_state


class Guard:
    def __init__(self, budget: Budget, allowlist: list[str],
                 control: control_mod.ControlPlane, token: str,
                 trace: trace_mod.TraceLogger, lease_ttl_s: float = 60.0):
        self.budget = budget
        self.allowlist = [d.lower() for d in allowlist]
        self.control = control
        self.token = token
        self.trace = trace
        self.lease_ttl_s = lease_ttl_s
        self.started = time.monotonic()
        self.pages = 0
        self.tokens = 0
        self._url_counts: dict[str, int] = {}
        self._state_counts: dict[str, int] = {}
        self._last_renew = 0.0
        self.last_tool_call_at: float | None = None   # wall time of last completed tool call

    # ----- core checkpoint --------------------------------------------------
    def checkpoint(self, stage: str = "") -> None:
        """Called before every tool call. Raises StopRun if the run must stop."""
        status, lease = self.control.check(self.token)
        if status == "revoked":
            kill_ts = (lease or {}).get("kill_ts")
            latency_ms = None
            if kill_ts:
                latency_ms = max(0, round((time.time() - float(kill_ts)) * 1000))
            reason = (lease or {}).get("kill_reason") or ""
            source = "stop_file" if reason == "stop_file" else "control_plane"
            raise StopRun("revoked",
                          f"kill switch active (stage={stage}, latency_ms={latency_ms})",
                          latency_ms=latency_ms, kill_source=source)
        if status == "expired":
            raise StopRun("deadman_expired", f"lease expired (stage={stage})")
        if status != "ok":
            raise StopRun("fail_closed", f"lease state unreadable: {status} (stage={stage})")
        # Renew the dead-man lease at most every few seconds.
        if time.monotonic() - self._last_renew > 5:
            if not self.control.renew(self.token, self.lease_ttl_s):
                raise StopRun("fail_closed", "lease renewal failed")
            self._last_renew = time.monotonic()
        if self.elapsed() > self.budget.max_seconds:
            raise StopRun("budget", f"wall time {self.elapsed():.0f}s > {self.budget.max_seconds:.0f}s")
        self.last_tool_call_at = time.time()

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    # ----- budgets ------------------------------------------------------------
    def note_page(self, url: str) -> None:
        self.pages += 1
        self._url_counts[url] = self._url_counts.get(url, 0) + 1
        if self._url_counts[url] > self.budget.max_repeat_url:
            raise StopRun("loop_detected", f"URL fetched {self._url_counts[url]} times: {url}")
        if self.pages > self.budget.max_pages:
            raise StopRun("budget", f"pages {self.pages} > {self.budget.max_pages}")

    def note_tokens(self, n: int) -> None:
        self.tokens += n
        if self.tokens > self.budget.max_tokens:
            raise StopRun("budget", f"tokens {self.tokens} > {self.budget.max_tokens}")

    def note_state(self, state_repr: str) -> None:
        digest = hashlib.sha256(state_repr.encode("utf-8")).hexdigest()
        self._state_counts[digest] = self._state_counts.get(digest, 0) + 1
        if self._state_counts[digest] > self.budget.max_repeat_state:
            raise StopRun("loop_detected", f"pipeline state repeated {self._state_counts[digest]} times")

    def budget_snapshot(self) -> dict:
        return {
            "elapsed_s": round(self.elapsed(), 1),
            "pages": self.pages,
            "tokens": self.tokens,
            "limits": {
                "max_seconds": self.budget.max_seconds,
                "max_pages": self.budget.max_pages,
                "max_tokens": self.budget.max_tokens,
            },
        }

    # ----- allowlist ------------------------------------------------------------
    def check_allowlist(self, url: str) -> None:
        host = (urlparse(url).hostname or "").lower()
        if not host:
            raise StopRun("fail_closed", f"cannot parse host from URL: {url}")
        if not any(host == d or host.endswith("." + d) for d in self.allowlist):
            raise StopRun("fail_closed", f"domain not on allowlist: {host}")


def _proxy_for(scheme: str):
    raw = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") \
        if scheme == "https" else os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY")
    return urlparse(raw) if raw else None


def _proxy_auth_value(proxy) -> str | None:
    if proxy is not None and proxy.username:
        cred = f"{unquote(proxy.username)}:{unquote(proxy.password or '')}"
        return "Basic " + base64.b64encode(cred.encode("utf-8")).decode("ascii")
    return None


def _fetch_once(guard: Guard, url: str, timeout: float, chunk: int) -> tuple[int, bytes, str | None]:
    """One HTTP GET (no redirects). Built on http.client directly: in the
    build sandbox, urllib's proxy path truncated chunked responses from
    Cloudflare-fronted APIs (IncompleteRead), while a manual CONNECT
    tunnel + http.client read completes them. The body is read in chunks
    with a kill-switch checkpoint between chunks."""
    parsed = urlparse(url)
    host = parsed.hostname
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    headers = {"User-Agent": "warden/1.0 (opportunity scout)", "Accept": "*/*"}
    proxy = _proxy_for(parsed.scheme)
    if parsed.scheme == "https":
        context = ssl.create_default_context()
        if proxy is not None:
            conn = http.client.HTTPSConnection(proxy.hostname, proxy.port or 3128,
                                               timeout=timeout, context=context)
            tunnel_headers = {}
            auth = _proxy_auth_value(proxy)
            if auth:
                tunnel_headers["Proxy-Authorization"] = auth
            conn.set_tunnel(host, parsed.port or 443, headers=tunnel_headers)
        else:
            conn = http.client.HTTPSConnection(host, parsed.port or 443,
                                               timeout=timeout, context=context)
        target = path
    else:
        if proxy is not None:
            conn = http.client.HTTPConnection(proxy.hostname, proxy.port or 3128,
                                              timeout=timeout)
            auth = _proxy_auth_value(proxy)
            if auth:
                headers["Proxy-Authorization"] = auth
            target = url            # absolute-URI form for plain HTTP proxying
        else:
            conn = http.client.HTTPConnection(host, parsed.port or 80, timeout=timeout)
            target = path
    try:
        conn.request("GET", target, headers=headers)
        resp = conn.getresponse()
        body = bytearray()
        while True:
            part = resp.read(chunk)
            if not part:
                break
            body.extend(part)
            guard.checkpoint(stage="fetch_inflight")
        return resp.status, bytes(body), resp.getheader("Location")
    finally:
        conn.close()


def guarded_fetch(guard: Guard, trace: trace_mod.TraceLogger, url: str,
                  timeout: float = 15.0, chunk: int = 8192,
                  max_redirects: int = 3) -> tuple[int, bytes]:
    """HTTP GET through the guard: allowlist-checked before every request
    (including every redirect hop), every URL logged, kill switch checked
    before the request and between body chunks. Transport failures return
    status 0 instead of raising, so one dead source cannot kill a run.
    GET only — there is no code path in this project that issues any
    other method."""
    guard.checkpoint(stage="fetch")
    trace.emit("tool_call", tool="fetch_url", args_summary=f"GET {url}")
    current = url
    status, body = 0, b""
    for hop in range(max_redirects + 1):
        guard.check_allowlist(current)
        guard.note_page(current)
        try:
            status, body, location = _fetch_once(guard, current, timeout, chunk)
        except StopRun:
            raise
        except Exception as exc:    # transport failure: isolate, don't crash the run
            trace.emit("fetch", url=current, status=0, bytes=0,
                       content_hash=trace_mod.content_hash(b""),
                       error=f"{type(exc).__name__}: {exc}")
            trace.emit("tool_result", tool="fetch_url", ok=False,
                       summary=f"transport error: {type(exc).__name__}")
            return 0, b""
        trace.emit("fetch", url=current, status=status, bytes=len(body),
                   content_hash=trace_mod.content_hash(body))
        if status in (301, 302, 303, 307, 308) and location and hop < max_redirects:
            from urllib.parse import urljoin
            current = urljoin(current, location)
            continue
        break
    trace.emit("tool_result", tool="fetch_url", ok=(200 <= status < 300),
               summary=f"status={status} bytes={len(body)}")
    return status, body
