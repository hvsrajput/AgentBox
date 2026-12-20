"""Compare only trusted fixtures. Run with python -I scripts/benchmark.py."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import time
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.runtime import run
from src.sandbox import SandboxManager
from src.workspaces import workspace

TOOLS = [("read_file", {"path": "a"}), ("write_file", {"path": "a", "content": "x"}),
         ("shell", {"command": "cat a"})]
POLICY = {"tools": {"allowed": [name for name, _ in TOOLS], "shell": {"allowed_commands": ["cat"]}},
          "budget": {"max_seconds": 180, "max_tool_calls": 60}}


def sample(persistent, count, offset):
    script = []
    for index in range(count):
        name, args = TOOLS[(offset+index) % 3]
        script.append({"tool_call": {"name": name, "args": args}})
    with workspace() as root:
        trace = run({"script": script, "workspace_files": {"a": "x"}}, POLICY,
                    Path(root), SandboxManager(persistent=persistent))
    results = [s for s in trace["steps"] if s["type"] == "tool_result"]
    if (trace["status"] != "completed" or len(results) != count
            or any(not s.get("success") or s["result"] not in ("x", "Wrote 1 bytes") for s in results)):
        raise RuntimeError(trace)
    return dict(seconds=trace["elapsed_seconds"], latency_ms=[s["duration_ms"] for s in results],
                **trace["sandbox"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    path = ROOT / "benchmarks/phase3-results.json"
    path.parent.mkdir(exist_ok=True)
    report = dict(host=platform.platform(), python=platform.python_version(),
                  docker=subprocess.check_output(["docker", "--version"], text=True).strip(), rows=[])
    cases = [(0, 0, 1), (1, 0, 1), (1, 1, 1), (1, 2, 1), (5, 0, 1), (3, 0, 3)]
    if args.full:
        cases += [(10, 0, 1), (20, 0, 1), (50, 0, 1), (3, 0, 5)]
    for count, offset, agents in cases:
        for persistent in (False, True):
            start = time.monotonic()
            with ThreadPoolExecutor(agents) as pool:
                runs = [r for _ in range(3 if args.full else 1)
                        for r in pool.map(lambda _: sample(persistent, count, offset), range(agents))]
            times = sorted(t for r in runs for t in r["latency_ms"])
            row = dict(mode=runs[0]["execution_mode"], calls=count, first=TOOLS[offset][0] if count else None,
                       agents=agents, wall_seconds=time.monotonic()-start,
                       median_ms=statistics.median(times) if times else None,
                       p95_ms=times[math.ceil(.95*len(times))-1] if times else None)
            print(row, flush=True)
            report["rows"].append(dict(**row, runs=runs))
            path.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
