import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import unique
from src.tracing.validator import validate


def invalid(value):
    raise ValueError(f"Invalid number: {value}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: validate_trace.py TRACE.json")
    version = None
    try:
        trace = json.loads(Path(sys.argv[1]).read_text(), object_pairs_hook=unique, parse_constant=invalid)
        errors = validate(trace)
        if isinstance(trace, dict):
            version = trace.get("schema_version")
    except (ValueError, OSError, RecursionError) as exc:
        errors = [str(exc)]
    print(json.dumps(dict(valid=not errors, schema_version=version, errors=errors, warnings=[])))
    sys.exit(int(bool(errors)))
