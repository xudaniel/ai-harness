"""Shared types for the platform, the agent, and the audit log."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


PLATFORM_NAME = "PaperBTC"
PAIR = "BTCUSDT"
MARGIN_ASSET = "USDT"
MARKET_TYPE = "usdt_margined_perpetual"


@dataclass(frozen=True)
class Bar:
    timestamp: str
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict
    thought: str = ""
    usage: dict | None = None
    invalid: str | None = None


@dataclass
class OrderIntent:
    symbol: str
    side: str
    quantity: float
    order_type: str = "MARKET"
    stop_loss: float | None = None
    reduce_only: bool = False
    rationale: str = ""
    tag: str = ""


@dataclass
class PendingOrder:
    order_id: str
    intent: OrderIntent
    stop_loss: float | None


@dataclass
class Fill:
    fill_id: str
    order_id: str | None
    origin: str
    symbol: str
    side: str
    quantity: float
    price: float
    fee_usdt: float
    basis: str
    realized_pnl_usdt: float
    equity_usdt: float
    wallet_usdt: float
    position_btc: float
    tag: str = ""
    bar_index: int = 0
    time: str = ""


class Agent(Protocol):
    """An agent proposes tool calls. It cannot reach the platform any other way."""

    name: str

    def on_bar(self, observation: dict) -> None:
        """Start of a closed bar. The agent may reset per-bar state here."""

    def next_action(self, observation: dict, tool_results: list[dict]) -> ToolCall | None:
        """Return the next tool call for this bar, or None when the agent is done."""


class AgentError(RuntimeError):
    """The agent failed to produce a usable action. The session keeps running."""


class AgentTimeout(AgentError):
    """The model did not answer before the harness timeout. Nothing is executed."""


@dataclass
class Trace:
    session_id: str
    events: list[dict] = field(default_factory=list)

    def emit(self, event: str, bar_index: int | None, time: str | None, payload: dict) -> dict:
        record = {
            "seq": len(self.events) + 1,
            "session_id": self.session_id,
            "event": event,
            "bar_index": bar_index,
            "time": time,
            "payload": payload,
        }
        self.events.append(record)
        return record
