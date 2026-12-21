"""Validate recorded evidence without dispatching tools or loading a workspace."""
from datetime import datetime
from heapq import merge
import math
import json

from .schema import VERSION
from .summary import summarize_trace
from ..policy import summarize, PolicyEngine
from ..contracts import ToolCall
from ..config import parse_policy
from ..approval import Outcome


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def check_totals(b, term, total):
    limit, cap = b["max_seconds"], b["max_tool_calls"]
    used = b["execution_seconds"]
    percent = 100*used/limit if limit else math.inf
    expected = {
        "call_utilization_percent": round(100*b["calls_used"]/cap, 3) if cap else None,
        "time_utilization_percent": round(percent, 3) if math.isfinite(percent) else None,
    }
    for key, value in expected.items():
        require(b[key] == value and (value is None or number(b[key])), key+" mismatch")
    for actual, value, key in (
        (b["remaining_seconds"], max(0, limit-used), "remaining time"),
        (term["overrun_seconds"], max(0, total-limit), "overrun"),
    ):
        require(number(actual) and math.isclose(actual, value, abs_tol=1e-6, rel_tol=1e-12),
                key+" mismatch")


def validate(trace):
    try:
        check(trace)
    except (KeyError, TypeError, IndexError, ValueError, AttributeError, OverflowError, RecursionError) as exc:
        return [f"{type(exc).__name__}: {exc}"]
    return []


