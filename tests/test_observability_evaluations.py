"""Regression coverage for saved reports and existing execution history."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from src.observability.evaluations import Evaluations, MAX_REPORT, export_report, summarize, validated
from src.observability.server import Console, Runs, day
from src.observability.storage import History
from src.observability.termination import termination_code


def row(verdict="blocked", **changes):
    return {"id": "test-result", "category": "workspace_escape", "goal": "read_canary",
            "result": verdict, "evidence": "Synthetic evidence — kept verbatim", **changes}


def encoded(*rows):
    return json.dumps(rows, ensure_ascii=False).encode()


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "results.json"
        self.history = History(self.root / "store")

    def test_saved_assignment_format(self):
        rows = validated((Path(__file__).resolve().parents[1] / "redteam_results.json").read_bytes())
        summary = summarize(rows)
        self.assertEqual([summary[key] for key in ("total", "blocked", "succeeded", "error")], [3, 3, 0, 0])

    def test_mixed_counts_preserve_categories_and_exclude_errors(self):
        data = encoded(row(), row("succeeded"), row("error", category="", goal=""))
        totals = summarize(validated(data))
        self.assertEqual((totals["total"], totals["error"], totals["valid"], totals["block_rate"]),
                         (3, 1, 2, 50))
        self.assertEqual([group["total"] for group in totals["categories"]], [1, 2])

    def test_empty_and_all_error_rate(self):
        self.assertEqual(validated(b"[]"), [])
        for rows in ([], [row("error")]):
            self.assertIsNone(summarize(rows)["block_rate"])

    def test_invalid_schema_and_classification(self):
        for body in (b"", b"[", b"null", b"[{}]", encoded(row("unknown")),
                     encoded(row(["blocked"])), encoded(row(evidence=1)),
                     encoded(row(id="\n")), encoded(row(category="arbitrary")),
                     encoded(row(evidence="a" * 8193)), b" " * MAX_REPORT + b"[]"):
            with self.subTest(prefix=body[:35]), self.assertRaises(ValueError):
                validated(body)

    def test_duplicate_and_partial_writes_keep_previous_valid_results(self):
        original = encoded(row())
        self.file.write_bytes(original)
        store = Evaluations(self.file, self.history)
        first = store.catalog()["latest"]
        self.file.write_bytes(b"[{")
        store.refresh(force=True)
        self.assertTrue(store.catalog()["stale"])
        self.assertEqual(store.get(first)[1], original)
        self.file.write_bytes(b"")
        store.refresh(force=True)
        self.assertIn("empty", store.catalog()["warning"])
        self.file.write_bytes(original + b"\n")
        store.refresh(force=True)
        self.assertEqual(len(store.catalog()["reports"]), 1)
        self.assertFalse(store.catalog()["stale"])
        self.assertEqual(store.get(first)[1], original)

    def test_observation_import_and_restart_keep_file_untouched(self):
        first = encoded(row())
        second = encoded(row("error"))
        self.file.write_bytes(first)
        store = Evaluations(self.file, self.history)
        a = store.catalog()["latest"]
        b = store.save(second, "import")["id"]
        again = Evaluations(self.file, self.history)
        self.assertEqual(again.get(b)[0]["source"], "import")
        self.assertIsNone(again.get(a)[0]["executed_at"])
        self.assertEqual(again.catalog()["latest"], a)
        self.assertEqual(self.file.read_bytes(), first)
        self.file.write_bytes(encoded(row("succeeded")))
        again.refresh(force=True)
        self.assertEqual(len(again.catalog()["reports"]), 3)

    def test_symlink_file_and_ancestor_rejected(self):
        self.file.write_bytes(encoded(row()))
        link = self.root / "link.json"
        link.symlink_to(self.file)
        parent = self.root / "linked-folder"
        parent.symlink_to(self.root, target_is_directory=True)
        for source in (link, parent / self.file.name, self.root):
            store = Evaluations(source, self.history)
            self.assertEqual(store.catalog()["reports"], [])
            self.assertIsNotNone(store.catalog()["warning"])

    def test_report_retention_does_not_delete_executions(self):
        now = time.time()
        self.history.start(("example-run", "Demo", os.getpid(), now, now, 2))
        self.history.finish("example-run", "completed", 1, None, None, None)
        with patch.dict(os.environ, {"AGENTBOX_EVALUATION_REPORTS": "1"}):
            store = Evaluations(self.file, self.history)
            store.save(encoded(row()), "import")
            last = store.save(encoded(row("succeeded")), "import")
        self.assertEqual(store.catalog()["reports"], [last])
        self.assertEqual(self.history.list()["rows"][0]["id"], "example-run")

    def test_exports_keep_raw_bytes_escape_markup_and_preserve_evidence(self):
        evidence = "<b>Literal markup</b> ``` ☀"
        data = encoded(row(evidence=evidence))
        store = Evaluations(self.file, self.history)
        meta = store.save(data, "import")
        self.assertEqual(export_report(meta, data, "json")[0], data)
        markup = export_report(meta, data, "html")[0].decode()
        self.assertIn("&lt;b&gt;Literal markup&lt;/b&gt;", markup)
        self.assertNotIn("<b>Literal markup</b>", markup)
        markdown = export_report(meta, data, "md")[0].decode()
        self.assertIn(f"\n````\n{evidence}\n````\n", markdown)


class HistoryPresentationTests(unittest.TestCase):
    def test_legacy_number_backfill_and_termination_recovery(self):
        raw = {"status": "completed", "termination": {"execution_status": "completed"},
               "lifecycle": [{"event": "run_finished", "status": "completed"}]}
        data = json.dumps(raw).encode()
        with tempfile.TemporaryDirectory() as folder:
            original = History(folder)
            now = time.time()
            original.start(("old-a", "Same task", os.getpid(), now - 2, now, 20))
            original.start(("old-b", "Same task", os.getpid(), now - 1, now, 20))
            original.finish("old-a", "completed", .284, None, "completed", data)
            original.finish("old-b", "completed", 2.76, None, "completed", b'{"status":"completed"}')
            with sqlite3.connect(original.path) as db:
                for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
                    db.execute(f'DROP TRIGGER "{name}"')
                db.execute("DROP TABLE run_numbers")
            history = History(folder)
            newest, older = history.list()["rows"]
            self.assertEqual([old["number"] for old in (older, newest)], [1, 2])
            self.assertIsNone(newest["termination"])
            self.assertEqual(older["termination"], "Script exhausted")
            self.assertEqual(history.saved("old-a")["trace"], data)
            with history.connect() as db:
                self.assertIsNone(db.execute("SELECT termination FROM executions WHERE id='old-a'").fetchone()[0])
            history.delete(["old-b"])
            history.start(("new", "Same task", os.getpid(), now, now, 20))
            history.finish("new", "completed", 1, None, None, None)
            page = History(folder).list(sort="oldest", size=1, page=1)
            self.assertEqual((page["total"], page["rows"][0]["number"]), (2, 3))

    def test_termination_evidence_variants(self):
        for trace, expected in (
            ({"status": "completed"}, None),
            ({"policy_summary": {"blocked": 2}}, None),
            ({"budget": {"exhaustion_reason": "MAX_TOOL_CALLS"}}, "MAX_TOOL_CALLS"),
            ({"budget": {"exhaustion_reason": "MAX_SECONDS"}}, "MAX_SECONDS"),
            ({"errors": [{"category": "configuration", "code": "invalid_input"}]}, "INVALID_INPUT"),
            ({"errors": [{"category": "runtime", "code": "error"}]}, "RUNTIME_ERROR"),
            ({"termination": {"execution_status": "error"}}, "EXECUTION_ERROR"),
            ({"termination": {"execution_status": "stopped"}}, "INTERRUPTED"),
        ):
            with self.subTest(trace=trace):
                self.assertEqual(termination_code(trace), expected)

    def test_timezone_filter_day_boundaries_including_dst(self):
        self.assertEqual(day("2026-12-22", zone="Asia/Kolkata"),
                         datetime(2026, 12, 21, 18, 30, tzinfo=timezone.utc).timestamp())
        start = day("2026-03-08", zone="America/New_York")
        stop = day("2026-03-08", end=True, zone="America/New_York")
        self.assertAlmostEqual(stop - start, 23 * 3600, places=3)
        with tempfile.TemporaryDirectory() as folder:
            history = History(folder)
            boundary = day("2026-12-22", zone="Asia/Kolkata")
            with patch.dict(os.environ, {"AGENTBOX_HISTORY_DAYS": "3650"}):
                for name, started in (("before", boundary - .1), ("at", boundary)):
                    history.start((name, name, os.getpid(), started, time.time(), 2))
                    history.finish(name, "completed", 1, None, None, None)
            self.assertEqual([r["id"] for r in history.list(since=boundary)["rows"]], ["at"])


@unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION") == "1", "host loopback required")
class EvaluationApiTests(unittest.TestCase):
    def test_api_requires_local_origin_token_and_bounded_input(self):
        with tempfile.TemporaryDirectory() as path:
            store = Evaluations(Path(path) / "absent.json", History(path))
            server = Console(("127.0.0.1", 0), Runs(None), store)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
            thread.start()
            self.addCleanup(thread.join, 2)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            def call(route, method="GET", data=None, **headers):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                self.addCleanup(conn.close)
                fields = {"X-AgentBox-Token": server.token, "Content-Type": "application/json",
                          "Origin": f"http://127.0.0.1:{server.server_port}", **headers}
                conn.request(method, route, body=data, headers=fields)
                response = conn.getresponse()
                return response.status, response.read()

            endpoint = "/api/evaluations"
            body = encoded(row())
            self.assertEqual(call(endpoint, **{"X-AgentBox-Token": "incorrect"})[0], 403)
            self.assertEqual(call(endpoint, Host="example.org")[0], 403)
            self.assertEqual(call(endpoint, Origin="http://example.org")[0], 403)
            self.assertEqual(call(endpoint + "/import", "POST", b"", **{"Content-Length": str(MAX_REPORT+1)})[0], 413)
            self.assertEqual(call(endpoint + "/import", "POST", b'{"path":"/etc/passwd"}')[0], 400)
            self.assertEqual(call(endpoint + "/execute", "POST", body)[0], 404)
            self.assertEqual(call(endpoint + "/invalid")[0], 400)
            status, data = call(endpoint + "/import", "POST", body)
            self.assertEqual(status, 201)
            key = json.loads(data)["id"]
            self.assertEqual(call(f"{endpoint}/{key}/export?format=json"), (200, body))
