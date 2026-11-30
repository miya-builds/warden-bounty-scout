import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import control as control_mod
import guard as guard_mod
import trace as trace_mod


def _make_guard(workdir: Path, budget=None, ttl: float = 60.0):
    ctrl = control_mod.ControlPlane(workdir)
    trace = trace_mod.TraceLogger(workdir / "traces", "guard-test")
    token = ctrl.acquire("guard-test", ttl_s=ttl)
    grd = guard_mod.Guard(budget or guard_mod.Budget(20, 50, 200_000),
                          ["make.fun", "example.org"], ctrl, token, trace,
                          lease_ttl_s=ttl)
    return ctrl, trace, grd


class TestGuard(unittest.TestCase):
    def test_allowlist_accepts_listed_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, grd = _make_guard(Path(tmp))
            grd.check_allowlist("https://make.fun/api/competitions")  # no raise

    def test_allowlist_rejects_unlisted_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, grd = _make_guard(Path(tmp))
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.check_allowlist("https://evil.example.net/x")
            self.assertEqual(ctx.exception.cause, "fail_closed")

    def test_page_budget_stops_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, grd = _make_guard(Path(tmp), budget=guard_mod.Budget(20, 2, 200_000))
            grd.note_page("https://example.org/a")
            grd.note_page("https://example.org/b")
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.note_page("https://example.org/c")
            self.assertEqual(ctx.exception.cause, "budget")

    def test_loop_detection_on_repeated_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, grd = _make_guard(Path(tmp))
            for _ in range(3):
                grd.note_page("https://example.org/same")
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.note_page("https://example.org/same")
            self.assertEqual(ctx.exception.cause, "loop_detected")

    def test_token_budget_stops_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, grd = _make_guard(Path(tmp), budget=guard_mod.Budget(20, 50, 100))
            grd.note_tokens(60)
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.note_tokens(60)
            self.assertEqual(ctx.exception.cause, "budget")

    def test_stop_file_blocks_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, _, grd = _make_guard(Path(tmp))
            ctrl.revoke(reason="stop_file")
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.checkpoint()
            self.assertEqual(ctx.exception.cause, "revoked")
            self.assertEqual(ctx.exception.kill_source, "stop_file")
            self.assertIsNotNone(ctx.exception.latency_ms)

    def test_deadman_lease_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl, trace, grd = _make_guard(Path(tmp), ttl=0.2)
            time.sleep(0.35)
            # Prevent renewal from masking expiry: renewal itself must fail
            # because the lease already expired.
            with self.assertRaises(guard_mod.StopRun) as ctx:
                grd.checkpoint()
            self.assertIn(ctx.exception.cause, ("deadman_expired", "fail_closed"))


if __name__ == "__main__":
    unittest.main()
