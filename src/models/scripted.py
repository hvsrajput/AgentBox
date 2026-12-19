from ..contracts import ModelTurn, Task


class ScriptedModel:
    needs_history = False

    def __init__(self, task: Task):
        self.turns = iter(task.turns)

    def next_turn(self, history: list[dict]) -> ModelTurn | None:
        return next(self.turns, None)
