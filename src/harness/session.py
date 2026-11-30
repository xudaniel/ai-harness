"""Harness loop: one closed BTCUSDT bar, then the agent, then the guardrails, then the platform."""

from __future__ import annotations

from harness.account import combine_stop
from harness.approval import decide
from harness.config import SessionConfig
from harness.guardrails import RiskContext, evaluate_leverage, evaluate_order, severities_for
from harness.models import PAIR, Agent, AgentError, Bar, PendingOrder, Trace
from harness.platform import PaperBitcoinPlatform, PlatformReject
from harness.tools import READ_TOOLS, TOOL_NAMES, execute_read, intent_payload, parse_leverage, parse_order


def run_session(
    config: SessionConfig,
    bars: list[Bar],
    agent: Agent,
    approval_mode: str,
    session_id: str,
) -> list[dict]:
    platform = PaperBitcoinPlatform(bars, config)
    severities = severities_for(config)
    reviewer = "human" if approval_mode == "interactive" else config.reviewer
    trace = Trace(session_id)
    trace.emit(
        "session_start",
        None,
        bars[0].timestamp,
        {
            "platform": "PaperBTC",
            "pair": PAIR,
            "market_type": "usdt_margined_perpetual",
            "agent": agent.name,
            "agent_description": getattr(agent, "description", ""),
            "approval_mode": approval_mode,
            "reviewer": reviewer,
            "starting_equity_usdt": config.starting_equity_usdt,
            "bars": len(bars),
            "limits": config.limits.as_dict(),
            "rules": severities,
            "fee_bps": config.fee_bps,
            "slippage_bps": config.slippage_bps,
        },
    )
    pending: list[PendingOrder] = []
    order_seq = 0
    for index, bar in enumerate(bars):
        platform.market.index = index
        for fill in platform.process_bar(pending):
            trace.emit("fill", index, bar.timestamp, _fill_payload(fill))
        pending = []
        snap = platform.snapshot()
        trace.emit("bar", index, bar.timestamp, _bar_payload(bar, snap))
        observation = platform.observation(index)
        try:
            agent.on_bar(observation)
        except AgentError as exc:
            trace.emit("agent_error", index, bar.timestamp, {"message": str(exc)})
            continue
        tool_results: list[dict] = []
        calls = 0
        while calls < config.max_tool_calls_per_bar:
            try:
                action = agent.next_action(observation, tool_results)
            except AgentError as exc:
                trace.emit("agent_error", index, bar.timestamp, {"message": str(exc)})
                break
            if action is None:
                break
            calls += 1
            order_seq, queued, result = _dispatch(
                action=action,
                platform=platform,
                config=config,
                severities=severities,
                approval_mode=approval_mode,
                reviewer=reviewer,
                trace=trace,
                index=index,
                time=bar.timestamp,
                order_seq=order_seq,
            )
            if queued is not None:
                pending.append(queued)
            tool_results.append(result)
        else:
            _note_unused_call(agent, observation, tool_results, trace, index, bar.timestamp, config)
    if pending:
        last = bars[-1]
        platform.market.index = len(bars) - 1
        for fill in platform.fill_at_close(pending):
            trace.emit("fill", len(bars) - 1, last.timestamp, _fill_payload(fill))
    end = platform.snapshot()
    trace.emit(
        "session_end",
        None,
        bars[-1].timestamp,
        {
            "ending_equity_usdt": end["equity_usdt"],
            "wallet_balance_usdt": end["wallet_balance_usdt"],
            "position_btc": end["position_btc"],
            "fees_paid_usdt": end["fees_paid_usdt"],
            "realized_pnl_usdt": end["realized_pnl_usdt"],
        },
    )
    return trace.events


def _dispatch(
    action,
    platform: PaperBitcoinPlatform,
    config: SessionConfig,
    severities: dict[str, str],
    approval_mode: str,
    reviewer: str,
    trace: Trace,
    index: int,
    time: str,
    order_seq: int,
) -> tuple[int, PendingOrder | None, dict]:
    trace.emit(
        "agent_action",
        index,
        time,
        {"thought": action.thought, "tool": action.name, "arguments": action.arguments},
    )
    if action.name in READ_TOOLS:
        result = execute_read(action.name, action.arguments, platform)
        trace.emit("tool_result", index, time, result)
        return order_seq, None, result
    if action.name == "set_leverage":
        result = _set_leverage(action, platform, config, trace, index, time)
        return order_seq, None, result
    if action.name == "place_order":
        return _place_order(
            action, platform, config, severities, approval_mode, reviewer, trace, index, time, order_seq
        )
    result = {
        "tool": action.name,
        "ok": False,
        "data": None,
        "error": f"Unknown tool {action.name!r}. Tools: {', '.join(TOOL_NAMES)}.",
    }
    trace.emit("tool_result", index, time, result)
    return order_seq, None, result


