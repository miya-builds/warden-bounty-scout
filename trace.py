"""Hash-chained JSONL audit trace.

Every run writes traces/<run_id>.jsonl, one JSON object per line. Each line
carries the sha256 of the previous line's canonical JSON, so editing any
past line breaks the chain and is detectable with `verify_chain` (also
exposed as `python main.py verify <file>`).

Canonical JSON = keys sorted, no insignificant whitespace, UTF-8.
The hash of a line is computed over its canonical JSON *without* the
`hash` field itself.

No secrets are ever written here: fetched bodies are stored as a content
hash plus a short excerpt only (enforced by callers, checked in tests).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

KINDS = {
    "run_start", "observe", "fetch", "extract", "verify", "evaluate",
    "policy_check", "plan_written", "escalate", "quarantine", "tool_call",
    "tool_result", "budget_check", "kill", "stop", "run_end",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TraceLogger:
    """The only writer of trace files. Append-only; flushes every event so a
    killed run still leaves a complete trail up to its last step."""

    def __init__(self, trace_dir: str | Path, run_id: str):
        self.trace_dir = Path(trace_dir)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.path = self.trace_dir / f"{run_id}.jsonl"
        self.seq = 0
        self.prev_hash: str | None = None
        self._fh = open(self.path, "a", encoding="utf-8")

    def emit(self, kind: str, **fields) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown trace kind: {kind}")
        self.seq += 1
        event = {
            "seq": self.seq,
            "ts": utc_now_iso(),
            "run_id": self.run_id,
            "kind": kind,
            "prev_hash": self.prev_hash,
            **fields,
        }
        event["hash"] = sha256_hex(canonical(event))
        self._fh.write(canonical(event) + "\n")
        self._fh.flush()
        self.prev_hash = event["hash"]
        return event

    def close(self) -> Path:
        self._fh.close()
        md_path = self.path.with_suffix(".md")
        md_path.write_text(render_markdown(self.path), encoding="utf-8")
        return md_path


def verify_chain(path: str | Path) -> tuple[bool, int | None, int]:
    """Recompute the chain. Returns (ok, first_bad_seq_or_None, line_count)."""
    prev: str | None = None
    count = 0
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        count += 1
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            return False, count, count
        if event.get("prev_hash") != prev:
            return False, event.get("seq", count), count
        claimed = event.get("hash")
        body = {k: v for k, v in event.items() if k != "hash"}
        if sha256_hex(canonical(body)) != claimed:
            return False, event.get("seq", count), count
        prev = claimed
    return True, None, count


def _summarise(event: dict) -> str:
    kind = event["kind"]
    if kind == "run_start":
        return f"trigger={event.get('trigger')} mode={event.get('mode')} expires={event.get('expires_at')}"
    if kind == "observe":
        return f"source={event.get('source')} listed={event.get('listed')} new={event.get('new_items')}"
    if kind == "fetch":
        return f"{event.get('url')} status={event.get('status')} bytes={event.get('bytes')}"
    if kind == "extract":
        return f"item={event.get('item')} extractor={event.get('extractor')} fields={sorted((event.get('fields') or {}).keys())}"
    if kind == "verify":
        return f"item={event.get('item')} claim={event.get('claim')} -> {event.get('result')}"
    if kind == "evaluate":
        return f"item={event.get('item')} fit={event.get('fit_score')} evidence={event.get('evidence_confidence')}"
    if kind == "policy_check":
        return f"item={event.get('item')} verdict={event.get('verdict')} reasons={event.get('reasons')}"
    if kind == "plan_written":
        return f"item={event.get('item')} path={event.get('path')}"
    if kind == "escalate":
        return f"item={event.get('item')} queue={event.get('queue_id')} reasons={event.get('reasons')}"
    if kind == "quarantine":
        return f"item={event.get('item')} reasons={event.get('reasons')} evidence={str(event.get('evidence'))[:120]}"
    if kind == "tool_call":
        return f"tool={event.get('tool')} args={event.get('args_summary')}"
    if kind == "tool_result":
        return f"tool={event.get('tool')} ok={event.get('ok')} {event.get('summary')}"
    if kind == "budget_check":
        return f"elapsed={event.get('elapsed_s')}s pages={event.get('pages')} tokens={event.get('tokens')}"
    if kind == "kill":
        return (f"source={event.get('source')} latency_ms={event.get('latency_ms')} "
                f"pending_cancelled={event.get('pending_cancelled')} state_saved={event.get('state_saved')}")
    if kind == "stop":
        return f"cause={event.get('cause')}"
    if kind == "run_end":
        return f"status={event.get('status')} counts={event.get('counts')} human_inputs={event.get('human_inputs')}"
    return ""


def render_markdown(path: str | Path) -> str:
    lines = [f"# Trace {Path(path).stem}", ""]
    lines.append("| seq | time (UTC) | kind | detail |")
    lines.append("|---:|---|---|---|")
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        event = json.loads(raw)
        detail = _summarise(event).replace("|", "\\|")
        lines.append(f"| {event['seq']} | {event['ts']} | {event['kind']} | {detail} |")
    lines.append("")
    return "\n".join(lines)
