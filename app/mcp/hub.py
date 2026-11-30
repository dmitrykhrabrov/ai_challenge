"""Lifecycle MCP-соединений: открытие, вызов, закрытие.

Один хаб на процесс, открытие параллельное, четыре соединения из таблицы.
Формат следов и конвертов не меняется; детали SDK и команд процессов — в
``app.mcp.client``.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import AsyncExitStack
from typing import Any

from app import config
from app.config import (
    DAY20_DOWN_SERVERS_ENV,
    MCP_LIST_TIMEOUT_S as LIST_TIMEOUT_S,
    MCP_OPEN_TIMEOUT_S as OPEN_TIMEOUT_S,
    MCP_TOOL_TIMEOUT_S as TOOL_TIMEOUT_S,
)
from app.mcp import client as mcp_client
from app.mcp import errors, names
from app.mcp.client import ServerNotStarted, list_all_tools
from app.mcp.errors import error_envelope, mask_secrets, one_line, safe_error
from app.mcp.policy import PIPELINE_TOOL
from app.mcp.registry import ServerTools, servers_note
from app.mcp.trace import (
    emit_trace,
    pipeline_envelope,
    pipeline_trace_body,
    strip_report,
)

# Отказ для проверки: сервер не поднимается, причина видна в заметке и в следе.
DOWN_SERVERS_ENV = DAY20_DOWN_SERVERS_ENV
DOWN_REASON = "отключён для проверки отказа"


def down_server_ids() -> set[str]:
    """DAY20_DOWN_SERVERS читается при open(). Неизвестные id игнорируются."""
    raw = config.day20_down_servers()
    if not raw:
        return set()
    known = set(names.SERVER_IDS)
    return {item.strip() for item in raw.split(",") if item.strip() in known}


class McpHub:
    """Четыре соединения из таблицы. Один хаб на процесс, открытие параллельное."""

    def __init__(self) -> None:
        self.servers: list[ServerTools] = []
        self._clients: dict[str, Any] = {}
        self._runtimes: dict[str, mcp_client.Runtime] = {}
        self._sdk: Any = None
        self._closed = False

    def _load_sdk(self) -> Any:
        return mcp_client.load_sdk()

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
        entry.detail = one_line(mask_secrets(detail))

    async def open(self) -> None:
        self._closed = False
        try:
            self._sdk = self._load_sdk()
        except Exception as exc:  # noqa: BLE001
            detail = safe_error(exc)
            for server_id in names.SERVER_IDS:
                emit_trace(f"mcp-connect {server_id}", f"не установлено: {detail}")
                emit_trace(f"mcp-list {server_id}", "список не получен: соединение не установлено")
                self.servers.append(
                    ServerTools(server_id=server_id, connected=False, detail=detail, tools=[])
                )
            return
        down = down_server_ids()
        for server_id in names.SERVER_IDS:
            if server_id in down:
                continue
            runtime = mcp_client.Runtime(server_id=server_id)
            self._runtimes[server_id] = runtime
            runtime.task = asyncio.create_task(
                self._serve(runtime), name=f"mcp-open-{server_id}"
            )
        for server_id in names.SERVER_IDS:
            runtime = self._runtimes.get(server_id)
            if runtime is not None:
                await runtime.ready.wait()
        for server_id in names.SERVER_IDS:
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
        for server_id in names.SERVER_IDS:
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

    async def _serve(self, runtime: mcp_client.Runtime) -> None:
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
                runtime.detail = safe_error(exc)
            else:
                runtime.client = client
                runtime.opened = True
                try:
                    runtime.records = await asyncio.wait_for(
                        list_all_tools(client), timeout=LIST_TIMEOUT_S
                    )
                except TimeoutError:
                    runtime.detail = "таймаут списка инструментов"
                except Exception as exc:  # noqa: BLE001
                    runtime.detail = safe_error(exc)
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
        for server_id in reversed(names.SERVER_IDS):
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
        visible = tool_name or names.visible_tool_name(server_id, raw_name)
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
            detail = safe_error(exc)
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
                message=errors.result_text(data) or "ошибка инструмента",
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
            envelope = pipeline_envelope(result) if raw_name == PIPELINE_TOOL else None
            body["result"] = strip_report(result) if envelope is not None else result
            if envelope is not None:
                emit_trace("day19-pipeline", pipeline_trace_body(envelope))
        emit_trace(f"mcp-call {server_id}", json.dumps(body, ensure_ascii=False))

    async def _create_client(self, server_id: str, stack: Any) -> Any:
        return await mcp_client.create_client(self._sdk, server_id, stack)
