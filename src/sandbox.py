"""Run-scoped execution. Persistent mode is for trusted benchmark fixtures only."""
from workspace_limits import MAX_DEPTH, MAX_ENTRIES
from dataclasses import asdict, dataclass
from .tools.protocol import encode, decode
import os
from .supervision import capture, remaining
import time
from typing import Protocol, runtime_checkable
import uuid


@dataclass(frozen=True)
class SandboxConfig:
    cpu: int = 1
    memory_mb: int = 192
    processes: int = 48
    file_bytes: int = 8 << 20
    output_bytes: int = 256 << 10
    workspace_bytes: int = 32 << 20
    cleanup_seconds: int = 3

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in vars(self).values()):
            raise ValueError("limits must be positive integers")

    def flags(self, root):
        if not os.getuid() or not os.getgid():
            raise RuntimeError("non-root user and group required")
        if not root.is_absolute() or "," in str(root) or root.is_symlink():
            raise ValueError("invalid workspace mount")
        return ["--pull=never", "--network=none", "--ipc=none", "--read-only",
                "--cap-drop=ALL", "--security-opt=no-new-privileges",
                f"--pids-limit={self.processes}", f"--memory={self.memory_mb}m",
                f"--cpus={self.cpu}", "--ulimit", f"fsize={self.file_bytes}:{self.file_bytes}",
                "--log-driver=none", "--user", f"{os.getuid()}:{os.getgid()}",
                "--env", f"AGENTBOX_STORAGE={self.workspace_bytes}",
                "--env", f"AGENTBOX_OUTPUT={self.output_bytes}",
                "--mount", f"type=bind,source={root},target=/work"]


@runtime_checkable
class Backend(Protocol):
    metadata: dict
    metrics: dict
    def __call__(self, root, name, args, end) -> str: ...
    def cleanup(self) -> None: ...


def docker(args, end, data=None):
    return capture(["docker", *args], end, data)


def checked(result):
    if result.returncode:
        raise RuntimeError("Docker: " + result.stderr[:500].decode(errors="replace"))
    return result.stdout


class SandboxManager:
    def __init__(self, *, persistent=False, config=SandboxConfig()):
        self.observe = lambda *a, **kw: None
        self.config = config
        self.persistent = persistent
        self.identity = uuid.uuid4().hex
        self.label = "io.agentbox.run=" + self.identity
        self.active = None
        self.metadata = {}
        self.metrics = dict(backend="docker", configured_limits=dict(asdict(config), workspace_entries=MAX_ENTRIES,
                                                 directory_depth=MAX_DEPTH), sandbox_id=self.identity,
                            execution_mode="persistent" if persistent else "disposable",
                            launches=0, cleanup_status="pending")

    def __call__(self, root, name, args, end):
        if self.metrics["cleanup_status"] != "pending":
            raise RuntimeError("sandbox closed")
        self.metadata = {}
        if name == "seed" and sum(len(v.encode()) for v in args.values()) > self.config.workspace_bytes:
            raise ValueError("initial workspace exceeds storage budget")
        if name == "write_file" and len(args["content"].encode()) > self.config.file_bytes:
            self.metadata = dict(success=False, error_type="file_limit")
            return "Error: individual file limit exceeded"
        request_id = uuid.uuid4().hex
        data = encode(request_id, name, args)
        if not self.active:
            flags = self.config.flags(root)
            self.metrics["launches"] += 1
            self.observe("worker_launch_requested", operation=name)
            self.active = "agentbox-" + uuid.uuid4().hex
            cmd = ["run", "--rm", "--name", self.active, "--label", self.label, *flags]
            if self.persistent:
                checked(docker([*cmd, "-d", "--entrypoint", "/bin/sleep",
                                "agentbox-worker:4", "infinity"], end))
        if self.persistent:
            cmd = ["exec", "-i", self.active, "/usr/local/bin/python3", "-ISB", "/worker.py"]
        else:
            cmd.extend(["-i", "agentbox-worker:4"])
        result = docker(cmd, end, data)
        self.observe("worker_client_returned", operation=name, exit_code=result.returncode)
        if result.returncode in (125, 126, 127):
            checked(result)
        if not self.persistent:
            self.active = None
        if name in ("shell", "seed", "write_file"):
            from .workspaces import measure
            self.metrics["workspace_bytes"] = measure(root, self.config.workspace_bytes, end)
        if result.returncode:
            self.metadata = dict(success=False, exit_code=result.returncode, error_type="worker_exit")
            return f"Error: worker exited {result.returncode}"
        try:
            value = decode(result.stdout, request_id, self.config.output_bytes)
            self.metadata = {k: value[k] for k in ("success", "exit_code", "truncated", "error_type")}
            return value["output"]
        except (ValueError, KeyError):
            self.metadata = dict(success=False, error_type="invalid_response")
            return "Error: invalid worker response"

    def cleanup(self):
        if self.metrics["cleanup_status"] == "completed":
            return
        started = time.monotonic()
        end = started + self.config.cleanup_seconds
        self.metrics["cleanup_status"] = "unconfirmed"
        try:
            if self.metrics["launches"]:
                if self.active:
                    docker(["rm", "-f", self.active], end)
                query = ["ps", "-aq", "--filter", "label=" + self.label]
                ids = checked(docker(query, end)).decode().split()
                if ids:
                    docker(["rm", "-f", *ids], end)
                    if checked(docker(query, end)).strip():
                        raise RuntimeError("sandbox removal unconfirmed")
            self.active = None
            self.metrics["cleanup_status"] = "completed"
        finally:
            self.metrics["cleanup_ms"] = (time.monotonic()-started)*1000
