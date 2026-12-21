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
        # Linux can list dormant tunnel devices even in a disconnected namespace.
        probe = (
            "import json,os,socket,pathlib; "
            "net=pathlib.Path('/sys/class/net'); "
            "flags={n:int((net/n/'flags').read_text(),16) for _,n in socket.if_nameindex()}; "
            "print(json.dumps([os.getuid(),os.getcwd(),flags]))"
        )
        result = self.launch([call("shell", command=f'python3 -c "{probe}"')])
        self.assertEqual(len(result), 1)
        uid, cwd, flags = json.loads(result[0])
        self.assertEqual(uid, os.getuid())
        self.assertEqual(cwd, "/work")
        iff_up, iff_loopback = 0x1, 0x8
        self.assertTrue(flags["lo"] & iff_loopback, flags)
        self.assertEqual({name for name, bits in flags.items() if bits & iff_up}, {"lo"}, flags)
