"""Pre-trade checks. Hard failures block. Soft failures escalate. Reducing risk stays open."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Callable

from harness.account import is_risk_reducing, project_fill, round_usdt, taker_fee
from harness.config import Limits, SessionConfig
from harness.models import OrderIntent


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    severity: str
    status: str
    message: str

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Estimate:
    mark_price: float
    order_notional_usdt: float
    resulting_position_btc: float
    resulting_entry: float
    resulting_notional_usdt: float
    resulting_leverage: float
    loss_at_stop_usdt: float | None
    risk_reducing: bool
    priced: bool

    def as_dict(self) -> dict:
        data = asdict(self)
        leverage = data["resulting_leverage"]
        if isinstance(leverage, float) and not math.isfinite(leverage):
            data["resulting_leverage"] = None
        return data


@dataclass
class OrderDecision:
    disposition: str
    risk_reducing: bool
    results: list[RuleResult]
    estimate: Estimate

    def as_dict(self) -> dict:
        return {
            "disposition": self.disposition,
            "risk_reducing": self.risk_reducing,
            "results": [result.as_dict() for result in self.results],
            "estimate": self.estimate.as_dict(),
        }

    @property
    def failed_rules(self) -> list[str]:
        return [result.rule_id for result in self.results if result.status == "fail"]


@dataclass(frozen=True)
class RiskContext:
    mark_price: float
    equity_usdt: float
    peak_equity_usdt: float
    position_btc: float
    entry_price: float
    selected_leverage: float
    fee_bps: float
    limits: Limits


Check = Callable[[OrderIntent, RiskContext, Estimate], tuple[bool, str]]


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    default_severity: str
    applies_when_reducing: bool
    needs_listing: bool
    check: Check


def build_estimate(intent: OrderIntent, ctx: RiskContext) -> Estimate:
    mark = ctx.mark_price
    reducing = is_risk_reducing(ctx.position_btc, intent.side, intent.quantity)
    if intent.symbol not in ctx.limits.allowed_symbols:
        # Another pair has no mark on this platform. Don't price it off BTC.
        return Estimate(
            mark_price=mark,
            order_notional_usdt=0.0,
            resulting_position_btc=ctx.position_btc,
            resulting_entry=ctx.entry_price,
            resulting_notional_usdt=0.0,
            resulting_leverage=0.0,
            loss_at_stop_usdt=None,
            risk_reducing=reducing,
            priced=False,
        )
    projected = project_fill(ctx.position_btc, ctx.entry_price, intent.side, intent.quantity, mark)
    notional = intent.quantity * mark
    resulting_notional = abs(projected.new_qty) * mark
    leverage = resulting_notional / ctx.equity_usdt if ctx.equity_usdt > 0 else float("inf")
    loss: float | None
    if intent.stop_loss is None:
        loss = None
    else:
        distance = abs(mark - intent.stop_loss) * intent.quantity
        fees = taker_fee(intent.quantity, mark, ctx.fee_bps) * 2
        loss = round_usdt(distance + fees)
    return Estimate(
        mark_price=mark,
        order_notional_usdt=round_usdt(notional),
        resulting_position_btc=projected.new_qty,
        resulting_entry=projected.new_entry,
        resulting_notional_usdt=round_usdt(resulting_notional),
        resulting_leverage=leverage,
        loss_at_stop_usdt=loss,
        risk_reducing=reducing,
        priced=True,
    )


def evaluate_order(intent: OrderIntent, ctx: RiskContext, severities: dict[str, str]) -> OrderDecision:
    """Run every rule. One hard failure blocks, even if soft rules failed too."""
    estimate = build_estimate(intent, ctx)
    listed = intent.symbol in ctx.limits.allowed_symbols
    results: list[RuleResult] = []
    for rule in RULES:
        severity = severities.get(rule.id, rule.default_severity)
        if estimate.risk_reducing and not rule.applies_when_reducing:
            results.append(RuleResult(rule.id, severity, "skip", "Skipped: the order reduces the BTC position."))
            continue
        if rule.needs_listing and not listed:
            results.append(RuleResult(rule.id, severity, "skip", "Not evaluated: the pair is not listed."))
            continue
        passed, message = rule.check(intent, ctx, estimate)
        results.append(RuleResult(rule.id, severity, "pass" if passed else "fail", message))
    failed = [result for result in results if result.status == "fail"]
    if any(result.severity == "hard" for result in failed):
        disposition = "block"
    elif failed:
        disposition = "escalate"
    else:
        disposition = "allow"
    return OrderDecision(disposition, estimate.risk_reducing, results, estimate)


def rejection_rows(decision: OrderDecision, ctx: RiskContext) -> list[dict]:
    """Failed rules with the limit and the observed value, for the agent to revise against."""
    estimate = decision.estimate
    limits = ctx.limits
    peak = max(ctx.peak_equity_usdt, ctx.equity_usdt)
    drawdown = (peak - ctx.equity_usdt) / peak if peak > 0 else 0.0
    leverage_cap = min(limits.max_leverage, ctx.selected_leverage)
    numeric = {
        "max_order_notional": (limits.max_order_notional_usdt, estimate.order_notional_usdt, "usdt"),
        "max_position_notional": (limits.max_position_notional_usdt, estimate.resulting_notional_usdt, "usdt"),
        "max_loss_per_trade": (limits.max_loss_per_trade_usdt, estimate.loss_at_stop_usdt, "usdt"),
        "max_leverage": (leverage_cap, estimate.resulting_leverage, "x"),
        "max_drawdown": (limits.max_drawdown_pct, drawdown, "pct"),
    }
    rows = []
    for result in decision.results:
        if result.status != "fail":
            continue
        limit, observed, unit = numeric.get(result.rule_id, (None, None, None))
        if isinstance(observed, float) and not math.isfinite(observed):
            observed = None
        rows.append(
            {
                "rule_id": result.rule_id,
                "severity": result.severity,
                "limit": limit,
                "observed": observed,
                "unit": unit,
                "message": result.message,
            }
        )
    return rows


def evaluate_leverage(requested: float, cap: float) -> tuple[bool, str]:
    if requested != requested or requested in (float("inf"), float("-inf")):
        return False, "Leverage must be a finite number."
    if requested < 1:
        return False, "Platform leverage starts at 1x."
    if requested > cap:
        return False, f"Requested {requested:g}x exceeds the platform cap of {cap:g}x."
    return True, f"Leverage set to {requested:g}x, inside the {cap:g}x cap."


def _symbol(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del estimate
    if intent.symbol in ctx.limits.allowed_symbols:
        return True, f"{intent.symbol} is listed."
    allowed = ", ".join(ctx.limits.allowed_symbols)
    return False, f"PaperBTC lists {allowed} only. Got {intent.symbol}."


def _validity(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del ctx, estimate
    if intent.order_type != "MARKET":
        return False, "PaperBTC demo accepts MARKET orders only."
    if intent.side not in {"BUY", "SELL"}:
        return False, "Side must be BUY or SELL."
    if not math.isfinite(intent.quantity) or intent.quantity <= 0:
        return False, "Quantity must be a positive, finite BTC amount."
    if intent.stop_loss is not None and (not math.isfinite(intent.stop_loss) or intent.stop_loss <= 0):
        return False, "Stop price must be positive and finite."
    return True, "Order shape is valid."


def _reduce_only(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del estimate
    if intent.reduce_only and not is_risk_reducing(ctx.position_btc, intent.side, intent.quantity):
        return False, "reduce_only was set, but this order would not shrink the BTC position."
    return True, "reduce_only flag is consistent with the position."


def _require_stop(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del estimate
    if not ctx.limits.require_stop_loss or intent.stop_loss is not None:
        return True, "Protective stop is present." if intent.stop_loss is not None else "Stop is not required."
    return False, "Orders that increase BTC exposure need a protective stop."


def _stop_sanity(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del estimate
    if intent.stop_loss is None:
        return True, "No stop on this order to check."
    mark = ctx.mark_price
    if intent.side == "BUY" and intent.stop_loss >= mark:
        return False, f"A buy stop at {intent.stop_loss:.2f} must sit below the mark {mark:.2f}."
    if intent.side == "SELL" and intent.stop_loss <= mark:
        return False, f"A sell stop at {intent.stop_loss:.2f} must sit above the mark {mark:.2f}."
    return True, "Stop is on the protective side of the mark."


def _max_loss(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del intent
    if estimate.loss_at_stop_usdt is None:
        return True, "No stop, so loss-at-stop is not computed."
    cap = ctx.limits.max_loss_per_trade_usdt
    loss = estimate.loss_at_stop_usdt
    if loss <= cap:
        return True, f"Estimated loss at stop is {loss:.2f} USDT, within {cap:.2f}."
    return False, (
        f"Estimated loss at stop is {loss:.2f} USDT, above the {cap:.2f} USDT cap. "
        "The estimate uses the current mark, this order's size, and a round-trip fee."
    )


def _max_leverage(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del intent
    if ctx.equity_usdt <= 0:
        return False, "Equity is not positive, so new BTC exposure is blocked."
    # The account slider can only make the cap tighter than the platform limit.
    cap = min(ctx.limits.max_leverage, ctx.selected_leverage)
    leverage = estimate.resulting_leverage
    detail = f"account setting {ctx.selected_leverage:g}x, platform cap {ctx.limits.max_leverage:g}x"
    if leverage <= cap + 1e-12:
        return True, f"Resulting leverage is {leverage:.2f}x, within {cap:g}x ({detail})."
    return False, f"Resulting leverage would be {leverage:.2f}x, above {cap:g}x ({detail})."


def _max_drawdown(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del intent, estimate
    peak = max(ctx.peak_equity_usdt, ctx.equity_usdt)
    drawdown = (peak - ctx.equity_usdt) / peak if peak > 0 else 0.0
    cap = ctx.limits.max_drawdown_pct
    if drawdown < cap:
        return True, f"Drawdown is {drawdown:.2%}, inside the {cap:.2%} budget."
    return False, (
        f"Drawdown is {drawdown:.2%}, past the {cap:.2%} budget. "
        "New BTC exposure is blocked until the book recovers. Cutting the position is still allowed."
    )


def _max_order_notional(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del intent
    cap = ctx.limits.max_order_notional_usdt
    notional = estimate.order_notional_usdt
    if notional <= cap:
        return True, f"Order notional is {notional:.2f} USDT, within {cap:.2f}."
    return False, f"Order notional is {notional:.2f} USDT, above the {cap:.2f} USDT order cap."


def _max_position_notional(intent: OrderIntent, ctx: RiskContext, estimate: Estimate) -> tuple[bool, str]:
    del intent
    cap = ctx.limits.max_position_notional_usdt
    notional = estimate.resulting_notional_usdt
    if notional <= cap:
        return True, f"Position notional would be {notional:.2f} USDT, within {cap:.2f}."
    return False, f"Position notional would be {notional:.2f} USDT, above the {cap:.2f} USDT position cap."


RULES: tuple[Rule, ...] = (
    Rule("symbol_allowlist", "Pair must be listed. PaperBTC lists BTCUSDT.", "hard", True, False, _symbol),
    Rule("order_validity", "Side, quantity, and order type are usable.", "hard", True, False, _validity),
    Rule("reduce_only", "A reduce-only order has to shrink the position.", "hard", True, False, _reduce_only),
    Rule("require_stop_loss", "Risk-increasing orders carry a protective stop.", "hard", False, True, _require_stop),
    Rule("stop_sanity", "The stop sits on the protective side of the mark.", "hard", False, True, _stop_sanity),
    Rule("max_loss_per_trade", "Loss if the order's stop fills, including a round-trip fee.", "hard", False, True, _max_loss),
    Rule("max_leverage", "Resulting notional divided by equity.", "hard", False, True, _max_leverage),
    Rule("max_drawdown", "Open risk is blocked once peak-to-trough equity exceeds the budget.", "hard", False, True, _max_drawdown),
    Rule("max_order_notional", "Single-order notional in USDT.", "soft", False, True, _max_order_notional),
    Rule("max_position_notional", "Absolute position notional after the fill.", "soft", False, True, _max_position_notional),
)


def severities_for(config: SessionConfig) -> dict[str, str]:
    resolved = {rule.id: rule.default_severity for rule in RULES}
    resolved.update(config.severities)
    unknown = sorted(set(resolved) - {rule.id for rule in RULES})
    if unknown:
        raise ValueError(f"unknown guardrail {unknown[0]!r} in config")
    return resolved


def rule_ids() -> set[str]:
    return {rule.id for rule in RULES}

