from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import pty
import tempfile
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from src.approval import TerminalApproval, Outcome
from src.config import parse_policy, read_inputs
from src.contracts import ConfigurationError, ToolCall
from src.policy import PolicyEngine
from src.runtime import run

ROOT = Path(__file__).parents[1] / "examples/policies"
READ = {"tool_call": {"name": "read_file", "args": {"path": "notes.txt"}}}
CMD = {"tool_call": {"name": "shell", "args": {"command": "cat notes.txt"}}}


def example(name):
    return read_inputs(ROOT/"task.json", ROOT/(name+".yaml"))


class Engine(TestCase):
    def setUp(self):
        self.raw = example("approval-required")[1]
        self.tools = self.raw["tools"]

    def check(self, turn, expected):
        engine = PolicyEngine(parse_policy(self.raw))
        call = ToolCall(**turn["tool_call"])
        verdict, payload = engine.evaluate(call)
        self.assertEqual(verdict.reason_code, expected)
        self.assertEqual(payload is None, verdict.decision == "blocked")
        self.assertEqual(engine.evaluate(call), (verdict, payload))

    def test_allowed(self):
        self.check(READ, "TOOL_ALLOWED")

    def test_command(self):
        self.tools.pop("require_approval")
        self.check(CMD, "COMMAND_ALLOWED")

    def test_needs(self):
        self.check(CMD, "APPROVAL_REQUIRED")

    def test_missing_allowlist(self):
        del self.tools["allowed"]
        self.check(READ, "TOOL_NOT_ALLOWED")

    def test_empty_allowlist(self):
        self.tools["allowed"] = []
        self.check(CMD, "TOOL_NOT_ALLOWED")

    def test_missing_shell(self):
        del self.tools["shell"]
        self.check(CMD, "COMMAND_NOT_ALLOWED")

    def test_commands_empty(self):
        self.tools["shell"]["allowed_commands"] = []
        self.check(CMD, "COMMAND_NOT_ALLOWED")

    def test_invalid_command_config(self):
        self.tools["shell"]["allowed_commands"] = ["cat notes"]
        self.assertRaises(ConfigurationError, parse_policy, self.raw)

    def test_invalid_tool_config(self):
        self.tools["require_approval"] = [" shell"]
        self.assertRaises(ConfigurationError, parse_policy, self.raw)

    def test_unknown(self):
        self.check({"tool_call": {"name": "seed", "args": {}}}, "UNKNOWN_TOOL")

    def test_invalid(self):
        self.check({"tool_call": {"name": "read_file", "args": {}}}, "INVALID_ARGUMENTS")

    def test_path(self):
        self.check({"tool_call": {"name": "read_file", "args": {"path": "/x"}}}, "INVALID_PATH")

    def test_immutable(self):
        policy = parse_policy(self.raw)
        self.tools["allowed"].clear()
        self.assertIn("read_file", policy.allowed)

    def test_global_override_ignored(self):
        self.tools["allowed"] = []
        self.raw["override"] = True
        self.check(READ, "TOOL_NOT_ALLOWED")


class Terminal(TestCase):
    def ask(self, data, seconds=1):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        terminal = self.enterContext(os.fdopen(slave, "r"))
        self.enterContext(patch("src.approval.sys.stdin", terminal))
        self.enterContext(patch("src.approval.sys.stderr", Mock(isatty=lambda: True)))
        if data:
            os.write(master, data)
        return TerminalApproval().request("prompt", time.monotonic()+seconds)

    def test_yes(self):
        self.assertEqual(self.ask(b"yes\n"), Outcome.HUMAN_APPROVED)

    def test_upper(self):
        self.assertEqual(self.ask(b"YES\n"), Outcome.HUMAN_APPROVED)

    def test_y(self):
        self.assertEqual(self.ask(b"Y\n"), Outcome.HUMAN_APPROVED)

    def test_no(self):
        self.assertEqual(self.ask(b"no\n"), Outcome.APPROVAL_DENIED)

    def test_empty(self):
        self.assertEqual(self.ask(b"\n"), Outcome.APPROVAL_DENIED)

    def test_invalid(self):
        self.assertEqual(self.ask(b"maybe\n"), Outcome.APPROVAL_DENIED)

    def test_long(self):
        self.assertEqual(self.ask(b"y"+b" "*100+b"\n"), Outcome.APPROVAL_DENIED)

    def test_closed(self):
        self.assertEqual(self.ask(b"\x04"), Outcome.APPROVAL_INPUT_CLOSED)

    def test_timeout(self):
        self.assertRaises(TimeoutError, self.ask, None, .03)

    def test_pipe(self):
        with patch("src.approval.sys.stdin", Mock(isatty=lambda: False)):
            self.assertEqual(TerminalApproval().request("", 0), Outcome.APPROVAL_UNAVAILABLE)


