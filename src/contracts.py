from dataclasses import dataclass
from enum import StrEnum, auto
from typing import NotRequired, TypedDict


class RunStatus(StrEnum):
    COMPLETED = auto()
    BUDGET_EXCEEDED = auto()
    STOPPED = auto()
    ERROR = auto()


class State(StrEnum):
    CREATED = auto()
    INITIALIZING = auto()
    RUNNING = auto()
    WAITING_APPROVAL = auto()
    EXECUTING = auto()
    FINISHED = auto()


class Decision(StrEnum):
    ALLOWED = auto()
    BLOCKED = auto()
    NEEDS_APPROVAL = auto()


@dataclass(frozen=True)
class ToolCall:
    # Untrusted fields must reach the policy gate even when malformed.
    name: object
    args: object


@dataclass(frozen=True)
class Text:
    text: str


ModelTurn = Text | ToolCall


@dataclass(frozen=True)
class Task:
    description: str
    files: dict[str, str]
    turns: tuple[ModelTurn, ...]


@dataclass(frozen=True)
class BudgetConfig:
    max_tool_calls: int
    max_seconds: float


@dataclass(frozen=True)
class PolicyConfig:
    allowed: frozenset[str]
    approvals: frozenset[str]
    commands: frozenset[str]
    budget: BudgetConfig


@dataclass(frozen=True)
class PolicyDecision:
    decision: Decision
    reason: str
    reason_code: str
    rule: str


@dataclass(frozen=True)
class ToolResult:
    output: str
    duration_ms: float


class RunResult(TypedDict):
    error: NotRequired[str]
    run_id: str
    status: RunStatus
    steps: list[dict]
    calls: int
    elapsed_seconds: float


class ConfigurationError(ValueError):
    pass


class BudgetExceeded(TimeoutError):
    pass


class ToolExecutionError(Exception):
    """Recoverable error raised by an executor."""
