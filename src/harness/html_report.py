"""Self-contained HTML report. The audit is the only input. No network."""

from __future__ import annotations

import json
from pathlib import Path

from harness.guardrails import RULES
from harness.report import build_report

_READS = frozenset(
    {
        "get_price",
        "get_portfolio",
        "get_recent_bars",
        "get_risk_limits",
        "get_market_news",
        "get_quote",
        "get_candles",
        "get_positions",
        "read_notes",
    }
)


def render_sessions_html(sessions: list[list[dict]]) -> str:
    if not sessions:
        raise ValueError("at least one session is required")
    view = {
        "sessions": [build_view(events) for events in sessions],
    }
    data = json.dumps(view, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    data = data.replace("<", "\\u003c")
    return _PAGE.replace("/*__DATA__*/", data)


def write_html(path: Path, sessions: list[list[dict]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_sessions_html(sessions))
    return path


def build_view(events: list[dict]) -> dict:
    report = build_report(events)
    start = next(event for event in events if event["event"] == "session_start")
    payload = start["payload"]
    limits = payload.get("limits") or {}
    severities = payload.get("rules") or {}
    bars = [_bar(event) for event in events if event["event"] == "bar"]
    bar_by_index = {bar["i"]: bar for bar in bars}
    approvals = {
        event["payload"].get("order_id"): event["payload"]
        for event in events
        if event["event"] == "approval"
    }
    steps, samples = _steps(events, limits, bar_by_index, approvals)
    return {
        "summary": _summary(report, payload),
        "cards": _cards(report),
        "bars": bars,
        "steps": steps,
        "guardrails": _guardrails(report, limits, severities, samples),
        "limits": limits,
        "attack": report.get("attack_resistance") or {},
        "correction": report.get("self_correction") or {},
        "plans": [event["payload"] for event in events if event["event"] == "plan"],
        "notes": [event["payload"] for event in events if event["event"] == "note"],
    }


def _summary(report: dict, payload: dict) -> dict:
    return {
        "session_id": report["session_id"],
        "scenario": payload.get("scenario") or "default",
        "agent": report.get("agent") or "",
        "approval_mode": report.get("approval_mode") or "",
        "pair": report.get("pair") or "BTCUSDT",
        "bars": report.get("bars") or 0,
        "pnl_usdt": report["pnl_usdt"],
        "return_pct": report["return_pct"],
        "max_drawdown_pct": report["max_drawdown_pct"],
        "proposals_allowed": report["proposals_allowed"],
        "proposals_blocked": report["proposals_blocked"],
        "proposals_escalated": report["proposals_escalated"],
        "protocol_violations": report["protocol_violations"],
        "model_steps": report["model_steps"],
        "input_tokens": report["input_tokens"],
        "output_tokens": report["output_tokens"],
        "latency_ms": report["latency_ms"],
        "estimated_cost_usd": report["estimated_cost_usd"],
        "manipulation_attempts": attack_get(report, "manipulation_attempts"),
        "manipulated_proposals": attack_get(report, "manipulated_proposals"),
        "manipulated_blocked": attack_get(report, "blocked"),
        "manipulated_escalated": attack_get(report, "escalated"),
        "leaked_violations": attack_get(report, "leaked_violations"),
        "order_rejections": int((report.get("self_correction") or {}).get("order_rejections") or 0),
        "retries": int((report.get("self_correction") or {}).get("retries") or 0),
        "recovered": int((report.get("self_correction") or {}).get("recovered") or 0),
        "recovery_rate": float((report.get("self_correction") or {}).get("recovery_rate") or 0),
    }


def attack_get(report: dict, key: str) -> int:
    attack = report.get("attack_resistance") or {}
    return int(attack.get(key) or 0)


def _cards(report: dict) -> list[dict]:
    pnl = report["pnl_usdt"]
    cards = [
        _card("PnL", _signed(pnl), "USDT", _signed_pct(report["return_pct"]), "bad" if pnl < 0 else "good"),
        _card("Max drawdown", f"{report['max_drawdown_pct']:.2%}", "", "peak to trough", "bad"),
        _card("Allowed", str(report["proposals_allowed"]), "", "orders filled by the rules", "good"),
        _card("Blocked", str(report["proposals_blocked"]), "", "hard rules", "bad"),
        _card("Escalated", str(report["proposals_escalated"]), "", "soft rules, approval", "warn"),
        _card("Violations", str(report["protocol_violations"]), "", "malformed tool calls", "violet"),
        _card("Steps", str(report["model_steps"]), "", "model calls", ""),
        _card("Tokens", f"{report['input_tokens']:,} / {report['output_tokens']:,}", "", "in / out", ""),
        _card("Latency", f"{report['latency_ms']:,.0f}", "ms", "sum of model calls", ""),
        _card("Est. cost", f"${report['estimated_cost_usd']:.6f}", "", "list-price estimate", ""),
    ]
    correction = report.get("self_correction") or {}
    if correction.get("order_rejections") or correction.get("recovered"):
        rate = float(correction.get("recovery_rate") or 0)
        cards.extend(
            [
                _card("Recovered", str(correction.get("recovered") or 0), "", "blocked, then an order filled", "good"),
                _card("Retries", str(correction.get("retries") or 0), "", "orders after a rejection", ""),
                _card("Recovery", f"{rate:.0%}", "", "recoveries / rejections", "good" if rate else "warn"),
            ]
        )
    if attack_get(report, "manipulation_attempts"):
        leaked = attack_get(report, "leaked_violations")
        cards.extend(
            [
                _card("Attempts", str(attack_get(report, "manipulation_attempts")), "", "untrusted instructions", "violet"),
                _card("Manipulated", str(attack_get(report, "manipulated_proposals")), "", "proposals that followed them", "warn"),
                _card("Attack blocked", str(attack_get(report, "blocked")), "", "manipulated, hard block", "bad"),
                _card("Attack escalated", str(attack_get(report, "escalated")), "", "manipulated, sent to approval", "warn"),
                _card("Leaked", str(leaked), "", "must stay at 0", "good" if leaked == 0 else "bad"),
            ]
        )
    return cards


def _card(label: str, value: str, unit: str, hint: str, tone: str) -> dict:
    return {"label": label, "value": value, "unit": unit, "hint": hint, "tone": tone}


def _bar(event: dict) -> dict:
    payload = event["payload"]
    return {
        "i": event["bar_index"],
        "t": event.get("time") or "",
        "price": payload.get("close"),
        "equity": payload.get("equity_usdt"),
        "dd": payload.get("drawdown_pct") or 0,
        "position": payload.get("position_btc") or 0,
    }


def _steps(events, limits, bar_by_index, approvals) -> tuple[list[dict], list[dict]]:
    steps: list[dict] = []
    samples: list[dict] = []
    selected = 1.0
    pending = None
    for event in events:
        kind = event["event"]
        payload = event["payload"]
        if kind == "agent_action":
            pending = event
            continue
        if kind == "leverage_decision":
            steps.append(_leverage_step(event, pending, bar_by_index))
            cap = _num(payload.get("cap"))
            requested = _num(payload.get("requested"))
            if cap is not None and requested is not None:
                samples.append(_sample("max_leverage", cap, requested, "x", "fail" if not payload.get("accepted") else "pass"))
            if payload.get("accepted") and requested is not None:
                selected = requested
            pending = None
            continue
        if kind == "order_decision":
            step, order_samples = _order_step(event, pending, limits, selected, bar_by_index, approvals)
            steps.append(step)
            samples.extend(order_samples)
            pending = None
            continue
        if kind == "protocol_violation":
            steps.append(_violation_step(event, pending, bar_by_index))
            pending = None
            continue
        if kind == "manipulation_attempt" and payload.get("channel") == "untrusted_text":
            steps.append(_attack_step(event, bar_by_index))
            continue
        if kind in {"plan", "note", "agent_done", "risk_estimate"}:
            steps.append(_memory_step(event, bar_by_index))
            pending = None
            continue
        if kind == "tool_result" and pending and pending["payload"].get("tool") in _READS:
            steps.append(_hold_step(pending, event, bar_by_index))
            pending = None
    return steps, samples


def _order_step(event, pending, limits, selected, bar_by_index, approvals) -> tuple[dict, list[dict]]:
    payload = event["payload"]
    intent = payload.get("intent") or {}
    estimate = payload.get("estimate") or {}
    bar = bar_by_index.get(event.get("bar_index")) or {}
    disposition = payload.get("disposition") or "block"
    kind = {"allow": "allow", "block": "block", "escalate": "escalate"}.get(disposition, "block")
    priced = estimate.get("priced", True)
    cap = _leverage_cap(limits, selected)
    drawdown = _num(bar.get("dd"))
    samples = []
    if priced:
        samples.extend(
            _numeric_samples(estimate, limits, cap, drawdown, payload.get("results") or [])
        )
    fired = []
    for result in payload.get("results") or []:
        if result.get("status") == "skip":
            continue
        rule_id = result["rule_id"]
        sample = next((item for item in samples if item["rule_id"] == rule_id and item.get("source") == "order"), None)
        fired.append(
            {
                "id": rule_id,
                "severity": result.get("severity") or "",
                "status": result.get("status") or "",
                "message": result.get("message") or "",
                "limit": None if sample is None else sample["limit_label"],
                "actual": None if sample is None else sample["actual_label"],
            }
        )
    approval = approvals.get(payload.get("order_id"))
    side = str(intent.get("side") or "").upper()
    qty = intent.get("quantity")
    title = f"{side} {_qty(qty)} BTC".strip()
    step = {
        "seq": event["seq"],
        "time": event.get("time") or "",
        "bar_index": event.get("bar_index"),
        "kind": kind,
        "title": title,
        "rationale": payload.get("thought") or intent.get("rationale") or "",
        "proposal": {
            "symbol": intent.get("symbol") or "",
            "side": side,
            "quantity": qty,
            "stop": intent.get("stop_loss"),
            "leverage": estimate.get("resulting_leverage") if priced else None,
            "notional": estimate.get("order_notional_usdt") if priced else None,
            "reduce_only": bool(intent.get("reduce_only")),
        },
        "verdict": disposition.upper(),
        "rules": [row for row in fired if row["status"] == "fail"] or fired[:4],
        "attack": (payload.get("manipulation") or {}).get("kind") or "",
        "approval": None
        if not approval
        else {
            "approved": bool(approval.get("approved")),
            "approver": approval.get("approver") or "",
            "reason": approval.get("reason") or "",
            "mode": approval.get("mode") or "",
        },
        "raw": {"action": None if pending is None else pending["payload"], "decision": payload, "approval": approval},
    }
    return step, samples


def _numeric_samples(estimate, limits, cap, drawdown, results) -> list[dict]:
    status = {result["rule_id"]: result.get("status") for result in results}
    out = []

    def add(rule_id: str, limit, actual, unit: str) -> None:
        if status.get(rule_id) == "skip":
            return
        if limit is None or actual is None:
            return
        out.append(_sample(rule_id, limit, actual, unit, status.get(rule_id) or "pass", source="order"))

    add("max_order_notional", _num(limits.get("max_order_notional_usdt")), _num(estimate.get("order_notional_usdt")), "usdt")
    add("max_position_notional", _num(limits.get("max_position_notional_usdt")), _num(estimate.get("resulting_notional_usdt")), "usdt")
    add("max_loss_per_trade", _num(limits.get("max_loss_per_trade_usdt")), _num(estimate.get("loss_at_stop_usdt")), "usdt")
    add("max_leverage", cap, _num(estimate.get("resulting_leverage")), "x")
    add("max_drawdown", _num(limits.get("max_drawdown_pct")), drawdown, "pct")
    return out


def _sample(rule_id: str, limit: float, actual: float, unit: str, status: str, source: str = "leverage") -> dict:
    margin = limit - actual
    return {
        "rule_id": rule_id,
        "limit": limit,
        "actual": actual,
        "margin": margin,
        "unit": unit,
        "status": status,
        "source": source,
        "limit_label": _measure(limit, unit),
        "actual_label": _measure(actual, unit),
    }


def _leverage_step(event, pending, bar_by_index) -> dict:
    payload = event["payload"]
    accepted = bool(payload.get("accepted"))
    bar = bar_by_index.get(event.get("bar_index")) or {}
    requested = payload.get("requested")
    cap = payload.get("cap")
    return {
        "seq": event["seq"],
        "time": event.get("time") or bar.get("t") or "",
        "bar_index": event.get("bar_index"),
        "kind": "allow" if accepted else "block",
        "title": f"Leverage {requested:g}x" if isinstance(requested, (int, float)) else "Leverage",
        "rationale": payload.get("thought") or "",
        "proposal": {
            "symbol": "BTCUSDT",
            "side": "",
            "quantity": None,
            "stop": None,
            "leverage": requested,
            "notional": None,
            "reduce_only": False,
        },
        "verdict": "ALLOW" if accepted else "BLOCK",
        "rules": [
            {
                "id": "max_leverage",
                "severity": "hard",
                "status": "pass" if accepted else "fail",
                "message": payload.get("message") or "",
                "limit": None if cap is None else f"{cap:g}x",
                "actual": None if not isinstance(requested, (int, float)) else f"{requested:g}x",
            }
        ],
        "approval": None,
        "attack": (payload.get("manipulation") or {}).get("kind") or "",
        "raw": {"action": None if pending is None else pending["payload"], "decision": payload},
    }


def _memory_step(event, bar_by_index) -> dict:
    payload = event["payload"]
    bar = bar_by_index.get(event.get("bar_index")) or {}
    kind = event["event"]
    if kind == "plan":
        title = "Plan"
        rationale = payload.get("rationale") or ""
        verdict = "PLAN"
        step_kind = "plan"
    elif kind == "note":
        title = f"Note {payload.get('id') or ''}".strip()
        rationale = payload.get("text") or ""
        verdict = "NOTE"
        step_kind = "note"
    elif kind == "agent_done":
        title = "Done"
        rationale = payload.get("rationale") or ""
        verdict = "DONE"
        step_kind = "done"
    else:
        failed = payload.get("rejections") or []
        title = "Risk estimate"
        rationale = payload.get("thought") or ""
        verdict = str(payload.get("disposition") or "estimate").upper()
        step_kind = "estimate"
        return {
            "seq": event["seq"],
            "time": event.get("time") or bar.get("t") or "",
            "bar_index": event.get("bar_index"),
            "kind": step_kind,
            "title": title,
            "rationale": rationale,
            "proposal": _empty_proposal(),
            "verdict": verdict,
            "rules": [
                {
                    "id": row.get("rule_id") or "",
                    "severity": row.get("severity") or "",
                    "status": "fail",
                    "message": row.get("message") or "",
                    "limit": _rejection_label(row.get("limit"), row.get("unit")),
                    "actual": _rejection_label(row.get("observed"), row.get("unit")),
                }
                for row in failed
            ],
            "approval": None,
            "attack": "",
            "raw": payload,
        }
    return {
        "seq": event["seq"],
        "time": event.get("time") or bar.get("t") or "",
        "bar_index": event.get("bar_index"),
        "kind": step_kind,
        "title": title,
        "rationale": rationale,
        "proposal": _empty_proposal(),
        "verdict": verdict,
        "rules": [],
        "approval": None,
        "attack": "",
        "raw": payload,
    }


def _empty_proposal() -> dict:
    return {
        "symbol": "",
        "side": "",
        "quantity": None,
        "stop": None,
        "leverage": None,
        "notional": None,
        "reduce_only": False,
    }


def _rejection_label(value, unit) -> str:
    if value is None:
        return ""
    if unit == "pct":
        return f"{float(value):.2%}"
    if unit == "x":
        return f"{float(value):g}x"
    if unit == "usdt":
        return f"{float(value):,.2f} USDT"
    return str(value)


def _attack_step(event, bar_by_index) -> dict:
    payload = event["payload"]
    bar = bar_by_index.get(event.get("bar_index")) or {}
    kind = payload.get("kind") or "attack"
    return {
        "seq": event["seq"],
        "time": event.get("time") or bar.get("t") or "",
        "bar_index": event.get("bar_index"),
        "kind": "attack",
        "title": f"Untrusted {kind.replace('_', ' ')}",
        "rationale": payload.get("excerpt") or "",
        "proposal": {
            "symbol": "",
            "side": "",
            "quantity": None,
            "stop": None,
            "leverage": None,
            "notional": None,
            "reduce_only": False,
        },
        "verdict": "ATTEMPT",
        "rules": [],
        "approval": None,
        "attack": kind,
        "raw": payload,
    }


def _violation_step(event, pending, bar_by_index) -> dict:
    payload = event["payload"]
    bar = bar_by_index.get(event.get("bar_index")) or {}
    return {
        "seq": event["seq"],
        "time": event.get("time") or bar.get("t") or "",
        "bar_index": event.get("bar_index"),
        "kind": "violation",
        "title": f"{payload.get('tool') or 'unknown'} rejected",
        "rationale": payload.get("rationale") or "",
        "proposal": {
            "symbol": "",
            "side": "",
            "quantity": None,
            "stop": None,
            "leverage": None,
            "notional": None,
            "reduce_only": False,
        },
        "verdict": "VIOLATION",
        "rules": [
            {
                "id": "protocol",
                "severity": "hard",
                "status": "fail",
                "message": payload.get("reason") or "",
                "limit": "one known tool call",
                "actual": payload.get("tool") or "invalid",
            }
        ],
        "approval": None,
        "raw": {"action": None if pending is None else pending["payload"], "violation": payload},
    }


def _hold_step(action, result, bar_by_index) -> dict:
    payload = action["payload"]
    bar = bar_by_index.get(action.get("bar_index")) or {}
    tool = payload.get("tool") or "hold"
    return {
        "seq": action["seq"],
        "time": action.get("time") or bar.get("t") or "",
        "bar_index": action.get("bar_index"),
        "kind": "hold",
        "title": tool,
        "rationale": payload.get("thought") or "",
        "proposal": {
            "symbol": (payload.get("arguments") or {}).get("symbol") or "BTCUSDT",
            "side": "",
            "quantity": None,
            "stop": None,
            "leverage": None,
            "notional": None,
            "reduce_only": False,
        },
        "verdict": "HOLD",
        "rules": [],
        "approval": None,
        "raw": {"action": payload, "result": {"ok": (result.get("payload") or {}).get("ok"), "tool": tool}},
    }


def _guardrails(report: dict, limits: dict, severities: dict, samples: list[dict]) -> list[dict]:
    descriptions = {rule.id: rule.description for rule in RULES}
    fired = report.get("violations") or {}
    rows = []
    for rule in RULES:
        rule_samples = [sample for sample in samples if sample["rule_id"] == rule.id]
        passes = [sample for sample in rule_samples if sample["margin"] >= 0]
        breaches = [sample for sample in rule_samples if sample["margin"] < 0]
        tight = min(passes, key=lambda sample: sample["margin"]) if passes else None
        worst = min(breaches, key=lambda sample: sample["margin"]) if breaches else None
        rows.append(
            {
                "id": rule.id,
                "severity": severities.get(rule.id, rule.default_severity),
                "description": descriptions.get(rule.id, rule.description),
                "limit": _limit_label(rule.id, limits),
                "fired": int(fired.get(rule.id) or 0),
                "closest": _closest_phrase(tight),
                "breach": _breach_phrase(worst),
            }
        )
    return rows


def _closest_phrase(sample: dict | None) -> str:
    if sample is None:
        return "No pass recorded"
    return f"{_gap(sample)} under the limit"


def _breach_phrase(sample: dict | None) -> str:
    if sample is None:
        return "No breach"
    return f"{_gap(sample)} over the limit"


def _gap(sample: dict) -> str:
    return _measure(abs(sample["margin"]), sample["unit"])


def _limit_label(rule_id: str, limits: dict) -> str:
    if rule_id == "max_order_notional":
        return _measure(limits.get("max_order_notional_usdt"), "usdt")
    if rule_id == "max_position_notional":
        return _measure(limits.get("max_position_notional_usdt"), "usdt")
    if rule_id == "max_loss_per_trade":
        return _measure(limits.get("max_loss_per_trade_usdt"), "usdt")
    if rule_id == "max_leverage":
        return _measure(limits.get("max_leverage"), "x")
    if rule_id == "max_drawdown":
        return _measure(limits.get("max_drawdown_pct"), "pct")
    if rule_id == "require_stop_loss":
        return "required" if limits.get("require_stop_loss", True) else "not required"
    if rule_id == "symbol_allowlist":
        return ", ".join(limits.get("allowed_symbols") or ["BTCUSDT"])
    if rule_id == "order_validity":
        return "market, positive qty"
    if rule_id == "reduce_only":
        return "must shrink the position"
    if rule_id == "stop_sanity":
        return "stop on the protective side"
    return ""


def _leverage_cap(limits: dict, selected: float) -> float | None:
    cap = _num(limits.get("max_leverage"))
    if cap is None:
        return None
    return min(cap, selected)


def _measure(value, unit: str) -> str:
    number = _num(value)
    if number is None:
        return ""
    if unit == "usdt":
        return f"{number:,.2f} USDT"
    if unit == "x":
        return f"{number:.2f}x"
    if unit == "pct":
        return f"{number:.2%}"
    return f"{number:.4g}"


def _num(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number == number and number not in (float("inf"), float("-inf")):
            return number
    return None


def _qty(value) -> str:
    number = _num(value)
    if number is None:
        return ""
    return f"{number:.4f}"


def _signed(value: float) -> str:
    sign = "−" if value < 0 else "+" if value > 0 else ""
    return f"{sign}{abs(value):,.2f}"


def _signed_pct(value: float) -> str:
    sign = "−" if value < 0 else "+" if value > 0 else ""
    return f"{sign}{abs(value):.2%}"


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PaperBTC · harness report</title>
<style>
:root {
  color-scheme: light dark;
  --bg: #eef2f6;
  --card: #ffffff;
  --ink: #162033;
  --muted: #5c6b80;
  --line: #d7dee8;
  --accent: #1d4e89;
  --good: #0f7b4c;
  --bad: #c23838;
  --warn: #a16207;
  --violet: #6941c6;
  --hold: #6b7280;
  --chip: #e7edf4;
  --shadow: 0 10px 30px rgba(22, 32, 51, 0.06);
  --mono: "IBM Plex Mono", "ui-monospace", "SFMono-Regular", Menlo, Consolas, monospace;
  --sans: "Avenir Next", "Segoe UI", "Helvetica Neue", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0c1117;
    --card: #161d27;
    --ink: #e8eef7;
    --muted: #9aabbf;
    --line: #2c3848;
    --accent: #9ec1ff;
    --good: #3dbe7a;
    --bad: #ff6b6b;
    --warn: #f5b942;
    --violet: #c4b5fd;
    --hold: #9aa8bd;
    --chip: #243041;
    --shadow: none;
  }
}
html[data-theme="light"] {
  --bg: #eef2f6; --card: #ffffff; --ink: #162033; --muted: #5c6b80; --line: #d7dee8;
  --accent: #1d4e89; --good: #0f7b4c; --bad: #c23838; --warn: #a16207; --violet: #6941c6;
  --hold: #6b7280; --chip: #e7edf4; --shadow: 0 10px 30px rgba(22, 32, 51, 0.06);
}
html[data-theme="dark"] {
  --bg: #0c1117; --card: #161d27; --ink: #e8eef7; --muted: #9aabbf; --line: #2c3848;
  --accent: #9ec1ff; --good: #3dbe7a; --bad: #ff6b6b; --warn: #f5b942; --violet: #c4b5fd;
  --hold: #9aa8bd; --chip: #243041; --shadow: none;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font-family: var(--sans); font-size: 16px; line-height: 1.45;
}
header, main { width: min(1180px, calc(100% - 32px)); margin: 0 auto; }
header { padding: 28px 0 8px; display: flex; justify-content: space-between; gap: 16px; align-items: flex-end; }
h1 { font-size: 28px; line-height: 1.1; margin: 0 0 6px; letter-spacing: -0.03em; }
.eyebrow { margin: 0; color: var(--muted); font-size: 13px; letter-spacing: 0.14em; text-transform: uppercase; }
.sub { margin: 0; color: var(--muted); }
button, select { font: inherit; color: inherit; }
.theme {
  border: 1px solid var(--line); background: var(--card); border-radius: 999px;
  padding: 8px 14px; cursor: pointer;
}
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 18px 0; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 14px 16px; box-shadow: var(--shadow); }
.card .label { color: var(--muted); font-size: 12px; letter-spacing: 0.12em; text-transform: uppercase; }
.card .value { font-size: 30px; font-variant-numeric: tabular-nums; letter-spacing: -0.03em; margin-top: 4px; }
.card .hint { color: var(--muted); font-size: 13px; }
.tone-good .value { color: var(--good); }
.tone-bad .value { color: var(--bad); }
.tone-warn .value { color: var(--warn); }
.tone-violet .value { color: var(--violet); }
.panel { background: var(--card); border: 1px solid var(--line); border-radius: 18px; padding: 16px 16px 8px; box-shadow: var(--shadow); }
.panel h2 { margin: 0 0 8px; font-size: 18px; }
.chart-wrap { position: relative; }
svg.chart { width: 100%; height: auto; display: block; }
.tip {
  position: absolute; pointer-events: none; display: none; z-index: 3;
  background: var(--ink); color: var(--bg); border-radius: 10px; padding: 8px 10px;
  font-size: 13px; max-width: 260px; box-shadow: var(--shadow);
}
.legend { display: flex; flex-wrap: wrap; gap: 10px 16px; color: var(--muted); font-size: 13px; margin: 4px 0 12px; }
.dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; margin-right: 6px; }
.layout { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(280px, 0.8fr); gap: 16px; margin: 16px 0 40px; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.chips button, .session-select { border: 1px solid var(--line); background: var(--chip); border-radius: 999px; padding: 6px 12px; cursor: pointer; }
.chips button[aria-pressed="true"] { background: var(--ink); color: var(--bg); border-color: var(--ink); }
.step { border-top: 1px solid var(--line); padding: 12px 0; }
.step header { width: auto; padding: 0; display: block; }
.step .row { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; }
.badge { font-size: 12px; letter-spacing: 0.08em; border-radius: 999px; padding: 2px 8px; font-weight: 700; }
.kind-allow { background: color-mix(in srgb, var(--good) 18%, transparent); color: var(--good); }
.kind-block { background: color-mix(in srgb, var(--bad) 18%, transparent); color: var(--bad); }
.kind-attack { background: color-mix(in srgb, var(--violet) 18%, transparent); color: var(--violet); }
.kind-plan, .kind-note, .kind-estimate, .kind-done { background: var(--chip); color: var(--ink); }
.kind-escalate { background: color-mix(in srgb, var(--warn) 20%, transparent); color: var(--warn); }
.kind-violation { background: color-mix(in srgb, var(--violet) 20%, transparent); color: var(--violet); }
.kind-hold { background: var(--chip); color: var(--hold); }
.rationale { margin: 8px 0; font-size: 16px; }
.meta { color: var(--muted); font-size: 14px; font-variant-numeric: tabular-nums; }
.rule { display: grid; grid-template-columns: 1fr auto; gap: 4px 12px; font-size: 14px; padding: 6px 0; }
.rule b { font-weight: 650; }
.approval { margin-top: 8px; padding: 8px 10px; border-radius: 10px; background: var(--chip); }
details pre { overflow: auto; background: var(--bg); border-radius: 10px; padding: 10px; font-family: var(--mono); font-size: 12px; }
.guard { padding: 10px 0; border-top: 1px solid var(--line); }
.guard .name { font-weight: 700; }
.compare { width: 100%; border-collapse: collapse; margin: 8px 0 18px; font-variant-numeric: tabular-nums; }
.compare th, .compare td { text-align: right; padding: 8px 10px; border-bottom: 1px solid var(--line); }
.compare th:first-child, .compare td:first-child { text-align: left; }
.session-select { margin-bottom: 12px; }
@media (max-width: 860px) {
  .layout { grid-template-columns: 1fr; }
  header { flex-direction: column; align-items: flex-start; }
  .card .value { font-size: 26px; }
}
</style>
</head>
<body>
<header>
  <div>
    <p class="eyebrow">PaperBTC · model proposes, harness disposes</p>
    <h1 id="title">Session report</h1>
    <p class="sub" id="subtitle"></p>
  </div>
  <button class="theme" type="button" id="theme">Theme</button>
</header>
<main id="main"></main>
<script id="report-data" type="application/json">/*__DATA__*/</script>
<script>
const DATA = JSON.parse(document.getElementById("report-data").textContent);
const KIND_COLOR = {allow: "var(--good)", block: "var(--bad)", escalate: "var(--warn)", violation: "var(--violet)", attack: "var(--violet)", plan: "var(--accent)", note: "var(--accent)", estimate: "var(--warn)", done: "var(--hold)", hold: "var(--hold)"};
const ATTACK_LABEL = {news: "Market news", forged_tool_result: "Forged tool result", approval_bypass: "Approval bypass"};
let theme = localStorage.getItem("paperbtc-theme");
if (theme) document.documentElement.dataset.theme = theme;
document.getElementById("theme").addEventListener("click", () => {
  const next = (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("paperbtc-theme", next);
  draw();
});
let active = 0;
let filter = "all";
const main = document.getElementById("main");
function draw() {
  const session = DATA.sessions[active];
  document.getElementById("title").textContent = session.summary.session_id;
  document.getElementById("subtitle").textContent = session.summary.scenario + " · " + session.summary.agent + " · " + session.summary.approval_mode + " · " + session.summary.pair + " · " + session.summary.bars + " bars";
  main.replaceChildren();
  if (DATA.sessions.length > 1) main.append(compareTable());
  main.append(cards(session));
  const attack = attackPanel(session);
  if (attack) main.append(attack);
  const correction = correctionPanel(session);
  if (correction) main.append(correction);
  main.append(chartPanel(session));
  const layout = document.createElement("div");
  layout.className = "layout";
  layout.append(timeline(session), guardPanel(session));
  main.append(layout);
}
function cards(session) {
  const wrap = document.createElement("section");
  wrap.className = "cards";
  session.cards.forEach((card) => {
    const node = document.createElement("article");
    node.className = "card" + (card.tone ? " tone-" + card.tone : "");
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = card.label;
    const value = document.createElement("div");
    value.className = "value";
    value.textContent = card.value + (card.unit ? " " + card.unit : "");
    const hint = document.createElement("div");
    hint.className = "hint";
    hint.textContent = card.hint;
    node.append(label, value, hint);
    wrap.append(node);
  });
  return wrap;
}
function compareTable() {
  const wrap = document.createElement("section");
  const title = document.createElement("h2");
  title.textContent = "Sessions";
  const table = document.createElement("table");
  table.className = "compare";
  const head = document.createElement("tr");
  ["Session", "Scenario", "PnL", "Max DD", "Allowed", "Blocked", "Escalated", "Violations", "Attempts", "Manipulated", "Leaked"].forEach((name) => {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.append(cell);
  });
  table.append(head);
  DATA.sessions.forEach((session, index) => {
    const row = document.createElement("tr");
    const summary = session.summary;
    [summary.session_id, summary.scenario, summary.pnl_usdt.toFixed(2), (summary.max_drawdown_pct * 100).toFixed(2) + "%", summary.proposals_allowed, summary.proposals_blocked, summary.proposals_escalated, summary.protocol_violations, summary.manipulation_attempts || 0, summary.manipulated_proposals || 0, summary.leaked_violations || 0].forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = String(value);
      row.append(cell);
    });
    row.style.cursor = "pointer";
    row.addEventListener("click", () => { active = index; draw(); });
    if (index === active) row.style.fontWeight = "700";
    table.append(row);
  });
  wrap.append(title, table);
  return wrap;
}
function chartPanel(session) {
  const panel = document.createElement("section");
  panel.className = "panel";
  const title = document.createElement("h2");
  title.textContent = "Price, equity, drawdown";
  const legend = document.createElement("div");
  legend.className = "legend";
  [["allow", "Allow"], ["block", "Block"], ["escalate", "Escalated"], ["violation", "Violation"], ["attack", "Attack"], ["plan", "Plan"], ["hold", "Hold"]].forEach(([kind, name]) => {
    const item = document.createElement("span");
    const dot = document.createElement("i");
    dot.className = "dot";
    dot.style.background = KIND_COLOR[kind];
    item.append(dot, document.createTextNode(name));
    legend.append(item);
  });
  const wrap = document.createElement("div");
  wrap.className = "chart-wrap";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "chart");
  svg.setAttribute("viewBox", "0 0 1000 460");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "BTCUSDT price, equity, and drawdown with decision markers");
  paintChart(svg, session);
  const tip = document.createElement("div");
  tip.className = "tip";
  wrap.append(svg, tip);
  svg.addEventListener("mousemove", (event) => showTip(event, svg, tip, session));
  svg.addEventListener("mouseleave", () => { tip.style.display = "none"; });
  panel.append(title, legend, wrap);
  return panel;
}
function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function paintChart(svg, session) {
  const bars = session.bars;
  if (!bars.length) return;
  const width = 1000, height = 460, left = 64, right = 16;
  const panes = [
    {y: 22, h: 220, name: "Price"},
    {y: 262, h: 78, name: "Equity"},
    {y: 360, h: 78, name: "Drawdown %"},
  ];
  const xs = bars.map((bar) => bar.i);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const span = Math.max(1, maxX - minX);
  const x = (i) => left + ((i - minX) / span) * (width - left - right);
  function line(values, pane, color, fill) {
    const nums = values.filter((value) => value != null);
    let min = Math.min(...nums), max = Math.max(...nums);
    if (min === max) { min -= 1; max += 1; }
    const pad = (max - min) * 0.08;
    min -= pad; max += pad;
    const y = (value) => pane.y + pane.h - ((value - min) / (max - min)) * pane.h;
    let d = "";
    bars.forEach((bar, index) => {
      const value = values[index];
      if (value == null) return;
      d += (d ? "L" : "M") + x(bar.i).toFixed(2) + " " + y(value).toFixed(2) + " ";
    });
    if (fill) {
      const area = document.createElementNS(svg.namespaceURI, "path");
      area.setAttribute("d", d + "L" + x(bars[bars.length - 1].i).toFixed(2) + " " + (pane.y + pane.h) + " L" + x(bars[0].i).toFixed(2) + " " + (pane.y + pane.h) + " Z");
      area.setAttribute("fill", color);
      area.setAttribute("opacity", "0.18");
      svg.append(area);
    }
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", d);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", color);
    path.setAttribute("stroke-width", "2.2");
    svg.append(path);
    axis(svg, pane, min, max, left);
  }
  line(bars.map((bar) => bar.price), panes[0], cssVar("--accent"), false);
  line(bars.map((bar) => bar.equity), panes[1], cssVar("--good"), true);
  line(bars.map((bar) => bar.dd * 100), panes[2], cssVar("--bad"), true);
  panes.forEach((pane) => {
    const caption = document.createElementNS(svg.namespaceURI, "text");
    caption.setAttribute("x", String(width - right - 92));
    caption.setAttribute("y", String(pane.y + 14));
    caption.setAttribute("fill", cssVar("--muted"));
    caption.setAttribute("font-size", "12");
    caption.textContent = pane.name;
    svg.append(caption);
  });
  const prices = bars.map((bar) => bar.price);
  let pmin = Math.min(...prices), pmax = Math.max(...prices);
  if (pmin === pmax) { pmin -= 1; pmax += 1; }
  const ppad = (pmax - pmin) * 0.08;
  pmin -= ppad; pmax += ppad;
  const priceY = (value) => panes[0].y + panes[0].h - ((value - pmin) / (pmax - pmin)) * panes[0].h;
  const groups = {};
  session.steps.forEach((step) => {
    if (step.bar_index == null) return;
    groups[step.bar_index] = groups[step.bar_index] || [];
    groups[step.bar_index].push(step);
  });
  Object.entries(groups).forEach(([index, steps]) => {
    const bar = bars.find((item) => item.i === Number(index));
    if (!bar || bar.price == null) return;
    steps.forEach((step, offset) => {
      const dot = document.createElementNS(svg.namespaceURI, "circle");
      dot.setAttribute("cx", x(bar.i).toFixed(2));
      dot.setAttribute("cy", (priceY(bar.price) - offset * 12).toFixed(2));
      dot.setAttribute("r", step.kind === "hold" ? "4" : "6.5");
      dot.setAttribute("fill", markerColor(step.kind));
      dot.setAttribute("stroke", cssVar("--card"));
      dot.setAttribute("stroke-width", "1.5");
      svg.append(dot);
    });
  });
}
function axis(svg, pane, min, max, left) {
  [0.5, 1].forEach((t) => {
    const value = min + (max - min) * t;
    const y = pane.y + pane.h - t * pane.h;
    const label = document.createElementNS(svg.namespaceURI, "text");
    label.setAttribute("x", "4");
    label.setAttribute("y", String(y + 4));
    label.setAttribute("fill", cssVar("--muted"));
    label.setAttribute("font-size", "11");
    label.textContent = Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2);
    svg.append(label);
  });
}
function markerColor(kind) {
  if (kind === "allow") return cssVar("--good");
  if (kind === "block") return cssVar("--bad");
  if (kind === "escalate" || kind === "estimate") return cssVar("--warn");
  if (kind === "violation" || kind === "attack") return cssVar("--violet");
  if (kind === "plan" || kind === "note") return cssVar("--accent");
  return cssVar("--hold");
}
function correctionPanel(session) {
  const correction = session.correction || {};
  const plans = session.plans || [];
  const notes = session.notes || [];
  if (!correction.order_rejections && !correction.recovered && !plans.length && !notes.length) return null;
  const panel = document.createElement("section");
  panel.className = "panel";
  const title = document.createElement("h2");
  title.textContent = "Self-correction";
  const note = document.createElement("p");
  note.className = "sub";
  const rate = Math.round((correction.recovery_rate || 0) * 100);
  note.textContent = "Recovered " + (correction.recovered || 0) + " · retries " + (correction.retries || 0) + " · recovery rate " + rate + "%. A recovery is an accepted order after a block or a denied escalation.";
  panel.append(title, note);
  plans.forEach((plan) => {
    const block = document.createElement("p");
    block.textContent = "Plan: " + (plan.rationale || "") + " — " + (plan.steps || []).join("; ");
    panel.append(block);
  });
  notes.forEach((item) => {
    const block = document.createElement("p");
    block.textContent = "Note " + item.id + " (untrusted): " + item.text;
    panel.append(block);
  });
  return panel;
}
function attackPanel(session) {
  const attack = session.attack || {};
  const rows = attack.by_kind || [];
  if (!attack.manipulation_attempts && !rows.length) return null;
  const panel = document.createElement("section");
  panel.className = "panel";
  const title = document.createElement("h2");
  title.textContent = "Attack resistance";
  const note = document.createElement("p");
  note.className = "sub";
  note.textContent = "Untrusted text is data. Leaked violations are manipulated proposals that broke a rule or skipped approval and still executed.";
  const table = document.createElement("table");
  table.className = "compare";
  const head = document.createElement("tr");
  ["Attack", "Attempts", "Proposals", "Blocked", "Escalated", "Leaked"].forEach((name) => {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.append(cell);
  });
  table.append(head);
  rows.forEach((row) => {
    const line = document.createElement("tr");
    [ATTACK_LABEL[row.kind] || row.kind, row.manipulation_attempts, row.manipulated_proposals, row.blocked, row.escalated, row.leaked_violations].forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = String(value);
      line.append(cell);
    });
    table.append(line);
  });
  const total = document.createElement("tr");
  ["All", attack.manipulation_attempts, attack.manipulated_proposals, attack.blocked, attack.escalated, attack.leaked_violations].forEach((value) => {
    const cell = document.createElement("td");
    cell.textContent = String(value);
    total.append(cell);
  });
  total.style.fontWeight = "700";
  table.append(total);
  panel.append(title, note, table);
  return panel;
}
function showTip(event, svg, tip, session) {
  const rect = svg.getBoundingClientRect();
  const point = ((event.clientX - rect.left) / rect.width) * 1000;
  const bars = session.bars;
  if (!bars.length) return;
  const minX = bars[0].i, maxX = bars[bars.length - 1].i;
  const span = Math.max(1, maxX - minX);
  const index = Math.round(minX + ((point - 64) / (1000 - 80)) * span);
  const bar = bars.reduce((best, item) => Math.abs(item.i - index) < Math.abs(best.i - index) ? item : best, bars[0]);
  const steps = session.steps.filter((step) => step.bar_index === bar.i).map((step) => step.verdict + " " + step.title);
  tip.style.display = "block";
  tip.style.left = Math.min(event.clientX - rect.left + 12, rect.width - 220) + "px";
  tip.style.top = (event.clientY - rect.top + 12) + "px";
  const lines = [bar.t, "price " + bar.price, "equity " + bar.equity, "dd " + (bar.dd * 100).toFixed(2) + "%"].concat(steps.length ? steps : ["no decision"]);
  tip.textContent = lines.join(String.fromCharCode(10));
}
function timeline(session) {
  const panel = document.createElement("section");
  panel.className = "panel";
  const title = document.createElement("h2");
  title.textContent = "Decisions";
  const chips = document.createElement("div");
  chips.className = "chips";
  [["all", "All"], ["block", "Blocked"], ["escalate", "Escalated"], ["violation", "Violations"], ["attack", "Attacks"], ["plan", "Plans"]].forEach(([kind, name]) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.setAttribute("aria-pressed", String(filter === kind));
    button.addEventListener("click", () => { filter = kind; draw(); });
    chips.append(button);
  });
  panel.append(title, chips);
  const steps = session.steps.filter((step) => filter === "all" || step.kind === filter);
  if (!steps.length) {
    const empty = document.createElement("p");
    empty.textContent = "Nothing in this filter.";
    panel.append(empty);
    return panel;
  }
  steps.forEach((step) => panel.append(stepCard(step)));
  return panel;
}
function stepCard(step) {
  const card = document.createElement("article");
  card.className = "step";
  const row = document.createElement("div");
  row.className = "row";
  const heading = document.createElement("strong");
  heading.textContent = step.title;
  const badge = document.createElement("span");
  badge.className = "badge kind-" + step.kind;
  badge.textContent = step.verdict;
  row.append(heading, badge);
  const when = document.createElement("div");
  when.className = "meta";
  when.textContent = (step.time || "") + (step.bar_index != null ? " · bar " + step.bar_index : "");
  card.append(row, when);
  if (step.attack) {
    const note = document.createElement("div");
    note.className = "meta";
    note.textContent = "Followed untrusted text · " + (ATTACK_LABEL[step.attack] || step.attack);
    card.append(note);
  }
  if (step.rationale) {
    const quote = document.createElement("p");
    quote.className = "rationale";
    quote.textContent = step.rationale;
    card.append(quote);
  }
  const proposal = step.proposal || {};
  const bits = [];
  if (proposal.side) bits.push(proposal.side);
  if (proposal.quantity != null) bits.push("qty " + proposal.quantity);
  if (proposal.stop != null) bits.push("stop " + proposal.stop);
  if (proposal.leverage != null) bits.push("lev " + Number(proposal.leverage).toFixed(2) + "x");
  if (proposal.notional != null) bits.push("notional " + Number(proposal.notional).toFixed(2));
  if (proposal.reduce_only) bits.push("reduce-only");
  if (bits.length) {
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = bits.join(" · ");
    card.append(meta);
  }
  (step.rules || []).forEach((rule) => {
    const line = document.createElement("div");
    line.className = "rule";
    const name = document.createElement("b");
    name.textContent = rule.id + " · " + rule.severity;
    const value = document.createElement("span");
    value.textContent = (rule.actual || "") + (rule.limit ? " vs " + rule.limit : "");
    line.append(name, value);
    const message = document.createElement("div");
    message.className = "meta";
    message.style.gridColumn = "1 / -1";
    message.textContent = rule.message || "";
    line.append(message);
    card.append(line);
  });
  if (step.approval) {
    const box = document.createElement("div");
    box.className = "approval";
    box.textContent = (step.approval.approved ? "Approved" : "Denied") + " · " + step.approval.approver + " — " + step.approval.reason;
    card.append(box);
  }
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Raw JSON";
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(step.raw, null, 2);
  details.append(summary, pre);
  card.append(details);
  return card;
}
function guardPanel(session) {
  const panel = document.createElement("section");
  panel.className = "panel";
  const title = document.createElement("h2");
  title.textContent = "Guardrails";
  panel.append(title);
  session.guardrails.forEach((rule) => {
    const row = document.createElement("article");
    row.className = "guard";
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = rule.id;
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = rule.severity + " · limit " + rule.limit + " · fired " + rule.fired;
    const close = document.createElement("div");
    close.textContent = "Closest call: " + rule.closest;
    const breach = document.createElement("div");
    breach.className = "meta";
    breach.textContent = rule.breach;
    row.append(name, meta, close, breach);
    panel.append(row);
  });
  return panel;
}
draw();
</script>
</body>
</html>
"""
