from pathlib import Path
import tempfile
import os
import stat
import time


def workspace():
    base = Path(__file__).resolve().parents[1] / ".runs"
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink():
        raise ValueError("workspace base cannot be a symlink")
    return tempfile.TemporaryDirectory(dir=base)


def measure(root, limit, end):
    """Logical file bytes between operations. Never follow links."""
    pending = [root]
    total = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for item in entries:
                if time.monotonic() >= end:
                    raise TimeoutError
                info = item.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(item.path)
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
                    if total > limit:
                        raise RuntimeError("workspace storage budget exceeded")
    return total
