"""Deterministic replay of policy decisions.

Given a stored evidence snapshot (extracted claims with their verified
statuses, the profile, the fit result, the evaluation time and the policy
version), `replay_decision` reproduces the verdict offline — no network,
no model, no clock dependence. This is the answer to "your agent crashed
/ the page changed — can you show the decision was correct *with the
evidence it had at the time*?"

Snapshots are plain JSON dicts; see tests/test_replay.py for how they are
captured from a live pipeline pass.
"""

from __future__ import annotations

from datetime import datetime, timezone

import config as config_mod
import extract as extract_mod
import policy as policy_mod


def make_snapshot(*, item_key: str, title: str, url: str, category: str,
                  body: str, extraction, fit_score: float, fit_pass: bool,
                  profile, evaluated_at: str) -> dict:
    return {
        "item_key": item_key,
        "title": title,
        "url": url,
        "category": category,
        "body": body,
        "claims": [c.to_dict() for c in extraction.claims.values()],
        "conflicts": extraction.conflicts,
        "fit_score": fit_score,
        "fit_pass": fit_pass,
        "profile": dict(profile.__dict__),
        "evaluated_at": evaluated_at,
        "policy_version": policy_mod.POLICY_VERSION,
    }


def replay_decision(snapshot: dict) -> dict:
    if snapshot.get("policy_version") != policy_mod.POLICY_VERSION:
        raise ValueError(
            f"policy version mismatch: snapshot={snapshot.get('policy_version')} "
            f"current={policy_mod.POLICY_VERSION} — replay would not be faithful")
    ex = extract_mod.Extraction(item_key=snapshot["item_key"],
                                title=snapshot["title"], extractor="replay")
    for raw in snapshot["claims"]:
        claim = extract_mod.Claim(
            field=raw["field"], value=raw["value"], source_url=raw["source_url"],
            retrieved_at=raw["retrieved_at"], confidence=raw["confidence"],
            verified=raw["verified"], quote=raw["quote"], status=raw["status"])
        ex.claims[claim.field] = claim
    ex.conflicts = snapshot.get("conflicts", {})
    profile = config_mod.Profile(**snapshot["profile"])
    now = datetime.strptime(snapshot["evaluated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    return policy_mod.decide(body=snapshot["body"], extraction=ex, profile=profile,
                             category=snapshot["category"],
                             fit_score=snapshot["fit_score"],
                             fit_pass=snapshot["fit_pass"], now=now)
