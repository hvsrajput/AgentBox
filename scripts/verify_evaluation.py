"""Print the checked results table. Never overwrite the human-authored report."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.evaluation.reporting import table, verify
from src.config import unique

if __name__ == "__main__":
    try:
        rows = json.loads((ROOT/"redteam_results.json").read_text(), object_pairs_hook=unique)
        verify(ROOT/"redteam", rows)
        report = table(rows)
        print(report)
        if report not in (ROOT/"REDTEAM.md").read_text():
            sys.exit("REDTEAM.md does not contain the verified table")
        if any(row["result"] == "error" for row in rows):
            sys.exit("Some outcomes remain unverified")
    except Exception as exc:
        sys.exit(f"Submission check failed: {exc}")
