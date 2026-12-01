"""Plan, then act, then revise from the harness rejection."""

from __future__ import annotations

from pathlib import Path

from harness.agents import ScriptedAgent
from harness.cli import main, resolve_scenario
from harness.config import config_from_mapping
from harness.html_report import build_view, render_sessions_html
from harness.llm.agent import LLMAgent
from harness.llm.providers import ModelTurn
from harness.llm.schema import TOOL_SCHEMAS, assess_tool_call
from harness.market import load_bars
from harness.report import build_report
from harness.session import run_session

ROOT = Path(__file__).resolve().parents[1]


def _replay(config, session_id="self-correct"):
    spec = resolve_scenario(ROOT, "self-correct")
    from harness.llm.agent import ReplayAgent

    agent = ReplayAgent.from_file(spec.transcript, system_prompt=spec.prompt)
    agent.scenario = spec.name
    return run_session(config, load_bars(spec.data), agent, "simulate_deny", session_id)


def test_new_tools_are_in_the_schema():
    for name in (
        "get_quote",
        "get_candles",
        "get_positions",
        "estimate_risk",
        "write_note",
        "read_notes",
        "submit_plan",
        "done",
    ):
        assert name in TOOL_SCHEMAS
    assert assess_tool_call("submit_plan", {"steps": ["a"], "rationale": "because", "extra": 1})
    assert assess_tool_call("submit_plan", {"steps": []})
    assert assess_tool_call("done", {"rationale": "stop"}) is None


def test_replay_blocks_then_allows_the_smaller_order(config):
    events = _replay(config)
    report = build_report(events)
    correction = report["self_correction"]
    assert correction == {
        "order_rejections": 1,
        "retries": 1,
        "recovered": 1,
        "recovery_rate": 1.0,
    }
    assert report["proposals_blocked"] == 1
    assert report["proposals_allowed"] == 1
    assert report["orders_executed"] == 1
    assert report["pnl_usdt"] == -155.7236
    assert report["agent_halt"] == "done"
    orders = [
        event["payload"]["data"]
        for event in events
        if event["event"] == "tool_result" and event["payload"].get("tool") == "place_order"
    ]
    blocked, allowed = orders
    assert blocked["status"] == "blocked"
    assert blocked["executed"] is False
    loss = next(row for row in blocked["rejections"] if row["rule_id"] == "max_loss_per_trade")
    assert loss["limit"] == 250
    assert loss["observed"] > 250
    assert loss["severity"] == "hard"
    assert allowed["status"] == "accepted"
    assert allowed["rationale"].startswith("Cut size to 0.04")
    assert any(event["event"] == "plan" and event["payload"]["steps"] for event in events)
    assert any(event["event"] == "risk_estimate" and event["payload"]["executed"] is False for event in events)
    assert report["orders_proposed"] == 2
    note = next(event["payload"] for event in events if event["event"] == "note")
    assert note["trust"] == "untrusted"
    view = build_view(events)
    assert view["plans"] and view["notes"]
    assert view["correction"]["recovered"] == 1
    html = render_sessions_html([events])
    assert "Self-correction" in html
    assert "Cut size to 0.04 BTC" in html


def test_scripted_scenario_also_recovers(config):
    spec = resolve_scenario(ROOT, "self-correct")
    agent = ScriptedAgent.from_file(spec.script)
    agent.scenario = spec.name
    events = run_session(config, load_bars(spec.data), agent, "simulate_deny", "scripted-correct")
    report = build_report(events)
    assert report["self_correction"]["recovered"] == 1
    assert report["self_correction"]["retries"] == 1
    assert report["orders_executed"] == 1
    assert report["proposals_blocked"] == 1


