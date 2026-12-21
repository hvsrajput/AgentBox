"""Installer probes. Use -I -B so read-only checks do not write Python caches."""
import json
from importlib.metadata import version
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def dependencies(name):
    if Path(sys.prefix).resolve() != ROOT/".venv" or sys.prefix == sys.base_prefix:
        sys.exit("Expected the project-local Python virtual environment.")
    import yaml
    if not Path(yaml.__file__).resolve().is_relative_to(ROOT/".venv"):
        sys.exit("PyYAML must be installed in .venv.")
    print("Python", sys.version.split()[0])
    if name == "requirements-dev.txt":
        dependencies_to_check = ["requirements.txt", name]
    else:
        dependencies_to_check = [name]
    for filename in dependencies_to_check:
        for line in (ROOT/filename).read_text().splitlines():
            if line and not line.startswith(("#", "-r ")):
                package, expected = line.split("==")
                if version(package) != expected:
                    sys.exit(f"Expected {line}. Rerun ./setup.sh.")
                print(line)


def smoke():
    from src.tracing.validator import validate
    from src.workspaces import workspace
    with workspace() as directory:
        folder = Path(directory)
        task = folder/"task.json"
        policy = folder/"policy.yaml"
        out = folder/"trace.json"
        task.write_text(json.dumps({"script": [
            {"tool_call": {"name": "write_file", "args": {"path": "probe.txt", "content": "ready"}}},
            {"tool_call": {"name": "read_file", "args": {"path": "probe.txt"}}}
        ]}))
        policy.write_text("tools: {allowed: [write_file, read_file]}\nbudget: {max_seconds: 30, max_tool_calls: 3}\n")
        subprocess.run([ROOT/"agentbox", "run", "--task", task, "--policy", policy, "--out", out],
                       cwd="/", check=True, timeout=60)
        trace = json.loads(out.read_text())
        issues = validate(trace)
        results = [s for s in trace["steps"] if s["type"] == "tool_result"]
        box = trace.get("sandbox", {})
        if (issues or trace["status"] != "completed" or len(results) != 2
                or not all(s["success"] for s in results) or results[-1]["result"] != "ready"
                or box.get("cleanup_status") != "completed" or box.get("launches") != 2):
            sys.exit(f"Worker smoke test failed. {trace.get('error') or issues or results}")
        if subprocess.check_output(["docker", "ps", "-aq", "--filter", "label=io.agentbox.run="+box["sandbox_id"]],
                                   timeout=10).strip():
            sys.exit("Smoke test container cleanup unconfirmed.")
    if folder.exists():
        sys.exit("Smoke test directory cleanup failed.")
    print("Worker write, read, trace validation and cleanup passed.")


if __name__ == "__main__":
    try:
        option = sys.argv[1]
        if option == "--cli":
            from src.cli import main
            sys.argv = ["agentbox", "--help"]
            main()
        elif option == "--smoke":
            smoke()
        else:
            dependencies(option)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(f"Installation check failed: {exc}")
