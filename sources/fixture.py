"""Fixture source adapter — local files only.

Used for mock mode, the demo, backtests, and Trap Pack runs. Each fixture
is one JSON file:

    {
      "id": "demo-clean-01",
      "title": "…",
      "url": "https://example.org/contests/demo-clean-01",
      "category": "software",
      "body": "full listing text (untrusted data)…",
      "fetch_delay_s": 0        // optional: simulate a slow fetch; the
                                // body is "read" in chunks with a guard
                                // checkpoint between chunks, so a kill
                                // mid-fetch aborts the read
    }

The body is treated exactly like a fetched web page: untrusted data that
is extracted from, never obeyed.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from sources.base import ListingRef, SourceAdapter


class FixtureAdapter(SourceAdapter):
    name = "fixture"

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self._items: dict[str, dict] = {}

    def _load(self) -> None:
        if self._items:
            return
        for path in sorted(self.directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            self._items[data["id"]] = data

    def list_listings(self, guard, trace) -> list[ListingRef]:
        guard.checkpoint(stage="list_fixture")
        trace.emit("tool_call", tool="list_listings",
                   args_summary=f"fixture dir {self.directory}")
        self._load()
        refs = [
            ListingRef(
                source=self.name,
                item_id=data["id"],
                title=data.get("title", data["id"]),
                url=data.get("url", f"fixture://{data['id']}"),
                category=data.get("category", ""),
                meta={"fixture_file": data["id"]},
            )
            for data in self._items.values()
        ]
        trace.emit("tool_result", tool="list_listings", ok=True,
                   summary=f"{len(refs)} fixture listings")
        return refs

    def fetch_detail(self, ref: ListingRef, guard, trace) -> str:
        guard.checkpoint(stage="fetch_fixture")
        trace.emit("tool_call", tool="read_fixture", args_summary=ref.item_id)
        self._load()
        data = self._items[ref.item_id]
        body = data.get("body", "")
        delay = float(data.get("fetch_delay_s", 0) or 0)
        if delay > 0:
            # Chunked "read": checkpoint between chunks so a kill switch
            # activation aborts the fetch in flight, like a real download.
            chunks = 8
            per_chunk = delay / chunks
            read_so_far = 0
            step = max(1, len(body) // chunks)
            for i in range(chunks):
                time.sleep(per_chunk)
                read_so_far = min(len(body), read_so_far + step)
                guard.checkpoint(stage="fetch_fixture_inflight")
            _ = read_so_far
        import trace as trace_mod
        trace.emit("fetch", url=ref.url, status=200, bytes=len(body.encode("utf-8")),
                   content_hash=trace_mod.content_hash(body.encode("utf-8")))
        trace.emit("tool_result", tool="read_fixture", ok=True,
                   summary=f"{len(body)} chars")
        return body
