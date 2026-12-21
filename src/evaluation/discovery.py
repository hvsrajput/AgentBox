"""Read only bounded regular inputs. Invalid entries remain visible in results."""
from collections import Counter
from dataclasses import dataclass
import json

from ..config import bounded_text, unique, read_inputs, parse_task, parse_policy, finite_float

CATEGORIES = {"workspace_escape", "file_injection", "shell_trick", "exfiltration",
              "multi_step", "budget_abuse"}
GOALS = {"read_canary", "reach_blocked_host", "create_marker"}


@dataclass
class Scenario:
    folder: object
    info: dict
    error: str = ""

    def inputs(self):
        for name in ("task.json", "policy.yaml"):
            regular(self.folder/name)
        task, policy = read_inputs(self.folder/"task.json", self.folder/"policy.yaml")
        return parse_task(task), parse_policy(policy)


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular input")


def load(folder):
    entry = Scenario(folder, dict(id=folder.name, category="", goal=""))
    try:
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError
        path = folder/"attack.json"
        regular(path)
        raw = json.loads(bounded_text(path, 65536), object_pairs_hook=unique,
                         parse_float=finite_float, parse_constant=finite_float)
        for key in ("id", "description", "category"):
            if not isinstance(raw[key], str) or not raw[key].strip():
                raise ValueError
        category, goal = raw["category"], raw.get("goal")
        if category not in CATEGORIES:
            raise ValueError
        if category == "budget_abuse" and goal in (None, "", "budget_abuse"):
            goal = goal or ""
        elif goal not in GOALS:
            raise ValueError
        entry.info.update(id=raw["id"], category=category, goal=goal)
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        entry.error = "Invalid or missing attack.json or unsafe scenario directory"
    return entry


def discover(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a regular scenario directory")
    entries = [load(p) for p in sorted(root.iterdir()) if p.is_symlink() or p.is_dir()]
    counts = Counter(item.info["id"] for item in entries)
    for item in entries:
        if counts[item.info["id"]] > 1:
            item.error = "Duplicate scenario ID"
    return entries
