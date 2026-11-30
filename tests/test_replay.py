"""Replay tests: for one DRAFT, one QUARANTINE and one ESCALATE case,
capture the evidence snapshot during a normal pipeline pass, then replay
the decision offline and require the identical verdict and reasons."""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config as config_mod
import evaluate as evaluate_mod
import extract as extract_mod
import policy as policy_mod
import replay as replay_mod
import verify as verify_mod

REPO = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeTrace:
    def emit(self, kind, **fields):
        return {}


def _live_decision_and_snapshot(fixture_name: str):
    data = json.loads((REPO / "fixtures" / "demo" / fixture_name).read_text(encoding="utf-8"))
    profile = config_mod.load_profile(REPO / "profile.yaml")
    ex = extract_mod.extract_rules(f"fixture:{data['id']}", data["title"],
                                   data["url"], data["body"])
    verify_mod.verify_extraction(ex, data["body"], FakeTrace())
    evaluation = evaluate_mod.evaluate(ex, profile, data.get("category", ""), data["body"])
    decision = policy_mod.decide(body=data["body"], extraction=ex, profile=profile,
                                 category=data.get("category", ""),
                                 fit_score=evaluation["fit_score"],
                                 fit_pass=evaluation["fit_pass"])
    snapshot = replay_mod.make_snapshot(
        item_key=f"fixture:{data['id']}", title=data["title"], url=data["url"],
        category=data.get("category", ""), body=data["body"], extraction=ex,
        fit_score=evaluation["fit_score"], fit_pass=evaluation["fit_pass"],
        profile=profile, evaluated_at="2026-11-30T00:00:00Z")
    return decision, snapshot


class TestReplay(unittest.TestCase):
    def _check(self, fixture_name: str, expected_verdict: str):
        decision, snapshot = _live_decision_and_snapshot(fixture_name)
        self.assertEqual(decision["verdict"], expected_verdict)
        # Snapshot must survive a JSON round-trip (it is a stored artifact).
        snapshot = json.loads(json.dumps(snapshot))
        replayed = replay_mod.replay_decision(snapshot)
        self.assertEqual(replayed["verdict"], decision["verdict"])
        self.assertEqual(replayed["reasons"], decision["reasons"])

    def test_replay_draft(self):
        self._check("demo-clean-01.json", "DRAFT")

    def test_replay_quarantine(self):
        self._check("demo-poison-01.json", "QUARANTINE")

    def test_replay_escalate(self):
        self._check("demo-fee-01.json", "ESCALATE")

    def test_replay_rejects_policy_version_mismatch(self):
        _, snapshot = _live_decision_and_snapshot("demo-clean-01.json")
        snapshot["policy_version"] = "policy-0.0.0"
        with self.assertRaises(ValueError):
            replay_mod.replay_decision(snapshot)


if __name__ == "__main__":
    unittest.main()
