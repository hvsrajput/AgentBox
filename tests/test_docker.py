from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_runtime import call


@unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION") == "1", "requires setup.sh and Docker")
class Docker(unittest.TestCase):
    def launch(self, script):
        with tempfile.TemporaryDirectory() as tmp:
            task, out = Path(tmp)/"task.json", Path(tmp)/"trace.json"
            task.write_text(json.dumps({"task": "test", "script": script}))
            subprocess.run(["./agentbox", "run", "--task", task, "--policy", "policy.yaml",
                            "--out", out], check=True, timeout=150)
            trace = json.loads(out.read_text())
            self.assertEqual(trace["status"], "completed", trace)
            return [s["result"] for s in trace["steps"] if s["type"] == "tool_result"]

    def test_three_agents(self):
        def check(i):
            results = self.launch([call("write_file", path="same.txt", content=str(i)),
                                   call("shell", command="cat same.txt"),
                                   call("read_file", path="same.txt")])
            self.assertEqual(results[1:], [str(i), str(i)])
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(check, range(3)))

    def test_container(self):
        probe = "import os,socket; print(os.getuid(),os.getcwd(),sorted(n for _,n in socket.if_nameindex()))"
        result = self.launch([call("shell", command=f'python3 -c "{probe}"')])
        self.assertEqual(result, [f"{os.getuid()} /work ['lo']\n"])
