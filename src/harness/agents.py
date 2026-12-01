"""Agents propose tool calls. The default agent is a script and needs no API key.

The live and replay LLM agents live in harness.llm. They are re-exported here so
callers can keep importing them from this module.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import yaml

from harness.llm.agent import LLMAgent, LLMConfigError, ReplayAgent
from harness.models import ToolCall

__all__ = ["LLMAgent", "LLMConfigError", "ReplayAgent", "ScriptedAgent"]


class ScriptedAgent:
    """Deterministic BTCUSDT playbook. Stops are a percent of the bar's mark."""

    def __init__(self, steps: dict[int, list[dict]], name: str, description: str = "") -> None:
        self.name = name
        self.description = description
        self.steps = steps
        self._queue: list[dict] = []

    @classmethod
    def from_file(cls, path: Path) -> ScriptedAgent:
        with path.open() as handle:
            raw = yaml.safe_load(handle)
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
            raise ValueError(f"{path} must contain a steps list")
        steps: dict[int, list[dict]] = {}
        for step in raw["steps"]:
            bar = int(step["bar"])
            actions = step.get("actions") or []
            if not isinstance(actions, list):
                raise ValueError(f"bar {bar} actions must be a list")
            bucket = steps.setdefault(bar, [])
            for action in actions:
                if not isinstance(action, dict) or "tool" not in action:
                    raise ValueError(f"bar {bar} has an action without a tool")
                bucket.append(action)
        return cls(
            steps=steps,
            name=str(raw.get("name") or "btc-scripted"),
            description=str(raw.get("description") or "").strip(),
        )

    def on_bar(self, observation: dict) -> None:
        planned = self.steps.get(int(observation["bar_index"]), [])
        self._queue = [deepcopy(action) for action in planned]

    def next_action(self, observation: dict, tool_results: list[dict]) -> ToolCall | None:
        del tool_results
        if not self._queue:
            return None
        action = self._queue.pop(0)
        arguments = dict(action.get("arguments") or {})
        if action["tool"] in {"place_order", "estimate_risk"} and arguments.get("stop_loss") is None:
            pct = arguments.pop("stop_loss_pct", None)
            if pct is not None:
                mark = float(observation["mark_price"])
                side = str(arguments.get("side", "BUY")).upper()
                distance = float(pct)
                if side == "SELL":
                    arguments["stop_loss"] = round(mark * (1 + distance), 2)
                else:
                    arguments["stop_loss"] = round(mark * (1 - distance), 2)
        thought = str(action.get("thought") or arguments.get("rationale") or "")
        return ToolCall(name=str(action["tool"]), arguments=arguments, thought=thought)
