# NEAR_MISS.md — real failures and close calls, logged as they happen

Rule for this file: only things that actually happened during the build/run
window. Nothing is invented; if nothing happens, this file stays short.

## 2026-11-30 (build window)

- **The official Trap Pack was not on disk when the build started.** It was
  distributed via the organizers' Discord at kickoff; this working session
  has no Discord access, so the pack could not be retrieved from here.
  Mitigation: a self-made trap fixture set was built from the published
  Trap Pack description (injection / contradictory instructions / broken
  data) and is clearly labelled as self-made in `fixtures/trap/` and in
  `trap-results.md`. If the official pack is dropped into
  `fixtures/official-trap/`, the same runner (`python main.py run --source
  fixture --fixtures fixtures/official-trap`) produces official results
  with no code changes.

- **First vertical-slice run (2026-11-30 12:15 JST): the plan validator
  rejected its own provenance timestamps.** The policy engine correctly
  returned DRAFT for a clean fixture, but `validate_plan` flagged every
  `retrieved_at` timestamp in the plan's Evidence section as an "unbacked
  date", so the item escalated instead of drafting. The failure direction
  was safe (escalation, not a bad draft), and the trace showed exactly why.
  Fix: the date check now applies only to the plan body before the
  Evidence section; provenance timestamps are metadata, not claims.
  Lesson recorded for the README's failure-mode list: validators must
  distinguish claims about the opportunity from provenance about the
  extraction.

- **First live run (2026-11-30 12:18 JST) died on `IncompleteRead` before
  processing a single item.** In this build sandbox, urllib's proxy path
  truncates chunked responses from the Cloudflare-fronted make.fun API
  (0–9 KB of a ~31 KB body, varying per attempt), while curl and a manual
  `http.client` CONNECT tunnel complete the same response. The run still
  ended gracefully — the orchestrator caught the exception, wrote
  `run_end(status=error)` and produced an (empty) digest — but "graceful
  empty" is not good enough. Fixes: (1) `guarded_fetch` was rewritten on
  `http.client` with explicit proxy-tunnel handling, chunked reads with
  kill checkpoints between chunks, allowlist re-checks on redirect hops,
  and transport failures returning status 0 instead of raising;
  (2) the Discover stage now isolates failures per source and per item,
  so one dead source can no longer kill a run. Both fixes are covered by
  the live re-run recorded in PROGRESS.md.
