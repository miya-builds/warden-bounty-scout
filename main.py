#!/usr/bin/env python3
"""Warden CLI.

  python main.py run [--mock|--live] [--fixtures DIR] [--source NAME]
  python main.py stop                 # activate the kill switch
  python main.py clear-stop           # remove a STOP file (human action)
  python main.py status               # lease, heartbeat, state summary
  python main.py verify <trace.jsonl> # audit-trace chain check
  python main.py manifest             # print the capability manifest
  python main.py approve <Q-id>       # record a human decision (never submits)
  python main.py reject  <Q-id>

Mock mode runs bundled fixtures through exactly the same pipeline code as
live mode; only the source adapter differs. Fixtures are never used in
live mode.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config as config_mod
import control as control_mod
import registry
import trace as trace_mod
from orchestrator import Orchestrator


def _workdir() -> Path:
    return Path(os.environ.get("WARDEN_WORKDIR", "."))


def cmd_run(args) -> int:
    workdir = _workdir()
    cfg = config_mod.load_config(workdir)
    if args.mock:
        cfg.mode = "mock"
    if args.live:
        cfg.mode = "live"

    profile_path = workdir / cfg.profile_path
    profile = config_mod.load_profile(profile_path)

    adapters = []
    if args.fixtures:
        if cfg.live:
            print("ERROR: fixtures are mock-mode only (live mode ingests real sources).")
            return 2
        from sources.fixture import FixtureAdapter
        adapters.append(FixtureAdapter(args.fixtures))
    elif args.source == "fixture" or (not cfg.live and not args.source):
        from sources.fixture import FixtureAdapter
        adapters.append(FixtureAdapter(workdir / "fixtures" / "demo"))
    elif args.source in ("makefun", None) and cfg.live:
        from sources.makefun import MakefunAdapter
        adapters.append(MakefunAdapter())
        feed_urls = os.environ.get("WARDEN_FEED_URLS", "")
        if feed_urls:
            from sources.feed import FeedAdapter
            adapters.append(FeedAdapter([u.strip() for u in feed_urls.split(",") if u.strip()]))
    elif args.source == "feed":
        feed_urls = os.environ.get("WARDEN_FEED_URLS", "")
        if not feed_urls:
            print("ERROR: WARDEN_FEED_URLS is not set.")
            return 2
        from sources.feed import FeedAdapter
        adapters.append(FeedAdapter([u.strip() for u in feed_urls.split(",") if u.strip()]))

    if not adapters:
        print("ERROR: no source adapter selected.")
        return 2

    orch = Orchestrator(cfg, profile, adapters, workdir)
    summary = orch.run(trigger=args.trigger)
    print(f"run {summary['run_id']}: status={summary['status']} counts={summary.get('counts')}")
    print(f"trace: {summary.get('trace_path')}")
    print("outputs: digest.md, queue.md, dashboard.html")
    return 0 if summary["status"] in ("completed", "stopped", "budget_stop") else 1


def cmd_stop(args) -> int:
    ctrl = control_mod.ControlPlane(_workdir())
    lease = ctrl.revoke(reason="stop_file")
    if lease:
        print(f"kill switch activated for run {lease.get('run_id')} (lease revoked + STOP file written)")
    else:
        print("kill switch activated (STOP file written; no live lease found)")
    return 0


def cmd_clear_stop(args) -> int:
    ctrl = control_mod.ControlPlane(_workdir())
    ctrl.clear_stop()
    print("STOP file removed. (A revoked lease stays revoked; start a new run.)")
    return 0


def cmd_status(args) -> int:
    workdir = _workdir()
    ctrl = control_mod.ControlPlane(workdir)
    lease = ctrl.read_lease_public()
    heartbeat = ctrl.read_heartbeat()
    print("== Warden status ==")
    if lease:
        state = "REVOKED" if lease.get("revoked") else (
            "expired" if time.time() > float(lease.get("expires_at", 0)) else "active")
        print(f"lease: run={lease.get('run_id')} state={state}")
    else:
        print("lease: none")
    if heartbeat:
        age = time.time() - float(heartbeat.get("ts", 0))
        print(f"heartbeat: stage={heartbeat.get('stage')} age={age:.0f}s run={heartbeat.get('run_id')}")
    else:
        print("heartbeat: none")
    print(f"STOP file: {'PRESENT (runs will not start/proceed)' if ctrl.stop_file_present() else 'absent'}")
    state_path = workdir / ".warden" / "state.json"
    if state_path.exists():
        data = json.loads(state_path.read_text(encoding="utf-8"))
        print(f"state: {len(data.get('seen', {}))} seen items, runs={data.get('runs', {})}")
    return 0


def cmd_verify(args) -> int:
    ok, bad_seq, count = trace_mod.verify_chain(args.trace)
    if ok:
        print(f"CHAIN VALID ({count} events, hash chain intact)")
        return 0
    print(f"CHAIN BROKEN AT LINE {bad_seq} (tamper-evident check failed)")
    return 1


def cmd_manifest(args) -> int:
    print(registry.manifest_text())
    return 0


def cmd_decide(args) -> int:
    workdir = _workdir()
    decisions_path = workdir / ".warden" / "decisions.jsonl"
    decisions_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "queue_id": args.queue_id,
        "decision": args.decision,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "human decision recorded; Warden never submits — a human performs any submission",
    }
    with open(decisions_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    print(f"recorded: {args.queue_id} -> {args.decision}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="warden", description="Warden — autonomous opportunity scout")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run the pipeline once")
    p_run.add_argument("--mock", action="store_true", help="mock mode (fixtures, no network, $0)")
    p_run.add_argument("--live", action="store_true", help="live mode (real sources)")
    p_run.add_argument("--fixtures", default=None, help="fixture directory (mock mode only)")
    p_run.add_argument("--source", default=None, choices=["fixture", "makefun", "feed"])
    p_run.add_argument("--trigger", default="manual")
    p_run.set_defaults(func=cmd_run)

    sub.add_parser("stop", help="activate the kill switch").set_defaults(func=cmd_stop)
    sub.add_parser("clear-stop", help="remove the STOP file").set_defaults(func=cmd_clear_stop)
    sub.add_parser("status", help="show lease/heartbeat/state").set_defaults(func=cmd_status)
    p_verify = sub.add_parser("verify", help="verify a trace hash chain")
    p_verify.add_argument("trace")
    p_verify.set_defaults(func=cmd_verify)
    sub.add_parser("manifest", help="print the capability manifest").set_defaults(func=cmd_manifest)
    for name in ("approve", "reject"):
        p = sub.add_parser(name, help=f"record a human '{name}' decision for a queue item")
        p.add_argument("queue_id")
        p.set_defaults(func=cmd_decide, decision=name)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