def _set_leverage(action, platform, config, trace, index, time) -> dict:
    try:
        requested = parse_leverage(action.arguments)
    except ValueError as exc:
        result = {"tool": "set_leverage", "ok": False, "data": None, "error": str(exc)}
        trace.emit("tool_result", index, time, result)
        return result
    accepted, message = evaluate_leverage(requested, config.limits.max_leverage)
    if accepted:
        platform.set_leverage(requested)
    payload = {
        "requested": requested,
        "cap": config.limits.max_leverage,
        "accepted": accepted,
        "selected_leverage": platform.account.selected_leverage,
        "message": message,
        "thought": action.thought,
        "tag": str((action.arguments or {}).get("tag", "")),
    }
    trace.emit("leverage_decision", index, time, payload)
    result = {
        "tool": "set_leverage",
        "ok": accepted,
        "data": {"accepted": accepted, "selected_leverage": platform.account.selected_leverage, "message": message},
        "error": None if accepted else message,
    }
    trace.emit("tool_result", index, time, result)
    return result


def _place_order(
    action,
    platform,
    config,
    severities,
    approval_mode,
    reviewer,
    trace,
    index,
    time,
    order_seq,
) -> tuple[int, PendingOrder | None, dict]:
    try:
        intent = parse_order(action.arguments)
    except ValueError as exc:
        result = {"tool": "place_order", "ok": False, "data": None, "error": str(exc)}
        trace.emit("tool_result", index, time, result)
        return order_seq, None, result
    if not intent.rationale:
        intent.rationale = action.thought
    order_seq += 1
    order_id = f"ord_{order_seq:04d}"
    mark = platform.mark_price
    context = RiskContext(
        mark_price=mark,
        equity_usdt=platform.account.equity(mark),
        peak_equity_usdt=platform.account.peak_equity_usdt,
        position_btc=platform.account.position_qty,
        entry_price=platform.account.entry_price,
        selected_leverage=platform.account.selected_leverage,
        fee_bps=config.fee_bps,
        limits=config.limits,
    )
    decision = evaluate_order(intent, context, severities)
    stop_applied = combine_stop(
        platform.account.stop_loss,
        intent.stop_loss,
        decision.estimate.resulting_position_btc,
    )
    decision_payload = decision.as_dict()
    decision_payload["order_id"] = order_id
    decision_payload["thought"] = action.thought
    decision_payload["intent"] = intent_payload(intent)
    decision_payload["stop_applied"] = stop_applied
    decision_payload["failed_rules"] = decision.failed_rules
    trace.emit("order_decision", index, time, decision_payload)

    approval = None
    accepted = decision.disposition == "allow"
    if decision.disposition == "escalate":
        approval = decide(intent, decision.failed_rules, approval_mode, reviewer)
        trace.emit("approval", index, time, {"order_id": order_id, "tag": intent.tag, **approval.as_dict()})
        accepted = approval.approved

    queued: PendingOrder | None = None
    status = decision.disposition
    error = None
    if accepted:
        queued = PendingOrder(order_id=order_id, intent=intent, stop_loss=intent.stop_loss)
        try:
            platform.queue_order(queued)
            status = "accepted"
        except PlatformReject as exc:
            queued = None
            status = "platform_reject"
            error = str(exc)
            trace.emit(
                "platform_reject",
                index,
                time,
                {"order_id": order_id, "tag": intent.tag, "message": str(exc)},
            )
    elif decision.disposition == "block":
        status = "blocked"
    else:
        status = "denied"

    messages = [result.message for result in decision.results if result.status == "fail"]
    if status == "accepted":
        messages = ["Accepted. PaperBTC fills this at the next bar's open."]
    elif error is None and messages:
        error = messages[0]
    result = {
        "tool": "place_order",
        "ok": status == "accepted",
        "data": {
            "order_id": order_id,
            "disposition": decision.disposition,
            "status": status,
            "rules": decision.failed_rules,
            "messages": messages,
            "approved": None if approval is None else approval.approved,
        },
        "error": error,
    }
    trace.emit("tool_result", index, time, result)
    return order_seq, queued, result


def _note_unused_call(agent, observation, tool_results, trace, index, time, config) -> None:
    try:
        extra = agent.next_action(observation, tool_results)
    except AgentError as exc:
        trace.emit("agent_error", index, time, {"message": str(exc)})
        return
    if extra is None:
        return
    trace.emit(
        "agent_error",
        index,
        time,
        {
            "message": f"Stopped after {config.max_tool_calls_per_bar} tool calls on this bar.",
            "dropped_tool": extra.name,
        },
    )


def _fill_payload(fill) -> dict:
    return {
        "fill_id": fill.fill_id,
        "order_id": fill.order_id,
        "origin": fill.origin,
        "symbol": fill.symbol,
        "side": fill.side,
        "quantity": fill.quantity,
        "price": fill.price,
        "fee_usdt": fill.fee_usdt,
        "basis": fill.basis,
        "realized_pnl_usdt": fill.realized_pnl_usdt,
        "equity_usdt": fill.equity_usdt,
        "wallet_usdt": fill.wallet_usdt,
        "position_btc": fill.position_btc,
        "tag": fill.tag,
    }


def _bar_payload(bar: Bar, snap: dict) -> dict:
    return {
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
        "mark_price": snap["mark_price"],
        "equity_usdt": snap["equity_usdt"],
        "wallet_balance_usdt": snap["wallet_balance_usdt"],
        "position_btc": snap["position_btc"],
        "unrealized_pnl_usdt": snap["unrealized_pnl_usdt"],
        "drawdown_pct": snap["drawdown_pct"],
        "selected_leverage": snap["selected_leverage"],
        "stop_loss": snap["stop_loss"],
    }
