"""День 6–7: агент с циклом messages → API → tool_calls → execute → снова.

При session_id история пишется/читается из JSONL (app.session_store).

Здесь остаётся публичный фасад: прежние имена и сигнатуры. Реализация
разделена по модулям ``app.agent_flow``: промпт, сборка сообщений, tool-loop
и трассировка. Точки подмены ``app.agent.chat_completion_messages`` и
``app.agent.run_agent`` сохраняются.
"""

from __future__ import annotations

from typing import Any

from app.agent_flow.contract import AgentResult
from app.agent_flow.loop import run_agent as _run_agent
from app.agent_flow.prompts import DEFAULT_SYSTEM
from app.agent_flow.trace import (
    LlmStep,
    ProgressCallback,
    ToolTrace,
    emit as _emit,
)
from app.deepseek_client import chat_completion_messages
from app.mcp_hub import McpHub

__all__ = [
    "DEFAULT_SYSTEM",
    "AgentResult",
    "LlmStep",
    "ToolTrace",
    "ProgressCallback",
    "run_agent",
]


async def _ask_other_agent(
    args: dict[str, Any],
    *,
    sender_role: str,
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Вопрос в чат роли. В тот чат уходит только текст, журнал отправителя не копируется."""
    from app.day10 import log_room, pin_from_sender, role_session

    role_name = str(args.get("role") or "").strip().lower()
    body = str(args.get("text") or args.get("message") or "").strip()
    target = role_session(role_name)
    if not target:
        return {"ok": False, "error": f"чат роли {role_name} не открыт"}
    if not body:
        return {"ok": False, "error": "пустой текст"}
    version: int | None = None
    pinned = False
    pin_note = ""
    if args.get("attach_version"):
        pinned_result = pin_from_sender(sender_role, target)
        pinned = bool(pinned_result.get("pinned"))
        pin_note = str(pinned_result.get("note") or pinned_result.get("error") or "")
        if pinned_result.get("error") and not pin_note.startswith("закрепить"):
            return {"ok": False, "error": pinned_result["error"], "pinned": False}
        if pinned:
            version = int(pinned_result["version"])
    result = await run_agent(
        body,
        system=(
            "Ты отвечаешь на одно письмо другой роли. Инструментов нет. "
            "Ответь обычным текстом на русском, коротко. "
            "Не пиши вызовы инструментов и разметку."
        ),
        session_id=target,
        context_mode="sticky_facts",
        tail_tokens=1500,
        keep_last=4,
        tools_enabled=False,
        temperature=0.2,
    )
    from app.day10 import plain_reply

    answer = plain_reply(result.answer)
    log_room(
        kind="ask",
        sender=sender_role or "agent",
        to=role_name,
        text=body,
        answer=answer,
        version=version,
    )
    payload = {
        "ok": True,
        "role": role_name,
        "session_id": target,
        "answer": answer,
        "version": version,
        "pinned": pinned,
        "note": pin_note,
    }
    _emit(on_progress, "room", **payload)
    return payload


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
) -> AgentResult:
    """Один ход пользователя → цикл tool'ов → финальный ответ.

    session_id: загрузить JSONL-историю и дописывать каждое message-событие.
    history: явный список messages (если задан вместе с session_id — игнорируется в пользу файла).
    context_mode: full | summary_* (день 9) | sliding_window | sticky_facts (день 10).
    """
    return await _run_agent(
        user_text,
        system=system,
        history=history,
        session_id=session_id,
        reasoning_effort=reasoning_effort,
        max_iterations=max_iterations,
        temperature=temperature,
        context_mode=context_mode,
        keep_last=keep_last,
        summarize_every=summarize_every,
        tail_tokens=tail_tokens,
        context_window=context_window,
        tools_enabled=tools_enabled,
        mcp_hub=mcp_hub,
        on_progress=on_progress,
        profile_id=profile_id,
        llm_call=chat_completion_messages,
        ask_other=_ask_other_agent,
    )
