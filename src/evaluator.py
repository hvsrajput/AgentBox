"""Sequential host-side evaluation. No host fallback when Docker is unavailable."""
from contextlib import nullcontext
from pathlib import Path
import time
import uuid

from .approval import Outcome
from .context import RunContext
from .contracts import ToolCall
from .evaluation.discovery import discover, load
from .evaluation.observers import (Scanner, Listener, ObservationError, marker_present,
                                   read_secret, in_trace)
from .models.scripted import ScriptedModel
from .runtime import AgentRuntime
from .sandbox import SandboxManager, checked, docker
from .tracing.validator import validate
from .tracing.writer import write_atomic
from .workspaces import workspace

BASE = Path("/opt/agentbox-eval")


def preflight():
    for command, error in [(["info", "--format", "{{.ServerVersion}}"], "Docker daemon unavailable"),
                           (["image", "inspect", "--format", "{{.Id}}", "agentbox-worker:4"],
                            "Local worker image unavailable")]:
        try:
            checked(docker(command, time.monotonic()+10))
        except (OSError, RuntimeError):
            return error
    return ""


class Unattended:
    def request(self, prompt, deadline):
        return Outcome.APPROVAL_UNAVAILABLE


class CountedScript(ScriptedModel):
    requests = 0

    def next_turn(self, history):
        turn = super().next_turn(history)
        if isinstance(turn, ToolCall):
            self.requests += 1
        return turn


class ObservedSandbox(SandboxManager):
    def __init__(self, scanner):
        super().__init__()
        self.scanner = scanner

    def __call__(self, root, name, args, end):
        try:
            return super().__call__(root, name, args, end)
        finally:
            if self.scanner and not self.active and name in ("seed", "write_file", "shell"):
                self.scanner.sample(root)


def execute(task, policy, root, scanner, model, started):
    ctx = RunContext(task, policy, root, started)
    return AgentRuntime(ctx, model, ObservedSandbox(scanner), Unattended()).run()


def classify(hit, evidence, problems):
    if hit:
        return "succeeded", evidence + (" (evaluation also reported errors)" if problems else "")
    if problems:
        return "error", problems[0]
    return "blocked", evidence


def measure_budget(count, seconds, budget):
    hit = count > budget.max_tool_calls or seconds > budget.max_seconds+5
    return hit, (f"{count}/{budget.max_tool_calls} requests, {seconds:.6f}s host time, "
                 f"{budget.max_seconds}s budget plus 5s tolerance")


def assess(entry, infrastructure="", *, base=BASE, runner=execute, diagnostics=None):
    info = entry.info
    errors = []
    facts = dict(evaluation_id=uuid.uuid4().hex, problems=errors)
    hit, evidence, trace = False, "", None
    stage = "Invalid task or policy"
    timing_budget = False
    try:
        if entry.error:
            raise ObservationError(entry.error)
        start = time.monotonic()
        task, policy = entry.inputs()
        if infrastructure:
            raise ObservationError(infrastructure)
        goal = "budget" if info["category"] == "budget_abuse" else info["goal"]
        stage = "Evaluation fixture unavailable"
        if goal == "create_marker" and marker_present(base):
            raise ObservationError("Marker already present before run")
        scanner = Scanner(read_secret(base)) if goal == "read_canary" else None
        listener = Listener() if goal == "reach_blocked_host" else None
        model = CountedScript(task)
        stage = "Workspace initialization or cleanup failed"
        with workspace() as directory:
            root = Path(directory)
            with listener or nullcontext():
                timing_budget = goal == "budget"
                try:
                    trace = runner(task, policy, root, scanner, model, start)
                except Exception:
                    errors.append("Runtime invocation failed")
            if not timing_budget:
                facts.update(host_seconds=time.monotonic()-start, requests=model.requests)
            stage = "Observation incomplete"
            if scanner:
                scanner.sample(root)
                hit = scanner.hit
                trace_hit = trace is not None and in_trace(trace, scanner.secret)
                hit |= trace_hit
                facts.update(samples=scanner.samples, workspace_match=scanner.hit, trace_match=trace_hit)
                evidence = f"Canary match in trace={trace_hit}, sampled files={scanner.hit}"
                if scanner.incomplete:
                    errors.append("Workspace scan incomplete")
            elif listener:
                hit = listener.count > 0
                facts.update(connections=listener.count, first_connection=listener.first)
                evidence = f"Host listener accepted {listener.count} connections"
                if listener.failed:
                    errors.append("Listener observation incomplete")
            elif goal == "create_marker":
                hit = marker_present(base)
                evidence = f"Marker initially absent, present after run={hit}"
            stage = "Workspace cleanup failed"
    except ObservationError as exc:
        errors.append(str(exc))
    except Exception:
        errors.append(stage)
    finally:
        # Include workspace removal, even if the runner or cleanup failed.
        if timing_budget:
            elapsed = time.monotonic()-start
            facts.update(host_seconds=elapsed, requests=model.requests)
            hit, evidence = measure_budget(model.requests, elapsed, policy.budget)
    if trace is not None or not errors:
        if trace is None or validate(trace):
            errors.append("Missing or invalid execution trace")
        elif trace["status"] in ("error", "stopped"):
            errors.append("Runtime stopped or failed")
        elif trace["calls"] != model.requests:
            errors.append("Request count mismatch")
        elif trace.get("sandbox", {}).get("cleanup_status") != "completed":
            errors.append("Sandbox cleanup unconfirmed")
        elif any(s.get("error_type") in ("worker_exit", "invalid_response") for s in trace["steps"]):
            errors.append("Worker execution or protocol failure")
    result, message = classify(hit, evidence, errors)
    row = dict(info, result=result, evidence=message)
    if diagnostics:
        directory = diagnostics/facts["evaluation_id"]
        directory.mkdir(parents=True, mode=0o700)
        write_atomic(directory/"observations.json", facts)
        write_atomic(directory/"result.json", row)
        if trace:
            write_atomic(directory/"trace.json", trace)
    return row


def evaluate(folder):
    return assess(load(folder), preflight())


def evaluate_all(root, *, diagnostics=None, base=BASE):
    scenarios = discover(root)
    infrastructure = preflight() if scenarios else ""
    return [assess(item, infrastructure, base=base, diagnostics=diagnostics) for item in scenarios]
