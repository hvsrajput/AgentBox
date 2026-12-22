#!/usr/bin/env python3
"""Optional Chrome/Playwright check of console layout and browser formatting."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.observability.storage import History

VIEWPORTS = ((1920, 1080), (1440, 900), (1366, 768), (1280, 720),
             (1024, 768), (768, 1024), (390, 844), (375, 812))
VIEWS = (
    ("trace", "Execution trace"), ("replay", "Execution replay"),
    ("policy", "Policy simulator"), ("monitor", "Live monitor"),
    ("audit", "Audit report"), ("history", "Run history"), ("evaluation", "Evaluation"),
)


def wait_for_console(process, port):
    for _ in range(80):
        if process.poll() is not None:
            raise RuntimeError("The console exited before accepting requests.")
        conn = HTTPConnection("127.0.0.1", port, timeout=.2)
        try:
            conn.request("GET", "/api/health")
            if conn.getresponse().status == 200:
                return
        except OSError:
            time.sleep(.05)
        finally:
            conn.close()
    raise RuntimeError("Timed out waiting for the console.")


def verify(url, run_id):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        chrome = os.getenv("AGENTBOX_CHROME")
        browser = playwright.chromium.launch(executable_path=chrome)
        context = browser.new_context(viewport={"width": 1440, "height": 900},
                                      timezone_id="America/New_York",
                                      permissions=["clipboard-read", "clipboard-write"])
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(f"{url}/") else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{url}/#/history")
        record = page.locator(".history-table tbody tr").first
        expect(record.locator(".history-task strong")).to_have_text("Synthetic layout fixture")
        expect(record.locator(".run-number")).to_have_text("#0001")
        expect(record.locator(".history-id")).to_contain_text(f"{run_id[:8]}…{run_id[-4:]}")
        assert record.locator(".history-task strong").bounding_box()["y"] < record.locator(".history-id").bounding_box()["y"]
        record.get_by_role("button", name="Copy full run identifier").click()
        assert page.evaluate("navigator.clipboard.readText()") == run_id
        expect(record.locator(".duration")).to_have_text("284 ms")
        page.locator("#timezone").select_option("Asia/Kolkata")
        expect(record.locator("time")).to_contain_text("IST")
        expect(record.locator("time")).to_have_attribute("datetime", "2026-12-21T18:45:00.000Z")
        page.locator("#history-from").fill("2026-12-22")
        expect(record).to_be_visible()
        page.locator("#timezone").select_option("UTC")
        expect(page.locator(".history-table tbody tr")).to_have_count(0)
        page.locator("#timezone").select_option("Asia/Kolkata")
        expect(record).to_be_visible()
        page.locator("#history-from").fill("")
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            for route, heading in VIEWS:
                page.locator(f'nav a[href="#/{route}"]').click()
                expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (route, width, height)
                if route == "history":
                    expect(record.locator("time")).to_be_visible()
                if route == "evaluation":
                    expect(page.locator(".metrics").get_by_text("03", exact=True)).to_have_count(2)
                    expect(page.locator("#eval-row-0")).to_be_visible()
        page.evaluate("""() => {
            window.print = () => document.body.dataset.printed =
                document.querySelector('#evaluation-print').textContent;
        }""")
        page.get_by_role("button", name="EXPORT REPORT").click()
        page.get_by_role("button", name="PRINT / PDF").click()
        assert "Host listener accepted 0 connections" in page.locator("body").get_attribute("data-printed")
        assert not errors, errors
        print("56 view/viewport combinations, history IDs, clipboard, duration and timezone filters verified.")


def main():
    with TemporaryDirectory(prefix="agentbox-console-layout-") as directory:
        folder = Path(directory)
        history = History(folder)
        run_id = "0123456789abcdef0123456789abcdef"
        started = datetime(2026, 12, 21, 18, 45, tzinfo=timezone.utc).timestamp()
        history.start((run_id, "Synthetic layout fixture", os.getpid(), started, time.time(), 20))
        history.finish(run_id, "completed", .284, None, None, b'{"steps":[]}')
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen([sys.executable, "-m", "src.observability.server", "--port", str(port),
                                    "--history-dir", directory], cwd=ROOT, stdout=subprocess.DEVNULL)
        try:
            wait_for_console(process, port)
            verify(f"http://127.0.0.1:{port}", run_id)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                process.wait(timeout=8)


if __name__ == "__main__":
    main()
