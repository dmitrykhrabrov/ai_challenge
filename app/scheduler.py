"""Планировщик дня 18: фоновая asyncio-задача и свой MCP-клиент сервера scheduler.

Живёт в процессе приложения, стартует в lifespan. Файл накопителя не открывает:
читает и пишет только через инструменты read_runs / save_run / fetch_turnover.
Следы печатаются в stdout процесса приложения.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.config import (
    DAY18_COLLECT_CRON,
    DAY18_REPORT_CRON,
    ROOT,
    SCHEDULER_ERROR_RETRY_S,
    SCHEDULER_RECONNECT_S as RECONNECT_S,
    SCHEDULER_TOOL_TIMEOUT_S as TOOL_TIMEOUT_S,
    day18_db_path,
)
from app.mcp_hub import emit_trace
from app.transactions_server import TYPES

SLOT_FMT = "%Y-%m-%dT%H:%M"
FIRST_JOURNAL_DAY = date(2026, 5, 27)
# TOOL_TIMEOUT_S/RECONNECT_S — из app.config; имена прежние.
# Окно состояния: вся база, без угадывания первого слота.
WINDOW_FROM = "1970-01-01T00:00"
WINDOW_TO = "2999-12-31T23:59"
GAP_LIMIT = 10_000
STATUS_KEYS = ("ok", "failed", "interrupted", "missed")

Clock = Callable[[], datetime]
Call = Callable[[str, dict[str, Any]], Awaitable[Any]]


class ToolCallError(RuntimeError):
    """Инструмент сервера не ответил или ответил ошибкой."""


class CronError(ValueError):
    """Выражение расписания не поддержано."""


@dataclass(frozen=True)
class Cron:
    kind: str
    step: int = 0
    minute: int = 0
    hour: int = 0


def parse_cron(expression: str) -> Cron:
    """Две формы: `*/N` — каждые N минут; `<минута> <час> * * *` — раз в сутки."""
    parts = str(expression or "").split()
    if len(parts) == 1 and parts[0].startswith("*/"):
        tail = parts[0][2:]
        if not tail.isdigit():
            raise CronError(f"cron не поддержан: {expression}")
        step = int(tail)
        if not 1 <= step <= 59:
            raise CronError("шаг cron: от 1 до 59 минут")
        return Cron(kind="step", step=step)
    if (
        len(parts) == 5
        and parts[2:] == ["*", "*", "*"]
        and parts[0].isdigit()
        and parts[1].isdigit()
    ):
        minute, hour = int(parts[0]), int(parts[1])
        if not (0 <= minute <= 59 and 0 <= hour <= 23):
            raise CronError("cron: минута 0–59, час 0–23")
        return Cron(kind="daily", minute=minute, hour=hour)
    raise CronError(f"cron не поддержан: {expression}")


def next_slot(after: datetime, cron: Cron) -> datetime:
    """Ближайшая минута расписания строго после after, время локальное."""
    if cron.kind == "step":
        candidate = after.replace(second=0, microsecond=0)
        if candidate <= after:
            candidate += timedelta(minutes=1)
        remainder = candidate.minute % cron.step
        if remainder:
            candidate += timedelta(minutes=cron.step - remainder)
        return candidate
    candidate = after.replace(
        hour=cron.hour, minute=cron.minute, second=0, microsecond=0
    )
    if candidate <= after:
        candidate += timedelta(days=1)
    return candidate


def slots_between(after: datetime, before: datetime, cron: Cron) -> list[datetime]:
    """Слоты строго между after и before. Догона нет — это только пометки пропусков."""
    slots: list[datetime] = []
    current = next_slot(after, cron)
    while current < before and len(slots) < GAP_LIMIT:
        slots.append(current)
        current = next_slot(current, cron)
    return slots


def format_slot(moment: datetime) -> str:
    return moment.strftime(SLOT_FMT)


def next_journal_day(last_collected_day: str | None) -> date:
    """Следующий день журнала после успешного сбора; первый — 2026-05-27."""
    if not last_collected_day:
        return FIRST_JOURNAL_DAY
    return date.fromisoformat(str(last_collected_day)) + timedelta(days=1)


def _timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def _amount_text(value: Any) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ToolCallError("amount должен быть числом") from None
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _facts(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        raise ToolCallError("fetch_turnover вернул не список")
    return [
        {
            "type": str(row["type"]),
            "count": int(row["count"]),
            "amount": _amount_text(row["amount"]),
        }
        for row in rows
    ]


def build_report(
    runs: list[dict[str, Any]],
    period_from: str,
    period_to: str,
    *,
    include_from: bool = False,
) -> dict[str, Any]:
    """Отчёт по всем строкам сбора периода, а не по последней.

    Первый отчёт берёт от первого записанного слота включительно (include_from),
    следующие — строго после прошлого слота отчёта.
    """
    window = [
        run
        for run in runs
        if run.get("task") == "collect"
        and (period_from <= str(run.get("slot")) if include_from else period_from < str(run.get("slot")))
        and str(run.get("slot")) <= period_to
    ]
    statuses = {key: 0 for key in STATUS_KEYS}
    for run in window:
        status = str(run.get("status"))
        statuses[status] = statuses.get(status, 0) + 1
    days = sorted(
        {
            str(run.get("day"))
            for run in window
            if run.get("status") == "ok" and run.get("day")
        }
    )
    totals: dict[str, list[Any]] = {kind: [0, Decimal("0")] for kind in TYPES}
    for run in window:
        if run.get("status") != "ok":
            continue
        for fact in run.get("facts") or []:
            kind = str(fact.get("type") or "")
            if not kind:
                continue
            bucket = totals.setdefault(kind, [0, Decimal("0")])
            bucket[0] += int(fact.get("count") or 0)
            bucket[1] += Decimal(str(fact.get("amount") or "0"))
    facts = [
        {"type": kind, "count": int(bucket[0]), "amount": _amount_text(bucket[1])}
        for kind, bucket in totals.items()
    ]
    return {
        "запусков": len(window),
        "статусы": statuses,
        "дней": len(days),
        "дни": days,
        "факты": facts,
    }


def slot_trace_body(
    slot: datetime,
    day: str,
    attempt: int,
    status: str,
    started_at: datetime,
    finished_at: datetime,
    facts: list[dict[str, Any]],
    successes: int,
    error: str,
) -> str:
    lines = [
        f"slot {format_slot(slot)}",
        f"day {day or 'пусто'}",
        f"attempt {attempt}",
        f"status {status}",
        f"started_at {_timestamp(started_at)}",
        f"finished_at {_timestamp(finished_at)}",
    ]
    if error:
        lines.append(f"error {error}")
    lines.append("по типам:")
    if facts:
        lines.extend(f"{fact['type']} {fact['count']} {fact['amount']}" for fact in facts)
    else:
        lines.append("нет")
    lines.append(f"успешных сборов в базе {successes}")
    return "\n".join(lines)


def report_trace_body(
    slot: datetime,
    period_from: str,
    period_to: str,
    report: dict[str, Any],
) -> str:
    lines = [
        f"slot {format_slot(slot)}",
        f"period_from {period_from}",
        f"period_to {period_to}",
        f"запусков {report['запусков']}",
    ]
    for key in STATUS_KEYS:
        lines.append(f"{key} {report['статусы'].get(key, 0)}")
    lines.append(f"дней {report['дней']}")
    lines.append("по типам:")
    facts = report.get("факты") or []
    if facts:
        lines.extend(f"{fact['type']} {fact['count']} {fact['amount']}" for fact in facts)
    else:
        lines.append("нет")
    return "\n".join(lines)


def connect_body(tools: list[dict[str, Any]]) -> str:
    names = [str(tool.get("name") or "") for tool in tools]
    lines = [
        "установлено",
        f"инструментов {len(tools)}: {', '.join(names) or 'нет'}",
    ]
    for tool in tools:
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        properties = schema.get("properties") or {}
        description = str(tool.get("description") or "").strip() or "описание не задано"
        lines.append(f"{tool.get('name')}: {description}")
        lines.append(f"  вход: {', '.join(properties) or 'нет'}")
    return "\n".join(lines)


def start_body(
    db_path: str | Path,
    state: dict[str, Any],
    next_collect: datetime,
    next_report: datetime,
) -> str:
    lines = [f"база {db_path}"]
    for key in ("last_collected_day", "last_report_slot", "last_run_slot"):
        lines.append(f"{key} {state.get(key) or 'пусто'}")
    lines.append(f"ближайший слот сбора {format_slot(next_collect)}")
    lines.append(f"ближайший слот отчёта {format_slot(next_report)}")
    return "\n".join(lines)


def summarize_call(name: str, payload: Any) -> str:
    if name == "fetch_turnover":
        return f"строк {len(payload) if isinstance(payload, list) else 0}"
    if name == "save_run" and isinstance(payload, dict):
        parts = [f"записан {payload.get('записан')}", f"status {payload.get('status')}"]
        if "успешных сборов" in payload:
            parts.append(f"успешных сборов {payload['успешных сборов']}")
        return ", ".join(parts)
    if name == "read_runs" and isinstance(payload, dict):
        return (
            f"запусков {len(payload.get('runs') or [])}, "
            f"last_collected_day {payload.get('last_collected_day') or 'пусто'}"
        )
    return "ок"


async def traced_call(call: Call, name: str, arguments: dict[str, Any]) -> Any:
    try:
        payload = await call(name, arguments)
    except ToolCallError as exc:
        emit_trace(
            "scheduler-call",
            f"{name} {json.dumps(arguments, ensure_ascii=False)}\nрезультат: ошибка {exc}",
        )
        raise
    emit_trace(
        "scheduler-call",
        f"{name} {json.dumps(arguments, ensure_ascii=False)}\n"
        f"результат: {summarize_call(name, payload)}",
    )
    return payload


async def collect_slot(call: Call, slot: datetime, *, clock: Clock = datetime.now) -> dict[str, Any]:
    """Один слот сбора, одна попытка: interrupted до источника, ok или failed после."""
    started_at = clock()
    attempt = 1
    day = ""
    status = "failed"
    error = ""
    facts: list[dict[str, Any]] = []
    successes = 0

    try:
        state = await call(
            "read_runs", {"slot_from": WINDOW_FROM, "slot_to": WINDOW_TO}
        )
        day = next_journal_day(state.get("last_collected_day")).isoformat()
    except ToolCallError as exc:
        error = f"состояние не получено: {exc}"
        status = "failed"
    else:
        base: dict[str, Any] = {
            "task": "collect",
            "slot": format_slot(slot),
            "day": day,
            "attempt": attempt,
            "period_from": day,
            "period_to": day,
        }
        try:
            await call("save_run", {**base, "status": "interrupted", "facts": [], "error": ""})
            rows = await call("fetch_turnover", {"date_from": day, "date_to": day})
            facts = _facts(rows)
            saved = await call(
                "save_run", {**base, "status": "ok", "facts": facts, "error": ""}
            )
            status = "ok"
            successes = int(saved.get("успешных сборов") or 0)
        except ToolCallError as exc:
            error = str(exc) or "вызов не выполнен"
            status = "failed"
            facts = []
            with contextlib.suppress(ToolCallError):
                saved = await call(
                    "save_run", {**base, "status": "failed", "facts": facts, "error": error}
                )
                successes = int(saved.get("успешных сборов") or 0)

    finished_at = clock()
    emit_trace(
        "scheduler-slot",
        slot_trace_body(
            slot,
            day,
            attempt,
            status,
            started_at,
            finished_at,
            facts,
            successes,
            error,
        ),
    )
    return {
        "slot": format_slot(slot),
        "day": day,
        "attempt": attempt,
        "status": status,
        "started_at": _timestamp(started_at),
        "finished_at": _timestamp(finished_at),
        "facts": facts,
        "successes": successes,
        "error": error,
    }


def _first_collect_slot(runs: list[dict[str, Any]]) -> str:
    slots = [
        str(run.get("slot"))
        for run in runs
        if run.get("task") == "collect" and run.get("slot")
    ]
    return min(slots) if slots else ""


async def report_slot(
    call: Call, slot: datetime, *, clock: Clock = datetime.now
) -> dict[str, Any]:
    """Отчёт по всем запускам периода; сам отчёт становится границей следующего."""
    state = await call("read_runs", {"slot_from": WINDOW_FROM, "slot_to": WINDOW_TO})
    runs = list(state.get("runs") or [])
    period_to = format_slot(slot)
    last_report = str(state.get("last_report_slot") or "")
    period_from = last_report or _first_collect_slot(runs) or period_to
    report = build_report(
        runs, period_from, period_to, include_from=not bool(last_report)
    )
    await call(
        "save_run",
        {
            "task": "report",
            "slot": period_to,
            "day": None,
            "status": "ok",
            "attempt": 1,
            "period_from": period_from,
            "period_to": period_to,
            "facts": report["факты"],
            "error": "",
        },
    )
    emit_trace("scheduler-report", report_trace_body(slot, period_from, period_to, report))
    report["period_from"] = period_from
    report["period_to"] = period_to
    return report


async def write_missed(call: Call, slots: list[datetime]) -> int:
    """Каждый пропущенный слот — своя строка missed. В источник не ходим."""
    for moment in slots:
        text = format_slot(moment)
        await call(
            "save_run",
            {
                "task": "collect",
                "slot": text,
                "day": None,
                "status": "missed",
                "attempt": 0,
                "period_from": text,
                "period_to": text,
                "facts": [],
                "error": "пропуск: приложение не работало в этот слот",
            },
        )
    if slots:
        emit_trace(
            "scheduler-missed",
            f"пропущено {len(slots)}\n"
            f"period_from {format_slot(slots[0])}\n"
            f"period_to {format_slot(slots[-1])}",
        )
    return len(slots)


def _tool_record(tool: Any) -> dict[str, Any]:
    data = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
    schema = data.get("inputSchema")
    return {
        "name": str(data.get("name") or ""),
        "description": str(data.get("description") or ""),
        "inputSchema": schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
    }


class SchedulerClient:
    """Долгоживущий Stdio-клиент к серверу scheduler. На каждый тик не пересоздаётся."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else day18_db_path()
        self.tools: list[dict[str, Any]] = []
        self.connected = False
        self._client: Any = None
        self._stack: AsyncExitStack | None = None

    async def open(self) -> None:
        from mcp import Client, StdioServerParameters

        stack = AsyncExitStack()
        await stack.__aenter__()
        try:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "app.scheduler_server"],
                cwd=str(ROOT),
                env=os.environ.copy(),
            )
            client = await stack.enter_async_context(
                Client(params, read_timeout_seconds=TOOL_TIMEOUT_S)
            )
            page = await client.list_tools()
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        self._client = client
        self.tools = [_tool_record(tool) for tool in page.tools]
        self.connected = True

    async def close(self) -> None:
        stack = self._stack
        self._stack = None
        self._client = None
        self.connected = False
        if stack is not None:
            await stack.aclose()

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        if not self.connected or self._client is None:
            raise ToolCallError("соединение не установлено")
        try:
            result = await self._client.call_tool(name, arguments)
        except Exception as exc:  # noqa: BLE001
            raise ToolCallError(f"{type(exc).__name__}: {exc}") from exc
        data = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        text = "".join(
            str(block.get("text") or "")
            for block in data.get("content") or []
            if block.get("type") == "text"
        )
        if data.get("isError"):
            raise ToolCallError(text.strip() or "инструмент вернул ошибку")
        if not text.strip():
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ToolCallError(f"ответ инструмента не JSON: {exc}") from exc


