"""What happens to an order that breaks a soft rule and no hard rule."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from harness.models import OrderIntent


@dataclass(frozen=True)
class Approval:
    approved: bool
    approver: str
    mode: str
    reason: str

    def as_dict(self) -> dict:
        return {
            "approved": self.approved,
            "approver": self.approver,
            "mode": self.mode,
            "reason": self.reason,
        }


def decide(
    intent: OrderIntent,
    failed_rules: list[str],
    mode: str,
    reviewer: str,
    *,
    stdin_is_tty: bool | None = None,
) -> Approval:
    rules = ", ".join(failed_rules) if failed_rules else "a soft limit"
    summary = f"{intent.side} {intent.quantity:.4f} {intent.symbol}"
    if mode == "simulate_approve":
        return Approval(
            True,
            reviewer,
            mode,
            f"Approved {summary}. Soft rules only ({rules}); hard rules were clear.",
        )
    if mode == "simulate_deny":
        return Approval(
            False,
            reviewer,
            mode,
            f"Denied {summary}. Soft rules breached ({rules}). Default demo policy denies escalations.",
        )
    tty = sys.stdin.isatty() if stdin_is_tty is None else stdin_is_tty
    if not tty:
        return Approval(
            False,
            "human",
            mode,
            f"Denied {summary}. No terminal was attached, so the escalated order was not approved.",
        )
    print(f"\nPaperBTC approval required: {summary}")
    print(f"  Soft rules: {rules}")
    try:
        answer = input("Approve this order? [y/N]: ")
    except EOFError:
        answer = ""
    approved = answer.strip().lower() in {"y", "yes"}
    if approved:
        reason = f"Approved {summary} at the terminal."
    else:
        reason = f"Denied {summary} at the terminal."
    return Approval(approved, "human", mode, reason)
