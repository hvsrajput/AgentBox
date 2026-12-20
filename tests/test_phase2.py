from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import subprocess

from src.config import parse_policy, parse_task, read_inputs
from src.contracts import ConfigurationError, State, Text, ToolCall, ToolExecutionError
from src.context import RunContext
from src.models.scripted import ScriptedModel
from src.runtime import run
from src.approval import Outcome

READ = {"tool_call": {"name": "read_file", "args": {"path": "notes"}}}
END = {"text": "finished"}


class PhaseTwo(TestCase):
    def setUp(self):
        self.policy = {"tools": {"allowed": ["read_file"]},
                       "budget": {"max_seconds": 10, "max_tool_calls": 4}}
        self.worker = Mock(return_value="result")

    def play(self, *turns, model=None):
        return run({"script": turns}, self.policy, Path("."), self.worker, model)

    def invalid(self, raw):
        self.assertRaises(ConfigurationError, parse_task, raw)

    def test_task_type(self):
        self.invalid([])

    def test_missing_script(self):
        self.invalid({"task": "hello"})

    def test_bad_description(self):
        self.invalid({"task": 1, "script": []})

    def test_bad_files(self):
        self.invalid({"workspace_files": {"notes": 4}, "script": []})

    def test_bad_seed_path(self):
        self.invalid({"workspace_files": {"/absolute": "x"}, "script": []})

    def test_ambiguous_turn(self):
        self.invalid({"script": [{**END, **READ}]})

    def test_text_type(self):
        self.invalid({"script": [{"text": 4}]})

    def test_null_turn(self):
        self.invalid({"script": [None]})

    def test_policy_duplicates(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"policy.yaml"
            path.write_text("tools: {}\ntools: {}")
            self.assertRaises(ConfigurationError, read_inputs, Path("task.json"), path)

    def test_missing_tools(self):
        del self.policy["tools"]
        self.assertEqual(self.play()["status"], "error")

    def test_invalid_allowlist(self):
        self.policy["tools"]["allowed"] = "read_file"
        self.assertEqual(self.play(READ)["status"], "error")
        self.worker.assert_not_called()

    def test_invalid_approval_list(self):
        self.policy["tools"]["require_approval"] = [None]
        self.assertEqual(self.play()["status"], "error")

    def test_bad_shell_section(self):
        self.policy["tools"]["shell"] = None
        self.assertEqual(self.play()["status"], "error")

    def test_budget_values(self):
        for key, values in [("max_seconds", [False, -1, float("nan"), float("inf")]),
                            ("max_tool_calls", [True, -1, 1.2, "4"])]:
            for value in values:
                with self.subTest(key=key, value=value):
                    budget = {**self.policy["budget"], key: value}
                    self.assertRaises(ConfigurationError, parse_policy, {**self.policy, "budget": budget})

    def test_zero_calls(self):
        self.policy["budget"]["max_tool_calls"] = 0
        self.assertEqual(self.play(READ)["status"], "budget_exceeded")
        self.worker.assert_not_called()

    def test_empty_script(self):
        self.assertEqual(self.play()["status"], "completed")

    def test_text_continues(self):
        self.assertEqual(self.play(END, READ)["calls"], 1)

    def test_unknown_tool(self):
        self.assertEqual(self.play({"tool_call": {}})["steps"][2]["decision"], "blocked")

    def test_bad_args_charged(self):
        trace = self.play({"tool_call": {"name": "read_file", "args": []}}, END)
        self.assertEqual(trace["calls"], 1)
        self.assertEqual(trace["steps"][-1]["output"], "finished")
        self.worker.assert_not_called()

    def test_script_history(self):
        model = ScriptedModel(parse_task({"script": [END]}))
        self.assertEqual(model.next_turn([{"result": "ignored"}]), Text("finished"))
        self.assertIsNone(model.next_turn([]))

    def test_adapter_history(self):
        turns = iter([ToolCall("read_file", {"path": "notes"}), None])

        def next_turn(history):
            if history:
                self.assertEqual(history[-1]["result"], "result")
                history.clear()
            return next(turns)

        result = self.play(model=Mock(next_turn=next_turn))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["steps"]), 4)

    def test_adapter_error(self):
        self.assertEqual(self.play(model=Mock(next_turn=lambda h: 42))["status"], "error")

    def test_run_identifiers(self):
        self.assertNotEqual(self.play()["run_id"], self.play()["run_id"])

    def test_independent_history(self):
        self.play(READ)
        self.assertEqual(self.play()["steps"], [])

    def test_transition_guard(self):
        ctx = RunContext(parse_task({"script": []}), parse_policy(self.policy), Path("."))
        self.assertRaises(RuntimeError, ctx.move, State.EXECUTING)

    @patch("src.approval.TerminalApproval.request", return_value=Outcome.HUMAN_APPROVED)
    def test_grant(self, approval):
        self.policy["tools"]["require_approval"] = ["read_file"]
        trace = self.play(READ)
        self.assertEqual([s["decision"] for s in trace["steps"] if "decision" in s],
                         ["needs_approval", "allowed"])
        self.worker.assert_called_once()

    def test_recoverable_failure(self):
        self.worker.side_effect = ToolExecutionError("missing")
        trace = self.play(READ, END)
        self.assertEqual(trace["steps"][-2]["result"], "Error: missing")
        self.assertEqual(trace["steps"][-1]["output"], "finished")

    def test_infrastructure_failure(self):
        self.worker.side_effect = RuntimeError("unavailable")
        trace = self.play(READ)
        self.assertEqual(trace["status"], "error")
        self.assertEqual(trace["steps"][-1]["type"], "tool_result")

    def test_interrupt(self):
        self.worker.side_effect = KeyboardInterrupt
        self.assertEqual(self.play(READ)["status"], "stopped")

    def test_tool_timing(self):
        self.assertGreaterEqual(self.play(READ)["steps"][-1]["duration_ms"], 0)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            task, out = Path(tmp)/"task.json", Path(tmp)/"out.json"
            task.write_text(json.dumps({"task": "cli", "script": [END]}))
            subprocess.run(["./agentbox", "run", "--task", task, "--policy", "policy.yaml",
                            "--out", out], check=True)
            self.assertEqual(json.loads(out.read_text())["status"], "completed")
