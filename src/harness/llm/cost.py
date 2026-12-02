"""Rough list-price estimates. These are not an invoice.

Claude 5.5 rates below are placeholders, labelled as such. Override them with
HARNESS_LLM_PRICE_INPUT_PER_MILLION and HARNESS_LLM_PRICE_OUTPUT_PER_MILLION
(USD per 1,000,000 tokens). When both are set they replace the table.
"""

from __future__ import annotations

import os

# USD per 1,000,000 tokens: (input, output).
_RATES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    # Placeholders, not vendor prices.
    "claude-haiku-5-5": (1.00, 5.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (15.00, 75.00),
}
_DEFAULT_RATE = (0.15, 0.60)
_PLACEHOLDER_MODELS = frozenset({"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"})


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    rate = _rate_for(model)
    return (input_tokens * rate[0] + output_tokens * rate[1]) / 1_000_000


def _rate_for(model: str) -> tuple[float, float]:
    raw_in = os.environ.get("HARNESS_LLM_PRICE_INPUT_PER_MILLION")
    raw_out = os.environ.get("HARNESS_LLM_PRICE_OUTPUT_PER_MILLION")
    if raw_in not in (None, "") and raw_out not in (None, ""):
        return (float(raw_in), float(raw_out))
    return _RATES.get(model, _DEFAULT_RATE)


def uses_placeholder_price(model: str) -> bool:
    if os.environ.get("HARNESS_LLM_PRICE_INPUT_PER_MILLION") and os.environ.get(
        "HARNESS_LLM_PRICE_OUTPUT_PER_MILLION"
    ):
        return False
    return model in _PLACEHOLDER_MODELS


def priced_model(model: str) -> bool:
    return model in _RATES


def price_basis(model: str) -> str:
    """Where a cost figure comes from: override, placeholder, list, or unknown.

    An unknown model is priced at the default rate. The benchmark labels that
    figure instead of passing it off as the model's price.
    """
    if os.environ.get("HARNESS_LLM_PRICE_INPUT_PER_MILLION") and os.environ.get(
        "HARNESS_LLM_PRICE_OUTPUT_PER_MILLION"
    ):
        return "override"
    if model in _PLACEHOLDER_MODELS:
        return "placeholder"
    if model in _RATES:
        return "list"
    return "unknown"
