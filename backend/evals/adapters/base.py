from __future__ import annotations

from typing import Any


class AdapterUnavailable(RuntimeError):
    """The adapter can't run here (entry point missing, dependency missing, server down)."""


class Adapter:
    name = "base"
    note = ""          # shown in the results and on the dashboard

    def __init__(self, **opts: Any) -> None:
        self.opts = opts

    def describe(self) -> dict:
        return {"name": self.name, "note": self.note}

    def run(self, case: dict) -> dict:
        """Return the agent's raw response for case["request"]. Raise on failure; the runner records it."""
        raise NotImplementedError
