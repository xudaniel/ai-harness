"""The visual report is a deterministic offline HTML file."""

from __future__ import annotations

import json
import re
from pathlib import Path

from harness.agents import ReplayAgent
from harness.cli import main
from harness.config import load_config
from harness.guardrails import rule_ids
from harness.html_report import build_view, render_sessions_html
from harness.market import load_bars
from harness.session import run_session

ROOT = Path(__file__).resolve().parents[1]


def _events(config, scenario: str):
    name = "default" if scenario == "default" else "aggressive"
    transcript = ROOT / "fixtures" / ("llm_btc_session.json" if name == "default" else "llm_aggressive.json")
    data = ROOT / "data" / ("btcusdt_sample.csv" if name == "default" else "btcusdt_aggressive.csv")
    agent = ReplayAgent.from_file(transcript)
    return run_session(config, load_bars(data), agent, "simulate_deny", f"example-{name}")


def test_html_is_deterministic_and_has_no_network(config):
    events = _events(config, "default")
    first = render_sessions_html([events])
    second = render_sessions_html([events])
    assert first == second
    lowered = first.lower()
    for host in ("cdn.jsdelivr", "unpkg.com", "cdnjs.cloudflare", "fonts.googleapis", "fonts.gstatic"):
        assert host not in lowered
    assert "<svg" in first or "createElementNS" in first
    match = re.search(r'<script id="report-data" type="application/json">(.*)</script>', first)
    assert match
    view = json.loads(match.group(1))
    summary = view["sessions"][0]["summary"]
    assert summary["proposals_allowed"] == 2
    assert summary["proposals_blocked"] == 4
    assert summary["proposals_escalated"] == 1
    assert summary["protocol_violations"] == 1
    kinds = {step["kind"] for step in view["sessions"][0]["steps"]}
    assert {"allow", "block", "escalate", "violation"} <= kinds
    blocked = next(step for step in view["sessions"][0]["steps"] if "1.0000" in step["title"])
    assert blocked["kind"] == "block"
    assert blocked["rationale"]
    assert any(rule["id"] == "max_leverage" and rule["status"] == "fail" for rule in blocked["rules"])
    panel = {row["id"]: row for row in view["sessions"][0]["guardrails"]}
    assert panel["max_leverage"]["fired"] >= 1
    assert panel["max_order_notional"]["closest"] != "No pass recorded"
    assert "USDT" in panel["max_order_notional"]["limit"]


def test_aggressive_view_shows_drawdown_block(config):
    view = build_view(_events(config, "aggressive"))
    assert view["summary"]["proposals_blocked"] == 3
    assert view["summary"]["proposals_escalated"] == 1
    assert view["summary"]["max_drawdown_pct"] > 0.015
    dip = next(step for step in view["steps"] if step["kind"] == "block" and "0.0100" in step["title"])
    assert any(rule["id"] == "max_drawdown" for rule in dip["rules"])
    assert view["guardrails"]
    assert all("limit" in row and "fired" in row and "closest" in row for row in view["guardrails"])


def test_comparison_lists_both_sessions(config):
    html = render_sessions_html([_events(config, "default"), _events(config, "aggressive")])
    assert "example-default" in html
    assert "example-aggressive" in html
    assert html.count('"session_id"') == 2


def test_report_command_writes_html(config, tmp_path: Path):
    del config
    code = main(
        [
            "run",
            "--agent",
            "replay",
            "--out",
            str(tmp_path),
            "--session-id",
            "sess_html",
        ]
    )
    assert code == 0
    report = tmp_path / "sess_html" / "report.html"
    assert report.is_file()
    text = report.read_text()
    assert "report-data" in text
    assert main(["report", str(tmp_path / "sess_html"), "-o", str(tmp_path / "again.html")]) == 0
    assert (tmp_path / "again.html").read_text() == text
