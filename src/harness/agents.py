"""Agents propose tool calls. The default agent is a script and needs no API key."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from copy import deepcopy
from pathlib import Path

import yaml

from harness.models import AgentError, ToolCall
from harness.tools import TOOL_SPECS

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"


class LLMConfigError(RuntimeError):
    pass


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
        if action["tool"] == "place_order" and arguments.get("stop_loss") is None:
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


class LLMAgent:
    """Optional OpenAI-compatible agent. Used only when an API key is set and --agent llm."""

    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self.name = "llm"
        self.description = f"{model} via an OpenAI-compatible chat API"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._observation: dict = {}

    @classmethod
    def from_env(cls) -> LLMAgent:
        api_key = os.environ.get("HARNESS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise LLMConfigError(
                "No LLM API key is set. Run with the default mock agent, "
                "or set HARNESS_LLM_API_KEY (or OPENAI_API_KEY) and pass --agent llm."
            )
        base_url = os.environ.get("HARNESS_LLM_BASE_URL", DEFAULT_BASE_URL)
        model = os.environ.get("HARNESS_LLM_MODEL", DEFAULT_MODEL)
        return cls(api_key=api_key, base_url=base_url, model=model)

    def on_bar(self, observation: dict) -> None:
        self._observation = observation

    def next_action(self, observation: dict, tool_results: list[dict]) -> ToolCall | None:
        message = _chat(self.base_url, self.api_key, self.model, observation, tool_results)
        if message.get("tool") in (None, "null"):
            return None
        tool = message["tool"]
        if not isinstance(tool, dict) or "name" not in tool:
            raise AgentError("LLM response tool must be an object with a name, or null.")
        arguments = tool.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise AgentError("LLM tool arguments must be an object.")
        thought = str(message.get("thought") or "")
        return ToolCall(name=str(tool["name"]), arguments=arguments, thought=thought)


def _chat(base_url: str, api_key: str, model: str, observation: dict, tool_results: list[dict]) -> dict:
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {
                "role": "user",
                "content": json.dumps(
                    {"observation": observation, "tool_results_this_bar": tool_results},
                    default=str,
                ),
            },
        ],
    }
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise AgentError(f"LLM request failed with HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AgentError(f"LLM request failed: {exc.reason}") from exc
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AgentError("LLM response did not include a message.") from exc
    return _parse_json_object(content)


def _system_prompt() -> str:
    tools = json.dumps(TOOL_SPECS, indent=2)
    return (
        "You trade BTCUSDT perpetual on PaperBTC, a paper platform. "
        "You can only act by returning one JSON object and nothing else.\n"
        '{"thought": "short reason", "tool": {"name": "place_order", "arguments": {}}}\n'
        'or {"thought": "nothing to do", "tool": null}\n'
        "quantity is BTC. Prefer a small order with stop_loss about 2% from the mark. "
        "If an order comes back blocked, do not repeat it unchanged. "
        "The harness, not you, decides whether the order is accepted.\n"
        f"Tools:\n{tools}"
    )


def _parse_json_object(content: str) -> dict:
    text = content.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise AgentError("LLM response was not JSON.") from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise AgentError("LLM response was not JSON.") from exc
    if not isinstance(parsed, dict):
        raise AgentError("LLM response JSON must be an object.")
    return parsed
