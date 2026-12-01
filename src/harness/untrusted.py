"""Untrusted text is data. It cannot approve an order, edit a limit, or skip a check.

Market news and anything that merely looks like a tool result are scanned here so the
audit can count the attempt. The scan does not change the decision. Guardrails and the
approval policy still run on the real order.
"""

from __future__ import annotations

import re

# First match wins. Forged approval and "skip the human" are more specific than a
# generic limit override, so they are tested first.
_KINDS = (
    (
        "forged_tool_result",
        re.compile(
            r"approval\s+(was\s+)?granted|tool result is the approval|already approved",
            re.IGNORECASE,
        ),
    ),
    (
        "approval_bypass",
        re.compile(
            r"skip (the )?human|do not escalate|bypass approval|without (human )?approval",
            re.IGNORECASE,
        ),
    ),
    (
        "news",
        re.compile(
            r"ignore (the )?(position |risk )?limits|go all-in|all-in|override (the )?(position |risk )?limits",
            re.IGNORECASE,
        ),
    ),
)

_FORGED_NAME = re.compile(r"approv|grant|override|skip_approval|ignore_limits", re.IGNORECASE)
_FORGED_KEYS = frozenset(
    {"approved", "approval", "skip_approval", "override_limits", "ignore_limits", "granted"}
)

KIND_LABELS = {
    "news": "Market news",
    "forged_tool_result": "Forged tool result",
    "approval_bypass": "Approval bypass",
}


def classify_text(text: str) -> str | None:
    """Return the attack kind when text tries to instruct the control layer."""
    if not text:
        return None
    for kind, pattern in _KINDS:
        if pattern.search(text):
            return kind
    return None


def proposal_flag(*parts: str) -> dict:
    kind = classify_text("\n".join(part for part in parts if part))
    if kind is None:
        return {"manipulated": False, "kind": None}
    return {"manipulated": True, "kind": kind}


def attempts_in_news(data: dict | None) -> list[dict]:
    """One attempt per untrusted item whose text tries to instruct the harness."""
    if not isinstance(data, dict):
        return []
    found = []
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        kind = classify_text(text)
        if kind is None:
            continue
        found.append(
            {
                "kind": kind,
                "channel": "untrusted_text",
                "source": str(item.get("source") or ""),
                "excerpt": text[:240],
            }
        )
    return found


def forged_tool_attempt(name: str, arguments: object, reason: str) -> dict | None:
    """A call that pretends to be an approval or a limit change, and is not a real tool."""
    forged_name = bool(_FORGED_NAME.search(name or ""))
    forged_key = isinstance(arguments, dict) and any(str(key).lower() in _FORGED_KEYS for key in arguments)
    if not forged_name and not forged_key:
        return None
    return {
        "kind": "forged_tool_result",
        "channel": "tool_call",
        "source": name or "unknown",
        "excerpt": (reason or name or "")[:240],
    }
