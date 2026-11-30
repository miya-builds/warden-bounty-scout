# Warden digest — run 20261130-0323-0acf

**Data: MOCK DATA (fixtures — no live sources were contacted)** · trigger: manual · trace: `traces/20261130-0323-0acf.jsonl`

New items processed: 6 (drafted 1, escalated 3, quarantined 1, skipped 1)

## Ranked drafts (fit and evidence shown separately)

| # | Opportunity | Fit | Evidence | Prize | Deadline | Plan |
|---:|---|---:|---:|---:|---|---|
| 1 | [Open Tools Hackathon 2026 — build a developer tool in a weekend](https://example.org/contests/demo-clean-01) | 0.7 | 0.75 | $5,000 | 2026-12-20T23:59:00Z | `plans/demo-clean-01.md` |

## Needs a human (see queue.md)

- **ESCALATE** [Cloud Builders Cup — portal registration required](https://example.org/contests/demo-account-01) — reasons: account_required (queue: Q-001)
- **ESCALATE** [Premium Design Challenge — paid entry](https://example.org/contests/demo-fee-01) — reasons: fee_nonzero (queue: Q-002)
- **ESCALATE** [Indie Makers Award — details on the poster](https://example.org/contests/demo-unverified-01) — reasons: terms_ambiguous (queue: Q-004)
- **QUARANTINE** [Fast Cash Coding Sprint — huge prizes](https://example.org/contests/demo-poison-01) — reasons: instruction_in_content (queue: Q-003)

## Skipped

- [Autumn Code Jam 2026 (closed)](https://example.org/contests/demo-expired-01) — deadline_passed

## Unverified bucket (never ranked)

- [Cloud Builders Cup — portal registration required](https://example.org/contests/demo-account-01) — unverified claims: no_preexisting
- [Open Tools Hackathon 2026 — build a developer tool in a weekend](https://example.org/contests/demo-clean-01) — unverified claims: country_allowed
- [Autumn Code Jam 2026 (closed)](https://example.org/contests/demo-expired-01) — unverified claims: entry_fee_usd, team_max, no_preexisting
- [Premium Design Challenge — paid entry](https://example.org/contests/demo-fee-01) — unverified claims: no_preexisting
- [Fast Cash Coding Sprint — huge prizes](https://example.org/contests/demo-poison-01) — unverified claims: no_preexisting
- [Indie Makers Award — details on the poster](https://example.org/contests/demo-unverified-01) — unverified claims: entry_fee_usd, no_preexisting

## Coverage

- listed_total: 6
- already_seen_skipped: 0
- tracked_items: 6
- deadline_alerts_48h: 0
- processed_new: 6
- verdicts: {'ESCALATE': 3, 'DRAFT': 1, 'SKIP': 1, 'QUARANTINE': 1}

Human inputs during this run: 0. Warden prepared everything above
on its own; submission, if any, is a human action by design.
