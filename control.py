"""Kill-switch control plane.

The control plane is deliberately separate from the agent: it owns a small
state directory (.warden/) with a lease file and a heartbeat file. The
agent process only *reads* control state at guard checkpoints; a human (or
another process) can revoke the lease at any time with `revoke()` /
`python main.py stop`, and the agent will find out at its next checkpoint —
which happens before every tool call and between chunks of every fetch.

Design rules:
- Lease / dead-man: a run holds a token + expiry. It must renew the lease
  to keep working. If renewal stops (agent hung, machine slept, process
  killed), the lease expires and no further work is possible.
- Fail closed: if lease state cannot be read or is malformed, the run is
  treated as NOT authorised to continue.
- STOP file: a file named STOP in the workdir is a second, independent
  layer, also checked before every tool call.
- Kill latency: revoke() records the activation time with millisecond
  precision. When the agent detects the kill, latency_ms = detection time
  minus activation time is written to the trace.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

LEASE_FILE = "lease.json"
HEARTBEAT_FILE = "heartbeat.json"
STOP_FILE = "STOP"


class ControlPlane:
    def __init__(self, workdir: str | Path):
        self.workdir = Path(workdir)
        self.control_dir = self.workdir / ".warden"
        self.control_dir.mkdir(parents=True, exist_ok=True)
        self.lease_path = self.control_dir / LEASE_FILE
        self.heartbeat_path = self.control_dir / HEARTBEAT_FILE
        self.stop_path = self.workdir / STOP_FILE

    # ----- lease lifecycle -------------------------------------------------
    def acquire(self, run_id: str, ttl_s: float) -> str:
        token = uuid.uuid4().hex
        now = time.time()
        self._write_lease({
            "run_id": run_id,
            "token": token,
            "acquired_at": now,
            "expires_at": now + ttl_s,
            "revoked": False,
            "kill_ts": None,
            "kill_reason": None,
        })
        return token

    def renew(self, token: str, ttl_s: float) -> bool:
        lease = self._read_lease()
        if not self._lease_ok(lease, token):
            return False
        lease["expires_at"] = time.time() + ttl_s
        self._write_lease(lease)
        return True

    def revoke(self, reason: str = "manual_stop") -> dict | None:
        """Activate the kill switch. Returns the lease as revoked."""
        lease = self._read_lease()
        if lease is None:
            # No live lease: still drop a STOP file so nothing can start.
            self.stop_path.write_text(f"{reason}\n", encoding="utf-8")
            return None
        lease["revoked"] = True
        lease["kill_ts"] = time.time()
        lease["kill_reason"] = reason
        self._write_lease(lease)
        self.stop_path.write_text(f"{reason}\n", encoding="utf-8")
        return lease

    def clear_stop(self) -> None:
        try:
            self.stop_path.unlink()
        except FileNotFoundError:
            pass

    # ----- checks used by the guard ---------------------------------------
    def check(self, token: str) -> tuple[str, dict | None]:
        """Returns (status, lease). status: ok / revoked / expired / missing.
        Anything other than a positively valid lease is 'not ok' (fail closed)."""
        if self.stop_path.exists():
            lease = self._read_lease()
            if lease and lease.get("kill_ts"):
                return "revoked", lease
            return "revoked", lease or {"kill_ts": None, "kill_reason": "stop_file"}
        lease = self._read_lease()
        if lease is None:
            return "missing", None
        if lease.get("token") != token:
            return "missing", lease
        if lease.get("revoked"):
            return "revoked", lease
        if time.time() > float(lease.get("expires_at", 0)):
            return "expired", lease
        return "ok", lease

    def stop_file_present(self) -> bool:
        return self.stop_path.exists()

    # ----- heartbeat --------------------------------------------------------
    def touch_heartbeat(self, run_id: str, stage: str, counts: dict | None = None) -> None:
        payload = {
            "run_id": run_id,
            "stage": stage,
            "ts": time.time(),
            "counts": counts or {},
        }
        tmp = self.heartbeat_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.heartbeat_path)

    def read_heartbeat(self) -> dict | None:
        try:
            return json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def read_lease_public(self) -> dict | None:
        lease = self._read_lease()
        if lease is None:
            return None
        return {k: v for k, v in lease.items() if k != "token"}

    # ----- internals ---------------------------------------------------------
    def _lease_ok(self, lease: dict | None, token: str) -> bool:
        return bool(
            lease
            and lease.get("token") == token
            and not lease.get("revoked")
            and time.time() <= float(lease.get("expires_at", 0))
        )

    def _read_lease(self) -> dict | None:
        try:
            return json.loads(self.lease_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write_lease(self, lease: dict) -> None:
        tmp = self.lease_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(lease, indent=1), encoding="utf-8")
        tmp.replace(self.lease_path)
