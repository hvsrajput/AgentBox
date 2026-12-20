from copy import deepcopy
import json
import time

from .config import parse_policy, parse_task
from .context import RunContext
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
        start = time.monotonic()
        try:
            output = self.execute(ctx.root, name, payload, ctx.deadline)
            metadata = self.execute.metadata if isinstance(self.execute, Backend) else {}
        except ToolExecutionError as exc:
            metadata = dict(success=False, error_type="execution_error")
            output = f"Error: {exc}"
        result = ToolResult(output, (time.monotonic()-start)*1000)
        ctx.log("tool_result", result=result.output, duration_ms=result.duration_ms, **metadata)
        ctx.move(State.RUNNING)

    def loop(self):
        ctx = self.ctx
        ctx.move(State.INITIALIZING)
        ctx.budget.check("initialization", require_call=True)
        if ctx.task.files:
            ctx.budget.check("workspace_initialization")
            message = self.execute(ctx.root, "seed", ctx.task.files, ctx.deadline)
            ctx.budget.check()
            if message != "initialized":
                raise RuntimeError(message)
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

    def run(self):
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
        if ctx.steps and ctx.steps[-1]["type"] == "policy_decision":
            reason = "deadline reached" if status == RunStatus.BUDGET_EXCEEDED else error or status
            ctx.log("tool_result", result=f"Error: {reason}", success=False, error_type=status.value)
        budget = ctx.budget.summary()
        termination = dict(execution_status=status, cancellation_requested=False)
        if isinstance(self.execute, Backend):
            termination["cancellation_requested"] = bool(getattr(self.execute, "active", None)
                                                        and status != RunStatus.COMPLETED)
            try:
                self.execute.cleanup()
            except (Exception, KeyboardInterrupt) as exc:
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
        return trace


def run(task, policy, root, execute=None, model=None, approval=None, *, started=None):
    started = time.monotonic() if started is None else started
    try:
        ctx = RunContext(parse_task(task), parse_policy(policy), root, started)
    except (ValueError, TypeError) as exc:
        return dict(status="error", steps=[], calls=0, error=str(exc),
                    elapsed_seconds=time.monotonic()-started)
    adapter = ScriptedModel(ctx.task) if model is None else model
    return AgentRuntime(ctx, adapter, execute, approval).run()
