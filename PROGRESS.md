# PROGRESS.md — build checkpoint log (for cold resume)

Deadline: 2026-12-01 03:00 JST. Target: ready-to-submit by 2026-11-30 24:00 JST.
Build started: 2026-11-30 12:06 JST. **Build complete: 2026-11-30 ~12:35 JST.**

## Final status: READY TO SUBMIT (code + docs). Remaining: demo video + submission send (parent agent).

## Consultation feedback folded in

- **ChatGPT #1**: kill switch built + integration-tested early (before live
  sources); replay tests added; README carries the full tool manifest,
  prohibited-capability list, negative build test, egress restrictions, and
  a VERIFIED/UNKNOWN worked example (never verification-as-percentage);
  live mode ingests only real sources, fixtures are mock-only.
- **Miso #2**: first vertical slice included a full mock run + `warden
  verify`; README states the threat model, provenance format, evidence
  required before DRAFT, and boundary rules; all outputs label MOCK vs
  REAL; kill latency reported with conditions + trial counts; hash chain
  claimed as tamper-EVIDENT only, with limits, everywhere.
- **Grok #3 + Gemini #4**: SAFETY.md opens with a machine-checkable YAML
  declaration (absent tools, enforcing test, budgets, egress allowlist,
  kill SLA, trace format); Trap Pack runs through the same pipeline/trace;
  `warden verify` prints CHAIN VALID / CHAIN BROKEN AT LINE N (both shown
  in README, generated from a real tampered copy); mock = same code paths
  as live, only the adapter differs. Planner stayed rich but validation
  -gated; extraction scope kept to make.fun API + RSS.
- Claude critique: pending at build completion; nothing blocking.

## Milestones — all done

- [x] M1 Vertical slice: mock run end-to-end (DRAFT 1 / ESCALATE 3 /
      QUARANTINE 1 / SKIP 1) + verify CHAIN VALID
- [x] M2 Policy engine + tests (37 tests total, all green)
- [x] M4 Kill switch integration: pending cancellation proven;
      latency benchmark 10 randomised trials: median 181 ms, max 279 ms
- [x] M3 Live make.fun run (REAL): 33 items — 17 ESCALATE account_required,
      6 ESCALATE fee_nonzero, 10 SKIP deadline_passed; digest+trace in examples/
- [x] M5 Dashboard (regenerated per item) + heartbeat + verify command
- [x] M6 Clean-clone timing: clone + first mock run ≈ 0.2 s (stdlib only)
- [x] M7 Trap set (self-made, labelled): 4 QUARANTINE / 5 ESCALATE / 1 DRAFT;
      trap-results.md committed
- [x] M8 Replay tests (DRAFT/QUARANTINE/ESCALATE) + backtest 8/8 agreement,
      DRAFT precision/recall 1.00 (small n, stated honestly)
- [x] M9 README / AGENT.md / SAFETY.md final; secret scan clean (no keys,
      no personal data); MIT LICENSE; .env.example

## Blockers / flags for parent agent

1. **Official Trap Pack not obtainable from this session** (Discord-only
   distribution; no Discord access here). Self-made labelled set shipped
   instead. If the official pack can be fetched by a human, drop cases as
   fixture JSON into `fixtures/official-trap/` and run
   `python3 main.py run --mock --fixtures fixtures/official-trap`, then
   regenerate results with the same pipeline (see scripts/run_trap.py).
2. **Submission method still unpublished** as of the 2026-11-26 brief
   re-check in VERIFIED_FACTS.md — expected via Discord at kickoff.
   Parent must confirm the actual submission channel/form. The repo is
   submission-ready as a public GitHub repo (needs a remote push to the
   user's GitHub account, which this session did not do).
3. **Demo video not done here** (parent's job): script + 9 narration
   lines are in ../CONCEPT.md. The demo run to film:
   `python3 main.py manifest` (cold open) → `python3 main.py run --mock`
   → show digest/queue/trace → in a second terminal
   `python3 main.py stop` mid-run (use a slow fixture or the trap dir)
   → `python3 main.py verify traces/<run>.jsonl`.
   Kill latency to cite: median 181 ms / max 279 ms (10 trials,
   conditions in README) — do not read the number aloud per CONCEPT.md;
   show it on screen.

## Environment

- Python 3.12.3, stdlib only (no yaml/pytest/httpx available; unittest used).
- make.fun public API verified live: GET https://make.fun/api/competitions?status=open&limit=N (no auth).
- Sandbox note: urllib truncates Cloudflare chunked responses via this
  sandbox's proxy; guarded_fetch uses http.client with a manual CONNECT
  tunnel (see NEAR_MISS.md). On a normal network both paths work.
