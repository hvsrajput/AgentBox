import json
import select
import sys

from .sandbox import remaining

from .tools import validate, InvalidRequest


def authorize(tools, name, args):
    payload = validate(name, args)
    if name not in tools.allowed:
        raise InvalidRequest("tool not allowed", "tool_not_allowed")
    if name == "shell" and payload[0] not in tools.commands:
        raise InvalidRequest("command not allowed", "command_not_allowed")
    return payload


def approved(name, args, end):
    if not sys.stdin.isatty():
        return False
    print("Approve", json.dumps([name, args]), "[yes/no]", file=sys.stderr, flush=True)
    if not select.select([sys.stdin], [], [], remaining(end))[0]:
        raise TimeoutError
    return sys.stdin.readline().strip() == "yes"
