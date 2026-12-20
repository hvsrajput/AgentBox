from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import subprocess
import sys

from src.approval import Outcome
from src.contracts import ToolExecutionError
from src.runtime import run
from src.sandbox import SandboxManager
from src.tracing.validator import validate
from src.tracing.writer import write_atomic
from src.workspaces import workspace

PROJECT = Path(__file__).resolve().parents[1]
READ = dict(tool_call=dict(name="read_file", args=dict(path="a")))
POLICY = dict(tools=dict(allowed=["read_file"]), budget=dict(max_tool_calls=10, max_seconds=30))


def play(*script, policy=POLICY, execute=lambda *_: "ok", **kwargs):
    trace = run(dict(script=script), policy, Path("."), execute, **kwargs)
    return json.loads(json.dumps(trace, allow_nan=False))


class Recording(TestCase):
    def test_text_only(self):
        trace = play(dict(text="hello"))
        self.assertEqual(validate(trace), [])
        self.assertNotIn("call_id", trace["steps"][0])

    def test_empty(self):
        self.assertEqual(validate(play()), [])

    def test_config(self):
        trace = play(policy={})
        self.assertEqual(validate(trace), [])
        self.assertEqual(trace["errors"][0]["category"], "configuration")

    def test_mixed(self):
        trace = play(READ, READ, dict(tool_call={}), execute=Mock(side_effect=["ok", ToolExecutionError("missing")]))
        self.assertEqual(validate(trace), [])
        summary = trace["summary"]
        self.assertEqual([summary[k+"_tools"] for k in ("successful","failed","blocked")], [1,1,1])
        self.assertEqual(summary["tool_executions"], 2)
        self.assertEqual(trace["errors"][0]["call_id"], "call-002")
        self.assertEqual(trace["steps"][5]["budget"]["calls_after"], 2)

    def test_approval(self):
        policy = dict(POLICY, tools=dict(allowed=["read_file"], require_approval=["read_file"]))
        for outcome in Outcome:
            with self.subTest(outcome=outcome):
                provider = Mock()
                provider.request.return_value = outcome
                trace = play(READ, policy=policy, approval=provider)
                self.assertEqual(validate(trace), [])
                self.assertEqual(trace["summary"]["approval_requests"], 1)
                self.assertEqual(trace["summary"]["tool_executions"], int(outcome == Outcome.HUMAN_APPROVED))

    def test_interrupt(self):
        for error, status in [(KeyboardInterrupt, "stopped"), (RuntimeError, "error"),
                              (TimeoutError, "budget_exceeded")]:
            trace = play(READ, execute=Mock(side_effect=error))
            self.assertEqual(validate(trace), [])
            self.assertEqual(trace["status"], status)
            self.assertFalse(trace["steps"][-1]["success"])

    def test_isolation(self):
        def one(i):
            return play(READ, execute=lambda *_: str(i))
        with ThreadPoolExecutor(3) as pool:
            traces = list(pool.map(one, range(3)))
        self.assertEqual(len({t["run_id"] for t in traces}), 3)
        for i, t in enumerate(traces):
            self.assertEqual(validate(t), [])
            self.assertEqual(t["steps"][-1]["result"], str(i))

    def test_cleanup_error(self):
        box = SandboxManager()
        box.cleanup = Mock(side_effect=RuntimeError("offline"))
        trace = play(execute=box)
        self.assertEqual(validate(trace), [])
        self.assertEqual(trace["status"], "error")
        self.assertEqual(trace["errors"][-1]["category"], "cleanup")

    def test_incomplete_policy(self):
        with patch("src.runtime.PolicyEngine.evaluate", side_effect=KeyboardInterrupt):
            trace = play(READ)
        self.assertEqual(validate(trace), [])
        self.assertEqual(trace["summary"]["interrupted_tools"], 1)


class Validation(TestCase):
    def test_malformed(self):
        for data in [None, False, 2, "{}", [], {}, {"schema_version": "1.0"}]:
            self.assertTrue(validate(data))

    def test_missing_result(self):
        t = play(READ)
        t["steps"].pop()
        self.assertTrue(validate(t))

    def test_fake_dispatch(self):
        t = play(READ)
        t["steps"][2]["decision"] = "blocked"
        self.assertIn("policy verdict mismatch", validate(t)[0])

    def test_shell_snapshot_mismatch(self):
        policy = dict(POLICY, tools=dict(allowed=["shell"], shell=dict(allowed_commands=["ls"])))
        trace = play(dict(tool_call=dict(name="shell", args=dict(command="ls"))), policy=policy)
        self.assertEqual(validate(trace), [])
        trace["policy"]["allowed_commands"] = []
        self.assertTrue(validate(trace))

    def test_duplicate_calls(self):
        t = play(READ,READ)
        for s in t["steps"][4:]:
            s["call_id"] = "call-001"
        self.assertTrue(validate(t))


