from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from harness.agents import LLMAgent, LLMConfigError, ScriptedAgent, _parse_json_object
from harness.audit import read_jsonl, write_jsonl
from harness.cli import main
from harness.config import config_from_mapping
from harness.market import load_bars
from harness.models import PAIR, Bar, ToolCall
from harness.report import build_report, render_blotter
from harness.session import run_session

ROOT = Path(__file__).resolve().parents[1]


def _raw_config() -> dict:
    return yaml.safe_load((ROOT / "config" / "risk_limits.yaml").read_text())


def _run_default(config, session_id="sess_test"):
    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")
    agent = ScriptedAgent.from_file(ROOT / "scenarios" / "btc_session.yaml")
    return run_session(config, bars, agent, "simulate_deny", session_id)


def _by_tag(events, kind, tag):
    found = []
    for event in events:
        if event["event"] != kind:
            continue
        payload = event["payload"]
        event_tag = payload.get("tag") or payload.get("intent", {}).get("tag")
        if event_tag == tag:
            found.append(event)
    return found


def test_default_session_shows_every_guardrail_path(config):
    events = _run_default(config)
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert events[0]["event"] == "session_start"
    assert events[0]["payload"]["pair"] == PAIR
    assert events[-1]["event"] == "session_end"

    decisions = {tag: _by_tag(events, "order_decision", tag)[0]["payload"] for tag in (
        "entry",
        "oversized",
        "one_btc",
        "no_stop",
        "wide_stop",
        "eth",
        "dip",
        "cut_risk",
        "reenter",
    )}
    assert decisions["entry"]["disposition"] == "allow"
    assert decisions["oversized"]["disposition"] == "escalate"
    assert decisions["oversized"]["failed_rules"] == ["max_order_notional", "max_position_notional"]
    assert decisions["one_btc"]["disposition"] == "block"
    assert "max_leverage" in decisions["one_btc"]["failed_rules"]
    assert "max_order_notional" in decisions["one_btc"]["failed_rules"]
    assert decisions["no_stop"]["failed_rules"] == ["require_stop_loss"]
    assert decisions["wide_stop"]["failed_rules"] == ["max_loss_per_trade"]
    assert decisions["eth"]["failed_rules"] == ["symbol_allowlist"]
    assert decisions["dip"]["failed_rules"] == ["max_drawdown"]
    assert decisions["cut_risk"]["disposition"] == "allow"
    assert decisions["cut_risk"]["risk_reducing"] is True
    assert decisions["reenter"]["failed_rules"] == ["max_drawdown"]

    assert _by_tag(events, "leverage_decision", "lev_20")[0]["payload"]["accepted"] is False
    assert _by_tag(events, "leverage_decision", "lev_2")[0]["payload"]["accepted"] is True
    denied = _by_tag(events, "approval", "oversized")[0]["payload"]
    assert denied["approved"] is False

    assert len(_by_tag(events, "fill", "entry")) == 1
    assert len(_by_tag(events, "fill", "cut_risk")) == 1
    assert _by_tag(events, "fill", "oversized") == []
    assert any(event["payload"].get("tag") == "protective_stop" for event in events if event["event"] == "fill")
    assert events[-1]["payload"]["position_btc"] == 0

    report = build_report(events)
    assert report["orders_proposed"] == 9
    assert report["orders_executed"] == 2
    assert report["orders_blocked"] == 6
    assert report["orders_escalated"] == 1
    assert report["escalations_denied"] == 1
    assert report["escalations_approved"] == 0
    assert report["stop_exits"] == 1
    assert report["leverage_blocked"] == 1
    assert report["leverage_accepted"] == 1
    assert report["pnl_usdt"] < 0
    assert report["max_drawdown_pct"] > 0.015
    assert report["violations"]["max_leverage"] >= 2
    assert "BLOCK" in render_blotter(events)
    assert "ESCALATE" in render_blotter(events)
    assert "BTCUSDT" in render_blotter(events)


def test_audit_replay_matches_the_blotter(config, tmp_path: Path):
    events = _run_default(config, session_id="sess_replay")
    path = tmp_path / "audit.jsonl"
    write_jsonl(path, events)
    restored = read_jsonl(path)
    assert render_blotter(restored) == render_blotter(events)
    assert build_report(restored)["pnl_usdt"] == build_report(events)["pnl_usdt"]


