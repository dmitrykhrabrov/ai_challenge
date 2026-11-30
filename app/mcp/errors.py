"""Структурированный конверт ошибок MCP-вызова.

Один формат отказа для модели и следов: ``ok``, ``error_kind``, ``server``,
``tool``, ``raw_name``, ``executed``, ``effects``, ``message``.
"""

from __future__ import annotations

import os
from typing import Any

from app.mcp.names import YANDEX_MAIL_OAUTH_ENV

NOTE_REASON_LIMIT = 160

ERROR_KINDS = frozenset({
    "server_unavailable",
    "tool_error",
    "timeout",
    "unknown_tool",
    "not_allowed",
})


def error_envelope(
    error_kind: str,
    *,
    server: str | None = None,
    tool: str | None = None,
    raw_name: str | None = None,
    executed: bool | str = False,
    message: str = "",
) -> dict[str, Any]:
    """Структурированный отказ MCP-вызова вместо {"ok": false, "result": {...}}."""
    if error_kind not in ERROR_KINDS:
        raise ValueError(f"неизвестный error_kind: {error_kind}")
    return {
        "ok": False,
        "error_kind": error_kind,
        "server": server,
        "tool": tool,
        "raw_name": raw_name,
        "executed": executed,
        "effects": [],
        "message": one_line(mask_secrets(message)),
    }


def mask_secrets(text: str) -> str:
    token = os.getenv(YANDEX_MAIL_OAUTH_ENV, "").strip()
    if token:
        text = text.replace(token, "***")
    return text


def one_line(text: str, limit: int = NOTE_REASON_LIMIT) -> str:
    line = " ".join(str(text or "").split())
    if len(line) > limit:
        line = line[: limit - 1] + "…"
    return line


def safe_error(exc: BaseException) -> str:
    return one_line(mask_secrets(f"{type(exc).__name__}: {exc}"))


def result_text(data: dict[str, Any]) -> str:
    """Текст ошибки инструмента из content результата MCP."""
    for item in data.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text") or "").strip()
            if text:
                return text
    return ""
