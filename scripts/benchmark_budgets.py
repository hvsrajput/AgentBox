"""Measure whole CLI processes, including startup, cleanup and trace writing."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/budgets"
RESULTS = ROOT / "test-results"
CASES = {
    # reason, calls, launches, seconds, call limit
    "zero-time": ("MAX_SECONDS", 0, 0, 0, 10),
    "zero-calls": ("MAX_TOOL_CALLS", 0, 0, 60, 0),
    "blocked": ("MAX_TOOL_CALLS", 2, 0, 60, 2),
    "normal": (None, 3, 3, 60, 10),
    "call-limited": ("MAX_TOOL_CALLS", 2, 2, 60, 2),
    "time-limited": ("MAX_SECONDS", 1, 1, 4, 10),
}


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def measure(name, prefix=""):
    reason, calls, launches, seconds, cap = CASES[name]
    task = EXAMPLES / ("wait.json" if name == "time-limited" else "task.json")
    if name.startswith("zero"):
        task = ROOT / "task.json"  # Seed must be skipped.
    out = RESULTS / f"budget-{prefix}{name}.json"
    out.unlink(missing_ok=True)
    start = time.monotonic()
    subprocess.run([ROOT / "agentbox", "run", "--task", task, "--policy",
                    EXAMPLES / f"{name}.yaml", "--out", out], check=True,
                   stdin=subprocess.DEVNULL, timeout=seconds+20)
    stop = time.monotonic()
    trace = json.loads(out.read_text())
    box, budget = trace["sandbox"], trace["budget"]
    leftover = subprocess.check_output(["docker", "ps", "-aq", "--filter",
                                       "label=io.agentbox.run="+box["sandbox_id"]], timeout=10)
    assert not leftover.strip() and box["cleanup_status"] == "completed", out
    assert trace["status"] == ("budget_exceeded" if reason else "completed"), out
    assert budget["exhaustion_reason"] == reason and budget["max_seconds"] == seconds, out
    assert trace["calls"] == budget["calls_used"] == calls and box["launches"] == launches, out
    assert budget["calls_remaining"] == cap-calls and budget["max_tool_calls"] == cap, out
    assert trace["policy_summary"]["blocked"] == (2 if name == "blocked" else 0), out
    results = [s for s in trace["steps"] if s["type"] == "tool_result"]
    assert len(results) == calls, out
    if name == "time-limited":
        assert trace["termination"]["cancellation_requested"] and stop-start >= seconds, out
    elif name != "blocked":
        assert all(s["success"] for s in results), out
    assert stop-start <= seconds+5, (out, stop-start)
    return dict(name=name, run_id=trace["run_id"], sandbox_id=box["sandbox_id"],
                status=trace["status"], reason=reason, calls=calls, wall_seconds=stop-start,
                trace_seconds=trace["elapsed_seconds"], cleanup_ms=box["cleanup_ms"],
                start=start, stop=stop)


def main():
    rows = [measure(name) for name in CASES]
    save(ROOT / "benchmarks/phase6-results.json", rows)
    with ThreadPoolExecutor(3) as pool:
        parallel = list(pool.map(measure, ["normal", "call-limited", "time-limited"],
                                 ["parallel-"]*3))
    save(RESULTS / "budget-concurrent.json", parallel)
    overlap = min(r["stop"] for r in parallel)-max(r["start"] for r in parallel)
    assert overlap > 0
    for key in ("sandbox_id", "run_id"):
        assert len({r[key] for r in rows+parallel}) == len(rows+parallel)
    summary = dict(status="passed", sequential=len(rows), parallel=len(parallel),
                   cli_overlap_seconds=overlap, cases={r["name"]: r["status"] for r in rows})
    save(RESULTS / "phase6-summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
