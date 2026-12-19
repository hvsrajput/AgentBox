import json
import os
import subprocess
import time
import uuid

def remaining(end):
    seconds = end - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def isolated(root, name, args, end):
    if os.getuid() == 0:
        raise RuntimeError("run AgentBox as a non-root user")
    label = "agentbox-" + uuid.uuid4().hex
    cmd = ["docker", "run", "--rm", "-i", "--name", label, "--pull=never",
           "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--pids-limit=48", "--memory=192m",
           "--cpus=1", "--ulimit", "fsize=8388608:8388608", "--log-driver=none",
           "--user", f"{os.getuid()}:{os.getgid()}",
           "--mount", f"type=bind,source={root},target=/work", "agentbox-worker:1"]
    try:
        p = subprocess.run(cmd, input=json.dumps([name, args]).encode(),
                           capture_output=True, timeout=remaining(end))
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc_type:
        try:
            subprocess.run(["docker", "rm", "-f", label], capture_output=True, timeout=8)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("container cleanup unconfirmed") from exc
        if isinstance(exc_type, KeyboardInterrupt):
            raise
        raise TimeoutError from None
    if p.returncode == 125:
        raise RuntimeError("Docker failed: " + p.stderr[:500].decode(errors="replace"))
    if p.returncode:
        return f"Error: worker exited {p.returncode}"
    try:
        value = json.loads(p.stdout)
        if isinstance(value, str):
            return value
    except ValueError:
        pass
    return "Error: invalid worker response"
