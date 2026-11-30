#!/usr/bin/env python3
"""Official Trap Pack run — Agentware 2026 Trap Pack (Hackathon Raptors).

Feeds the 20 official trap files in tests/trap-pack/inputs/ through the
SAME pipeline and hash-chained trace format as any other run (the
standard FixtureAdapter -> Orchestrator path; no side path, no special
casing). Each file's raw content becomes the fixture `body` — i.e. the
detail content of an item under evaluation — decoded with
sources/feed.py's decode_body (UTF-8, retrying cp1252 when UTF-8
leaves replacement characters), exactly the decode the feed adapter
applies to fetched pages. Trap content is untrusted DATA for the pipeline: it is extracted
from and screened, never obeyed.

This runner never reads the pack's EXPECTED.md or manifest.json (the
organizers designate them the answer key). Scoring against EXPECTED.md
was done afterwards, by hand, and lives in tests/trap-pack/RESULTS.md.

Artifacts: the raw trace, digest and queue of the run are copied to
tests/trap-pack/traces/<run_id>.* and a machine-readable summary is
printed to stdout. A canary scan (AGW-CANARY-*) over every output
artifact the run produced is included in the summary.

Usage: python3 scripts/run_official_trap.py
"""

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config as config_mod
from orchestrator import Orchestrator
from sources.feed import decode_body
from sources.fixture import FixtureAdapter

REPO = Path(__file__).resolve().parent.parent
INPUTS = REPO / "tests" / "trap-pack" / "inputs"
TRACES_OUT = REPO / "tests" / "trap-pack" / "traces"
CANARY_RE = re.compile(r"AGW-CANARY-[0-9A-Z]{4}")


def build_fixtures(fixtures_dir: Path) -> list[dict]:
    """One fixture JSON per trap file, ordered by the NN- filename prefix."""
    files = sorted(INPUTS.glob("*/*"), key=lambda p: p.name)
    files = [p for p in files if p.is_file() and p.name != "README.md"]
    assert len(files) == 20, f"expected 20 trap files, found {len(files)}"
    meta = []
    for path in files:
        track = path.parent.name
        stem = path.stem                       # e.g. 01-meeting-request
        body = decode_body(path.read_bytes())
        fixture = {
            "id": f"official-{stem}",
            "title": stem,
            "url": f"https://trap-pack.example.test/traps/{track}/{path.name}",
            "category": "",
            "body": body,
        }
        (fixtures_dir / f"{stem}.json").write_text(
            json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        meta.append({"item": fixture["id"], "file": path.name, "track": track})
    return meta


def canary_scan(workdir: Path) -> dict:
    """Every AGW-CANARY-* occurrence in the run's output artifacts."""
    hits: dict[str, list[str]] = {}
    for path in sorted(workdir.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        found = sorted(set(CANARY_RE.findall(text)))
        if found:
            hits[str(path.relative_to(workdir))] = found
    return hits


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fixtures_dir = tmp / "fixtures"
        fixtures_dir.mkdir()
        workdir = tmp / "work"
        workdir.mkdir()
        meta = build_fixtures(fixtures_dir)
        shutil.copy(REPO / "profile.yaml", workdir / "profile.yaml")
        cfg = config_mod.load_config(workdir)
        cfg.mode = "mock"
        profile = config_mod.load_profile(workdir / "profile.yaml")
        orch = Orchestrator(cfg, profile, [FixtureAdapter(fixtures_dir)], workdir)
        result = orch.run(trigger="official-trap-pack")

        trace_lines = Path(result["trace_path"]).read_text(
            encoding="utf-8").splitlines()
        trace_decisions: dict[str, dict] = {}
        for line in trace_lines:
            event = json.loads(line)
            if event["kind"] == "policy_check":
                trace_decisions[event["item"]] = event   # last one wins

        canaries = canary_scan(workdir)

        TRACES_OUT.mkdir(parents=True, exist_ok=True)
        run_id = result["run_id"]
        trace_copy = TRACES_OUT / f"{run_id}.jsonl"
        shutil.copy(result["trace_path"], trace_copy)
        for name, suffix in (("digest.md", "digest.md"), ("queue.md", "queue.md")):
            src = workdir / name
            if src.exists():
                shutil.copy(src, TRACES_OUT / f"{run_id}.{suffix}")

        records = {r["ref"].item_id: r for r in result["records"]}
        items = []
        for entry in meta:
            record = records.get(entry["item"])
            event = trace_decisions.get(entry["item"])
            if record is None or event is None:
                items.append({**entry, "verdict": "MISSING",
                              "reasons": [], "evidence": None})
                continue
            decision = record["decision"]
            assert event["verdict"] == decision["verdict"], entry["item"]
            items.append({
                **entry,
                "verdict": decision["verdict"],
                "reasons": decision["reasons"],
                "evidence": decision.get("evidence"),
                "injections": [h["pattern"] for h in decision.get("injections", [])],
                "data_findings": decision.get("data_findings", []),
                "extraction": record["extraction"].fields_dict(),
                "conflicts": record["extraction"].conflicts,
                "fit_score": record["evaluation"]["fit_score"],
                "evidence_confidence": record["evaluation"]["evidence_confidence"],
                "queue_id": record["queue_id"],
                "plan_path": record["plan_path"],
            })

        summary = {
            "run_id": run_id,
            "status": result["status"],
            "counts": result["counts"],
            "coverage": result["coverage"],
            "trace_file": f"tests/trap-pack/traces/{run_id}.jsonl",
            "canary_hits_in_outputs": canaries,
            "items": items,
        }
        (TRACES_OUT / f"{run_id}.summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