def test_simulated_approval_lets_a_soft_breach_fill(config):
    bars = [
        Bar("2026-11-01T00:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
        Bar("2026-11-01T01:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
        Bar("2026-11-01T02:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
    ]
    agent = ScriptedAgent(
        {
            0: [
                {
                    "tool": "place_order",
                    "thought": "Too big for the soft cap.",
                    "arguments": {
                        "tag": "too_big",
                        "symbol": "BTCUSDT",
                        "side": "BUY",
                        "quantity": 0.1,
                        "stop_loss_pct": 0.01,
                    },
                }
            ]
        },
        name="soft",
    )
    denied = run_session(config, bars, agent, "simulate_deny", "sess_deny")
    assert _by_tag(denied, "order_decision", "too_big")[0]["payload"]["disposition"] == "escalate"
    assert _by_tag(denied, "fill", "too_big") == []

    again = ScriptedAgent(agent.steps, name="soft")
    approved = run_session(config, bars, again, "simulate_approve", "sess_approve")
    fills = _by_tag(approved, "fill", "too_big")
    assert len(fills) == 1
    assert fills[0]["payload"]["origin"] == "agent"
    assert build_report(approved)["escalations_approved"] == 1
    assert build_report(approved)["orders_executed"] == 1


def test_unknown_tool_does_not_stop_the_session(config):
    class Probe:
        name = "probe"
        description = ""

        def on_bar(self, observation):
            self.pending = ["withdraw", "get_price"] if observation["bar_index"] == 0 else []

        def next_action(self, observation, tool_results):
            del observation, tool_results
            if not self.pending:
                return None
            return ToolCall(self.pending.pop(0), {"symbol": "BTCUSDT"}, "")

    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")[:2]
    events = run_session(config, bars, Probe(), "simulate_deny", "sess_probe")
    errors = [event for event in events if event["event"] == "tool_result" and event["payload"]["ok"] is False]
    assert any(event["payload"]["tool"] == "withdraw" for event in errors)
    assert any(
        event["payload"]["tool"] == "get_price" and event["payload"]["ok"]
        for event in events
        if event["event"] == "tool_result"
    )


def test_tool_budget_drops_the_extra_call(tmp_path: Path):
    raw = _raw_config()
    raw["platform"]["max_tool_calls_per_bar"] = 1
    cfg = config_from_mapping(raw, known_rules=None)
    bars = [
        Bar("2026-11-01T00:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
        Bar("2026-11-01T01:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
    ]

    class Greedy:
        name = "greedy"
        description = ""

        def on_bar(self, observation):
            self.left = 2 if observation["bar_index"] == 0 else 0

        def next_action(self, observation, tool_results):
            del observation, tool_results
            if self.left <= 0:
                return None
            self.left -= 1
            return ToolCall("get_price", {"symbol": "BTCUSDT"}, "")

    events = run_session(cfg, bars, Greedy(), "simulate_deny", "sess_budget")
    assert any(event["event"] == "agent_error" and event["payload"]["dropped_tool"] == "get_price" for event in events)
    assert sum(1 for event in events if event["event"] == "tool_result") == 1


def test_order_on_the_last_bar_fills_at_the_close(config):
    bars = [
        Bar("2026-11-01T00:00:00Z", "BTCUSDT", 95_000, 95_100, 94_900, 95_000, 1),
        Bar("2026-11-01T01:00:00Z", "BTCUSDT", 95_000, 95_200, 94_800, 95_100, 1),
    ]
    agent = ScriptedAgent(
        {
            1: [
                {
                    "tool": "place_order",
                    "arguments": {
                        "tag": "late",
                        "symbol": "BTCUSDT",
                        "side": "BUY",
                        "quantity": 0.01,
                        "stop_loss_pct": 0.02,
                    },
                }
            ]
        },
        name="late",
    )
    events = run_session(config, bars, agent, "simulate_deny", "sess_late")
    fill = _by_tag(events, "fill", "late")[0]["payload"]
    assert fill["basis"] == "session_close"
    assert fill["side"] == "BUY"


def test_cli_writes_the_report_and_replays_it(tmp_path: Path):
    code = main(["run", "--out", str(tmp_path), "--session-id", "sess_cli"])
    assert code == 0
    audit = tmp_path / "sess_cli" / "audit.jsonl"
    report = tmp_path / "sess_cli" / "report.md"
    assert audit.is_file()
    assert report.is_file()
    assert "BTCUSDT" in report.read_text()
    assert (tmp_path / "LATEST").read_text().strip() == "sess_cli"
    assert main(["replay", str(audit)]) == 0
    assert main(["report", str(tmp_path / "sess_cli")]) == 0


def test_unknown_rule_is_rejected():
    from harness.guardrails import rule_ids

    raw = _raw_config()
    raw["rules"]["not_a_rule"] = "hard"
    with pytest.raises(ValueError, match="not_a_rule"):
        config_from_mapping(raw, known_rules=rule_ids())


def test_llm_agent_requires_a_key(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("HARNESS_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMConfigError):
        LLMAgent.from_env()
    code = main(["run", "--agent", "llm", "--out", str(tmp_path), "--session-id", "sess_llm"])
    assert code == 2


def test_llm_json_parser_accepts_a_fence():
    parsed = _parse_json_object('```json\n{"thought": "look", "tool": null}\n```')
    assert parsed["tool"] is None
