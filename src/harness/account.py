"""USDT-margined BTC position accounting.

The wallet is margin, not a spot cash balance. Opening a BTCUSDT position
does not spend the notional; it posts the wallet against unrealized PnL.
Realized PnL and fees settle in USDT.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def round_btc(quantity: float) -> float:
    return round(quantity, 8)


def round_px(price: float) -> float:
    return round(price, 2)


def round_usdt(amount: float) -> float:
    return round(amount, 4)


def taker_fee(quantity: float, price: float, fee_bps: float) -> float:
    return round_usdt(abs(quantity) * price * fee_bps / 10_000)


def slipped_price(price: float, side: str, slippage_bps: float) -> float:
    bump = slippage_bps / 10_000
    if side == "BUY":
        return round_px(price * (1 + bump))
    return round_px(price * (1 - bump))


@dataclass(frozen=True)
class Projection:
    new_qty: float
    new_entry: float
    realized: float
    closed_qty: float


def is_risk_reducing(position_qty: float, side: str, quantity: float) -> bool:
    """True when the order shrinks a BTC position and does not flip onto the other side.

    Flat is reducing. A flip into a smaller short or long is still a new risk, so it
    stays on the full guardrail path.
    """
    if abs(position_qty) < 1e-12 or not math.isfinite(quantity) or quantity <= 0:
        return False
    signed = quantity if side == "BUY" else -quantity
    new_qty = round_btc(position_qty + signed)
    if abs(new_qty) >= abs(position_qty) - 1e-12:
        return False
    if abs(new_qty) < 1e-12:
        return True
    return (new_qty > 0) == (position_qty > 0)


def project_fill(
    position_qty: float,
    entry_price: float,
    side: str,
    quantity: float,
    fill_price: float,
) -> Projection:
    """Pure preview of a fill. Used by both the guardrails and the platform."""
    signed = quantity if side == "BUY" else -quantity
    if abs(position_qty) < 1e-12:
        return Projection(round_btc(signed), fill_price, 0.0, 0.0)
    if position_qty * signed > 0:
        new_qty = round_btc(position_qty + signed)
        new_entry = (abs(position_qty) * entry_price + quantity * fill_price) / abs(new_qty)
        return Projection(new_qty, new_entry, 0.0, 0.0)
    closing = min(abs(position_qty), quantity)
    if position_qty > 0:
        realized = (fill_price - entry_price) * closing
    else:
        realized = (entry_price - fill_price) * closing
    opened = quantity - closing
    if opened > 1e-12:
        return Projection(round_btc(math.copysign(opened, signed)), fill_price, realized, closing)
    remaining = abs(position_qty) - closing
    if remaining > 1e-12:
        return Projection(round_btc(math.copysign(remaining, position_qty)), entry_price, realized, closing)
    return Projection(0.0, 0.0, realized, closing)


def combine_stop(existing: float | None, requested: float | None, resulting_qty: float) -> float | None:
    """A new order may tighten the position stop. It may not move it further away."""
    if abs(resulting_qty) < 1e-12:
        return None
    if requested is None:
        return existing
    if existing is None:
        return requested
    if resulting_qty > 0:
        return max(existing, requested)
    return min(existing, requested)


@dataclass
class Position:
    qty: float
    entry_price: float
    stop_loss: float | None = None


@dataclass
class StopTrigger:
    side: str
    raw_price: float
    basis: str
    quantity: float


@dataclass
class Account:
    wallet_usdt: float
    position: Position | None = None
    realized_pnl_usdt: float = 0.0
    fees_usdt: float = 0.0
    peak_equity_usdt: float = 0.0
    selected_leverage: float = 1.0

    def __post_init__(self) -> None:
        if self.peak_equity_usdt <= 0:
            self.peak_equity_usdt = self.wallet_usdt

    @property
    def position_qty(self) -> float:
        return 0.0 if self.position is None else self.position.qty

    @property
    def entry_price(self) -> float:
        return 0.0 if self.position is None else self.position.entry_price

    @property
    def stop_loss(self) -> float | None:
        return None if self.position is None else self.position.stop_loss

    def unrealized(self, mark: float) -> float:
        if self.position is None or abs(self.position.qty) < 1e-12:
            return 0.0
        if self.position.qty > 0:
            return (mark - self.position.entry_price) * self.position.qty
        return (self.position.entry_price - mark) * abs(self.position.qty)

    def equity(self, mark: float) -> float:
        return self.wallet_usdt + self.unrealized(mark)

    def note_equity(self, mark: float) -> float:
        equity = self.equity(mark)
        self.peak_equity_usdt = max(self.peak_equity_usdt, equity)
        return equity

    def drawdown_pct(self, mark: float) -> float:
        equity = self.equity(mark)
        peak = max(self.peak_equity_usdt, equity)
        if peak <= 0:
            return 0.0
        return (peak - equity) / peak

    def apply_fill(
        self,
        side: str,
        quantity: float,
        price: float,
        fee_usdt: float,
        stop_loss: float | None,
    ) -> float:
        """Apply a fill. Returns realized PnL on the closed quantity (0 when opening)."""
        projection = project_fill(self.position_qty, self.entry_price, side, quantity, price)
        self.wallet_usdt = round_usdt(self.wallet_usdt + projection.realized - fee_usdt)
        self.realized_pnl_usdt = round_usdt(self.realized_pnl_usdt + projection.realized)
        self.fees_usdt = round_usdt(self.fees_usdt + fee_usdt)
        existing_stop = self.stop_loss
        if abs(projection.new_qty) < 1e-12:
            self.position = None
        else:
            self.position = Position(
                qty=projection.new_qty,
                entry_price=projection.new_entry,
                stop_loss=combine_stop(existing_stop, stop_loss, projection.new_qty),
            )
        return projection.realized

    def stop_trigger(self, bar_open: float, bar_high: float, bar_low: float) -> StopTrigger | None:
        pos = self.position
        if pos is None or pos.stop_loss is None or abs(pos.qty) < 1e-12:
            return None
        stop = pos.stop_loss
        if pos.qty > 0 and bar_low <= stop:
            if bar_open <= stop:
                return StopTrigger("SELL", bar_open, "gap_open", abs(pos.qty))
            return StopTrigger("SELL", stop, "stop", abs(pos.qty))
        if pos.qty < 0 and bar_high >= stop:
            if bar_open >= stop:
                return StopTrigger("BUY", bar_open, "gap_open", abs(pos.qty))
            return StopTrigger("BUY", stop, "stop", abs(pos.qty))
        return None
