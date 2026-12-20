def summarize_trace(trace):
    tools = {}
    dispatched = {e["call_id"] for e in trace["lifecycle"] if e["event"] == "tool_dispatched"}
    timing = dict(policy_ms=0, approval_ms=0, tool_execution_ms=0,
                  cleanup_ms=trace.get("sandbox", {}).get("cleanup_ms", 0))
    turns = approvals = 0
    for step in trace["steps"]:
        kind = step["type"]
        if kind == "llm":
            turns += 1
            timing.setdefault("first_model_ms", step["elapsed_ms"])
        elif kind == "tool_call":
            name = step["tool"]
            stats = tools.setdefault(name if isinstance(name, str) else "<invalid>",
                                     dict(requested=0, successful=0, failed=0, blocked=0, interrupted=0))
            stats["requested"] += 1
            timing.setdefault("first_request_ms", step["elapsed_ms"])
            decision = None
        elif kind == "policy_decision":
            decision = step["decision"]
            approvals += decision == "needs_approval"
            timing["policy_ms"] += step.get("evaluation_ms", 0)
            timing["approval_ms"] += step.get("approval_ms", 0)
        elif kind == "tool_result":
            timing["tool_execution_ms"] += step.get("duration_ms", 0)
            if decision == "blocked":
                key = "blocked"
            elif step["call_id"] not in dispatched:
                key = "interrupted"
            else:
                key = "successful" if step["success"] else "failed"
            stats[key] += 1
    box = trace.get("sandbox", {})
    return dict(model_turns=turns, total_steps=len(trace["steps"]), tool_requests=trace["calls"],
                tool_executions=len(dispatched), approval_requests=approvals, tools=tools,
                worker_launches=box.get("launches", 0), cleanup_completed=box.get("cleanup_status") == "completed",
                timing=timing, **{k+"_tools": sum(row[k] for row in tools.values())
                                  for k in ("successful", "failed", "blocked", "interrupted")})
