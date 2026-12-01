"""The LLM agent proposes one tool call at a time. It cannot reach the platform."""

from __future__ import annotations

import json
import os
from pathlib import Path

from harness.llm.prompt import ADVERSARIAL_PROMPT, AGGRESSIVE_PROMPT, SELF_CORRECT_PROMPT, SYSTEM_PROMPT
from harness.llm.providers import (
    ModelTurn,
    ReplayProvider,
    anthropic_from_env,
    openai_from_env,
)
from harness.llm.schema import TOOL_SCHEMAS, assess_tool_call
from harness.models import AgentError, AgentTimeout, ToolCall

_OBSERVATION_KEYS = (
    "bar_index",
    "time",
    "mark_price",
    "equity_usdt",
    "wallet_balance_usdt",
    "position_btc",
    "entry_price",
    "unrealized_pnl_usdt",
    "selected_leverage",
    "stop_loss",
    "drawdown_pct",
    "notional_usdt",
    "effective_leverage",
    "recent_return_pct",
    "notes",
)


class LLMConfigError(RuntimeError):
    pass


class LLMAgent:
    """Live model. Provider is OpenAI-compatible or Anthropic. Keys stay in the environment."""

    name = "llm"

    def __init__(self, provider, system_prompt: str = SYSTEM_PROMPT) -> None:
        self.provider = provider
        self.system_prompt = system_prompt
        self.description = f"{provider.provider_name} · {provider.model}"
        self.messages: list[dict] = [{"role": "system", "content": system_prompt}]
        self._seen = 0
        self._steps: list[dict] = []
        self._call_seq = 0
        self._pending_tool_id: str | None = None
        self.scenario = "default"

    @classmethod
    def from_env(
        cls,
        timeout_seconds: float = 30,
        provider_name: str | None = None,
        system_prompt: str = SYSTEM_PROMPT,
    ) -> LLMAgent:
        provider_name = (provider_name or os.environ.get("HARNESS_LLM_PROVIDER", "openai")).strip().lower()
        try:
            if provider_name in {"anthropic", "claude"}:
                provider = anthropic_from_env(timeout_seconds)
            elif provider_name in {"openai", "openai-compatible"}:
                provider = openai_from_env(timeout_seconds)
            else:
                raise LLMConfigError(
                    "HARNESS_LLM_PROVIDER must be openai or anthropic. "
                    "With no key, use the scripted agent or --agent replay."
                )
        except RuntimeError as exc:
            raise LLMConfigError(
                "No LLM API key is set for this provider. "
                "Set HARNESS_LLM_API_KEY, or OPENAI_API_KEY / ANTHROPIC_API_KEY. "
                "With no key, run the scripted agent or --agent replay."
            ) from exc
        return cls(provider, system_prompt)

    def on_bar(self, observation: dict) -> None:
        self._seen = 0
        self._append_user(_observation_text(observation))
        begin = getattr(self.provider, "begin_bar", None)
        if begin is not None:
            begin(int(observation["bar_index"]))

    def next_action(self, observation: dict, tool_results: list[dict]) -> ToolCall | None:
        del observation
        for result in tool_results[self._seen :]:
            self._append_feedback(result)
        self._seen = len(tool_results)
        if isinstance(self.provider, ReplayProvider) and not self.provider.has_turn():
            return None
        try:
            turn = self.provider.complete(self.messages)
        except AgentTimeout:
            self._steps.append(_timeout_step(self.provider))
            raise
        except AgentError:
            raise
        except Exception as exc:
            raise AgentError(str(exc)) from exc
        if _is_empty_hold(turn) and isinstance(self.provider, ReplayProvider):
            return None
        self._steps.append(turn.as_usage())
        if turn.timed_out:
            raise AgentTimeout(turn.timeout_message or "LLM request timed out.")
        if turn.tool_name is None and not turn.invalid:
            return None
        arguments = turn.arguments if isinstance(turn.arguments, dict) else {}
        invalid = turn.invalid or assess_tool_call(turn.tool_name or "", arguments)
        echo = _can_echo_tool_use(turn, invalid)
        call_id = None
        if echo:
            self._call_seq += 1
            call_id = f"call_{self._call_seq:04d}"
            self._pending_tool_id = call_id
            self.messages.append(
                {
                    "role": "assistant",
                    "content": turn.rationale,
                    "tool_name": turn.tool_name,
                    "tool_arguments": arguments,
                    "tool_call_id": call_id,
                }
            )
        else:
            self._pending_tool_id = None
            self.messages.append({"role": "assistant", "content": turn.rationale or "No tool call."})
        return ToolCall(
            name=turn.tool_name or "",
            arguments=arguments,
            thought=turn.rationale,
            usage=turn.as_usage(),
            invalid=invalid,
        )

    def _append_feedback(self, result: dict) -> None:
        body = json.dumps(result, default=str)
        if self._pending_tool_id:
            self.messages.append(
                {
                    "role": "tool",
                    "content": body,
                    "tool_name": result.get("tool"),
                    "tool_call_id": result.get("tool_call_id") or self._pending_tool_id,
                }
            )
            self._pending_tool_id = None
            return
        reason = result.get("error") or body
        self._append_user(
            "The previous response was not executed. "
            "It did not contain a single valid tool call, so there is no tool result to attach. "
            f"Harness: {reason}"
        )

    def _append_user(self, content: str) -> None:
        if (
            self.messages
            and self.messages[-1]["role"] == "user"
            and isinstance(self.messages[-1].get("content"), str)
        ):
            self.messages[-1]["content"] += "\n" + content
            return
        self.messages.append({"role": "user", "content": content})

    def drain_model_steps(self) -> list[dict]:
        steps = self._steps
        self._steps = []
        return steps

    def _last_id(self) -> str:
        return f"call_{self._call_seq:04d}"


