"""Исполнение tool-вызовов модели.

Один батч из ответа LLM: разбор аргументов, переписывание по имени
инструмента, анти-повтор, подтверждение, вызов и запись tool-сообщений.
Порядок сообщений, события ``tool_call``/``tool_done`` и тексты остановки
сохраняются как в прежнем ``run_agent``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.agent_flow.trace import ProgressCallback, ToolTrace, emit, fingerprint
from app.mcp_hub import execute_named_tool

AskOtherAgent = Callable[..., Awaitable[dict[str, Any]]]
PersistCallback = Callable[[dict[str, Any]], None]


@dataclass
class ToolBatchOutcome:
    """Итог батча: либо все вызовы выполнены, либо сработал анти-повтор."""

    stopped: bool = False
    answer: str = ""


def decode_arguments(raw_args: Any) -> dict[str, Any]:
    """Аргументы tool-call: битый JSON или не-объект превращаются в ``{}``."""
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
    except json.JSONDecodeError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    return args


def rewrite_arguments(
    name: str,
    args: dict[str, Any],
    *,
    session_id: str | None,
    sender_role: str,
) -> dict[str, Any]:
    """Контекст вызова, который агент подставляет в известные инструменты."""
    if name == "session_usage" and session_id and not (
        isinstance(args.get("session_id"), str) and args["session_id"].strip()
    ):
        args = {**args, "session_id": session_id}
    if name == "save_memory":
        args = {
            "layer": args.get("layer"),
            "key": args.get("key"),
            "value": args.get("value"),
            "session_id": session_id or "",
            "role": sender_role,
        }
    if name == "save_profile":
        args = {
            "field": args.get("field"),
            "value": args.get("value"),
            "session_id": session_id or "",
        }
    return args


async def execute_tool_calls(
    tool_calls: list[dict[str, Any]],
    *,
    messages: list[dict[str, Any]],
    traces: list[ToolTrace],
    session_id: str | None,
    sender_role: str,
    bindings: dict[str, Any],
    mcp_hub: Any,
    gate: Any,
    on_progress: ProgressCallback | None,
    ask_other: AskOtherAgent,
    context_meta: dict[str, Any],
    outbound_text: str,
    same_counts: dict[str, int],
    max_same_calls: int,
    persist: PersistCallback,
) -> ToolBatchOutcome:
    """Выполнить все tool_calls по порядку; вернуть остановку анти-повтора."""
    for call in tool_calls:
        fn = call.get("function") or {}
        name = fn.get("name") or ""
        args = decode_arguments(fn.get("arguments") or "{}")

        fp = fingerprint(name, args)
        same_counts[fp] = same_counts.get(fp, 0) + 1
        if same_counts[fp] > max_same_calls:
            return ToolBatchOutcome(
                stopped=True,
                answer=(
                    f"Остановлено: tool `{name}` с теми же аргументами "
                    f"повторяется > {max_same_calls} раз."
                ),
            )

        args = rewrite_arguments(
            name,
            args,
            session_id=session_id,
            sender_role=sender_role,
        )
        emit(on_progress, "tool_call", name=name, arguments=args)
        t_tool = time.perf_counter()
        if name == "ask_agent":
            prior = context_meta.get("mail") or {}
            same = (
                str(args.get("role") or "").strip().lower() == str(prior.get("role") or "")
                and str(args.get("text") or "").strip() == outbound_text
            )
            if prior.get("ok") and same:
                result_payload = prior
            else:
                result_payload = await ask_other(
                    args,
                    sender_role=sender_role,
                    on_progress=on_progress,
                )
        else:
            result_payload = await execute_named_tool(name, args, bindings, mcp_hub, gate)
        tool_ms = (time.perf_counter() - t_tool) * 1000
        traces.append(
            ToolTrace(
                name=name,
                arguments=args,
                result=result_payload,
                duration_ms=tool_ms,
            )
        )
        ok = result_payload.get("ok")
        emit(
            on_progress,
            "tool_done",
            name=name,
            ok=ok,
            duration_ms=round(tool_ms),
        )
        tool_msg = {
            "role": "tool",
            "tool_call_id": call.get("id") or name,
            "name": name,
            "content": json.dumps(result_payload, ensure_ascii=False),
        }
        messages.append(tool_msg)
        persist(tool_msg)
    return ToolBatchOutcome()
