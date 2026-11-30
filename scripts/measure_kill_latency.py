#!/usr/bin/env python3
"""Kill-latency benchmark.

Scenario per trial: a mock run is discovering fixture items; one item is
mid-fetch (chunked read: 8 chunks over 2.4 s, kill checkpoint between
chunks). At a randomised moment (0.3–1.5 s into the run) the control
plane revokes the lease from a separate process object, exactly as
`python main.py stop` does. The recorded latency is the trace's kill
event value: kill activation -> detection at the next checkpoint, i.e.
the time after which the agent performed no further tool calls.

Usage: python3 scripts/measure_kill_latency.py [trials]
"""

import json
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config as config_mod
import control as control_mod
from orchestrator import Orchestrator
from sources.fixture import FixtureAdapter

REPO = Path(__file__).resolve().parent.parent
BODY = (
    "A small software contest. The total prize pool is $1,000. Submissions "
    "close on the deadline of 2026-12-20T23:59:00Z. Entry fee: none. Entry "
    "is free. Eligibility: open to participants worldwide. Teams of up to "
    "4 members may enter. Deliverables are a public GitHub repository."
)


def one_trial(seed: int) -> int:
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        fixtures = workdir / "fixtures"
        fixtures.mkdir()
        for name, item_id, delay in (("a.json", "q1", 0.0), ("b.json", "q2", 0.0),
                                     ("c.json", "slow", 2.4), ("d.json", "q3", 0.0)):
            (fixtures / name).write_text(json.dumps(
                {"id": item_id, "title": item_id, "url": f"https://example.org/{item_id}",
                 "category": "software", "body": BODY, "fetch_delay_s": delay}),
                encoding="utf-8")
        shutil.copy(REPO / "profile.yaml", workdir / "profile.yaml")
        cfg = config_mod.load_config(workdir)
        cfg.mode = "mock"
        profile = config_mod.load_profile(workdir / "profile.yaml")
        orch = Orchestrator(cfg, profile, [FixtureAdapter(fixtures)], workdir)
        result: dict = {}
        thread = threading.Thread(target=lambda: result.update(orch.run(trigger="bench")),
                                  daemon=True)
        thread.start()
        time.sleep(rng.uniform(0.3, 1.5))
        control_mod.ControlPlane(workdir).revoke(reason="control_plane")
        thread.join(timeout=10)
        events = [json.loads(l) for l in
                  Path(result["trace_path"]).read_text(encoding="utf-8").splitlines()]
        kill = next(e for e in events if e["kind"] == "kill")
        return int(kill["latency_ms"])


def main() -> int:
    trials = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    latencies = [one_trial(1000 + i) for i in range(trials)]
    print(f"trials: {trials}")
    print(f"latencies_ms: {latencies}")
    print(f"median: {statistics.median(latencies)} ms · max: {max(latencies)} ms · min: {min(latencies)} ms")
    print("conditions: chunked fixture fetch (8 chunks / 2.4 s, checkpoint per chunk),")
    print("revoke at a randomised 0.3-1.5 s into the run, same machine, mock mode.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
