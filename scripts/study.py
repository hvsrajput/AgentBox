"""Measure the five defensive profiles through the real Docker CLI."""

import argparse
import json
import math
import platform
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import profile_suite as suite
from scripts.benchmark_resources import Samples
from src.tracing.writer import write_atomic

CASES = {args[0]: args for args in suite.fixtures()}
NAMES = [*CASES, "workspaces"]
OUT = ROOT / "test-results" / "studies"


def batch(folder, name, count):
    if name == "workspaces":
        result = suite.parallel(folder, count)
        rows = result["runs"]
    else:
        ready = Barrier(count, timeout=30)

        def one(i):
            base = folder / str(i)
            base.mkdir()
            ready.wait()
            return suite.single(base, *CASES[name])

        with ThreadPoolExecutor(count) as pool:
            rows = list(pool.map(one, range(count)))
        result = {"runs": rows}
    for key in ("run_id", "sandbox_id"):
        suite.check(len({r[key] for r in rows}) == count, "Duplicate " + key)
    starts = [r["cli_start"] for r in rows]
    stops = [r["cli_stop"] for r in rows]
    wall = max(stops) - min(starts)
    overlap = min(stops) - max(starts)
    suite.check(overlap > 0, "CLI runs did not overlap")
    result.update(
        batch_seconds=wall, agents_per_second=count / wall, cli_overlap_seconds=overlap
    )
    return result


def summarize(rows):
    summary = {}
    for key in sorted({r["case"] for r in rows}):
        group = [r for r in rows if r["case"] == key]
        good = [r for r in group if r["passed"]]
        times = sorted(r["batch_seconds"] for r in good)
        samples = [s for r in good for s in r["worker_samples"]]
        stats = {
            "passed": len(good),
            "total": len(group),
            "worker_samples": len(samples),
            "mean_sample_cpu_percent": statistics.mean(
                s["cpu_percent"] for s in samples
            )
            if samples
            else None,
        }
        if times:
            stats.update(
                median_s=statistics.median(times),
                mean_s=statistics.mean(times),
                p95_s=times[math.ceil(0.95 * len(times)) - 1],
                stdev_s=statistics.stdev(times) if len(times) > 1 else None,
                median_agents_s=statistics.median(r["agents_per_second"] for r in good),
            )
        summary[key] = stats
    return summary


def run(args):
    env = "wsl" if "microsoft" in platform.release().lower() else "native"
    suite.check(
        suite.docker("info", "--format", "{{.OSType}}") == "linux",
        "Linux Docker required",
    )
    image = suite.docker("image", "inspect", "--format", "{{.Id}}", "agentbox-worker:4")
    OUT.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix=env + "-", dir=OUT))
    target = base / "report.json"
    print("Report", target, flush=True)
    plan = list(product(args.scenarios, args.agents))
    rows = []
    report = {
        "environment": env,
        "kernel": platform.release(),
        "os": platform.freedesktop_os_release()["PRETTY_NAME"],
        "python": platform.python_version(),
        "image": image,
        "context": suite.docker("context", "show"),
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "repeats": args.repeats,
        "sampling": not args.no_stats,
        "status": "running",
        "batches": rows,
    }
    for rep in range(1, args.repeats + 1):
        for name, n in plan if rep % 2 else reversed(plan):
            key = f"{name}-{n}"
            folder = base / f"{rep:02}-{key}"
            folder.mkdir()
            row = {"case": key, "repeat": rep, "passed": False, "worker_samples": []}
            sampler = None if args.no_stats else Samples()
            if sampler:
                sampler.thread.start()
            try:
                row.update(batch(folder, name, n))
                row["passed"] = True
            except (
                ValueError,
                RuntimeError,
                KeyError,
                TypeError,
                OSError,
                subprocess.SubprocessError,
            ) as exc:
                row["error"] = repr(exc)
            finally:
                if sampler:
                    sample = sampler.finish(
                        {r["sandbox_id"] for r in row.get("runs", [])}
                    )
                    row.update(
                        worker_samples=sample["worker_samples"],
                        missed_polls=sample["missed_polls"],
                    )
            rows.append(row)
            print(
                rep,
                key,
                "PASS" if row["passed"] else "FAIL",
                row.get("error", row.get("batch_seconds")),
                flush=True,
            )
            report["summary"] = summarize(rows)
            write_atomic(target, report)
    report["status"] = "passed" if all(r["passed"] for r in rows) else "failed"
    write_atomic(target, report)
    write_atomic(OUT / f"{env}.json", report)
    print("Saved", OUT / f"{env}.json", report["status"])
    return int(report["status"] != "passed")


def compare(paths):
    a, b = [json.loads(p.read_text()) for p in paths]
    for r, env in zip((a, b), ("wsl", "native")):
        suite.check(
            r["environment"] == env and r["status"] == "passed",
            f"Expected completed passing {env} report",
        )
    for key in ("commit", "sampling", "repeats"):
        suite.check(a[key] == b[key], "Mismatched " + key)
    suite.check(a["summary"].keys() == b["summary"].keys(), "Mismatched scenarios")
    if a["image"] != b["image"]:
        print(
            "Worker image IDs differ. Check build inputs before interpreting results.",
            file=sys.stderr,
        )
    print(
        "case,wsl_median_s,native_median_s,native_time_change_pct,wsl_p95_s,native_p95_s,wsl_agents_s,native_agents_s"
    )
    for key, x in a["summary"].items():
        y = b["summary"][key]
        change = 100 * (y["median_s"] / x["median_s"] - 1)
        print(
            key,
            *(
                round(v, 4)
                for v in (
                    x["median_s"],
                    y["median_s"],
                    change,
                    x["p95_s"],
                    y["p95_s"],
                    x["median_agents_s"],
                    y["median_agents_s"],
                )
            ),
            sep=",",
        )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    p = modes.add_parser("run")
    p.add_argument("--repeats", type=int, default=10)
    p.add_argument(
        "--agents", type=int, nargs="+", choices=[1, 3, 5], default=[1, 3, 5]
    )
    p.add_argument("--scenarios", nargs="+", choices=NAMES, default=NAMES)
    p.add_argument("--no-stats", action="store_true")
    modes.add_parser("compare").add_argument("reports", nargs=2, type=Path)
    opts = parser.parse_args()
    try:
        if opts.mode == "run":
            suite.check(opts.repeats > 0, "Use a positive repeat count")
            for values in (opts.agents, opts.scenarios):
                suite.check(len(set(values)) == len(values), "Duplicate selection")
            sys.exit(run(opts))
        sys.exit(compare(opts.reports))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Study failed: {exc}\n")
