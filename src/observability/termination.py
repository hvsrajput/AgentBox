"""Interpret existing runtime termination fields without rewriting trace evidence."""

LABELS = {
    "MAX_TOOL_CALLS": "Tool-call budget exhausted",
    "MAX_SECONDS": "Time budget exhausted",
    "SCRIPT_EXHAUSTED": "Script exhausted",
    "INVALID_INPUT": "Invalid task or policy",
    "RUNTIME_ERROR": "Runtime failure",
    "INTERRUPTED": "Interrupted execution",
    "EXECUTION_ERROR": "Execution error",
    "CLEANUP_ERROR": "Cleanup failed",
    "TRACE_INVALID": "Trace validation failed",
    "WORKSPACE_ERROR": "Workspace failure",
}
DERIVED = frozenset(("SCRIPT_EXHAUSTED",))


def termination_code(trace):
    budget = trace.get("budget")
    reason = budget.get("exhaustion_reason") if isinstance(budget, dict) else None
    if isinstance(reason, str) and reason in ("MAX_TOOL_CALLS", "MAX_SECONDS"):
        return reason
    errors = trace.get("errors")
    signatures = {(error.get("category"), error.get("code")) for error in errors
                  if isinstance(error, dict) and isinstance(error.get("category"), str)
                  and isinstance(error.get("code"), str)} if isinstance(errors, list) else set()
    for category, code, result in (
        ("configuration", "invalid_input", "INVALID_INPUT"),
        ("cleanup", "cleanup_failed", "CLEANUP_ERROR"),
        ("workspace", "workspace_error", "WORKSPACE_ERROR"),
        ("workspace", "workspace_cleanup_failed", "WORKSPACE_ERROR"),
        ("runtime", "stopped", "INTERRUPTED"),
        ("runtime", "error", "RUNTIME_ERROR"),
    ):
        if (category, code) in signatures:
            return result
    if trace.get("validation_errors") and trace.get("status") == "error":
        return "TRACE_INVALID"
    terminal = trace.get("termination")
    if not isinstance(terminal, dict):
        return None
    execution = terminal.get("execution_status")
    if terminal.get("cleanup_error"):
        return "CLEANUP_ERROR"
    if execution == "stopped":
        return "INTERRUPTED"
    if execution == "error":
        return "EXECUTION_ERROR"
    events = trace.get("lifecycle")
    if (execution == trace.get("status") == "completed" and isinstance(events, list) and events
            and isinstance(events[-1], dict) and events[-1].get("event") == "run_finished"
            and events[-1].get("status") == "completed"):
        return "SCRIPT_EXHAUSTED"
    return None


def termination_label(code):
    return LABELS.get(code)


def termination_source(code):
    if code in DERIVED:
        return "Derived from completed runtime termination and the final run_finished event."
    if code in LABELS:
        return "Mapped from recorded runtime termination evidence."
    return None
