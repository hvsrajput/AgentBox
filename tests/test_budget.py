import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock

from src.budget import BudgetManager
from src.config import bounded_text
from src.contracts import BudgetConfig, BudgetExceeded, ConfigurationError, ToolExecutionError
from src.runtime import run
from src.sandbox import SandboxManager
from src.supervision import capture
from src.workspaces import workspace


class Budgets(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(return_value=10)
        self.manager = BudgetManager(BudgetConfig(2, 5), clock=self.clock)
        self.policy = dict(tools=dict(allowed=["read_file"]), budget=dict(max_tool_calls=2, max_seconds=5))
        self.task = dict(script=[dict(tool_call=dict(name="read_file", args=dict(path="x")))])

    def test_deadline_priority(self):
        self.manager.charge()
        self.manager.charge()
        self.clock.return_value = 15
        with self.assertRaisesRegex(BudgetExceeded, "MAX_SECONDS"):
            self.manager.charge()
        self.assertEqual(self.manager.calls, 2)

    def test_first_reason(self):
        self.manager.charge()
        self.manager.charge()
        with self.assertRaises(BudgetExceeded):
            self.manager.charge()
        self.clock.return_value = 20
        with self.assertRaisesRegex(BudgetExceeded, "MAX_TOOL_CALLS"):
            self.manager.check("other")
        self.assertEqual(self.manager.summary()["exhaustion_stage"], "tool_request")

    def test_detection_delay(self):
        self.clock.return_value = 15.25
        with self.assertRaises(BudgetExceeded):
            self.manager.check("model")
        self.assertEqual(self.manager.summary()["detection_delay_ms"], 250)
        self.assertEqual(self.manager.remaining_seconds(), 0)

    def test_usage(self):
        self.manager.charge()
        self.clock.return_value = 11
        summary = self.manager.summary()
        self.assertEqual(summary["call_utilization_percent"], 50)
        self.assertEqual(summary["time_utilization_percent"], 20)
        self.assertFalse(summary["exhausted"])

    def test_zero_before_seed(self):
        for key in self.policy["budget"]:
            policy = dict(self.policy, budget=dict(self.policy["budget"], **{key: 0}))
            trace = run(dict(self.task, workspace_files={"a": "b"}), policy, Path("."))
            self.assertEqual(trace["sandbox"]["launches"], 0)
            self.assertEqual(trace["budget"]["exhaustion_reason"], key.upper())
            self.assertEqual(trace["steps"], [])
            json.dumps(trace, allow_nan=False)

    def test_expired_on_entry(self):
        trace = run(self.task, self.policy, Path("."), started=time.monotonic()-6)
        self.assertEqual(trace["budget"]["exhaustion_stage"], "initialization")
        self.assertEqual(trace["calls"], 0)

    def test_exact_cap(self):
        trace = run(dict(script=self.task["script"]*2), self.policy, None, lambda *_: "ok")
        self.assertEqual(trace["budget"]["exhaustion_reason"], "MAX_TOOL_CALLS")
        self.assertEqual(trace["steps"][-1]["result"], "ok")

    def test_failure_charged(self):
        def fail(*args):
            raise ToolExecutionError("missing")
        trace = run(self.task, self.policy, None, fail)
        self.assertEqual(trace["budget"]["calls_remaining"], 1)
        self.assertFalse(trace["steps"][-1]["success"])

    def test_approval_timeout(self):
        self.policy["tools"]["require_approval"] = ["read_file"]
        provider = Mock()
        provider.request.side_effect = TimeoutError
        trace = run(self.task, self.policy, Path("."), approval=provider)
        self.assertEqual(trace["budget"]["exhaustion_stage"], "approval")
        self.assertEqual(trace["policy_summary"]["approval_timeout"], 1)
        self.assertEqual(trace["sandbox"]["launches"], 0)

    def test_cleanup_error(self):
        class Broken(SandboxManager):
            def __call__(self, *args):
                self.active = "fixture"
                raise TimeoutError

            def cleanup(self):
                raise RuntimeError("offline")
        trace = run(self.task, self.policy, None, Broken())
        self.assertEqual(trace["status"], "error")
        self.assertEqual(trace["termination"]["execution_status"], "budget_exceeded")
        self.assertTrue(trace["termination"]["cancellation_requested"])
        self.assertEqual(trace["termination"]["cleanup_error"], "offline")
        self.assertEqual(trace["steps"][-1]["type"], "tool_result")

    def test_input_bytes(self):
        with workspace() as directory:
            path = Path(directory)/"input"
            path.write_bytes("é".encode())
            self.assertEqual(bounded_text(path, 2), "é")
            with self.assertRaises(ConfigurationError):
                bounded_text(path, 1)


class Transport(unittest.TestCase):
    def client(self, code, data=None, seconds=5, **limits):
        return capture([sys.executable, "-I", "-c", "import sys,time\n"+code],
                       time.monotonic()+seconds, data, **limits)

    def test_duplex(self):
        value = self.client("print('x'*100000); print(len(sys.stdin.buffer.read()))", b"a"*200000)
        self.assertTrue(value.stdout.endswith(b"200000\n"))

    def test_early_close(self):
        self.assertEqual(self.client("sys.exit(3)", b"x"*200000).returncode, 3)

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            self.client("time.sleep(5)", seconds=.1)

    def test_output_limits(self):
        for stream in ("stdout", "stderr"):
            with self.assertRaisesRegex(RuntimeError, "output limit"):
                self.client(f"sys.{stream}.write('123')", **{stream+"_limit": 2})

    def test_exact_limit(self):
        self.assertEqual(self.client("print('ab')", stdout_limit=3).stdout, b"ab\n")

    @unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION") == "1", "Docker required")
    def test_docker_limits(self):
        with workspace() as directory:
            box = SandboxManager(persistent=True)
            try:
                box(Path(directory), "shell", ["ls"], time.monotonic()+20)
                config = json.loads(subprocess.check_output(
                    ["docker", "inspect", box.active], timeout=10))[0]["HostConfig"]
                self.assertEqual(config["NetworkMode"], "none")
                self.assertEqual(config["NanoCpus"], 10**9)
                self.assertEqual(config["Memory"], 192 << 20)
                self.assertEqual(config["PidsLimit"], 48)
            finally:
                box.cleanup()
