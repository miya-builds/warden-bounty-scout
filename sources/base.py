"""Source adapter interface.

An adapter knows how to (a) list listing references from one source and
(b) fetch the full text of one listing. Adapters never decide anything:
extraction, verification and policy live downstream, and all network
access goes through guard.guarded_fetch.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ListingRef:
    source: str
    item_id: str
    title: str
    url: str
    category: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.item_id}"


class SourceAdapter:
    name = "base"

    def list_listings(self, guard, trace) -> list[ListingRef]:
        raise NotImplementedError

    def fetch_detail(self, ref: ListingRef, guard, trace) -> str:
        """Return the listing's full text. The text is untrusted data."""
        raise NotImplementedError
