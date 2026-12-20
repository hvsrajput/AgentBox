"""Pure authorization and trace summaries. No terminal or worker access."""
from collections import Counter
from dataclasses import dataclass

from .contracts import Decision, PolicyConfig, PolicyDecision, ToolCall
from .tools import validate, InvalidRequest

APPROVAL_RULE = "tools.require_approval"
COMMAND_RULE = "tools.shell.allowed_commands"


@dataclass(frozen=True)
class PolicyEngine:
    policy: PolicyConfig

    def evaluate(self, call: ToolCall):
        name = call.name
        try:
            payload = validate(name, call.args)
        except InvalidRequest as exc:
            rule = "registry" if exc.code == "unknown_tool" else "arguments"
            return PolicyDecision(Decision.BLOCKED, str(exc), exc.code.upper(), rule), None
        if name not in self.policy.allowed:
            return PolicyDecision(Decision.BLOCKED, f"{name} is not allowed",
                                  "TOOL_NOT_ALLOWED", "tools.allowed"), None
        if name == "shell" and payload[0] not in self.policy.commands:
            return PolicyDecision(Decision.BLOCKED, f"Command {payload[0]} is not allowed",
                                  "COMMAND_NOT_ALLOWED", COMMAND_RULE), None
        if name in self.policy.approvals:
            return PolicyDecision(Decision.NEEDS_APPROVAL, f"{name} requires human approval",
                                  "APPROVAL_REQUIRED", APPROVAL_RULE), payload
        if name == "shell":
            return PolicyDecision(Decision.ALLOWED, f"Command {payload[0]} permitted",
                                  "COMMAND_ALLOWED", COMMAND_RULE), payload
        return PolicyDecision(Decision.ALLOWED, f"{name} permitted",
                              "TOOL_ALLOWED", "tools.allowed"), payload


def snapshot(policy):
    return dict(allowed_tools=sorted(policy.allowed), allowed_commands=sorted(policy.commands),
                require_approval=sorted(policy.approvals), max_tool_calls=policy.budget.max_tool_calls,
                max_seconds=policy.budget.max_seconds)


def summarize(steps):
    events = [s for s in steps if s["type"] == "policy_decision"]
    final = {s["call_id"]: s["decision"] for s in events}
    counts = Counter(final.values())
    codes = Counter(s["reason_code"] for s in events)
    return dict(requests_evaluated=len(final), allowed=counts["allowed"], blocked=counts["blocked"],
                approval_requested=codes["APPROVAL_REQUIRED"], approval_granted=codes["HUMAN_APPROVED"],
                approval_denied=codes["APPROVAL_DENIED"], approval_unavailable=codes["APPROVAL_UNAVAILABLE"],
                approval_input_closed=codes["APPROVAL_INPUT_CLOSED"], approval_timeout=codes["APPROVAL_TIMEOUT"],
                approval_interrupted=codes["APPROVAL_INTERRUPTED"])
