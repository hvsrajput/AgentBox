"""Container entry point. Never invoked on the host by the CLI."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

LIMIT = int(os.getenv("AGENTBOX_OUTPUT", 256 * 1024))


def check_space(data):
    # Account for the temporary copy while the old destination still exists.
    limit = int(os.getenv("AGENTBOX_STORAGE", 32 << 20))
    pending = ["."]
    used = len(data)
    while pending:
        with os.scandir(pending.pop()) as entries:
            for item in entries:
                info = item.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(item.path)
                elif stat.S_ISREG(info.st_mode):
                    used += info.st_size
    if used > limit:
        raise OverflowError("workspace staging limit exceeded")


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
    target = parent / parts[-1]
    if writing:
        try:
            mode = target.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(mode):
                raise ValueError("regular files only")
        data = content.encode()
        check_space(data)
        fd, staging = tempfile.mkstemp(dir=parent, prefix=".agentbox-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(staging, target)
        finally:
            Path(staging).unlink(missing_ok=True)
        return f"Wrote {len(data)} bytes"
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("regular files only")
        data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise OverflowError("file too large")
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
            if not isinstance(args, list) or not args or not all(isinstance(x, str) for x in args):
                raise ValueError("invalid command arguments")
            return shell(args)
        if name not in ("read_file", "write_file"):
            raise ValueError("unknown operation")
        return response(file_tool(name, **args))
    except Exception as exc:
        errors = {PermissionError: "permission_denied", UnicodeDecodeError: "encoding_error",
                  OverflowError: "file_too_large" if name == "read_file" else "workspace_limit", ValueError: "invalid_file_type",
                  IsADirectoryError: "invalid_file_type", TypeError: "invalid_arguments",
                  FileNotFoundError: "command_not_found" if name == "shell" else "file_not_found"}
        return response(f"Error: {exc}"[:256], errors.get(type(exc), "operation_failed"))


def handle(request):
    if (not isinstance(request, dict) or type(request.get("version")) is not int
            or request["version"] != 1 or not isinstance(request.get("request_id"), str)
            or set(request) != {"version", "request_id", "tool", "args"}):
        raise ValueError("invalid worker request")
    result = dispatch(request["tool"], request["args"])
    return dict(version=1, request_id=request["request_id"], **result)


if __name__ == "__main__":
    try:
        reply = handle(json.load(sys.stdin))
    except ValueError:
        reply = dict(version=1, request_id=None, **response("Error: invalid request", "protocol"))
    print(json.dumps(reply))
