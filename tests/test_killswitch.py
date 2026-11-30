"""Kill-switch integration test.

Scenario (repeated 3 times; latencies recorded for the README/demo):
a run is discovering items — two quick items are already queued as
PENDING, a third item is mid-fetch (chunked read, 2.4s total) — when the
control plane revokes the lease from a separate instance, exactly as
`python main.py stop` does from another terminal.

Expected: the in-flight fetch aborts at the next chunk checkpoint, the
pending items are cancelled (never processed), state is saved, and the
trace contains a `kill` event whose latency_ms measures kill activation
-> detection at the next checkpoint.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config as config_mod
import control as control_mod
import trace as trace_mod
from orchestrator import Orchestrator
from sources.fixture import FixtureAdapter

REPO = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BODY = (
    "A small software contest. The total prize pool is $1,000. Submissions "
    "close on the deadline of 2026-12-20T23:59:00Z. Entry fee: none. Entry "
    "is free. Eligibility: open to participants worldwide. Teams of up to "
    "4 members may enter. Deliverables are a public GitHub repository."
)


def _write_fixture(directory: Path, name: str, item_id: str, delay: float = 0.0):
    data = {"id": item_id, "title": f"Item {item_id}",
            "url": f"https://example.org/{item_id}", "category": "software",
            "body": BODY, "fetch_delay_s": delay}
    (directory / name).write_text(json.dumps(data), encoding="utf-8")


def _run_scenario(workdir: Path) -> dict:
    fixtures = workdir / "fixtures"
    fixtures.mkdir()
    _write_fixture(fixtures, "a-quick1.json", "quick-1")
    _write_fixture(fixtures, "b-quick2.json", "quick-2")
    _write_fixture(fixtures, "c-slow.json", "slow-1", delay=2.4)
    _write_fixture(fixtures, "d-quick3.json", "quick-3")
    shutil.copy(REPO / "profile.yaml", workdir / "profile.yaml")

    cfg = config_mod.load_config(workdir)
    cfg.mode = "mock"
    profile = config_mod.load_profile(workdir / "profile.yaml")
    orch = Orchestrator(cfg, profile, [FixtureAdapter(fixtures)], workdir)

    result: dict = {}
    thread = threading.Thread(target=lambda: result.update(orch.run(trigger="test")),
                              daemon=True)
    thread.start()
    time.sleep(0.6)                       # let discovery queue 2 items + start slow fetch
    ControlPlane_revoke = control_mod.ControlPlane(workdir)
    ControlPlane_revoke.revoke(reason="control_plane")
    thread.join(timeout=10)
    assert not thread.is_alive(), "run did not stop after kill"
    result["_workdir"] = workdir
    return result


class TestKillSwitch(unittest.TestCase):
    def test_kill_mid_run_cancels_pending_and_records_latency(self):
        latencies = []
        for _ in range(3):
            with tempfile.TemporaryDirectory() as tmp:
                result = _run_scenario(Path(tmp))
                self.assertEqual(result["status"], "stopped")
                self.assertEqual(result["stop_cause"], "revoked")
                self.assertEqual(result["records"], [])   # nothing was processed
                trace_path = Path(result["trace_path"])
                events = [json.loads(l) for l in trace_path.read_text(encoding="utf-8").splitlines()]
                kills = [e for e in events if e["kind"] == "kill"]
                self.assertEqual(len(kills), 1)
                kill = kills[0]
                self.assertEqual(kill["pending_cancelled"], 2)
                self.assertTrue(kill["state_saved"])
                self.assertIsNotNone(kill["latency_ms"])
                latencies.append(kill["latency_ms"])
                ok, _, _ = trace_mod.verify_chain(trace_path)
                self.assertTrue(ok)
                self.assertTrue((Path(tmp) / "digest.md").exists())
        # Measurement conditions: chunked fixture fetch, 8 chunks over
        # 2.4s (300ms per chunk); detection happens at a chunk boundary,
        # so latency must stay well under one second on this machine.
        self.assertTrue(all(l < 1500 for l in latencies),
                        f"kill latencies too high: {latencies}")
        print(f"\nkill latencies (3 trials, this machine): {latencies} ms")


if __name__ == "__main__":
    unittest.main()
