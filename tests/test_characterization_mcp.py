"""Characterization: текущее поведение ``McpHub`` и ``execute_named_tool``.

Фиксируем сборку массива tools, политику допуска, строку подтверждения,
структуру конвертов ошибок, заметку о серверах и формат следа ``mcp-call``.
Тесты не зависят от privате-полей, кроме уже существующего тестового шва
``_clients``, и проходят до и после разделения ``app/mcp_hub.py``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from unittest import mock

import pytest

from app.mcp_hub import (
    CONFIRM_TEXT,
    NOTE_LIMIT,
    NOTE_PREFIX,
    YANDEX_MAIL_OAUTH_ENV,
    CallGate,
    McpHub,
    ServerTools,
    ToolBinding,
    error_envelope,
    execute_named_tool,
    merge_tool_schemas,
    servers_note,
)

pytestmark = pytest.mark.unit


def _schema(name: str, description: str, properties: dict | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": properties or {"type": "object", "properties": {}},
        },
    }


def _record(name: str, description: str, properties: dict | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": properties or {"type": "object", "properties": {}},
    }


class ScriptGate(CallGate):
    def __init__(self, answer: str) -> None:
        super().__init__()
        self.answer = answer
        self.lines: list[str] = []

    async def _read_answer(self, line: str) -> str:
        self.lines.append(line)
        return self.answer


class FakeHub:
    def __init__(
        self,
        *,
        available: bool = True,
        reason: str = "",
        result: dict | None = None,
    ) -> None:
        self.available = available
        self.reason = reason
        self.result = result or {"ok": True, "result": {"server": "git"}}
        self.calls: list[tuple[str, str, dict]] = []

    def is_available(self, server_id: str) -> bool:
        return self.available

    def unavailable_reason(self, server_id: str) -> str:
        return self.reason

    async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
        self.calls.append((server_id, raw_name, arguments))
        return self.result


class ToolArrayCharacterizationTest(unittest.TestCase):
    def test_merge_exact_order_and_bindings(self) -> None:
        local = [_schema("calculator", "считает", {"type": "object", "properties": {"expression": {"type": "string"}}})]
        servers = [
            ServerTools(
                "git",
                True,
                "установлено",
                [
                    _record("git_status", "статус"),
                    _record("git_add", "в индекс"),
                    _record("git_push", "отправка"),
                    _record("edit_file", ""),
                ],
            ),
            ServerTools("yandex_mail", False, "нет токена", [_record("mail.read_message", "читает")]),
        ]
        tools, bindings = merge_tool_schemas(local, servers)

        self.assertEqual(
            [item["function"]["name"] for item in tools],
            ["calculator", "git_git_status", "git_git_add", "git_edit_file"],
        )
        self.assertEqual(tools[0], local[0])
        self.assertEqual(
            tools[1],
            {
                "type": "function",
                "function": {
                    "name": "git_git_status",
                    "description": "статус",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        )
        self.assertEqual(
            tools[2],
            {
                "type": "function",
                "function": {
                    "name": "git_git_add",
                    "description": "в индекс",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        )
        self.assertEqual(
            tools[3]["function"]["description"],
            CONFIRM_TEXT["edit_file"],
        )
        self.assertEqual(
            bindings,
            {
                "calculator": ToolBinding(
                    kind="local",
                    raw_name="calculator",
                    server_id="local",
                    needs_confirm=False,
                    description="",
                ),
                "git_git_status": ToolBinding(
                    kind="mcp",
                    raw_name="git_status",
                    server_id="git",
                    needs_confirm=False,
                    description="",
                ),
                "git_git_add": ToolBinding(
                    kind="mcp",
                    raw_name="git_add",
                    server_id="git",
                    needs_confirm=True,
                    description="в индекс",
                ),
                "git_edit_file": ToolBinding(
                    kind="mcp",
                    raw_name="edit_file",
                    server_id="git",
                    needs_confirm=True,
                    description=CONFIRM_TEXT["edit_file"],
                ),
            },
        )
        self.assertNotIn("git_git_push", bindings)
        self.assertNotIn("yandex-mail_mail_read_message", bindings)

    def test_duplicate_visible_name_message_is_frozen(self) -> None:
        servers = [ServerTools("filesystem", True, "установлено", [_record("a.b", ""), _record("a_b", "")])]
        with self.assertRaises(ValueError) as ctx:
            merge_tool_schemas([], servers)
        self.assertEqual(
            str(ctx.exception),
            "Сборка массива tools остановлена — коллизия имён: filesystem_a_b",
        )

    def test_long_visible_name_message_is_frozen(self) -> None:
        raw = "x" * 61
        with self.assertRaises(ValueError) as ctx:
            merge_tool_schemas([], [ServerTools("git", True, "установлено", [_record(raw, "")])])
        self.assertEqual(
            str(ctx.exception),
            "Сборка массива tools остановлена — имя не укладывается в 64 символа: git_"
            + raw,
        )

    def test_servers_note_exact_text_and_order(self) -> None:
        servers = [
            ServerTools("filesystem", True, "установлено", []),
            ServerTools("git", False, "нет токена", []),
            ServerTools("yandex_mail", True, "установлено", []),
        ]
        self.assertEqual(
            servers_note(servers),
            "MCP-серверы: filesystem — работает; git — недоступен — нет токена; "
            "yandex_mail — работает.",
        )
        self.assertTrue(servers_note(servers).startswith(NOTE_PREFIX))

    def test_servers_note_truncates_detail_and_total(self) -> None:
        servers = [
            ServerTools("filesystem", False, "x" * 400, []),
            ServerTools("git", False, "y" * 400, []),
            ServerTools("transactions", False, "z" * 400, []),
        ]
        note = servers_note(servers)
        self.assertEqual(len(note), NOTE_LIMIT)
        self.assertTrue(note.endswith("…"))
        self.assertLess(note.index("x" * 159), note.index("y" * 10))

    def test_error_envelope_masks_token_and_one_lines(self) -> None:
        with mock.patch.dict(os.environ, {YANDEX_MAIL_OAUTH_ENV: "tok-123"}):
            envelope = error_envelope(
                "tool_error",
                server="git",
                tool="git_git_add",
                raw_name="git_add",
                executed="unknown",
                message="  первая строка\nвторая tok-123  ",
            )
        self.assertEqual(
            envelope,
            {
                "ok": False,
                "error_kind": "tool_error",
                "server": "git",
                "tool": "git_git_add",
                "raw_name": "git_add",
                "executed": "unknown",
                "effects": [],
                "message": "первая строка вторая ***",
            },
        )
        with self.assertRaises(ValueError) as ctx:
            error_envelope("другой")
        self.assertEqual(str(ctx.exception), "неизвестный error_kind: другой")


class ExecuteNamedToolCharacterizationTest(unittest.IsolatedAsyncioTestCase):
    def _bindings(self) -> dict[str, ToolBinding]:
        return {
            "calculator": ToolBinding("local", "calculator", "local", False, ""),
            "git_git_status": ToolBinding("mcp", "git_status", "git", False, ""),
            "git_git_add": ToolBinding("mcp", "git_add", "git", True, "в индекс"),
        }

    async def test_local_result_is_passed_through(self) -> None:
        result = await execute_named_tool(
            "calculator", {"expression": "17*24"}, self._bindings(), None
        )
        self.assertEqual(
            result,
            {"ok": True, "expression": "17*24", "result": 408},
        )

    async def test_unknown_tool_envelope_is_frozen(self) -> None:
        result = await execute_named_tool("nope", {}, self._bindings(), None)
        self.assertEqual(
            result,
            {
                "ok": False,
                "error_kind": "unknown_tool",
                "server": None,
                "tool": "nope",
                "raw_name": None,
                "executed": False,
                "effects": [],
                "message": "неизвестный инструмент: nope",
            },
        )

    async def test_down_server_binding_envelope_is_frozen(self) -> None:
        hub = FakeHub(available=False, reason="нет токена")
        result = await execute_named_tool("git_git_status", {}, self._bindings(), hub)  # type: ignore[arg-type]
        self.assertEqual(
            result,
            {
                "ok": False,
                "error_kind": "server_unavailable",
                "server": "git",
                "tool": "git_git_status",
                "raw_name": "git_status",
                "executed": False,
                "effects": [],
                "message": "сервер git недоступен: нет токена",
            },
        )
        self.assertEqual(hub.calls, [])

    async def test_known_prefix_without_binding_uses_server_envelope(self) -> None:
        result = await execute_named_tool("git_git_commit", {}, {}, None)
        self.assertEqual(
            result,
            {
                "ok": False,
                "error_kind": "server_unavailable",
                "server": "git",
                "tool": "git_git_commit",
                "raw_name": "git_commit",
                "executed": False,
                "effects": [],
                "message": "сервер git недоступен: соединение не установлено",
            },
        )

    async def test_confirm_line_and_denial_are_frozen(self) -> None:
        hub = FakeHub(available=True)
        gate = ScriptGate("n")
        result = await execute_named_tool(
            "git_git_add", {"path": "a.txt"}, self._bindings(), hub, gate  # type: ignore[arg-type]
        )
        self.assertEqual(gate.lines, ["Подтверждение: в индекс. y/n?"])
        self.assertEqual(
            result,
            {
                "ok": False,
                "error_kind": "not_allowed",
                "server": "git",
                "tool": "git_git_add",
                "raw_name": "git_add",
                "executed": False,
                "effects": [],
                "message": "вызов не разрешён",
            },
        )
        self.assertEqual(hub.calls, [])

    async def test_confirm_allowed_calls_raw_name(self) -> None:
        hub = FakeHub(
            available=True,
            result={"ok": True, "result": {"echo": {"path": "a.txt"}}},
        )
        gate = ScriptGate("y")
        result = await execute_named_tool(
            "git_git_add", {"path": "a.txt"}, self._bindings(), hub, gate  # type: ignore[arg-type]
        )
        self.assertEqual(gate.lines, ["Подтверждение: в индекс. y/n?"])
        self.assertEqual(hub.calls, [("git", "git_add", {"path": "a.txt"})])
        self.assertEqual(result, {"ok": True, "result": {"echo": {"path": "a.txt"}}})

    async def test_auto_y_prints_once_for_git_series(self) -> None:
        gate = CallGate()
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": "auto-y"}):
            with contextlib.redirect_stdout(buf):
                first = await gate.permit("git_add", "в индекс")
                second = await gate.permit("git_commit", "коммит")
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertTrue(gate.series_open)
        self.assertEqual(
            buf.getvalue().splitlines()[0],
            "Подтверждение: в индекс. y/n?",
        )
        self.assertEqual(buf.getvalue().count("Подтверждение:"), 1)


class HubCallCharacterizationTest(unittest.IsolatedAsyncioTestCase):
    async def test_server_unavailable_trace_and_envelope(self) -> None:
        hub = McpHub()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            payload = await hub.call("git", "git_status", {})
        self.assertEqual(
            payload,
            {
                "ok": False,
                "error_kind": "server_unavailable",
                "server": "git",
                "tool": "git_git_status",
                "raw_name": "git_status",
                "executed": False,
                "effects": [],
                "message": "сервер git недоступен: соединение не установлено",
            },
        )
        trace = buf.getvalue()
        self.assertIn("=== mcp-call git ===", trace)
        body = json.loads(trace.split("=== mcp-call git ===", 1)[1].strip())
        self.assertEqual(
            body,
            {
                "name": "git_git_status",
                "server": "git",
                "raw_name": "git_status",
                "ok": False,
                "error_kind": "server_unavailable",
            },
        )

    async def test_tool_error_trace_and_envelope(self) -> None:
        class Client:
            async def call_tool(self, raw_name: str, arguments: dict) -> dict:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": "нет проводки"}],
                }

        hub = McpHub()
        hub.servers = [ServerTools("transactions", True, "установлено", [])]
        hub._clients["transactions"] = Client()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            payload = await hub.call("transactions", "set_fraud_mark", {"id": 1})
        self.assertEqual(
            payload,
            {
                "ok": False,
                "error_kind": "tool_error",
                "server": "transactions",
                "tool": "transactions_set_fraud_mark",
                "raw_name": "set_fraud_mark",
                "executed": "unknown",
                "effects": [],
                "message": "нет проводки",
            },
        )
        trace = buf.getvalue()
        body = json.loads(trace.split("=== mcp-call transactions ===", 1)[1].strip())
        self.assertEqual(
            body,
            {
                "name": "transactions_set_fraud_mark",
                "server": "transactions",
                "raw_name": "set_fraud_mark",
                "ok": False,
                "error_kind": "tool_error",
            },
        )
        self.assertTrue(hub.is_available("transactions"))


if __name__ == "__main__":
    unittest.main()
