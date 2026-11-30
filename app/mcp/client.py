"""SDK-адаптер MCP: stdio/http-клиенты, список инструментов, runtime соединения.

Здесь сосредоточены команды процессов и ленивая загрузка ``mcp``/``httpx2``.
Lifecycle (задачи открытия и закрытия) остаётся в ``app.mcp.hub``.
"""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from app import config
from app.config import (
    MCP_FILESYSTEM_NPM as FILESYSTEM_NPM,
    ROOT,
)
from app.mcp.names import YANDEX_MAIL_MCP_URL

# 2.4.0 этого пакета требует Node 24. 2026.1.14 — тот же сервер, без этого порога.
# Значение живёт в app.config; имя оставлено прежним для app.mcp_hub.

NO_TOKEN_REASON = "нет токена"


class ServerNotStarted(Exception):
    """Соединение не начиналось: отключено переменной или нет токена."""


@dataclass
class Runtime:
    """Одно соединение: свой стек закрытия и своя задача открытия/остановки."""

    server_id: str
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    stack: AsyncExitStack | None = None
    client: Any = None
    records: list[dict[str, Any]] = field(default_factory=list)
    detail: str = ""
    connected: bool = False
    opened: bool = False
    closed: bool = False


def load_sdk() -> tuple[Any, Any, Any, Any]:
    import httpx2
    from mcp import Client, StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client

    return httpx2, Client, StdioServerParameters, streamable_http_client


def mail_http_client(token: str) -> Any:
    """HTTP-клиент почты. Заголовок как в документации Яндекс 360."""
    import httpx2

    return httpx2.AsyncClient(
        headers={"Authorization": f"OAuth {token}"},
        timeout=httpx2.Timeout(
            config.MCP_MAIL_HTTP_TIMEOUT_S,
            read=config.MCP_MAIL_HTTP_READ_TIMEOUT_S,
        ),
    )


def tool_record(tool: Any) -> dict[str, Any]:
    data = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
    schema = data.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {
        "name": str(data.get("name") or ""),
        "description": str(data.get("description") or ""),
        "inputSchema": schema,
    }


async def list_all_tools(client: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = await client.list_tools(cursor=cursor)
        records.extend(tool_record(tool) for tool in page.tools)
        cursor = page.next_cursor
        if not cursor:
            return records


async def create_client(
    sdk: tuple[Any, Any, Any, Any],
    server_id: str,
    stack: AsyncExitStack,
) -> Any:
    if server_id == "yandex_mail":
        return await connect_mail(sdk, stack)
    return await connect_stdio(sdk, server_id, stack)


async def connect_mail(
    sdk: tuple[Any, Any, Any, Any],
    stack: AsyncExitStack,
) -> Any:
    token = config.yandex_mail_oauth_token()
    if not token:
        raise ServerNotStarted(NO_TOKEN_REASON)
    _httpx2, Client, _stdio, streamable_http_client = sdk
    http_client = await stack.enter_async_context(mail_http_client(token))
    transport = streamable_http_client(YANDEX_MAIL_MCP_URL, http_client=http_client)
    return await stack.enter_async_context(Client(transport))


async def connect_stdio(
    sdk: tuple[Any, Any, Any, Any],
    server_id: str,
    stack: AsyncExitStack,
) -> Any:
    _httpx2, Client, StdioServerParameters, _http = sdk
    if server_id == "filesystem":
        params = StdioServerParameters(
            command="npx",
            args=["-y", FILESYSTEM_NPM, str(ROOT)],
            cwd=str(ROOT),
        )
    elif server_id == "transactions":
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.transactions_server"],
            cwd=str(ROOT),
            env=os.environ.copy(),
        )
    else:
        # Официальный сервер git ставится как python -m mcp_server_git.
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_server_git", "--repository", str(ROOT)],
            cwd=str(ROOT),
        )
    return await stack.enter_async_context(Client(params))
