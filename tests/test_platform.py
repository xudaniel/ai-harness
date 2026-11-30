from __future__ import annotations

from pathlib import Path

import pytest

from harness.account import (
    Account,
    combine_stop,
    is_risk_reducing,
    project_fill,
    slipped_price,
)
from harness.config import config_from_mapping
from harness.market import BTCMarket, MarketDataError, load_bars
from harness.models import PAIR, Bar, OrderIntent, PendingOrder
from harness.platform import PaperBitcoinPlatform, PlatformReject

ROOT = Path(__file__).resolve().parents[1]


def test_sample_tape_is_btcusdt_and_offline():
    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")
    assert len(bars) == 120
    assert {bar.symbol for bar in bars} == {PAIR}
    assert bars[0].timestamp == "2026-11-01T00:00:00Z"
    assert bars[0].close == pytest.approx(94_999.78, abs=0.01)


def test_loader_rejects_a_bar_that_does_not_contain_its_range(tmp_path: Path):
    path = tmp_path / "bad.csv"
    path.write_text(
        "timestamp,symbol,open,high,low,close,volume\n"
        "2026-11-01T00:00:00Z,BTCUSDT,100,90,80,100,1\n"
        "2026-11-01T01:00:00Z,BTCUSDT,100,110,90,105,1\n"
    )
    with pytest.raises(MarketDataError):
        load_bars(path)


def test_recent_bars_do_not_include_the_future():
    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")
    market = BTCMarket(bars)
    market.index = 1
    recent = market.recent(10)
    assert [bar.timestamp for bar in recent] == [bars[0].timestamp, bars[1].timestamp]


def test_projection_open_add_reduce_and_flip():
    opened = project_fill(0, 0, "BUY", 0.1, 100)
    assert opened.new_qty == pytest.approx(0.1)
    assert opened.realized == 0
    added = project_fill(0.1, 100, "BUY", 0.1, 120)
    assert added.new_qty == pytest.approx(0.2)
    assert added.new_entry == pytest.approx(110)
    reduced = project_fill(0.1, 100, "SELL", 0.04, 110)
    assert reduced.new_qty == pytest.approx(0.06)
    assert reduced.realized == pytest.approx(0.4)
    flipped = project_fill(1, 100, "SELL", 1.5, 90)
    assert flipped.new_qty == pytest.approx(-0.5)
    assert flipped.new_entry == pytest.approx(90)
    assert flipped.realized == pytest.approx(-10)


def test_risk_reducing_does_not_treat_a_smaller_flip_as_a_cut():
    assert is_risk_reducing(0.05, "SELL", 0.02) is True
    assert is_risk_reducing(0.05, "SELL", 0.05) is True
    assert is_risk_reducing(0.05, "SELL", 0.08) is False
    assert is_risk_reducing(0, "BUY", 0.01) is False
    assert is_risk_reducing(-0.2, "BUY", 0.05) is True


def test_stop_can_tighten_and_cannot_widen():
    assert combine_stop(90, 95, 1) == 95
    assert combine_stop(95, 90, 1) == 95
    assert combine_stop(110, 105, -1) == 105
    assert combine_stop(105, 110, -1) == 105
    assert combine_stop(95, None, 1) == 95
    assert combine_stop(95, 100, 0) is None


def test_wallet_pnl_identity_on_a_long():
    account = Account(10_000)
    account.apply_fill("BUY", 0.1, 100, fee_usdt=0, stop_loss=95)
    assert account.wallet_usdt == 10_000
    assert account.equity(110) == pytest.approx(10_001)
    account.apply_fill("SELL", 0.04, 110, fee_usdt=0, stop_loss=None)
    assert account.realized_pnl_usdt == pytest.approx(0.4)
    assert account.position_qty == pytest.approx(0.06)
    assert account.entry_price == pytest.approx(100)
    assert account.stop_loss == 95
    assert account.equity(110) == pytest.approx(10_000.4 + 0.6)


def test_long_stop_and_gap_through_stop():
    account = Account(10_000)
    account.apply_fill("BUY", 1, 100, fee_usdt=0, stop_loss=95)
    resting = account.stop_trigger(100, 101, 94)
    assert resting is not None
    assert resting.basis == "stop"
    assert resting.raw_price == 95
    assert resting.side == "SELL"
    gapped = account.stop_trigger(90, 91, 88)
    assert gapped is not None
    assert gapped.basis == "gap_open"
    assert gapped.raw_price == 90


def test_short_unrealized_pnl_and_stop():
    account = Account(10_000)
    account.apply_fill("SELL", 0.2, 100, fee_usdt=0, stop_loss=105)
    assert account.position_qty == pytest.approx(-0.2)
    assert account.unrealized(90) == pytest.approx(2)
    trigger = account.stop_trigger(100, 106, 99)
    assert trigger is not None
    assert trigger.side == "BUY"
    assert trigger.basis == "stop"
    gapped = account.stop_trigger(110, 112, 108)
    assert gapped is not None
    assert gapped.basis == "gap_open"
    assert gapped.raw_price == 110


def test_platform_fills_at_the_next_open_and_rejects_other_pairs(config):
    bars = load_bars(ROOT / "data" / "btcusdt_sample.csv")
    platform = PaperBitcoinPlatform(bars[:4], config)
    platform.market.index = 1
    pending = PendingOrder(
        order_id="ord_0001",
        intent=OrderIntent("BTCUSDT", "BUY", 0.05, "MARKET", 90_000, False, "", "entry"),
        stop_loss=90_000,
    )
    fills = platform.process_bar([pending])
    assert fills[0].basis == "next_open"
    assert fills[0].price == slipped_price(bars[1].open, "BUY", config.slippage_bps)
    assert fills[0].position_btc == pytest.approx(0.05)
    assert platform.account.wallet_usdt < config.starting_equity_usdt  # fee only, perp margin
    with pytest.raises(PlatformReject):
        platform.queue_order(
            PendingOrder("ord_x", OrderIntent("ETHUSDT", "BUY", 1, "MARKET", 1, False, "", ""), None)
        )
    with pytest.raises(PlatformReject):
        platform.set_leverage(20)


def test_zero_fee_fill_keeps_wallet_until_pnl_is_realized():
    raw = {
        "platform": {
            "starting_equity_usdt": 10_000,
            "fee_bps": 0,
            "slippage_bps": 0,
            "max_tool_calls_per_bar": 4,
        },
        "limits": {
            "max_order_notional_usdt": 100_000,
            "max_position_notional_usdt": 100_000,
            "max_leverage": 5,
            "max_loss_per_trade_usdt": 10_000,
            "max_drawdown_pct": 0.5,
            "allowed_symbols": ["BTCUSDT"],
            "require_stop_loss": False,
        },
        "rules": {},
        "approval": {"mode": "simulate_deny"},
    }
    cfg = config_from_mapping(raw)
    bars = [
        Bar("2026-11-01T00:00:00Z", "BTCUSDT", 100, 101, 99, 100, 1),
        Bar("2026-11-01T01:00:00Z", "BTCUSDT", 100, 110, 99, 110, 1),
    ]
    platform = PaperBitcoinPlatform(bars, cfg)
    platform.market.index = 1
    platform.process_bar(
        [PendingOrder("ord_0001", OrderIntent("BTCUSDT", "BUY", 1, "MARKET", 90, False, "", ""), 90)]
    )
    assert platform.account.wallet_usdt == 10_000
    assert platform.account.equity(110) == pytest.approx(10_010)
