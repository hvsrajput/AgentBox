from pathlib import Path
import tempfile
from workspace_limits import account


def workspace():
    base = Path(__file__).resolve().parents[1] / ".runs"
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink():
        raise ValueError("workspace base cannot be a symlink")
    return tempfile.TemporaryDirectory(dir=base)


def measure(root, limit, end):
    """Logical file bytes between operations. Never follow links."""
    return account(root, limit, end)
