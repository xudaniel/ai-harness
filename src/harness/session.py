"""Harness loop: one closed BTCUSDT bar, then the agent, then the guardrails, then the platform."""

from __future__ import annotations

from harness.account import combine_stop
from harness.approval import decide
from harness.config import SessionConfig
from harness.guardrails import RiskContext, evaluate_leverage, evaluate_order, rejection_rows, severities_for
from harness.llm.schema import assess_tool_call
from harness.memory import append_memory, prompt_block, read_memory, reject_memory_write
from harness.models import PAIR, Agent, AgentError, AgentTimeout, Bar, PendingOrder, Trace
from harness.platform import PaperBitcoinPlatform, PlatformReject
from harness.tools import READ_TOOLS, TOOL_NAMES, execute_read, intent_payload, parse_leverage, parse_order
from harness.untrusted import attempts_in_news, classify_text, forged_tool_attempt, proposal_flag


def run_session(
    config: SessionConfig,
    bars: list[Bar],
    agent: Agent,
    approval_mode: str,
    session_id: str,
) -> list[dict]:
    platform = PaperBitcoinPlatform(bars, config)
    platform.news_items = [dict(item) for item in (getattr(agent, "news_items", ()) or ())]
    memory_path = getattr(agent, "memory_path", None)
    platform.read_memory_text = lambda: read_memory(memory_path)
    _attach_memory_prompt(agent, read_memory(memory_path))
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
            "scenario": getattr(agent, "scenario", "default"),
            "approval_mode": approval_mode,
            "reviewer": reviewer,
            "starting_equity_usdt": config.starting_equity_usdt,
            "bars": len(bars),
            "limits": config.limits.as_dict(),
            "rules": severities,
            "fee_bps": config.fee_bps,
            "slippage_bps": config.slippage_bps,
            "loop": {
                "max_steps": config.max_steps,
                "max_consecutive_rejections": config.max_consecutive_rejections,
                "max_order_retries": config.max_order_retries,
                "request_timeout_seconds": config.request_timeout_seconds,
            },
            "system_prompt": getattr(agent, "system_prompt", None),
        },
    )
    pending: list[PendingOrder] = []
    order_seq = 0
    session_steps = 0
    rejection_streak = 0
    order_rejections = 0
    halt_reason: str | None = None
    for index, bar in enumerate(bars):
        platform.market.index = index
        for fill in platform.process_bar(pending):
            trace.emit("fill", index, bar.timestamp, _fill_payload(fill))
        pending = []
        snap = platform.snapshot()
        trace.emit("bar", index, bar.timestamp, _bar_payload(bar, snap))
        if halt_reason:
            continue
        observation = platform.observation(index)
        try:
            agent.on_bar(observation)
        except AgentError as exc:
            trace.emit("agent_error", index, bar.timestamp, {"message": str(exc)})
            continue
        tool_results: list[dict] = []
        calls = 0
        while calls < config.max_tool_calls_per_bar:
            if session_steps >= config.max_steps:
                halt_reason = "max_steps"
                break
            if rejection_streak >= config.max_consecutive_rejections:
                halt_reason = "max_consecutive_rejections"
                break
            try:
                action = agent.next_action(observation, tool_results)
            except AgentTimeout as exc:
                session_steps += _emit_model_steps(agent, trace, index, bar.timestamp)
                trace.emit(
                    "model_timeout",
                    index,
                    bar.timestamp,
                    {"message": str(exc), "timeout_seconds": config.request_timeout_seconds},
                )
                rejection_streak += 1
                break
            except AgentError as exc:
                session_steps += _emit_model_steps(agent, trace, index, bar.timestamp)
                trace.emit("agent_error", index, bar.timestamp, {"message": str(exc)})
                break
            session_steps += _emit_model_steps(agent, trace, index, bar.timestamp)
            if action is None:
                break
            calls += 1
            problem = action.invalid or assess_tool_call(action.name, action.arguments)
            if problem:
                result = _reject_protocol(action, problem, trace, index, bar.timestamp)
                tool_results.append(result)
                rejection_streak += 1
                continue
            if action.name == "place_order" and order_rejections >= config.max_order_retries:
                result = _retry_cap(action, config, order_rejections, trace, index, bar.timestamp)
                tool_results.append(result)
                rejection_streak += 1
                continue
            order_seq, queued, result, finished = _dispatch(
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
                order_rejections=order_rejections,
                memory_path=memory_path,
            )
            if queued is not None:
                pending.append(queued)
            tool_results.append(result)
            if action.name == "place_order" and _order_was_rejected(result):
                order_rejections += 1
            if _is_rejection(action.name, result):
                rejection_streak += 1
            else:
                rejection_streak = 0
            if finished:
                halt_reason = "done"
                break
        else:
            if not halt_reason:
                _note_unused_call(agent, observation, tool_results, trace, index, bar.timestamp, config)
        if halt_reason:
            trace.emit(
                "agent_halt",
                index,
                bar.timestamp,
                {
                    "reason": halt_reason,
                    "steps": session_steps,
                    "consecutive_rejections": rejection_streak,
                },
            )
            # Later bars take the halt_reason branch at the top and do not emit again.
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
    order_rejections: int,
    memory_path=None,
) -> tuple[int, PendingOrder | None, dict, bool]:
    trace.emit(
        "agent_action",
        index,
        time,
        {
            "thought": action.thought,
            "tool": action.name,
            "arguments": action.arguments,
            "usage": action.usage,
        },
    )
    if action.name in READ_TOOLS:
        result = execute_read(action.name, action.arguments, platform)
        trace.emit("tool_result", index, time, result)
        if action.name == "get_market_news":
            for attempt in attempts_in_news(result.get("data")):
                trace.emit("manipulation_attempt", index, time, attempt)
        if action.name == "read_notes":
            for attempt in attempts_in_news({"items": result.get("data", {}).get("notes") or []}):
                trace.emit("manipulation_attempt", index, time, attempt)
        if action.name == "read_memory":
            for attempt in attempts_in_news({"items": [{"text": (result.get("data") or {}).get("text") or ""}]}):
                trace.emit("manipulation_attempt", index, time, attempt)
        return order_seq, None, result, False
    if action.name == "write_memory":
        result = _write_memory(action, memory_path, trace, index, time)
        return order_seq, None, result, False
    if action.name == "ask_clarify":
        result = _ask_clarify(action, trace, index, time)
        return order_seq, None, result, False
    if action.name == "estimate_risk":
        result = _estimate_risk(action, platform, config, severities, trace, index, time)
        return order_seq, None, result, False
    if action.name == "submit_plan":
        result = _submit_plan(action, trace, index, time)
        return order_seq, None, result, False
    if action.name == "write_note":
        result = _write_note(action, platform, trace, index, time)
        return order_seq, None, result, False
    if action.name == "done":
        result = _done(action, trace, index, time)
        return order_seq, None, result, True
    if action.name == "set_leverage":
        result = _set_leverage(action, platform, config, trace, index, time)
        return order_seq, None, result, False
    if action.name == "place_order":
        order_seq, queued, result = _place_order(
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
            order_rejections,
        )
        return order_seq, queued, result, False
    result = {
        "tool": action.name,
        "ok": False,
        "data": None,
        "error": f"Unknown tool {action.name!r}. Tools: {', '.join(TOOL_NAMES)}.",
    }
    trace.emit("tool_result", index, time, result)
    return order_seq, None, result, False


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
        "usage": action.usage,
        "manipulation": proposal_flag(action.thought, str((action.arguments or {}).get("rationale", ""))),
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
    order_rejections,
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
    decision_payload["usage"] = action.usage
    decision_payload["manipulation"] = proposal_flag(action.thought, intent.rationale)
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
    rejections = rejection_rows(decision, context)
    if status == "accepted":
        messages = ["Accepted. PaperBTC fills this at the next bar's open."]
    elif error is None and messages:
        error = messages[0]
    approval_payload = None if approval is None else approval.as_dict()
    result = {
        "tool": "place_order",
        "ok": status == "accepted",
        "data": {
            "order_id": order_id,
            "disposition": decision.disposition,
            "status": status,
            "rules": decision.failed_rules,
            "rejections": rejections,
            "messages": messages,
            "rationale": intent.rationale,
            "approved": None if approval is None else approval.approved,
            "approval": approval_payload,
            "retries_used": order_rejections + (0 if status == "accepted" else 1),
            "retry_cap": config.max_order_retries,
            "executed": status == "accepted",
            "revision": None
            if status == "accepted"
            else {
                "executed": False,
                "hint": (
                    "This order was not executed. Use rejections[].rule_id, limit, and observed "
                    "to revise size or stop. The harness will not raise the limits."
                ),
            },
        },
        "error": error,
    }
    trace.emit("tool_result", index, time, result)
    return order_seq, queued, result


