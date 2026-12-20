from typing import TypedDict

VERSION = "1.0"


class Event(TypedDict):
    sequence: int
    elapsed_ms: float
    timestamp: str


class Trace(TypedDict):
    schema_version: str
    run_id: str
    started_at: str
    finished_at: str
    status: str
    calls: int
    elapsed_seconds: float
    steps: list[dict]
    lifecycle: list[dict]
    errors: list[dict]
    summary: dict