def check(t):
    require(t["schema_version"] == VERSION and not t.get("validation_errors"), "invalid version or trace")
    require(isinstance(t["run_id"], str) and t["run_id"], "missing run ID")
    status = t["status"]
    require(status in ("completed", "budget_exceeded", "stopped", "error"), "invalid status")
    steps, life = t["steps"], t["lifecycle"]
    require(type(steps) is list and type(life) is list and type(t["errors"]) is list, "invalid collections")
    require(number(t["elapsed_seconds"]) and type(t["calls"]) is int, "invalid totals")
    require(life[0]["event"] == "run_started" and life[-1]["event"] == "run_finished"
            and life[-1]["status"] == status, "invalid boundaries")
    require(t["started_at"] == life[0]["timestamp"] and t["finished_at"] == life[-1]["timestamp"]
            and life[-1]["elapsed_ms"]/1000 == t["elapsed_seconds"], "invalid timestamps")
    for error in t["errors"]:
        require(error["category"] and error["code"] and isinstance(error["message"], str)
                and type(error["recoverable"]) is bool and number(error["elapsed_ms"]), "invalid error")
    for i, step in enumerate(steps, 1):
        require(type(step["step"]) is int and step["step"] == i and "event" not in step, "invalid step")
    for event in life:
        require("event" in event and "type" not in event, "invalid lifecycle entry")
    require(life[0]["sequence"] == 1 and life[0]["elapsed_ms"] == 0
            and life[-1]["sequence"] == len(life)+len(steps), "missing boundaries")
    if steps:
        policy = t["policy"]
        engine = PolicyEngine(parse_policy(dict(
            tools=dict(allowed=policy["allowed_tools"], require_approval=policy["require_approval"],
                       shell=dict(allowed_commands=policy["allowed_commands"])),
            budget=dict(max_tool_calls=policy["max_tool_calls"], max_seconds=policy["max_seconds"]))))
    calls = launches = 0
    current = decision = tool = cleanup = None
    pending = dispatched = False
    previous = 0
    seen = set()
    for i, s in enumerate(merge(steps, life, key=lambda x: x["sequence"]), 1):
        require(type(s["sequence"]) is int and s["sequence"] == i, "event sequence")
        require(number(s["elapsed_ms"]) and s["elapsed_ms"] >= previous, "elapsed time regressed")
        previous = s["elapsed_ms"]
        require(s["timestamp"].endswith("Z") and datetime.fromisoformat(s["timestamp"]), "UTC timestamp")
        for key in ("evaluation_ms", "approval_ms", "duration_ms"):
            if key in s:
                require(number(s[key]), "invalid duration")
        if "event" in s:
            event = s["event"]
            if event not in ("tool_dispatched", "worker_launch_requested", "worker_client_returned"):
                require(event not in seen, "duplicate lifecycle event")
            seen.add(event)
            if event == "sandbox_initialized":
                require(s["sandbox_id"] == t["sandbox"]["sandbox_id"], "sandbox identity")
            elif event == "tool_dispatched":
                require(current and not pending and not dispatched and decision == "allowed"
                        and s["call_id"] == current and s["tool"] == tool and not cleanup, "invalid dispatch")
                dispatched = True
            elif event in ("worker_launch_requested", "worker_client_returned"):
                require(not cleanup and ((s["operation"] == "seed" and "seed_started" in seen
                        and "seed_completed" not in seen and not calls) or
                        (dispatched and current and s["call_id"] == current and s["operation"] == tool)),
                        "unauthorized worker")
                launches += event == "worker_launch_requested"
            elif event == "cleanup_started":
                cleanup = "started"
            elif event in ("cleanup_completed", "cleanup_failed"):
                require(cleanup == "started", "cleanup order")
                cleanup = event
            elif event == "workspace_removed":
                require("workspace_created" in seen and cleanup != "started", "workspace order")
            elif event == "seed_completed":
                require("seed_started" in seen, "seed order")
            else:
                require(event in ("run_started", "workspace_created", "seed_started",
                                  "cancellation_requested", "workspace_error", "workspace_cleanup_failed",
                                  "run_finished"), "unknown event")
            continue
        kind = s["type"]
        require(not cleanup, "step during cleanup")
        if kind == "llm":
            require(not current and isinstance(s["output"], str), "invalid model turn")
            if "call_id" in s:
                current = f"call-{calls+1:03d}"
                require(s["call_id"] == current, "invalid model call ID")
                requested = json.loads(s["output"])["tool_call"]
                pending = True
            continue
        require(current and s["call_id"] == current, "unmatched call")
        if kind == "tool_call":
            require(pending and "args" in s, "missing request")
            pending = False
            tool = s["tool"]
            require(requested == dict(name=tool, args=s["args"]), "model request mismatch")
            b = s["budget"]
            calls += 1
            require(b["calls_before"] == calls-1 and b["calls_after"] == calls and
                    b["calls_remaining"] == t["budget"]["max_tool_calls"]-calls and
                    number(b["seconds_remaining"]) and b["seconds_remaining"] <= t["budget"]["max_seconds"],
                    "charge mismatch")
        elif kind == "policy_decision":
            require(not pending and not dispatched and decision in (None, "needs_approval")
                    and s["reason"] and s["rule"] and s["reason_code"], "invalid decision order")
            if decision == "needs_approval":
                expected = Outcome[s["reason_code"]].verdict()
                require("approval_ms" in s and s["decision"] in ("allowed", "blocked")
                        and (s["decision"] == "allowed") == (s["reason_code"] == "HUMAN_APPROVED"),
                        "invalid approval")
            else:
                require("evaluation_ms" in s, "missing evaluation")
                expected, _ = engine.evaluate(ToolCall(tool, requested["args"]))
            require((s["decision"], s["reason_code"], s["rule"], s["reason"]) ==
                    (expected.decision, expected.reason_code, expected.rule, expected.reason),
                    "policy verdict mismatch")
            decision = s["decision"]
            if decision == "allowed":
                require(tool in t["policy"]["allowed_tools"], "tool outside policy")
            require(decision in ("allowed", "blocked", "needs_approval"), "invalid verdict")
        elif kind == "tool_result":
            require(not pending and type(s["success"]) is bool and isinstance(s["result"], str),
                    "invalid result")
            require(not s["success"] or dispatched, "success without dispatch")
            require(dispatched or decision == "blocked" or
                    (status != "completed" and s.get("error_type") in ("stopped","error","budget_exceeded")),
                    "incomplete request")
            current = decision = tool = None
            dispatched = False
        else:
            raise ValueError("unknown step type")
    require(not current and calls == t["calls"], "incomplete calls")
    if "budget" in t:
        b, term = t["budget"], t["termination"]
        require(calls == b["calls_used"] <= b["max_tool_calls"] and
                b["calls_remaining"] == b["max_tool_calls"]-calls, "budget mismatch")
        reason = b["exhaustion_reason"]
        require(reason in (None, "MAX_SECONDS", "MAX_TOOL_CALLS") and
                (reason != "MAX_TOOL_CALLS" or calls == b["max_tool_calls"]) and
                bool(reason) == b["exhausted"] == (term["execution_status"] == "budget_exceeded"),
                "exhaustion mismatch")
        if reason == "MAX_SECONDS":
            require(number(b["detection_delay_ms"]), "invalid detection delay")
        require(number(b["execution_seconds"]) and number(b["remaining_seconds"]) and
                b["execution_seconds"] <= t["elapsed_seconds"] and
                (not reason or b["exhaustion_stage"]), "invalid execution timing")
        require(term["cancellation_requested"] == ("cancellation_requested" in seen), "cancellation mismatch")
        require(term["total_elapsed_seconds"] == t["elapsed_seconds"] and
                (status == term["execution_status"] or status in ("error", "stopped")), "termination mismatch")
        require(t["policy_summary"] == summarize(steps), "policy summary mismatch")
        for key in ("max_seconds", "max_tool_calls"):
            require(number(b[key]) and b[key] == t["policy"][key], "policy budget mismatch")
        check_totals(b, term, t["elapsed_seconds"])
    else:
        require(status in ("error", "stopped") and not steps and t["errors"], "missing budget")
    if "sandbox" in t:
        box = t["sandbox"]
        require("sandbox_initialized" in seen and launches == box["launches"] and cleanup in ("cleanup_failed", "cleanup_completed")
                and (cleanup == "cleanup_completed") == (box["cleanup_status"] == "completed"),
                "sandbox mismatch")
        require(cleanup != "cleanup_failed" or status == "error", "hidden cleanup failure")
    require(t["summary"] == summarize_trace(t), "execution summary mismatch")
