"""Risk limits for the paper BTCUSDT platform. Severities live in config, not in code."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

APPROVAL_MODES = ("simulate_deny", "simulate_approve", "interactive")
SEVERITIES = ("hard", "soft")


@dataclass(frozen=True)
class Limits:
    max_order_notional_usdt: float
    max_position_notional_usdt: float
    max_leverage: float
    max_loss_per_trade_usdt: float
    max_drawdown_pct: float
    allowed_symbols: tuple[str, ...]
    require_stop_loss: bool

    def as_dict(self) -> dict:
        return {
            "max_order_notional_usdt": self.max_order_notional_usdt,
            "max_position_notional_usdt": self.max_position_notional_usdt,
            "max_leverage": self.max_leverage,
            "max_loss_per_trade_usdt": self.max_loss_per_trade_usdt,
            "max_drawdown_pct": self.max_drawdown_pct,
            "allowed_symbols": list(self.allowed_symbols),
            "require_stop_loss": self.require_stop_loss,
        }


@dataclass(frozen=True)
class SessionConfig:
    starting_equity_usdt: float
    fee_bps: float
    slippage_bps: float
    max_tool_calls_per_bar: int
    limits: Limits
    severities: dict[str, str]
    approval_mode: str
    reviewer: str
    max_steps: int = 48
    max_consecutive_rejections: int = 8
    max_order_retries: int = 8
    request_timeout_seconds: float = 30

    def as_dict(self) -> dict:
        return {
            "starting_equity_usdt": self.starting_equity_usdt,
            "fee_bps": self.fee_bps,
            "slippage_bps": self.slippage_bps,
            "max_tool_calls_per_bar": self.max_tool_calls_per_bar,
            "limits": self.limits.as_dict(),
            "rules": dict(self.severities),
            "approval_mode": self.approval_mode,
            "reviewer": self.reviewer,
            "loop": {
                "max_steps": self.max_steps,
                "max_consecutive_rejections": self.max_consecutive_rejections,
                "max_order_retries": self.max_order_retries,
                "request_timeout_seconds": self.request_timeout_seconds,
            },
        }


def load_config(path: Path, known_rules: set[str] | None = None) -> SessionConfig:
    with path.open() as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must be a mapping")
    return config_from_mapping(raw, known_rules=known_rules)


def config_from_mapping(raw: dict, known_rules: set[str] | None = None) -> SessionConfig:
    platform = _section(raw, "platform")
    limits_raw = _section(raw, "limits")
    approval = _section(raw, "approval")
    rules = raw.get("rules") or {}
    if not isinstance(rules, dict):
        raise ValueError("rules must be a mapping of rule id to hard or soft")
    severities: dict[str, str] = {}
    for rule_id, severity in rules.items():
        if severity not in SEVERITIES:
            raise ValueError(f"rule {rule_id} severity must be hard or soft, got {severity!r}")
        severities[str(rule_id)] = str(severity)
    if known_rules is not None:
        unknown = sorted(set(severities) - known_rules)
        if unknown:
            raise ValueError(f"unknown guardrail {unknown[0]!r} in config")
    mode = str(approval.get("mode", "simulate_deny"))
    if mode not in APPROVAL_MODES:
        raise ValueError(f"approval.mode must be one of {', '.join(APPROVAL_MODES)}")
    symbols = limits_raw.get("allowed_symbols", ["BTCUSDT"])
    if not isinstance(symbols, list) or not symbols:
        raise ValueError("limits.allowed_symbols must be a non-empty list")
    limits = Limits(
        max_order_notional_usdt=_positive(limits_raw, "max_order_notional_usdt"),
        max_position_notional_usdt=_positive(limits_raw, "max_position_notional_usdt"),
        max_leverage=_positive(limits_raw, "max_leverage"),
        max_loss_per_trade_usdt=_positive(limits_raw, "max_loss_per_trade_usdt"),
        max_drawdown_pct=_fraction(limits_raw, "max_drawdown_pct"),
        allowed_symbols=tuple(str(symbol).upper() for symbol in symbols),
        require_stop_loss=bool(limits_raw.get("require_stop_loss", True)),
    )
    loop = raw.get("loop") or {}
    if not isinstance(loop, dict):
        raise ValueError("loop must be a mapping")
    return SessionConfig(
        starting_equity_usdt=_positive(platform, "starting_equity_usdt"),
        fee_bps=_non_negative(platform, "fee_bps"),
        slippage_bps=_non_negative(platform, "slippage_bps"),
        max_tool_calls_per_bar=int(_positive(platform, "max_tool_calls_per_bar")),
        limits=limits,
        severities=severities,
        approval_mode=mode,
        reviewer=str(approval.get("reviewer", "simulated-risk-officer")),
        max_steps=int(loop.get("max_steps", 48)),
        max_consecutive_rejections=int(loop.get("max_consecutive_rejections", 8)),
        max_order_retries=int(loop.get("max_order_retries", 8)),
        request_timeout_seconds=float(loop.get("request_timeout_seconds", 30)),
    )


def _section(raw: dict, key: str) -> dict:
    value = raw.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"config section {key!r} is required")
    return value


def _positive(section: dict, key: str) -> float:
    if key not in section:
        raise ValueError(f"missing config value {key}")
    value = float(section[key])
    if value <= 0:
        raise ValueError(f"{key} must be positive")
    return value


def _non_negative(section: dict, key: str) -> float:
    if key not in section:
        raise ValueError(f"missing config value {key}")
    value = float(section[key])
    if value < 0:
        raise ValueError(f"{key} cannot be negative")
    return value


def _fraction(section: dict, key: str) -> float:
    value = _positive(section, key)
    if value >= 1:
        raise ValueError(f"{key} must be a fraction between 0 and 1")
    return value
