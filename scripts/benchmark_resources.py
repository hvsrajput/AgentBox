"""Sample labeled workers, retaining only the current batch in the report."""
import json
from pathlib import Path
import subprocess
import threading
import time


class Samples:
    def __init__(self):
        self.stop = threading.Event()
        self.rows = []
        self.misses = 0
        self.rss = {}
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.collect, daemon=True)

    def controller(self, process):
        peak = 0
        while process.poll() is None:
            try:
                for line in Path(f"/proc/{process.pid}/status").read_text().splitlines():
                    if line.startswith(("VmRSS:", "VmHWM:")):
                        peak = max(peak, int(line.split()[1]))
            except OSError:
                pass
            if self.stop.wait(.1):
                break
        with self.lock:
            self.rss[process.pid] = peak or None

    def collect(self):
        while not self.stop.wait(.3):
            try:
                listing = subprocess.check_output(
                    ["docker","ps","--filter","label=io.agentbox.run","--format",
                     '{{.ID}} {{.Label "io.agentbox.run"}}'], text=True, timeout=3)
                ids = dict(line.split() for line in listing.splitlines() if line.strip())
                if not ids:
                    continue
                stats = subprocess.run(["docker","stats","--no-stream","--format","{{json .}}",*ids],
                                       text=True, capture_output=True, timeout=5)
                if stats.returncode:
                    self.misses += 1
                for line in stats.stdout.splitlines():
                    row = json.loads(line)
                    label = ids.get(row["ID"][:12])
                    if label:
                        self.rows.append(dict(sandbox_id=label, cpu_percent=float(row["CPUPerc"].strip("%")),
                                              memory=row["MemUsage"].split("/")[0].strip(),
                                              observed_at=time.monotonic()))
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
                self.misses += 1

    def finish(self, ids):
        self.stop.set()
        self.thread.join(10)
        return dict(worker_samples=[r for r in self.rows if r["sandbox_id"] in ids],
                    missed_polls=self.misses, controller_peak_kib=list(self.rss.values()))


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from benchmark_concurrency import main
    main(["--resources", "--repeats", "1", "--no-warmup"])
