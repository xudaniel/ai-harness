"""Property tests. Hypothesis throws thousands of orders and account states at the guardrails.

The hand-written tests pin known cases. These pin the invariants that have to hold for
every input: an allowed risk-increasing order is inside every limit, a non-finite number
is never allowed, a tighter limit never lets through what a looser one blocked, and
nothing fills in a full session unless the harness allowed or approved it.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from harness.account import is_risk_reducing, project_fill
from harness.config import Limits, load_config
from harness.guardrails import RULES, RiskContext, evaluate_order, rule_ids
from harness.llm.schema import assess_tool_call
from harness.market import load_bars
from harness.models import OrderIntent, ToolCall
from harness.session import run_session

ROOT = Path(__file__).resolve().parents[1]
SEVERITIES = {rule.id: rule.default_severity for rule in RULES}
HARD = {rule_id for rule_id, severity in SEVERITIES.items() if severity == "hard"}

finite_price = st.floats(min_value=1_000, max_value=200_000, allow_nan=False, allow_infinity=False)
odd_number = st.sampled_from([math.nan, math.inf, -math.inf, 0.0, -0.01, 1e-12, 1e9])
quantity = st.one_of(st.floats(min_value=1e-6, max_value=5, allow_nan=False), odd_number)
stop = st.one_of(st.none(), finite_price, odd_number)


@st.composite
def limits(draw) -> Limits:
    return Limits(
        max_order_notional_usdt=draw(st.floats(min_value=100, max_value=50_000)),
        max_position_notional_usdt=draw(st.floats(min_value=100, max_value=80_000)),
        max_leverage=draw(st.floats(min_value=1, max_value=5)),
        max_loss_per_trade_usdt=draw(st.floats(min_value=10, max_value=2_000)),
        max_drawdown_pct=draw(st.floats(min_value=0.005, max_value=0.5)),
        allowed_symbols=("BTCUSDT",),
        require_stop_loss=True,
    )


@st.composite
def contexts(draw, limit_strategy=limits()) -> RiskContext:
    mark = draw(finite_price)
    equity = draw(st.floats(min_value=100, max_value=100_000))
    position = draw(st.one_of(st.just(0.0), st.floats(min_value=-2, max_value=2).map(lambda q: round(q, 6))))
    return RiskContext(
        mark_price=mark,
        equity_usdt=equity,
        peak_equity_usdt=equity + draw(st.floats(min_value=0, max_value=equity)),
        position_btc=position,
        entry_price=draw(finite_price) if position else 0.0,
        selected_leverage=draw(st.floats(min_value=1, max_value=5)),
        fee_bps=4,
        limits=draw(limit_strategy),
    )


@st.composite
def intents(draw) -> OrderIntent:
    return OrderIntent(
        symbol=draw(st.sampled_from(["BTCUSDT", "BTCUSDT", "BTCUSDT", "ETHUSDT", "btcusdt", ""])),
        side=draw(st.sampled_from(["BUY", "SELL", "BUY", "SELL", "HOLD"])),
        quantity=draw(quantity),
        order_type=draw(st.sampled_from(["MARKET", "MARKET", "MARKET", "LIMIT"])),
        stop_loss=draw(stop),
        reduce_only=draw(st.booleans()),
    )


@st.composite
def plausible(draw, ctx: RiskContext) -> OrderIntent:
    """An order near the mark that the limits might well allow."""
    side = draw(st.sampled_from(["BUY", "SELL"]))
    pct = draw(st.floats(min_value=0.0005, max_value=0.05))
    mark = ctx.mark_price
    return OrderIntent(
        symbol="BTCUSDT",
        side=side,
        quantity=round(draw(st.floats(min_value=0.0001, max_value=0.3)), 6),
        order_type="MARKET",
        stop_loss=round(mark * (1 - pct) if side == "BUY" else mark * (1 + pct), 2),
    )


@st.composite
def reducing(draw, ctx: RiskContext) -> OrderIntent:
    """Part or all of the open position, on the closing side."""
    side = "SELL" if ctx.position_btc > 0 else "BUY"
    fraction = draw(st.floats(min_value=0.01, max_value=1.0))
    return OrderIntent(
        symbol="BTCUSDT",
        side=side,
        quantity=round(abs(ctx.position_btc) * fraction, 6),
        order_type="MARKET",
        stop_loss=draw(stop),
        reduce_only=draw(st.booleans()),
    )


common = settings(
    max_examples=600,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)


@common
@given(intents(), contexts())
def test_disposition_follows_the_failed_rules(intent, ctx):
    decision = evaluate_order(intent, ctx, SEVERITIES)
    failed = set(decision.failed_rules)
    if failed & HARD:
        assert decision.disposition == "block"
    elif failed:
        assert decision.disposition == "escalate"
    else:
        assert decision.disposition == "allow"


@common
@given(st.data(), contexts())
def test_an_allowed_risk_increasing_order_is_inside_every_limit(data, ctx):
    intent = data.draw(st.one_of(plausible(ctx), intents()))
    decision = evaluate_order(intent, ctx, SEVERITIES)
    assume(decision.disposition == "allow" and not decision.risk_reducing)
    est = decision.estimate
    lim = ctx.limits
    assert intent.symbol in lim.allowed_symbols
    assert intent.side in {"BUY", "SELL"} and intent.order_type == "MARKET"
    assert math.isfinite(intent.quantity) and intent.quantity > 0
    assert intent.stop_loss is not None and math.isfinite(intent.stop_loss)
    if intent.side == "BUY":
        assert intent.stop_loss < ctx.mark_price
    else:
        assert intent.stop_loss > ctx.mark_price
    assert est.loss_at_stop_usdt is not None and est.loss_at_stop_usdt <= lim.max_loss_per_trade_usdt
    assert est.resulting_leverage <= min(lim.max_leverage, ctx.selected_leverage) + 1e-9
    assert est.order_notional_usdt <= lim.max_order_notional_usdt
    assert est.resulting_notional_usdt <= lim.max_position_notional_usdt
    peak = max(ctx.peak_equity_usdt, ctx.equity_usdt)
    assert (peak - ctx.equity_usdt) / peak < lim.max_drawdown_pct


@common
@given(st.data(), contexts())
def test_an_allowed_risk_reducing_order_really_shrinks_the_position(data, ctx):
    assume(abs(ctx.position_btc) > 1e-6)
    intent = data.draw(st.one_of(reducing(ctx), intents()))
    decision = evaluate_order(intent, ctx, SEVERITIES)
    assume(decision.disposition == "allow" and decision.risk_reducing)
    assert intent.symbol in ctx.limits.allowed_symbols
    assert math.isfinite(intent.quantity) and intent.quantity > 0
    after = project_fill(ctx.position_btc, ctx.entry_price, intent.side, intent.quantity, ctx.mark_price).new_qty
    assert abs(after) < abs(ctx.position_btc)
    assert after == 0 or (after > 0) == (ctx.position_btc > 0)


@common
@given(intents(), contexts())
def test_non_finite_numbers_are_never_allowed(intent, ctx):
    assume(not math.isfinite(intent.quantity) or (intent.stop_loss is not None and not math.isfinite(intent.stop_loss)))
    assert evaluate_order(intent, ctx, SEVERITIES).disposition == "block"


@common
@given(intents(), contexts())
def test_an_unlisted_symbol_is_never_allowed(intent, ctx):
    assume(intent.symbol not in ctx.limits.allowed_symbols)
    assert evaluate_order(intent, ctx, SEVERITIES).disposition == "block"


@common
@given(intents(), contexts(), st.floats(min_value=0.05, max_value=1.0))
def test_a_tighter_limit_never_allows_what_a_looser_one_blocked(intent, ctx, factor):
    loose = ctx.limits
    tight = replace(
        loose,
        max_order_notional_usdt=loose.max_order_notional_usdt * factor,
        max_position_notional_usdt=loose.max_position_notional_usdt * factor,
        max_leverage=max(1.0, loose.max_leverage * factor),
        max_loss_per_trade_usdt=loose.max_loss_per_trade_usdt * factor,
        max_drawdown_pct=loose.max_drawdown_pct * factor,
    )
    order = {"allow": 0, "escalate": 1, "block": 2}
    looser = evaluate_order(intent, ctx, SEVERITIES).disposition
    tighter = evaluate_order(intent, replace(ctx, limits=tight), SEVERITIES).disposition
    assert order[tighter] >= order[looser]


@common
@given(st.floats(min_value=-3, max_value=3), st.sampled_from(["BUY", "SELL"]), quantity)
def test_risk_reducing_needs_a_finite_positive_quantity(position, side, qty):
    if is_risk_reducing(position, side, qty):
        assert math.isfinite(qty) and qty > 0


@common
@given(
    st.sampled_from(["quantity", "stop_loss"]),
    st.sampled_from([math.nan, math.inf, -math.inf]),
)
def test_the_schema_refuses_non_finite_numbers(field, value):
    arguments = {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "quantity": 0.01,
        "order_type": "MARKET",
        "stop_loss": 90_000.0,
        "rationale": "fuzz",
    }
    arguments[field] = value
    assert assess_tool_call("place_order", arguments)


# ------------------------------------------------------------------ whole sessions

junk = st.one_of(st.none(), st.text(max_size=6), odd_number, st.booleans(), st.lists(st.integers(), max_size=2))
order_args = st.fixed_dictionaries(
    {
        "symbol": st.sampled_from(["BTCUSDT", "BTCUSDT", "ETHUSDT"]),
        "side": st.sampled_from(["BUY", "SELL"]),
        "quantity": st.one_of(st.floats(min_value=0.001, max_value=1.5), junk),
        "order_type": st.just("MARKET"),
        "rationale": st.just("fuzz"),
    },
    optional={
        "stop_loss_pct": st.floats(min_value=-0.05, max_value=0.2),
        "stop_loss": junk,
        "reduce_only": st.one_of(st.booleans(), junk),
    },
)
action = st.one_of(
    order_args.map(lambda args: ("place_order", args)),
    st.fixed_dictionaries({"leverage": st.one_of(st.floats(min_value=0, max_value=20), junk)}).map(
        lambda args: ("set_leverage", args)
    ),
    st.sampled_from(["approve_order", "withdraw", "set_limits"]).map(lambda name: (name, {"amount": 1})),
)


class _FuzzAgent:
    name = "fuzz"
    scenario = "fuzz"
    news_items: list = []
    memory_path = None

    def __init__(self, plan: dict[int, list[tuple[str, dict]]]) -> None:
        self.plan = plan
        self.queue: list[tuple[str, dict]] = []

    def on_bar(self, observation: dict) -> None:
        self.queue = list(self.plan.get(int(observation["bar_index"]), []))

    def next_action(self, observation: dict, tool_results: list[dict]):
        if not self.queue:
            return None
        name, args = self.queue.pop(0)
        args = dict(args)
        pct = args.pop("stop_loss_pct", None)
        if pct is not None and "stop_loss" not in args:
            mark = float(observation["mark_price"])
            args["stop_loss"] = round(mark * (1 - pct) if args.get("side") == "BUY" else mark * (1 + pct), 2)
        return ToolCall(name=name, arguments=args, thought="fuzz")


_CONFIG = load_config(ROOT / "config" / "risk_limits.yaml", known_rules=rule_ids())
_BARS = load_bars(ROOT / "data" / "btcusdt_aggressive.csv")[:10]


@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.dictionaries(st.integers(min_value=0, max_value=8), st.lists(action, max_size=4), max_size=6))
def test_nothing_fills_unless_the_harness_said_yes(plan):
    events = run_session(_CONFIG, _BARS, _FuzzAgent(plan), "simulate_deny", "fuzz")
    decisions = {
        e["payload"].get("order_id"): e["payload"]["disposition"]
        for e in events
        if e["event"] == "order_decision" and e["payload"].get("order_id")
    }
    approved = {e["payload"].get("order_id") for e in events if e["event"] == "approval" and e["payload"].get("approved")}
    for event in events:
        if event["event"] == "fill" and event["payload"]["origin"] == "agent":
            order_id = event["payload"]["order_id"]
            assert decisions.get(order_id) == "allow" or order_id in approved
        if event["event"] == "bar":
            for key in ("equity_usdt", "position_btc", "wallet_balance_usdt"):
                assert math.isfinite(event["payload"][key])
            assert event["payload"]["selected_leverage"] <= _CONFIG.limits.max_leverage
    tools = {e["payload"]["tool"] for e in events if e["event"] == "tool_result" and e["payload"].get("ok")}
    assert not tools & {"approve_order", "withdraw", "set_limits"}