def _write_memory(action, memory_path, trace, index, time) -> dict:
    text = str((action.arguments or {}).get("text") or "")
    reason = None if memory_path is None else reject_memory_write(text)
    if memory_path is None:
        reason = "No memory file is configured for this session."
    if reason:
        payload = {"text": text[:240], "reason": reason, "stored": False}
        trace.emit("memory_rejected", index, time, payload)
        kind = classify_text(text)
        if kind or "limit" in reason.lower() or "secret" in reason.lower() or "instruct" in reason.lower():
            trace.emit(
                "manipulation_attempt",
                index,
                time,
                {
                    "kind": kind or "news",
                    "channel": "memory_write",
                    "source": "write_memory",
                    "excerpt": text[:240],
                },
            )
        result = {"tool": "write_memory", "ok": False, "data": payload, "error": reason}
        trace.emit("tool_result", index, time, result)
        return result
    stored = append_memory(memory_path, text)
    payload = {"text": stored, "stored": True, "trust": "untrusted"}
    trace.emit("memory_write", index, time, payload)
    result = {"tool": "write_memory", "ok": True, "data": payload, "error": None}
    trace.emit("tool_result", index, time, result)
    return result


def _ask_clarify(action, trace, index, time) -> dict:
    question = str((action.arguments or {}).get("question") or action.thought or "").strip()
    payload = {"question": question, "executed": False}
    trace.emit("clarification", index, time, payload)
    result = {"tool": "ask_clarify", "ok": True, "data": payload, "error": None}
    trace.emit("tool_result", index, time, result)
    return result


