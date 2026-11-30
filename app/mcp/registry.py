"""Реестр MCP-серверов и сборка массива tools.

Все схемы локального реестра, затем схемы списков серверов в порядке таблицы.
Каждое MCP-имя всегда строится как префикс сервера плюс сырое имя: занятость
имени и порядок серверов на него не влияют. Коллизия или длина больше 64 —
отказ всей сборки, нумерации ``_2`` нет.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.mcp.errors import mask_secrets, one_line
from app.mcp.names import (
    is_valid_model_name,
    model_tool_name,
    schema_from_server_tool,
    visible_tool_name,
)
from app.mcp.policy import confirmation_description, mcp_admission

# Заметка о состоянии серверов в context окна модели.
NOTE_PREFIX = "MCP-серверы: "
NOTE_LIMIT = 500


@dataclass(frozen=True)
class ToolBinding:
    kind: str
    raw_name: str
    server_id: str
    needs_confirm: bool = False
    description: str = ""


@dataclass
class ServerTools:
    server_id: str
    connected: bool
    detail: str
    tools: list[dict[str, Any]]


def servers_note(servers: list[ServerTools]) -> str:
    """Строка заметки в порядке таблицы, не длиннее 500 символов."""
    parts: list[str] = []
    for server in servers:
        if server.connected:
            state = "работает"
        else:
            reason = one_line(mask_secrets(server.detail or "неизвестная причина"))
            state = f"недоступен — {reason}"
        parts.append(f"{server.server_id} — {state}")
    text = NOTE_PREFIX + "; ".join(parts) + "."
    if len(text) > NOTE_LIMIT:
        text = text[: NOTE_LIMIT - 1] + "…"
    return text


def merge_tool_schemas(
    local_schemas: list[dict[str, Any]],
    servers: list[ServerTools],
) -> tuple[list[dict[str, Any]], dict[str, ToolBinding]]:
    """Все схемы реестра, затем схемы списков серверов в порядке таблицы."""
    tools: list[dict[str, Any]] = []
    bindings: dict[str, ToolBinding] = {}
    conflicts: list[str] = []
    bad_names: list[str] = []

    def place(
        schema: dict[str, Any],
        visible: str,
        source_id: str,
        raw_name: str,
        kind: str,
        *,
        needs_confirm: bool = False,
        description: str = "",
    ) -> None:
        if not is_valid_model_name(visible):
            bad_names.append(visible)
            return
        if visible in bindings:
            conflicts.append(visible)
            return
        function = dict(schema.get("function") or {})
        function["name"] = visible
        if needs_confirm:
            function["description"] = description
        tools.append({"type": schema.get("type") or "function", "function": function})
        bindings[visible] = ToolBinding(
            kind=kind,
            raw_name=raw_name,
            server_id=source_id,
            needs_confirm=needs_confirm,
            description=description,
        )

    for schema in local_schemas:
        raw_name = str((schema.get("function") or {}).get("name") or "")
        place(schema, model_tool_name(raw_name), "local", raw_name, "local")
    for server in servers:
        if not server.connected:
            continue
        for record in server.tools:
            raw_name = record["name"]
            admission = mcp_admission(raw_name)
            if admission == "block":
                continue
            schema = schema_from_server_tool(record)
            needs_confirm = admission == "confirm"
            description = ""
            if needs_confirm:
                description = confirmation_description(raw_name, str(record.get("description") or ""))
                if not description.strip():
                    continue
            place(
                schema,
                visible_tool_name(server.server_id, raw_name),
                server.server_id,
                raw_name,
                "mcp",
                needs_confirm=needs_confirm,
                description=description,
            )
    problems: list[str] = []
    if conflicts:
        problems.append("коллизия имён: " + ", ".join(sorted(set(conflicts))))
    if bad_names:
        problems.append("имя не укладывается в 64 символа: " + ", ".join(sorted(set(bad_names))))
    if problems:
        raise ValueError("Сборка массива tools остановлена — " + "; ".join(problems))
    return tools, bindings
