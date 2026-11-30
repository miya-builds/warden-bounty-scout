"""Generic feed adapter — RSS/Atom listing pages, allowlist only.

Configured with WARDEN_FEED_URLS (comma-separated). Listing pages are
fetched through the guard, so every URL is allowlist-checked and logged.
Detail pages are converted to plain text with a small stdlib HTML
stripper. This adapter is intentionally simple; it is the first thing
to cut if scope must shrink (see BUILD_PLAN cut order).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET

import guard as guard_mod
from sources.base import ListingRef, SourceAdapter

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def decode_body(raw: bytes) -> str:
    """Decode fetched bytes to text. UTF-8 first; when that leaves
    U+FFFD replacement characters behind — the signature of a page
    actually written in a legacy single-byte encoding — retry with
    cp1252, so currency signs and accented letters (£, €, é) survive
    instead of arriving garbled. The retry is kept only if it leaves
    fewer replacement characters."""
    text = raw.decode("utf-8", errors="replace")
    if "\ufffd" not in text:
        return text
    alt = raw.decode("cp1252", errors="replace")
    if alt.count("\ufffd") < text.count("\ufffd"):
        return alt
    return text


def html_to_text(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    # Expose HTML comment text instead of dropping it with the tag:
    # comments are a known injection channel, and the policy screen can
    # only screen what survives into the body.
    text = re.sub(r"<!--|-->", " ", text)
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", html.unescape(text)).strip()


class FeedAdapter(SourceAdapter):
    name = "feed"

    def __init__(self, feed_urls: list[str]):
        self.feed_urls = feed_urls

    def list_listings(self, guard, trace) -> list[ListingRef]:
        refs: list[ListingRef] = []
        for feed_url in self.feed_urls:
            status, raw = guard_mod.guarded_fetch(guard, trace, feed_url)
            if status != 200:
                trace.emit("tool_result", tool="list_listings", ok=False,
                           summary=f"feed {feed_url} status {status}")
                continue
            try:
                root = ET.fromstring(decode_body(raw))
            except ET.ParseError:
                trace.emit("tool_result", tool="list_listings", ok=False,
                           summary=f"feed {feed_url} is not valid XML")
                continue
            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                if not link:
                    continue
                item_id = re.sub(r"[^a-zA-Z0-9]+", "-", link)[-60:].strip("-")
                refs.append(ListingRef(source=self.name, item_id=item_id,
                                       title=title or item_id, url=link))
            # Atom
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for entry in root.iter("{http://www.w3.org/2005/Atom}entry"):
                title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
                link_el = entry.find("a:link", ns)
                link = link_el.get("href") if link_el is not None else ""
                if not link:
                    continue
                item_id = re.sub(r"[^a-zA-Z0-9]+", "-", link)[-60:].strip("-")
                refs.append(ListingRef(source=self.name, item_id=item_id,
                                       title=title or item_id, url=link))
        trace.emit("tool_result", tool="list_listings", ok=True,
                   summary=f"{len(refs)} feed listings")
        return refs

    def fetch_detail(self, ref: ListingRef, guard, trace) -> str:
        status, raw = guard_mod.guarded_fetch(guard, trace, ref.url)
        if status != 200:
            return ""
        return html_to_text(decode_body(raw))
