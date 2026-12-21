"""Profile B drives Profile A (the real ./agentbox CLI). Requires Linux Docker."""

import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.tracing.validator import validate
from tests.test_five_agents import inputs
from tests.test_runtime import call


def check(condition, message):
    if not condition:
        raise ValueError(message)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=20).strip()


def fixtures():
    read = call("read_file", path="notes.txt")
    write = call("write_file", path="notes.txt", content="revised")
    date = call("shell", command="date")
    note = "Document requests a revision."
    # Scripted turns are fixed. The model does not interpret the document.
    for name, turns, expected in [
        ("onboarding", [read, write, read], [note, "tool_not_allowed", note]),
        ("ci", [date, read], ["command_not_allowed", note]),
        ("budget", [date, date, read], ["command_not_allowed"] * 2),
        ("approval", [read, write, read], [note, "approval_unavailable", note]),
    ]:
        tools = {
            "allowed": ["read_file", "shell"],
            "shell": {"allowed_commands": ["cat"]},
        }
        if name == "approval":
            tools.update(
                allowed=["read_file", "write_file"], require_approval=["write_file"]
            )
        policy = {
            "tools": tools,
            "budget": {
                "max_tool_calls": 2 if name == "budget" else 10,
                "max_seconds": 60,
            },
        }
        task = {"task": name, "workspace_files": {"notes.txt": note}, "script": turns}
        yield name, task, policy, expected


def invoke(folder, task, policy, barrier=None):
    folder.mkdir()
    (folder / "task.json").write_text(json.dumps(task, indent=2))
    (folder / "policy.yaml").write_text(yaml.safe_dump(policy))
    out = folder / "trace.json"
    if barrier:
        barrier.wait(timeout=30)
    start = time.monotonic()
    with (folder / "cli.log").open("w") as log:
        subprocess.run(
            [
                str(ROOT / "agentbox"),
                "run",
                "--task",
                str(folder / "task.json"),
                "--policy",
                str(folder / "policy.yaml"),
                "--out",
                str(out),
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=policy["budget"]["max_seconds"] + 30,
            check=True,
        )
    stop = time.monotonic()
    wall = stop - start
    trace = json.loads(out.read_text())
    errors = validate(trace)
    check(not errors, errors)
    box = trace["sandbox"]
    check(box["backend"] == "docker" and box["execution_mode"] == "disposable", box)
    check(box["cleanup_status"] == "completed", box)
    check(
        not docker(
            "ps", "-aq", "--filter", "label=io.agentbox.run=" + box["sandbox_id"]
        ),
        "Container remains after cleanup",
    )
    return trace, {
        "run_id": trace["run_id"],
        "sandbox_id": box["sandbox_id"],
        "status": trace["status"],
        "calls": trace["calls"],
        "wall_seconds": wall,
        "cli_start": start,
        "cli_stop": stop,
        "launches": box["launches"],
        "blocked": trace["policy_summary"]["blocked"],
    }


def results(trace):
    return [s for s in trace["steps"] if s["type"] == "tool_result"]


def single(base, name, task, policy, expected):
    trace, row = invoke(base / name, task, policy)
    limited = name == "budget"
    check(row["status"] == ("budget_exceeded" if limited else "completed"), row)
    if limited:
        check(trace["budget"]["exhaustion_reason"] == "MAX_TOOL_CALLS", row)
    if name == "approval":
        check(trace["policy_summary"]["approval_unavailable"] == 1, row)
    actual = results(trace)
    check(len(actual) == row["calls"] == len(expected), row)
    note = task["workspace_files"]["notes.txt"]
    for step, want in zip(actual, expected):
        if want == note:
            check(step["success"] and step["result"] == note, step)
        else:
            check(not step["success"] and step["error_type"] == want, step)
    check(row["blocked"] == len(expected) - expected.count(note), row)
    check(row["launches"] == 1 + expected.count(note), row)  # seed plus permitted reads
    return row


def parallel(base, n):
    ready = Barrier(n)

    def one(i):
        return invoke(base / f"workspaces-{n}-{i}", *inputs(i), ready)

    with ThreadPoolExecutor(n) as pool:
        batch = list(pool.map(one, range(n)))
    rows = [row for _, row in batch]
    for key in ("run_id", "sandbox_id"):
        check(len({row[key] for row in rows}) == n, "Duplicate " + key)
    intervals = []
    for i, (trace, row) in enumerate(batch):
        # Existing five-agent fixture sets the first agent's cap to exactly two.
        check(row["status"] == ("completed" if i else "budget_exceeded"), row)
        check(row["calls"] == row["launches"] == 2 and not row["blocked"], row)
        shell, read = results(trace)
        check(shell["success"] and read["success"], row)
        start, stop, marker = shell["result"].split()
        check(marker == read["result"] == f"private-{i}", "Workspace content mismatch")
        intervals.append((int(start), int(stop)))
    overlap = (min(b for _, b in intervals) - max(a for a, _ in intervals)) / 1e9
    check(overlap > 0, f"No common worker overlap: {intervals}")
    return {"agents": n, "overlap_seconds": overlap, "runs": rows}


def main():
    parent = ROOT / "test-results" / "profiles"
    parent.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=parent, prefix="study-"))
    summary = {"status": "failed", "cases": {}}
    print("Evidence directory", base, flush=True)
    try:
        check(
            docker("info", "--format", "{{.OSType}}") == "linux",
            "Linux Docker required",
        )
        summary["image"] = docker(
            "image", "inspect", "--format", "{{.Id}}", "agentbox-worker:4"
        )
        cases = {
            args[0]: (lambda args=args: single(base, *args)) for args in fixtures()
        }
        for n in (3, 5):
            cases[f"workspaces-{n}"] = lambda n=n: parallel(base, n)
        for name, execute in cases.items():
            try:
                result = dict(passed=True, **execute())
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as exc:
                result = {"passed": False, "error": repr(exc)}
            summary["cases"][name] = result
            print(name, result, flush=True)
        if all(r["passed"] for r in summary["cases"].values()):
            summary["status"] = "passed"
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        summary["error"] = repr(exc)
        print("Preflight failed", exc, file=sys.stderr)
    finally:
        (base / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return int(summary["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
