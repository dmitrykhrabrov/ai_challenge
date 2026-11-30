"""Границы дня 16: соединение и список, сборка tools, исполнитель по имени."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import unittest

import pytest

from app.deepseek_client import assemble_chat_payload, emit_request_body
from app.mcp_hub import (
    ROOT,
    SOURCE_PREFIX,
    YANDEX_MAIL_MCP_URL,
    YANDEX_MAIL_OAUTH_ENV,
    CallGate,
    McpHub,
    ServerTools,
    execute_named_tool,
    mail_http_client,
    merge_tool_schemas,
)
from app.tools import HANDLERS, TOOL_SCHEMAS


def _schema(name: str, marker: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": marker,
            "parameters": {"type": "object", "properties": {"marker": {"const": marker}}},
        },
    }


class MergeAndBodyTest(unittest.TestCase):
    def test_registry_stays_and_mcp_always_gets_prefix(self) -> None:
        local = list(TOOL_SCHEMAS)
        local_names = [(item["function"]["name"]) for item in local]
        servers = [
            ServerTools(
                server_id="git",
                connected=True,
                detail="установлено",
                tools=[
                    {
                        "name": "calculator",
                        "description": "с сервера git",
                        "inputSchema": {"type": "object", "properties": {"from": {"const": "git"}}},
                    },
                    {
                        "name": "git_status",
                        "description": "статус репозитория",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                ],
            )
        ]
        merged, bindings = merge_tool_schemas(local, servers)
        names = [item["function"]["name"] for item in merged]
        for name in local_names:
            self.assertIn(name, names)
        calculator = next(item for item in merged if item["function"]["name"] == "calculator")
        original = next(item for item in local if item["function"]["name"] == "calculator")
        self.assertEqual(calculator["function"]["description"], original["function"]["description"])
        self.assertEqual(calculator["function"]["parameters"], original["function"]["parameters"])
        prefixed = SOURCE_PREFIX["git"] + "calculator"
        self.assertIn(prefixed, names)
        self.assertEqual(bindings["calculator"].kind, "local")
        self.assertEqual(bindings[prefixed].kind, "mcp")
        self.assertEqual(bindings[prefixed].raw_name, "calculator")
        self.assertEqual(bindings[prefixed].server_id, "git")
        self.assertEqual(bindings["git_git_status"].raw_name, "git_status")
        self.assertNotIn("git_status", names)
        self.assertNotIn("git_status", HANDLERS)
        self.assertNotIn(prefixed, HANDLERS)

        messages = [{"role": "user", "content": "Посчитай, сколько будет 17 умножить на 24, и посмотри, какие файлы в репозитории сейчас изменены."}]
        payload = assemble_chat_payload(messages, tools=merged)
        self.assertIn("messages", payload)
        self.assertEqual(payload["tools"], merged)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            emit_request_body(payload)
        printed = buf.getvalue()
        self.assertIn("=== request-body ===", printed)
        body = json.loads(printed.split("=== request-body ===", 1)[1])
        self.assertEqual(body["messages"], messages)
        self.assertEqual(
            [item["function"]["name"] for item in body["tools"]],
            names,
        )

    def test_second_server_keeps_its_prefix(self) -> None:
        local = [_schema("read_local_text", "local")]
        servers = [
            ServerTools("filesystem", True, "установлено", [
                {"name": "list_dir", "description": "fs", "inputSchema": {"type": "object"}},
            ]),
            ServerTools("git", True, "установлено", [
                {"name": "list_dir", "description": "git", "inputSchema": {"type": "object"}},
            ]),
        ]
        merged, bindings = merge_tool_schemas(local, servers)
        names = [item["function"]["name"] for item in merged]
        self.assertEqual(names[1], "filesystem_list_dir")
        self.assertEqual(bindings["filesystem_list_dir"].server_id, "filesystem")
        prefixed = SOURCE_PREFIX["git"] + "list_dir"
        self.assertEqual(names[2], prefixed)
        self.assertEqual(bindings[prefixed].server_id, "git")
        self.assertEqual(bindings[prefixed].raw_name, "list_dir")

    def test_dot_becomes_underscore_and_call_keeps_raw_name(self) -> None:
        local = [_schema("mail_list_folders", "local")]
        servers = [
            ServerTools(
                "yandex_mail",
                True,
                "установлено",
                [
                    {
                        "name": "mail.list_folders",
                        "description": "папки",
                        "inputSchema": {"type": "object"},
                    },
                    {
                        "name": "mail.delete_message",
                        "description": "",
                        "inputSchema": {"type": "object"},
                    },
                ],
            )
        ]
        merged, bindings = merge_tool_schemas(local, servers)
        names = [item["function"]["name"] for item in merged]
        self.assertEqual(names[0], "mail_list_folders")
        self.assertEqual(bindings["mail_list_folders"].kind, "local")
        prefixed = SOURCE_PREFIX["yandex_mail"] + "mail_list_folders"
        self.assertIn(prefixed, names)
        self.assertEqual(bindings[prefixed].raw_name, "mail.list_folders")
        self.assertEqual(
            bindings["yandex-mail_mail_delete_message"].raw_name,
            "mail.delete_message",
        )
        self.assertNotIn(".", "".join(names))


class StdioEncodingTest(unittest.TestCase):
    def test_cyrillic_trace_survives_charmap_stdout(self) -> None:
        import io
        import sys

        from app.mcp_hub import _prepare_stdio, emit_trace

        _prepare_stdio.done = False
        raw = io.BytesIO()
        text = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")
        previous = sys.stdout
        sys.stdout = text
        try:
            emit_trace("mcp-connect filesystem", "установлено")
        finally:
            sys.stdout = previous
            _prepare_stdio.done = False
        decoded = raw.getvalue().decode("utf-8")
        self.assertIn("=== mcp-connect filesystem ===", decoded)
        self.assertIn("установлено", decoded)


class FilterTest(unittest.TestCase):
    def test_block_stays_out_confirm_keeps_description(self) -> None:
        servers = [
            ServerTools(
                "filesystem",
                True,
                "установлено",
                [
                    {"name": "list_directory", "description": "список", "inputSchema": {"type": "object"}},
                    {"name": "move_file", "description": "перенос", "inputSchema": {"type": "object"}},
                    {"name": "edit_file", "description": "", "inputSchema": {"type": "object"}},
                    {"name": "write_file", "description": "пишет файл на диск", "inputSchema": {"type": "object"}},
                ],
            ),
            ServerTools(
                "git",
                True,
                "установлено",
                [
                    {"name": "git_status", "description": "статус", "inputSchema": {"type": "object"}},
                    {"name": "git_push", "description": "отправка", "inputSchema": {"type": "object"}},
                    {"name": "git_reset", "description": "", "inputSchema": {"type": "object"}},
                    {"name": "git_add", "description": "в индекс", "inputSchema": {"type": "object"}},
                ],
            ),
            ServerTools(
                "yandex_mail",
                True,
                "установлено",
                [
                    {"name": "mail.read_message", "description": "читает", "inputSchema": {"type": "object"}},
                    {"name": "mail.delete_message", "description": "", "inputSchema": {"type": "object"}},
                ],
            ),
        ]
        merged, bindings = merge_tool_schemas(TOOL_SCHEMAS, servers)
        names = [item["function"]["name"] for item in merged]
        for local_name in (
            "get_current_time",
            "calculator",
            "yandex_mail_search",
            "yandex_calendar_search",
            "bitrix_tasks_search",
            "epub_to_text",
            "read_local_text",
            "session_usage",
            "save_memory",
            "save_profile",
            "ask_agent",
            "jira_search",
            "confluence_pages",
        ):
            self.assertIn(local_name, names)
        self.assertIn("filesystem_list_directory", names)
        self.assertIn("git_git_status", names)
        self.assertIn("yandex-mail_mail_read_message", names)
        self.assertNotIn("move_file", names)
        self.assertNotIn("filesystem_move_file", names)
        self.assertNotIn("git_push", names)
        self.assertNotIn("git_git_push", names)
        self.assertIn("filesystem_edit_file", names)
        self.assertIn("filesystem_write_file", names)
        self.assertIn("git_git_reset", names)
        self.assertIn("git_git_add", names)
        self.assertIn("yandex-mail_mail_delete_message", names)
        self.assertNotIn("mail.read_message", names)
        self.assertNotIn("mail.delete_message", names)
        by_name = {item["function"]["name"]: item["function"]["description"] for item in merged}
        self.assertTrue(by_name["filesystem_edit_file"].strip())
        self.assertIn("не откат коммитов", by_name["git_git_reset"])
        self.assertIn("Корзину", by_name["yandex-mail_mail_delete_message"])
        self.assertEqual(
            bindings["yandex-mail_mail_read_message"].raw_name, "mail.read_message"
        )
        self.assertEqual(
            bindings["yandex-mail_mail_delete_message"].raw_name,
            "mail.delete_message",
        )
        for name in names:
            self.assertRegex(name, r"^[a-zA-Z0-9_-]+$")
        self.assertEqual(by_name["filesystem_write_file"], "пишет файл на диск")
        self.assertFalse(bindings["filesystem_list_directory"].needs_confirm)
        self.assertTrue(bindings["filesystem_edit_file"].needs_confirm)
        self.assertTrue(bindings["git_git_add"].needs_confirm)
        self.assertNotIn("filesystem_move_file", bindings)
        self.assertNotIn("git_git_push", bindings)


class ScriptGate(CallGate):
    def __init__(self, answers: list[str]) -> None:
        super().__init__()
        self.answers = list(answers)
        self.lines: list[str] = []

    async def _read_answer(self, line: str) -> str:
        self.lines.append(line)
        if not self.answers:
            return "n"
        return self.answers.pop(0)


class DispatchTest(unittest.IsolatedAsyncioTestCase):
    async def test_local_and_mcp_names_in_one_run(self) -> None:
        servers = [
            ServerTools(
                "git",
                True,
                "установлено",
                [{"name": "git_status", "description": "статус", "inputSchema": {"type": "object"}}],
            )
        ]
        _merged, bindings = merge_tool_schemas(TOOL_SCHEMAS, servers)

        class Hub:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, dict]] = []

            async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
                self.calls.append((server_id, raw_name, arguments))
                return {"ok": True, "result": {"changed": ["a.txt"]}}

        hub = Hub()
        local = await execute_named_tool("calculator", {"expression": "17*24"}, bindings, hub)  # type: ignore[arg-type]
        mcp = await execute_named_tool("git_git_status", {}, bindings, hub)  # type: ignore[arg-type]
        self.assertEqual(local.get("result"), 408)
        self.assertEqual(hub.calls, [("git", "git_status", {})])
        self.assertTrue(mcp.get("ok"))
        self.assertNotIn("git_status", HANDLERS)

    async def test_confirm_blocks_until_y_and_series_is_one_reply(self) -> None:
        servers = [
            ServerTools(
                "git",
                True,
                "установлено",
                [
                    {"name": "git_add", "description": "в индекс", "inputSchema": {"type": "object"}},
                    {"name": "git_commit", "description": "коммит", "inputSchema": {"type": "object"}},
                    {"name": "git_reset", "description": "", "inputSchema": {"type": "object"}},
                    {"name": "move_file", "description": "перенос", "inputSchema": {"type": "object"}},
                ],
            )
        ]
        _merged, bindings = merge_tool_schemas([], servers)

        class Hub:
            def __init__(self) -> None:
                self.calls: list[str] = []

            async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
                self.calls.append(raw_name)
                return {"ok": True, "result": {"server": server_id}}

        hub = Hub()
        denied = ScriptGate([])
        refused = await execute_named_tool("git_git_add", {}, bindings, hub, denied)  # type: ignore[arg-type]
        self.assertFalse(refused.get("ok"))
        self.assertEqual(refused.get("error_kind"), "not_allowed")
        self.assertEqual(hub.calls, [])
        self.assertTrue(denied.lines[0].startswith("Подтверждение:"))
        self.assertIn("y/n?", denied.lines[0])

        blocked = await execute_named_tool("git_move_file", {}, bindings, hub, ScriptGate(["y"]))  # type: ignore[arg-type]
        self.assertFalse(blocked.get("ok"))
        self.assertEqual(hub.calls, [])

        gate = ScriptGate(["y", "n"])
        added = await execute_named_tool("git_git_add", {}, bindings, hub, gate)  # type: ignore[arg-type]
        committed = await execute_named_tool("git_git_commit", {}, bindings, hub, gate)  # type: ignore[arg-type]
        reset = await execute_named_tool("git_git_reset", {}, bindings, hub, gate)  # type: ignore[arg-type]
        self.assertTrue(added.get("ok"))
        self.assertTrue(committed.get("ok"))
        self.assertEqual(hub.calls, ["git_add", "git_commit"])
        self.assertFalse(reset.get("ok"))
        self.assertEqual(len(gate.lines), 2)
        self.assertIn("не откат коммитов", gate.lines[1])

    async def test_model_name_calls_raw_mail_tool(self) -> None:
        servers = [
            ServerTools(
                "yandex_mail",
                True,
                "установлено",
                [{"name": "mail.list_folders", "description": "папки", "inputSchema": {"type": "object"}}],
            )
        ]
        merged, bindings = merge_tool_schemas([], servers)
        self.assertEqual(merged[0]["function"]["name"], "yandex-mail_mail_list_folders")

        class Hub:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str]] = []

            async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
                self.calls.append((server_id, raw_name))
                return {"ok": True, "result": {}}

        hub = Hub()
        result = await execute_named_tool("yandex-mail_mail_list_folders", {}, bindings, hub)  # type: ignore[arg-type]
        self.assertTrue(result.get("ok"))
        self.assertEqual(hub.calls, [("yandex_mail", "mail.list_folders")])


class MailHeaderTest(unittest.TestCase):
    def test_authorization_and_url(self) -> None:
        self.assertEqual(YANDEX_MAIL_MCP_URL, "https://mcp.360.yandex.net/v1/mail/mcp")
        client = mail_http_client("sample-token")
        try:
            self.assertEqual(client.headers["Authorization"], "OAuth sample-token")
        finally:
            asyncio.run(client.aclose())


@pytest.mark.live(needs="npx")
class LiveServersTest(unittest.IsolatedAsyncioTestCase):
    async def test_connect_list_and_readonly_call(self) -> None:
        saved = os.environ.pop(YANDEX_MAIL_OAUTH_ENV, None)
        hub = McpHub()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                await hub.open()
            trace = buf.getvalue()
            self.assertIn("=== mcp-connect filesystem ===", trace)
            self.assertIn("=== mcp-connect git ===", trace)
            self.assertIn("=== mcp-connect yandex_mail ===", trace)
            self.assertIn("не установлено: нет токена", trace)
            self.assertNotIn("=== request-body ===", trace)
            by_id = {item.server_id: item for item in hub.servers}
            self.assertFalse(by_id["yandex_mail"].connected)
            for server_id in ("filesystem", "git"):
                self.assertTrue(by_id[server_id].connected, by_id[server_id].detail)
                self.assertTrue(by_id[server_id].tools, trace)
                self.assertIn(f"=== mcp-list {server_id} ===", trace)
                listed = json.loads(trace.split(f"=== mcp-list {server_id} ===", 1)[1].split("===", 1)[0])
                self.assertEqual([item["name"] for item in listed], [item["name"] for item in by_id[server_id].tools])
            safe = {
                "filesystem": {"list_directory", "list_allowed_directories", "directory_tree"},
                "git": {"git_status", "git_log", "git_diff_unstaged", "git_diff_staged"},
            }
            for server_id, names in safe.items():
                tool = next((item for item in by_id[server_id].tools if item["name"] in names), None)
                self.assertIsNotNone(tool, [item["name"] for item in by_id[server_id].tools])
                assert tool is not None
                self.assertNotIn(tool["name"], HANDLERS)
                if tool["name"] == "list_directory":
                    args = {"path": str(ROOT)}
                elif tool["name"].startswith("git_"):
                    args = {"repo_path": str(ROOT)}
                else:
                    args = {}
                result = await hub.call(server_id, tool["name"], args)
                self.assertTrue(result.get("ok"), result)
        finally:
            await hub.close()
            if saved is not None:
                os.environ[YANDEX_MAIL_OAUTH_ENV] = saved


if __name__ == "__main__":
    unittest.main()
