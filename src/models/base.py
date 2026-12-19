from typing import Protocol
from ..contracts import ModelTurn


class BaseModel(Protocol):
    """Adapters receive a history snapshot and return None when done."""

    def next_turn(self, history: list[dict]) -> ModelTurn | None: ...
