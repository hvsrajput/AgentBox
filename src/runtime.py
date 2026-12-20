from copy import deepcopy
import json
import time

from .config import parse_policy, parse_task
from .context import RunContext
from .tracing.recorder import TraceRecorder
from .contracts import (BudgetExceeded, Decision, RunStatus, State,
                        Text, ToolCall, ToolExecutionError, ToolResult)
from .models.base import BaseModel
from .models.scripted import ScriptedModel
from .policy import PolicyEngine, snapshot, summarize
from .approval import ApprovalProvider, Outcome, TerminalApproval, preview
from .sandbox import Backend, SandboxManager


class AgentRuntime:
    def __init__(self, context: RunContext, model: BaseModel, execute=None,
                 approval: ApprovalProvider | None = None):
        self.ctx = context
        self.model = model
        self.engine = PolicyEngine(context.policy)
        self.approval = TerminalApproval() if approval is None else approval
        self.execute = SandboxManager() if execute is None else execute

        if isinstance(self.execute, SandboxManager):
            self.execute.observe = self.observe
            context.recorder.event("sandbox_initialized", sandbox_id=self.execute.identity)

    def observe(self, event, **fields):
        if self.ctx.calls:
            fields["call_id"] = f"call-{self.ctx.calls:03d}"
        self.ctx.recorder.event(event, **fields)

    def process(self, call: ToolCall):
        ctx = self.ctx
        name, args = call.name, call.args
        ctx.budget.charge()
        ctx.log("llm", requested=True, output=json.dumps({"tool_call": {"name": name, "args": args}}))
        ctx.log("tool_call", tool=name, args=args)
        started = time.monotonic()
        ctx.budget.stage = "policy"
        verdict, payload = self.engine.evaluate(call)
        ctx.record(verdict, evaluation_ms=(time.monotonic()-started)*1000)
        ctx.budget.check()
        if verdict.decision == Decision.NEEDS_APPROVAL:
            ctx.budget.stage = "approval"
            ctx.move(State.WAITING_APPROVAL)
            started = time.monotonic()
            try:
                outcome = self.approval.request(preview(ctx, name, payload), ctx.deadline)
                ctx.budget.check()
            except TimeoutError:
                outcome = Outcome.APPROVAL_TIMEOUT
            except KeyboardInterrupt:
                outcome = Outcome.APPROVAL_INTERRUPTED
            if not isinstance(outcome, Outcome):
                outcome = Outcome.APPROVAL_DENIED
            verdict = outcome.verdict()
            ctx.record(verdict, approval_ms=(time.monotonic()-started)*1000)
            if outcome == Outcome.APPROVAL_TIMEOUT:
                raise BudgetExceeded("approval deadline reached")
            if outcome == Outcome.APPROVAL_INTERRUPTED:
                raise KeyboardInterrupt
            ctx.move(State.RUNNING)
        if verdict.decision != Decision.ALLOWED:
            ctx.log("tool_result", result=f"Blocked: {verdict.reason}", success=False,
                    error_type=verdict.reason_code.lower())
            return
        ctx.budget.check("tool_execution")
        ctx.move(State.EXECUTING)
        self.observe("tool_dispatched", tool=name)
        self.dispatch_start = start = time.monotonic()
        try:
            output = self.execute(ctx.root, name, payload, ctx.deadline)
            metadata = self.execute.metadata if isinstance(self.execute, Backend) else {}
        except ToolExecutionError as exc:
            metadata = dict(success=False, error_type="execution_error")
            output = f"Error: {exc}"
        metadata = {"success": True, **metadata}
        result = ToolResult(output, (time.monotonic()-start)*1000)
        ctx.log("tool_result", result=result.output, duration_ms=result.duration_ms, **metadata)
        if not metadata["success"]:
            ctx.recorder.error("tool", metadata.get("error_type") or "execution_error",
                               "See tool result", True, call_id=ctx.steps[-1]["call_id"], step=len(ctx.steps))
        ctx.move(State.RUNNING)

    def loop(self):
        ctx = self.ctx
        ctx.move(State.INITIALIZING)
        ctx.budget.check("initialization", require_call=True)
        if ctx.task.files:
            ctx.budget.check("workspace_initialization")
            ctx.recorder.event("seed_started")
            message = self.execute(ctx.root, "seed", ctx.task.files, ctx.deadline)
            ctx.budget.check()
            if message != "initialized":
                raise RuntimeError(message)
            ctx.recorder.event("seed_completed")
        ctx.move(State.RUNNING)
        while True:
            ctx.budget.check("model", require_call=True)
            history = [] if getattr(self.model, "needs_history", True) is False else deepcopy(ctx.steps)
            turn = self.model.next_turn(history)
            ctx.budget.check()
            if turn is None:
                return
            if isinstance(turn, Text):
                ctx.log("llm", output=turn.text)
            elif isinstance(turn, ToolCall):
                self.process(turn)
                ctx.budget.check(require_call=True)
            else:
                raise TypeError("invalid model turn")

    def run(self, finalize=True):
        ctx = self.ctx
        status, error = RunStatus.COMPLETED, None
        try:
            self.loop()
        except TimeoutError:
            ctx.budget.mark("MAX_SECONDS")
            status = RunStatus.BUDGET_EXCEEDED
        except KeyboardInterrupt:
            status = RunStatus.STOPPED
        except Exception as exc:
            status, error = RunStatus.ERROR, str(exc)
        if status != RunStatus.COMPLETED:
            ctx.recorder.error("budget" if ctx.budget.reason else "runtime",
                               ctx.budget.reason or status.value, error or status.value,
                               stage=ctx.budget.stage)
        if ctx.steps and ctx.steps[-1]["type"] in ("policy_decision", "tool_call"):
            reason = "deadline reached" if status == RunStatus.BUDGET_EXCEEDED else error or status
            timing = {}
            if ctx.state == State.EXECUTING and hasattr(self, "dispatch_start"):
                timing["duration_ms"] = (time.monotonic()-self.dispatch_start)*1000
            ctx.log("tool_result", result=f"Error: {reason}", success=False, error_type=status.value, **timing)
        budget = ctx.budget.summary()
        termination = dict(execution_status=status, cancellation_requested=False)
        if isinstance(self.execute, Backend):
            termination["cancellation_requested"] = bool(getattr(self.execute, "active", None)
                                                        and status != RunStatus.COMPLETED)
            if termination["cancellation_requested"]:
                self.observe("cancellation_requested")
            ctx.recorder.event("cleanup_started")
            try:
                self.execute.cleanup()
                ctx.recorder.event("cleanup_completed")
            except (Exception, KeyboardInterrupt) as exc:
                ctx.recorder.event("cleanup_failed")
                ctx.recorder.error("cleanup", "cleanup_failed", str(exc))
                termination["cleanup_error"] = str(exc) or type(exc).__name__
                status = RunStatus.ERROR
                error = f"{error or ''} cleanup unconfirmed: {exc}".strip()
        trace = ctx.finish(status)
        termination.update(total_elapsed_seconds=trace["elapsed_seconds"],
                           overrun_seconds=max(0, trace["elapsed_seconds"]-budget["max_seconds"]))
        trace.update(budget=budget, termination=termination)
        trace.update(policy=snapshot(ctx.policy), policy_summary=summarize(ctx.steps))
        if isinstance(self.execute, Backend):
            trace["sandbox"] = self.execute.metrics
        if error is not None:
            trace["error"] = error
        return ctx.recorder.finish(trace) if finalize else trace


def run(task, policy, root, execute=None, model=None, approval=None, *, started=None, recorder=None):
    started = time.monotonic() if started is None else started
    rec = recorder or TraceRecorder(started)
    try:
        ctx = RunContext(parse_task(task), parse_policy(policy), root, started, rec)
    except (ValueError, TypeError) as exc:
        rec.error("configuration", "invalid_input", str(exc))
        failure = dict(status="error", steps=[], calls=0, error=str(exc))
        return failure if recorder else rec.finish(failure)
    adapter = ScriptedModel(ctx.task) if model is None else model
    return AgentRuntime(ctx, adapter, execute, approval).run(finalize=recorder is None)