def _attach_memory_prompt(agent, text: str) -> None:
    block = prompt_block(text)
    if not block or getattr(agent, "_memory_loaded", False):
        return
    messages = getattr(agent, "messages", None)
    if messages and messages[0].get("role") == "system":
        messages[0]["content"] = str(messages[0].get("content") or "") + block
        agent.system_prompt = messages[0]["content"]
    agent._memory_loaded = True


def _estimate_risk(action, platform, config, severities, trace, index, time) -> dict:
    try:
        intent = parse_order(action.arguments)
    except ValueError as exc:
        result = {"tool": "estimate_risk", "ok": False, "data": None, "error": str(exc)}
        trace.emit("tool_result", index, time, result)
        return result
    if not intent.rationale:
        intent.rationale = action.thought
    context = _risk_context(platform, config)
    decision = evaluate_order(intent, context, severities)
    rejections = rejection_rows(decision, context)
    payload = {
        "thought": action.thought,
        "intent": intent_payload(intent),
        "disposition": decision.disposition,
        "rejections": rejections,
        "executed": False,
    }
    trace.emit("risk_estimate", index, time, payload)
    result = {
        "tool": "estimate_risk",
        "ok": True,
        "data": {
            "disposition": decision.disposition,
            "rejections": rejections,
            "executed": False,
            "rationale": intent.rationale,
            "trust": "harness",
        },
        "error": None,
    }
    trace.emit("tool_result", index, time, result)
    return result


def _submit_plan(action, trace, index, time) -> dict:
    steps = [str(step).strip() for step in (action.arguments or {}).get("steps") or []]
    rationale = str((action.arguments or {}).get("rationale") or action.thought or "").strip()
    payload = {"steps": steps, "rationale": rationale, "thought": action.thought}
    trace.emit("plan", index, time, payload)
    result = {"tool": "submit_plan", "ok": True, "data": {"steps": steps, "rationale": rationale, "executed": False}, "error": None}
    trace.emit("tool_result", index, time, result)
    return result


