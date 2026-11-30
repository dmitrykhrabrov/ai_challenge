"""Границы дня 17: журнал, список, tools, вызов, результат."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import unittest
from decimal import Decimal

import pytest

from mcp.server.mcpserver.exceptions import ToolError

from app.mcp_hub import (
    CallGate,
    McpHub,
    ServerTools,
    execute_named_tool,
    merge_tool_schemas,
    read_confirmation_line,
)
from app.transactions_server import (
    TYPES,
    build_server,
    needs_reload,
    publish_startup,
    reclassify_guard,
    set_fraud_mark_guard,
    startup_lines,
)


def _record(name: str, description: str, properties: dict) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
        },
    }


class JournalLoadTest(unittest.TestCase):
    def test_reload_only_when_count_differs(self) -> None:
        self.assertFalse(needs_reload(6_362_620))
        self.assertTrue(needs_reload(0))
        self.assertTrue(needs_reload(6_362_619))

    def test_startup_lines_match_connect_trace(self) -> None:
        text = startup_lines(
            6_362_620,
            Decimal("9839.64"),
            __import__("datetime").datetime(2026, 5, 27, 0, 0, 0),
            [11, 12, 13, 14],
        )
        self.assertIn("строк 6362620", text)
        self.assertIn("amount 9839.64", text)
        self.assertIn("dateTime 2026-05-27T00:00:00", text)
        self.assertIn("example_id_1 11", text)
        self.assertIn("example_id_4 14", text)


@pytest.mark.live(needs="pg")
class StartupConnectLiveTest(unittest.IsolatedAsyncioTestCase):
    async def test_lifespan_publishes_journal_report(self) -> None:
        server = build_server()
        async with server.settings.lifespan(server):
            text = server.instructions or ""
        self.assertIn("строк 6362620", text)
        self.assertIn("amount 9839.64", text)
        self.assertIn("dateTime 2026-05-27T00:00:00", text)
        self.assertIn("example_id_1", text)
        self.assertIn("example_id_4", text)


class StartupConnectTest(unittest.TestCase):
    def test_public_instructions_stay_readable(self) -> None:
        server = build_server()
        publish_startup(server, "строк 6362620")
        self.assertEqual(server.instructions, "строк 6362620")


class ToolListAndRequestTest(unittest.IsolatedAsyncioTestCase):
    async def test_nine_tools_reach_the_model_array(self) -> None:
        server = build_server()
        listed = await server.list_tools()
        records = []
        for tool in listed:
            data = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
            records.append(
                {
                    "name": data["name"],
                    "description": data.get("description") or "",
                    "inputSchema": data.get("inputSchema") or {},
                }
            )
        names = [item["name"] for item in records]
        self.assertEqual(
            names,
            [
                "daily_turnover",
                "period_report",
                "set_fraud_mark",
                "reclassify_type",
                "delete_transaction",
                "search_transactions",
                "summarize_transactions",
                "save_report",
                "run_report_pipeline",
            ],
        )
        by_name = {item["name"]: item for item in records}
        self.assertEqual(
            set(by_name["daily_turnover"]["inputSchema"]["properties"]),
            {"date_from", "date_to"},
        )
        self.assertEqual(
            set(by_name["period_report"]["inputSchema"]["properties"]),
            {"date_from", "date_to"},
        )
        self.assertEqual(
            set(by_name["set_fraud_mark"]["inputSchema"]["properties"]),
            {"id", "is_fraud"},
        )
        self.assertEqual(
            set(by_name["reclassify_type"]["inputSchema"]["properties"]),
            {"id", "type"},
        )
        self.assertEqual(
            set(by_name["delete_transaction"]["inputSchema"]["properties"]),
            {"id"},
        )
        self.assertEqual(
            set(by_name["search_transactions"]["inputSchema"]["properties"]),
            {"date_from", "date_to"},
        )
        self.assertEqual(
            set(by_name["summarize_transactions"]["inputSchema"]["properties"]),
            {"date_from", "date_to", "rows"},
        )
        self.assertEqual(
            set(by_name["save_report"]["inputSchema"]["properties"]),
            {"report"},
        )
        self.assertEqual(
            set(by_name["run_report_pipeline"]["inputSchema"]["properties"]),
            {"date_from", "date_to"},
        )
        for name in ("set_fraud_mark", "reclassify_type", "delete_transaction"):
            self.assertIn("После применения", by_name[name]["description"])
        for name in (
            "search_transactions",
            "summarize_transactions",
            "save_report",
            "run_report_pipeline",
        ):
            self.assertTrue(by_name[name]["description"].strip())
        self.assertIn("файл", by_name["run_report_pipeline"]["description"])

        merged, bindings = merge_tool_schemas(
            [],
            [ServerTools("transactions", True, "установлено", records)],
        )
        exposed = [item["function"]["name"] for item in merged]
        for name in (
            "transactions_daily_turnover",
            "transactions_period_report",
            "transactions_set_fraud_mark",
            "transactions_reclassify_type",
            "transactions_delete_transaction",
            "transactions_search_transactions",
            "transactions_run_report_pipeline",
        ):
            self.assertIn(name, exposed)
        self.assertNotIn("transactions_summarize_transactions", exposed)
        self.assertNotIn("transactions_save_report", exposed)
        self.assertNotIn("daily_turnover", exposed)
        self.assertFalse(bindings["transactions_daily_turnover"].needs_confirm)
        self.assertFalse(bindings["transactions_period_report"].needs_confirm)
        self.assertFalse(bindings["transactions_search_transactions"].needs_confirm)
        self.assertTrue(bindings["transactions_delete_transaction"].needs_confirm)
        self.assertTrue(bindings["transactions_run_report_pipeline"].needs_confirm)
        self.assertNotIn("transactions_summarize_transactions", bindings)
        self.assertNotIn("transactions_save_report", bindings)
        self.assertIn("После применения", bindings["transactions_set_fraud_mark"].description)


class CallGateTest(unittest.IsolatedAsyncioTestCase):
    async def test_read_skips_confirm_and_denial_does_not_call(self) -> None:
        records = [
            _record("daily_turnover", "чтение оборота", {"date_from": {}, "date_to": {}}),
            _record(
                "set_fraud_mark",
                "После применения у проводки другой признак мошенничества.",
                {"id": {}, "is_fraud": {}},
            ),
        ]
        _merged, bindings = merge_tool_schemas(
            [],
            [ServerTools("transactions", True, "установлено", records)],
        )

        class Hub:
            def __init__(self) -> None:
                self.calls: list[str] = []

            async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
                self.calls.append(raw_name)
                return {"ok": True, "result": {"content": [{"text": "день PAYMENT"}]}}

        hub = Hub()
        gate = CallGate()

        async def deny(line: str) -> str:
            self.assertIn("Подтверждение:", line)
            return "n"

        gate._read_answer = deny  # type: ignore[method-assign]
        read = await execute_named_tool(
            "transactions_daily_turnover",
            {"date_from": "2026-05-27", "date_to": "2026-05-27"},
            bindings,
            hub,  # type: ignore[arg-type]
            gate,
        )
        denied = await execute_named_tool(
            "transactions_set_fraud_mark",
            {"id": 4, "is_fraud": 1},
            bindings,
            hub,  # type: ignore[arg-type]
            gate,
        )
        self.assertTrue(read["ok"])
        self.assertEqual(hub.calls, ["daily_turnover"])
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error_kind"], "not_allowed")
        self.assertEqual(denied["executed"], False)
        self.assertEqual(denied["server"], "transactions")
        self.assertEqual(denied["effects"], [])


class CallTraceTest(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_is_error_without_success_card(self) -> None:
        hub = McpHub()

        class Slow:
            async def call_tool(self, raw_name: str, arguments: dict) -> dict:
                await asyncio.sleep(30)
                return {"isError": False}

        hub._clients["transactions"] = Slow()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            payload = await hub.call("transactions", "daily_turnover", {"date_from": "2026-05-28"})
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_kind"], "timeout")
        self.assertEqual(payload["executed"], "unknown")
        self.assertEqual(payload["server"], "transactions")
        self.assertEqual(payload["raw_name"], "daily_turnover")
        self.assertEqual(payload["effects"], [])
        self.assertNotIn("amount", json.dumps(payload, ensure_ascii=False))
        trace = buf.getvalue()
        self.assertIn("=== mcp-call transactions ===", trace)
        self.assertIn("daily_turnover", trace)
        self.assertIn("timeout", trace)

    async def test_error_result_is_not_a_success_card(self) -> None:
        hub = McpHub()

        class Boom:
            async def call_tool(self, raw_name: str, arguments: dict):
                from mcp.types import CallToolResult, TextContent

                return CallToolResult(
                    content=[TextContent(type="text", text="нет проводки с таким id")],
                    isError=True,
                )

        hub._clients["transactions"] = Boom()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            payload = await hub.call("transactions", "set_fraud_mark", {"id": 9999999999})
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_kind"], "tool_error")
        self.assertEqual(payload["executed"], "unknown")
        self.assertEqual(payload["server"], "transactions")
        self.assertIn("нет проводки", payload["message"])
        self.assertNotIn("is_fraud", buf.getvalue())
        self.assertIn("tool_error", buf.getvalue())


class ConfirmAndStartupTest(unittest.IsolatedAsyncioTestCase):
    def test_tty_reads_stdin(self) -> None:
        import sys

        class Tty:
            def isatty(self) -> bool:
                return True

            def readline(self) -> str:
                return "y\n"

        saved = sys.stdin
        sys.stdin = Tty()  # type: ignore[assignment]
        try:
            self.assertEqual(read_confirmation_line(), "y\n")
        finally:
            sys.stdin = saved

    def test_closed_stdin_reads_console(self) -> None:
        import sys

        class Closed:
            def isatty(self) -> bool:
                return False

            def readline(self) -> str:
                raise AssertionError("stdin уже закрыт")

        class Console:
            def readline(self) -> str:
                return "y\n"

            def __enter__(self) -> "Console":
                return self

            def __exit__(self, *args: object) -> bool:
                return False

        saved = sys.stdin
        sys.stdin = Closed()  # type: ignore[assignment]
        try:
            import builtins

            real_open = builtins.open

            def open_console(path, *args, **kwargs):
                if path == "CONIN$":
                    return Console()
                return real_open(path, *args, **kwargs)

            builtins.open = open_console
            try:
                self.assertEqual(read_confirmation_line(), "y\n")
            finally:
                builtins.open = real_open
        finally:
            sys.stdin = saved

    async def test_app_lifespan_opens_hub_before_yield(self) -> None:
        import app.main as main_module
        import app.scheduler as scheduler_module

        order: list[str] = []

        class Hub:
            async def open(self) -> None:
                order.append("open")

            async def close(self) -> None:
                order.append("close")

        class SchedulerStub:
            async def start(self) -> None:
                order.append("scheduler-start")

            async def stop(self) -> None:
                order.append("scheduler-stop")

        saved = main_module.McpHub
        saved_scheduler = scheduler_module.Scheduler
        main_module.McpHub = Hub  # type: ignore[misc, assignment]
        scheduler_module.Scheduler = SchedulerStub  # type: ignore[misc, assignment]
        try:
            async with main_module.app_lifespan(main_module.app):
                order.append("ready")
        finally:
            main_module.McpHub = saved
            scheduler_module.Scheduler = saved_scheduler
        self.assertEqual(
            order, ["open", "scheduler-start", "ready", "scheduler-stop", "close"]
        )


class GuardTest(unittest.TestCase):
    def test_flag_and_type_rejected_before_storage(self) -> None:
        with self.assertRaises(ToolError):
            set_fraud_mark_guard(2)
        with self.assertRaises(ToolError):
            reclassify_guard("WIRE")
        self.assertEqual(TYPES, ("CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"))


if __name__ == "__main__":
    unittest.main()
