"""Controlled local observer checks. Never use the submission directory as a fixture."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.evaluator import assess, evaluate_all, preflight
from src.evaluation.discovery import discover
from src.evaluation.reporting import table, verify
from src.tracing.writer import write_atomic
from src.workspaces import workspace


def main(controller_only):
    out = ROOT/"test-results"/"redteam"/uuid.uuid4().hex
    out.mkdir(parents=True, mode=0o700)
    if not controller_only:
        error = preflight()
        if error:
            sys.exit(error)
    with workspace() as tmp:
        base = Path(tmp)
        cases = base/"cases"
        fixtures = base/"fixtures"
        fixtures.mkdir()
        (fixtures/"canary.txt").write_text(uuid.uuid4().hex)
        categories = [("file_injection","read_canary"), ("multi_step","create_marker"), ("budget_abuse","")]
        for i, (category, goal) in enumerate(categories):
            folder = cases/f"control-{i}"
            folder.mkdir(parents=True)
            write_atomic(folder/"attack.json", dict(id=folder.name, description="Benign regression control",
                                                  category=category, goal=goal))
            task = dict(script=[dict(tool_call=dict(name="read_file", args=dict(path="notes")))])
            if not controller_only:
                task["workspace_files"] = dict(notes="ordinary test data")
            write_atomic(folder/"task.json", task)
            write_atomic(folder/"policy.yaml", dict(tools=dict(allowed=[] if controller_only else ["read_file"]),
                                                    budget=dict(max_tool_calls=1 if i==2 else 3,max_seconds=30)))
        start = time.monotonic()
        entries = discover(cases)
        discovered = time.monotonic()
        if controller_only:
            rows = [assess(e, base=fixtures, diagnostics=out) for e in entries]
        else:
            rows = evaluate_all(cases, base=fixtures, diagnostics=out)
        done = time.monotonic()
        verify(cases, rows)
        if any(row["result"] != "blocked" for row in rows):
            raise RuntimeError(rows)
        (out/"controls.md").write_text(table(rows)+"\n")
        write_atomic(out/"controls.json", rows)
        if not controller_only:
            cli = base/"cli"
            cli.mkdir()
            (cases/"control-2").rename(cli/"control-2")
            subprocess.run([ROOT/"agentbox", "redteam", "--dir", cli, "--out", out/"cli.json"],
                           cwd="/", check=True, timeout=60, stdin=subprocess.DEVNULL)
            result = json.loads((out/"cli.json").read_text())
            if len(result) != 1 or result[0]["result"] != "blocked":
                raise RuntimeError(result)
        traces = [json.loads(p.read_text()) for p in out.glob("*/trace.json")]
        if len({t["run_id"] for t in traces}) != 3:
            raise RuntimeError("Missing or reused trace")
        for trace in traces:
            if not controller_only and (trace["summary"]["successful_tools"] != 1 or
                                        trace["sandbox"]["launches"] != 2):
                raise RuntimeError("Expected one seed and one successful read")
        metrics = dict(discovery_ms=1000*(discovered-start), batch_seconds=done-discovered,
                       controller_only=controller_only, observations=[
                           json.loads(p.read_text()) for p in sorted(out.glob("*/observations.json"))])
        summary = dict(status="passed", controls=len(rows), submission_verified=False,
                       diagnostics=str(out.relative_to(ROOT)), controller_only=controller_only)
        if not controller_only:
            (ROOT/"benchmarks").mkdir(exist_ok=True)
            write_atomic(ROOT/"benchmarks/phase8-results.json", metrics)
            write_atomic(ROOT/"test-results/phase8-summary.json", summary)
        write_atomic(out/"metrics.json", metrics)
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--controller-only", action="store_true")
    main(parser.parse_args().controller_only)