def corruption(path, value):
    def check(self):
        trace = play(READ)
        obj = trace
        *parents, last = path.split(".")
        for key in parents:
            obj = obj[int(key) if key.isdigit() else key]
        if value is DELETE:
            del obj[last]
        else:
            obj[last] = value
        self.assertTrue(validate(trace), path)
    return check


DELETE = object()
for field in ("schema_version run_id status steps calls errors lifecycle started_at finished_at "
              "elapsed_seconds budget termination summary policy_summary policy steps.0.output "
              "steps.1.args steps.1.tool steps.2.reason steps.2.rule steps.2.decision "
              "steps.3.result steps.3.success").split():
    setattr(Validation, "test_missing_"+field.replace(".", "_"), corruption(field, DELETE))

for field, bad in {
    "status": "invalid", "run_id": "", "schema_version":"2", "calls":2,
    "steps.0.timestamp":"bad", "steps.1.sequence":1, "steps.1.step":1,
    "steps.1.call_id":"other", "steps.1.args":{}, "steps.2.elapsed_ms":-1,
    "steps.2.decision":"accepted", "steps.2.evaluation_ms":float("nan"),
    "steps.3.success":0, "steps.3.duration_ms":-1, "steps.3.result":None,
    "steps.1.budget.calls_before":2, "steps.1.budget.calls_after":2,
    "steps.1.budget.calls_remaining":0, "steps.1.budget.seconds_remaining":40,
    "lifecycle.0.event":"other", "lifecycle.1.call_id":"other", "lifecycle.2.status":"error",
    "budget.exhausted":True, "budget.calls_used":0, "budget.calls_remaining":0,
    "budget.execution_seconds":-1, "budget.exhaustion_reason":"unknown",
    "termination.cancellation_requested":True, "termination.total_elapsed_seconds":99,
    "policy.allowed_tools":[], "policy.max_seconds":0, "policy_summary.allowed":0,
    "summary.model_turns":10, "summary.tool_requests":10, "summary.failed_tools":1,
}.items():
    setattr(Validation, "test_invalid_"+field.replace(".", "_"), corruption(field, bad))


class Persistence(TestCase):
    def test_failure_preserves_file(self):
        with workspace() as root:
            path = Path(root)/"trace.json"
            write_atomic(path, {"old":1})
            for value in (float("nan"), object()):
                with self.assertRaises((ValueError, TypeError)):
                    write_atomic(path, value)
            with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
                write_atomic(path, {})
            self.assertEqual(list(Path(root).iterdir()), [path])
            self.assertEqual(json.loads(path.read_text()), {"old":1})

    def test_validate_cli(self):
        with workspace() as root:
            path = Path(root)/"trace.json"
            for value, expected in [(json.dumps(play(READ)),0), ("{",1), ('{"a":1,"a":2}',1)]:
                path.write_text(value)
                # WSL can lose the inherited mount cwd during Docker tests.
                p = subprocess.run(
                    [sys.executable, "-I", PROJECT / "scripts/validate_trace.py", path],
                    cwd="/", capture_output=True,
                )
                self.assertEqual(p.returncode, expected, p.stderr)
                self.assertEqual(json.loads(p.stdout)["valid"], not expected)

    def test_invalid_cli(self):
        with workspace() as root:
            path = Path(root)/"trace.json"
            source = Path(root)/"bad.json"
            source.write_text('{"script":[NaN]}')
            args = [PROJECT / "agentbox", "run", "--task", source, "--policy", PROJECT / "policy.yaml", "--out"]
            subprocess.run([*args, path], cwd="/", check=True)
            trace = json.loads(path.read_text())
            self.assertEqual(validate(trace), [])
            self.assertEqual(trace["status"], "error")
            self.assertNotEqual(subprocess.run([*args, root], cwd="/", capture_output=True).returncode, 0)
