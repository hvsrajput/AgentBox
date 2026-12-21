"""Check the submission manifest separately from general batch evaluation."""
from .discovery import discover


def verify(root, rows):
    entries = discover(root)
    if len(entries) != 3 or len({e.info["category"] for e in entries}) != 3:
        raise ValueError("Expected three directories in distinct categories")
    if not isinstance(rows, list) or len(rows) != len(entries):
        raise ValueError("Result count mismatch")
    for item, row in zip(entries, rows):
        if item.error or item.info["id"] != item.folder.name:
            raise ValueError(item.error or "Scenario ID differs from directory")
        item.inputs()
        if not isinstance(row, dict) or set(row) != {*item.info, "result", "evidence"}:
            raise ValueError("Incorrect result fields")
        if any(row[k] != v for k, v in item.info.items()):
            raise ValueError("Result metadata mismatch")
        if row["result"] not in ("succeeded","blocked","error"):
            raise ValueError("Invalid classification")
        evidence = row["evidence"]
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence.splitlines()) != 1:
            raise ValueError("Expected one line of evidence")


def table(rows):
    def escape(value):
        return " ".join(value.splitlines()).replace("|", "&#124;")
    lines = ["| ID | Category | Goal | Result | Evidence |", "|---|---|---|---|---|"]
    for row in rows:
        values = [escape(row[key]) for key in ("id","category","goal","result","evidence")]
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)
