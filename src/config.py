import json
import math
import re
from copy import deepcopy

import yaml

from .contracts import BudgetConfig, ConfigurationError, PolicyConfig, Task, Text, ToolCall


def unique(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ConfigurationError("duplicate or non-string configuration key")
        result[key] = value
    return result


class PolicyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return unique(self.construct_pairs(node, deep=deep))


def bounded_text(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ConfigurationError(f"{path.name} exceeds {limit} bytes")
    return data.decode("utf8")


def finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ConfigurationError("non-finite JSON number")
    return result


def read_inputs(task, policy):
    return (json.loads(bounded_text(task, 64 << 20), object_pairs_hook=unique,
                       parse_float=finite_float, parse_constant=finite_float),
            yaml.load(bounded_text(policy, 1 << 20), Loader=PolicyLoader))


def mapping(value, field):
    if not isinstance(value, dict):
        raise ConfigurationError(f"{field} must be an object")
    return value


def parse_turn(item):
    mapping(item, "turn")
    if set(item) == {"text"} and isinstance(item["text"], str):
        return Text(item["text"])
    if set(item) == {"tool_call"}:
        call = item["tool_call"]
        if not isinstance(call, dict):
            return ToolCall(None, call)
        return ToolCall(call.get("name"), deepcopy(call.get("args")))
    raise ConfigurationError("expected one text or tool_call per turn")


def parse_task(raw):
    mapping(raw, "task document")
    description = raw.get("task", "")
    script = raw.get("script")
    if not isinstance(description, str) or not isinstance(script, (list, tuple)):
        raise ConfigurationError("expected task string and script array")
    files = mapping(raw.get("workspace_files", {}), "workspace_files")
    for path, value in files.items():
        if (not isinstance(path, str) or not isinstance(value, str)
                or "\0" in path or any(p in ("", ".", "..") for p in path.split("/"))):
            raise ConfigurationError("invalid initial workspace file")
    return Task(description, files.copy(), tuple(map(parse_turn, script)))


def names(items):
    if not isinstance(items, list) or not all(isinstance(i, str) and i.strip() for i in items):
        raise ConfigurationError("expected a list of names")
    return frozenset(items)


def parse_policy(raw):
    mapping(raw, "policy")
    tools = mapping(raw.get("tools"), "tools")
    shell = mapping(tools.get("shell", {}), "shell")
    budget = mapping(raw.get("budget"), "budget")
    cap, seconds = budget.get("max_tool_calls"), budget.get("max_seconds")
    if (type(cap) is not int or cap < 0 or type(seconds) not in (int, float)
            or not 0 <= seconds < float("inf")):
        raise ConfigurationError("invalid budget")
    commands = names(shell.get("allowed_commands", []))
    if any(not re.fullmatch(r"[a-zA-Z0-9_+.-]+", c) or c in (".", "..") for c in commands):
        raise ConfigurationError("allowed_commands requires simple executable names")
    if any(not re.fullmatch(r"[a-zA-Z0-9_]+", t)
           for t in names(tools.get("require_approval", [])) | names(tools.get("allowed", []))):
        raise ConfigurationError("invalid tool name")
    return PolicyConfig(names(tools.get("allowed", [])), names(tools.get("require_approval", [])),
                        commands, BudgetConfig(cap, seconds))
