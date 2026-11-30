"""Границы дня 19: инструменты, пайплайн, остановки, подтверждение, следы."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest

from mcp.server.mcpserver.exceptions import ToolError

from app.agent import DEFAULT_SYSTEM
from app.mcp_hub import (
    PIPELINE_TOOL,
    CallGate,
    McpHub,
    ServerTools,
    execute_named_tool,
    merge_tool_schemas,
)
from app.transactions_server import (
    DAY19_FAULT_ENV,
    REPORT_DIR,
    TYPES,
    build_server,
    report_markdown,
    report_rel_path,
    save_markdown,
    summarize_rows,
)

PERIOD = ("2026-05-27", "2026-05-29")
EMPTY_PERIOD = ("2026-05-26", "2026-05-26")


def _report_file(date_from: str, date_to: str) -> Path:
    return REPORT_DIR / f"report-{date_from}_{date_to}.md"


def _keep_clean(case: unittest.TestCase, date_from: str, date_to: str) -> Path:
    path = _report_file(date_from, date_to)
    case.addCleanup(lambda: path.unlink(missing_ok=True))
    return path


async def _records(server) -> list[dict]:
    records = []
    for tool in await server.list_tools():
        data = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
        records.append(
            {
                "name": data["name"],
                "description": data.get("description") or "",
                "inputSchema": data.get("inputSchema") or {},
            }
        )
    return records


async def _call(server, name: str, arguments: dict) -> dict:
    result = await server.call_tool(name, arguments)
    return json.loads(result.content[0].text)


class ToolArrayTest(unittest.IsolatedAsyncioTestCase):
    async def test_nine_tools_and_four_new_have_schema(self) -> None:
        records = await _records(build_server())
        names = [item["name"] for item in records]
        self.assertEqual(len(names), 9)
        for name in (
            "search_transactions",
            "summarize_transactions",
            "save_report",
            "run_report_pipeline",
        ):
            self.assertIn(name, names)
        by_name = {item["name"]: item for item in records}
        for name in (
            "search_transactions",
            "summarize_transactions",
            "save_report",
            "run_report_pipeline",
        ):
            self.assertTrue(by_name[name]["description"].strip())
            self.assertEqual(by_name[name]["inputSchema"]["type"], "object")
        self.assertIn("файл", by_name["run_report_pipeline"]["description"])
        self.assertIn("status ok", by_name["run_report_pipeline"]["description"])

    async def test_array_keeps_read_and_pipeline_hides_inner_steps(self) -> None:
        records = await _records(build_server())
        merged, bindings = merge_tool_schemas(
            [], [ServerTools("transactions", True, "установлено", records)]
        )
        exposed = [item["function"]["name"] for item in merged]
        self.assertIn("transactions_search_transactions", exposed)
        self.assertIn("transactions_" + PIPELINE_TOOL, exposed)
        self.assertNotIn("transactions_summarize_transactions", exposed)
        self.assertNotIn("transactions_save_report", exposed)
        self.assertNotIn("search_transactions", exposed)
        self.assertNotIn(PIPELINE_TOOL, exposed)
        self.assertFalse(bindings["transactions_search_transactions"].needs_confirm)
        self.assertTrue(bindings["transactions_" + PIPELINE_TOOL].needs_confirm)
        self.assertIn("файл", bindings["transactions_" + PIPELINE_TOOL].description)
        self.assertNotIn("transactions_summarize_transactions", bindings)
        self.assertNotIn("transactions_save_report", bindings)

    async def test_one_confirmation_line_names_period_and_path(self) -> None:
        records = await _records(build_server())
        _merged, bindings = merge_tool_schemas(
            [], [ServerTools("transactions", True, "установлено", records)]
        )

        class Hub:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, dict]] = []

            async def call(self, server_id: str, raw_name: str, arguments: dict) -> dict:
                self.calls.append((server_id, raw_name, arguments))
                return {"ok": True, "result": {"status": "ok"}}

        class ScriptGate(CallGate):
            def __init__(self, answer: str) -> None:
                super().__init__()
                self.answer = answer
                self.lines: list[str] = []

            async def _read_answer(self, line: str) -> str:
                self.lines.append(line)
                return self.answer

        hub = Hub()
        gate = ScriptGate("y")
        visible = "transactions_" + PIPELINE_TOOL
        result = await execute_named_tool(
            visible,
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
            bindings,
            hub,  # type: ignore[arg-type]
            gate,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(len(gate.lines), 1)
        line = gate.lines[0]
        self.assertIn(PERIOD[0], line)
        self.assertIn(PERIOD[1], line)
        self.assertIn(report_rel_path(PERIOD[0], PERIOD[1]), line)
        self.assertTrue(line.endswith("y/n?"))
        self.assertEqual(
            hub.calls, [("transactions", PIPELINE_TOOL, {"date_from": PERIOD[0], "date_to": PERIOD[1]})]
        )

        denied_gate = ScriptGate("n")
        denied_hub = Hub()
        denied = await execute_named_tool(
            visible,
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
            bindings,
            denied_hub,  # type: ignore[arg-type]
            denied_gate,  # type: ignore[arg-type]
        )
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error_kind"], "not_allowed")
        self.assertEqual(denied["server"], "transactions")
        self.assertEqual(denied["executed"], False)
        self.assertEqual(denied["effects"], [])
        self.assertEqual(denied_hub.calls, [])
        self.assertEqual(len(denied_gate.lines), 1)

        read = await execute_named_tool(
            "transactions_search_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
            bindings,
            hub,  # type: ignore[arg-type]
            denied_gate,  # type: ignore[arg-type]
        )
        self.assertTrue(read["ok"])
        self.assertEqual(len(denied_gate.lines), 1)

    async def test_pipeline_trace_has_fields_and_no_report(self) -> None:
        hub = McpHub()
        envelope = {
            "status": "ok",
            "completed": True,
            "failed_step": None,
            "code": None,
            "saved": True,
            "count": 12,
            "bytes": 321,
            "checksum": "sha256:" + "ab" * 32,
            "path": report_rel_path(PERIOD[0], PERIOD[1]),
            "report": {"period": {"date_from": PERIOD[0], "date_to": PERIOD[1]}},
            "steps": [
                {"step": "search", "status": "ok", "count": 3},
                {"step": "summarize", "status": "ok", "count": 12},
                {"step": "save", "status": "ok", "bytes": 321},
            ],
            "error": None,
            "partial": False,
            "effects": [report_rel_path(PERIOD[0], PERIOD[1])],
        }

        class Client:
            async def call_tool(self, raw_name: str, arguments: dict):
                from mcp.types import CallToolResult, TextContent

                return CallToolResult(
                    content=[TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))]
                )

        hub._clients["transactions"] = Client()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            payload = await hub.call(
                "transactions",
                PIPELINE_TOOL,
                {"date_from": PERIOD[0], "date_to": PERIOD[1]},
            )
        self.assertTrue(payload["ok"])
        trace = buf.getvalue()
        call_body = trace.split("=== mcp-call transactions ===", 1)[1]
        self.assertIn(PIPELINE_TOOL, call_body)
        self.assertNotIn('"report"', call_body)
        self.assertNotIn('"period"', call_body)
        self.assertIn("=== day19-pipeline ===", trace)
        pipeline_body = trace.split("=== day19-pipeline ===", 1)[1]
        for field in (
            "status: ok",
            "completed: true",
            "failed_step: null",
            "code: null",
            "saved: true",
            "count: 12",
            "bytes: 321",
            "checksum: sha256:",
            f"path: {report_rel_path(PERIOD[0], PERIOD[1])}",
            "search ok",
            "summarize ok",
            "save ok",
        ):
            self.assertIn(field, pipeline_body)
        self.assertNotIn('"report"', pipeline_body)


class LiveJournalTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server = build_server()
        async with self.server.settings.lifespan(self.server):
            pass


class SearchTest(LiveJournalTest):
    async def test_search_matches_daily_turnover_and_has_all_fields(self) -> None:
        search = await _call(
            self.server,
            "search_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[0]},
        )
        daily = await _call(
            self.server,
            "daily_turnover",
            {"date_from": PERIOD[0], "date_to": PERIOD[0]},
        )
        self.assertEqual(search["status"], "ok")
        self.assertTrue(search["rows"])
        for row in search["rows"]:
            self.assertEqual(
                set(row),
                {"day", "type", "count", "amount", "isFraud", "isFlaggedFraud"},
            )
        self.assertEqual(
            [(r["day"], r["type"], r["count"], r["amount"]) for r in search["rows"]],
            [(r["day"], r["type"], r["count"], r["amount"]) for r in daily],
        )

    async def test_search_empty_period_is_success(self) -> None:
        search = await _call(
            self.server,
            "search_transactions",
            {"date_from": EMPTY_PERIOD[0], "date_to": EMPTY_PERIOD[1]},
        )
        self.assertEqual(search, {"status": "empty", "rows": []})


class SummaryTest(LiveJournalTest):
    async def test_summarize_five_types_and_totals(self) -> None:
        search = await _call(
            self.server,
            "search_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
        )
        summary = await _call(
            self.server,
            "summarize_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[1], "rows": search["rows"]},
        )
        period = await _call(
            self.server,
            "period_report",
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
        )
        self.assertEqual(summary["status"], "ok")
        report = summary["report"]
        self.assertEqual([item["type"] for item in report["by_type"]], list(TYPES))
        expected = {item["type"]: item for item in period}
        for item in report["by_type"]:
            self.assertEqual(item["count"], expected[item["type"]]["count"])
            self.assertEqual(item["amount"], expected[item["type"]]["amount"])
            self.assertEqual(item["isFraud"], expected[item["type"]]["isFraud"])
            self.assertEqual(
                item["isFlaggedFraud"], expected[item["type"]]["isFlaggedFraud"]
            )
        self.assertEqual(
            report["total_count"], sum(item["count"] for item in report["by_type"])
        )
        self.assertEqual(
            Decimal(report["total_amount"]),
            sum((Decimal(item["amount"]) for item in report["by_type"]), Decimal("0")),
        )
        self.assertEqual(report["days"], len({row["day"] for row in search["rows"]}))
        self.assertEqual(report["period"], {"date_from": PERIOD[0], "date_to": PERIOD[1]})

    async def test_summarize_empty_rows_is_empty_without_report(self) -> None:
        summary = summarize_rows(PERIOD[0], PERIOD[1], [])
        self.assertEqual(summary, {"status": "empty", "report": None})

    async def test_summarize_rejects_unknown_type(self) -> None:
        with self.assertRaises(ToolError):
            summarize_rows(
                PERIOD[0],
                PERIOD[1],
                [
                    {
                        "day": PERIOD[0],
                        "type": "WIRE",
                        "count": 1,
                        "amount": "1",
                        "isFraud": 0,
                        "isFlaggedFraud": 0,
                    }
                ],
            )


@pytest.mark.live(needs="pg")
class PeriodTotalsRepositoryLiveTest(unittest.TestCase):
    def test_period_totals_match_old_path_and_daily_sum(self) -> None:
        from app.repositories.transactions_pg import PostgresTransactionRepository

        repository = PostgresTransactionRepository()
        totals = repository.period_totals(*PERIOD)
        self.assertEqual([item["type"] for item in totals], list(TYPES))

        # Прежний путь: search_transactions + summarize_transactions.
        old_path = summarize_rows(PERIOD[0], PERIOD[1], repository.search_rows(*PERIOD))
        self.assertEqual(old_path["status"], "ok")
        self.assertEqual(totals, old_path["report"]["by_type"])

        # Прямая сверка с БД: сумма трёх однодневных сводок равна сводке за период.
        daily = [
            repository.period_totals(day, day)
            for day in ("2026-05-27", "2026-05-28", "2026-05-29")
        ]
        for index, item in enumerate(totals):
            self.assertEqual(
                item["count"],
                sum(day[index]["count"] for day in daily),
            )
            self.assertEqual(
                item["isFraud"],
                sum(day[index]["isFraud"] for day in daily),
            )
            self.assertEqual(
                item["isFlaggedFraud"],
                sum(day[index]["isFlaggedFraud"] for day in daily),
            )
            self.assertEqual(
                Decimal(item["amount"]),
                sum((Decimal(day[index]["amount"]) for day in daily), Decimal("0")),
            )


class SaveTest(LiveJournalTest):
    async def _report(self) -> dict:
        search = await _call(
            self.server,
            "search_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
        )
        summary = await _call(
            self.server,
            "summarize_transactions",
            {"date_from": PERIOD[0], "date_to": PERIOD[1], "rows": search["rows"]},
        )
        return summary["report"]

    async def test_markdown_template_bytes_checksum_and_determinism(self) -> None:
        target = _keep_clean(self, *PERIOD)
        report = await self._report()
        first = await _call(self.server, "save_report", {"report": report})
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["path"], report_rel_path(*PERIOD))
        self.assertTrue(first["checksum"].startswith("sha256:"))
        self.assertTrue(target.is_file())
        raw = target.read_bytes()
        self.assertEqual(first["bytes"], len(raw))
        self.assertEqual(first["checksum"], "sha256:" + hashlib.sha256(raw).hexdigest())
        self.assertEqual(first["count"], report["total_count"])
        text = raw.decode("utf-8")
        self.assertNotIn("\r", text)
        self.assertTrue(text.endswith("\n"))
        self.assertTrue(
            text.startswith(
                f"# Отчёт по проводкам\n\nПериод: {PERIOD[0]} — {PERIOD[1]}\n\n"
            )
        )
        self.assertIn("| Тип | Проводок | Сумма | isFraud | isFlaggedFraud |", text)
        self.assertIn("|---|---:|---:|---:|---:|", text)
        positions = [text.index(f"| {kind} |") for kind in TYPES]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("| Итого |", text)
        self.assertIn(f"Дней с проводками: {report['days']}", text)
        second = await _call(self.server, "save_report", {"report": report})
        self.assertEqual(second, first)
        self.assertEqual(target.read_bytes(), raw)
        self.assertEqual(list(REPORT_DIR.glob(".report-*.tmp")), [])

    async def test_empty_and_incomplete_report_not_written(self) -> None:
        target = _keep_clean(self, *EMPTY_PERIOD)
        with self.assertRaises(ToolError):
            save_markdown({})
        with self.assertRaises(ToolError):
            report_markdown(
                {
                    "period": {"date_from": EMPTY_PERIOD[0], "date_to": EMPTY_PERIOD[1]},
                    "by_type": [],
                    "total_count": 0,
                    "total_amount": "0",
                    "days": 0,
                }
            )
        zeros = [
            {
                "type": kind,
                "count": 0,
                "amount": "0",
                "isFraud": 0,
                "isFlaggedFraud": 0,
            }
            for kind in TYPES
        ]
        with self.assertRaises(ToolError):
            save_markdown(
                {
                    "period": {"date_from": EMPTY_PERIOD[0], "date_to": EMPTY_PERIOD[1]},
                    "by_type": zeros,
                    "total_count": 0,
                    "total_amount": "0",
                    "days": 0,
                }
            )
        self.assertFalse(target.exists())

    async def test_failed_replace_keeps_previous_file_and_no_temp(self) -> None:
        target = _keep_clean(self, *PERIOD)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        target.write_text("старый отчёт\n", encoding="utf-8")
        report = await self._report()
        with mock.patch(
            "app.transactions_server.os.replace", side_effect=OSError("replace сломан")
        ):
            with self.assertRaises(ToolError):
                save_markdown(report)
        self.assertEqual(target.read_text(encoding="utf-8"), "старый отчёт\n")
        self.assertEqual(list(REPORT_DIR.glob(".report-*.tmp")), [])


class PipelineTest(LiveJournalTest):
    async def test_pipeline_success_three_steps_and_file(self) -> None:
        target = _keep_clean(self, *PERIOD)
        envelope = await _call(
            self.server,
            PIPELINE_TOOL,
            {"date_from": PERIOD[0], "date_to": PERIOD[1]},
        )
        self.assertEqual(envelope["status"], "ok")
        self.assertTrue(envelope["completed"])
        self.assertIsNone(envelope["failed_step"])
        self.assertIsNone(envelope["code"])
        self.assertTrue(envelope["saved"])
        self.assertIsNone(envelope["error"])
        self.assertFalse(envelope["partial"])
        self.assertEqual(
            [step["step"] for step in envelope["steps"]],
            ["search", "summarize", "save"],
        )
        self.assertEqual([step["status"] for step in envelope["steps"]], ["ok", "ok", "ok"])
        self.assertGreater(envelope["count"], 0)
        self.assertGreater(envelope["bytes"], 0)
        self.assertTrue(envelope["checksum"].startswith("sha256:"))
        self.assertEqual(envelope["path"], report_rel_path(*PERIOD))
        self.assertEqual(envelope["effects"], [envelope["path"]])
        self.assertEqual(
            envelope["report"]["period"], {"date_from": PERIOD[0], "date_to": PERIOD[1]}
        )
        raw = target.read_bytes()
        self.assertEqual(envelope["bytes"], len(raw))
        self.assertEqual(envelope["checksum"], "sha256:" + hashlib.sha256(raw).hexdigest())

    async def test_empty_first_step_stops_without_touching_file(self) -> None:
        target = _keep_clean(self, *EMPTY_PERIOD)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        target.write_text("не трогать\n", encoding="utf-8")
        envelope = await _call(
            self.server,
            PIPELINE_TOOL,
            {"date_from": EMPTY_PERIOD[0], "date_to": EMPTY_PERIOD[1]},
        )
        self.assertEqual(envelope["status"], "stopped")
        self.assertFalse(envelope["completed"])
        self.assertEqual(envelope["failed_step"], "search")
        self.assertEqual(envelope["code"], "empty")
        self.assertFalse(envelope["saved"])
        self.assertIsNone(envelope["report"])
        self.assertIsNone(envelope["bytes"])
        self.assertIsNone(envelope["checksum"])
        self.assertIsNone(envelope["path"])
        self.assertEqual(envelope["effects"], [])
        self.assertEqual([step["step"] for step in envelope["steps"]], ["search"])
        self.assertEqual(envelope["steps"][0]["status"], "empty")
        self.assertEqual(target.read_text(encoding="utf-8"), "не трогать\n")

    async def test_fault_summarize_stops_before_save(self) -> None:
        target = _keep_clean(self, "2026-05-28", "2026-05-29")
        self.assertFalse(target.exists())
        with mock.patch.dict(os.environ, {DAY19_FAULT_ENV: "summarize"}):
            envelope = await _call(
                self.server,
                PIPELINE_TOOL,
                {"date_from": "2026-05-28", "date_to": "2026-05-29"},
            )
        self.assertEqual(envelope["status"], "stopped")
        self.assertEqual(envelope["failed_step"], "summarize")
        self.assertEqual(envelope["code"], "step_error")
        self.assertFalse(envelope["saved"])
        self.assertIsNone(envelope["report"])
        self.assertIsNone(envelope["bytes"])
        self.assertIsNone(envelope["checksum"])
        self.assertEqual(
            [step["step"] for step in envelope["steps"]], ["search", "summarize"]
        )
        self.assertEqual(envelope["steps"][0]["status"], "ok")
        self.assertEqual(envelope["steps"][1]["status"], "error")
        self.assertFalse(target.exists())

    async def test_fault_save_stops_after_summarize(self) -> None:
        target = _keep_clean(self, "2026-05-28", "2026-05-29")
        with mock.patch.dict(os.environ, {DAY19_FAULT_ENV: "save"}):
            envelope = await _call(
                self.server,
                PIPELINE_TOOL,
                {"date_from": "2026-05-28", "date_to": "2026-05-29"},
            )
        self.assertEqual(envelope["status"], "stopped")
        self.assertEqual(envelope["failed_step"], "save")
        self.assertEqual(envelope["code"], "step_error")
        self.assertFalse(envelope["saved"])
        self.assertIsNone(envelope["report"])
        self.assertIsNone(envelope["bytes"])
        self.assertIsNone(envelope["checksum"])
        self.assertEqual(
            [step["step"] for step in envelope["steps"]],
            ["search", "summarize", "save"],
        )
        self.assertEqual(
            [step["status"] for step in envelope["steps"]], ["ok", "ok", "error"]
        )
        self.assertFalse(target.exists())
        self.assertEqual(list(REPORT_DIR.glob(".report-*.tmp")), [])

    async def test_fault_search_stops_at_first_step(self) -> None:
        target = _keep_clean(self, "2026-05-28", "2026-05-29")
        with mock.patch.dict(os.environ, {DAY19_FAULT_ENV: "search"}):
            envelope = await _call(
                self.server,
                PIPELINE_TOOL,
                {"date_from": "2026-05-28", "date_to": "2026-05-29"},
            )
        self.assertEqual(envelope["status"], "stopped")
        self.assertEqual(envelope["failed_step"], "search")
        self.assertEqual(envelope["code"], "step_error")
        self.assertFalse(envelope["saved"])
        self.assertIsNone(envelope["report"])
        self.assertEqual([step["step"] for step in envelope["steps"]], ["search"])
        self.assertEqual(envelope["steps"][0]["status"], "error")
        self.assertFalse(target.exists())

    async def test_unknown_fault_value_is_normal_mode(self) -> None:
        target = _keep_clean(self, PERIOD[0], PERIOD[0])
        with mock.patch.dict(os.environ, {DAY19_FAULT_ENV: "другой"}):
            envelope = await _call(
                self.server,
                PIPELINE_TOOL,
                {"date_from": PERIOD[0], "date_to": PERIOD[0]},
            )
        self.assertEqual(envelope["status"], "ok")
        self.assertTrue(target.is_file())


class AgentPromptTest(unittest.TestCase):
    def test_system_prompt_has_envelope_rule(self) -> None:
        self.assertIn("failed_step", DEFAULT_SYSTEM)
        self.assertIn("status ok", DEFAULT_SYSTEM)
        self.assertIn("report", DEFAULT_SYSTEM)
        self.assertIn("не сохранён", DEFAULT_SYSTEM)
        self.assertIn("Не вызывай шаги цепочки вручную", DEFAULT_SYSTEM)


if __name__ == "__main__":
    unittest.main()
