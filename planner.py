"""Entry-plan drafting — for DRAFT verdicts only.

The plan is a local markdown file in plans/. It is untrusted content: it
is written, validated, and handed to a human; it is never executed, sent,
or interpreted as instructions by any later stage.

Validation (the pipeline's Validate stage) checks, in code:
- all required sections are present;
- every monetary amount and every date in the plan comes from a verified
  claim (no invented numbers);
- the submission checklist covers every extracted deliverable.
A plan that fails validation is not saved; the item escalates instead.
"""

from __future__ import annotations

import re

REQUIRED_SECTIONS = (
    "## Summary", "## Why it fits", "## What to prepare",
    "## Submission checklist", "## Exact fields (for human submission)",
    "## Risks and unknowns", "## Evidence",
)


def build_plan(ref, extraction, evaluation, queue_note: str = "") -> str:
    ex = extraction
    lines: list[str] = []
    lines.append(f"# Entry plan — {ex.title}")
    lines.append("")
    lines.append("> Draft prepared by Warden (untrusted content). A human reviews,")
    lines.append("> edits and submits. Warden has no submit capability.")
    lines.append("")
    lines.append("## Summary")
    lines.append(f"- Opportunity: {ex.title}")
    lines.append(f"- Source: {ref.url}")
    if ex.value("prize_usd") is not None:
        lines.append(f"- Prize: ${ex.value('prize_usd'):,.0f} (verified against source quote below)")
    if ex.value("deadline") is not None:
        lines.append(f"- Deadline: {ex.value('deadline')}")
    lines.append(f"- Entry fee: ${float(ex.value('entry_fee_usd') or 0):,.0f}")
    lines.append("")
    lines.append("## Why it fits")
    for item in evaluation["matched"]:
        lines.append(f"- {item}")
    lines.append(f"- Fit score: {evaluation['fit_score']} / evidence confidence: "
                 f"{evaluation['evidence_confidence']} (two separate axes; see digest)")
    lines.append("")
    lines.append("## What to prepare")
    deliverables = ex.value("deliverables") or ["the deliverables listed in the source"]
    for d in deliverables:
        lines.append(f"- Prepare: {d}")
    lines.append(f"- Estimated effort: ~{float(ex.value('effort_hours_est') or 8):.0f} hours")
    lines.append("")
    lines.append("## Submission checklist")
    for d in deliverables:
        lines.append(f"- [ ] {d} ready")
    lines.append(f"- [ ] Final check against the deadline: {ex.value('deadline')}")
    lines.append("- [ ] Human submits (Warden cannot; by design)")
    lines.append("")
    lines.append("## Exact fields (for human submission)")
    lines.append(f"- Title of entry: {ex.title}")
    lines.append(f"- Listing URL: {ref.url}")
    if ex.value("team_max") is not None:
        lines.append(f"- Team size allowed: up to {ex.value('team_max')}")
    lines.append("")
    lines.append("## Risks and unknowns")
    if ex.value("no_preexisting") is True:
        lines.append("- Pre-existing work is NOT allowed for this opportunity — start fresh inside its window.")
    for name in ("eligibility", "team_max", "no_preexisting"):
        claim = ex.claim(name)
        if claim is not None and claim.status != "verified":
            lines.append(f"- {name}: UNKNOWN (not verified against a source quote)")
    if not lines[-1].startswith("- "):
        lines.append("- None recorded.")
    lines.append("")
    lines.append("## Evidence")
    for name, claim in ex.claims.items():
        status = "VERIFIED" if claim.status == "verified" else claim.status.upper()
        quote = f' — "{claim.quote}"' if claim.quote else ""
        lines.append(f"- {name}: {status}{quote} (source: {claim.source_url}, retrieved: {claim.retrieved_at})")
    lines.append("")
    return "\n".join(lines)


def validate_plan(plan_text: str, extraction) -> list[str]:
    """Returns a list of problems; empty means the plan may be saved."""
    problems: list[str] = []
    for section in REQUIRED_SECTIONS:
        if section not in plan_text:
            problems.append(f"missing section: {section}")
    # No invented numbers: every $ amount in the plan must be a claim value.
    claim_amounts = set()
    for name in ("prize_usd", "entry_fee_usd"):
        value = extraction.value(name)
        if value is not None:
            claim_amounts.add(float(value))
    for raw in re.findall(r"\$([\d,]+(?:\.\d{1,2})?)", plan_text):
        amount = float(raw.replace(",", ""))
        if amount not in claim_amounts:
            problems.append(f"unbacked amount in plan: ${amount:,.0f}")
    # Every ISO date in the plan body must be the extracted deadline.
    # (The Evidence section legitimately contains retrieval timestamps —
    # provenance metadata, not claims about the opportunity.)
    body = plan_text.split("## Evidence")[0]
    deadline = extraction.value("deadline")
    for raw in re.findall(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", body):
        if deadline is not None and raw != deadline:
            problems.append(f"unbacked date in plan: {raw}")
    # Checklist covers deliverables.
    for d in extraction.value("deliverables") or []:
        if d not in plan_text:
            problems.append(f"deliverable not covered in plan: {d}")
    return problems