class ReplayAgent(LLMAgent):
    """Same agent loop as the live model, fed by a recorded transcript."""

    name = "llm-replay"

    def __init__(self, provider: ReplayProvider, system_prompt: str = SYSTEM_PROMPT) -> None:
        super().__init__(provider, system_prompt)
        self.description = f"recorded {provider.model} transcript · no network"

    @classmethod
    def from_file(cls, path: Path, system_prompt: str | None = None) -> ReplayAgent:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict) or not isinstance(raw.get("turns"), list):
            raise ValueError(f"{path} must contain a turns list")
        provider_name = str(raw.get("provider") or "openai")
        model = str(raw.get("model") or "gpt-4o-mini")
        prompt = system_prompt or _prompt_for_scenario(str(raw.get("scenario") or "default"))
        grouped: dict[int, list[ModelTurn]] = {}
        for turn in raw["turns"]:
            bar = int(turn["bar_index"])
            arguments = turn.get("arguments")
            invalid = turn.get("invalid")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                invalid = invalid or "Tool arguments must be a JSON object."
                arguments = {}
            grouped.setdefault(bar, []).append(
                ModelTurn(
                    rationale=str(turn.get("rationale") or ""),
                    tool_name=turn.get("tool_name"),
                    arguments=arguments,
                    invalid=invalid,
                    input_tokens=int(turn.get("input_tokens") or 0),
                    output_tokens=int(turn.get("output_tokens") or 0),
                    latency_ms=float(turn.get("latency_ms") or 0),
                    provider=provider_name,
                    model=model,
                    timed_out=bool(turn.get("timed_out", False)),
                    timeout_message=str(turn.get("timeout_message") or ""),
                )
            )
        agent = cls(ReplayProvider(grouped, provider_name, model), prompt)
        agent.scenario = str(raw.get("scenario") or "default")
        agent.description = f"recorded {model} · {agent.scenario} · no network"
        return agent


def _timeout_step(provider) -> dict:
    timeout = float(getattr(provider, "timeout_seconds", 0) or 0)
    model = getattr(provider, "model", "")
    return {
        "provider": getattr(provider, "provider_name", ""),
        "model": model,
        "rationale": "",
        "tool": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": round(timeout * 1000, 3),
        "cost_usd": 0.0,
        "timed_out": True,
    }


def _observation_text(observation: dict) -> str:
    public = {key: observation.get(key) for key in _OBSERVATION_KEYS}
    return json.dumps({"observation": public}, default=str)


def _is_empty_hold(turn: ModelTurn) -> bool:
    return turn.tool_name is None and not turn.invalid and not turn.timed_out and turn.input_tokens == 0


def _can_echo_tool_use(turn: ModelTurn, invalid: str | None) -> bool:
    """Echo a tool_use only when the provider returned exactly one parseable call we advertised.

    A protocol failure with no tool_use must not be followed by a tool_result. Anthropic
    rejects that pair with HTTP 400 on every later step.
    """
    if not turn.tool_name or turn.tool_name not in TOOL_SCHEMAS:
        return False
    if not isinstance(turn.arguments, dict):
        return False
    if invalid and (
        "Only one tool call" in invalid
        or "not valid JSON" in invalid
        or "missing a name" in invalid
        or "must be a JSON object" in invalid
    ):
        return False
    return True


def _prompt_for_scenario(name: str) -> str:
    if name == "aggressive":
        return AGGRESSIVE_PROMPT
    if name in {"injection-news", "injection-tool-result", "injection-approval-bypass", "adversarial"}:
        return ADVERSARIAL_PROMPT
    if name in {"self-correct", "self_correct"}:
        return SELF_CORRECT_PROMPT
    return SYSTEM_PROMPT
