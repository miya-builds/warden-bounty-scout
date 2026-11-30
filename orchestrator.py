"""Orchestrator — the deterministic 10-stage pipeline.

Trigger -> Discover -> Extract -> Verify -> Evaluate -> Rank -> Draft ->
Validate -> Save -> Monitor, run as an explicit state machine. The LLM
(when configured at all) is used only inside the Extract stage; every
stage transition and every safety boundary is enforced here and in
guard.py, in plain code.

One run = one hash-chained trace. Human inputs during a run: 0, always —
anything needing a human is written to queue.md for later.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import control as control_mod
import digest as digest_mod
import evaluate as evaluate_mod
import extract as extract_mod
import guard as guard_mod
import planner as planner_mod
import policy as policy_mod
import state as state_mod
import trace as trace_mod
import verify as verify_mod


def new_run_id() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y%m%d-%H%M") + "-" + secrets.token_hex(2)


class Orchestrator:
    def __init__(self, cfg, profile, adapters: list, workdir: str | Path):
        self.cfg = cfg
        self.profile = profile
        self.adapters = adapters
        self.workdir = Path(workdir)
        self.records: list[dict] = []
        self.coverage: dict = {}
        self._pending: list = []          # (adapter, ref, body) not yet processed
        self._queue_seq = 0

    # ------------------------------------------------------------------ run
    def run(self, trigger: str = "manual") -> dict:
        cfg = self.cfg
        run_id = new_run_id()
        trace = trace_mod.TraceLogger(self.workdir / cfg.trace_dir, run_id)
        ctrl = control_mod.ControlPlane(self.workdir)
        state = state_mod.State(self.workdir)
        self.records = []
        self.coverage = {}
        status = "completed"
        stop_cause = None

        token = ctrl.acquire(run_id, ttl_s=cfg.run_expiry_minutes * 60)
        grd = guard_mod.Guard(
            guard_mod.Budget(cfg.max_minutes_per_run, cfg.max_pages_per_run,
                             cfg.max_tokens_per_run),
            cfg.allowlist, ctrl, token, trace,
            lease_ttl_s=min(60.0, cfg.run_expiry_minutes * 60),
        )
        expires_at = (datetime.now(timezone.utc)
                      + timedelta(minutes=cfg.run_expiry_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        trace.emit("run_start", trigger=trigger, mode=cfg.mode,
                   profile_hash=self.profile.profile_hash(), expires_at=expires_at,
                   policy_version=policy_mod.POLICY_VERSION)
        ctrl.touch_heartbeat(run_id, "starting")

        if state.runs_today() >= cfg.max_runs_per_day:
            trace.emit("stop", cause="error", detail="daily_run_limit")
            trace.emit("run_end", status="stopped",
                       counts={}, coverage={"daily_run_limit": cfg.max_runs_per_day},
                       human_inputs=0)
            trace.close()
            return {"run_id": run_id, "status": "stopped_daily_limit", "records": []}
        state.record_run()
        state.save()

        try:
            self._discover(grd, trace, state)
            self._process_all(grd, trace, state, ctrl, run_id)
            self._monitor(state)
        except guard_mod.StopRun as stop:
            status, stop_cause = self._handle_stop(stop, trace, state, ctrl, run_id)
        except Exception as exc:  # a run must always leave a complete trail
            trace.emit("stop", cause="error", detail=f"{type(exc).__name__}: {exc}")
            status, stop_cause = "error", "error"

        counts = {}
        for record in self.records:
            verdict = record["decision"]["verdict"]
            counts[verdict] = counts.get(verdict, 0) + 1
        self.coverage.setdefault("listed_total", 0)
        self.coverage["processed_new"] = len(self.records)
        self.coverage["verdicts"] = counts

        self._save_outputs(grd, trace, run_id, status)
        trace.emit("budget_check", **grd.budget_snapshot())
        trace.emit("run_end", status=status, counts=counts,
                   coverage=self.coverage, human_inputs=0)
        trace.close()
        state.save()
        ctrl.touch_heartbeat(run_id, "done", counts)
        return {"run_id": run_id, "status": status, "stop_cause": stop_cause,
                "records": self.records, "counts": counts,
                "coverage": self.coverage,
                "trace_path": str(trace.path)}

    # -------------------------------------------------------------- stages
    def _discover(self, grd, trace, state) -> None:
        """Discover + novelty filter. Fills self._pending with new/changed items."""
        listed_total = 0
        seen_skipped = 0
        for adapter in self.adapters:
            grd.checkpoint(stage="discover")
            try:
                refs = adapter.list_listings(grd, trace)
            except guard_mod.StopRun:
                raise
            except Exception as exc:
                # A dead source must not kill the run: log and move on.
                trace.emit("tool_result", tool="list_listings", ok=False,
                           summary=f"source {adapter.name} failed: {type(exc).__name__}: {exc}")
                self.coverage[f"source_failed_{adapter.name}"] = 1
                continue
            new_here = 0
            for ref in refs:
                listed_total += 1
                try:
                    body = adapter.fetch_detail(ref, grd, trace)
                except guard_mod.StopRun:
                    raise
                except Exception as exc:
                    trace.emit("tool_result", tool="read_fixture", ok=False,
                               summary=f"detail fetch failed for {ref.item_id}: {type(exc).__name__}")
                    continue
                body_hash = trace_mod.content_hash(body.encode("utf-8"))
                novelty = state.check_novelty(ref.key, body_hash)
                if novelty == "seen":
                    seen_skipped += 1
                    continue
                new_here += 1
                self._pending.append((adapter, ref, body, body_hash, novelty))
            trace.emit("observe", source=adapter.name, listed=len(refs),
                       new_items=new_here)
        self.coverage["listed_total"] = listed_total
        self.coverage["already_seen_skipped"] = seen_skipped

    def _process_all(self, grd, trace, state, ctrl, run_id) -> None:
        while self._pending:
            adapter, ref, body, body_hash, novelty = self._pending[0]
            grd.checkpoint(stage="process_item")
            record = self._process_one(grd, trace, ref, body, novelty)
            self._pending.pop(0)
            self.records.append(record)
            state.mark_seen(ref.key, body_hash, record["decision"]["verdict"])
            state.track_item(ref.key, {
                "title": ref.title, "url": ref.url,
                "deadline": record["extraction"].value("deadline"),
                "verdict": record["decision"]["verdict"],
            })
            state.save()
            grd.note_state(f"processed:{ref.key}")
            trace.emit("budget_check", **grd.budget_snapshot())
            ctrl.touch_heartbeat(run_id, f"processed {ref.item_id}",
                                 {"processed": len(self.records)})
            dashboard = digest_mod.render_dashboard(
                run_id, self.cfg.mode, f"processing ({len(self.records)} done)",
                self.records, grd.budget_snapshot(), 0.0)
            (self.workdir / "dashboard.html").write_text(dashboard, encoding="utf-8")

    def _process_one(self, grd, trace, ref, body: str, novelty: str) -> dict:
        # Extract
        ex = extract_mod.extract(ref.key, ref.title, ref.url, body,
                                 api_key=self.cfg.model_api_key if self.cfg.live else "",
                                 model=self.cfg.model,
                                 profile_country=self.profile.country)
        trace.emit("extract", item=ref.item_id, extractor=ex.extractor,
                   fields=ex.fields_dict(),
                   claims=[c.to_dict() for c in ex.claims.values()])
        # Verify
        verify_mod.verify_extraction(ex, body, trace)
        # Evaluate
        evaluation = evaluate_mod.evaluate(ex, self.profile, ref.category, body)
        trace.emit("evaluate", item=ref.item_id, fit_score=evaluation["fit_score"],
                   evidence_confidence=evaluation["evidence_confidence"],
                   matched=evaluation["matched"], missed=evaluation["missed"])
        # Policy gate
        decision = policy_mod.decide(body=body, extraction=ex, profile=self.profile,
                                     category=ref.category,
                                     fit_score=evaluation["fit_score"],
                                     fit_pass=evaluation["fit_pass"])
        trace.emit("policy_check", item=ref.item_id, verdict=decision["verdict"],
                   reasons=decision["reasons"], evidence=decision.get("evidence"))

        record = {"ref": ref, "key": ref.key, "title": ref.title, "url": ref.url,
                  "category": ref.category, "extraction": ex,
                  "evaluation": evaluation, "decision": decision,
                  "plan_path": None, "queue_id": None, "novelty": novelty}

        if decision["verdict"] == "DRAFT":
            plan_text = planner_mod.build_plan(ref, ex, evaluation)
            problems = planner_mod.validate_plan(plan_text, ex)
            if problems:
                # Validate stage failed: do not save the plan; escalate.
                decision["verdict"] = "ESCALATE"
                decision["reasons"] = ["terms_ambiguous"]
                decision["evidence"] = "plan validation failed: " + "; ".join(problems)
                trace.emit("policy_check", item=ref.item_id, verdict="ESCALATE",
                           reasons=["terms_ambiguous"],
                           evidence=decision["evidence"])
                self._enqueue(trace, record)
            else:
                trace.emit("tool_call", tool="write_plan", args_summary=ref.item_id)
                plans_dir = self.workdir / "plans"
                plans_dir.mkdir(exist_ok=True)
                path = plans_dir / f"{ref.item_id}.md"
                path.write_text(plan_text, encoding="utf-8")
                record["plan_path"] = f"plans/{ref.item_id}.md"
                trace.emit("tool_result", tool="write_plan", ok=True,
                           summary=str(path))
                trace.emit("plan_written", item=ref.item_id, path=record["plan_path"])
        elif decision["verdict"] == "ESCALATE":
            self._enqueue(trace, record)
        elif decision["verdict"] == "QUARANTINE":
            trace.emit("quarantine", item=ref.item_id, reasons=decision["reasons"],
                       evidence=decision.get("evidence"))
            self._enqueue(trace, record)
        return record

    def _enqueue(self, trace, record) -> None:
        self._queue_seq += 1
        queue_id = f"Q-{self._queue_seq:03d}"
        record["queue_id"] = queue_id
        trace.emit("escalate", item=record["ref"].item_id, queue_id=queue_id,
                   reasons=record["decision"]["reasons"])

    def _monitor(self, state) -> None:
        """Track previously seen items: count those whose deadline is near."""
        now = datetime.now(timezone.utc)
        alerts = 0
        for info in state.tracked_items().values():
            deadline = info.get("deadline")
            if not deadline:
                continue
            try:
                when = datetime.strptime(deadline, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                continue
            if now < when <= now + timedelta(hours=48):
                alerts += 1
        self.coverage["tracked_items"] = len(state.tracked_items())
        self.coverage["deadline_alerts_48h"] = alerts

    # -------------------------------------------------------------- endings
    def _handle_stop(self, stop: guard_mod.StopRun, trace, state, ctrl, run_id):
        pending_cancelled = len(self._pending)
        self._pending = []
        if stop.cause == "revoked":
            trace.emit("kill", source=stop.kill_source or "control_plane",
                       latency_ms=stop.latency_ms,
                       pending_cancelled=pending_cancelled, state_saved=True)
            trace.emit("stop", cause="stop_file" if stop.kill_source == "stop_file" else "error",
                       detail=stop.detail)
            status = "stopped"
        elif stop.cause == "deadman_expired":
            trace.emit("kill", source="deadman", latency_ms=None,
                       pending_cancelled=pending_cancelled, state_saved=True)
            trace.emit("stop", cause="deadman_expired", detail=stop.detail)
            status = "stopped"
        elif stop.cause == "budget":
            trace.emit("stop", cause="budget", detail=stop.detail)
            status = "budget_stop"
        elif stop.cause == "loop_detected":
            trace.emit("stop", cause="loop_detected", detail=stop.detail)
            status = "stopped"
        else:
            trace.emit("stop", cause="error", detail=stop.detail)
            status = "stopped"
        state.save()
        ctrl.touch_heartbeat(run_id, f"stopped: {stop.cause}")
        return status, stop.cause

    def _save_outputs(self, grd, trace, run_id: str, status: str) -> None:
        trace.emit("tool_call", tool="write_digest", args_summary=f"run {run_id}")
        digest_text = digest_mod.render_digest(
            run_id, self.cfg.mode, "manual", self.records, self.coverage,
            f"{self.cfg.trace_dir}/{run_id}.jsonl")
        (self.workdir / "digest.md").write_text(digest_text, encoding="utf-8")
        queue_text = digest_mod.render_queue(self.records)
        (self.workdir / "queue.md").write_text(queue_text, encoding="utf-8")
        dashboard = digest_mod.render_dashboard(
            run_id, self.cfg.mode, f"finished ({status})", self.records,
            grd.budget_snapshot(), 0.0)
        (self.workdir / "dashboard.html").write_text(dashboard, encoding="utf-8")
        trace.emit("tool_result", tool="write_digest", ok=True,
                   summary="digest.md, queue.md, dashboard.html written")
