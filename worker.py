"""Container entry point. Never invoked on the host by the CLI."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

LIMIT = int(os.getenv("AGENTBOX_OUTPUT", 256 * 1024))


def file_tool(name, path, content=None):
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError("expected a relative path without dot components")
    parent = Path(".")
    writing = name == "write_file"
    for part in parts[:-1]:
        parent /= part
        if writing:
            parent.mkdir(exist_ok=True)
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise ValueError("expected a real directory")
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    flags |= os.O_WRONLY | os.O_CREAT if writing else os.O_RDONLY
    fd = os.open(parent / parts[-1], flags, 0o600)
    with os.fdopen(fd, "wb" if writing else "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("regular files only")
        if writing:
            data = content.encode()
            stream.truncate(0)
            stream.write(data)
            return f"Wrote {len(data)} bytes"
        data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("file too large")
        return data.decode()


def shell(argv):
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work", "LANG": "C.UTF-8"}
    with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        data = proc.stdout.read(LIMIT + 1)
        if len(data) > LIMIT:
            proc.kill()
            return response("Error: output limit exceeded", "output_limit", truncated=True)
        output = data.decode(errors="replace")
        code = proc.wait()
        if code:
            return response(f"Error: exit {code}\n{output}", "command_failed", code)
        return response(output, code=0)


def response(output, error=None, code=None, truncated=False):
    return dict(output=output, success=error is None, exit_code=code,
                truncated=truncated, error_type=error)


def dispatch(name, args):
    try:
        if name == "seed":
            for path, content in args.items():
                file_tool("write_file", path, content)
            return response("initialized")
        if name == "shell":
            return shell(args)
        if name not in ("read_file", "write_file"):
            raise ValueError("unknown operation")
        return response(file_tool(name, **args))
    except Exception as exc:
        return response(f"Error: {exc}", type(exc).__name__)


if __name__ == "__main__":
    print(json.dumps(dispatch(*json.load(sys.stdin))))
