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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.tools import execute_tool

ROOT = Path(__file__).resolve().parents[1]

YANDEX_MAIL_MCP_URL = "https://mcp.360.yandex.net/v1/mail/mcp"
YANDEX_MAIL_OAUTH_ENV = "YANDEX_360_MAIL_OAUTH_TOKEN"

# 2.4.0 этого пакета требует Node 24. 2026.1.14 — тот же сервер, без этого порога.
FILESYSTEM_NPM = "@modelcontextprotocol/server-filesystem@2026.1.14"

# Префикс сервера из таблицы соединений. Ставится всегда, порядок серверов на имя не влияет.
SOURCE_PREFIX = {
    "local": "local_",
    "filesystem": "filesystem_",
    "git": "git_",
    "yandex_mail": "yandex-mail_",
    "transactions": "transactions_",
}

SERVER_IDS = ("filesystem", "git", "yandex_mail", "transactions")
TOOL_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 60.0
LIST_TIMEOUT_S = 60.0

# Отказ для проверки: сервер не поднимается, причина видна в заметке и в следе.
DOWN_SERVERS_ENV = "DAY20_DOWN_SERVERS"
DOWN_REASON = "отключён для проверки отказа"
NO_TOKEN_REASON = "нет токена"

# Тестовый хук подтверждения: auto-y подставляет ответ, не читая консоль.
CONFIRM_ENV = "DAY20_CONFIRM"
CONFIRM_AUTO_Y = "auto-y"

# Заметка о состоянии серверов в context окна модели.
NOTE_PREFIX = "MCP-серверы: "
NOTE_LIMIT = 500
NOTE_REASON_LIMIT = 160

ERROR_KINDS = frozenset({
    "server_unavailable",
    "tool_error",
    "timeout",
    "unknown_tool",
    "not_allowed",
})

# DeepSeek принимает в function.name только этот набор. Точка почтового имени сюда не входит.
_MODEL_NAME_BAD = re.compile(r"[^a-zA-Z0-9_-]")
_MODEL_NAME_OK = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def model_tool_name(raw_name: str) -> str:
    """Имя для массива tools. Сырое имя сервера не меняется."""
    return _MODEL_NAME_BAD.sub("_", raw_name)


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
        "message": _one_line(_mask_secrets(message)),
    }


def _mask_secrets(text: str) -> str:
    token = os.getenv(YANDEX_MAIL_OAUTH_ENV, "").strip()
    if token:
        text = text.replace(token, "***")
    return text


def _one_line(text: str, limit: int = NOTE_REASON_LIMIT) -> str:
    line = " ".join(str(text or "").split())
    if len(line) > limit:
        line = line[: limit - 1] + "…"
    return line


def down_server_ids() -> set[str]:
    """DAY20_DOWN_SERVERS читается при open(). Неизвестные id игнорируются."""
    raw = os.getenv(DOWN_SERVERS_ENV, "").strip()
    if not raw:
        return set()
    known = set(SERVER_IDS)
    return {item.strip() for item in raw.split(",") if item.strip() in known}


def servers_note(servers: list[ServerTools]) -> str:
    """Строка заметки в порядке таблицы, не длиннее 500 символов."""
    parts: list[str] = []
    for server in servers:
        if server.connected:
            state = "работает"
        else:
            reason = _one_line(_mask_secrets(server.detail or "неизвестная причина"))
            state = f"недоступен — {reason}"
        parts.append(f"{server.server_id} — {state}")
    text = NOTE_PREFIX + "; ".join(parts) + "."
    if len(text) > NOTE_LIMIT:
        text = text[: NOTE_LIMIT - 1] + "…"
    return text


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
        if os.getenv(CONFIRM_ENV, "").strip() == CONFIRM_AUTO_Y:
            return "y"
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
    return _one_line(_mask_secrets(f"{type(exc).__name__}: {exc}"))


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
    """Все схемы реестра, затем схемы списков серверов в порядке таблицы.

    Локальный реестр префикса не получает. Каждое MCP-имя всегда строится
    как префикс сервера плюс сырое имя: занятость имени и порядок серверов
    на него не влияют. Коллизия или длина больше 64 — отказ всей сборки,
    нумерации `_2` нет.
    """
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
        if not _MODEL_NAME_OK.fullmatch(visible):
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


def _result_text(data: dict[str, Any]) -> str:
    """Текст ошибки инструмента из content результата MCP."""
    for item in data.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text") or "").strip()
            if text:
                return text
    return ""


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


class ServerNotStarted(Exception):
    """Соединение не начиналось: отключено переменной или нет токена."""


@dataclass
class _Runtime:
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


