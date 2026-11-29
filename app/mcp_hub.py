"""День 16: клиент к готовым MCP-серверам и сборка массива tools.

Серверы не реализуются здесь. filesystem и git — публичные stdio-серверы
npm. Почта — HTTP-сервер Яндекс 360. Токен в код не пишется.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.tools import execute_tool

ROOT = Path(__file__).resolve().parents[1]

YANDEX_MAIL_MCP_URL = "https://mcp.360.yandex.net/v1/mail/mcp"
YANDEX_MAIL_OAUTH_ENV = "YANDEX_360_MAIL_OAUTH_TOKEN"

# 2.4.0 этого пакета требует Node 24. 2026.1.14 — тот же сервер, без этого порога.
FILESYSTEM_NPM = "@modelcontextprotocol/server-filesystem@2026.1.14"

# Префикс пути к источнику схемы. Ставится только второй схеме с тем же сырым именем.
SOURCE_PREFIX = {
    "local": "local_",
    "filesystem": "filesystem_",
    "git": "git_",
    "yandex_mail": "yandex-mail_",
    "transactions": "transactions_",
}

SERVER_IDS = ("filesystem", "git", "yandex_mail", "transactions")
TOOL_TIMEOUT_S = 10.0

# DeepSeek принимает в function.name только этот набор. Точка почтового имени сюда не входит.
_MODEL_NAME_BAD = re.compile(r"[^a-zA-Z0-9_-]")


def model_tool_name(raw_name: str) -> str:
    """Имя для массива tools. Сырое имя сервера не меняется."""
    return _MODEL_NAME_BAD.sub("_", raw_name)


# Простое чтение закреплённых версий: в массив, вызов без отдельного подтверждения.
READ_NAMES = frozenset({
    "read_text_file",
    "read_media_file",
    "read_multiple_files",
    "list_directory",
    "list_directory_with_sizes",
    "directory_tree",
    "search_files",
    "get_file_info",
    "list_allowed_directories",
    "git_status",
    "git_diff_unstaged",
    "git_diff_staged",
    "git_diff",
    "git_log",
    "git_show",
    "git_branch",
    "git_remote",
    "mail.list_folders",
    "mail.list_labels",
    "mail.search_messages",
    "mail.list_messages_in_folder",
    "mail.list_messages_by_label",
    "mail.get_message",
    "mail.read_message",
    "daily_turnover",
    "period_report",
    "search_transactions",
})

# В массив не входят. summarize_transactions и save_report — внутренние шаги пайплайна.
BLOCK_NAMES = frozenset({
    "move_file",
    "git_push",
    "summarize_transactions",
    "save_report",
})

# Композитный инструмент: одна строка подтверждения на всю цепочку.
PIPELINE_TOOL = "run_report_pipeline"

# Одна реплика y на последовательную серию. git_reset и git_merge сюда не входят.
GIT_SERIES = frozenset({"git_add", "git_commit", "git_create_branch", "git_checkout"})

# Если у схемы с подтверждением нет описания в списке сервера, текст берётся отсюда один раз.
CONFIRM_TEXT = {
    "edit_file": "Меняет содержимое файла. После применения файл на диске другой.",
    "write_file": "Записывает файл. После применения на диске лежит записанное содержимое.",
    "create_directory": "Создаёт каталог. После применения каталог есть на диске.",
    "git_reset": "Снимает из индекса то, что было добавлено. Это не откат коммитов.",
    "git_merge": "Сливает другую ветку в текущую. После применения состав ветки другой.",
    "git_add": "Добавляет файлы в индекс. После применения они подготовлены к коммиту.",
    "git_commit": "Создаёт коммит из индекса. После применения в истории репозитория новый коммит.",
    "git_create_branch": "Создаёт ветку. После применения ветка есть в репозитории.",
    "git_checkout": "Переключает ветку. После применения текущая ветка другая.",
    "mail.create_draft": "Создаёт черновик письма. После применения черновик лежит в почте.",
    "mail.update_draft": "Изменяет черновик письма. После применения текст черновика другой.",
    "mail.move_messages": "Перемещает письма между папками. После применения письма в другой папке.",
    "mail.add_message_labels": "Добавляет метки письмам. После применения метки стоят на письмах.",
    "mail.remove_message_labels": "Снимает метки с писем. После применения этих меток на письмах нет.",
    "mail.delete_message": "Переносит письмо в Корзину.",
}


def mcp_admission(raw_name: str) -> str:
    """read — в массив без подтверждения; block — не в массив; confirm — в массив и ждёт y."""
    if raw_name in BLOCK_NAMES:
        return "block"
    if raw_name in READ_NAMES:
        return "read"
    return "confirm"


def confirmation_description(raw_name: str, server_description: str) -> str:
    text = (server_description or "").strip()
    if text:
        return text
    return CONFIRM_TEXT.get(raw_name) or (
        "Это не чтение: вызов меняет данные на сервере. Без подтверждения он не выполняется."
    )


def confirmation_line(
    raw_name: str, description: str, arguments: dict[str, Any]
) -> str:
    """Текст строки подтверждения. Для пайплайна — по аргументам: период и путь .md."""
    if raw_name != PIPELINE_TOOL:
        return description
    date_from = str(arguments.get("date_from") or "").strip() or "?"
    date_to = str(arguments.get("date_to") or "").strip() or "?"
    try:
        from app.transactions_server import report_rel_path

        path = report_rel_path(date_from, date_to)
    except Exception:  # noqa: BLE001
        path = "data/day19/report-<date_from>_<date_to>.md"
    return (
        f"запустить цепочку отчёта: чтение проводок с {date_from} по {date_to}, "
        f"сводка по типам, запись файла {path}"
    )


@dataclass(frozen=True)
class ToolBinding:
    kind: str
    raw_name: str
    server_id: str
    needs_confirm: bool = False
    description: str = ""


class CallGate:
    """Строка подтверждения и одна реплика y на серию git_add/commit/create_branch/checkout."""

    def __init__(self) -> None:
        self.series_open = False

    async def permit(
        self,
        raw_name: str,
        description: str,
        arguments: dict[str, Any] | None = None,
    ) -> bool:
        if raw_name in GIT_SERIES and self.series_open:
            return True
        line = f"Подтверждение: {confirmation_line(raw_name, description, arguments or {})}. y/n?"
        answer = await self._read_answer(line)
        allowed = answer == "y"
        if allowed and raw_name in GIT_SERIES:
            self.series_open = True
        return allowed

    async def _read_answer(self, line: str) -> str:
        write_stdout(line)
        return (await asyncio.to_thread(read_confirmation_line)).strip()


@dataclass
class ServerTools:
    server_id: str
    connected: bool
    detail: str
    tools: list[dict[str, Any]]


def read_confirmation_line() -> str:
    """Ответ y/n из терминала процесса uvicorn.

    stdin этого процесса часто уже закрыт, и readline возвращает пустую строку,
    не дожидаясь ввода. На Windows тогда читаем консоль окна напрямую.
    """
    stream = sys.stdin
    if stream is not None and getattr(stream, "isatty", lambda: False)():
        return stream.readline()
    if sys.platform == "win32":
        with open("CONIN$", "r", encoding="utf-8", errors="replace") as console:
            return console.readline()
    if stream is None:
        return ""
    return stream.readline()


def write_stdout(text: str) -> None:
    """След в терминал той команды, что в сценарии, без PYTHONIOENCODING.

    Кодовая страница консоли Windows не вмещает кириллицу следа и роняет запрос
    с charmap. Перед печатью поток и консоль переводятся на UTF-8.
    """
    _prepare_stdio()
    print(text, flush=True)


def _prepare_stdio() -> None:
    if getattr(_prepare_stdio, "done", False):
        return
    if sys.platform == "win32":
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except OSError:
            pass
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="strict")
        except (OSError, ValueError):
            pass
    _prepare_stdio.done = True


def emit_trace(title: str, body: str) -> None:
    write_stdout(f"\n=== {title} ===\n{body}")


def mail_http_client(token: str) -> Any:
    """HTTP-клиент почты. Заголовок как в документации Яндекс 360."""
    import httpx2

    return httpx2.AsyncClient(
        headers={"Authorization": f"OAuth {token}"},
        timeout=httpx2.Timeout(30.0, read=300.0),
    )


def _safe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    token = os.getenv(YANDEX_MAIL_OAUTH_ENV, "").strip()
    if token:
        text = text.replace(token, "***")
    return text


def _tool_record(tool: Any) -> dict[str, Any]:
    data = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
    schema = data.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {
        "name": str(data.get("name") or ""),
        "description": str(data.get("description") or ""),
        "inputSchema": schema,
    }


def schema_from_server_tool(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": record["name"],
            "description": record.get("description") or "",
            "parameters": record.get("inputSchema") or {"type": "object", "properties": {}},
        },
    }


def merge_tool_schemas(
    local_schemas: list[dict[str, Any]],
    servers: list[ServerTools],
) -> tuple[list[dict[str, Any]], dict[str, ToolBinding]]:
    """Все схемы реестра, затем схемы списков серверов.

    Сырое имя, которое уже лежит в массиве, не заменяется.
    Вторая схема остаётся под именем с префиксом своего источника.
    """
    tools: list[dict[str, Any]] = []
    occupied: set[str] = set()
    bindings: dict[str, ToolBinding] = {}

    def place(
        schema: dict[str, Any],
        source_id: str,
        raw_name: str,
        kind: str,
        *,
        needs_confirm: bool = False,
        description: str = "",
    ) -> None:
        function = dict(schema.get("function") or {})
        visible = model_tool_name(raw_name)
        exposed = visible
        if exposed in occupied:
            prefix = SOURCE_PREFIX[source_id]
            exposed = f"{prefix}{visible}"
            n = 2
            while exposed in occupied:
                exposed = f"{prefix}{visible}_{n}"
                n += 1
        function["name"] = exposed
        if needs_confirm:
            function["description"] = description
        tools.append({"type": schema.get("type") or "function", "function": function})
        occupied.add(exposed)
        bindings[exposed] = ToolBinding(
            kind=kind,
            raw_name=raw_name,
            server_id=source_id,
            needs_confirm=needs_confirm,
            description=description,
        )

    for schema in local_schemas:
        raw_name = str((schema.get("function") or {}).get("name") or "")
        place(schema, "local", raw_name, "local")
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
                server.server_id,
                raw_name,
                "mcp",
                needs_confirm=needs_confirm,
                description=description,
            )
    return tools, bindings


def _pipeline_envelope(data: dict[str, Any]) -> dict[str, Any] | None:
    """Конверт пайплайна из текстового content результата MCP."""
    content = data.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        text = item.get("text")
        if not isinstance(text, str):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "status" in parsed and "steps" in parsed:
            return parsed
    return None


def _strip_report(data: dict[str, Any]) -> dict[str, Any]:
    """Копия результата без полного report: в след уходит только конверт."""
    stripped = json.loads(json.dumps(data, ensure_ascii=False))
    for item in stripped.get("content") or []:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        try:
            parsed = json.loads(item.get("text") or "")
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(parsed, dict) and "report" in parsed:
            parsed.pop("report", None)
            item["text"] = json.dumps(parsed, ensure_ascii=False)
    return stripped


def _trace_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def pipeline_trace_body(envelope: dict[str, Any]) -> str:
    lines = [
        f"status: {_trace_value(envelope.get('status'))}",
        f"completed: {_trace_value(envelope.get('completed'))}",
        f"failed_step: {_trace_value(envelope.get('failed_step'))}",
        f"code: {_trace_value(envelope.get('code'))}",
        f"saved: {_trace_value(envelope.get('saved'))}",
        f"count: {_trace_value(envelope.get('count'))}",
        f"bytes: {_trace_value(envelope.get('bytes'))}",
        f"checksum: {_trace_value(envelope.get('checksum'))}",
        f"path: {_trace_value(envelope.get('path'))}",
        "steps:",
    ]
    for step in envelope.get("steps") or []:
        if not isinstance(step, dict):
            continue
        detail = []
        if "count" in step:
            detail.append(f"count={_trace_value(step.get('count'))}")
        if "bytes" in step:
            detail.append(f"bytes={_trace_value(step.get('bytes'))}")
        if step.get("error"):
            detail.append(f"error={step['error']}")
        tail = f" {' '.join(detail)}" if detail else ""
        lines.append(
            f"  {_trace_value(step.get('step'))} {_trace_value(step.get('status'))}{tail}"
        )
    return "\n".join(lines)


class McpHub:
    """Три соединения: filesystem, git, Яндекс Почта. Список снимается с сервера."""

    def __init__(self) -> None:
        self.servers: list[ServerTools] = []
        self._clients: dict[str, Any] = {}
        self._stack: AsyncExitStack | None = None

    async def open(self) -> None:
        try:
            self._sdk = _load_sdk()
        except Exception as exc:  # noqa: BLE001
            detail = _safe_error(exc)
            for server_id in SERVER_IDS:
                emit_trace(f"mcp-connect {server_id}", f"не установлено: {detail}")
                emit_trace(f"mcp-list {server_id}", "список не получен: соединение не установлено")
                self.servers.append(
                    ServerTools(server_id=server_id, connected=False, detail=detail, tools=[])
                )
            return
        self._stack = AsyncExitStack()
        await self._stack.__aenter__()
        opened: list[tuple[str, Client | None]] = []
        for server_id in SERVER_IDS:
            client, detail = await self._connect(server_id)
            connected = client is not None
            if connected and server_id == "transactions":
                note = str(getattr(client, "instructions", "") or "").strip()
                connect_body = "установлено" if not note else f"установлено\n{note}"
            else:
                connect_body = "установлено" if connected else f"не установлено: {detail}"
            emit_trace(f"mcp-connect {server_id}", connect_body)
            self.servers.append(
                ServerTools(server_id=server_id, connected=connected, detail=detail, tools=[])
            )
            opened.append((server_id, client))
        by_id = {item.server_id: item for item in self.servers}
        for server_id, client in opened:
            if client is None:
                emit_trace(
                    f"mcp-list {server_id}",
                    "список не получен: соединение не установлено",
                )
                continue
            try:
                records = await self._list_tools(client)
            except Exception as exc:  # noqa: BLE001
                emit_trace(f"mcp-list {server_id}", f"список не получен: {_safe_error(exc)}")
                by_id[server_id].connected = False
                by_id[server_id].detail = _safe_error(exc)
                continue
            by_id[server_id].tools = records
            self._clients[server_id] = client
            emit_trace(
                f"mcp-list {server_id}",
                json.dumps(records, ensure_ascii=False),
            )

    async def close(self) -> None:
        stack = self._stack
        self._stack = None
        self._clients.clear()
        if stack is not None:
            await stack.aclose()

    async def call(self, server_id: str, raw_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        client = self._clients.get(server_id)
        if client is None:
            return {
                "ok": False,
                "error": "соединение не установлено",
                "server": server_id,
                "tool": raw_name,
            }
        try:
            if server_id == "transactions":
                result = await asyncio.wait_for(
                    client.call_tool(raw_name, arguments),
                    timeout=TOOL_TIMEOUT_S,
                )
            else:
                result = await client.call_tool(raw_name, arguments)
            data = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        except TimeoutError:
            data = {"isError": True, "content": [{"type": "text", "text": "таймаут"}]}
        except Exception as exc:  # noqa: BLE001
            data = {"isError": True, "content": [{"type": "text", "text": _safe_error(exc)}]}
        payload = {"ok": not bool(data.get("isError")), "result": data}
        if server_id == "transactions":
            envelope = _pipeline_envelope(data) if raw_name == PIPELINE_TOOL else None
            trace_data = _strip_report(data) if envelope is not None else data
            emit_trace(
                "mcp-call transactions",
                json.dumps({"name": raw_name, "result": trace_data}, ensure_ascii=False),
            )
            if envelope is not None:
                emit_trace("day19-pipeline", pipeline_trace_body(envelope))
        return payload

    async def _connect(self, server_id: str) -> tuple[Client | None, str]:
        try:
            if server_id == "yandex_mail":
                return await self._connect_mail()
            return await self._connect_stdio(server_id), "установлено"
        except Exception as exc:  # noqa: BLE001
            return None, _safe_error(exc)

    async def _connect_mail(self) -> tuple[Client | None, str]:
        token = os.getenv(YANDEX_MAIL_OAUTH_ENV, "").strip()
        if not token:
            return None, "нет токена"
        assert self._stack is not None
        _httpx2, Client, _stdio, streamable_http_client = self._sdk
        http_client = await self._stack.enter_async_context(mail_http_client(token))
        transport = streamable_http_client(YANDEX_MAIL_MCP_URL, http_client=http_client)
        client = await self._stack.enter_async_context(Client(transport))
        return client, "установлено"

    async def _connect_stdio(self, server_id: str) -> Client:
        assert self._stack is not None
        _httpx2, Client, StdioServerParameters, _http = self._sdk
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
        return await self._stack.enter_async_context(Client(params))

    async def _list_tools(self, client: Any) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page = await client.list_tools(cursor=cursor)
            records.extend(_tool_record(tool) for tool in page.tools)
            cursor = page.next_cursor
            if not cursor:
                return records


def _load_sdk() -> tuple[Any, Any, Any, Any]:
    import httpx2
    from mcp import Client, StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client

    return httpx2, Client, StdioServerParameters, streamable_http_client


async def execute_named_tool(
    name: str,
    arguments: dict[str, Any],
    bindings: dict[str, ToolBinding],
    hub: McpHub | None,
    gate: CallGate | None = None,
) -> dict[str, Any]:
    """Имя из ответа модели: реестр дня 6 локально, имя списка MCP — через сервер.

    Имя с подтверждением на сервер не уходит, пока ответ на строку не `y`.
    Заблокированное имя в bindings нет, на сервер оно не вызывается.
    """
    binding = bindings.get(name)
    if binding is None or binding.kind == "local":
        raw_name = binding.raw_name if binding is not None else name
        return execute_tool(raw_name, arguments)
    if binding.needs_confirm:
        allowed = await (gate or CallGate()).permit(
            binding.raw_name, binding.description, arguments
        )
        if not allowed:
            return {"ok": False, "error": "вызов не разрешён", "tool": name}
    if hub is None:
        return {"ok": False, "error": "соединение не установлено", "tool": name}
    return await hub.call(binding.server_id, binding.raw_name, arguments)
