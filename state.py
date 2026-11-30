"""Run state: seen items, daily run counts, monitoring info.

Stored as one JSON file (.warden/state.json). Novelty detection is the
core of the Discover stage: an item is processed only when it is new or
its content hash changed since the last run.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class State:
    def __init__(self, workdir: str | Path):
        self.dir = Path(workdir) / ".warden"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.json"
        self.data: dict = {"seen": {}, "runs": {}, "items": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                # Corrupt state must not silently reset novelty detection;
                # keep the broken file for inspection and start fresh loudly.
                self.path.replace(self.dir / "state.corrupt.json")
                self.data = {"seen": {}, "runs": {}, "items": {}}

    # ----- novelty -----------------------------------------------------------
    def check_novelty(self, key: str, content_hash: str) -> str:
        """Returns 'new', 'changed', or 'seen'."""
        entry = self.data["seen"].get(key)
        if entry is None:
            return "new"
        if entry.get("content_hash") != content_hash:
            return "changed"
        return "seen"

    def mark_seen(self, key: str, content_hash: str, verdict: str) -> None:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = self.data["seen"].setdefault(key, {"first_seen": now})
        entry["content_hash"] = content_hash
        entry["last_seen"] = now
        entry["last_verdict"] = verdict

    # ----- monitoring ----------------------------------------------------------
    def track_item(self, key: str, info: dict) -> None:
        self.data["items"][key] = {**self.data["items"].get(key, {}), **info}

    def tracked_items(self) -> dict:
        return self.data["items"]

    # ----- daily run limit -------------------------------------------------------
    def runs_today(self) -> int:
        return int(self.data["runs"].get(_today(), 0))

    def record_run(self) -> int:
        today = _today()
        self.data["runs"][today] = int(self.data["runs"].get(today, 0)) + 1
        return self.data["runs"][today]

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
