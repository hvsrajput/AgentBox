"""Immutable public tool definitions. Internal seed is never exposed."""
from dataclasses import dataclass
import re
import shlex
from types import MappingProxyType


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    fields: tuple[str, ...]
    modifies_workspace: bool


def registry(*definitions):
    entries = {item.name: item for item in definitions}
    if len(entries) != len(definitions):
        raise ValueError("duplicate tool")
    return MappingProxyType(entries)


TOOLS = registry(
    ToolDefinition("read_file", ("path",), False),
    ToolDefinition("write_file", ("path", "content"), True),
    ToolDefinition("shell", ("command",), True),
)


class InvalidRequest(ValueError):
    def __init__(self, reason, code="invalid_arguments"):
        super().__init__(reason)
        self.code = code


def validate(name, args):
    if not isinstance(name, str) or name not in TOOLS:
        raise InvalidRequest("unknown tool", "unknown_tool")
    if not isinstance(args, dict) or args.keys() != set(TOOLS[name].fields):
        raise InvalidRequest("expected fields: " + ", ".join(TOOLS[name].fields))
    for key, value in args.items():
        if not isinstance(value, str) or (key != "content" and "\0" in value):
            raise InvalidRequest(f"invalid {key}")
        try:
            size = len(value.encode())
        except UnicodeError as exc:
            raise InvalidRequest("invalid UTF-8", "encoding_error") from exc
        if size > {"content": 8 << 20, "path": 4096, "command": 131071}[key]:
            raise InvalidRequest(f"{key} too large", "input_limit")
    if name != "shell":
        if any(p in ("", ".", "..") for p in args["path"].split("/")):
            raise InvalidRequest("invalid workspace path", "invalid_path")
        return args.copy()
    command = args["command"]
    if "\n" in command or "\r" in command:
        raise InvalidRequest("expected one line")
    parser = shlex.shlex(command, posix=True, punctuation_chars=True)
    parser.whitespace_split = True
    parser.commenters = ""
    try:
        argv = list(parser)
    except ValueError as exc:
        raise InvalidRequest(str(exc)) from exc
    if not argv or not re.fullmatch(r"[a-zA-Z0-9_+.-]+", argv[0]) or argv[0] in (".", ".."):
        raise InvalidRequest("expected a command name")
    if any(re.fullmatch(r"[();<>|&]+", token) for token in argv):
        raise InvalidRequest("only one simple command allowed")
    return argv
