"""Диспетчеризация имени инструмента из ответа модели.

Локальный реестр выполняется на месте, имя MCP-списка — через хаб после
проверки доступности и подтверждения. Подмены другим сервером или локальным
инструментом нет.
"""

from __future__ import annotations

import inspect
from typing import Any

from app.mcp.errors import error_envelope
from app.mcp.hub import McpHub
from app.mcp.names import server_for_visible
from app.mcp.policy import CallGate
from app.mcp.registry import ToolBinding
from app.tools import execute_tool


def _hub_available(hub: McpHub | None, server_id: str) -> bool:
    if hub is None:
        return False
    checker = getattr(hub, "is_available", None)
    if callable(checker):
        return bool(checker(server_id))
    return True


def _hub_reason(hub: McpHub | None, server_id: str) -> str:
    if hub is None:
        return "соединение не установлено"
    reason = getattr(hub, "unavailable_reason", None)
    if callable(reason):
        return str(reason(server_id))
    return "соединение не установлено"


async def execute_named_tool(
    name: str,
    arguments: dict[str, Any],
    bindings: dict[str, ToolBinding],
    hub: McpHub | None,
    gate: Any = None,
) -> dict[str, Any]:
    """Имя из ответа модели: реестр дня 6 локально, имя списка MCP — через сервер.

    Доступность проверяется до строки подтверждения: у недоступного сервера
    строки нет, сразу server_unavailable и executed: false. Имя с известным
    префиксом недоступного сервера тоже даёт server_unavailable, а не
    unknown_tool. Подмены другим сервером или локальным инструментом нет.
    """
    binding = bindings.get(name)
    if binding is not None and binding.kind == "local":
        result = execute_tool(binding.raw_name, arguments)
        # День 21: search_documents — async-обработчик (asyncio.to_thread).
        if inspect.isawaitable(result):
            result = await result
        return result
    if binding is not None:
        server_id = binding.server_id
        if not _hub_available(hub, server_id):
            return error_envelope(
                "server_unavailable",
                server=server_id,
                tool=name,
                raw_name=binding.raw_name,
                executed=False,
                message=f"сервер {server_id} недоступен: {_hub_reason(hub, server_id)}",
            )
        if binding.needs_confirm:
            allowed = await (gate or CallGate()).permit(
                binding.raw_name, binding.description, arguments
            )
            if not allowed:
                return error_envelope(
                    "not_allowed",
                    server=server_id,
                    tool=name,
                    raw_name=binding.raw_name,
                    executed=False,
                    message="вызов не разрешён",
                )
        return await hub.call(  # type: ignore[union-attr]
            server_id,
            binding.raw_name,
            arguments,
        )
    parsed = server_for_visible(name)
    if parsed is not None:
        server_id, raw_name = parsed
        if not _hub_available(hub, server_id):
            return error_envelope(
                "server_unavailable",
                server=server_id,
                tool=name,
                raw_name=raw_name,
                executed=False,
                message=f"сервер {server_id} недоступен: {_hub_reason(hub, server_id)}",
            )
    return error_envelope(
        "unknown_tool",
        server=None,
        tool=name,
        raw_name=None,
        executed=False,
        message=f"неизвестный инструмент: {name}",
    )
