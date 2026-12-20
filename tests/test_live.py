import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unittest

from src.runtime import run
from src.workspaces import workspace


def probe(code, seconds=20):
    task = {"script": [{"tool_call": {"name": "shell", "args": {"command": f'python3 -c "{code}"'}}}]}
    policy = {"tools": {"allowed": ["shell"], "shell": {"allowed_commands": ["python3"]}},
              "budget": {"max_seconds": seconds, "max_tool_calls": 2}}
    with workspace() as root:
        return run(task, policy, Path(root))


@unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION") == "1", "Docker required")
class Live(unittest.TestCase):
    def result(self, code):
        trace = probe(code)
        self.assertEqual(trace["status"], "completed", trace)
        self.assertEqual(trace["sandbox"]["cleanup_status"], "completed")
        step = trace["steps"][-1]
        self.assertTrue(step["success"], step)
        return step["result"].strip()

    def test_overlap(self):
        code = "import time; a=time.time_ns(); time.sleep(3); print(a,time.time_ns())"
        with ThreadPoolExecutor(3) as pool:
            intervals = [list(map(int, line.split())) for line in pool.map(self.result, [code]*3)]
        overlap = min(b for a, b in intervals)-max(a for a, b in intervals)
        print("Three-worker overlap in seconds", overlap/1e9)
        self.assertGreater(overlap, 0)

    def test_timeout(self):
        trace = probe("import time; time.sleep(20)", 4)
        self.assertEqual(trace["status"], "budget_exceeded", trace)
        self.assertEqual(trace["sandbox"]["cleanup_status"], "completed")
        self.assertLess(trace["elapsed_seconds"], 9)

    def test_root(self):
        self.assertEqual(self.result("import os; print(os.statvfs('/').f_flag & os.ST_RDONLY)"), "1")

    def test_privileges(self):
        result = self.result("print(open('/proc/self/status').read())")
        values = dict(line.split(':', 1) for line in result.splitlines() if ':' in line)
        self.assertEqual(int(values["CapEff"], 16), 0)
        self.assertEqual(int(values["NoNewPrivs"]), 1)

    def test_limits(self):
        result = self.result("import resource; print(resource.getrlimit(resource.RLIMIT_FSIZE)[0])")
        self.assertEqual(int(result), 8 << 20)
