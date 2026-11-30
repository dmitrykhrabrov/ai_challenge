"""Имена MCP-серверов и инструментов для массива tools модели.

Префикс сервера ставится всегда, сырое имя сервера не меняется. Таблица
префиксов и правила замены символов — публичный контракт ``app.mcp_hub``.
"""

from __future__ import annotations

import re
from typing import Any

YANDEX_MAIL_MCP_URL = "https://mcp.360.yandex.net/v1/mail/mcp"
YANDEX_MAIL_OAUTH_ENV = "YANDEX_360_MAIL_OAUTH_TOKEN"

# Префикс сервера из таблицы соединений. Ставится всегда, порядок серверов на имя не влияет.
SOURCE_PREFIX = {
    "local": "local_",
    "filesystem": "filesystem_",
    "git": "git_",
    "yandex_mail": "yandex-mail_",
    "transactions": "transactions_",
}

SERVER_IDS = ("filesystem", "git", "yandex_mail", "transactions")

# DeepSeek принимает в function.name только этот набор. Точка почтового имени сюда не входит.
_MODEL_NAME_BAD = re.compile(r"[^a-zA-Z0-9_-]")
_MODEL_NAME_OK = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def model_tool_name(raw_name: str) -> str:
    """Имя для массива tools. Сырое имя сервера не меняется."""
    return _MODEL_NAME_BAD.sub("_", raw_name)


def is_valid_model_name(name: str) -> bool:
    """Укладывается ли видимое имя в ограничения function.name."""
    return bool(_MODEL_NAME_OK.fullmatch(name))


def server_prefix(server_id: str) -> str:
    """Префикс из таблицы соединений. Новый сервер получает его без отдельной ветки."""
    prefix = SOURCE_PREFIX.get(server_id)
    if prefix:
        return prefix
    return model_tool_name(server_id) + "_"


def visible_tool_name(server_id: str, raw_name: str) -> str:
    """Видимое имя MCP-инструмента: префикс сервера плюс сырое имя после замены."""
    return f"{server_prefix(server_id)}{model_tool_name(raw_name)}"


def server_for_visible(name: str) -> tuple[str, str] | None:
    """Обратный разбор: сервер по префиксу имени и остаток (видимое сырое имя)."""
    matches = [
        (server_id, server_prefix(server_id))
        for server_id in SERVER_IDS
        if name.startswith(server_prefix(server_id))
    ]
    if not matches:
        return None
    server_id, prefix = max(matches, key=lambda item: len(item[1]))
    return server_id, name[len(prefix):]


def schema_from_server_tool(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": record["name"],
            "description": record.get("description") or "",
            "parameters": record.get("inputSchema") or {"type": "object", "properties": {}},
        },
    }
