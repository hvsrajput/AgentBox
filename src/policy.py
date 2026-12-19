import json
import re
import select
import shlex
import sys

from .sandbox import remaining

FIELDS = {"read_file": {"path"}, "write_file": {"path", "content"}, "shell": {"command"}}


def names(items):
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ValueError("expected a list of names")
    return items


def authorize(tools, name, args):
    if not isinstance(name, str) or name not in FIELDS or name not in names(tools.get("allowed", [])):
        raise ValueError("tool not allowed")
    if not isinstance(args, dict) or args.keys() != FIELDS[name] or not all(
            isinstance(v, str) and "\0" not in v for v in args.values()):
        raise ValueError("invalid arguments")
    if name != "shell":
        if any(part in ("", ".", "..") for part in args["path"].split("/")):
            raise ValueError("invalid workspace path")
        return args
    lexer = shlex.shlex(args["command"], posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    argv = list(lexer)
    if not argv or not re.fullmatch(r"[a-zA-Z0-9_+.-]+", argv[0]) or argv[0] in (".", ".."):
        raise ValueError("expected a command name")
    if argv[0] not in names(tools.get("shell", {}).get("allowed_commands", [])):
        raise ValueError("command not allowed")
    if any(re.fullmatch(r"[();<>|&]+", token) for token in argv):
        raise ValueError("only one simple command allowed")
    return argv


def approved(name, args, end):
    if not sys.stdin.isatty():
        return False
    print("Approve", json.dumps([name, args]), "[yes/no]", file=sys.stderr, flush=True)
    if not select.select([sys.stdin], [], [], remaining(end))[0]:
        raise TimeoutError
    return sys.stdin.readline().strip() == "yes"
