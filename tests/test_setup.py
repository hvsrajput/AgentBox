"""Check installer modes without network, sudo, package changes or a live Docker daemon."""
import os
from pathlib import Path
import subprocess
import unittest

from src.workspaces import workspace

ROOT = Path(__file__).resolve().parents[1]


class Installer(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace()))
        self.script = self.root/"setup.sh"
        self.script.write_text((ROOT/"setup.sh").read_text())
        (self.root/"agentbox").touch(mode=0o755)
        self.bin = self.root/".venv/bin"
        self.bin.mkdir(parents=True)
        for name in (".cache/tmp", ".cache/pip", ".runs", "benchmarks", "test-results"):
            (self.root/name).mkdir(parents=True, exist_ok=True)
        for name in ("docker", "python", "sudo"):
            file = self.bin/name
            file.write_text("""#!/bin/sh
echo "$0 $*" >> calls
case "$0" in
    */sudo) exit 20 ;;
    */docker) if [ "$1" = info ]; then echo "${ENGINE:-linux}"; fi ;;
esac
""")
            file.chmod(0o755)

    def invoke(self, *options, engine="linux", status=0):
        proc = subprocess.run(["sh",self.script,*options], cwd="/", capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=10,
                              env=dict(PATH=str(self.bin)+":"+os.defpath, ENGINE=engine))
        self.assertEqual(proc.returncode, status, proc.stderr)
        log = self.root/"calls"
        return log.read_text() if log.exists() else ""

    def test_help(self):
        self.assertFalse(self.invoke("--help"))

    def test_invalid(self):
        self.assertFalse(self.invoke("--invalid", status=2))

    def test_extra(self):
        self.assertFalse(self.invoke("--check","--dev",status=2))

    def test_engine(self):
        self.assertNotIn("build", self.invoke(engine="windows",status=1))

    def test_check(self):
        log = self.invoke("--check")
        self.assertIn("image inspect",log)
        self.assertNotIn("--smoke",log)
        self.assertNotIn("pip install",log)
        self.assertNotIn("build -t",log)

    def test_offline(self):
        log = self.invoke("--offline")
        self.assertIn("--smoke",log)
        for operation in ("pip install","build -t","sudo","apt-get"):
            self.assertNotIn(operation,log)

    def test_dev(self):
        self.assertIn("pip install -r requirements-dev.txt", self.invoke("--dev"))

    def test_no_implicit_setup(self):
        (self.root/".runs").rmdir()
        self.invoke("--check",status=1)
        self.assertFalse((self.root/".runs").exists())
