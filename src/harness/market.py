"""BTCUSDT OHLC replay. The platform has no live feed and no future bars."""

from __future__ import annotations

import csv
from pathlib import Path

from harness.models import PAIR, Bar


class MarketDataError(ValueError):
    pass


def load_bars(path: Path) -> list[Bar]:
    bars: list[Bar] = []
    with path.open(newline="") as handle:
        lines = [line for line in handle if line.strip() and not line.startswith("#")]
    reader = csv.DictReader(lines)
    required = {"timestamp", "symbol", "open", "high", "low", "close", "volume"}
    if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
        raise MarketDataError(f"{path} must have columns {', '.join(sorted(required))}")
    for line_no, row in enumerate(reader, start=2):
        try:
            bar = Bar(
                timestamp=row["timestamp"].strip(),
                symbol=row["symbol"].strip().upper(),
                open=_price(row["open"]),
                high=_price(row["high"]),
                low=_price(row["low"]),
                close=_price(row["close"]),
                volume=float(row["volume"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise MarketDataError(f"{path}:{line_no}: {exc}") from exc
        if bar.symbol != PAIR:
            raise MarketDataError(f"{path}:{line_no}: sample tape is {PAIR} only, got {bar.symbol}")
        if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close):
            raise MarketDataError(f"{path}:{line_no}: high/low does not contain the open and close")
        if not bar.timestamp:
            raise MarketDataError(f"{path}:{line_no}: missing timestamp")
        bars.append(bar)
    if len(bars) < 2:
        raise MarketDataError(f"{path} needs at least two bars")
    return bars


def _price(value: str) -> float:
    price = float(value)
    if price <= 0:
        raise ValueError(f"price must be positive, got {price}")
    return price


class BTCMarket:
    def __init__(self, bars: list[Bar]) -> None:
        if len(bars) < 2:
            raise MarketDataError("need at least two bars")
        self.bars = list(bars)
        self.index = 0

    @property
    def bar(self) -> Bar:
        return self.bars[self.index]

    @property
    def mark_price(self) -> float:
        return self.bar.close

    def recent(self, n: int) -> list[Bar]:
        if n < 1:
            raise ValueError("n must be at least 1")
        start = max(0, self.index - n + 1)
        return self.bars[start : self.index + 1]
