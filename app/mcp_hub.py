"""День 16: клиент к готовым MCP-серверам и сборка массива tools.

Серверы не реализуются здесь. filesystem и git — публичные stdio-серверы
npm. Почта — HTTP-сервер Яндекс 360. Токен в код не пишется.

Модуль остаётся публичным фасадом: прежние имена и формат следов сохранены.
Реализация разделена по ``app.mcp``: имена, политика допуска, реестр,
lifecycle, ошибки, следы, SDK-адаптер и диспетчеризация.
"""

from __future__ import annotations

from app.mcp.client import (
    FILESYSTEM_NPM,
    NO_TOKEN_REASON,
    ROOT,
    Runtime,
    ServerNotStarted,
    mail_http_client,
)
from app.mcp.console import _prepare_stdio, read_confirmation_line, write_stdout
from app.mcp.errors import (
    ERROR_KINDS,
    NOTE_REASON_LIMIT,
    error_envelope,
    mask_secrets,
    one_line,
    result_text,
    safe_error,
)
from app.mcp.gateway import _hub_available, _hub_reason, execute_named_tool
from app.mcp.hub import (
    DOWN_REASON,
    DOWN_SERVERS_ENV,
    LIST_TIMEOUT_S,
    OPEN_TIMEOUT_S,
    TOOL_TIMEOUT_S,
    McpHub,
    down_server_ids,
)
from app.mcp.names import (
    SERVER_IDS,
    SOURCE_PREFIX,
    YANDEX_MAIL_MCP_URL,
    YANDEX_MAIL_OAUTH_ENV,
    is_valid_model_name,
    model_tool_name,
    schema_from_server_tool,
    server_for_visible,
    server_prefix,
    visible_tool_name,
)
from app.mcp.policy import (
    BLOCK_NAMES,
    CONFIRM_AUTO_Y,
    CONFIRM_ENV,
    CONFIRM_TEXT,
    GIT_SERIES,
    PIPELINE_TOOL,
    READ_NAMES,
    CallGate,
    confirmation_description,
    confirmation_line,
    mcp_admission,
)
from app.mcp.registry import (
    NOTE_LIMIT,
    NOTE_PREFIX,
    ServerTools,
    ToolBinding,
    merge_tool_schemas,
    servers_note,
)
from app.mcp.trace import (
    emit_trace,
    pipeline_envelope,
    pipeline_trace_body,
    strip_report,
    trace_value,
)

# Прежнее приватное имя runtime соединения.
_Runtime = Runtime

__all__ = [
    "ROOT",
    "YANDEX_MAIL_MCP_URL",
    "YANDEX_MAIL_OAUTH_ENV",
    "FILESYSTEM_NPM",
    "NO_TOKEN_REASON",
    "SOURCE_PREFIX",
    "SERVER_IDS",
    "TOOL_TIMEOUT_S",
    "OPEN_TIMEOUT_S",
    "LIST_TIMEOUT_S",
    "DOWN_SERVERS_ENV",
    "DOWN_REASON",
    "CONFIRM_ENV",
    "CONFIRM_AUTO_Y",
    "NOTE_PREFIX",
    "NOTE_LIMIT",
    "NOTE_REASON_LIMIT",
    "ERROR_KINDS",
    "READ_NAMES",
    "BLOCK_NAMES",
    "PIPELINE_TOOL",
    "GIT_SERIES",
    "CONFIRM_TEXT",
    "model_tool_name",
    "is_valid_model_name",
    "server_prefix",
    "visible_tool_name",
    "server_for_visible",
    "schema_from_server_tool",
    "error_envelope",
    "mask_secrets",
    "one_line",
    "safe_error",
    "result_text",
    "down_server_ids",
    "servers_note",
    "mcp_admission",
    "confirmation_description",
    "confirmation_line",
    "ToolBinding",
    "ServerTools",
    "ServerNotStarted",
    "CallGate",
    "McpHub",
    "merge_tool_schemas",
    "execute_named_tool",
    "read_confirmation_line",
    "write_stdout",
    "emit_trace",
    "mail_http_client",
]
