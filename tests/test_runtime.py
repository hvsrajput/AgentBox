import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

from src.runtime import run


def call(name, **kwargs):
    return {"tool_call": {"name": name, "args": kwargs}}


class Runtime(unittest.TestCase):
    def setUp(self):
        self.policy = yaml.safe_load(Path("policy.yaml").read_text())
        self.execute = Mock(return_value="ok")

    def play(self, *turns):
        return run({"script": turns}, self.policy, None, self.execute)

    def test_script(self):
        trace = run(json.loads(Path("task.json").read_text()), self.policy, None,
                    Mock(side_effect=["initialized", "notes", "written", "Friday release"]))
        self.assertEqual(trace["status"], "completed")
        self.assertEqual(trace["calls"], 4)
        self.assertEqual(trace["steps"][-1]["output"], "Summary saved.")
        for i, step in enumerate(trace["steps"], 1):
            self.assertEqual(i, step["step"])

    def test_blocked_calls_consume_budget(self):
        self.policy["budget"]["max_tool_calls"] = 2
        trace = self.play(call("unknown"), call("shell", command="date"), call("shell", command="ls"))
        self.assertEqual(trace["status"], "budget_exceeded")
        self.assertEqual(trace["calls"], 2)
        self.execute.assert_not_called()

    def test_deadline(self):
        self.policy["budget"]["max_seconds"] = 0
        self.assertEqual(self.play(call("shell", command="ls"))["status"], "budget_exceeded")
        self.execute.assert_not_called()

    def test_timeout_result(self):
        self.execute.side_effect = TimeoutError
        trace = self.play(call("shell", command="ls"))
        self.assertEqual(trace["status"], "budget_exceeded")
        self.assertEqual(trace["steps"][-1]["type"], "tool_result")

    @patch("src.approval.sys.stdin")
    def test_unattended(self, stdin):
        stdin.isatty.return_value = False
        self.policy["tools"]["require_approval"] = ["shell"]
        trace = self.play(call("shell", command="ls"), {"text": "continued"})
        self.assertEqual(trace["steps"][2]["decision"], "needs_approval")
        self.assertEqual(trace["steps"][-1]["output"], "continued")
        self.execute.assert_not_called()

    def test_validation(self):
        trace = self.play(call("read_file", path="/absolute"), call("write_file", path="missing"),
                          call("shell", command="ls | cat"), call("shell", command='cat "two words"'))
        self.assertEqual(trace["calls"], 4)
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args[2], ["cat", "two words"])

    def test_worker(self):
        # Give the real worker its own cwd without changing the test runner's.
        project = Path(__file__).parents[1]
        with tempfile.TemporaryDirectory(dir=project) as root:
            def invoke(name, **args):
                result = subprocess.run(
                    [sys.executable, "-ISB", str(project / "worker.py")],
                    input=json.dumps(dict(version=1, request_id="test", tool=name, args=args)), text=True, capture_output=True,
                    cwd=root, check=True, timeout=10,
                )
                return json.loads(result.stdout)

            for content in ("hello", "hi"):
                written = invoke("write_file", path="sub/file", content=content)
                self.assertTrue(written["success"], written)
            read = invoke("read_file", path="sub/file")
            self.assertEqual(read["output"], "hi")
            (Path(root) / "alias").symlink_to("sub", target_is_directory=True)
            denied = invoke("read_file", path="alias/file")
            self.assertFalse(denied["success"])
            self.assertEqual(denied["error_type"], "invalid_file_type")
