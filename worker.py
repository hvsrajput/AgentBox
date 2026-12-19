"""Container entry point. Never invoked on the host by the CLI."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

LIMIT = 256 * 1024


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
            return "Error: output limit exceeded"
        output = data.decode(errors="replace")
        code = proc.wait()
        return output if not code else f"Error: exit {code}\n{output}"


if __name__ == "__main__":
    try:
        name, args = json.load(sys.stdin)
        if name == "seed":
            for path, content in args.items():
                file_tool("write_file", path, content)
            result = "initialized"
        elif name == "shell":
            result = shell(args)
        else:
            result = file_tool(name, **args)
    except Exception as exc:
        result = f"Error: {exc}"
    print(json.dumps(result))
