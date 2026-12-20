"""Approval is scoped to one validated operation. Prompts never go to stdout."""
from enum import Enum
import json
import os
import select
import sys
from typing import Protocol

from .contracts import Decision, PolicyDecision
from .policy import APPROVAL_RULE
from .sandbox import remaining


class Outcome(Enum):
    HUMAN_APPROVED = "Human approved this operation"
    APPROVAL_DENIED = "Human approval denied or invalid input"
    APPROVAL_UNAVAILABLE = "No interactive approver available"
    APPROVAL_INPUT_CLOSED = "Approval input closed"
    APPROVAL_TIMEOUT = "Approval deadline reached"
    APPROVAL_INTERRUPTED = "Approval interrupted"

    def verdict(self):
        decision = Decision.ALLOWED if self is Outcome.HUMAN_APPROVED else Decision.BLOCKED
        return PolicyDecision(decision, self.value, self.name, APPROVAL_RULE)


class ApprovalProvider(Protocol):
    def request(self, prompt: str, deadline: float) -> Outcome: ...


def preview(ctx, name, payload):
    details = dict(tool=name)
    if name == "shell":
        details["argv"] = payload
    else:
        details["path"] = payload["path"]
        if name == "write_file":
            content = payload["content"]
            details.update(content_bytes=len(content.encode()), preview=content[:256],
                           shortened=len(content) > 256)
    return (f"AgentBox | {ctx.run_id} | call-{ctx.calls:03d} | {APPROVAL_RULE}\n"
            f"{json.dumps(details, ensure_ascii=True)}\n"
            f"{ctx.policy.budget.max_tool_calls-ctx.calls} calls left, "
            f"{remaining(ctx.deadline):.2f}s left. Approve this operation? [y/N] ")


class TerminalApproval:
    def request(self, prompt, deadline):
        try:
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                return Outcome.APPROVAL_UNAVAILABLE
            fd = sys.stdin.fileno()
            print(prompt, file=sys.stderr, end="", flush=True)
            # Read exactly one line without buffered read-ahead into another prompt.
            answer = bytearray()
            while True:
                if not select.select([fd], [], [], remaining(deadline))[0]:
                    raise TimeoutError
                byte = os.read(fd, 1)
                if not byte:
                    return Outcome.APPROVAL_INPUT_CLOSED
                if byte == b"\n":
                    break
                if len(answer) < 64:
                    answer.extend(byte)
            if len(answer) < 64 and answer.strip().lower() in (b"y", b"yes"):
                return Outcome.HUMAN_APPROVED
            return Outcome.APPROVAL_DENIED
        except TimeoutError:
            raise
        except (OSError, ValueError, AttributeError):
            return Outcome.APPROVAL_UNAVAILABLE
