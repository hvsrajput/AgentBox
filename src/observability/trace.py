"""Normalize immutable trace evidence for inspection, replay and analysis."""
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math
import re

from ..config import unique
from ..tracing.schema import VERSION
from .termination import termination_code, termination_label, termination_source

MAX_TRACE = 8 << 20
MAX_EVENTS = 12_000
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\Z")


def number(value):
    if type(value) is int:
        return value if 0 <= value <= 10**15 else None
    return value if type(value) is float and math.isfinite(value) and 0 <= value <= 10**15 else None


def obj(value):
    return value if isinstance(value, dict) else {}


def text(value, limit=160):
    if isinstance(value, str):
        return value[:limit]
    return str(value)[:limit] if type(value) in (int, float, bool) else ""


def fail_constant(_):
    raise ValueError("Non-finite JSON values are unsupported.")


def decode(data, limit=MAX_TRACE):
    if len(data) > limit:
        raise ValueError("File is too large for this console.")
    try:
        value = json.loads(data, object_pairs_hook=unique, parse_constant=fail_constant)
        pending = [(value, 0)]
        count = 0
        while pending:
            item, depth = pending.pop()
            count += 1
            if depth > 32 or count > 450_000:
                raise ValueError("JSON structure exceeds the console limit.")
            if isinstance(item, dict):
                pending.extend((v, depth + 1) for v in item.values())
            elif isinstance(item, list):
                pending.extend((v, depth + 1) for v in item)
            elif type(item) is float and not math.isfinite(item):
                raise ValueError("Non-finite JSON values are unsupported.")
            elif isinstance(item, str):
                item.encode("utf-8")
        return value
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON. Choose an AgentBox trace encoded as UTF-8.") from exc


