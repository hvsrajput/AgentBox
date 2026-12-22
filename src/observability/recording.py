"""Non-blocking recorder handoff, active only for explicitly opted-in CLI runs."""
from datetime import datetime
from queue import Empty, Full, Queue
from threading import Event, Thread
import json
import os
import re
import time

from .storage import History
from .termination import termination_code
from .trace import MAX_TRACE, json_bytes, obj, text

MAX_QUEUE = 128
SENSITIVE = re.compile(
    r"(?i)(\b(?:password|passwd|token|authorization|api[_-]?key|secret|cookie)\b"
    r"[\s\"']*[:=][\s\"']*)(?:bearer\s+)?[^\s,;}\"']+|"
    r"\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|AKIA)[A-Za-z0-9_-]{12,}\b")
KEY = re.compile(r"(?i)password|passwd|token|authorization|api[_-]?key|secret|cookie")
PRIVATE_FILE = re.compile(r"(?i)(?:^|/)(?:\.env(?:\.[^/]+)?|id_(?:rsa|ed25519)|credentials|\.\w*history)$")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")


def redact(value):
    if isinstance(value, str):
        return SENSITIVE.sub(lambda match:(match[1] or "")+"[redacted]",PRIVATE_KEY.sub("[redacted]",value))
    if isinstance(value, dict):
        return {key: "[redacted]" if KEY.search(key) else redact(item) for key,item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def redact_trace(trace):
    stored = redact(trace)
    private_calls = set()
    for event in stored.get("steps", []):
        args = obj(event.get("args"))
        path = args.get("path")
        if (event.get("type") == "tool_call" and isinstance(path,str) and PRIVATE_FILE.search(path)
                and event.get("call_id")):
            private_calls.add(event["call_id"])
            if "content" in args:
                args["content"] = "[redacted]"
    for event in stored.get("steps", []):
        if event.get("call_id") not in private_calls:
            continue
        # The LLM envelope duplicates the arguments. Its serialized text is
        # omitted for known sensitive paths to avoid a second copy.
        for field in ("output","result"):
            if field in event:
                event[field] = "[redacted]"
    return stored


class RecorderSink:
    def __init__(self, run):
        self.run = run
        self.queue = Queue(MAX_QUEUE)
        self.dropped = 0
        self.done = Event()
        self.final = None
        self.thread = Thread(target=self.write, name="agentbox-history", daemon=True)
        self.thread.start()

    def submit(self, event):
        try:
            self.queue.put_nowait(event)
        except Full:
            self.dropped += 1

    def finish(self, trace):
        self.final = trace
        self.done.set()
        # Outside the timed execution, with a fixed bound. A stalled store
        # cannot hold up the CLI or prevent its original trace from being saved.
        self.thread.join(.6)

    def write(self):
        started = time.time()
        run = self.run
        task, maximum, operation, count, blocked, cleanup = None, None, None, 0, 0, None
        tools = set()
        registered = False
        last_drop = 0
        try:
            history = History()
            while not self.done.is_set() or not self.queue.empty():
                batch = []
                try:
                    batch.append(self.queue.get(timeout=.075))
                except Empty:
                    pass
                while len(batch)<32:
                    try:
                        batch.append(self.queue.get_nowait())
                    except Empty:
                        break
                live = []
                for event in batch:
                    kind = text(event.get("type") or event.get("event"))
                    if kind == "observation_task":
                        task = redact(text(event.get("task"),256))
                        maximum = event.get("max_calls")
                    elif kind != "llm":
                        tool = text(event.get("tool"))
                        if kind == "tool_call":
                            count += 1
                            operation = tool
                            if tool:
                                tools.add(tool)
                        elif kind == "policy_decision" and event.get("decision") == "blocked":
                            blocked += 1
                        elif kind in ("cleanup_completed","cleanup_failed"):
                            cleanup = kind.removeprefix("cleanup_")
                        live.append(dict(kind=kind, sequence=event.get("sequence"),
                                         timestamp=event.get("timestamp"), elapsed=event.get("elapsed_ms"),
                                         status=text(event.get("decision") or event.get("status")),
                                         tool=redact(tool), message=text(event.get("reason_code"))))
                if not registered:
                    history.start((run,task,os.getpid(),started,time.time(),maximum))
                    registered = True
                if self.dropped != last_drop:
                    live.append(dict(kind="event_gap",message=f"{self.dropped-last_drop} events dropped by recorder"))
                    last_drop = self.dropped
                if live or batch:
                    history.append(run,live,(time.time(),redact(operation),count,blocked,json.dumps(sorted(tools)),cleanup,task,maximum))
            if self.final is not None:
                trace = self.final
                data = json_bytes(redact_trace(trace))
                if len(data)>MAX_TRACE or len(trace.get("steps", []))+len(trace.get("lifecycle", []))>12000:
                    data = None
                total = obj(trace.get("policy_summary")).get("blocked",blocked)
                tools.update(text(step.get("tool")) for step in trace.get("steps",[]) if step.get("type")=="tool_call")
                tools.discard("")
                history.append(run,[],(time.time(),None,trace.get("calls",count),total,json.dumps(sorted(tools)),cleanup,task,maximum))
                recorded_start = trace.get("started_at")
                if isinstance(recorded_start, str):
                    try:
                        started = datetime.fromisoformat(recorded_start).timestamp()
                    except (ValueError, OverflowError):
                        pass
                history.finish(run,str(trace["status"]),trace.get("elapsed_seconds"),termination_code(trace),
                               obj(trace.get("sandbox")).get("cleanup_status"),data,started=started)
        except Exception:
            # Local storage is best effort and never participates in enforcement.
            return
