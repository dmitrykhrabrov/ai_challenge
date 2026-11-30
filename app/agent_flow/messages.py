"""Сборка messages для модели: system, заметка о MCP, история.

Заметка MCP вставляется после основного system и до первого user, в JSONL не
попадает. Порядок сообщений — поведение, замороженное characterization-тестом.
"""

from __future__ import annotations

from typing import Any


def insert_note(
    messages: list[dict[str, Any]],
    note: str,
) -> dict[str, Any] | None:
    """Заметка о серверах: после основного system и до первого user, не в JSONL."""
    if not note:
        return None
    message = {"role": "system", "content": note}
    index = next(
        (i for i, item in enumerate(messages) if item.get("role") == "system"),
        None,
    )
    if index is None:
        messages.insert(0, message)
    else:
        messages.insert(index + 1, message)
    return message


def assistant_for_history(msg: dict[str, Any]) -> dict[str, Any]:
    """Только поля, которые можно снова отправить в API (без reasoning_content)."""
    out: dict[str, Any] = {
        "role": "assistant",
        "content": msg.get("content"),
    }
    tool_calls = msg.get("tool_calls") or []
    if tool_calls:
        out["tool_calls"] = tool_calls
    return out


def history_messages(
    history: list[dict[str, Any]],
    user_msg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Явная история, затем текущий user."""
    messages = list(history)
    messages.append(user_msg)
    return messages


def plain_messages(
    system_text: str,
    user_msg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Один system и текущий user, когда истории нет."""
    return [
        {"role": "system", "content": system_text},
        user_msg,
    ]