def json_bytes(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()


def make_trace(data, source="Imported trace", task=None):
    raw = decode(data)
    if not isinstance(raw, dict) or not ({"steps", "lifecycle"} & raw.keys()):
        raise ValueError("Invalid trace. An AgentBox steps or lifecycle array is required.")
    if raw.get("schema_version") not in (None, VERSION):
        raise ValueError("Unsupported trace version. Export AgentBox trace version 1.0.")
    groups = [raw.get(key, []) for key in ("steps", "lifecycle")]
    if not all(isinstance(group, list) for group in groups):
        raise ValueError("Invalid trace. Steps and lifecycle must be arrays.")
    if sum(map(len, groups)) > MAX_EVENTS:
        raise ValueError("Trace exceeds the console event limit.")
    if not all(isinstance(event, dict) for group in groups for event in group):
        raise ValueError("Invalid trace. Every event must be a JSON object.")
    key = "run-" + hashlib.sha256(data).hexdigest()[:32]
    return Trace(key, raw, data, source, text(task, 256))


@dataclass
class Trace:
    key: str
    raw: dict
    data: bytes
    source: str
    task: str

    def __post_init__(self):
        self.calls = {}
        self.events = []
        self.totals = Counter()
        items = [(item, channel) for channel in ("steps", "lifecycle") for item in self.raw.get(channel, [])]
        sequences = [number(x.get("sequence")) for x, _ in items]
        self.ordered = all(x is not None for x in sequences) and len(set(sequences)) == len(items)
        if self.ordered:
            items.sort(key=lambda pair: pair[0]["sequence"])
        active = None
        for index, (item, channel) in enumerate(items, 1):
            kind = text(item.get("event" if channel == "lifecycle" else "type")) or "unknown"
            call_id = text(item.get("call_id"))
            if kind == "tool_call":
                active = call_id or f"legacy-{index}"
                call_id = active
            elif not call_id and kind in ("policy_decision", "tool_result"):
                call_id = active
            event = dict(id=index, kind=kind, raw=item, channel=channel, call_id=call_id or None,
                         sequence=number(item.get("sequence")), elapsed=number(item.get("elapsed_ms")),
                         timestamp=text(item.get("timestamp")) or None)
            self.events.append(event)
            if call_id:
                call = self.calls.setdefault(call_id, {"decisions": []})
                if kind == "policy_decision":
                    call["decisions"].append(event)
                elif kind in ("tool_call", "tool_result", "tool_dispatched"):
                    call[kind] = event
        self.requests = [e for e in self.events if e["kind"] == "tool_call"]
        self.index_events()

    def index_events(self):
        running = Counter()
        last_decisions = {}
        argument_search = {}
        for event in self.events:
            kind = event["kind"]
            item = event["raw"]
            call_id = event["call_id"]
            call = self.calls.get(call_id, {})
            if kind == "tool_call":
                running["requests"] += 1
            if kind == "policy_decision":
                decision = item.get("decision")
                if decision in ("allowed", "blocked", "needs_approval"):
                    previous = last_decisions.get(call_id) if call_id else None
                    if previous in ("allowed", "blocked"):
                        running[previous] -= 1
                    if decision == "needs_approval":
                        running["approvals"] += 1
                    else:
                        running[decision] += 1
                    if call_id:
                        last_decisions[call_id] = decision
            if kind == "tool_result" and item.get("success") is False:
                if last_decisions.get(call_id) != "blocked":
                    running["failed"] += 1
            if kind == "llm":
                running["turns"] += 1
            request = obj(call.get("tool_call", {}).get("raw"))
            final = obj(call["decisions"][-1]["raw"]) if call.get("decisions") else {}
            event["tool"] = text(request.get("tool") or item.get("tool")) or None
            event["label"] = {"llm": "model.request" if call_id else "model.text",
                              "tool_call": event["tool"] or "tool request"}.get(kind,kind.replace("_", " "))
            event["status"] = self.status(event, final)
            args = obj(request.get("args"))
            hint = args.get("command") or args.get("path") if kind == "tool_call" else None
            if kind == "llm":
                hint = item.get("output")
            elif kind == "policy_decision":
                hint = item.get("reason")
            elif kind == "tool_result":
                hint = item.get("result")
            event["preview"] = text(hint, 260)
            if call_id not in argument_search:
                argument_search[call_id] = json_bytes(request.get("args")).decode()[:4096]
            event["search"] = " ".join((event["label"], event["tool"] or "", event["preview"],
                                          argument_search[call_id])).casefold()
            event["counts"] = dict(running)
        self.totals = running

    @staticmethod
    def status(event, final):
        item = event["raw"]
        kind = event["kind"]
        if kind == "tool_call":
            return text(final.get("decision")) or "unknown"
        if kind == "policy_decision":
            return text(item.get("decision")) or "unknown"
        if kind == "tool_result":
            if item.get("success") is True:
                return "success"
            if item.get("success") is False:
                return "blocked" if final.get("decision") == "blocked" else "failed"
        if kind == "llm":
            return "text"
        return text(item.get("status")) or "recorded"

    def summary(self):
        raw = self.raw
        budget = obj(raw.get("budget"))
        termination = termination_code(raw)
        return dict(key=self.key, run_id=text(raw.get("run_id")) or None,
                    task=self.task or text(raw.get("task"), 256) or None,
                    agent=text(raw.get("agent_id")) or None, source=self.source,
                    status=text(raw.get("status")) or "unknown", started=text(raw.get("started_at")) or None,
                    finished=text(raw.get("finished_at")) or None, duration=number(raw.get("elapsed_seconds")),
                    calls=number(raw.get("calls")), max_calls=number(budget.get("max_tool_calls")),
                    max_seconds=number(budget.get("max_seconds")), counts=dict(self.totals),
                    termination=termination_label(termination), termination_code=termination,
                    termination_source=termination_source(termination),
                    cleanup=text(obj(raw.get("sandbox")).get("cleanup_status")) or None,
                    event_count=len(self.events), ordered=self.ordered, policy=self.hypothetical())

    def hypothetical(self):
        p = obj(self.raw.get("policy"))
        if not {"allowed_tools", "allowed_commands", "require_approval", "max_tool_calls", "max_seconds"} <= p.keys():
            return None
        if any(not isinstance(p[key], list) or not all(isinstance(item,str) for item in p[key])
               for key in ("allowed_tools","allowed_commands","require_approval")):
            return None
        if type(p["max_tool_calls"]) is not int or number(p["max_tool_calls"]) is None or number(p["max_seconds"]) is None:
            return None
        return dict(tools=dict(allowed=p["allowed_tools"], shell=dict(allowed_commands=p["allowed_commands"]),
                               require_approval=p["require_approval"]),
                    budget=dict(max_tool_calls=p["max_tool_calls"], max_seconds=p["max_seconds"]))

    def list_events(self, mode, query, offset=0, limit=100):
        statuses = {"allowed": {"allowed"}, "blocked": {"blocked"}, "failed": {"failed"}, "text": {"text"}}
        def selected(event):
            if mode == "approval":
                decision = event["raw"]
                if event["kind"] != "policy_decision" or not (
                    event["status"] == "needs_approval" or "approval_ms" in decision
                ):
                    return False
            if mode in statuses and event["status"] not in statuses[mode]:
                return False
            return query in event["search"]
        rows = [e for e in self.events if selected(e)]
        return {"total": len(rows), "events": [self.compact(e) for e in rows[offset:offset+limit]]}

    @staticmethod
    def compact(event):
        return {field: value for field, value in event.items() if field not in ("raw", "search")}

    def detail(self, index, associated=False):
        if not 1 <= index <= len(self.events):
            raise KeyError("Event unavailable.")
        event = self.events[index - 1]
        call = self.calls.get(event["call_id"], {})
        cutoff = len(self.events) if associated else index
        decisions = [e for e in call.get("decisions", []) if e["id"] <= cutoff]
        compact = self.compact(event)
        if not associated and event["kind"]=="tool_call":
            compact["status"] = "requested"
        return dict(compact, raw=event["raw"], decisions=[e["raw"] for e in decisions],
                    request_event=call["tool_call"]["id"] if "tool_call" in call else None,
                    request=call["tool_call"]["raw"] if "tool_call" in call and call["tool_call"]["id"] <= index else None,
                    dispatched=("tool_dispatched" in call and call["tool_dispatched"]["id"] <= cutoff) if self.ordered and call else None,
                    result=call["tool_result"]["raw"] if "tool_result" in call and call["tool_result"]["id"] <= cutoff else None,
                    errors=[err for err in self.raw.get("errors", []) if isinstance(err, dict)
                            and event["call_id"] and err.get("call_id") == event["call_id"]
                            and (associated or (number(err.get("elapsed_ms")) is not None
                                 and event["elapsed"] is not None and err["elapsed_ms"] <= event["elapsed"]))]
                    if isinstance(self.raw.get("errors"), list) else [])

    def reconstruct(self, index):
        files = {}
        uncertain = False
        for event in self.events[:index]:
            if event["kind"] != "tool_result" or event["raw"].get("success") is not True:
                continue
            call = self.calls.get(event["call_id"], {})
            request = obj(call.get("tool_call", {}).get("raw"))
            args = obj(request.get("args"))
            tool = request.get("tool")
            path = args.get("path")
            if tool == "shell":
                uncertain = True
                for evidence in files.values():
                    evidence["possibly_changed"] = True
            elif tool in ("read_file", "write_file") and isinstance(path, str):
                if len(files) >= 250 and path[:4096] not in files:
                    continue
                value = args.get("content") if tool == "write_file" else event["raw"].get("result")
                files[path[:4096]] = dict(path=path[:4096], content=text(value, 800),
                                          source="Recorded write" if tool == "write_file" else "Observed read",
                                          truncated=isinstance(value, str) and len(value)>800 or event["raw"].get("truncated") is True,
                                          event=event["id"], possibly_changed=False)
        return dict(files=list(files.values()), shell_uncertainty=uncertain)
