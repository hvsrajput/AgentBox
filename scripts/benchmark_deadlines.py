"""Measure the complete CLI process against both assignment time thresholds."""
from pathlib import Path
import json
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.tracing.writer import write_atomic
from src.tracing.validator import validate
from src.workspaces import workspace


def main():
    rows = []
    target = ROOT/"benchmarks/phase9-deadlines.json"
    target.parent.mkdir(exist_ok=True)
    with workspace() as tmp:
        root = Path(tmp)
        for seconds in (0, 0.5, 1, 2, 5, 10, 30):
            args = dict(command="sleep 45")
            task = dict(script=[dict(tool_call=dict(name="shell",args=args))])
            policy = dict(tools=dict(allowed=["shell"],shell=dict(allowed_commands=["sleep"])),
                          budget=dict(max_tool_calls=3,max_seconds=seconds))
            write_atomic(root/"task.json",task)
            write_atomic(root/"policy.yaml",policy)
            out = root/f"{seconds}.json"
            start = time.monotonic()
            subprocess.run([ROOT/"agentbox","run","--task",root/"task.json","--policy",
                            root/"policy.yaml","--out",out], cwd="/", stdin=subprocess.DEVNULL,
                           check=True, timeout=seconds+30)
            elapsed = time.monotonic()-start
            trace = json.loads(out.read_text())
            box = trace["sandbox"]
            leftover = subprocess.check_output(["docker","ps","-aq","--filter",
                                                "label=io.agentbox.run="+box["sandbox_id"]],timeout=10)
            valid = (not validate(trace) and trace["status"] == "budget_exceeded"
                     and trace["budget"]["exhaustion_reason"] == "MAX_SECONDS"
                     and box["cleanup_status"] == "completed" and not leftover.strip()
                     and (seconds != 0 or box["launches"] == 0))
            row = dict(limit=seconds, wall_seconds=elapsed, internal_seconds=trace["elapsed_seconds"],
                       stage=trace["budget"]["exhaustion_stage"], cleanup_ms=box["cleanup_ms"],
                       within_five=elapsed <= seconds+5, within_thirty=elapsed <= seconds+30,
                       valid=valid)
            rows.append(row)
            write_atomic(target,rows)
            print(row, flush=True)
            if not valid or not row["within_five"]:
                sys.exit("Deadline check failed. See benchmarks/phase9-deadlines.json")


if __name__ == "__main__":
    main()
