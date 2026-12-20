from dataclasses import dataclass, field
from pathlib import Path
import time
import uuid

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
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    state: State = State.CREATED
    budget: BudgetManager = field(init=False)
    steps: list[dict] = field(default_factory=list)

    def __post_init__(self):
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
        self.steps.append(dict(step=len(self.steps)+1, type=kind, **fields))

    def record(self, verdict: PolicyDecision, **timing):
        self.log("policy_decision", decision=verdict.decision, reason=verdict.reason,
                 reason_code=verdict.reason_code, rule=verdict.rule, **timing)

    def finish(self, status: RunStatus) -> RunResult:
        self.state = State.FINISHED
        return RunResult(run_id=self.run_id, status=status, steps=self.steps,
                         calls=self.calls, elapsed_seconds=time.monotonic()-self.started)