class McpHub:
    """Четыре соединения из таблицы. Один хаб на процесс, открытие параллельное."""

    def __init__(self) -> None:
        self.servers: list[ServerTools] = []
        self._clients: dict[str, Any] = {}
        self._runtimes: dict[str, _Runtime] = {}
        self._sdk: Any = None
        self._closed = False

    def _load_sdk(self) -> Any:
        return _load_sdk()

    def server(self, server_id: str) -> ServerTools | None:
        return next((item for item in self.servers if item.server_id == server_id), None)

    def is_available(self, server_id: str) -> bool:
        entry = self.server(server_id)
        if entry is None:
            return server_id in self._clients
        return bool(entry.connected and server_id in self._clients)

    def unavailable_reason(self, server_id: str) -> str:
        entry = self.server(server_id)
        return entry.detail if entry is not None else "соединение не установлено"

    def servers_note(self) -> str:
        return servers_note(self.servers) if self.servers else ""

    def mark_unavailable(self, server_id: str, detail: str) -> None:
        entry = self.server(server_id)
        if entry is None:
            return
        entry.connected = False
        entry.detail = _one_line(_mask_secrets(detail))

    async def open(self) -> None:
        self._closed = False
        try:
            self._sdk = self._load_sdk()
        except Exception as exc:  # noqa: BLE001
            detail = _safe_error(exc)
            for server_id in SERVER_IDS:
                emit_trace(f"mcp-connect {server_id}", f"не установлено: {detail}")
                emit_trace(f"mcp-list {server_id}", "список не получен: соединение не установлено")
                self.servers.append(
                    ServerTools(server_id=server_id, connected=False, detail=detail, tools=[])
                )
            return
        down = down_server_ids()
        for server_id in SERVER_IDS:
            if server_id in down:
                continue
            runtime = _Runtime(server_id=server_id)
            self._runtimes[server_id] = runtime
            runtime.task = asyncio.create_task(
                self._serve(runtime), name=f"mcp-open-{server_id}"
            )
        for server_id in SERVER_IDS:
            runtime = self._runtimes.get(server_id)
            if runtime is not None:
                await runtime.ready.wait()
        for server_id in SERVER_IDS:
            if server_id in down:
                emit_trace(f"mcp-connect {server_id}", f"не установлено: {DOWN_REASON}")
                self.servers.append(
                    ServerTools(
                        server_id=server_id,
                        connected=False,
                        detail=DOWN_REASON,
                        tools=[],
                    )
                )
                continue
            runtime = self._runtimes[server_id]
            if runtime.connected:
                if server_id == "transactions":
                    note = str(getattr(runtime.client, "instructions", "") or "").strip()
                    connect_body = "установлено" if not note else f"установлено\n{note}"
                else:
                    connect_body = "установлено"
                self.servers.append(
                    ServerTools(
                        server_id=server_id,
                        connected=True,
                        detail="установлено",
                        tools=list(runtime.records),
                    )
                )
                self._clients[server_id] = runtime.client
            else:
                emit_trace(
                    f"mcp-connect {server_id}",
                    f"не установлено: {runtime.detail}",
                )
                self.servers.append(
                    ServerTools(
                        server_id=server_id,
                        connected=False,
                        detail=runtime.detail,
                        tools=[],
                    )
                )
            if runtime.connected:
                emit_trace(
                    f"mcp-connect {server_id}",
                    connect_body,
                )
        by_id = {item.server_id: item for item in self.servers}
        for server_id in SERVER_IDS:
            if server_id in down or not by_id[server_id].connected:
                emit_trace(
                    f"mcp-list {server_id}",
                    "список не получен: соединение не установлено",
                )
                continue
            emit_trace(
                f"mcp-list {server_id}",
                json.dumps(by_id[server_id].tools, ensure_ascii=False),
            )

    async def _serve(self, runtime: _Runtime) -> None:
        """Открыть соединение и держать стек до close() в этой же задаче."""
        stack = AsyncExitStack()
        await stack.__aenter__()
        runtime.stack = stack
        try:
            try:
                client = await asyncio.wait_for(
                    self._create_client(runtime.server_id, stack),
                    timeout=OPEN_TIMEOUT_S,
                )
            except ServerNotStarted as exc:
                runtime.detail = str(exc) or "не установлено"
            except TimeoutError:
                runtime.opened = True
                runtime.detail = f"таймаут открытия {OPEN_TIMEOUT_S:.0f} с"
            except Exception as exc:  # noqa: BLE001
                runtime.opened = True
                runtime.detail = _safe_error(exc)
            else:
                runtime.client = client
                runtime.opened = True
                try:
                    runtime.records = await asyncio.wait_for(
                        self._list_tools(client), timeout=LIST_TIMEOUT_S
                    )
                except TimeoutError:
                    runtime.detail = "таймаут списка инструментов"
                except Exception as exc:  # noqa: BLE001
                    runtime.detail = _safe_error(exc)
                else:
                    runtime.connected = True
                    runtime.detail = "установлено"
        finally:
            runtime.ready.set()
        await runtime.stop.wait()
        try:
            await stack.aclose()
        except Exception:  # noqa: BLE001
            pass
        runtime.closed = True

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        lines: list[str] = []
        for server_id in reversed(SERVER_IDS):
            runtime = self._runtimes.get(server_id)
            if runtime is None:
                lines.append(f"{server_id} не открывалось")
                continue
            runtime.stop.set()
            if runtime.task is not None:
                try:
                    await runtime.task
                except Exception:  # noqa: BLE001
                    pass
            lines.append(f"{server_id} {'закрыто' if runtime.opened else 'не открывалось'}")
        self._clients.clear()
        emit_trace("mcp-close", "\n".join(lines))

    async def call(
        self,
        server_id: str,
        raw_name: str,
        arguments: dict[str, Any],
        *,
        tool_name: str | None = None,
    ) -> dict[str, Any]:
        visible = tool_name or visible_tool_name(server_id, raw_name)
        entry = self.server(server_id)
        client = self._clients.get(server_id)
        if (entry is not None and not entry.connected) or client is None:
            reason = entry.detail if entry is not None else "соединение не установлено"
            self._trace_call(server_id, visible, raw_name, False, "server_unavailable")
            return error_envelope(
                "server_unavailable",
                server=server_id,
                tool=visible,
                raw_name=raw_name,
                executed=False,
                message=f"сервер {server_id} недоступен: {reason}",
            )
        try:
            result = await asyncio.wait_for(
                client.call_tool(raw_name, arguments),
                timeout=TOOL_TIMEOUT_S,
            )
            data = (
                result.model_dump(mode="json", by_alias=True, exclude_none=True)
                if hasattr(result, "model_dump")
                else result
            )
            if not isinstance(data, dict):
                data = {"content": [{"type": "text", "text": str(data)}]}
        except TimeoutError:
            self._trace_call(server_id, visible, raw_name, False, "timeout")
            return error_envelope(
                "timeout",
                server=server_id,
                tool=visible,
                raw_name=raw_name,
                executed="unknown",
                message=f"таймаут вызова {TOOL_TIMEOUT_S:.0f} с",
            )
        except Exception as exc:  # noqa: BLE001
            detail = _safe_error(exc)
            self.mark_unavailable(server_id, detail)
            self._trace_call(server_id, visible, raw_name, False, "server_unavailable")
            return error_envelope(
                "server_unavailable",
                server=server_id,
                tool=visible,
                raw_name=raw_name,
                executed=False,
                message=f"сервер {server_id} недоступен: {detail}",
            )
        if data.get("isError"):
            self._trace_call(server_id, visible, raw_name, False, "tool_error")
            return error_envelope(
                "tool_error",
                server=server_id,
                tool=visible,
                raw_name=raw_name,
                executed="unknown",
                message=_result_text(data) or "ошибка инструмента",
            )
        self._trace_call(server_id, visible, raw_name, True, None, data)
        return {"ok": True, "result": data}

    def _trace_call(
        self,
        server_id: str,
        visible: str,
        raw_name: str,
        ok: bool,
        error_kind: str | None,
        result: dict[str, Any] | None = None,
    ) -> None:
        body: dict[str, Any] = {
            "name": visible,
            "server": server_id,
            "raw_name": raw_name,
            "ok": ok,
        }
        if not ok:
            body["error_kind"] = error_kind
        if result is not None and server_id == "transactions":
            envelope = _pipeline_envelope(result) if raw_name == PIPELINE_TOOL else None
            body["result"] = _strip_report(result) if envelope is not None else result
            if envelope is not None:
                emit_trace("day19-pipeline", pipeline_trace_body(envelope))
        emit_trace(f"mcp-call {server_id}", json.dumps(body, ensure_ascii=False))

    async def _create_client(self, server_id: str, stack: AsyncExitStack) -> Any:
        if server_id == "yandex_mail":
            return await self._connect_mail(stack)
        return await self._connect_stdio(server_id, stack)

    async def _connect_mail(self, stack: AsyncExitStack) -> Any:
        token = os.getenv(YANDEX_MAIL_OAUTH_ENV, "").strip()
        if not token:
            raise ServerNotStarted(NO_TOKEN_REASON)
        _httpx2, Client, _stdio, streamable_http_client = self._sdk
        http_client = await stack.enter_async_context(mail_http_client(token))
        transport = streamable_http_client(YANDEX_MAIL_MCP_URL, http_client=http_client)
        return await stack.enter_async_context(Client(transport))

    async def _connect_stdio(self, server_id: str, stack: AsyncExitStack) -> Any:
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
        return await stack.enter_async_context(Client(params))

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
    gate: CallGate | None = None,
) -> dict[str, Any]:
    """Имя из ответа модели: реестр дня 6 локально, имя списка MCP — через сервер.

    Доступность проверяется до строки подтверждения: у недоступного сервера
    строки нет, сразу server_unavailable и executed: false. Имя с известным
    префиксом недоступного сервера тоже даёт server_unavailable, а не
    unknown_tool. Подмены другим сервером или локальным инструментом нет.
    """
    binding = bindings.get(name)
    if binding is not None and binding.kind == "local":
        return execute_tool(binding.raw_name, arguments)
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
