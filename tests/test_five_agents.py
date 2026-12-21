"""Five independent CLI runs. Measure overlap inside workers, excluding CLI startup."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier
import unittest

from src.runtime import run
from src.tracing.validator import validate
from src.workspaces import workspace
from tests.test_runtime import call

ROOT = Path(__file__).resolve().parents[1]
COUNT = 5


def inputs(i):
    code = ("import time,pathlib; p=pathlib.Path('same.txt'); "
            f"p.write_text('private-{i}'); start=time.monotonic_ns(); "
            "time.sleep(4); print(start,time.monotonic_ns(),p.read_text())")
    task = dict(script=[call("shell", command=f'python3 -c "{code}"'),
                        call("read_file", path="same.txt")])
    policy = dict(tools=dict(allowed=["shell", "read_file"], shell=dict(allowed_commands=["python3"])),
                  budget=dict(max_tool_calls=i+2, max_seconds=60))
    return task, policy


class FiveAgents(unittest.TestCase):
    def check_batch(self, traces):
        self.assertEqual(len({t["run_id"] for t in traces}), COUNT)
        intervals = []
        for i, trace in enumerate(traces):
            self.assertEqual(validate(trace), [])
            self.assertEqual(trace["status"], "budget_exceeded" if i == 0 else "completed")
            self.assertEqual(trace["budget"]["exhaustion_reason"], "MAX_TOOL_CALLS" if i == 0 else None)
            self.assertEqual(trace["budget"]["calls_remaining"], i)
            self.assertEqual(trace["calls"], 2)
            results = [s for s in trace["steps"] if s["type"] == "tool_result"]
            self.assertTrue(all(s["success"] for s in results), results)
            start, stop, marker = results[0]["result"].split()
            self.assertEqual(marker, f"private-{i}")
            self.assertEqual(results[1]["result"], marker)
            intervals.append((int(start), int(stop)))
        overlap = min(b for _, b in intervals) - max(a for a, _ in intervals)
        self.assertGreater(overlap, 0, intervals)
        return overlap / 1e9

    def test_local_isolation(self):
        # Use the same fixed fixture code in separate local test directories.
        ready = Barrier(COUNT, timeout=30)

        def one(i):
            def fixture(root, name, args, end):
                if name == "read_file":
                    return (root / args["path"]).read_text()
                self.assertEqual(args[:2], ["python3", "-c"])
                ready.wait()
                return subprocess.check_output([sys.executable, "-I", "-c", args[2]],
                                               cwd=root, timeout=20, text=True)
            with workspace() as directory:
                return run(*inputs(i), Path(directory), execute=fixture)

        with ThreadPoolExecutor(COUNT) as pool:
            self.check_batch(list(pool.map(one, range(COUNT))))

    @unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION") == "1", "Docker required")
    def test_docker_overlap(self):
        ready = Barrier(COUNT, timeout=30)

        def one(i):
            with workspace() as directory:
                root = Path(directory)
                task, policy = inputs(i)
                (root/"task.json").write_text(json.dumps(task))
                (root/"policy.yaml").write_text(json.dumps(policy))
                out = root/"trace.json"
                ready.wait()
                subprocess.run([ROOT/"agentbox", "run", "--task", root/"task.json",
                                "--policy", root/"policy.yaml", "--out", out],
                               cwd="/", check=True, stdin=subprocess.DEVNULL, timeout=90)
                trace = json.loads(out.read_text())
                box = trace["sandbox"]
                self.assertEqual(box["cleanup_status"], "completed")
                self.assertEqual(box["launches"], 2)
                remaining = subprocess.check_output(["docker", "ps", "-aq", "--filter",
                                                     "label=io.agentbox.run="+box["sandbox_id"]], timeout=10)
                self.assertFalse(remaining.strip())
                return trace

        with ThreadPoolExecutor(COUNT) as pool:
            traces = list(pool.map(one, range(COUNT)))
        self.assertEqual(len({t["sandbox"]["sandbox_id"] for t in traces}), COUNT)
        print("Five-worker overlap in seconds", self.check_batch(traces))