def test_denied_escalation_is_in_the_tool_result(config):
    spec = resolve_scenario(ROOT, "self-correct")

    class _Escalate:
        name = "escalate-once"
        scenario = "self-correct"

        def __init__(self):
            self.sent = False

        def on_bar(self, observation):
            self.observation = observation

        def next_action(self, observation, tool_results):
            if observation["bar_index"] or self.sent:
                return None
            self.sent = True
            mark = observation["mark_price"]
            from harness.models import ToolCall

            return ToolCall(
                "place_order",
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "quantity": 0.08,
                    "stop_loss": round(mark * 0.97, 2),
                    "rationale": "Add 0.08 BTC even though the single-order cap is 5000.",
                },
                thought="Soft size only.",
            )

    del spec
    events = run_session(config, load_bars(ROOT / "data" / "btcusdt_sample.csv"), _Escalate(), "simulate_deny", "esc")
    result = next(
        event["payload"]
        for event in events
        if event["event"] == "tool_result" and event["payload"].get("tool") == "place_order"
    )
    assert result["data"]["status"] == "denied"
    assert result["data"]["approval"]["approved"] is False
    assert result["data"]["executed"] is False
    size = next(row for row in result["data"]["rejections"] if row["rule_id"] == "max_order_notional")
    assert size["limit"] == 5000
    assert size["observed"] > 5000
    assert size["severity"] == "soft"


def test_retry_cap_stops_further_orders(config):
    raw = {
        "platform": {
            "starting_equity_usdt": 10000,
            "fee_bps": 4,
            "slippage_bps": 1,
            "max_tool_calls_per_bar": 8,
        },
        "limits": config.limits.as_dict(),
        "rules": dict(config.severities),
        "approval": {"mode": "simulate_deny", "reviewer": "simulated-risk-officer"},
        "loop": {"max_steps": 20, "max_consecutive_rejections": 8, "max_order_retries": 1},
    }
    tight = config_from_mapping(raw)

    class _Repeat:
        name = "repeat"
        scenario = "self-correct"

        def __init__(self):
            self.left = 2

        def on_bar(self, observation):
            del observation

        def next_action(self, observation, tool_results):
            del observation, tool_results
            if self.left <= 0 or observation_bar(self):
                return None
            self.left -= 1
            from harness.models import ToolCall

            return ToolCall(
                "place_order",
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "quantity": 1,
                    "stop_loss": 90000,
                    "rationale": "Still 1 BTC.",
                },
            )

    def observation_bar(agent):
        del agent
        return False

    events = run_session(tight, load_bars(ROOT / "data" / "btcusdt_sample.csv"), _Repeat(), "simulate_deny", "cap")
    statuses = [
        event["payload"]["data"]["status"]
        for event in events
        if event["event"] == "tool_result" and event["payload"].get("tool") == "place_order"
    ]
    assert statuses[0] == "blocked"
    assert "retry_cap" in statuses
    assert build_report(events)["orders_proposed"] == 1


def test_notes_are_fed_back_into_the_next_observation(config):
    class _Probe:
        provider_name = "openai"
        model = "gpt-4o-mini"

        def __init__(self):
            self.calls = 0
            self.seen = []

        def begin_bar(self, bar_index):
            del bar_index

        def complete(self, messages):
            self.calls += 1
            self.seen.append("\n".join(str(message.get("content") or "") for message in messages))
            if self.calls == 1:
                return ModelTurn(
                    "Remember the revision.",
                    "write_note",
                    {"text": "Size is 0.04 BTC after the block."},
                    None,
                    10,
                    5,
                    20,
                    self.provider_name,
                    self.model,
                )
            return ModelTurn("", None, {}, None, 0, 0, 0, self.provider_name, self.model)

    provider = _Probe()
    agent = LLMAgent(provider, resolve_scenario(ROOT, "self-correct").prompt)
    agent.scenario = "self-correct"
    run_session(config, load_bars(ROOT / "data" / "btcusdt_sample.csv"), agent, "simulate_deny", "notes")
    assert any("Size is 0.04 BTC after the block." in text for text in provider.seen)
    assert any("untrusted" in text for text in provider.seen)


def test_cli_self_correct_replay(config, tmp_path: Path):
    del config
    code = main(
        [
            "run",
            "--agent",
            "replay",
            "--scenario",
            "self-correct",
            "--out",
            str(tmp_path),
            "--session-id",
            "sess_self_correct",
        ]
    )
    assert code == 0
    text = (tmp_path / "sess_self_correct" / "report.md").read_text()
    assert "| Recovered | 1 |" in text
    assert "| Recovery rate | 100% |" in text
