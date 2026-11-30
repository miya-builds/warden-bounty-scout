"""Profile fit + evidence confidence — two separate axes, never merged.

- fit_score: how well the opportunity matches the profile (skills,
  category, effort budget). Decides fit_pass at FIT_THRESHOLD.
- evidence_confidence: how much of what we extracted is backed by verified
  source quotes. Reported alongside fit, never averaged into it: a great
  fit on weak evidence must still escalate, and policy.py enforces that
  independently of this score.
"""

from __future__ import annotations

FIT_THRESHOLD = 0.5

_HARD_WEIGHT = 3.0
_SOFT_WEIGHT = 1.0


def evaluate(extraction, profile, category: str, body: str) -> dict:
    matched: list[str] = []
    missed: list[str] = []

    # Skill overlap: fraction of profile skills that appear in the text.
    text = (extraction.title + " " + body).lower()
    skills = [s.lower() for s in profile.skills]
    skill_hits = [s for s in skills if s in text]
    skill_ratio = (len(skill_hits) / len(skills)) if skills else 0.0
    if skill_hits:
        matched.append(f"skills: {', '.join(skill_hits)}")
    else:
        missed.append("skills: no overlap")

    # Category: included categories boost; unlisted is neutral.
    category_score = 0.5
    if category:
        if category.lower() in [c.lower() for c in profile.categories_include]:
            category_score = 1.0
            matched.append(f"category: {category}")
        elif profile.categories_include:
            missed.append(f"category: {category} not in include list")

    # Effort: full marks when the estimate fits the profile's budget.
    effort = extraction.value("effort_hours_est") or 8.0
    if effort <= float(profile.max_effort_hours):
        effort_score = 1.0
        matched.append(f"effort: ~{effort:.0f}h within {profile.max_effort_hours}h")
    else:
        effort_score = max(0.0, 1.0 - (effort - float(profile.max_effort_hours)) / 20.0)
        missed.append(f"effort: ~{effort:.0f}h exceeds {profile.max_effort_hours}h")

    fit_score = round(0.5 * skill_ratio + 0.2 * category_score + 0.3 * effort_score, 3)

    # Evidence confidence: verified weight / total weight over all claims.
    import extract as extract_mod
    total = 0.0
    verified_weight = 0.0
    for name, claim in extraction.claims.items():
        weight = _HARD_WEIGHT if name in extract_mod.HARD_FIELDS else _SOFT_WEIGHT
        total += weight
        if claim.status == "verified":
            verified_weight += weight
    evidence_confidence = round(verified_weight / total, 3) if total else 0.0

    return {
        "fit_score": fit_score,
        "fit_pass": fit_score >= FIT_THRESHOLD,
        "evidence_confidence": evidence_confidence,
        "matched": matched,
        "missed": missed,
    }
