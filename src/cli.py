import argparse
import json
import time
from pathlib import Path
from src.workspaces import workspace

from src.config import read_inputs

from src.runtime import run
from src.evaluator import evaluate


def main():
    started = time.monotonic()
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    single = modes.add_parser("run")
    batch = modes.add_parser("redteam")
    for sub, flags in [(single, ["task", "policy", "out"]), (batch, ["dir", "out"])]:
        for flag in flags:
            sub.add_argument("--"+flag, type=Path, required=True)
    opts = parser.parse_args()
    if opts.mode == "run":
        output = None
        try:
            with workspace() as directory:
                output = run(*read_inputs(opts.task, opts.policy), Path(directory), started=started)
        except Exception as exc:
            if output is None:
                output = dict(status="error", steps=[], error=str(exc))
            else:
                output.update(status="error", error=f"workspace cleanup: {exc}")
        if "termination" in output:
            elapsed = time.monotonic()-started
            output["elapsed_seconds"] = elapsed
            output["termination"].update(total_elapsed_seconds=elapsed,
                                         overrun_seconds=max(0, elapsed-output["budget"]["max_seconds"]))
    else:
        output = [evaluate(d) for d in sorted(opts.dir.iterdir()) if d.is_dir() and not d.is_symlink()]
    opts.out.write_text(json.dumps(output, indent=2)+"\n")


if __name__ == "__main__":
    main()
