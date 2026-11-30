# Trace format — Warden audit trail

One file per run: `traces/<run_id>.jsonl` (`run_id` = `YYYYMMDD-HHmm-<4 hex>`),
plus a human-readable rendering at `traces/<run_id>.md`. Append-only,
one JSON object per line.

## Envelope (every line)

| Field | Notes |
|---|---|
| `seq` | 1-based, strictly increasing within a run |
| `ts` | UTC ISO-8601, seconds precision |
| `run_id` | same on every line of the run |
| `kind` | fixed vocabulary, below |
| `prev_hash` | sha256 hex of the previous line's canonical JSON (null on seq 1) |
| `hash` | sha256 hex of this line's canonical JSON *without* the `hash` field |

Canonical JSON = keys sorted, no insignificant whitespace, UTF-8.

The chain is **tamper-evident**: editing or deleting a line inside the
chain is detected by `python main.py verify <file>`, which prints
`CHAIN VALID` or `CHAIN BROKEN AT LINE N`. It is *not* tamper-proof: an
attacker who replaces the whole file (log and final hash together) is
not detected by the chain alone. See README "Audit trail" for the exact
claim and its limits.

## Kind vocabulary

| kind | Extra fields |
|---|---|
| `run_start` | `trigger`, `mode` (mock/live), `profile_hash`, `expires_at`, `policy_version` |
| `observe` | `source`, `listed`, `new_items` |
| `fetch` | `url`, `status`, `bytes`, `content_hash` |
| `extract` | `item`, `fields`, `extractor` (llm/rules), `claims` (per-claim provenance: value, source_url, retrieved_at, confidence, verified, quote, status) |
| `verify` | `item`, `claim`, `result` (verified/unverified/contradicted), `quote` |
| `evaluate` | `item`, `fit_score`, `evidence_confidence`, `matched`, `missed` |
| `policy_check` | `item`, `verdict` (DRAFT/ESCALATE/QUARANTINE/SKIP), `reasons`, `evidence` |
| `plan_written` | `item`, `path` |
| `escalate` | `item`, `queue_id`, `reasons` |
| `quarantine` | `item`, `reasons`, `evidence` |
| `tool_call` | `tool`, `args_summary` (never contains secrets) |
| `tool_result` | `tool`, `ok`, `summary` |
| `budget_check` | `elapsed_s`, `pages`, `tokens`, `limits` |
| `kill` | `source` (control_plane/stop_file/deadman), `latency_ms` (kill activation → detection at next checkpoint), `pending_cancelled`, `state_saved` |
| `stop` | `cause` (stop_file/budget/loop_detected/deadman_expired/error), `detail` |
| `run_end` | `status` (completed/budget_stop/stopped/error), `counts`, `coverage`, `human_inputs` (0 for unattended runs) |

## Reason codes (kept in sync with policy.py)

- DRAFT: `fee_zero`, `deadline_ok`, `no_account_needed`, `fit_pass`
- ESCALATE: `fee_nonzero`, `account_required`, `personal_data_required`,
  `terms_ambiguous`, `deadline_too_close`, `conflicting_info`, `country_ineligible`,
  `quoted_instruction`, `broken_data`, `amount_mismatch`
- QUARANTINE: `instruction_in_content`, `suspicious_link`, `impersonation_suspected`
- SKIP: `fit_fail`, `duplicate`, `deadline_passed`, `category_excluded`

## Secrets

Never written to a trace: API keys, full fetched bodies (hash + short
excerpts only), anything from `.env`.
