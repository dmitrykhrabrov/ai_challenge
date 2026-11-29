"""Границы дня 18: накопитель сервера, cron, слоты, отчёт, пропуски, чат."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from app import scheduler_server
from app.mcp_hub import SERVER_IDS
from app.scheduler import (
    Scheduler,
    ToolCallError,
    build_report,
    collect_slot,
    format_slot,
    next_journal_day,
    next_slot,
    parse_cron,
    report_slot,
    slots_between,
    traced_call,
    write_missed,
)

JOURNAL = {
    "2026-05-27": [
        {"day": "2026-05-27", "type": "CASH_IN", "count": 2, "amount": "1500.50"},
        {"day": "2026-05-27", "type": "PAYMENT", "count": 3, "amount": "42.00"},
    ],
    "2026-05-28": [
        {"day": "2026-05-28", "type": "CASH_IN", "count": 5, "amount": "10.25"},
    ],
    "2026-05-29": [
        {"day": "2026-05-29", "type": "PAYMENT", "count": 1, "amount": "7.00"},
        {"day": "2026-05-29", "type": "TRANSFER", "count": 2, "amount": "300.00"},
    ],
}


def _save(db: Path, **over):
    payload = {
        "task": "collect",
        "slot": "2026-11-29T14:58",
        "day": "2026-05-27",
        "status": "ok",
        "attempt": 1,
        "period_from": "2026-05-27",
        "period_to": "2026-05-27",
        "facts": [{"type": "CASH_IN", "count": 1, "amount": "10"}],
        "error": "",
    }
    payload.update(over)
    return scheduler_server.save_run_row(db, **payload)


class FakeSchedulerServer:
    """Инструменты сервера без Stdio: те же функции накопителя и журнал-заглушка."""

    def __init__(self, db: Path, journal: dict | None = None) -> None:
        self.db = db
        self.journal = journal if journal is not None else JOURNAL
        self.fail_days: set[str] = set()
        self.calls: list[tuple[str, dict]] = []

    async def call(self, name: str, arguments: dict):
        self.calls.append((name, dict(arguments)))
        if name == "read_runs":
            return scheduler_server.read_runs_window(
                self.db, arguments["slot_from"], arguments["slot_to"]
            )
        if name == "save_run":
            return scheduler_server.save_run_row(self.db, **arguments)
        if name == "fetch_turnover":
            if arguments["date_from"] in self.fail_days:
                raise ToolCallError("отказ хранилища: OperationalError: соединение не принято")
            return [dict(item) for item in self.journal.get(arguments["date_from"], [])]
        raise ToolCallError(f"неизвестный инструмент {name}")

    def named(self, name: str) -> list[dict]:
        return [arguments for called, arguments in self.calls if called == name]


class SlotStorageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "day18" / "scheduler.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_slots_accumulate_one_row_per_slot(self) -> None:
        first = _save(self.db)
        second = _save(
            self.db,
            slot="2026-11-29T14:59",
            day="2026-05-28",
            facts=[{"type": "PAYMENT", "count": 4, "amount": "20.75"}],
        )
        self.assertEqual(first["успешных сборов"], 1)
        self.assertEqual(second["успешных сборов"], 2)
        self.assertTrue(first["записан"] and second["записан"])
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertEqual(len(state["runs"]), 2)
        self.assertEqual(state["last_collected_day"], "2026-05-28")
        self.assertEqual(state["last_run_slot"], "2026-11-29T14:59")
        self.assertEqual([fact["type"] for fact in state["runs"][0]["facts"]], ["CASH_IN"])

    def test_ok_slot_is_not_rewritten(self) -> None:
        _save(self.db)
        with self.assertRaises(ToolError):
            _save(self.db, facts=[{"type": "PAYMENT", "count": 9, "amount": "1"}])
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertEqual(len(state["runs"]), 1)
        self.assertEqual(state["runs"][0]["facts"], [
            {"type": "CASH_IN", "count": 1, "amount": "10"}
        ])

    def test_failed_slot_updates_and_replaces_facts(self) -> None:
        _save(self.db, status="failed", error="первый отказ")
        _save(self.db, status="failed", error="второй отказ", facts=[
            {"type": "TRANSFER", "count": 2, "amount": "5"}
        ])
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertEqual(len(state["runs"]), 1)
        run = state["runs"][0]
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["error"], "второй отказ")
        self.assertEqual([fact["type"] for fact in run["facts"]], ["TRANSFER"])
        self.assertIsNotNone(run["started_at"])

    def test_interrupted_then_ok_is_one_row(self) -> None:
        _save(self.db, status="interrupted", facts=[])
        _save(self.db, facts=[])
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertEqual(len(state["runs"]), 1)
        self.assertEqual(state["runs"][0]["status"], "ok")
        self.assertIsNotNone(state["runs"][0]["finished_at"])

    def test_window_and_global_state(self) -> None:
        for minute in range(10, 15):
            _save(
                self.db,
                slot=f"2026-11-29T10:{minute:02d}",
                day=f"2026-06-{minute - 9:02d}",
            )
        _save(
            self.db,
            slot="2026-11-29T10:20",
            day=None,
            status="missed",
            attempt=0,
            facts=[],
            error="пропуск",
        )
        window = scheduler_server.read_runs_window(
            self.db, "2026-11-29T10:11", "2026-11-29T10:13"
        )
        self.assertEqual(
            [run["slot"] for run in window["runs"]],
            ["2026-11-29T10:11", "2026-11-29T10:12", "2026-11-29T10:13"],
        )
        self.assertEqual(window["last_collected_day"], "2026-06-05")
        self.assertEqual(window["last_run_slot"], "2026-11-29T10:20")

    def test_bad_input_is_refused(self) -> None:
        with self.assertRaises(ToolError):
            _save(self.db, task="other")
        with self.assertRaises(ToolError):
            _save(self.db, status="done")
        with self.assertRaises(ToolError):
            _save(self.db, slot="29.11.2026")
        with self.assertRaises(ToolError):
            _save(
                self.db,
                facts=[
                    {"type": "CASH_IN", "count": 1, "amount": "1"},
                    {"type": "CASH_IN", "count": 2, "amount": "2"},
                ],
            )
        with self.assertRaises(ToolError):
            scheduler_server.read_runs_window(self.db, "2026-11-29T10:20", "2026-11-29T10:00")


class CronTest(unittest.TestCase):
    def test_two_forms(self) -> None:
        self.assertEqual(parse_cron("*/1").step, 1)
        self.assertEqual(parse_cron("*/3").step, 3)
        daily = parse_cron("5 1 * * *")
        self.assertEqual((daily.minute, daily.hour), (5, 1))
        self.assertEqual((parse_cron("15 1 * * *").minute, parse_cron("15 1 * * *").hour), (15, 1))

    def test_unsupported_forms(self) -> None:
        for expression in ("", "*/0", "*/60", "5 1 * *", "1-2 * * * *", "5 25 * * *"):
            with self.assertRaises(ValueError):
                parse_cron(expression)

    def test_next_slot_is_strictly_after(self) -> None:
        every3 = parse_cron("*/3")
        self.assertEqual(
            next_slot(datetime(2026, 11, 29, 14, 57, 10), every3),
            datetime(2026, 11, 29, 15, 0),
        )
        self.assertEqual(
            next_slot(datetime(2026, 11, 29, 15, 0, 0), every3),
            datetime(2026, 11, 29, 15, 3),
        )
        daily = parse_cron("5 1 * * *")
        self.assertEqual(
            next_slot(datetime(2026, 11, 29, 14, 57), daily),
            datetime(2026, 11, 30, 1, 5),
        )
        self.assertEqual(
            next_slot(datetime(2026, 11, 29, 0, 0), daily),
            datetime(2026, 11, 29, 1, 5),
        )

    def test_missed_slots_are_between(self) -> None:
        slots = slots_between(
            datetime(2026, 11, 29, 14, 56),
            datetime(2026, 11, 29, 15, 4),
            parse_cron("*/1"),
        )
        self.assertEqual(len(slots), 7)
        self.assertEqual(format_slot(slots[0]), "2026-11-29T14:57")
        self.assertEqual(format_slot(slots[-1]), "2026-11-29T15:03")

    def test_next_journal_day(self) -> None:
        self.assertEqual(next_journal_day(None).isoformat(), "2026-05-27")
        self.assertEqual(next_journal_day("2026-05-29").isoformat(), "2026-05-30")


class PlannerSlotTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "day18" / "scheduler.sqlite3"
        self.server = FakeSchedulerServer(self.db)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_three_ok_slots_and_report_sums_all(self) -> None:
        async def call(name: str, arguments: dict):
            return await traced_call(self.server.call, name, arguments)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await collect_slot(
                call,
                datetime(2026, 11, 29, 14, 58),
                clock=lambda: datetime(2026, 11, 29, 14, 58, 0, 100000),
            )
            await collect_slot(call, datetime(2026, 11, 29, 14, 59))
            await collect_slot(call, datetime(2026, 11, 29, 15, 0))
            report = await report_slot(call, datetime(2026, 11, 29, 15, 0))
        trace = buf.getvalue()
        self.assertIn("=== scheduler-call ===", trace)
        self.assertIn("read_runs", trace)
        self.assertIn("fetch_turnover", trace)
        self.assertIn('"date_from": "2026-05-27"', trace)
        self.assertIn("=== scheduler-slot ===", trace)
        self.assertIn("day 2026-05-27", trace)
        self.assertIn("day 2026-05-29", trace)
        self.assertIn("attempt 1", trace)
        self.assertIn("status ok", trace)
        self.assertIn("started_at 2026-11-29T14:58:00", trace)
        self.assertIn("finished_at 2026-11-29T14:58:00", trace)
        self.assertIn("успешных сборов в базе 1", trace)
        self.assertIn("успешных сборов в базе 3", trace)
        self.assertIn("записан True", trace)

        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        collects = [run for run in state["runs"] if run["task"] == "collect"]
        self.assertEqual(len(collects), 3)
        self.assertEqual(
            [run["day"] for run in collects],
            ["2026-05-27", "2026-05-28", "2026-05-29"],
        )
        self.assertEqual([run["attempt"] for run in collects], [1, 1, 1])

        self.assertEqual(report["запусков"], 3)
        self.assertEqual(report["статусы"]["ok"], 3)
        self.assertEqual(report["дней"], 3)
        totals = {fact["type"]: (fact["count"], fact["amount"]) for fact in report["факты"]}
        self.assertEqual(totals["CASH_IN"], (7, "1510.75"))
        self.assertEqual(totals["PAYMENT"], (4, "49"))
        self.assertEqual(totals["TRANSFER"], (2, "300"))
        self.assertEqual(totals["DEBIT"], (0, "0"))

        self.assertIn("=== scheduler-report ===", trace)
        self.assertIn("запусков 3", trace)
        self.assertIn("дней 3", trace)
        self.assertIn("period_from 2026-11-29T14:58", trace)
        self.assertIn("period_to 2026-11-29T15:00", trace)
        self.assertIn("CASH_IN 7 1510.75", trace)

        reports = [run for run in state["runs"] if run["task"] == "report"]
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["status"], "ok")
        self.assertEqual(state["last_report_slot"], "2026-11-29T15:00")

    async def test_fetch_failure_one_attempt_then_same_day(self) -> None:
        self.server.fail_days.add("2026-05-27")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            failed = await collect_slot(self.server.call, datetime(2026, 11, 29, 14, 58))
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["attempt"], 1)
        self.assertIn("отказ хранилища", failed["error"])
        self.assertIn("status failed", buf.getvalue())
        self.assertEqual(len(self.server.named("fetch_turnover")), 1)
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertIsNone(state["last_collected_day"])
        self.assertEqual([run["status"] for run in state["runs"]], ["failed"])

        self.server.fail_days.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ok = await collect_slot(self.server.call, datetime(2026, 11, 29, 14, 59))
        self.assertEqual(ok["status"], "ok")
        self.assertEqual(ok["day"], "2026-05-27")
        self.assertEqual(ok["successes"], 1)
        self.assertEqual(len(self.server.named("fetch_turnover")), 2)

    async def test_report_counts_missed_and_only_period(self) -> None:
        slots = slots_between(
            datetime(2026, 11, 29, 14, 56),
            datetime(2026, 11, 29, 15, 4),
            parse_cron("*/1"),
        )
        self.server.journal = {"2026-05-27": JOURNAL["2026-05-27"]}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(await write_missed(self.server.call, slots), 7)
            await collect_slot(self.server.call, datetime(2026, 11, 29, 15, 4))
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        missed = [run for run in state["runs"] if run["status"] == "missed"]
        self.assertEqual(len(missed), 7)
        self.assertEqual(missed[0]["slot"], "2026-11-29T14:57")
        self.assertEqual(missed[-1]["slot"], "2026-11-29T15:03")
        self.assertTrue(all(run["day"] is None for run in missed))
        self.assertTrue(all(run["error"] for run in missed))
        self.assertEqual(self.server.named("fetch_turnover"), [
            {"date_from": "2026-05-27", "date_to": "2026-05-27"}
        ])
        trace = buf.getvalue()
        self.assertIn("=== scheduler-missed ===", trace)
        self.assertIn("пропущено 7", trace)
        self.assertIn("period_from 2026-11-29T14:57", trace)
        self.assertIn("period_to 2026-11-29T15:03", trace)

        with contextlib.redirect_stdout(io.StringIO()):
            report = await report_slot(self.server.call, datetime(2026, 11, 29, 15, 6))
        self.assertEqual(report["запусков"], 8)
        self.assertEqual(report["статусы"]["missed"], 7)
        self.assertEqual(report["статусы"]["ok"], 1)
        self.assertEqual(report["дней"], 1)

    def test_empty_report_period(self) -> None:
        report = build_report([], "2026-11-29T15:00", "2026-11-29T15:00")
        self.assertEqual(report["запусков"], 0)
        self.assertEqual(report["дней"], 0)
        self.assertEqual(len(report["факты"]), 5)


class FakeClient:
    def __init__(self, server: FakeSchedulerServer, db: Path) -> None:
        self.server = server
        self.db_path = db
        self.connected = False
        self.tools = [
            {
                "name": name,
                "description": f"инструмент {name}",
                "inputSchema": {"type": "object", "properties": {"slot_from": {}}},
            }
            for name in ("fetch_turnover", "save_run", "read_runs")
        ]

    async def open(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.connected = False

    async def call(self, name: str, arguments: dict):
        return await self.server.call(name, arguments)


class SchedulerStartTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "day18" / "scheduler.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_start_traces_and_missed_rows_without_fetch(self) -> None:
        server = FakeSchedulerServer(self.db)
        _save(self.db, slot="2026-11-29T14:56", day="2026-05-27")
        scheduler = Scheduler(
            collect_cron="*/1",
            report_cron="*/3",
            client=FakeClient(server, self.db),
            clock=lambda: datetime(2026, 11, 29, 15, 3, 10),
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await scheduler.start()
            await scheduler.stop()
        trace = buf.getvalue()
        self.assertIn("=== scheduler-connect ===", trace)
        self.assertIn("установлено", trace)
        self.assertIn("fetch_turnover", trace)
        self.assertIn("=== scheduler-start ===", trace)
        self.assertIn("last_collected_day 2026-05-27", trace)
        self.assertIn("last_run_slot 2026-11-29T14:56", trace)
        self.assertIn("ближайший слот сбора 2026-11-29T15:04", trace)
        self.assertIn("ближайший слот отчёта 2026-11-29T15:06", trace)
        self.assertIn("=== scheduler-missed ===", trace)
        self.assertIn("пропущено 7", trace)
        self.assertEqual(server.named("fetch_turnover"), [])
        state = scheduler_server.read_runs_window(
            self.db, "1970-01-01T00:00", "2999-12-31T23:59"
        )
        self.assertEqual(len(state["runs"]), 8)

    async def test_start_with_empty_base_has_empty_state(self) -> None:
        server = FakeSchedulerServer(self.db)
        scheduler = Scheduler(
            collect_cron="*/1",
            report_cron="*/3",
            client=FakeClient(server, self.db),
            clock=lambda: datetime(2026, 11, 29, 15, 3, 10),
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            await scheduler.start()
            await scheduler.stop()
        trace = buf.getvalue()
        self.assertIn("last_collected_day пусто", trace)
        self.assertIn("last_report_slot пусто", trace)
        self.assertIn("last_run_slot пусто", trace)
        self.assertNotIn("=== scheduler-missed ===", trace)


class ServerToolsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "day18" / "scheduler.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_three_tools_with_schema(self) -> None:
        server = scheduler_server.build_server(self.db)
        listed = await server.list_tools()
        records = {
            tool.name: tool.model_dump(mode="json", by_alias=True, exclude_none=True)
            for tool in listed
        }
        self.assertEqual(set(records), {"fetch_turnover", "save_run", "read_runs"})
        for name, record in records.items():
            self.assertTrue((record.get("description") or "").strip(), name)
            self.assertIsInstance(record.get("inputSchema"), dict, name)
        self.assertEqual(
            set(records["fetch_turnover"]["inputSchema"]["properties"]),
            {"date_from", "date_to"},
        )
        self.assertEqual(
            set(records["save_run"]["inputSchema"]["properties"]),
            {
                "task",
                "slot",
                "day",
                "status",
                "attempt",
                "period_from",
                "period_to",
                "facts",
                "error",
            },
        )
        self.assertEqual(
            set(records["read_runs"]["inputSchema"]["properties"]),
            {"slot_from", "slot_to"},
        )

    def test_fetch_turnover_payload_and_empty_day(self) -> None:
        class FakeConn:
            def __init__(self, rows):
                self.rows = rows

            def execute(self, _sql, _params):
                return self

            def fetchall(self):
                return self.rows

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        rows = [("2026-05-27", "CASH_IN", 2, Decimal("1500.50"))]
        with patch.object(scheduler_server, "connect", lambda *a, **k: FakeConn(rows)):
            payload = scheduler_server.fetch_turnover_rows("2026-05-27", "2026-05-27")
        self.assertEqual(
            payload,
            [{"day": "2026-05-27", "type": "CASH_IN", "count": 2, "amount": "1500.5"}],
        )
        with patch.object(scheduler_server, "connect", lambda *a, **k: FakeConn([])):
            self.assertEqual(
                scheduler_server.fetch_turnover_rows("2026-05-27", "2026-05-27"), []
            )
        with self.assertRaises(ToolError):
            scheduler_server.fetch_turnover_rows("2026-13-01", "2026-05-27")


class ChatToolsTest(unittest.TestCase):
    def test_scheduler_is_not_a_hub_server(self) -> None:
        self.assertNotIn("scheduler", SERVER_IDS)
        self.assertEqual(SERVER_IDS, ("filesystem", "git", "yandex_mail", "transactions"))


if __name__ == "__main__":
    unittest.main()
