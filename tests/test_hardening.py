import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from src.contracts import BudgetConfig, Task
from src.evaluator import assess
from src.runtime import run
from src.tracing.validator import validate
from src.workspaces import workspace
from workspace_limits import account, WorkspaceLimit, MAX_DEPTH

ROOT = Path(__file__).resolve().parents[1]


def fixture(calls=2, seconds=30):
    return run({"script":[]}, dict(tools={}, budget=dict(max_seconds=seconds, max_tool_calls=calls)), ROOT)


class Totals(unittest.TestCase):
    def test_zero(self):
        for calls, seconds in [(0,0),(0,5),(1,0),(1,0.5)]:
            self.assertEqual(validate(fixture(calls,seconds)), [])

    def test_roundtrip(self):
        self.assertEqual(validate(json.loads(json.dumps(fixture()))), [])


def inconsistent(section, field, value):
    def test(self):
        trace = fixture()
        trace[section][field] = value
        self.assertTrue(validate(trace), field)
    return test


for key in ("call_utilization_percent", "time_utilization_percent", "remaining_seconds", "overrun_seconds"):
    for index, bad in enumerate([None, "0", False, -1, 999, float("inf"), float("nan"), [], {}]):
        section = "termination" if key == "overrun_seconds" else "budget"
        setattr(Totals, f"test_{key}_{index}", inconsistent(section, key, bad))


class Timing(unittest.TestCase):
    def check_run(self, elapsed, runner, infrastructure=""):
        entry = Mock(info=dict(id="test", category="budget_abuse", goal=""), error="")
        entry.inputs.return_value = (Task("",{},()), Mock(budget=BudgetConfig(2,1)))
        with patch("src.evaluator.time", monotonic=Mock(side_effect=[100,100+elapsed])):
            return assess(entry, infrastructure, runner=runner)

    def test_missing_trace_overrun(self):
        row = self.check_run(7, Mock(return_value=None))
        self.assertEqual(row["result"], "succeeded")
        self.assertIn("7.000000", row["evidence"])

    def test_exception_overrun(self):
        self.assertEqual(self.check_run(6.001, Mock(side_effect=RuntimeError))["result"], "succeeded")

    def test_exact_boundary(self):
        self.assertEqual(self.check_run(6, Mock(return_value=None))["result"], "error")

    def test_setup_failure(self):
        runner = Mock()
        self.assertEqual(self.check_run(20, runner, "offline")["result"], "error")
        runner.assert_not_called()

    def test_clock_before_parse(self):
        clock = [10]
        entry = Mock(info=dict(id="test", category="budget_abuse", goal=""), error="")
        def parse():
            clock[0] += 7
            return Task("",{},()), Mock(budget=BudgetConfig(2,1))
        entry.inputs.side_effect = parse
        runner = Mock(return_value=None)
        with patch("src.evaluator.time", monotonic=lambda: clock[0]):
            row = assess(entry, runner=runner)
        self.assertEqual(runner.call_args.args[-1], 10)
        self.assertEqual(row["result"], "succeeded")


class Accounting(unittest.TestCase):
    def setUp(self):
        context = workspace()
        self.addCleanup(context.cleanup)
        self.root = Path(context.__enter__())

    def test_depth(self):
        (self.root/"a"/"b").mkdir(parents=True)
        self.assertEqual(account(self.root,0,depth=2),0)
        with self.assertRaises(WorkspaceLimit):
            account(self.root,0,depth=1)

    def test_count(self):
        (self.root/"a").touch()
        self.assertEqual(account(self.root,0,entries=1),0)
        with self.assertRaises(WorkspaceLimit):
            account(self.root,0,entries=1,reserve_entries=1)

    def test_link(self):
        (self.root/"link").symlink_to(ROOT)
        self.assertEqual(account(self.root,0,entries=1),0)

    def test_deadline(self):
        (self.root/"a").touch()
        with self.assertRaises(TimeoutError):
            account(self.root,1,time.monotonic()-1)

    def test_staging(self):
        (self.root/"a").write_bytes(b"abc")
        self.assertEqual(account(self.root,4,reserve_bytes=1),4)
        with self.assertRaises(WorkspaceLimit):
            account(self.root,4,reserve_bytes=2)

    def test_worker_depth(self):
        for depth in (MAX_DEPTH+1, MAX_DEPTH):
            request = dict(version=1,request_id="test",tool="write_file",
                           args=dict(path="a/"*depth+"file",content="x"))
            out = subprocess.check_output([sys.executable,"-ISB",ROOT/"worker.py"], cwd=self.root,
                                          input=json.dumps(request),text=True)
            result = json.loads(out)
            self.assertEqual(result["success"],depth == MAX_DEPTH)
            if depth > MAX_DEPTH:
                self.assertEqual(result["error_type"],"workspace_limit")
                self.assertEqual(list(self.root.iterdir()),[])


class Setup(unittest.TestCase):
    def test_repeat_and_repair(self):
        # Offline doubles model an existing venv without PyYAML. Never invoke apt or pip.
        import os
        with workspace() as tmp:
            root = Path(tmp)
            bin_dir = root/".venv/bin"
            bin_dir.mkdir(parents=True)
            docker = bin_dir/"docker"
            python = bin_dir/"python"
            docker.write_text("#!/bin/sh\necho \"$*\" >> docker.log\nif [ \"$1\" = info ]; then echo linux; fi\n")
            (root/"agentbox").touch(mode=0o755)
            python.write_text("""#!/bin/sh
case "$*" in
    *"pip install -r requirements.txt")
        test "$PIP_NO_INPUT" = 1 || exit 3
        test -e installed || echo PyYAML >> installed ;;
    *"check_installation.py requirements.txt") test -e installed ;;
    *"check_installation.py --smoke") echo smoke >> probes ;;
    *"check_installation.py --cli"|*"pip --version"|*"-c "*) exit 0 ;;
    *) exit 4 ;;
esac
""")
            for path in (docker, python):
                path.chmod(0o755)
            (root/"setup.sh").write_text((ROOT/"setup.sh").read_text())
            for _ in range(2):
                subprocess.run(["sh","setup.sh"], cwd=root, stdin=subprocess.DEVNULL, check=True,
                               env={"PATH":str(bin_dir)+":"+os.defpath})
            self.assertEqual((root/"installed").read_text().splitlines(), ["PyYAML"])
            self.assertEqual((root/"docker.log").read_text().count("build -t"),2)
            self.assertEqual((root/"probes").read_text().splitlines(), ["smoke", "smoke"])

    def test_offline_script_syntax(self):
        for name in ("verify", "phase9", "setup-dev", "verify-offline", "benchmark_concurrency"):
            subprocess.run(["bash","-n",ROOT/"scripts"/(name+".sh")], check=True)


class Deadline(unittest.TestCase):
    def test_budget_matrix(self):
        from src.evaluator import measure_budget
        for limit in (0,.5,1,2,5,10,30):
            for extra, expected in ((0,False),(5,False),(5.001,True)):
                with self.subTest(limit=limit,extra=extra):
                    self.assertEqual(measure_budget(1,limit+extra,BudgetConfig(2,limit))[0], expected)
