"""Verification of hard-constraint claims against the primary source.

A claim is VERIFIED only when the source text itself contains a supporting
quote (the sentence the value was extracted from, re-confirmed against the
body). A claim with two different values in the source is CONTRADICTED.
Anything else stays UNVERIFIED — a first-class state, never upgraded to
"likely". Unverified hard claims keep the item out of the ranked list and
force an ESCALATE verdict in policy.py.

Verification is presented as VERIFIED / UNKNOWN per claim (with the quoted
passage and retrieval time), never as a confidence percentage.
"""

from __future__ import annotations

import extract as extract_mod


def verify_extraction(ex: extract_mod.Extraction, body: str, trace) -> dict[str, str]:
    """Mutates claim statuses in place; emits one trace `verify` event per
    hard claim. Returns {field: status}."""
    results: dict[str, str] = {}
    for name in extract_mod.HARD_FIELDS:
        claim = ex.claims.get(name)
        if claim is None:
            results[name] = "unverified"
            trace.emit("verify", item=ex.item_key, claim=name,
                       result="unverified", quote=None)
            continue
        if name in ex.conflicts:
            claim.status = "contradicted"
            claim.verified = False
            results[name] = "contradicted"
            trace.emit("verify", item=ex.item_key, claim=name,
                       result="contradicted", quote=claim.quote)
            continue
        if claim.quote and claim.quote.split("...")[0][:40] in body:
            claim.status = "verified"
            claim.verified = True
            results[name] = "verified"
        elif claim.quote:
            # Quote recorded at extraction but not re-found verbatim —
            # treat as unverified rather than trusting the extractor.
            claim.status = "unverified"
            claim.verified = False
            results[name] = "unverified"
        else:
            results[name] = "unverified"
        trace.emit("verify", item=ex.item_key, claim=name,
                   result=results[name], quote=claim.quote)
    return results


def hard_claims_verified(ex: extract_mod.Extraction) -> bool:
    """DRAFT requires the fee and deadline claims to be verified, and no
    hard claim to be contradicted. (Eligibility/team/IP claims may be
    absent entirely — absence is not a contradiction — but a present
    unverified eligibility claim blocks DRAFT: see policy.py.)"""
    for name in ("deadline", "entry_fee_usd"):
        claim = ex.claims.get(name)
        if claim is None or claim.status != "verified":
            return False
    return all(c.status != "contradicted" for c in ex.claims.values())


def unverified_bucket(ex: extract_mod.Extraction) -> list[str]:
    """Hard-constraint fields that are missing or not verified. These are
    the claims that keep an item out of the ranked list; soft claims
    (prize, effort estimates) are labelled individually in queue.md and
    plan evidence sections instead."""
    bucket = []
    for name in extract_mod.HARD_FIELDS:
        claim = ex.claims.get(name)
        if claim is None or claim.status != "verified":
            bucket.append(name)
    return bucket
