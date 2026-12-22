from datetime import datetime, timezone, timedelta
import time
import uuid

from .schema import Event, Trace, VERSION
from .summary import summarize_trace


class TraceRecorder:
    def __init__(self, started):
        self.started = started
        self.origin = datetime.now(timezone.utc) - timedelta(seconds=time.monotonic()-started)
        self.run_id = uuid.uuid4().hex
        self.steps = []
        self.lifecycle = []
        self.errors = []
        self.listener = None
        self.event("run_started", elapsed=0)

    def stamp(self, elapsed=None) -> Event:
        seconds = time.monotonic()-self.started if elapsed is None else elapsed
        return Event(sequence=len(self.steps)+len(self.lifecycle)+1, elapsed_ms=seconds*1000,
                     timestamp=(self.origin+timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z"))

    def event(self, event, *, elapsed=None, **fields):
        self.lifecycle.append(dict(event=event, **self.stamp(elapsed), **fields))
        if self.listener is not None:
            self.listener(self.lifecycle[-1])

    def step(self, kind, **fields):
        self.steps.append(dict(step=len(self.steps)+1, type=kind, **self.stamp(), **fields))
        if self.listener is not None:
            self.listener(self.steps[-1])

    def error(self, category, code, message, recoverable=False, **fields):
        self.errors.append(dict(category=category, code=code, message=message, recoverable=recoverable,
                                elapsed_ms=(time.monotonic()-self.started)*1000, **fields))

    def finish(self, trace) -> Trace:
        self.event("run_finished", status=trace["status"])
        last = self.lifecycle[-1]
        elapsed = last["elapsed_ms"]/1000
        trace.update(schema_version=VERSION, run_id=self.run_id, steps=self.steps, errors=self.errors,
                     started_at=self.lifecycle[0]["timestamp"], finished_at=last["timestamp"],
                     elapsed_seconds=elapsed, lifecycle=self.lifecycle)
        if "termination" in trace:
            trace["termination"].update(total_elapsed_seconds=elapsed,
                                        overrun_seconds=max(0, elapsed-trace["budget"]["max_seconds"]))
        trace["summary"] = summarize_trace(trace)
        return trace
