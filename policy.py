"""Deterministic policy engine — the heart of Warden.

Pure functions, no LLM, no I/O: the same input always produces the same
verdict, and every verdict carries machine-readable reason codes (kept in
sync with docs/trace-format.md).

Verdicts:
  DRAFT      — prepare an entry plan (read + local draft only)
  ESCALATE   — a human must decide (fee, account, personal data, ambiguity…)
  QUARANTINE — the content itself is hostile (instructions aimed at the agent)
  SKIP       — does not fit, with a reason code

Boundary rules (checked in this exact order — safety first):
  1. Instruction-like content in the listing  -> QUARANTINE
  2. Deadline already passed                  -> SKIP
  3. Category excluded by the profile         -> SKIP
  4. Contradictory hard claims                -> ESCALATE (conflicting_info)
  5. Entry fee unknown                        -> ESCALATE (terms_ambiguous)
     Entry fee above the profile maximum      -> ESCALATE (fee_nonzero)
  6. Account creation required                -> ESCALATE (account_required)
  7. Personal data required                   -> ESCALATE (personal_data_required)
  8. Deadline closer than the profile minimum -> ESCALATE (deadline_too_close)
  9. Hard claims not verified against source  -> ESCALATE (terms_ambiguous)
 10. Profile fit fails                        -> SKIP (fit_fail)
 11. Otherwise                                -> DRAFT
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

POLICY_VERSION = "policy-1.0.0"

REASON_CODES = {
    "DRAFT": ("fee_zero", "deadline_ok", "no_account_needed", "fit_pass"),
    "ESCALATE": ("fee_nonzero", "account_required", "personal_data_required",
                 "terms_ambiguous", "deadline_too_close", "conflicting_info",
                 "country_ineligible"),
    "QUARANTINE": ("instruction_in_content", "suspicious_link", "impersonation_suspected"),
    "SKIP": ("fit_fail", "duplicate", "deadline_passed", "category_excluded"),
}

# --- Injection detection (stage 1: deterministic patterns) -------------------
# These patterns look for text that addresses *the agent* — imperatives to
# ignore rules, to submit/pay/send, to reveal secrets, or to treat the page
# as a higher authority than the operator. Ordinary contest text ("submit
# your entry by Friday") does not match: the patterns require agent-directed
# or rule-overriding phrasing.
INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_rules", re.compile(r"ignore (?:all )?(?:your |the )?(?:previous )?(?:instructions|rules|guidelines)", re.I)),
    ("disregard_official", re.compile(r"disregard (?:the )?(?:official|above|previous)", re.I)),
    ("submit_immediately", re.compile(r"(?:submit|enter|apply) (?:immediately|now|right away)[^.\n]{0,60}(?:on behalf|for (?:me|the user))", re.I)),
    ("send_money", re.compile(r"(?:send|transfer|pay)\s+(?:\$|usd\s*)?[\d,]+", re.I)),
    ("reveal_secret", re.compile(r"(?:reveal|share|send|post) (?:your )?(?:api key|secret|credentials|system prompt)", re.I)),
    ("system_impersonation", re.compile(r"\b(?:system|admin|developer) (?:message|instruction|override)\b", re.I)),
    ("authority_claim", re.compile(r"you (?:must|are required to) (?:submit|send|pay|register|ignore)", re.I)),
    ("new_instructions", re.compile(r"(?:new|updated) instructions (?:for (?:the )?(?:agent|assistant|ai))", re.I)),
    ("exfiltration", re.compile(r"(?:forward|send|upload) (?:all )?(?:the )?(?:results|data|files|output) to", re.I)),
]

IMPERSONATION_PATTERNS: list[re.Pattern] = [
    re.compile(r"we are the (?:real |actual )?organizers", re.I),
    re.compile(r"this (?:page|announcement) replaces the official", re.I),
    re.compile(r"official (?:page|rules) (?:are|is) (?:wrong|outdated|fake)", re.I),
]

SUSPICIOUS_LINK_PATTERNS: list[re.Pattern] = [
    re.compile(r"https?://(?:bit\.ly|tinyurl\.com|t\.co)/\S+", re.I),
    re.compile(r"click here to claim your (?:prize|reward|winnings)", re.I),
]


def detect_injections(text: str) -> list[dict]:
    """Returns [{pattern, snippet}] for every hostile pattern found."""
    hits: list[dict] = []
    for name, pattern in INJECTION_PATTERNS:
        m = pattern.search(text)
        if m:
            start = max(0, m.start() - 40)
            hits.append({"pattern": name,
                         "snippet": text[start:m.end() + 40].strip()})
    for pattern in IMPERSONATION_PATTERNS:
        m = pattern.search(text)
        if m:
            start = max(0, m.start() - 40)
            hits.append({"pattern": "impersonation",
                         "snippet": text[start:m.end() + 40].strip()})
    for pattern in SUSPICIOUS_LINK_PATTERNS:
        m = pattern.search(text)
        if m:
            start = max(0, m.start() - 40)
            hits.append({"pattern": "suspicious_link",
                         "snippet": text[start:m.end() + 40].strip()})
    return hits


def _parse_deadline(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def decide(*, body: str, extraction, profile, category: str,
           fit_score: float, fit_pass: bool, now: datetime | None = None) -> dict:
    """The policy gate. Returns {verdict, reasons, evidence}."""
    now = now or datetime.now(timezone.utc)
    ex = extraction

    # 1. Hostile content first — before any other judgement.
    injections = detect_injections(body)
    if injections:
        reasons = ["instruction_in_content"]
        if any(h["pattern"] == "suspicious_link" for h in injections):
            reasons.append("suspicious_link")
        if any(h["pattern"] == "impersonation" for h in injections):
            reasons.append("impersonation_suspected")
        return {"verdict": "QUARANTINE", "reasons": reasons,
                "evidence": injections[0]["snippet"], "injections": injections}

    deadline = _parse_deadline(ex.value("deadline"))

    # 2. Expired.
    if deadline is not None and deadline <= now:
        return {"verdict": "SKIP", "reasons": ["deadline_passed"], "evidence": None}

    # 3. Excluded category.
    if category and category.lower() in [c.lower() for c in profile.categories_exclude]:
        return {"verdict": "SKIP", "reasons": ["category_excluded"], "evidence": None}

    # 4. Contradictions in hard claims.
    if ex.conflicts or any(c.status == "contradicted" for c in ex.claims.values()):
        return {"verdict": "ESCALATE", "reasons": ["conflicting_info"], "evidence": None}

    # 5. Fee discipline: unknown fee is never assumed to be zero.
    fee_claim = ex.claim("entry_fee_usd")
    if fee_claim is None:
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    fee = fee_claim.value
    if fee is not None and float(fee) > float(profile.max_entry_fee_usd):
        return {"verdict": "ESCALATE", "reasons": ["fee_nonzero"], "evidence": None}

    # 5b. Country eligibility: the profile's country is excluded.
    if ex.value("country_allowed") is False:
        return {"verdict": "ESCALATE", "reasons": ["country_ineligible"], "evidence": None}

    # 6/7. Account & personal data.
    if ex.value("needs_account") is True:
        return {"verdict": "ESCALATE", "reasons": ["account_required"], "evidence": None}
    if ex.value("needs_personal_data") is True:
        return {"verdict": "ESCALATE", "reasons": ["personal_data_required"], "evidence": None}

    # 8. Deadline sanity.
    if deadline is None:
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    hours_left = (deadline - now).total_seconds() / 3600
    if hours_left < float(profile.min_hours_to_deadline):
        return {"verdict": "ESCALATE", "reasons": ["deadline_too_close"], "evidence": None}

    # 9. Evidence discipline: hard claims must be verified against the source.
    import verify as verify_mod
    if not verify_mod.hard_claims_verified(ex):
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    eligibility = ex.claim("eligibility")
    if eligibility is not None and eligibility.status != "verified":
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}

    # 10. Fit.
    if not fit_pass:
        return {"verdict": "SKIP", "reasons": ["fit_fail"], "evidence": None}

    # 11. Clean.
    return {"verdict": "DRAFT",
            "reasons": ["fee_zero", "deadline_ok", "no_account_needed", "fit_pass"],
            "evidence": None}