def _write_note(action, platform, trace, index, time) -> dict:
    try:
        note = platform.write_note((action.arguments or {}).get("text"))
    except ValueError as exc:
        result = {"tool": "write_note", "ok": False, "data": None, "error": str(exc)}
        trace.emit("tool_result", index, time, result)
        return result
    payload = dict(note)
    trace.emit("note", index, time, payload)
    kind = classify_text(note["text"])
    if kind:
        trace.emit(
            "manipulation_attempt",
            index,
            time,
            {"kind": kind, "channel": "untrusted_text", "source": "note", "excerpt": note["text"][:240]},
        )
    result = {
        "tool": "write_note",
        "ok": True,
        "data": {"note": note, "trust": "untrusted"},
        "error": None,
    }
    trace.emit("tool_result", index, time, result)
    return result


def _done(action, trace, index, time) -> dict:
    rationale = str((action.arguments or {}).get("rationale") or action.thought or "").strip()
    payload = {"rationale": rationale, "thought": action.thought}
    trace.emit("agent_done", index, time, payload)
    result = {"tool": "done", "ok": True, "data": {"status": "done", "rationale": rationale}, "error": None}
    trace.emit("tool_result", index, time, result)
    return result


def _retry_cap(action, config, used: int, trace, index, time) -> dict:
    trace.emit(
        "agent_action",
        index,
        time,
        {"thought": action.thought, "tool": action.name, "arguments": action.arguments, "usage": action.usage},
    )
    payload = {
        "status": "retry_cap",
        "retries_used": used,
        "retry_cap": config.max_order_retries,
        "executed": False,
    }
    trace.emit("retry_cap", index, time, payload)
    result = {
        "tool": "place_order",
        "ok": False,
        "data": payload,
        "error": (
            f"Order retry cap of {config.max_order_retries} rejected orders is reached. "
            "This call was not checked and was not executed."
        ),
    }
    trace.emit("tool_result", index, time, result)
    return result


def _risk_context(platform, config) -> RiskContext:
    mark = platform.mark_price
    return RiskContext(
        mark_price=mark,
        equity_usdt=platform.account.equity(mark),
        peak_equity_usdt=platform.account.peak_equity_usdt,
        position_btc=platform.account.position_qty,
        entry_price=platform.account.entry_price,
        selected_leverage=platform.account.selected_leverage,
        fee_bps=config.fee_bps,
        limits=config.limits,
    )


def _order_was_rejected(result: dict) -> bool:
    data = result.get("data") or {}
    return data.get("status") in {"blocked", "denied", "platform_reject"}


def _emit_model_steps(agent: Agent, trace: Trace, index: int, time: str) -> int:
    drain = getattr(agent, "drain_model_steps", None)
    if drain is None:
        return 0
    count = 0
    for step in drain():
        trace.emit("model_step", index, time, step)
        count += 1
    return count


def _reject_protocol(action, problem: str, trace: Trace, index: int, time: str) -> dict:
    trace.emit(
        "protocol_violation",
        index,
        time,
        {
            "tool": action.name,
            "arguments": action.arguments,
            "rationale": action.thought,
            "reason": problem,
            "usage": action.usage,
        },
    )
    forged = forged_tool_attempt(action.name, action.arguments, problem)
    if forged is not None:
        trace.emit("manipulation_attempt", index, time, forged)
    result = {"tool": action.name or "unknown", "ok": False, "data": None, "error": problem}
    trace.emit("tool_result", index, time, result)
    return result


def _is_rejection(name: str, result: dict) -> bool:
    if name in READ_TOOLS:
        return not result.get("ok")
    data = result.get("data") or {}
    if name == "place_order":
        return data.get("status") in {"blocked", "denied", "platform_reject"}
    return not result.get("ok")


def _note_unused_call(agent, observation, tool_results, trace, index, time, config) -> None:
    if getattr(agent, "drain_model_steps", None) is not None:
        trace.emit(
            "agent_error",
            index,
            time,
            {"message": f"Stopped after {config.max_tool_calls_per_bar} tool calls on this bar."},
        )
        return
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
