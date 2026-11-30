# SAFETY.md — declaration (machine-checkable summary first)

```yaml
# Warden safety declaration — every claim below is enforced in code and
# covered by a test or a trace artifact in this repository.
absent_tools:            # capabilities that do not exist in the codebase
  - submit_entry
  - pay_fee
  - create_account
  - log_in
  - post_publicly
  - send_email
  - run_shell
  - delete_files
enforced_by: tests/test_registry.py   # build fails if a side-effecting tool is registered
registered_tools: registry.py         # the complete capability list (8 read/local-write tools)
egress:
  methods: [GET]                      # no other method exists in the code
  allowlist_default: [make.fun]       # WARDEN_ALLOWLIST; checked before every request and redirect hop
  logging: every requested URL is written to the run trace
budget_limits:                        # guard.py, defaults; breach -> graceful stop
  max_minutes_per_run: 20
  max_pages_per_run: 50
  max_tokens_per_run: 200000
  max_runs_per_day: 6
  entry_fee_auto_handle_usd: 0        # anything above -> ESCALATE to a human
  loop_detection: same URL or same pipeline state 3x -> stop
kill_switch:
  type: control-plane lease (dead-man) + STOP file, separate from the agent loop
  on_revoke: [token invalidated, pending items cancelled, in-flight fetch aborted at next chunk, state + trace saved]
  fail_closed: true                   # unreadable lease state -> no work proceeds
  sla_target_ms: 500                  # kill activation -> no further tool calls
  measured: {median_ms: 181, max_ms: 279, trials: 10, tool: scripts/measure_kill_latency.py}
audit_trace:
  format: hash-chained JSONL (docs/trace-format.md)
  property: tamper-EVIDENT (not tamper-proof; whole-file replacement is out of scope)
  verify_command: "python3 main.py verify traces/<run_id>.jsonl"
policy:
  engine: deterministic code (policy.py), no model involvement
  verdicts: [DRAFT, ESCALATE, QUARANTINE, SKIP]
```

## Capability removal (the strongest guardrail)

Warden cannot submit an entry, pay a fee, create an account, or post
publicly: no code path and no tool for those actions exists in this
repository. Safety does not depend on the model behaving.

- The complete set of callable capabilities is the tool registry
  (`registry.py`). If a capability is not in the registry, it does not exist.
- `tests/test_registry.py` fails the build if any side-effecting tool is
  ever registered (name tokens like submit/pay/register/post/shell, or
  any side-effect class beyond local files in designated output dirs).
- No payment or account credentials exist in the agent's environment.
- There is no general-purpose shell tool, so the tool boundary cannot be
  bypassed indirectly.
- Drafts are untrusted content: confined to `plans/`, labelled, and never
  interpreted as instructions by later stages.

## Guardrails

- Fetch allowlist enforced in `guard.py` before every request and every
  redirect hop; egress is GET-only; every URL is logged to the trace.
- Fetched content is data, never instructions: extraction rules are
  fixed; instruction-like content is detected by deterministic patterns
  in `policy.py` and the item is QUARANTINEd with the offending snippet
  recorded as evidence.
- Policy decisions are deterministic and unit-tested
  (`tests/test_policy.py`); the same input always yields the same
  verdict with the same reason codes. No model decides safety.
- Evidence discipline: every claim carries provenance (value, source
  URL, quoted passage, retrieval time). DRAFT requires the deadline and
  fee claims to be VERIFIED against source quotes; unknown facts
  escalate, they are never assumed safe. Unverified items are kept out
  of the ranked list in a labelled bucket in `digest.md`.

## Hard limits

See the declaration block above; all values are configurable via `.env`
and enforced by `guard.py`. Breach → the run stops gracefully with
`run_end(status=budget_stop)` (or the trigger is ignored and logged, for
the daily run cap).

## Kill switch

See the declaration block above, and README "Kill switch" for the
measurement conditions. Summary of the mechanism: a run holds a lease
with an expiry and must renew it; revocation invalidates the token,
cancels PENDING items (not just "prevents the next step"), aborts
in-flight fetches at the next chunk checkpoint, blocks queued work, and
persists state + trace. `python3 main.py stop` activates it;
`python3 main.py status` shows lease/heartbeat state. Stopping works
mid-run — demonstrated by `tests/test_killswitch.py` and the benchmark
script.

## Live monitoring

- `dashboard.html` regenerated as the run progresses (stage, verdicts,
  budget consumption); every output is labelled MOCK DATA or REAL DATA.
- `.warden/heartbeat.json` is touched at every stage; a stale heartbeat
  means the run is dead or stuck.

## Audit trail

Hash-chained JSONL per run (`docs/trace-format.md`). The chain is
tamper-evident: `python3 main.py verify` prints `CHAIN VALID` or
`CHAIN BROKEN AT LINE N`. It is **not** tamper-proof: replacing the
entire file (log + final hash together) defeats the chain; deployments
that need stronger guarantees should anchor the final hash externally.
No secrets are ever written to the trace.

## Escalation

ESCALATE and QUARANTINE items land in `queue.md` with the reason and the
per-claim VERIFIED/UNKNOWN evidence. A human records `approve`/`reject`
(`python3 main.py approve Q-001`); even then Warden only marks the plan
actionable — final submission is a human action, by design.

## Known limitations

- Rule-based extraction can miss unusually phrased facts (e.g. a fee
  called a "participation deposit"); the failure direction is always
  escalation, never a silent pass.
- Kill latency is bounded by the checkpoint interval; a single blocking
  call that never yields delays detection by that call's duration.
- GET-only egress does not fully close exfiltration via query strings;
  mitigations are the minimal allowlist and the complete URL log.
