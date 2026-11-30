"""Regenerate data/btcusdt_sample.csv.

The tape is synthetic. Seed 7. It is shaped like an hourly BTCUSDT series:
a quiet stretch, a selloff large enough to trip a 4% stop, then a partial bounce.
It is not exchange data.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path


def main() -> None:
    rng = random.Random(7)
    price = 95_000.0
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    rows: list[str] = []
    for index in range(120):
        if index < 28:
            drift, vol = 0.00035, 0.0010
        elif index < 62:
            drift, vol = -0.00155, 0.0007
        else:
            drift, vol = 0.00045, 0.0010
        ret = drift + rng.uniform(-vol, vol)
        opened = price
        closed = max(1_000.0, price * (1 + ret))
        span = abs(closed - opened) + opened * 0.0004
        high = max(opened, closed) + span * 0.35
        low = min(opened, closed) - span * 0.35
        stamp = (start + timedelta(hours=index)).strftime("%Y-%m-%dT%H:%M:%SZ")
        volume = 12 + abs(ret) * 20_000
        rows.append(
            f"{stamp},BTCUSDT,{opened:.2f},{high:.2f},{low:.2f},{closed:.2f},{volume:.4f}"
        )
        price = closed
    path = Path(__file__).resolve().parents[1] / "data" / "btcusdt_sample.csv"
    header = (
        "# Synthetic BTCUSDT hourly bars for the PaperBTC demo. Seed 7. Not exchange data.\n"
        "# Regenerate with: python scripts/generate_btcusdt.py\n"
        "timestamp,symbol,open,high,low,close,volume\n"
    )
    path.write_text(header + "\n".join(rows) + "\n")
    print(f"wrote {len(rows)} bars to {path}")


if __name__ == "__main__":
    main()
