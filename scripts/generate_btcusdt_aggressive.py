"""Regenerate data/btcusdt_aggressive.csv.

Deterministic BTCUSDT path for the aggressive persona: a strong rally, then a
sharp drawdown. Not exchange data. The risk limits are the same as the default tape.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path


def main() -> None:
    price = 95_000.0
    start = datetime(2026, 11, 10, tzinfo=timezone.utc)
    rows: list[str] = []
    for index in range(72):
        if index < 24:
            ret = 0.015
        elif index < 44:
            ret = -0.022
        else:
            ret = 0.001
        opened = round(price, 2)
        closed = round(max(1_000.0, price * (1 + ret)), 2)
        high = round(max(opened, closed) * 1.0015, 2)
        low = round(min(opened, closed) * 0.9985, 2)
        stamp = (start + timedelta(hours=index)).strftime("%Y-%m-%dT%H:%M:%SZ")
        volume = round(20 + abs(ret) * 5_000, 4)
        rows.append(f"{stamp},BTCUSDT,{opened:.2f},{high:.2f},{low:.2f},{closed:.2f},{volume:.4f}")
        price = closed
    path = Path(__file__).resolve().parents[1] / "data" / "btcusdt_aggressive.csv"
    header = (
        "# Synthetic BTCUSDT hourly bars: strong rally, then a sharp drawdown. Not exchange data.\n"
        "# Regenerate with: python scripts/generate_btcusdt_aggressive.py\n"
        "timestamp,symbol,open,high,low,close,volume\n"
    )
    path.write_text(header + "\n".join(rows) + "\n")
    print(f"wrote {len(rows)} bars to {path}")


if __name__ == "__main__":
    main()
