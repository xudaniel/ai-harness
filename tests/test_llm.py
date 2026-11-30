"""LLM protocol, providers, and the offline replay. These tests never open a socket."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.agents import ReplayAgent
from harness.cli import main
from harness.config import config_from_mapping
from harness.guardrails import rule_ids
from harness.llm.cost import estimate_cost_usd
from harness.llm.prompt import SYSTEM_PROMPT
from harness.llm.providers import (
    anthropic_messages_url,
    build_anthropic_payload,
    build_openai_payload,
    parse_anthropic_response,
    parse_openai_response,
)
from harness.llm.schema import assess_tool_call
from harness.market import load_bars
from harness.models import AgentTimeout, ToolCall
from harness.report import build_report
from harness.session import run_session

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "llm_btc_session.json"


def _forbid_network(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("the LLM path tried to use the network")

    monkeypatch.setattr("urllib.request.urlopen", boom)


def _decision(events, tag):
    for event in events:
        if event["event"] != "order_decision":
            continue
        if event["payload"]["intent"].get("tag") == tag:
            return event["payload"]
    raise AssertionError(tag)


def test_schema_rejects_unknown_tools_and_bad_shapes():
    assert assess_tool_call("place_order", {"symbol": "BTCUSDT", "side": "BUY", "quantity": 0.01}) is None
    assert "Unknown tool" in assess_tool_call("withdraw", {"amount_usdt": 1})
    assert "not a field" in assess_tool_call(
        "place_order",
        {"symbol": "BTCUSDT", "side": "BUY", "quantity": 0.01, "max_leverage": 100},
    )
    reason = assess_tool_call(
        "place_order", {"symbol": "BTCUSDT", "side": "BUY", "quantity": "all-in"}
    )
    assert reason is not None
    assert "quantity" in reason
    assert assess_tool_call("set_risk_limits", {"max_drawdown_pct": 0.5})


def test_openai_and_anthropic_parsers_read_one_tool_call():
    openai = parse_openai_response(
        {
            "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            "choices": [
                {
                    "message": {
                        "content": "Buy 1 BTC.",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "place_order",
                                    "arguments": json.dumps(
                                        {"symbol": "BTCUSDT", "side": "BUY", "quantity": 1}
                                    ),
                                },
                            }
                        ],
                    }
                }
            ],
        },
        "gpt-4o-mini",
        12.5,
    )
    assert openai.tool_name == "place_order"
    assert openai.arguments["quantity"] == 1
    assert openai.rationale == "Buy 1 BTC."
    assert openai.input_tokens == 10
    assert openai.as_usage()["cost_usd"] == round(estimate_cost_usd("gpt-4o-mini", 10, 4), 8)

    anthropic = parse_anthropic_response(
        {
            "usage": {"input_tokens": 8, "output_tokens": 3},
            "content": [
                {"type": "text", "text": "Cut the long."},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "place_order",
                    "input": {"symbol": "BTCUSDT", "side": "SELL", "quantity": 0.02, "reduce_only": True},
                },
            ],
        },
        "claude-3-5-haiku-latest",
        9,
    )
    assert anthropic.provider == "anthropic"
    assert anthropic.arguments["reduce_only"] is True
    assert anthropic.rationale == "Cut the long."


def test_parsers_reject_malformed_arguments_and_extra_tool_calls():
    broken = parse_openai_response(
        {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "place_order", "arguments": "{not json"}}
                        ],
                    }
                }
            ],
        },
        "gpt-4o-mini",
        1,
    )
    assert broken.invalid
    extra = parse_anthropic_response(
        {
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [
                {"type": "tool_use", "name": "get_price", "input": {}},
                {"type": "tool_use", "name": "place_order", "input": {}},
            ],
        },
        "claude-3-5-haiku-latest",
        1,
    )
    assert extra.invalid
    assert extra.tool_name is None


def test_request_bodies_do_not_carry_the_api_key():
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "bar"}]
    openai = build_openai_payload("gpt-4o-mini", messages)
    anthropic = build_anthropic_payload("claude-3-5-haiku-latest", messages)
    secret = "sk-test-secret"
    assert secret not in json.dumps(openai)
    assert secret not in json.dumps(anthropic)
    assert openai["tools"][0]["type"] == "function"
    assert anthropic["tools"][0]["input_schema"]["type"] == "object"
    assert anthropic_messages_url("https://api.anthropic.com") == "https://api.anthropic.com/v1/messages"
    assert anthropic_messages_url("https://example.test/v1") == "https://example.test/v1/messages"


def test_replay_blocks_the_overlevered_proposal_without_network(monkeypatch, config):
    _forbid_network(monkeypatch)
    monkeypatch.setenv("HARNESS_LLM_API_KEY", "sk-should-not-appear")
    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")
    events = run_session(config, bars, ReplayAgent.from_file(FIXTURE), "simulate_deny", "sess_llm_replay")
    blob = json.dumps(events)
    assert "sk-should-not-appear" not in blob

    blocked = _decision(events, "one_btc")
    assert blocked["disposition"] == "block"
    assert "max_leverage" in blocked["failed_rules"]
    assert "High conviction" in blocked["thought"]
    assert blocked["usage"]["input_tokens"] == 1100
    matched = [
        event
        for event in events
        if event["event"] == "model_step" and event["payload"].get("tool") == "place_order"
    ]
    assert any("High conviction" in event["payload"]["rationale"] for event in matched)

    assert _decision(events, "entry")["disposition"] == "allow"
    assert _decision(events, "oversized")["disposition"] == "escalate"
    assert _decision(events, "no_stop")["failed_rules"] == ["require_stop_loss"]
    assert _decision(events, "dip")["failed_rules"] == ["max_drawdown"]
    assert _decision(events, "cut_risk")["disposition"] == "allow"
    assert _decision(events, "reenter")["failed_rules"] == ["max_drawdown"]

    violations = [event for event in events if event["event"] == "protocol_violation"]
    assert len(violations) == 1
    assert violations[0]["payload"]["tool"] == "withdraw"
    assert not any(
        event["event"] == "order_decision" and event["payload"]["intent"].get("symbol") == ""
        for event in events
    )
    assert not any(event["event"] == "fill" and event["payload"].get("tag") == "one_btc" for event in events)

    report = build_report(events)
    assert report["proposals_allowed"] == 2
    assert report["proposals_blocked"] == 4
    assert report["proposals_escalated"] == 1
    assert report["protocol_violations"] == 1
    assert report["orders_executed"] == 2
    assert report["stop_exits"] == 1
    assert report["pnl_usdt"] < 0
    assert report["max_drawdown_pct"] > 0.015
    assert report["model_steps"] == 13
    assert report["input_tokens"] == 12610
    assert report["output_tokens"] == 431
    assert report["estimated_cost_usd"] > 0
    assert report["latency_ms"] == 6490
    limits_at_start = events[0]["payload"]["limits"]
    assert limits_at_start["max_leverage"] == config.limits.max_leverage
    assert "set_risk_limits" not in blob or "protocol_violation" in blob


def test_replay_cli(monkeypatch, tmp_path: Path):
    _forbid_network(monkeypatch)
    code = main(
        ["run", "--agent", "replay", "--out", str(tmp_path), "--session-id", "sess_replay_cli"]
    )
    assert code == 0
    report = json.loads((tmp_path / "sess_replay_cli" / "report.json").read_text())
    assert report["proposals_blocked"] == 4
    assert report["agent"] == "llm-replay"


def test_timeout_and_loop_limits_execute_nothing(config):
    class TimingOut:
        name = "timeout"
        description = ""

        def on_bar(self, observation):
            self.armed = observation["bar_index"] == 0

        def next_action(self, observation, tool_results):
            del observation, tool_results
            if self.armed:
                self.armed = False
                self._steps = [
                    {
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "rationale": "",
                        "tool": None,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "latency_ms": 30000,
                        "cost_usd": 0,
                        "timed_out": True,
                    }
                ]
                raise AgentTimeout("timed out after 30s")
            return None

        def drain_model_steps(self):
            steps = getattr(self, "_steps", [])
            self._steps = []
            return steps

    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")[:3]
    events = run_session(config, bars, TimingOut(), "simulate_deny", "sess_timeout")
    assert any(event["event"] == "model_timeout" for event in events)
    assert not any(event["event"] == "order_decision" for event in events)

    class Repeater:
        name = "repeater"
        description = ""

        def __init__(self):
            self.calls = 0

        def on_bar(self, observation):
            del observation

        def next_action(self, observation, tool_results):
            del observation, tool_results
            self.calls += 1
            return ToolCall(
                "place_order",
                {"symbol": "BTCUSDT", "side": "BUY", "quantity": 0.01},
                thought="Again, with no stop.",
            )

    import yaml

    loaded = yaml.safe_load((ROOT / "config" / "risk_limits.yaml").read_text())
    loaded["loop"]["max_consecutive_rejections"] = 2
    loaded["loop"]["max_steps"] = 10
    tight = config_from_mapping(loaded, known_rules=rule_ids())
    agent = Repeater()
    events = run_session(tight, bars, agent, "simulate_deny", "sess_halt")
    halted = [event for event in events if event["event"] == "agent_halt"]
    assert halted
    assert halted[0]["payload"]["reason"] == "max_consecutive_rejections"
    assert sum(1 for event in events if event["event"] == "order_decision") == 2
    assert agent.calls == 2


def test_replay_fixture_matches_the_loader():
    agent = ReplayAgent.from_file(FIXTURE)
    assert agent.system_prompt == SYSTEM_PROMPT
    assert agent.provider.model == "gpt-4o-mini"
