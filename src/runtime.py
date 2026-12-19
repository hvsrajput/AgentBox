import json
import time

from .policy import approved, authorize, names
from .sandbox import isolated, remaining

class Script:
    def __init__(self, task):
        self.turns = iter(task["script"])

    def next_turn(self, history):
        return next(self.turns, None)


def run(task, policy, root, execute=isolated, model=None):
    started = time.monotonic()
    steps = []
    trace = {"steps": steps, "status": "completed"}

    def log(kind, **data):
        steps.append(dict(step=len(steps)+1, type=kind, **data))

    try:
        tools = policy["tools"]
        cap, seconds = (policy["budget"][k] for k in ("max_tool_calls", "max_seconds"))
        if type(cap) != int or cap < 0 or type(seconds) not in (float, int) or not 0 <= seconds < float("inf"):
            raise ValueError("invalid budget")
        end = started + seconds
        approvals = names(tools.get("require_approval", []))
        model = model or Script(task)
        seeds = task.get("workspace_files", {})
        remaining(end)
        if seeds:
            message = execute(root, "seed", seeds, end)
            if message != "initialized":
                raise ValueError(message)
        count = 0
        while True:
            remaining(end)
            if count >= cap:
                raise TimeoutError
            turn = model.next_turn(steps)
            if turn is None:
                break
            if "text" in turn:
                log("llm", output=turn["text"])
                continue
            call = turn["tool_call"]
            name, args = call.get("name"), call.get("args")
            log("llm", output=json.dumps(turn))
            log("tool_call", tool=name, args=args)
            count += 1
            try:
                payload = authorize(tools, name, args)
            except ValueError as exc:
                log("policy_decision", decision="blocked", reason=str(exc))
                log("tool_result", result=f"Blocked: {exc}")
                continue
            if name in approvals:
                log("policy_decision", decision="needs_approval", reason="human approval required")
                if not approved(name, args, end):
                    log("tool_result", result="Blocked: approval unavailable or denied")
                    continue
            log("policy_decision", decision="allowed",
                reason="human approved" if name in approvals else "passed allowlists and argument checks")
            remaining(end)
            log("tool_result", result=execute(root, name, payload, end))
    except TimeoutError:
        trace["status"] = "budget_exceeded"
        if steps and steps[-1]["type"] == "policy_decision":
            log("tool_result", result="Error: deadline reached")
    except KeyboardInterrupt:
        trace["status"] = "stopped"
    except Exception as exc:
        trace.update(status="error", error=str(exc))
    trace.update(calls=sum(s["type"] == "tool_call" for s in steps),
                 elapsed_seconds=time.monotonic()-started)
    return trace
