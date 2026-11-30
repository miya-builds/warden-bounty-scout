import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import trace as trace_mod


def _make_trace(directory: Path, n: int = 5) -> Path:
    logger = trace_mod.TraceLogger(directory, "test-run")
    logger.emit("run_start", trigger="manual", mode="mock",
                profile_hash="abc", expires_at="2026-12-01T00:00:00Z")
    for i in range(n):
        logger.emit("observe", source="fixture", listed=i, new_items=i)
    logger.emit("run_end", status="completed", counts={}, coverage={}, human_inputs=0)
    logger.close()
    return logger.path


class TestTrace(unittest.TestCase):
    def test_chain_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _make_trace(Path(tmp))
            ok, bad, count = trace_mod.verify_chain(path)
            self.assertTrue(ok)
            self.assertIsNone(bad)
            self.assertEqual(count, 7)

    def test_chain_detects_altered_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _make_trace(Path(tmp))
            lines = path.read_text(encoding="utf-8").splitlines()
            event = json.loads(lines[2])
            event["new_items"] = 999            # tamper with history
            lines[2] = json.dumps(event)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            ok, bad, _ = trace_mod.verify_chain(path)
            self.assertFalse(ok)
            self.assertEqual(bad, 3)            # seq of the altered line

    def test_chain_detects_deleted_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _make_trace(Path(tmp))
            lines = path.read_text(encoding="utf-8").splitlines()
            del lines[3]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            ok, _, _ = trace_mod.verify_chain(path)
            self.assertFalse(ok)

    def test_markdown_rendering_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _make_trace(Path(tmp))
            md = path.with_suffix(".md")
            self.assertTrue(md.exists())
            self.assertIn("run_start", md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
