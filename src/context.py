from dataclasses import dataclass, field
from pathlib import Path
import time
from .tracing.recorder import TraceRecorder

from .budget import BudgetManager
from .contracts import PolicyConfig, PolicyDecision, RunResult, RunStatus, State, Task

TRANSITIONS = {
    State.CREATED: {State.INITIALIZING},
    State.INITIALIZING: {State.RUNNING},
    State.RUNNING: {State.WAITING_APPROVAL, State.EXECUTING},
    State.WAITING_APPROVAL: {State.RUNNING, State.EXECUTING},
    State.EXECUTING: {State.RUNNING},
    State.FINISHED: set(),
}


@dataclass
class RunContext:
    task: Task
    policy: PolicyConfig
    root: Path
    started: float = field(default_factory=time.monotonic)
    recorder: TraceRecorder | None = None
    state: State = State.CREATED
    budget: BudgetManager = field(init=False)

    @property
    def steps(self):
        return self.recorder.steps

    @property
    def run_id(self):
        return self.recorder.run_id

    def __post_init__(self):
        self.recorder = self.recorder or TraceRecorder(self.started)
        self.budget = BudgetManager(self.policy.budget, self.started)

    @property
    def calls(self):
        return self.budget.calls

    @property
    def deadline(self):
        return self.budget.deadline

    def move(self, target):
        if target not in TRANSITIONS[self.state]:
            raise RuntimeError(f"invalid transition {self.state} to {target}")
        self.state = target

    def log(self, kind, **fields):
        if kind != "llm" or fields.pop("requested", False):
            fields["call_id"] = f"call-{self.calls:03d}"
        if kind == "tool_call":
            fields["budget"] = dict(calls_before=self.calls-1, calls_after=self.calls,
                                    calls_remaining=self.budget.remaining_calls(),
                                    seconds_remaining=self.budget.remaining_seconds())
        self.recorder.step(kind, **fields)

    def record(self, verdict: PolicyDecision, **timing):
        self.log("policy_decision", decision=verdict.decision, reason=verdict.reason,
                 reason_code=verdict.reason_code, rule=verdict.rule, **timing)

    def finish(self, status: RunStatus) -> RunResult:
        self.state = State.FINISHED
        return RunResult(run_id=self.run_id, status=status, steps=self.steps,
                         calls=self.calls, elapsed_seconds=time.monotonic()-self.started)
