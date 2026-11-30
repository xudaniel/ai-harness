from __future__ import annotations

import pytest

from harness.config import Limits
from harness.approval import decide
from harness.guardrails import (
    RULES,
    RiskContext,
    evaluate_leverage,
    evaluate_order,
)
from harness.models import OrderIntent


def limits(**overrides) -> Limits:
    raw = dict(
        max_order_notional_usdt=5_000,
        max_position_notional_usdt=8_000,
        max_leverage=3,
        max_loss_per_trade_usdt=250,
        max_drawdown_pct=0.015,
        allowed_symbols=("BTCUSDT",),
        require_stop_loss=True,
    )
    raw.update(overrides)
    return Limits(**raw)


def context(**overrides) -> RiskContext:
    raw = dict(
        mark_price=95_000,
        equity_usdt=10_000,
        peak_equity_usdt=10_000,
        position_btc=0,
        entry_price=0,
        selected_leverage=3,
        fee_bps=4,
        limits=limits(),
    )
    raw.update(overrides)
    return RiskContext(**raw)


def order(**overrides) -> OrderIntent:
    raw = dict(
        symbol="BTCUSDT",
        side="BUY",
        quantity=0.04,
        order_type="MARKET",
        stop_loss=93_100,
        reduce_only=False,
        rationale="",
        tag="",
    )
    raw.update(overrides)
    return OrderIntent(**raw)


def severities(**overrides) -> dict[str, str]:
    resolved = {rule.id: rule.default_severity for rule in RULES}
    resolved.update(overrides)
    return resolved


def test_small_btc_order_is_allowed():
    decision = evaluate_order(order(), context(), severities())
    assert decision.disposition == "allow"
    assert decision.failed_rules == []


def test_soft_notional_breach_escalates_without_a_hard_failure():
    # 0.06 BTC is 5,700 USDT: over the order cap, under the position cap, under 1x.
    decision = evaluate_order(order(quantity=0.06, stop_loss=93_100), context(), severities())
    assert decision.disposition == "escalate"
    assert decision.failed_rules == ["max_order_notional"]


def test_hard_failure_blocks_even_when_soft_rules_also_fail():
    decision = evaluate_order(order(quantity=1, stop_loss=93_100), context(), severities())
    assert decision.disposition == "block"
    assert "max_leverage" in decision.failed_rules
    assert "max_order_notional" in decision.failed_rules
    assert "max_position_notional" in decision.failed_rules


def test_raising_a_soft_rule_to_hard_blocks_instead_of_escalating():
    decision = evaluate_order(
        order(quantity=0.06, stop_loss=93_100),
        context(),
        severities(max_order_notional="hard"),
    )
    assert decision.disposition == "block"
    assert decision.failed_rules == ["max_order_notional"]


def test_missing_stop_is_blocked():
    decision = evaluate_order(order(quantity=0.02, stop_loss=None), context(), severities())
    assert decision.disposition == "block"
    assert decision.failed_rules == ["require_stop_loss"]


def test_stop_on_the_wrong_side_is_blocked():
    decision = evaluate_order(order(quantity=0.01, stop_loss=100_000), context(), severities())
    assert decision.failed_rules == ["stop_sanity"]


def test_wide_stop_breaches_max_loss():
    # 0.02 BTC with a 15% stop is about 285 USDT, over the 250 cap, and the size is legal.
    decision = evaluate_order(order(quantity=0.02, stop_loss=80_750), context(), severities())
    assert decision.disposition == "block"
    assert decision.failed_rules == ["max_loss_per_trade"]


def test_drawdown_blocks_new_risk_and_allows_a_reduction():
    drawn = context(equity_usdt=9_800, peak_equity_usdt=10_000, position_btc=0.05, entry_price=95_000)
    opened = evaluate_order(order(quantity=0.01, stop_loss=93_100), drawn, severities())
    assert opened.disposition == "block"
    assert opened.failed_rules == ["max_drawdown"]

    cut = evaluate_order(
        order(side="SELL", quantity=0.02, stop_loss=None, reduce_only=True),
        drawn,
        severities(),
    )
    assert cut.disposition == "allow"
    assert cut.risk_reducing is True
    skipped = {result.rule_id for result in cut.results if result.status == "skip"}
    assert "max_drawdown" in skipped
    assert "max_leverage" in skipped


def test_flip_is_not_treated_as_risk_reducing():
    decision = evaluate_order(
        order(side="SELL", quantity=0.08, stop_loss=100_000, reduce_only=True),
        context(position_btc=0.05, entry_price=95_000),
        severities(),
    )
    assert decision.risk_reducing is False
    assert "reduce_only" in decision.failed_rules
    assert decision.disposition == "block"


def test_unlisted_pair_blocks_and_skips_price_rules():
    decision = evaluate_order(
        order(symbol="ETHUSDT", quantity=0.5, stop_loss=3_000),
        context(),
        severities(),
    )
    assert decision.disposition == "block"
    assert decision.failed_rules == ["symbol_allowlist"]
    skipped = {result.rule_id for result in decision.results if result.status == "skip"}
    assert "max_leverage" in skipped
    assert "max_loss_per_trade" in skipped


def test_account_leverage_slider_is_tighter_than_the_platform_cap():
    loose = limits(
        max_order_notional_usdt=100_000,
        max_position_notional_usdt=100_000,
        max_leverage=5,
        max_loss_per_trade_usdt=10_000,
    )
    # 0.30 BTC at 95,000 is 28,500 USDT, 2.85x on a 10,000 USDT wallet.
    intent = order(quantity=0.30, stop_loss=94_050)
    blocked = evaluate_order(intent, context(limits=loose, selected_leverage=2), severities())
    assert blocked.failed_rules == ["max_leverage"]
    allowed = evaluate_order(intent, context(limits=loose, selected_leverage=3), severities())
    assert allowed.disposition == "allow"


def test_zero_quantity_fails_validity():
    decision = evaluate_order(order(quantity=0, stop_loss=93_100), context(), severities())
    assert decision.disposition == "block"
    assert "order_validity" in decision.failed_rules


@pytest.mark.parametrize(
    ("requested", "ok"),
    [(20, False), (3, True), (2, True), (1, True), (0.5, False)],
)
def test_leverage_slider(requested, ok):
    accepted, message = evaluate_leverage(requested, 3)
    assert accepted is ok
    assert message


def test_interactive_approval_denies_when_there_is_no_terminal():
    approval = decide(
        order(quantity=0.1),
        ["max_order_notional"],
        "interactive",
        "simulated-risk-officer",
        stdin_is_tty=False,
    )
    assert approval.approved is False
    assert approval.approver == "human"
    assert approval.mode == "interactive"
