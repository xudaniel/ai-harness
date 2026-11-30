"""Rough list-price estimates. These are not an invoice."""

from __future__ import annotations

# USD per 1,000,000 tokens: (input, output). Approximate public list prices.
_RATES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "claude-sonnet-4-5": (3.00, 15.00),
}
_DEFAULT_RATE = (0.15, 0.60)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    rate = _RATES.get(model, _DEFAULT_RATE)
    return (input_tokens * rate[0] + output_tokens * rate[1]) / 1_000_000


def priced_model(model: str) -> bool:
    return model in _RATES
