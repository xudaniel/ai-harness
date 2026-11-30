"""OpenAI-compatible and Anthropic chat providers, plus an offline transcript player.

Providers return a turn. They do not place orders and they do not see the risk limits as writable state.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from harness.llm.cost import estimate_cost_usd
from harness.llm.schema import anthropic_tools, openai_tools
from harness.models import AgentTimeout

DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE = "https://api.anthropic.com"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_ANTHROPIC_MODEL = "claude-3-5-haiku-latest"
ANTHROPIC_VERSION = "2023-06-01"


@dataclass
class ModelTurn:
    rationale: str
    tool_name: str | None
    arguments: dict
    invalid: str | None
    input_tokens: int
    output_tokens: int
    latency_ms: float
    provider: str
    model: str
    timed_out: bool = False
    timeout_message: str = ""

    def as_usage(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "rationale": self.rationale,
            "tool": self.tool_name,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": round(self.latency_ms, 3),
            "cost_usd": round(estimate_cost_usd(self.model, self.input_tokens, self.output_tokens), 8),
            "timed_out": self.timed_out,
        }


def hold_turn(provider: str, model: str) -> ModelTurn:
    return ModelTurn("", None, {}, None, 0, 0, 0.0, provider, model)


class ReplayProvider:
    """Play a committed transcript. complete() never touches the network."""

    def __init__(self, turns_by_bar: dict[int, list[ModelTurn]], provider: str, model: str) -> None:
        self.turns_by_bar = turns_by_bar
        self.provider_name = provider
        self.model = model
        self._queue: list[ModelTurn] = []

    def begin_bar(self, bar_index: int) -> None:
        self._queue = list(self.turns_by_bar.get(int(bar_index), []))

    def has_turn(self) -> bool:
        return bool(self._queue)

    def complete(self, messages: list[dict]) -> ModelTurn:
        del messages
        if not self._queue:
            return hold_turn(self.provider_name, self.model)
        return self._queue.pop(0)


class OpenAIProvider:
    def __init__(self, api_key: str, base_url: str, model: str, timeout_seconds: float) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.provider_name = "openai"

    def complete(self, messages: list[dict]) -> ModelTurn:
        payload = build_openai_payload(self.model, messages)
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        started = _now()
        try:
            body = post_json(url, payload, headers, self.timeout_seconds)
        except AgentTimeout:
            raise
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"LLM request failed with HTTP {exc.code}.") from exc
        latency = (_now() - started) * 1000
        return parse_openai_response(body, self.model, latency)


class AnthropicProvider:
    def __init__(self, api_key: str, base_url: str, model: str, timeout_seconds: float) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.provider_name = "anthropic"

    def complete(self, messages: list[dict]) -> ModelTurn:
        payload = build_anthropic_payload(self.model, messages)
        url = anthropic_messages_url(self.base_url)
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }
        started = _now()
        try:
            body = post_json(url, payload, headers, self.timeout_seconds)
        except AgentTimeout:
            raise
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"LLM request failed with HTTP {exc.code}.") from exc
        latency = (_now() - started) * 1000
        return parse_anthropic_response(body, self.model, latency)


def build_openai_payload(model: str, messages: list[dict]) -> dict:
    return {
        "model": model,
        "temperature": 0,
        "messages": to_openai_messages(messages),
        "tools": openai_tools(),
        "tool_choice": "auto",
    }


def build_anthropic_payload(model: str, messages: list[dict]) -> dict:
    system, converted = to_anthropic_messages(messages)
    return {
        "model": model,
        "max_tokens": 1024,
        "temperature": 0,
        "system": system,
        "messages": converted,
        "tools": anthropic_tools(),
    }


def to_openai_messages(messages: list[dict]) -> list[dict]:
    converted = []
    for message in messages:
        role = message["role"]
        if role == "system":
            converted.append({"role": "system", "content": message["content"]})
        elif role == "user":
            converted.append({"role": "user", "content": message["content"]})
        elif role == "assistant":
            tool_name = message.get("tool_name")
            if tool_name:
                arguments = json.dumps(message.get("tool_arguments") or {})
                converted.append(
                    {
                        "role": "assistant",
                        "content": message.get("content") or None,
                        "tool_calls": [
                            {
                                "id": message.get("tool_call_id") or "call",
                                "type": "function",
                                "function": {"name": tool_name, "arguments": arguments},
                            }
                        ],
                    }
                )
            else:
                converted.append({"role": "assistant", "content": message.get("content") or ""})
        elif role == "tool":
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": message.get("tool_call_id") or "call",
                    "content": message.get("content") or "",
                }
            )
    return converted


def to_anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts = [message["content"] for message in messages if message["role"] == "system"]
    converted: list[dict] = []
    for message in messages:
        role = message["role"]
        if role == "system":
            continue
        if role == "user":
            converted.append({"role": "user", "content": message["content"]})
        elif role == "assistant":
            blocks = []
            if message.get("content"):
                blocks.append({"type": "text", "text": message["content"]})
            if message.get("tool_name"):
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": message.get("tool_call_id") or "call",
                        "name": message["tool_name"],
                        "input": message.get("tool_arguments") or {},
                    }
                )
            converted.append({"role": "assistant", "content": blocks or ""})
        elif role == "tool":
            converted.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": message.get("tool_call_id") or "call",
                            "content": message.get("content") or "",
                        }
                    ],
                }
            )
    return "\n\n".join(system_parts), converted


def parse_openai_response(body: dict, model: str, latency_ms: float) -> ModelTurn:
    try:
        message = body["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("LLM response did not include a message.") from exc
    usage = body.get("usage") or {}
    input_tokens = int(usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or 0)
    rationale = message.get("content") if isinstance(message.get("content"), str) else ""
    tool_calls = message.get("tool_calls") or []
    if not tool_calls:
        return ModelTurn(rationale or "", None, {}, None, input_tokens, output_tokens, latency_ms, "openai", model)
    if len(tool_calls) != 1:
        return ModelTurn(
            rationale or "",
            None,
            {},
            "Only one tool call is accepted per step.",
            input_tokens,
            output_tokens,
            latency_ms,
            "openai",
            model,
        )
    call = tool_calls[0]
    function = call.get("function") or {}
    name = function.get("name")
    raw_arguments = function.get("arguments", "{}")
    arguments, invalid = _parse_argument_payload(raw_arguments)
    if not isinstance(name, str) or not name:
        invalid = invalid or "Tool call is missing a name."
        name = name if isinstance(name, str) else ""
    return ModelTurn(
        rationale or "",
        name or None,
        arguments,
        invalid,
        input_tokens,
        output_tokens,
        latency_ms,
        "openai",
        model,
    )


def parse_anthropic_response(body: dict, model: str, latency_ms: float) -> ModelTurn:
    content = body.get("content")
    if not isinstance(content, list):
        raise RuntimeError("LLM response did not include content blocks.")
    usage = body.get("usage") or {}
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    texts = [block.get("text", "") for block in content if isinstance(block, dict) and block.get("type") == "text"]
    tools = [block for block in content if isinstance(block, dict) and block.get("type") == "tool_use"]
    rationale = "\n".join(text for text in texts if text).strip()
    if not tools:
        return ModelTurn(rationale, None, {}, None, input_tokens, output_tokens, latency_ms, "anthropic", model)
    if len(tools) != 1:
        return ModelTurn(
            rationale,
            None,
            {},
            "Only one tool call is accepted per step.",
            input_tokens,
            output_tokens,
            latency_ms,
            "anthropic",
            model,
        )
    call = tools[0]
    name = call.get("name")
    raw_input = call.get("input", {})
    arguments, invalid = _parse_argument_payload(raw_input)
    if not isinstance(name, str) or not name:
        invalid = invalid or "Tool call is missing a name."
        name = name if isinstance(name, str) else ""
    return ModelTurn(
        rationale,
        name or None,
        arguments,
        invalid,
        input_tokens,
        output_tokens,
        latency_ms,
        "anthropic",
        model,
    )


def anthropic_messages_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/v1"):
        return base + "/messages"
    return base + "/v1/messages"


def post_json(url: str, payload: dict, headers: dict, timeout_seconds: float) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            return json.loads(response.read().decode())
    except TimeoutError as exc:
        raise AgentTimeout(f"LLM request timed out after {timeout_seconds:g}s.") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError):
            raise AgentTimeout(f"LLM request timed out after {timeout_seconds:g}s.") from exc
        raise RuntimeError(f"LLM request failed: {reason}") from exc


def openai_from_env(timeout_seconds: float) -> OpenAIProvider:
    api_key = os.environ.get("HARNESS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("missing openai key")
    base_url = os.environ.get("HARNESS_LLM_BASE_URL", DEFAULT_OPENAI_BASE)
    model = os.environ.get("HARNESS_LLM_MODEL", DEFAULT_OPENAI_MODEL)
    return OpenAIProvider(api_key, base_url, model, timeout_seconds)


def anthropic_from_env(timeout_seconds: float) -> AnthropicProvider:
    api_key = os.environ.get("HARNESS_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("missing anthropic key")
    base_url = os.environ.get("HARNESS_LLM_BASE_URL", DEFAULT_ANTHROPIC_BASE)
    model = os.environ.get("HARNESS_LLM_MODEL", DEFAULT_ANTHROPIC_MODEL)
    return AnthropicProvider(api_key, base_url, model, timeout_seconds)


def _parse_argument_payload(raw: object) -> tuple[dict, str | None]:
    if raw is None:
        return {}, None
    if isinstance(raw, dict):
        return raw, None
    if isinstance(raw, str):
        text = raw.strip() or "{}"
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {}, "Tool arguments were not valid JSON."
        if not isinstance(parsed, dict):
            return {}, "Tool arguments must be a JSON object."
        return parsed, None
    return {}, "Tool arguments must be a JSON object."


def _now() -> float:
    import time

    return time.perf_counter()
