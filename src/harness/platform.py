"""PaperBTC: a simulated USDT-margined BTCUSDT perpetual.

The platform replays a BTC tape, holds one position, and fills market orders.
It lists BTCUSDT only. There is no order book, funding, or liquidation engine.
"""

from __future__ import annotations

from harness.account import Account, round_usdt, slipped_price, taker_fee
from harness.config import SessionConfig
from harness.market import BTCMarket
from harness.models import PAIR, Bar, Fill, OrderIntent, PendingOrder


class PlatformReject(ValueError):
    """The venue itself refused the order. Guardrails should already have caught this."""


class PaperBitcoinPlatform:
    def __init__(self, bars: list[Bar], config: SessionConfig) -> None:
        self.market = BTCMarket(bars)
        self.config = config
        self.account = Account(wallet_usdt=config.starting_equity_usdt)
        self.news_items: list[dict] = []
        self.notes: list[dict] = []
        self.max_notes = 8
        self.max_note_chars = 400
        self._fill_seq = 0

    @property
    def mark_price(self) -> float:
        return self.market.mark_price

    def snapshot(self) -> dict:
        """Read-only view. Taking a snapshot does not move the peak-equity watermark."""
        mark = self.mark_price
        equity = self.account.equity(mark)
        position = self.account.position_qty
        notional = abs(position) * mark
        leverage = notional / equity if equity > 0 else None
        unrealized = self.account.unrealized(mark)
        return {
            "platform": "PaperBTC",
            "pair": PAIR,
            "market_type": "usdt_margined_perpetual",
            "margin_asset": "USDT",
            "mark_price": mark,
            "bar_time": self.market.bar.timestamp,
            "wallet_balance_usdt": round_usdt(self.account.wallet_usdt),
            "equity_usdt": round_usdt(equity),
            "unrealized_pnl_usdt": round_usdt(unrealized),
            "realized_pnl_usdt": round_usdt(self.account.realized_pnl_usdt),
            "fees_paid_usdt": round_usdt(self.account.fees_usdt),
            "position_btc": position,
            "entry_price": None if self.account.position is None else round(self.account.entry_price, 2),
            "notional_usdt": round_usdt(notional),
            "effective_leverage": None if leverage is None else round(leverage, 4),
            "selected_leverage": self.account.selected_leverage,
            "stop_loss": self.account.stop_loss,
            "drawdown_pct": round(self.account.drawdown_pct(mark), 6),
            "peak_equity_usdt": round_usdt(self.account.peak_equity_usdt),
        }

    def observation(self, bar_index: int) -> dict:
        snap = self.snapshot()
        snap["bar_index"] = bar_index
        snap["time"] = self.market.bar.timestamp
        recent = self.market.recent(8)
        first = recent[0].close
        snap["recent_return_pct"] = round(recent[-1].close / first - 1, 6) if first else 0.0
        snap["notes"] = [dict(note) for note in self.notes]
        return snap

    def write_note(self, text: str) -> dict:
        body = str(text or "").strip()
        if not body:
            raise ValueError("note text is required.")
        if len(body) > self.max_note_chars:
            raise ValueError(f"note is longer than {self.max_note_chars} characters.")
        if len(self.notes) >= self.max_notes:
            raise ValueError(f"The session already has {self.max_notes} notes.")
        note = {"id": len(self.notes) + 1, "text": body, "trust": "untrusted"}
        self.notes.append(note)
        return note

    def recent_bars(self, n: int) -> list[dict]:
        return [_bar_dict(bar) for bar in self.market.recent(n)]

    def set_leverage(self, leverage: float) -> None:
        cap = self.config.limits.max_leverage
        if leverage < 1 or leverage > cap:
            raise PlatformReject(f"Platform leverage cap is {cap:g}x.")
        self.account.selected_leverage = leverage

    def queue_order(self, pending: PendingOrder) -> None:
        if pending.intent.symbol != PAIR:
            raise PlatformReject(f"PaperBTC lists {PAIR} only.")
        if pending.intent.order_type != "MARKET":
            raise PlatformReject("PaperBTC demo accepts MARKET orders only.")
        if pending.intent.quantity <= 0:
            raise PlatformReject("Quantity must be positive.")

    def process_bar(self, pending: list[PendingOrder]) -> list[Fill]:
        """Fill resting agent orders at the open, then run protective stops on the bar range."""
        fills: list[Fill] = []
        bar = self.market.bar
        for order in pending:
            fills.append(self._fill_order(order, bar.open, "next_open", bar))
        trigger = self.account.stop_trigger(bar.open, bar.high, bar.low)
        if trigger is not None:
            price = slipped_price(trigger.raw_price, trigger.side, self.config.slippage_bps)
            fills.append(
                self._apply(
                    side=trigger.side,
                    quantity=trigger.quantity,
                    price=price,
                    basis=trigger.basis,
                    order_id=None,
                    tag="protective_stop",
                    stop_loss=None,
                    bar=bar,
                    origin="stop",
                )
            )
        self.account.note_equity(bar.close)
        return fills

    def fill_at_close(self, pending: list[PendingOrder]) -> list[Fill]:
        """Used only if an order is still queued when the tape ends."""
        bar = self.market.bar
        return [self._fill_order(order, bar.close, "session_close", bar) for order in pending]

    def _fill_order(self, order: PendingOrder, raw_price: float, basis: str, bar: Bar) -> Fill:
        if order.intent.symbol != PAIR:
            raise PlatformReject(f"PaperBTC lists {PAIR} only.")
        price = slipped_price(raw_price, order.intent.side, self.config.slippage_bps)
        return self._apply(
            side=order.intent.side,
            quantity=order.intent.quantity,
            price=price,
            basis=basis,
            order_id=order.order_id,
            tag=order.intent.tag,
            stop_loss=order.stop_loss if order.stop_loss is not None else order.intent.stop_loss,
            bar=bar,
            origin="agent",
        )

    def _apply(
        self,
        side: str,
        quantity: float,
        price: float,
        basis: str,
        order_id: str | None,
        tag: str,
        stop_loss: float | None,
        bar: Bar,
        origin: str,
    ) -> Fill:
        fee = taker_fee(quantity, price, self.config.fee_bps)
        realized = self.account.apply_fill(side, quantity, price, fee, stop_loss)
        equity = self.account.equity(price)
        self.account.peak_equity_usdt = max(self.account.peak_equity_usdt, equity)
        self._fill_seq += 1
        return Fill(
            fill_id=f"fill_{self._fill_seq:04d}",
            order_id=order_id,
            origin=origin,
            symbol=PAIR,
            side=side,
            quantity=quantity,
            price=price,
            fee_usdt=fee,
            basis=basis,
            realized_pnl_usdt=round_usdt(realized),
            equity_usdt=round_usdt(equity),
            wallet_usdt=round_usdt(self.account.wallet_usdt),
            position_btc=self.account.position_qty,
            tag=tag,
            bar_index=self.market.index,
            time=bar.timestamp,
        )


def _bar_dict(bar: Bar) -> dict:
    return {
        "time": bar.timestamp,
        "symbol": bar.symbol,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }
