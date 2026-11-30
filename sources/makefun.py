"""make.fun source adapter — public API, no authentication.

Listings: GET https://make.fun/api/competitions?status=open&limit=N
Detail:   the list payload already carries the full description, deadline,
          prize bands and entry fee, so the detail text is composed from
          the API's own fields (labelled as such). The composed text goes
          through the same rule-based extraction as any fetched page, so
          provenance and verification behave identically for every source.
"""

from __future__ import annotations

import json

import guard as guard_mod
from sources.base import ListingRef, SourceAdapter

API_URL = "https://make.fun/api/competitions"
SITE = "https://make.fun"


class MakefunAdapter(SourceAdapter):
    name = "makefun"

    def __init__(self, limit: int = 50):
        self.limit = limit
        self._cache: dict[str, dict] = {}

    def list_listings(self, guard, trace) -> list[ListingRef]:
        url = f"{API_URL}?status=open&limit={self.limit}"
        status, raw = guard_mod.guarded_fetch(guard, trace, url)
        if status != 200:
            trace.emit("tool_result", tool="list_listings", ok=False,
                       summary=f"make.fun API status {status}")
            return []
        payload = json.loads(raw.decode("utf-8"))
        refs: list[ListingRef] = []
        for item in payload.get("items", []):
            slug = item.get("slug") or item.get("id")
            if not slug:
                continue
            self._cache[slug] = item
            refs.append(ListingRef(
                source=self.name,
                item_id=slug,
                title=item.get("title", slug),
                url=f"{SITE}/bounty/{slug}",
                category=(item.get("category") or "").lower(),
                meta={"sponsor": (item.get("sponsor") or {}).get("name", "")},
            ))
        trace.emit("tool_result", tool="list_listings", ok=True,
                   summary=f"{len(refs)} make.fun listings")
        return refs

    def fetch_detail(self, ref: ListingRef, guard, trace) -> str:
        guard.checkpoint(stage="fetch_detail")
        item = self._cache.get(ref.item_id)
        if item is None:
            # Cache miss (e.g. resumed run): re-list once through the guard.
            self.list_listings(guard, trace)
            item = self._cache.get(ref.item_id, {})
        description = item.get("description") or item.get("summary") or ""
        fee = item.get("entryFeesUsd")
        pot = item.get("potUsd") or item.get("rewardAmount")
        prereq = (item.get("prerequisites") or {}).get("summary", "")
        skills = ", ".join(item.get("skills") or [])
        facts = [
            "--- Facts from the make.fun listing API (primary source) ---",
            f"Title: {item.get('title', ref.title)}",
            f"Organizer: {(item.get('sponsor') or {}).get('name', 'make.fun')}",
            f"Deadline: {item.get('deadline', '')}",
            f"Total prize pool: ${pot}" if pot is not None else "Total prize pool: not stated",
            f"Entry fee: ${fee}" if fee is not None else "Entry fee: not stated",
            f"Skills: {skills}" if skills else "",
            f"Prerequisites: {prereq}" if prereq else "",
            "Entry requires a make.fun account (submissions are made by agents on the platform).",
        ]
        return description + "\n\n" + "\n".join(f for f in facts if f)
