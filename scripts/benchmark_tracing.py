"""Measure controller costs separately from real CLI and Docker workloads."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.runtime import run
from src.tracing.validator import validate
from src.tracing.writer import write_atomic

RESULTS = ROOT/"test-results"/"traces"
BENCH = ROOT/"benchmarks"
READ = dict(tool_call=dict(name="read_file", args=dict(path="notes")))
POLICY = dict(tools=dict(allowed=["read_file"]), budget=dict(max_tool_calls=2000, max_seconds=120))


def measure(workload, script, size=2):
    samples = []
    def execute(*args):
        return "a"*size
    for _ in range(3):
        start = time.perf_counter()
        trace = run(dict(script=script), POLICY, RESULTS, execute)
        recorded = time.perf_counter()
        issues = validate(trace)
        checked = time.perf_counter()
        assert not issues and trace["status"] == "completed", issues
        payload = json.dumps(trace, allow_nan=False, indent=2)
        serialized = time.perf_counter()
        write_atomic(RESULTS/f"bench-{workload}.json", trace)
        end = time.perf_counter()
        samples.append([1000*x for x in (recorded-start, checked-recorded,
                                          serialized-checked, end-serialized)])
    tracemalloc.start()
    run(dict(script=script), POLICY, RESULTS, execute)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    execution, validation, serialization, persistence = map(statistics.median, zip(*samples))
    events = len(trace["steps"])+len(trace["lifecycle"])
    return dict(workload=workload, events=events, bytes=len(payload.encode())+1, peak_python_bytes=peak,
                runtime_ms=execution, runtime_per_event_ms=execution/events, validation_ms=validation,
                serialization_ms=serialization, atomic_write_including_serialization_ms=persistence)


def cli(name, task, policy, status, marker=None):
    path = RESULTS/f"{name}.json"
    start = time.monotonic()
    subprocess.run([ROOT/"agentbox", "run", "--task", task, "--policy", policy, "--out", path],
                   stdin=subprocess.DEVNULL, check=True, timeout=140)
    stop = time.monotonic()
    trace = json.loads(path.read_text())
    assert not validate(trace) and trace["status"] == status, path
    box = trace["sandbox"]
    assert box["cleanup_status"] == "completed"
    assert not subprocess.check_output(["docker","ps","-aq","--filter",
                                       "label=io.agentbox.run="+box["sandbox_id"]], timeout=10).strip()
    if marker:
        results = [s["result"] for s in trace["steps"] if s["type"] == "tool_result"]
        assert results == [marker], results
    if name == "mixed":
        assert [trace["summary"][k+"_tools"] for k in ("successful","failed","blocked")] == [2,1,1]
    if name == "approval":
        assert trace["policy_summary"]["approval_unavailable"] == 3
    return dict(name=name, run_id=trace["run_id"], sandbox_id=box["sandbox_id"], status=status,
                start=start, stop=stop, wall_seconds=stop-start, bytes=path.stat().st_size)


def parallel(i):
    marker = f"private-{i}"
    path = RESULTS/f"input-{i}.json"
    write_atomic(path, dict(workspace_files={"notes": marker}, script=[READ]))
    return cli(f"parallel-{i}", path, ROOT/"policy.yaml", "completed", marker)


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    BENCH.mkdir(exist_ok=True)
    rows = [measure("empty", []), measure("one", [READ]), measure("ten", [READ]*10),
            measure("blocked", [dict(tool_call={})]*100),
            measure("text", [dict(text="hello")]*1000), measure("large", [READ], 256 << 10)]
    if sys.argv[1:] == ["--controller-only"]:
        print(json.dumps(rows, indent=2))
        return
    mixed = cli("mixed", ROOT/"examples/tracing/mixed.json", ROOT/"policy.yaml", "completed")
    policies = ROOT/"examples/policies"
    approval = cli("approval", policies/"task.json", policies/"approval-required.yaml", "completed")
    with ThreadPoolExecutor(3) as pool:
        concurrent = list(pool.map(parallel, range(3)))
    overlap = min(r["stop"] for r in concurrent)-max(r["start"] for r in concurrent)
    assert overlap > 0
    for key in ("run_id", "sandbox_id"):
        assert len({r[key] for r in concurrent}) == 3
    budgets = sorted((ROOT/"test-results").glob("budget-*.json"))
    checked = []
    for path in budgets:
        if path.name != "budget-concurrent.json":
            assert not validate(json.loads(path.read_text())), path
            checked.append(path.name)
    assert len(checked) >= 9
    write_atomic(BENCH/"phase7-results.json", dict(controller=rows, cli=[mixed, approval, *concurrent]))
    summary = dict(status="passed", controller_cases=len(rows), budget_traces=checked,
                   parallel=3, cli_overlap_seconds=overlap, cases=[mixed, approval])
    write_atomic(ROOT/"test-results/phase7-summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
