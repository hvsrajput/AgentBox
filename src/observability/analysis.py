"""Pure authorization comparisons and evidence-based audit reports."""
from collections import Counter
import html
import json
import re

import yaml

from ..config import PolicyLoader, parse_policy
from ..contracts import ToolCall
from ..policy import PolicyEngine
from .trace import obj, text

MAX_POLICY = 64 << 10


def load_policy(value):
    if not isinstance(value, str) or len(value.encode()) > MAX_POLICY:
        raise ValueError("Choose a YAML or JSON policy within 64 KiB.")
    try:
        tokens = yaml.scan(value, Loader=PolicyLoader)
        for index, token in enumerate(tokens):
            if index > 8192 or isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken)):
                raise ValueError("Policy structure exceeds limits or uses YAML anchors.")
        return yaml.load(value, Loader=PolicyLoader)
    except (yaml.YAMLError, RecursionError, TypeError) as exc:
        raise ValueError("Invalid policy YAML. Check its syntax and field types.") from exc


def normalize_policy(raw):
    try:
        p = parse_policy(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid policy. Check the tools, allowlists, and nonnegative budgets.") from exc
    return p, dict(tools=dict(allowed=sorted(p.allowed), require_approval=sorted(p.approvals),
                              shell=dict(allowed_commands=sorted(p.commands))),
                   budget=dict(max_tool_calls=p.budget.max_tool_calls, max_seconds=p.budget.max_seconds))


def simulate(trace, raw):
    policy, normalized = normalize_policy(raw)
    engine = PolicyEngine(policy)
    rows = []
    charged = 0
    time_certain = True
    reason = ""
    scope = ("Time is estimated from recorded request timestamps until an authorization changes. "
             "Later authorization estimates are conditional. No approvals or tool outcomes are simulated.")
    for request in trace.requests:
        fields = request["raw"]
        decision_events = trace.calls[request["call_id"]]["decisions"]
        evidence = decision_events[0]["raw"] if decision_events else {}
        recorded = evidence.get("decision")
        if recorded == "blocked" and evidence.get("rule") in ("arguments", "registry"):
            recorded = "invalid_request"
        elapsed = request["elapsed"]
        if reason or charged >= policy.budget.max_tool_calls:
            reason = reason or "Tool-call budget exhausted."
        elif policy.budget.max_seconds == 0 or (
            time_certain and elapsed is not None and elapsed >= policy.budget.max_seconds * 1000
        ):
            reason = "Time budget reached by recorded-time estimate."
        verified_time = time_certain and elapsed is not None
        if reason:
            result, rule, detail, cost = "not_reached", "budget", reason, 0
        else:
            verdict, _ = engine.evaluate(ToolCall(fields.get("tool"), fields.get("args")))
            result, rule, detail = str(verdict.decision), verdict.rule, verdict.reason
            if rule in ("registry", "arguments"):
                result = "invalid_request"
            charged += 1
            cost = 1
            if result != recorded or result == "needs_approval":
                time_certain = False
        rows.append(dict(event=request["id"], tool=request["tool"], preview=request["preview"],
                         recorded=recorded if recorded in ("allowed","blocked","needs_approval","invalid_request") else None,
                         simulated=result, rule=rule, reason=detail, recorded_reason=text(evidence.get("reason"), 800),
                         changed=None if recorded not in ("allowed", "blocked", "needs_approval", "invalid_request") else result != recorded,
                         charged=cost, cumulative=charged, timing="recorded estimate" if verified_time else "indeterminate"))
    return dict(policy=normalized, rows=rows, counts=dict(Counter(r["simulated"] for r in rows)),
                changed=sum(r["changed"] is True for r in rows), scope=scope)


def audit(trace):
    summary = trace.summary()
    findings = []

    def add(title, classification, event, evidence, explanation, recommendation=None):
        findings.append(dict(id=f"F-{len(findings)+1:03}", title=title, classification=classification,
                             event=event, call_id=trace.events[event-1]["call_id"] if event else None,
                             evidence=evidence, explanation=explanation, recommendation=recommendation))

    blocked = Counter()
    for call in trace.calls.values():
        decisions = call["decisions"]
        for event in decisions:
            if event["status"] == "needs_approval":
                add("Approval required", "review", event["id"], "Recorded approval request.",
                    "An operator decision was required before dispatch.")
        if decisions and decisions[-1]["status"] == "blocked":
            event = decisions[-1]
            tool = event["tool"] or "unknown tool"
            blocked[tool] += 1
            add("Tool request denied", "blocked", event["id"], f"{tool} · {text(event['raw'].get('reason_code'))}",
                "The final recorded policy decision was blocked.",
                "Review whether this requested capability belongs in the task.")
        result = call.get("tool_result")
        if result and result["status"] == "failed":
            add("Tool operation failed", "warning", result["id"],
                text(result["raw"].get("error_type")) or "Recorded unsuccessful result.",
                "Inspect the associated operation and recorded tool result.")
    for name, count in sorted(blocked.items()):
        if count > 1:
            add("Repeated denials", "review", next(e["id"] for e in trace.events
                if e["kind"]=="policy_decision" and e["tool"]==name and e["status"]=="blocked"),
                f"{count} recorded denials for {name}.", "The recorded sequence requested this denied tool repeatedly.")
    budget = obj(trace.raw.get("budget"))
    if budget.get("exhaustion_reason"):
        add("Execution budget exhausted", "warning", last_event(trace, "run_finished"),
            text(budget["exhaustion_reason"]), "The runtime recorded a call or time limit termination.")
    if summary["cleanup"] == "unconfirmed" or last_event(trace, "cleanup_failed"):
        add("Cleanup unconfirmed", "warning", last_event(trace, "cleanup_failed"),
            "The recorded sandbox cleanup did not complete.", "Inspect the runtime lifecycle events.",
            "Check the recorded worker lifecycle before relying on cleanup.")
    if summary["calls"] is not None and summary["calls"] != trace.totals["requests"]:
        add("Inconsistent call accounting", "warning", None,
            f"Reported {summary['calls']}; observed {trace.totals['requests']}.", "The trace and its request summary differ.")
    if not last_event(trace, "run_finished") or summary["status"] == "unknown":
        add("Incomplete execution evidence", "review", None, "A final runtime event or status is missing.",
            "Review an original completed trace to establish the outcome.")
    elif summary["status"] == "completed":
        add("Script completed", "observed", last_event(trace, "run_finished"), "Recorded run status: completed.",
            "The recorded script finished. Individual tool outcomes appear separately.")
    return dict(summary={k:v for k,v in summary.items() if k != "policy"}, findings=findings,
                scope="Counts are computed from recorded requests and decisions. Findings describe observed evidence only.")


def last_event(trace, kind):
    return next((e["id"] for e in reversed(trace.events) if e["kind"] == kind), None)


def audit_export(report, format):
    # Omit free-form recorded text and raw payloads from exports by default.
    report = dict(report, summary={k:v for k,v in report["summary"].items() if k not in ("task","agent")},
                  findings=[{k:v for k,v in f.items() if k != "evidence"} for f in report["findings"]],
                  privacy="Recorded arguments, outputs, task labels and free-text evidence are omitted. Review before sharing.")
    if format == "json":
        return json.dumps(report, ensure_ascii=True, indent=2), "application/json"
    fields = [(key.replace("_"," ").title(), value) for key,value in report["summary"].items() if value is not None]
    entries = [(f["title"], f"Event {f['event']}" if f["event"] else "Run evidence", f["explanation"],
                f["recommendation"] or "") for f in report["findings"]]
    if format == "md":
        def clean(value):
            line = re.sub(r"[\r\n]+"," ",str(value))
            return re.sub(r"([\\`*_{}\[\]()#+.\-!|])",r"\\\1",html.escape(line,quote=False))
        lines = ["# AgentBox execution audit", "", report["scope"], "", report["privacy"], ""]
        lines.extend(f"- **{k}** · {clean(v)}" for k,v in fields)
        for title, source, reason, recommendation in entries:
            lines += ["", f"## {title}", "", f"{source}. {reason} {recommendation}".strip()]
        return "\n".join(lines)+"\n", "text/markdown"
    if format != "html":
        raise ValueError("Choose JSON, Markdown or HTML.")
    esc = lambda value: html.escape(str(value), quote=True)
    content = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k,v in fields)
    sections = "".join(f"<section><h2>{esc(t)}</h2><p>{esc(s)}. {esc(r)} {esc(a)}</p></section>"
                       for t,s,r,a in entries)
    return ("<!doctype html><html lang=en><meta charset=utf-8><title>AgentBox execution audit</title>"
            "<style>@page{margin:18mm}body{max-width:850px;margin:24px auto;padding:0 18px;color:#151515;"
            "background:white;font:15px/1.55 system-ui;overflow-wrap:anywhere}dt{font-weight:700}"
            "dd{margin:0 0 8px}section{break-inside:avoid}h2{break-after:avoid}</style>"
            f"<h1>AgentBox execution audit</h1><p>{esc(report['scope'])} {esc(report['privacy'])}</p>"
            f"<dl>{content}</dl>{sections}</html>"), "text/html"
