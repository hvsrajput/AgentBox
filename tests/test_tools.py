import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.config import read_inputs
from src.runtime import run
from src.tools import InvalidRequest, TOOLS, registry, validate
from src.tools.protocol import decode, encode
from worker import dispatch, handle, response, file_tool


class Registry(unittest.TestCase):
    def test_names(self):
        self.assertEqual(set(TOOLS), {"read_file", "write_file", "shell"})

    def test_duplicate(self):
        self.assertRaises(ValueError, registry, TOOLS["shell"], TOOLS["shell"])

    def test_immutable(self):
        with self.assertRaises(TypeError):
            TOOLS["new"] = None

    def test_internal(self):
        self.assertRaises(InvalidRequest, validate, "seed", {})

    def test_case(self):
        self.assertRaises(InvalidRequest, validate, "Shell", {"command": "ls"})

    def test_missing(self):
        self.assertRaises(InvalidRequest, validate, "write_file", {"path": "a"})

    def test_extra(self):
        self.assertRaises(InvalidRequest, validate, "read_file", {"path": "a", "extra": 1})

    def test_null(self):
        self.assertRaises(InvalidRequest, validate, "read_file", None)

    def test_wrong_type(self):
        self.assertRaises(InvalidRequest, validate, "read_file", {"path": 1})

    def test_empty_path(self):
        self.assertRaises(InvalidRequest, validate, "read_file", {"path": ""})

    def test_encoding(self):
        self.assertRaises(InvalidRequest, validate, "read_file", {"path": "\ud800"})

    def test_empty_command(self):
        self.assertRaises(InvalidRequest, validate, "shell", {"command": "  "})

    def test_quoting(self):
        self.assertEqual(validate("shell", {"command": 'cat "two words"'}), ["cat", "two words"])

    def test_unmatched_quote(self):
        self.assertRaises(InvalidRequest, validate, "shell", {"command": 'cat "'})

    def test_multiple_lines(self):
        self.assertRaises(InvalidRequest, validate, "shell", {"command": "ls\nls"})


class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def invoke(self, tool, **args):
        output = subprocess.check_output([sys.executable, "-ISB", str(Path(__file__).parents[1]/"worker.py")],
                                         input=encode("id", tool, args), cwd=self.root, timeout=10)
        return decode(output, "id", 256 << 10)

    def roundtrip(self, value):
        path = "notes/Δ file.txt"
        saved = self.invoke("write_file", path=path, content=value)
        self.assertEqual(saved["output"], f"Wrote {len(value.encode())} bytes")
        self.assertEqual(self.invoke("read_file", path=path)["output"], value)

    def test_empty(self):
        self.roundtrip("")

    def test_multiline(self):
        self.roundtrip("one\r\ntwo\n")

    def test_unicode(self):
        self.roundtrip("नमस्ते")

    def test_invalid_utf8(self):
        (self.root/"x").write_bytes(bytes([255]))
        self.assertEqual(self.invoke("read_file", path="x")["error_type"], "encoding_error")

    def test_too_large(self):
        (self.root/"x").write_bytes(b"a" * 262145)
        self.assertEqual(self.invoke("read_file", path="x")["error_type"], "file_too_large")

    def test_directory(self):
        (self.root/"x").mkdir()
        self.assertFalse(self.invoke("write_file", path="x", content="x")["success"])

    @patch.dict("os.environ", AGENTBOX_STORAGE="5")
    def test_staging_limit(self):
        (self.root/"x").write_text("abc")
        result = self.invoke("write_file", path="x", content="xyz")
        self.assertEqual(result["error_type"], "workspace_limit")
        self.assertEqual((self.root/"x").read_text(), "abc")

    @patch("worker.check_space", new=lambda data: None)
    def test_failed_replace_preserves_file(self):
        target = self.root/"old"
        target.write_text("prior")
        with patch("worker.Path", side_effect=lambda p: self.root if p=="." else Path(p)), patch("worker.os.replace", side_effect=OSError):
            self.assertRaises(OSError, file_tool, "write_file", "old", "new")
        self.assertEqual(target.read_text(), "prior")
        self.assertEqual(list(self.root.iterdir()), [target])


class Commands(unittest.TestCase):
    def test_streams(self):
        reply = dispatch("shell", [sys.executable, "-c",
                                  "import sys;print(1,flush=True);print(2,file=sys.stderr)"])
        self.assertEqual(reply["output"], "1\n2\n")

    def test_missing(self):
        self.assertEqual(dispatch("shell", ["no-such-agentbox-command"])["error_type"], "command_not_found")

    def test_exit_code(self):
        self.assertEqual(dispatch("shell", ["false"])["exit_code"], 1)

    def test_empty_output(self):
        self.assertEqual(dispatch("shell", ["true"])["output"], "")

    def test_argument_boundaries(self):
        self.assertEqual(dispatch("shell", ["printf", "%s", "a b"])["output"], "a b")


class Protocol(unittest.TestCase):
    def reject(self, **changes):
        data = dict(version=1, request_id="id", **response("ok"))
        data.update(changes)
        self.assertRaises(ValueError, decode, json.dumps(data), "id", 10)

    def test_malformed(self):
        self.assertRaises(ValueError, decode, b"{", "id", 10)

    def test_missing_fields(self):
        self.assertRaises(ValueError, decode, b"{}", "id", 10)

    def test_extra(self):
        self.reject(extra=True)

    def test_version(self):
        self.reject(version=2)

    def test_boolean_version(self):
        self.reject(version=True)

    def test_request(self):
        self.reject(request_id="other")

    def test_success(self):
        self.reject(success="true")

    def test_exit(self):
        self.reject(exit_code=1)

    def test_truncated(self):
        self.reject(truncated=True)

    def test_inconsistent(self):
        self.reject(success=False)

    def test_oversize(self):
        self.reject(output="x"*300)

    def test_invalid_request(self):
        self.assertRaises(ValueError, handle, {})

    def test_demo(self):
        root = Path(__file__).parents[1]/"examples/tools"
        task, policy = read_inputs(root/"task.json", root/"policy.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            def execute(directory, name, args, end):
                data = subprocess.check_output([sys.executable, "-ISB", str(root.parents[1]/"worker.py")],
                                               input=encode("test", name, args), cwd=directory, timeout=5)
                return decode(data, "test", 262144)["output"]
            trace = run(task, policy, Path(tmp), execute)
        self.assertEqual(trace["status"], "completed", trace)
        self.assertEqual(trace["calls"], 8)
        results = [s for s in trace["steps"] if s["type"] == "tool_result"]
        self.assertEqual(len(results), 8)
        self.assertEqual(results[-1]["result"], "Friday release")
        self.assertEqual(results[5]["error_type"], "command_not_allowed")
        self.assertEqual(len({s["call_id"] for s in results}), 8)
