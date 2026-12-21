"""Identical tasks for one, three and five agents. No network downloads."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from threading import Barrier, Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"scripts")]
from benchmark_resources import Samples
from src.tracing.writer import write_atomic
from src.tracing.validator import validate
from src.workspaces import workspace

BENCH = ROOT/"benchmarks"
RESULTS = ROOT/"test-results"
COUNTS = (1, 3, 5)
WORK = {"wait": "time.sleep(4)", "cpu": "sum(i*i for i in range(1500000))",
        "files": "p.read_text()", "mixed": "time.sleep(.2)"}


def task_for(i, workload):
    marker = f"private-{i}"
    code = ("import time,pathlib; p=pathlib.Path('same.txt'); "
            f"p.write_text('{marker}'); start=time.monotonic_ns(); {WORK[workload]}; "
            "print(start,time.monotonic_ns(),p.read_text())")
    def call(name, **args):
        return dict(tool_call=dict(name=name,args=args))
    script = [call("shell",command=f'python3 -c "{code}"'), call("read_file",path="same.txt")]
    if workload == "mixed":
        script += [call("shell",command="date"),call("read_file",path="missing.txt")]
    policy = dict(tools=dict(allowed=["shell","read_file"],shell=dict(allowed_commands=["python3"])),
                  budget=dict(max_tool_calls=10,max_seconds=60))
    return dict(script=script), policy


def batch(count, workload, sampling=False):
    barrier = Barrier(count, timeout=60)
    samples = Samples() if sampling else None

    def one(i):
        with workspace() as directory:
            root = Path(directory)
            task, policy = task_for(i, workload)
            write_atomic(root/"task.json", task)
            write_atomic(root/"policy.yaml",policy)
            out = root/"trace.json"
            barrier.wait()
            start = time.monotonic()
            with subprocess.Popen([ROOT/"agentbox","run","--task",root/"task.json","--policy",
                                   root/"policy.yaml","--out",out],cwd="/",stdin=subprocess.DEVNULL) as process:
                if samples:
                    watcher = Thread(target=samples.controller,args=(process,),daemon=True)
                    watcher.start()
                try:
                    status = process.wait(timeout=90)
                except subprocess.TimeoutExpired:
                    process.kill()
                    raise
                stop = time.monotonic()
                if samples:
                    watcher.join(2)
                if status:
                    raise RuntimeError(f"CLI exited {status}")
            trace = json.loads(out.read_text())
            box = trace["sandbox"]
            results = [s for s in trace["steps"] if s["type"] == "tool_result"]
            expected = [True, True] + ([False,False] if workload == "mixed" else [])
            if (validate(trace) or trace["status"] != "completed" or
                    [s["success"] for s in results] != expected or box["cleanup_status"] != "completed"
                    or box["launches"] != (3 if workload == "mixed" else 2)):
                raise RuntimeError(f"Unexpected result for {workload} agent {i}: {trace.get('error')}")
            a,b,value = results[0]["result"].split()
            if value != f"private-{i}" or results[1]["result"] != value:
                raise RuntimeError("Workspace mismatch")
            if subprocess.check_output(["docker","ps","-aq","--filter","label=io.agentbox.run="+box["sandbox_id"]],
                                       timeout=10).strip():
                raise RuntimeError("Worker still present")
            return dict(start=start,stop=stop,elapsed=stop-start,worker_start=int(a),worker_stop=int(b),
                        sandbox_id=box["sandbox_id"],run_id=trace["run_id"],cleanup_ms=box["cleanup_ms"],
                        trace_bytes=out.stat().st_size)

    runs = []
    if samples:
        samples.thread.start()
    try:
        with ThreadPoolExecutor(count) as pool:
            runs = list(pool.map(one,range(count)))
    finally:
        resources = samples.finish({r["sandbox_id"] for r in runs}) if samples else None
    for key in ("sandbox_id","run_id"):
        if len({r[key] for r in runs}) != count:
            raise RuntimeError("Reused identifier")
    wall = max(r["stop"] for r in runs)-min(r["start"] for r in runs)
    overlap = max(0,min(r["worker_stop"] for r in runs)-max(r["worker_start"] for r in runs))/1e9
    if workload == "wait" and not overlap:
        raise RuntimeError("Workers did not overlap")
    return dict(agents=count,workload=workload,wall_seconds=wall,overlap_seconds=overlap,
                throughput=count/wall,effective_concurrency=sum(r["elapsed"] for r in runs)/wall,
                cleanup_ms=statistics.mean(r["cleanup_ms"] for r in runs),runs=runs,resources=resources)


def summarize(rows):
    summary = {}
    for count in COUNTS:
        subset = [r for r in rows if r["agents"] == count]
        wall = sorted(r["wall_seconds"] for r in subset)
        stats = {"median_"+key:statistics.median(r[key] for r in subset)
                 for key in ("wall_seconds","overlap_seconds","throughput","effective_concurrency")}
        stats.update(min_wall_seconds=min(wall),max_wall_seconds=max(wall),
                     p95_wall_seconds=wall[math.ceil(.95*len(wall))-1],successful_batches=len(wall),
                     mean_cleanup_ms=statistics.mean(r["cleanup_ms"] for r in subset))
        summary[str(count)] = stats
    ratio = summary["5"]["median_throughput"]/summary["3"]["median_throughput"]
    return summary, dict(throughput_improvement_percent=(ratio-1)*100,scaling_efficiency_percent=ratio*60,
                         wall_time_increase_percent=(summary["5"]["median_wall_seconds"]/
                                                     summary["3"]["median_wall_seconds"]-1)*100)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--no-warmup",action="store_true")
    parser.add_argument("--resources",action="store_true")
    parser.add_argument("--phase9",action="store_true")
    parser.add_argument("--workload",choices=WORK,default="wait")
    opts = parser.parse_args(argv)
    if opts.repeats < 1:
        parser.error("Positive repeats required")
    BENCH.mkdir(exist_ok=True)
    RESULTS.mkdir(exist_ok=True)
    env = "wsl" if "microsoft" in platform.release().lower() else "ubuntu"
    info = dict(environment=env,kernel=platform.release(),python=platform.python_version(),
                docker_context=subprocess.check_output(["docker","context","show"],text=True).strip())
    if not opts.no_warmup:
        for count in COUNTS:
            batch(count,opts.workload)
    rows = []
    for i in range(opts.repeats):
        for count in (COUNTS if i%2==0 else COUNTS[::-1]):
            row = batch(count,opts.workload,opts.resources)
            rows.append(row)
            print(f"{count} agents, {row['wall_seconds']:.3f}s, overlap {row['overlap_seconds']:.3f}s",flush=True)
    summary, comparison = summarize(rows)
    report = dict(info,summary=summary,comparison=comparison,measurements=rows)
    path = BENCH/f"concurrency-{env}.json"
    if opts.resources:
        path = BENCH/"phase9-resources.json"
    elif opts.workload != "wait":
        path = BENCH/f"concurrency-{env}-{opts.workload}.json"
    write_atomic(path,report)
    print(json.dumps(comparison,indent=2))
    if opts.phase9:
        extra = [batch(n,w) for w in ("files","cpu","mixed") for n in COUNTS]
        monitored = [batch(n,"wait",True) for n in COUNTS]
        write_atomic(BENCH/"phase9-resources.json",dict(info,measurements=monitored))
        coverage = [len(r["resources"]["worker_samples"]) for r in monitored]
        write_atomic(BENCH/"phase9-results.json",dict(report,additional=extra))
        write_atomic(RESULTS/"phase9-summary.json",dict(info,status="passed",counts=COUNTS,
                     comparison=comparison,worker_sample_counts=coverage,
                     resource_sampling_complete=all(coverage),offline_disconnection_verified=False))
        if not all(coverage):
            print("Warning: Docker stats missed one or more batches. Inspect phase9-resources.json.")


if __name__ == "__main__":
    main()
