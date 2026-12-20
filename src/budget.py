"""One monotonic clock and one call ledger per run."""
import math
import time

from .contracts import BudgetConfig, BudgetExceeded


class BudgetManager:
    def __init__(self, config: BudgetConfig, started=None, clock=time.monotonic):
        self.config = config
        self.clock = clock
        self.started = clock() if started is None else started
        self.deadline = self.started + config.max_seconds
        self.calls = 0
        self.stage = "initialization"
        self.reason = None
        self.detected = None

    def remaining_calls(self):
        return max(0, self.config.max_tool_calls - self.calls)

    def remaining_seconds(self):
        return max(0, self.deadline - self.clock())

    def mark(self, reason):
        if self.reason is None:
            self.reason = reason
            self.detected = self.clock()

    def check(self, stage=None, *, require_call=False):
        if stage and not self.reason:
            self.stage = stage
        if self.remaining_seconds() <= 0:
            self.mark("MAX_SECONDS")
        elif require_call and not self.remaining_calls():
            self.mark("MAX_TOOL_CALLS")
        if self.reason:
            raise BudgetExceeded(self.reason)

    def charge(self):
        self.check("tool_request", require_call=True)
        self.calls += 1

    def summary(self):
        now = self.clock()
        seconds, cap = self.config.max_seconds, self.config.max_tool_calls
        elapsed = max(0, now - self.started)
        percent = 100*elapsed/seconds if seconds else math.inf
        return dict(max_tool_calls=cap, calls_used=self.calls, calls_remaining=self.remaining_calls(),
                    call_utilization_percent=round(100*self.calls/cap, 3) if cap else None,
                    max_seconds=seconds, execution_seconds=elapsed,
                    remaining_seconds=max(0, self.deadline-now),
                    time_utilization_percent=round(percent, 3) if math.isfinite(percent) else None,
                    exhausted=self.reason is not None, exhaustion_reason=self.reason,
                    exhaustion_stage=self.stage if self.reason else None,
                    detection_delay_ms=max(0, self.detected-self.deadline)*1000
                    if self.reason == "MAX_SECONDS" else None)
