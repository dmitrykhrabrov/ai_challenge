"""Агентский цикл: сессия, гейты, контекст, LLM ↔ tools, финал.

Публичный вход — ``app.agent.run_agent``: фасад передаёт сюда вызов LLM и
под-агента ``ask_agent``, поэтому прежние точки подмены (``app.agent.*``)
продолжают работать. Порядок гейтов, сообщений, событий и лимитов сохранён.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.agent_flow.contract import AgentResult
from app.agent_flow.messages import (
    assistant_for_history,
    history_messages,
    insert_note,
    plain_messages,
)
from app.agent_flow.prompts import DEFAULT_SYSTEM
from app.agent_flow.tools import AskOtherAgent, execute_tool_calls
from app.agent_flow.trace import (
    LlmStep,
    ProgressCallback,
    ToolTrace,
    emit,
    merge_usage,
    usage_dict,
)
from app.config import (
    AGENT_CONTEXT_MODE,
    AGENT_KEEP_LAST,
    AGENT_MAX_ITERATIONS,
    AGENT_MAX_SAME_TOOL_CALLS,
    AGENT_SUMMARIZE_EVERY,
    DEFAULT_REASONING_EFFORT,
    DEEPSEEK_MODEL,
    clamp_tape_window,
)
from app.context_compress import prepare_context_messages
from app.mcp_hub import CallGate, McpHub, merge_tool_schemas
from app.pricing import estimate_usage_cost
from app.usage_debug import log_llm_usage
from app import session_store
from app.tools import TOOL_SCHEMAS

LlmCall = Callable[..., Awaitable[dict[str, Any]]]


def _persist(
    session_id: str | None,
    message: dict[str, Any],
    *,
    model: str | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
) -> None:
    if not session_id:
        return
    session_store.append_message_event(
        session_id,
        message,
        model=model,
        finish_reason=finish_reason,
        usage=usage,
    )


async def run_agent(
    user_text: str,
    *,
    system: str | None = None,
    history: list[dict[str, Any]] | None = None,
    session_id: str | None = None,
    reasoning_effort: str | None = None,
    max_iterations: int | None = None,
    temperature: float | None = 0.2,
    context_mode: str | None = None,
    keep_last: int | None = None,
    summarize_every: int | None = None,
    tail_tokens: int | None = None,
    context_window: int | None = None,
    tools_enabled: bool = True,
    mcp_hub: McpHub | None = None,
    on_progress: ProgressCallback | None = None,
    profile_id: str | None = None,
    llm_call: LlmCall,
    ask_other: AskOtherAgent,
) -> AgentResult:
    """Один ход пользователя → цикл tool'ов → финальный ответ.

    session_id: загрузить JSONL-историю и дописывать каждое message-событие.
    history: явный список messages (если задан вместе с session_id — игнорируется в пользу файла).
    context_mode: full | summary_* (день 9) | sliding_window | sticky_facts (день 10).
    """
    effort = (reasoning_effort or DEFAULT_REASONING_EFFORT).strip().lower()
    tool_choice = "auto"
    wall0 = time.perf_counter()
    system_text = system or DEFAULT_SYSTEM
    mode = (context_mode if context_mode is not None else AGENT_CONTEXT_MODE) or "full"
    keep = AGENT_KEEP_LAST if keep_last is None else int(keep_last)
    every = AGENT_SUMMARIZE_EVERY if summarize_every is None else int(summarize_every)
    tape_window = clamp_tape_window(context_window)

    messages: list[dict[str, Any]] = []
    sender_role = ""
    outbound_text = ""
    context_meta: dict[str, Any] = {
        "mode": mode,
        "keep_last": keep,
        "summarize_every": every,
        "window": tape_window,
        "compressed": False,
    }

    user_msg = {"role": "user", "content": user_text}
    early_reply = ""
    early_reason = ""

    if session_id:
        session_store.ensure_session_start(
            session_id,
            system=system_text,
            model=DEEPSEEK_MODEL,
        )
        if profile_id is not None:
            from app.profile import bind_profile, unbind_profile

            if profile_id.strip():
                context_meta["profile_bind"] = bind_profile(session_id, profile_id)
            else:
                context_meta["profile_bind"] = unbind_profile(session_id)
        _persist(session_id, user_msg)
        from app.invariants import consider_invariant

        gate = consider_invariant(user_text)
        context_meta["invariant"] = {
            "key": gate.get("key") or "",
            "blocked": bool(gate.get("blocked")),
            "changed": bool(gate.get("changed")),
        }
        early_reply = str(gate.get("reply") or "")
        if early_reply:
            early_reason = "invariant"
        if not early_reply:
            from app.profile import consider_profile_turn

            learned = consider_profile_turn(session_id, user_text)
            context_meta["profile_id"] = learned.get("profile_id") or ""
            context_meta["profile_learned"] = learned.get("updated") or []
            context_meta["profile_action"] = learned.get("action") or ""
            early_reply = str(learned.get("reply") or "")
            if early_reply:
                early_reason = "profile_choice"
        if not early_reply:
            from app.contract_flow import handle_turn

            contract = handle_turn(session_id, user_text)
            context_meta["contract"] = contract
            early_reply = str(contract.get("reply") or "")
            if early_reply:
                early_reason = "contract_stage"
        if early_reply:
            _persist(session_id, {"role": "assistant", "content": early_reply})
            compress_usage_seed = {}
        from app.day10 import outbound_manager_ask, session_role

        sender_role = ""
        if not early_reply:
            sender_role = session_role(session_store.load_events(session_id))
        if not early_reply and tools_enabled:
            from app.day10 import apply_user_message

            side = apply_user_message(session_id, user_text)
            context_meta["published_version"] = side.get("published")
            context_meta["handoff"] = side.get("handoff")
            context_meta["task_closed"] = bool(side.get("task_closed"))
            if side.get("published") or side.get("handoff"):
                emit(on_progress, "room", kind="mail")
            ask_text = outbound_manager_ask(user_text)
            outbound_text = ask_text
            if ask_text and sender_role and sender_role != "manager":
                mail = await ask_other(
                    {"role": "manager", "text": ask_text},
                    sender_role=sender_role,
                    on_progress=on_progress,
                )
                context_meta["mail"] = mail
                if mail.get("ok") and mail.get("answer"):
                    _persist(
                        session_id,
                        {
                            "role": "user",
                            "content": "Ответ менеджера:\n" + str(mail["answer"]),
                        },
                    )
        if not early_reply:
            prepared = await prepare_context_messages(
                session_id,
                system_text=system_text,
                mode=mode,
                keep_last=keep,
                summarize_every=every,
                tail_tokens=tail_tokens,
                on_progress=on_progress,
                tools=TOOL_SCHEMAS if tools_enabled else None,
                window=tape_window,
            )
            messages = list(prepared.messages)
            context_meta.update(
                {
                    "mode": prepared.mode,
                    "compressed": prepared.compressed,
                    "covers_until_seq": prepared.covers_until_seq,
                    "raw_tail_count": prepared.raw_tail_count,
                    "uncovered_before": prepared.uncovered_before,
                    "summary_chars": len(prepared.summary_text or ""),
                    "layers": list(getattr(prepared, "layers", None) or []),
                    "facts_preview": prepared.summary_text or "",
                    "compress_duration_ms": round(prepared.compress_duration_ms),
                    "compress_chunk_msgs": prepared.compress_chunk_msgs,
                    "note": prepared.note,
                }
            )
            # SSE context_compress_start / context_compress уже из prepare_context_messages
            compress_usage_seed = dict(prepared.compress_usage or {})
    elif history:
        messages = history_messages(history, user_msg)
        compress_usage_seed = {}
    else:
        messages = plain_messages(system_text, user_msg)
        compress_usage_seed = {}

    limit = max_iterations or AGENT_MAX_ITERATIONS
    trace: list[ToolTrace] = []
    llm_steps: list[LlmStep] = []
    usage_total: dict[str, int] = {}
    same_counts: dict[str, int] = {}
    model_name: str | None = None
    model_time_ms = 0.0
    stopped = "final"
    merge_usage(usage_total, compress_usage_seed)

    def _finish(
        *,
        answer: str,
        iterations: int,
        stopped_reason: str,
    ) -> AgentResult:
        wall_ms = (time.perf_counter() - wall0) * 1000
        cost_total = estimate_usage_cost(usage_total, model=model_name)
        result = AgentResult(
            answer=answer,
            messages=messages,
            tool_trace=trace,
            llm_steps=llm_steps,
            iterations=iterations,
            stopped_reason=stopped_reason,
            model=model_name,
            usage_total=usage_total,
            model_time_ms=model_time_ms,
            wall_time_ms=wall_ms,
            cost_total=cost_total,
            session_id=session_id,
            context=context_meta,
        )
        emit(
            on_progress,
            "done",
            stopped_reason=stopped_reason,
            iterations=iterations,
            model=model_name,
            usage_total=usage_total,
            model_time_ms=round(model_time_ms),
            wall_time_ms=round(wall_ms),
            tools=len(trace),
            cost_total=cost_total,
            session_id=session_id,
            context=context_meta,
        )
        return result

    if early_reply:
        return _finish(
            answer=early_reply,
            iterations=0,
            stopped_reason=early_reason or "profile_choice",
        )

    gate = CallGate()
    request_tools = TOOL_SCHEMAS if tools_enabled else None
    bindings: dict[str, Any] = {}
    if tools_enabled:
        request_tools, bindings = merge_tool_schemas(
            TOOL_SCHEMAS, mcp_hub.servers if mcp_hub is not None else []
        )
    note_message: dict[str, Any] | None = None
    if tools_enabled and mcp_hub is not None and mcp_hub.servers:
        note_message = insert_note(messages, mcp_hub.servers_note())

    for iteration in range(1, limit + 1):
        if note_message is not None and mcp_hub is not None:
            note_message["content"] = mcp_hub.servers_note()
        emit(on_progress, "llm_start", iteration=iteration, phase="request")
        # отдать SSE до долгого HTTP, иначе UI зависает на «сжатие готово»
        await asyncio.sleep(0)
        t0 = time.perf_counter()
        raw = await llm_call(
            messages,
            tools=request_tools,
            tool_choice=tool_choice if tools_enabled else None,
            reasoning_effort=effort,
            temperature=temperature,
        )
        duration_ms = (time.perf_counter() - t0) * 1000
        model_time_ms += duration_ms
        model_name = raw.get("model") or model_name
        raw_usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else None
        log_llm_usage(
            raw_usage,
            source="agent",
            session_id=session_id or "",
            model=model_name,
            iteration=iteration,
            finish_reason=(raw.get("choices") or [{}])[0].get("finish_reason"),
            duration_ms=duration_ms,
        )
        step_usage = usage_dict(raw_usage)
        merge_usage(usage_total, raw_usage)

        choice = (raw.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        finish_reason = choice.get("finish_reason")
        tool_calls = msg.get("tool_calls") or []
        tool_names = [
            ((c.get("function") or {}).get("name") or "") for c in tool_calls
        ]

        step_kind = "tools" if tool_calls else "final"
        step_cost = estimate_usage_cost(step_usage, model=model_name)
        llm_steps.append(
            LlmStep(
                iteration=iteration,
                kind=step_kind,
                model=model_name,
                duration_ms=duration_ms,
                usage=step_usage,
                tool_names=[n for n in tool_names if n],
                cost=step_cost,
            )
        )
        emit(
            on_progress,
            "llm_done",
            iteration=iteration,
            step_kind=step_kind,
            model=model_name,
            duration_ms=round(duration_ms),
            usage=step_usage,
            tool_names=[n for n in tool_names if n],
            cost=step_cost,
        )

        assistant_msg = assistant_for_history(msg)
        messages.append(assistant_msg)
        _persist(
            session_id,
            assistant_msg,
            model=model_name,
            finish_reason=finish_reason,
            usage=step_usage,
        )

        if not tool_calls:
            answer = (msg.get("content") or "").strip()
            return _finish(
                answer=answer or "(пустой ответ модели)",
                iterations=iteration,
                stopped_reason="final",
            )

        batch = await execute_tool_calls(
            tool_calls,
            messages=messages,
            traces=trace,
            session_id=session_id,
            sender_role=sender_role,
            bindings=bindings,
            mcp_hub=mcp_hub,
            gate=gate,
            on_progress=on_progress,
            ask_other=ask_other,
            context_meta=context_meta,
            outbound_text=outbound_text,
            same_counts=same_counts,
            max_same_calls=AGENT_MAX_SAME_TOOL_CALLS,
            persist=lambda message: _persist(session_id, message),
        )
        if batch.stopped:
            return _finish(
                answer=batch.answer,
                iterations=iteration,
                stopped_reason="repeated_tool",
            )

        if iteration == limit:
            stopped = "max_iterations"

    return _finish(
        answer=(
            f"Достигнут лимит итераций ({limit}). "
            "Частичный контекст собран в tool_trace; финальный текст модель не успела отдать."
        ),
        iterations=limit,
        stopped_reason=stopped,
    )