class Scheduler:
    """Фоновая задача: сбор и отчёт по cron, пропуски на старте, следы в stdout."""

    def __init__(
        self,
        *,
        collect_cron: str | None = None,
        report_cron: str | None = None,
        client: SchedulerClient | None = None,
        clock: Clock = datetime.now,
    ) -> None:
        self.collect = parse_cron(collect_cron or DAY18_COLLECT_CRON)
        self.report = parse_cron(report_cron or DAY18_REPORT_CRON)
        self.client = client or SchedulerClient()
        self.clock = clock
        self._task: asyncio.Task[None] | None = None
        self._next_collect = next_slot(self.clock(), self.collect)
        self._next_report = next_slot(self.clock(), self.report)

    async def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        return await traced_call(self.client.call, name, arguments)

    async def _connect(self) -> bool:
        try:
            await self.client.open()
        except Exception as exc:  # noqa: BLE001
            emit_trace("scheduler-connect", f"не установлено: {type(exc).__name__}: {exc}")
            return False
        emit_trace("scheduler-connect", connect_body(self.client.tools))
        return True

    async def start(self) -> None:
        """Поднять клиент, пометить пропуски, напечатать старт и запустить цикл."""
        try:
            await self._start()
        except Exception as exc:  # noqa: BLE001
            emit_trace("scheduler-error", f"старт: {type(exc).__name__}: {exc}")
        self._task = asyncio.create_task(self._loop())

    async def _start(self) -> None:
        now = self.clock()
        self._next_collect = next_slot(now, self.collect)
        self._next_report = next_slot(now, self.report)
        state: dict[str, Any] = {}
        if await self._connect():
            try:
                state = await self._call(
                    "read_runs", {"slot_from": WINDOW_FROM, "slot_to": WINDOW_TO}
                )
            except ToolCallError as exc:
                emit_trace("scheduler-error", f"состояние не загружено: {exc}")
            else:
                after_text = state.get("last_run_slot")
                if after_text:
                    try:
                        after = datetime.fromisoformat(str(after_text))
                    except ValueError:
                        after = None
                    if after is not None:
                        missed = slots_between(after, self._next_collect, self.collect)
                        try:
                            await write_missed(self._call, missed)
                        except ToolCallError as exc:
                            emit_trace("scheduler-error", f"пропуски не записаны: {exc}")
        emit_trace(
            "scheduler-start",
            start_body(self.client.db_path, state, self._next_collect, self._next_report),
        )

    async def _loop(self) -> None:
        while True:
            try:
                now = self.clock()
                target = min(self._next_collect, self._next_report)
                delay = (target - now).total_seconds()
                if delay > 0:
                    await asyncio.sleep(delay)
                now = self.clock()
                if self._next_collect <= now:
                    slot = self._next_collect
                    self._next_collect = next_slot(now, self.collect)
                    await collect_slot(self._call, slot, clock=self.clock)
                if self._next_report <= now:
                    slot = self._next_report
                    self._next_report = next_slot(now, self.report)
                    await report_slot(self._call, slot, clock=self.clock)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                emit_trace("scheduler-error", f"{type(exc).__name__}: {exc}")
                await asyncio.sleep(SCHEDULER_ERROR_RETRY_S)

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.client.close()
