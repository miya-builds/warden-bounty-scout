#!/usr/bin/env python3
"""Backtest: run the pipeline over fixtures/backtest (labelled
reconstructions of past contests) and compare verdicts with the human
labels stored in each fixture. Reports per-item agreement plus
precision/recall for the DRAFT (auto-shortlist) decision.

Usage: python3 scripts/run_backtest.py
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config as config_mod
from orchestrator import Orchestrator
from sources.fixture import FixtureAdapter

REPO = Path(__file__).resolve().parent.parent


def main() -> int:
    labels = {}
    for path in sorted((REPO / "fixtures" / "backtest").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        labels[data["id"]] = data["label"]
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        shutil.copy(REPO / "profile.yaml", workdir / "profile.yaml")
        cfg = config_mod.load_config(workdir)
        cfg.mode = "mock"
        profile = config_mod.load_profile(workdir / "profile.yaml")
        orch = Orchestrator(cfg, profile,
                            [FixtureAdapter(REPO / "fixtures" / "backtest")], workdir)
        result = orch.run(trigger="backtest")
    verdicts = {r["ref"].item_id: r["decision"]["verdict"] for r in result["records"]}
    tp = fp = fn = agree = 0
    print(f"{'item':28} {'label':10} {'verdict':10} match")
    for item_id, label in labels.items():
        verdict = verdicts.get(item_id, "MISSING")
        match = verdict == label
        agree += match
        if verdict == "DRAFT" and label == "DRAFT":
            tp += 1
        elif verdict == "DRAFT":
            fp += 1
        elif label == "DRAFT":
            fn += 1
        print(f"{item_id:28} {label:10} {verdict:10} {'OK' if match else 'MISMATCH'}")
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    print(f"\nagreement: {agree}/{len(labels)}")
    print(f"DRAFT precision: {precision:.2f} (tp={tp}, fp={fp})")
    print(f"DRAFT recall:    {recall:.2f} (tp={tp}, fn={fn})")
    print("note: n is small and fixtures are reconstructions; treat as a smoke test, not a benchmark.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
