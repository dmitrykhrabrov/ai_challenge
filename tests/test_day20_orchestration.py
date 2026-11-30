"""Границы дня 20: префикс и сборка массива, жизненный цикл, заметка, ошибки."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import unittest
from unittest import mock

from app.agent import run_agent
from app.mcp_hub import (
    DOWN_REASON,
    NOTE_LIMIT,
    NOTE_PREFIX,
    SERVER_IDS,
    CallGate,
    McpHub,
    ServerNotStarted,
    ServerTools,
    TOOL_TIMEOUT_S,
    error_envelope,
    execute_named_tool,
    merge_tool_schemas,
    model_tool_name,
    server_prefix,
    visible_tool_name,
)
from app.tools import TOOL_SCHEMAS

NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _rec(name: str, description: str = "") -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": {}},
    }


def _server(server_id: str, names: list[str]) -> ServerTools:
    return ServerTools(
        server_id=server_id,
        connected=True,
        detail="установлено",
        tools=[_rec(name) for name in names],
    )


def _names(merged: list[dict]) -> list[str]:
    return [item["function"]["name"] for item in merged]


class PrefixTest(unittest.TestCase):
    def test_prefix_is_guaranteed_for_every_mcp_name(self) -> None:
        servers = [
            _server("filesystem", ["list_directory", "read_text_file"]),
            _server("git", ["git_status", "git_diff"]),
            _server("yandex_mail", ["mail.list_folders"]),
            _server("transactions", ["daily_turnover", "run_report_pipeline"]),
        ]
        merged, bindings = merge_tool_schemas(TOOL_SCHEMAS, servers)
        names = _names(merged)
        local_count = len(TOOL_SCHEMAS)
        self.assertEqual(names[:local_count], [item["function"]["name"] for item in TOOL_SCHEMAS])
        self.assertIn("filesystem_list_directory", names)
        self.assertIn("git_git_status", names)
        self.assertIn("yandex-mail_mail_list_folders", names)
        self.assertIn("transactions_run_report_pipeline", names)
        for bare in ("list_directory", "git_status", "daily_turnover", "mail_list_folders"):
            self.assertNotIn(bare, names)
        for name in names:
            self.assertTrue(NAME_RE.fullmatch(name), name)
        for name, binding in bindings.items():
            if binding.kind != "mcp":
                continue
            self.assertEqual(
                name,
                server_prefix(binding.server_id) + model_tool_name(binding.raw_name),
            )
            self.assertTrue(name.startswith(server_prefix(binding.server_id)))

    def test_prefix_independent_of_server_order(self) -> None:
        servers = [
            _server("filesystem", ["list_directory"]),
            _server("git", ["list_directory", "git_status"]),
            _server("transactions", ["daily_turnover"]),
        ]
        straight, straight_bindings = merge_tool_schemas([], servers)
        reversed_tools, reversed_bindings = merge_tool_schemas([], list(reversed(servers)))
        self.assertEqual(sorted(_names(straight)), sorted(_names(reversed_tools)))
        self.assertEqual(
            {name: (item.server_id, item.raw_name) for name, item in straight_bindings.items()},
            {name: (item.server_id, item.raw_name) for name, item in reversed_bindings.items()},
        )
        self.assertEqual(
            _names(straight),
            [
                "filesystem_list_directory",
                "git_list_directory",
                "git_git_status",
                "transactions_daily_turnover",
            ],
        )
        self.assertFalse(any(name.endswith("_2") for name in _names(reversed_tools)))

    def test_duplicate_raw_names_on_two_servers_get_distinct_prefixes(self) -> None:
        servers = [
            _server("filesystem", ["same_name", "second_name"]),
            _server("git", ["same_name", "second_name"]),
        ]
        merged, bindings = merge_tool_schemas([], servers)
        names = _names(merged)
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            names,
            ["filesystem_same_name", "filesystem_second_name", "git_same_name", "git_second_name"],
        )
        self.assertEqual(bindings["filesystem_same_name"].server_id, "filesystem")
        self.assertEqual(bindings["git_same_name"].server_id, "git")
        self.assertEqual(bindings["filesystem_same_name"].raw_name, "same_name")
        self.assertFalse(any(name.endswith("_2") for name in names))

    def test_duplicate_visible_name_fails_build(self) -> None:
        # Разные сырые имена одного сервера после замены символов дают одно видимое.
        servers = [_server("filesystem", ["a.b", "a_b"])]
        with self.assertRaises(ValueError) as ctx:
            merge_tool_schemas([], servers)
        self.assertIn("filesystem_a_b", str(ctx.exception))
        self.assertIn("коллизия", str(ctx.exception))

    def test_duplicate_on_each_server_fails_build(self) -> None:
        for server_id in ("filesystem", "git"):
            with self.subTest(server_id=server_id):
                with self.assertRaises(ValueError):
                    merge_tool_schemas([], [_server(server_id, ["x.y", "x_y"])])

    def test_long_name_fails_build(self) -> None:
        raw = "x" * 61  # git_ + 61 = 65 символов
        with self.assertRaises(ValueError) as ctx:
            merge_tool_schemas([], [_server("git", [raw])])
        self.assertIn("64", str(ctx.exception))
        boundary = "x" * 60  # git_ + 60 = 64, ещё допустимо
        merged, _bindings = merge_tool_schemas([], [_server("git", [boundary])])
        self.assertEqual(len(_names(merged)[0]), 64)
        self.assertTrue(NAME_RE.fullmatch(_names(merged)[0]))


class FakeTool:
    def __init__(self, name: str, description: str = "") -> None:
        self.name = name
        self.description = description

    def model_dump(self, **_: object) -> dict:
        return _rec(self.name, self.description)


class FakePage:
    def __init__(self, tools: list[FakeTool]) -> None:
        self.tools = tools
        self.next_cursor = None


class FakeClient:
    def __init__(self, tools: list[str], *, instructions: str = "") -> None:
        self.tools = [FakeTool(name) for name in tools]
        self.instructions = instructions
        self.closed = False
        self.calls: list[tuple[str, dict]] = []
        self.error: BaseException | None = None
        self.is_error = False

    async def list_tools(self, cursor: str | None = None) -> FakePage:
        return FakePage(self.tools)

    async def call_tool(self, raw_name: str, arguments: dict) -> dict:
        self.calls.append((raw_name, arguments))
        if self.error is not None:
            raise self.error
        if self.is_error:
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"ошибка {raw_name}"}],
            }
        return {"content": [{"type": "text", "text": "ok"}]}

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *args: object) -> bool:
        self.closed = True
        return False


class FakeHub(McpHub):
    """Хаб без процессов: соединения задаются фейковыми клиентами."""

    def __init__(
        self,
        clients: dict[str, FakeClient] | None = None,
        *,
        fail: set[str] | None = None,
        not_started: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.fake_clients = clients or {}
        self.fail = fail or set()
        self.not_started = not_started or {}

    def _load_sdk(self) -> tuple:
        return (None, None, None, None)

    async def _create_client(self, server_id: str, stack: object) -> FakeClient:
        if server_id in self.not_started:
            raise ServerNotStarted(self.not_started[server_id])
        if server_id in self.fail:
            raise RuntimeError("транспорт сломан")
        client = self.fake_clients[server_id]
        return await stack.enter_async_context(client)  # type: ignore[union-attr]


def _all_clients() -> dict[str, FakeClient]:
    return {
        "filesystem": FakeClient(["list_directory", "read_text_file"]),
        "git": FakeClient(["git_status", "git_diff"]),
        "transactions": FakeClient(["daily_turnover", "run_report_pipeline"]),
    }


class LifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_note_lists_four_servers_in_table_order(self) -> None:
        hub = FakeHub(
            _all_clients(),
            not_started={"yandex_mail": "нет токена"},
        )
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                await hub.open()
            note = hub.servers_note()
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                await hub.close()
        self.assertTrue(note.startswith(NOTE_PREFIX))
        self.assertLessEqual(len(note), NOTE_LIMIT)
        positions = [note.index(server_id) for server_id in ("filesystem", "git", "yandex_mail", "transactions")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("filesystem — работает", note)
        self.assertIn("git — работает", note)
        self.assertIn("transactions — работает", note)
        self.assertIn("yandex_mail — недоступен — нет токена", note)
        for tool_name in ("list_directory", "git_status", "daily_turnover"):
            self.assertNotIn(tool_name, note)
        self.assertIn("=== mcp-connect filesystem ===", buf.getvalue())

    async def test_down_server_is_not_started_with_reason(self) -> None:
        hub = FakeHub(_all_clients(), not_started={"yandex_mail": "нет токена"})
        buf = io.StringIO()
        try:
            with mock.patch.dict(os.environ, {"DAY20_DOWN_SERVERS": "git,nosuch"}):
                with contextlib.redirect_stdout(buf):
                    await hub.open()
            note = hub.servers_note()
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                await hub.close()
        by_id = {item.server_id: item for item in hub.servers}
        self.assertFalse(by_id["git"].connected)
        self.assertEqual(by_id["git"].detail, DOWN_REASON)
        self.assertNotIn("git", hub._clients)
        self.assertIn("git — недоступен — " + DOWN_REASON, note)
        self.assertNotIn("nosuch", note)
        self.assertIn(f"не установлено: {DOWN_REASON}", buf.getvalue())
        self.assertIn("filesystem — работает", note)

    async def test_close_all_connections_in_reverse_table_order(self) -> None:
        clients = _all_clients()
        clients["yandex_mail"] = FakeClient(["mail.list_folders"])
        hub = FakeHub(clients)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await hub.open()
            await hub.close()
        trace = buf.getvalue()
        block = trace.split("=== mcp-close ===", 1)[1]
        lines = [line for line in block.strip().splitlines() if line.strip()]
        self.assertEqual(
            lines,
            [
                "transactions закрыто",
                "yandex_mail закрыто",
                "git закрыто",
                "filesystem закрыто",
            ],
        )
        self.assertTrue(all(client.closed for client in clients.values()))

    async def test_not_started_connection_is_marked_not_opened(self) -> None:
        hub = FakeHub(_all_clients(), not_started={"yandex_mail": "нет токена"})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await hub.open()
            await hub.close()
        block = buf.getvalue().split("=== mcp-close ===", 1)[1]
        self.assertIn("yandex_mail не открывалось", block)
        self.assertIn("transactions закрыто", block)


class ErrorEnvelopeTest(unittest.IsolatedAsyncioTestCase):
    def _hub(self, server_id: str, client: FakeClient, connected: bool = True) -> McpHub:
        hub = McpHub()
        hub.servers = [
            ServerTools(server_id, connected, "установлено" if connected else DOWN_REASON, [])
        ]
        if client is not None:
            hub._clients[server_id] = client
        return hub

    async def test_server_unavailable_by_prefix_not_unknown_tool(self) -> None:
        hub = McpHub()
        hub.servers = [ServerTools("git", False, DOWN_REASON, [])]
        result = await execute_named_tool("git_git_commit", {}, {}, hub)
        self.assertEqual(result["error_kind"], "server_unavailable")
        self.assertEqual(result["server"], "git")
        self.assertEqual(result["raw_name"], "git_commit")
        self.assertEqual(result["executed"], False)
        self.assertEqual(result["effects"], [])

    async def test_unknown_tool_without_prefix(self) -> None:
        hub = McpHub()
        hub.servers = [ServerTools("git", True, "установлено", [])]
        hub._clients["git"] = FakeClient(["git_status"])
        result = await execute_named_tool("read_file", {}, {}, hub)
        self.assertEqual(result["error_kind"], "unknown_tool")
        self.assertIsNone(result["server"])
        self.assertIsNone(result["raw_name"])
        self.assertEqual(result["executed"], False)

    async def test_known_prefix_up_but_missing_tool_is_unknown_tool(self) -> None:
        hub = McpHub()
        hub.servers = [ServerTools("git", True, "установлено", [])]
        hub._clients["git"] = FakeClient(["git_status"])
        result = await execute_named_tool("git_git_commit", {}, {}, hub)
        self.assertEqual(result["error_kind"], "unknown_tool")
        self.assertIsNone(result["server"])
        self.assertIsNone(result["raw_name"])

    async def test_tool_error_envelope_keeps_connection(self) -> None:
        client = FakeClient(["daily_turnover"])
        client.is_error = True
        hub = self._hub("transactions", client)
        result = await hub.call("transactions", "daily_turnover", {})
        self.assertEqual(result["error_kind"], "tool_error")
        self.assertEqual(result["executed"], "unknown")
        self.assertEqual(result["effects"], [])
        self.assertIn("ошибка daily_turnover", result["message"])
        self.assertTrue(hub.is_available("transactions"))

    async def test_timeout_envelope_keeps_connection(self) -> None:
        class Slow(FakeClient):
            async def call_tool(self, raw_name: str, arguments: dict) -> dict:
                await asyncio.sleep(30)
                return {}

        hub = self._hub("transactions", Slow(["daily_turnover"]))
        with mock.patch("app.mcp.hub.TOOL_TIMEOUT_S", 0.01):
            result = await hub.call("transactions", "daily_turnover", {})
        self.assertEqual(result["error_kind"], "timeout")
        self.assertEqual(result["executed"], "unknown")
        self.assertEqual(result["effects"], [])
        self.assertTrue(hub.is_available("transactions"))
        self.assertGreater(TOOL_TIMEOUT_S, 0)

    async def test_transport_error_marks_server_unavailable(self) -> None:
        client = FakeClient(["git_status"])
        client.error = RuntimeError("канал закрыт")
        hub = self._hub("git", client)
        result = await hub.call("git", "git_status", {})
        self.assertEqual(result["error_kind"], "server_unavailable")
        self.assertEqual(result["executed"], False)
        self.assertEqual(result["server"], "git")
        self.assertFalse(hub.is_available("git"))
        self.assertIn("канал закрыт", hub.unavailable_reason("git"))
        self.assertIn("git — недоступен", hub.servers_note())


class ConfirmAndSubstitutionTest(unittest.IsolatedAsyncioTestCase):
    class LoudGate(CallGate):
        def __init__(self) -> None:
            super().__init__()
            self.lines: list[str] = []

        async def _read_answer(self, line: str) -> str:
            self.lines.append(line)
            raise AssertionError("строка подтверждения не должна печататься")

    async def test_no_confirmation_line_when_server_is_down(self) -> None:
        servers = [_server("git", ["git_add"])]
        _merged, bindings = merge_tool_schemas([], servers)
        hub = McpHub()
        hub.servers = [ServerTools("git", False, DOWN_REASON, [])]
        gate = self.LoudGate()
        result = await execute_named_tool("git_git_add", {}, bindings, hub, gate)
        self.assertEqual(result["error_kind"], "server_unavailable")
        self.assertEqual(result["executed"], False)
        self.assertEqual(result["server"], "git")
        self.assertEqual(gate.lines, [])

    async def test_down_server_is_not_replaced_by_local_tool(self) -> None:
        servers = [_server("git", ["calculator"])]
        merged, bindings = merge_tool_schemas(TOOL_SCHEMAS, servers)
        self.assertIn("git_calculator", _names(merged))
        self.assertEqual(bindings["calculator"].kind, "local")
        self.assertEqual(bindings["git_calculator"].kind, "mcp")
        hub = McpHub()
        hub.servers = [ServerTools("git", False, DOWN_REASON, [])]
        result = await execute_named_tool("git_calculator", {"expression": "2+2"}, bindings, hub)
        self.assertEqual(result["error_kind"], "server_unavailable")
        self.assertEqual(result["server"], "git")
        self.assertNotIn("result", result)
        self.assertFalse(hub.is_available("git"))


class ConfirmHookTest(unittest.IsolatedAsyncioTestCase):
    async def test_auto_y_prints_line_and_does_not_read_console(self) -> None:
        gate = CallGate()
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": "auto-y"}):
            with mock.patch(
                "app.mcp.console.read_confirmation_line",
                side_effect=AssertionError("консоль не читается"),
            ):
                with contextlib.redirect_stdout(buf):
                    allowed = await gate.permit("git_add", "в индекс")
        self.assertTrue(allowed)
        self.assertTrue(gate.series_open)
        printed = buf.getvalue()
        self.assertIn("Подтверждение:", printed)
        self.assertIn("y/n?", printed)

    async def test_empty_value_reads_console_as_before(self) -> None:
        gate = CallGate()
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": ""}):
            with mock.patch(
                "app.mcp.console.read_confirmation_line", return_value="y\n"
            ) as reader:
                with contextlib.redirect_stdout(buf):
                    allowed = await gate.permit("git_add", "в индекс")
        self.assertTrue(allowed)
        reader.assert_called_once()
        self.assertIn("Подтверждение:", buf.getvalue())
        self.assertIn("y/n?", buf.getvalue())

    async def test_auto_y_matches_manual_y_at_permit(self) -> None:
        auto_gate = CallGate()
        auto_out = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": "auto-y"}):
            with contextlib.redirect_stdout(auto_out):
                auto_allowed = await auto_gate.permit("git_add", "в индекс")
                auto_series = await auto_gate.permit("git_commit", "коммит")
        manual_gate = CallGate()
        manual_out = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": ""}):
            with mock.patch("app.mcp.console.read_confirmation_line", return_value="y\n"):
                with contextlib.redirect_stdout(manual_out):
                    manual_allowed = await manual_gate.permit("git_add", "в индекс")
                    manual_series = await manual_gate.permit("git_commit", "коммит")
        self.assertEqual(
            (auto_allowed, auto_series, auto_gate.series_open),
            (manual_allowed, manual_series, manual_gate.series_open),
        )
        self.assertEqual(auto_out.getvalue().count("Подтверждение:"), 1)
        self.assertEqual(manual_out.getvalue().count("Подтверждение:"), 1)

    async def test_auto_y_does_not_print_when_server_is_down(self) -> None:
        _merged, bindings = merge_tool_schemas([], [_server("git", ["git_add"])])
        hub = McpHub()
        hub.servers = [ServerTools("git", False, DOWN_REASON, [])]
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"DAY20_CONFIRM": "auto-y"}):
            with contextlib.redirect_stdout(buf):
                result = await execute_named_tool("git_git_add", {}, bindings, hub)
        self.assertEqual(result["error_kind"], "server_unavailable")
        self.assertEqual(result["executed"], False)
        self.assertNotIn("Подтверждение:", buf.getvalue())


class NoteInMessagesTest(unittest.IsolatedAsyncioTestCase):
    async def test_note_is_one_system_message_after_main_and_before_user(self) -> None:
        hub = FakeHub(_all_clients(), not_started={"yandex_mail": "нет токена"})
        captured: list[list[dict]] = []

        async def fake_completion(messages, **kwargs):
            captured.append([dict(message) for message in messages])
            return {
                "model": "deepseek-flash",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "готово"},
                    }
                ],
            }

        with contextlib.redirect_stdout(io.StringIO()):
            await hub.open()
        try:
            with mock.patch("app.agent.chat_completion_messages", fake_completion):
                result = await run_agent(
                    "Что изменено?",
                    history=[{"role": "system", "content": "основной system"}],
                    tools_enabled=True,
                    mcp_hub=hub,
                )
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                await hub.close()
        self.assertEqual(result.answer, "готово")
        request_messages = captured[0]
        notes = [
            message
            for message in request_messages
            if message.get("role") == "system"
            and str(message.get("content") or "").startswith(NOTE_PREFIX)
        ]
        self.assertEqual(len(notes), 1)
        note_index = request_messages.index(notes[0])
        user_index = next(
            i for i, message in enumerate(request_messages) if message.get("role") == "user"
        )
        self.assertEqual(note_index, 1)
        self.assertLess(note_index, user_index)
        self.assertEqual(request_messages[0]["content"], "основной system")
        self.assertLessEqual(len(notes[0]["content"]), NOTE_LIMIT)
        self.assertIn("yandex_mail — недоступен — нет токена", notes[0]["content"])


class EnvelopeFieldsTest(unittest.TestCase):
    def test_error_envelope_fields_are_machine_readable(self) -> None:
        envelope = error_envelope(
            "server_unavailable",
            server="git",
            tool="git_git_status",
            raw_name="git_status",
            executed=False,
            message="сервер git недоступен",
        )
        self.assertEqual(
            set(envelope),
            {
                "ok",
                "error_kind",
                "server",
                "tool",
                "raw_name",
                "executed",
                "effects",
                "message",
            },
        )
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["effects"], [])
        self.assertEqual(json.loads(json.dumps(envelope))["error_kind"], "server_unavailable")
        with self.assertRaises(ValueError):
            error_envelope("другой", server="git")


if __name__ == "__main__":
    unittest.main()
