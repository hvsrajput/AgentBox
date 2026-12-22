import argparse
import os
import tempfile
from src.tracing.recorder import TraceRecorder
from src.tracing.writer import write_atomic
from src.tracing.validator import validate
import time
from pathlib import Path
from src.workspaces import workspace

from src.config import read_inputs

from src.runtime import run
from src.evaluator import evaluate_all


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
    recording = None
    if opts.mode == "run":
        recorder = TraceRecorder(started)
        if os.getenv("AGENTBOX_RECORD") == "1":
            try:
                from src.observability.recording import RecorderSink
                recording = RecorderSink(recorder.run_id)
                recorder.listener = recording.submit
                recording.submit(recorder.lifecycle[0])
            except Exception:
                recording = None
        output = None
        try:
            with workspace() as directory:
                recorder.event("workspace_created")
                try:
                    task, policy = read_inputs(opts.task, opts.policy)
                except Exception as exc:
                    recorder.error("configuration", "invalid_input", str(exc))
                    output = dict(status="error", calls=0, error=str(exc))
                else:
                    if recording is not None:
                        task_label = task.get("task") if isinstance(task, dict) else None
                        limits = policy.get("budget") if isinstance(policy, dict) else None
                        cap = limits.get("max_tool_calls") if isinstance(limits, dict) else None
                        recording.submit(dict(event="observation_task",
                                              task=task_label if isinstance(task_label, str) else None,
                                              max_calls=cap if type(cap) is int and 0 <= cap < 2**63 else None))
                    output = run(task, policy, Path(directory), started=started, recorder=recorder)
            recorder.event("workspace_removed")
        except (Exception, KeyboardInterrupt) as exc:
            message = str(exc) or type(exc).__name__
            code = "workspace_cleanup_failed" if output is not None else "workspace_error"
            recorder.event(code)
            recorder.error("workspace", code, message)
            if output is None:
                output = dict(calls=0)
            output.update(status="stopped" if isinstance(exc, KeyboardInterrupt) else "error", error=message)
        recorder.finish(output)
        issues = validate(output)
        if issues:
            output["validation_errors"] = issues
            output["status"] = "error"
            output["lifecycle"][-1]["status"] = "error"
    else:
        try:
            with tempfile.TemporaryFile(dir=opts.out.parent):
                pass
            output = evaluate_all(opts.dir)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"Cannot start evaluation: {exc}\n")
    try:
        write_atomic(opts.out, output)
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(1, f"Cannot save output: {exc}\n")
    finally:
        if recording is not None:
            recording.finish(output)
    if opts.mode == "run" and issues:
        parser.exit(1, "Trace validation failed. See validation_errors in output.\n")


if __name__ == "__main__":
    main()
