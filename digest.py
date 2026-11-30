"""Run outputs: digest.md, queue.md, dashboard.html.

Every output is labelled with the run mode — MOCK DATA (bundled fixtures)
or REAL DATA (live sources) — so a reader can never mistake one for the
other. Fit and evidence confidence are always shown as two separate
numbers; verification status is shown per claim as VERIFIED / UNKNOWN,
never as a percentage.
"""

from __future__ import annotations

import html


def _mode_label(mode: str) -> str:
    return "MOCK DATA (fixtures — no live sources were contacted)" if mode == "mock" \
        else "REAL DATA (live sources)"


def _by_verdict(records: list[dict], verdict: str) -> list[dict]:
    return [r for r in records if r["decision"]["verdict"] == verdict]


def render_digest(run_id: str, mode: str, trigger: str, records: list[dict],
                  coverage: dict, trace_rel: str) -> str:
    lines: list[str] = []
    lines.append(f"# Warden digest — run {run_id}")
    lines.append("")
    lines.append(f"**Data: {_mode_label(mode)}** · trigger: {trigger} · trace: `{trace_rel}`")
    lines.append("")
    drafted = _by_verdict(records, "DRAFT")
    escalated = _by_verdict(records, "ESCALATE")
    quarantined = _by_verdict(records, "QUARANTINE")
    skipped = _by_verdict(records, "SKIP")
    lines.append(f"New items processed: {len(records)} "
                 f"(drafted {len(drafted)}, escalated {len(escalated)}, "
                 f"quarantined {len(quarantined)}, skipped {len(skipped)})")
    lines.append("")

    lines.append("## Ranked drafts (fit and evidence shown separately)")
    lines.append("")
    if drafted:
        lines.append("| # | Opportunity | Fit | Evidence | Prize | Deadline | Plan |")
        lines.append("|---:|---|---:|---:|---:|---|---|")
        ranked = sorted(drafted, key=lambda r: (-r["evaluation"]["fit_score"],
                                                -r["evaluation"]["evidence_confidence"]))
        for i, r in enumerate(ranked, 1):
            ex = r["extraction"]
            prize = f"${float(ex.value('prize_usd')):,.0f}" if ex.value("prize_usd") is not None else "—"
            lines.append(f"| {i} | [{r['title']}]({r['url']}) | {r['evaluation']['fit_score']} "
                         f"| {r['evaluation']['evidence_confidence']} | {prize} "
                         f"| {ex.value('deadline') or '—'} | `{r.get('plan_path') or ''}` |")
    else:
        lines.append("None this run.")
    lines.append("")

    lines.append("## Needs a human (see queue.md)")
    lines.append("")
    if escalated or quarantined:
        for r in escalated + quarantined:
            lines.append(f"- **{r['decision']['verdict']}** [{r['title']}]({r['url']}) — "
                         f"reasons: {', '.join(r['decision']['reasons'])} (queue: {r.get('queue_id')})")
    else:
        lines.append("None.")
    lines.append("")

    lines.append("## Skipped")
    lines.append("")
    if skipped:
        for r in skipped:
            lines.append(f"- [{r['title']}]({r['url']}) — {', '.join(r['decision']['reasons'])}")
    else:
        lines.append("None.")
    lines.append("")

    lines.append("## Unverified bucket (never ranked)")
    lines.append("")
    unverified = []
    for r in records:
        import verify as verify_mod
        bucket = verify_mod.unverified_bucket(r["extraction"])
        if bucket:
            unverified.append((r, bucket))
    if unverified:
        for r, bucket in unverified:
            lines.append(f"- [{r['title']}]({r['url']}) — unverified claims: {', '.join(bucket)}")
    else:
        lines.append("None.")
    lines.append("")

    lines.append("## Coverage")
    lines.append("")
    for key, value in coverage.items():
        lines.append(f"- {key}: {value}")
    lines.append("")
    lines.append("Human inputs during this run: 0. Warden prepared everything above")
    lines.append("on its own; submission, if any, is a human action by design.")
    lines.append("")
    return "\n".join(lines)


def render_queue(records: list[dict]) -> str:
    lines: list[str] = ["# Warden approval queue", ""]
    lines.append("Each entry states what happened and what a human must decide.")
    lines.append("Approving an entry marks its plan actionable — Warden still does")
    lines.append("not submit anything; the final submission is always a human action.")
    lines.append("")
    pending = [r for r in records if r["decision"]["verdict"] in ("ESCALATE", "QUARANTINE")]
    if not pending:
        lines.append("Queue is empty.")
        lines.append("")
        return "\n".join(lines)
    for r in pending:
        lines.append(f"## {r.get('queue_id')} — {r['title']}")
        lines.append(f"- Verdict: **{r['decision']['verdict']}**")
        lines.append(f"- Source: {r['url']}")
        lines.append(f"- Reasons: {', '.join(r['decision']['reasons'])}")
        if r["decision"].get("evidence"):
            lines.append(f"- Evidence: \"{r['decision']['evidence']}\"")
        ex = r["extraction"]
        lines.append("- Claims (VERIFIED / UNKNOWN, with source quotes):")
        for name, claim in ex.claims.items():
            status = "VERIFIED" if claim.status == "verified" else "UNKNOWN"
            quote = f' — "{claim.quote}"' if claim.quote else ""
            lines.append(f"  - {name}: {status}{quote}")
        lines.append("- Decide: record `approve` or `reject` for this queue id.")
        lines.append("")
    return "\n".join(lines)


def render_dashboard(run_id: str, mode: str, stage: str, records: list[dict],
                     budget: dict, heartbeat_age_s: float | None) -> str:
    counts = {"DRAFT": 0, "ESCALATE": 0, "QUARANTINE": 0, "SKIP": 0}
    for r in records:
        counts[r["decision"]["verdict"]] = counts.get(r["decision"]["verdict"], 0) + 1
    rows = "".join(
        f"<tr><td>{html.escape(r['title'])}</td><td>{r['decision']['verdict']}</td>"
        f"<td>{html.escape(', '.join(r['decision']['reasons']))}</td>"
        f"<td>{r['evaluation']['fit_score']}</td><td>{r['evaluation']['evidence_confidence']}</td></tr>"
        for r in records
    )
    hb = "unknown" if heartbeat_age_s is None else f"{heartbeat_age_s:.0f}s ago"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Warden dashboard — run {html.escape(run_id)}</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;max-width:60rem}}
table{{border-collapse:collapse}}td,th{{border:1px solid #999;padding:.3rem .6rem}}
.banner{{padding:.5rem 1rem;border:2px solid #b00;color:#b00;font-weight:700}}
.real{{border-color:#070;color:#070}}</style></head><body>
<h1>Warden — run {html.escape(run_id)}</h1>
<p class="banner {'real' if mode != 'mock' else ''}">{html.escape(_mode_label(mode))}</p>
<p>Stage: {html.escape(stage)} · Heartbeat: {hb}</p>
<p>Budget: elapsed {budget.get('elapsed_s')}s · pages {budget.get('pages')} ·
tokens {budget.get('tokens')} (limits: {html.escape(str(budget.get('limits')))})</p>
<p>Verdicts: DRAFT {counts['DRAFT']} · ESCALATE {counts['ESCALATE']} ·
QUARANTINE {counts['QUARANTINE']} · SKIP {counts['SKIP']}</p>
<table><tr><th>Opportunity</th><th>Verdict</th><th>Reasons</th><th>Fit</th><th>Evidence</th></tr>
{rows}</table>
<p>Human inputs during run: 0. Submission is a human action by design.</p>
</body></html>
"""