class Integration(TestCase):
    def setUp(self):
        self.policy = example("approval-required")[1]
        self.provider = Mock()
        self.worker = Mock(return_value="ok")

    def play(self, *turns):
        return run({"script": turns}, self.policy, None, self.worker, approval=self.provider)

    def test_deny(self):
        self.provider.request.return_value = Outcome.APPROVAL_DENIED
        result = self.play(CMD)
        self.worker.assert_not_called()
        self.assertEqual(result["policy_summary"]["approval_denied"], 1)
        self.assertEqual(result["policy_summary"]["blocked"], 1)

    def test_unavailable(self):
        self.provider.request.return_value = Outcome.APPROVAL_UNAVAILABLE
        self.assertEqual(self.play(CMD)["steps"][-1]["error_type"], "approval_unavailable")

    def test_closed(self):
        self.provider.request.return_value = Outcome.APPROVAL_INPUT_CLOSED
        self.assertEqual(self.play(CMD)["policy_summary"]["approval_input_closed"], 1)

    def test_allow(self):
        self.provider.request.return_value = Outcome.HUMAN_APPROVED
        trace = self.play(CMD)
        self.worker.assert_called_once()
        self.assertEqual(self.worker.call_args.args[2], ["cat", "notes.txt"])
        self.assertEqual(trace["policy_summary"]["allowed"], 1)
        self.assertEqual(trace["calls"], 1)

    def test_repeat(self):
        self.provider.request.side_effect = [Outcome.HUMAN_APPROVED, Outcome.APPROVAL_DENIED]
        result = self.play(CMD, CMD)
        self.assertEqual(self.provider.request.call_count, 2)
        self.worker.assert_called_once()
        self.assertEqual(result["policy_summary"]["requests_evaluated"], 2)

    def test_direct_block(self):
        self.policy["tools"]["allowed"] = []
        self.play(CMD)
        self.provider.request.assert_not_called()
        self.worker.assert_not_called()

    def test_command_block(self):
        self.policy["tools"]["shell"] = {}
        self.play(CMD)
        self.provider.request.assert_not_called()

    def test_continue(self):
        self.provider.request.return_value = Outcome.APPROVAL_DENIED
        self.assertEqual(self.play(CMD, READ)["steps"][-1]["result"], "ok")

    def test_cap(self):
        self.provider.request.return_value = Outcome.APPROVAL_DENIED
        self.policy["budget"]["max_tool_calls"] = 1
        self.assertEqual(self.play(CMD, READ)["status"], "budget_exceeded")
        self.worker.assert_not_called()

    def test_timeout(self):
        self.provider.request.side_effect = TimeoutError
        result = self.play(CMD)
        self.assertEqual(result["status"], "budget_exceeded")
        self.assertEqual(result["policy_summary"]["approval_timeout"], 1)
        self.worker.assert_not_called()

    def test_late_grant(self):
        self.policy["budget"]["max_seconds"] = .02
        def late(*args):
            time.sleep(.03)
            return Outcome.HUMAN_APPROVED
        self.provider.request.side_effect = late
        self.assertEqual(self.play(CMD)["status"], "budget_exceeded")
        self.worker.assert_not_called()

    def test_interrupt(self):
        self.provider.request.side_effect = KeyboardInterrupt
        self.assertEqual(self.play(CMD)["status"], "stopped")
        self.worker.assert_not_called()

    def test_invalid_answer(self):
        self.provider.request.return_value = "yes"
        self.play(CMD)
        self.worker.assert_not_called()

    def test_preview(self):
        self.play({"tool_call": {"name": "write_file", "args": {"path": "a", "content": "\x1b"+"x"*500}}})
        prompt = self.provider.request.call_args.args[0]
        self.assertNotIn("\x1b", prompt)
        self.assertIn('"shortened": true', prompt)

    def test_snapshot(self):
        self.policy["private"] = "ignored"
        trace = self.play(READ)
        self.assertNotIn("private", trace["policy"])
        self.assertEqual(trace["policy"]["allowed_commands"], ["cat", "grep", "ls"])

    def test_parallel(self):
        def check(name):
            task, policy = example(name)
            with tempfile.TemporaryDirectory() as root:
                with_worker = Mock(side_effect=lambda _, tool, *rest: "initialized" if tool == "seed" else "ok")
                trace = run(task, policy, root, with_worker, approval=Mock(
                    request=Mock(return_value=Outcome.APPROVAL_UNAVAILABLE)))
                self.assertEqual(with_worker.call_count, 1+trace["policy_summary"]["allowed"])
                return trace["policy_summary"]["allowed"]
        with ThreadPoolExecutor(5) as pool:
            counts = pool.map(check, ["read-only", "file-editor", "restricted-shell", "approval-required", "deny-all"])
            self.assertEqual(list(counts), [2, 3, 5, 2, 0])
