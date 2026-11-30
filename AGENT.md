# AGENT.md

## What this agent is
- Name: Warden
- Job: Watches configured sources (make.fun public API; optional RSS
  feeds) for newly opened contests/bounties, verifies their rules
  against primary sources, ranks them against the operator's profile,
  and drafts entry plans. It stops — by architecture, not by prompt —
  at the boundary of commitment: it cannot submit, pay, or register.
- Trigger: manual command (`python3 main.py run`) or cron invoking the
  same command.
- Track: Open Track

## Models
- Extraction / planning: deterministic rules by default. An optional
  hosted model pass (Anthropic Messages API, model configurable via
  `WARDEN_MODEL`) can be enabled for extraction only, with automatic
  fallback to rules on any failure. Mock mode uses no model at all.
- Policy / safety decisions: **no model** — deterministic code
  (`policy.py`, version `policy-1.1.0`).
- AI coding tools were used to build this project (expected and allowed
  under the hackathon rules); all code was written inside the event
  window.

## Stack
- Language / runtime: Python 3.12+, standard library only (zero
  third-party dependencies — deliberate, for the 15-minute setup rule)
- Storage: JSON files (`.warden/state.json`); traces are JSONL
- Dashboard: static HTML regenerated per run (no server)

## Tools the agent can call (complete list — must match registry.py)

| Tool | Scope | Side effects |
|---|---|---|
| list_listings | configured source adapters | none |
| fetch_url | allowlisted domains only, GET only, every URL traced | none |
| read_fixture | local fixture files | none |
| read_state | `.warden/state.json` | none |
| write_state | `.warden/state.json` | local files only |
| write_plan | `plans/` | local files only |
| write_digest | `digest.md`, `queue.md`, `dashboard.html` | local files only |
| write_trace | `traces/` | local files only |

Tools that intentionally do NOT exist: submit, pay, register, post,
send, log in, shell. A build test (`tests/test_registry.py`) fails if
any side-effecting tool is registered.

## Cost to run
- Mock mode: $0, no keys, no network.
- Live mode, rules-only extraction: $0.
- Live mode with the optional model pass: one short model call per new
  listing (a few hundred tokens each); the per-run token budget is
  hard-capped (default 200k) in `guard.py`.
