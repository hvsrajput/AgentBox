"""Shared logical accounting for a private workspace between operations."""
import os
import stat
import time

MAX_DEPTH = 32
MAX_ENTRIES = 4096


class WorkspaceLimit(RuntimeError):
    pass


def account(root, limit, deadline=None, *, reserve_bytes=0, reserve_entries=0,
            entries=MAX_ENTRIES, depth=MAX_DEPTH):
    total = reserve_bytes
    count = reserve_entries
    if total > limit or count > entries:
        raise WorkspaceLimit("workspace staging limit exceeded")
    pending = [(root, 0)]
    while pending:
        directory, level = pending.pop()
        with os.scandir(directory) as contents:
            for item in contents:
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("workspace accounting deadline reached")
                count += 1
                if count > entries:
                    raise WorkspaceLimit("workspace entry limit exceeded")
                info = item.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    if level >= depth:
                        raise WorkspaceLimit("workspace directory depth exceeded")
                    pending.append((item.path, level+1))
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
                    if total > limit:
                        raise WorkspaceLimit("workspace storage budget exceeded")
    return total
