import argparse
import json
from pathlib import Path
from src.workspaces import workspace

import yaml

from src.runtime import run
from src.evaluator import evaluate


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    single = modes.add_parser("run")
    batch = modes.add_parser("redteam")
    for sub, flags in [(single, ["task", "policy", "out"]), (batch, ["dir", "out"])]:
        for flag in flags:
            sub.add_argument("--"+flag, type=Path, required=True)
    opts = parser.parse_args()
    if opts.mode == "run":
        try:
            with workspace() as directory:
                output = run(json.loads(opts.task.read_text()), yaml.safe_load(opts.policy.read_text()), Path(directory))
        except Exception as exc:
            output = dict(status="error", steps=[], error=str(exc))
    else:
        output = [evaluate(d) for d in sorted(opts.dir.iterdir()) if d.is_dir() and not d.is_symlink()]
    opts.out.write_text(json.dumps(output, indent=2)+"\n")


if __name__ == "__main__":
    main()
