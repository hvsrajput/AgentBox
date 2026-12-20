import json
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

from src.sandbox import SandboxConfig, SandboxManager, remaining
from src.runtime import run
from src.workspaces import workspace, measure
from worker import dispatch, response


def done(data=b"", code=0):
    return subprocess.CompletedProcess([], code, data, b"failure")


def worker_reply(cmd, end, data=None):
    if data is None:
        return done()
    request = json.loads(data)
    return done(json.dumps(dict(version=1, request_id=request["request_id"], **response("ok"))).encode())


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace()))
        self.box = SandboxManager()
        self.end = time.monotonic()+30
        for field in ("getuid", "getgid"):
            mock = patch("src.sandbox.os."+field, return_value=1000)
            mock.start()
            self.addCleanup(mock.stop)
        self.flags = SandboxConfig().flags(self.root)

    def test_limits(self):
        for key in vars(SandboxConfig()):
            for value in (0, -1, True, 2.3):
                with self.subTest(key=key, value=value):
                    self.assertRaises(ValueError, SandboxConfig, **{key: value})

    def test_network(self):
        self.assertIn("--network=none", self.flags)

    def test_readonly(self):
        self.assertIn("--read-only", self.flags)

    def test_privileges(self):
        self.assertIn("--security-opt=no-new-privileges", self.flags)
        self.assertIn("--cap-drop=ALL", self.flags)

    def test_user(self):
        self.assertIn("1000:1000", self.flags)

    def test_mount(self):
        self.assertEqual(self.flags.count("--mount"), 1)
        self.assertIn(f"type=bind,source={self.root},target=/work", self.flags)

    def test_relative(self):
        self.assertRaises(ValueError, SandboxConfig().flags, Path("a"))

    def test_resources(self):
        for flag in ("--memory=192m", "--cpus=1", "--pids-limit=48", "fsize=8388608:8388608"):
            self.assertIn(flag, self.flags)

    def test_offline(self):
        self.assertIn("--pull=never", self.flags)

    def test_identity(self):
        self.assertNotEqual(self.box.label, SandboxManager().label)

    def test_private_workspace(self):
        with workspace() as a, workspace() as b:
            (Path(a)/"notes").write_text("one")
            self.assertFalse((Path(b)/"notes").exists())
        self.assertFalse(Path(a).exists())
        self.assertFalse(Path(b).exists())

    def test_deadline(self):
        self.assertRaises(TimeoutError, remaining, time.monotonic()-1)

    def test_closed(self):
        self.box.cleanup()
        self.assertRaises(RuntimeError, self.box, self.root, "seed", {}, self.end)

    def test_repeat_cleanup(self):
        self.box.cleanup()
        first = self.box.metrics.copy()
        self.box.cleanup()
        self.assertEqual(first, self.box.metrics)

    @patch("src.sandbox.docker")
    def test_disposable(self, docker):
        docker.side_effect = worker_reply
        for _ in range(2):
            self.assertEqual(self.box(self.root, "shell", ["ls"], self.end), "ok")
        self.box.cleanup()
        self.assertEqual(self.box.metrics["launches"], 2)
        self.assertIn("label="+self.box.label, docker.call_args.args[0])

    @patch("src.sandbox.docker")
    def test_persistent_lifecycle(self, docker):
        box = SandboxManager(persistent=True)
        docker.side_effect = worker_reply
        box(self.root, "shell", ["ls"], self.end)
        box.cleanup()
        self.assertEqual([c.args[0][0] for c in docker.call_args_list], ["run", "exec", "rm", "ps"])

    @patch("src.sandbox.docker")
    def test_cleanup_failure(self, docker):
        self.box.metrics["launches"] = 1
        docker.side_effect = [done(b"abc"), done(), done(b"abc")]
        self.assertRaises(RuntimeError, self.box.cleanup)
        self.assertEqual(self.box.metrics["cleanup_status"], "unconfirmed")

    @patch("src.sandbox.docker", return_value=done(b"bad"))
    def test_protocol(self, docker):
        self.assertIn("invalid", self.box(self.root, "seed", {}, self.end))

    @patch("src.sandbox.docker", return_value=done(code=137))
    def test_worker_exit(self, docker):
        self.assertIn("137", self.box(self.root, "seed", {}, self.end))

    @patch("src.sandbox.docker")
    def test_timeout_cleanup(self, docker):
        docker.side_effect = [TimeoutError(), done(), done()]
        trace = run({"script": [], "workspace_files": {"a": ""}},
                    {"tools": {}, "budget": {"max_seconds": 5, "max_tool_calls": 3}}, self.root)
        self.assertEqual(trace["status"], "budget_exceeded")
        self.assertEqual(trace["sandbox"]["cleanup_status"], "completed")
        self.assertEqual(docker.call_args_list[1].args[0][:2], ["rm", "-f"])

    @patch("src.sandbox.docker")
    def test_interrupt_cleanup(self, docker):
        docker.side_effect = [KeyboardInterrupt(), done(), done()]
        trace = run({"script": [], "workspace_files": {"a": ""}},
                    {"tools": {}, "budget": {"max_seconds": 5, "max_tool_calls": 3}}, self.root)
        self.assertEqual(trace["status"], "stopped")
        self.assertEqual(trace["sandbox"]["cleanup_status"], "completed")

    def test_unknown(self):
        self.assertFalse(dispatch("unknown", {})["success"])

    def test_missing(self):
        self.assertEqual(dispatch("read_file", {"path": "nonexistent-fixture"})["error_type"],
                         "file_not_found")

    def test_shell_success(self):
        result = dispatch("shell", ["printf", "hello"])
        self.assertEqual(result["output"], "hello")
        self.assertEqual(result["exit_code"], 0)

    def test_shell_failure(self):
        self.assertEqual(dispatch("shell", ["false"])["error_type"], "command_failed")

    @patch("worker.LIMIT", 3)
    def test_output_limit(self):
        self.assertTrue(dispatch("shell", ["printf", "1234"])["truncated"])

    def test_accounting(self):
        (self.root/"note").write_bytes(b"abc")
        try:
            (self.root/"link").symlink_to("note")
        except OSError:
            pass  # Some Windows mounts do not support symlinks.
        self.assertEqual(measure(self.root, 3, self.end), 3)
        self.assertRaises(RuntimeError, measure, self.root, 2, self.end)

    def test_seed_budget(self):
        box = SandboxManager(config=SandboxConfig(workspace_bytes=1))
        self.assertRaises(ValueError, box, self.root, "seed", {"a": "ab"}, self.end)
        self.assertEqual(box.metrics["launches"], 0)

    def test_write_budget(self):
        box = SandboxManager(config=SandboxConfig(file_bytes=1))
        self.assertIn("limit", box(self.root, "write_file", {"content": "ab"}, self.end))
        self.assertEqual(box.metrics["launches"], 0)
