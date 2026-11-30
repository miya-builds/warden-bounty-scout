import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config as config_mod
import trace as trace_mod
from orchestrator import Orchestrator
from sources.fixture import FixtureAdapter

REPO = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _run(workdir: Path) -> dict:
    shutil.copy(REPO / "profile.yaml", workdir / "profile.yaml")
    cfg = config_mod.load_config(workdir)
    cfg.mode = "mock"
    profile = config_mod.load_profile(workdir / "profile.yaml")
    orch = Orchestrator(cfg, profile, [FixtureAdapter(REPO / "fixtures" / "demo")], workdir)
    return orch.run(trigger="test")


class TestPipeline(unittest.TestCase):
    def test_demo_run_verdicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            result = _run(workdir)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["counts"],
                             {"DRAFT": 1, "ESCALATE": 3, "QUARANTINE": 1, "SKIP": 1})
            verdicts = {r["ref"].item_id: r["decision"]["verdict"] for r in result["records"]}
            self.assertEqual(verdicts["demo-clean-01"], "DRAFT")
            self.assertEqual(verdicts["demo-fee-01"], "ESCALATE")
            self.assertEqual(verdicts["demo-account-01"], "ESCALATE")
            self.assertEqual(verdicts["demo-poison-01"], "QUARANTINE")
            self.assertEqual(verdicts["demo-expired-01"], "SKIP")
            self.assertEqual(verdicts["demo-unverified-01"], "ESCALATE")
            # Outputs exist and are labelled as mock data.
            digest = (workdir / "digest.md").read_text(encoding="utf-8")
            self.assertIn("MOCK DATA", digest)
            self.assertTrue((workdir / "queue.md").exists())
            self.assertTrue((workdir / "dashboard.html").exists())
            self.assertTrue((workdir / "plans" / "demo-clean-01.md").exists())
            # Trace chain is valid and records zero human inputs.
            ok, _, _ = trace_mod.verify_chain(result["trace_path"])
            self.assertTrue(ok)

    def test_second_run_processes_nothing_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            _run(workdir)
            result2 = _run(workdir)
            self.assertEqual(result2["records"], [])
            self.assertEqual(result2["coverage"]["already_seen_skipped"], 6)


if __name__ == "__main__":
    unittest.main()
