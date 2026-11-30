"""MCP-сервер планировщика. Stdio. Единственный писатель файла накопителя.

stdout занят транспортом: следы печатает клиент (планировщик), не этот процесс.
Планировщик файл базы не открывает — только read_runs / save_run / fetch_turnover.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app import config
from app.config import day18_db_path
from app.transactions_server import _amount_text as amount_text
from app.transactions_server import connect

SLOT_FMT = "%Y-%m-%dT%H:%M"
TASKS = ("collect", "report")
STATUSES = ("ok", "failed", "interrupted", "missed")

DDL = """
CREATE TABLE IF NOT EXISTS run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    slot TEXT NOT NULL,
    day TEXT,
    status TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    period_from TEXT,
    period_to TEXT,
    error TEXT,
    UNIQUE (task, slot)
);
CREATE TABLE IF NOT EXISTS run_fact (
    run_id INTEGER NOT NULL REFERENCES run(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    count INTEGER NOT NULL,
    amount TEXT NOT NULL,
    PRIMARY KEY (run_id, type)
);
"""


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=config.SCHEDULER_SQLITE_TIMEOUT_S)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(DDL)
    conn.commit()
    return conn


def ensure_schema(db_path: str | Path) -> Path:
    path = Path(db_path)
    conn = _connect(path)
    try:
        conn.commit()
    finally:
        conn.close()
    return path


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _slot_text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ToolError(f"{field}: пустой слот")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ToolError(f"{field}: слот должен быть ГГГГ-ММ-ДДTЧЧ:ММ") from None
    return moment.strftime(SLOT_FMT)


def _moment_text(value: Any, field: str) -> str:
    """Дата или минута слота как есть, без подмены. Проверяется только формат."""
    text = str(value or "").strip()
    if not text:
        raise ToolError(f"{field}: пусто")
    try:
        datetime.fromisoformat(text)
    except ValueError:
        raise ToolError(f"{field}: нужна календарная дата или минута слота") from None
    return text


def _day_text(value: Any) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ToolError("day: нужна календарная дата ГГГГ-ММ-ДД") from None


def _decimal_text(value: Any) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ToolError("amount должен быть числом") from None
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _fact_rows(facts: Any) -> list[tuple[str, int, str]]:
    if not isinstance(facts, list):
        raise ToolError("facts должен быть списком")
    rows: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    for item in facts:
        if not isinstance(item, dict):
            raise ToolError("facts: каждый элемент — объект type, count, amount")
        kind = str(item.get("type") or "").strip()
        if not kind:
            raise ToolError("facts: пустой type")
        if kind in seen:
            raise ToolError("facts: тип повторяется в одной записи")
        seen.add(kind)
        try:
            count = int(item.get("count"))
        except (TypeError, ValueError):
            raise ToolError(f"facts {kind}: count должен быть целым") from None
        if count < 0:
            raise ToolError(f"facts {kind}: count не может быть отрицательным")
        rows.append((kind, count, _decimal_text(item.get("amount"))))
    return rows


def save_run_row(
    db_path: str | Path,
    *,
    task: str,
    slot: str,
    day: str | None,
    status: str,
    attempt: int,
    period_from: str,
    period_to: str,
    facts: list[dict[str, Any]],
    error: str,
) -> dict[str, Any]:
    """Один слот задания — одна строка. Повтор не-ok слота обновляет её целиком."""
    task_text = str(task or "").strip()
    if task_text not in TASKS:
        raise ToolError("task: только collect или report")
    status_text = str(status or "").strip()
    if status_text not in STATUSES:
        raise ToolError("status: только ok, failed, interrupted или missed")
    slot_text = _slot_text(slot, "slot")
    period_from_text = _moment_text(period_from, "period_from")
    period_to_text = _moment_text(period_to, "period_to")
    day_text = _day_text(day)
    try:
        attempt_number = int(attempt)
    except (TypeError, ValueError):
        raise ToolError("attempt должен быть целым") from None
    if attempt_number < 0:
        raise ToolError("attempt не может быть отрицательным")
    fact_rows = _fact_rows(facts)

    conn = _connect(db_path)
    now = _now_text()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT id, status FROM run WHERE task = ? AND slot = ?",
            (task_text, slot_text),
        ).fetchone()
        if existing is not None and str(existing[1]) == "ok":
            raise ToolError("слот уже собран")
        finished_at = None if status_text == "interrupted" else now
        if existing is None:
            cursor = conn.execute(
                """
                INSERT INTO run (
                    task, slot, day, status, attempt,
                    started_at, finished_at, period_from, period_to, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_text,
                    slot_text,
                    day_text,
                    status_text,
                    attempt_number,
                    now,
                    finished_at,
                    period_from_text,
                    period_to_text,
                    error or "",
                ),
            )
            run_id = int(cursor.lastrowid or 0)
        else:
            run_id = int(existing[0])
            conn.execute(
                """
                UPDATE run
                SET day = ?, status = ?, attempt = ?,
                    started_at = COALESCE(started_at, ?),
                    finished_at = ?,
                    period_from = ?, period_to = ?, error = ?
                WHERE id = ?
                """,
                (
                    day_text,
                    status_text,
                    attempt_number,
                    now,
                    finished_at,
                    period_from_text,
                    period_to_text,
                    error or "",
                    run_id,
                ),
            )
            conn.execute("DELETE FROM run_fact WHERE run_id = ?", (run_id,))
        for kind, count, amount in fact_rows:
            conn.execute(
                "INSERT INTO run_fact (run_id, type, count, amount) VALUES (?, ?, ?, ?)",
                (run_id, kind, count, amount),
            )
        successes = conn.execute(
            "SELECT count(*) FROM run WHERE task = 'collect' AND status = 'ok'"
        ).fetchone()[0]
        conn.commit()
    except ToolError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise ToolError(f"отказ хранилища: {type(exc).__name__}: {exc}") from exc
    finally:
        conn.close()
    return {
        "записан": True,
        "slot": slot_text,
        "status": status_text,
        "успешных сборов": int(successes),
    }


def read_runs_window(db_path: str | Path, slot_from: str, slot_to: str) -> dict[str, Any]:
    start = _slot_text(slot_from, "slot_from")
    end = _slot_text(slot_to, "slot_to")
    if start > end:
        raise ToolError("slot_from позже slot_to")
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, task, slot, day, status, attempt,
                   started_at, finished_at, period_from, period_to, error
            FROM run
            WHERE slot >= ? AND slot <= ?
            ORDER BY slot, id
            """,
            (start, end),
        ).fetchall()
        runs: list[dict[str, Any]] = []
        for row in rows:
            facts = conn.execute(
                "SELECT type, count, amount FROM run_fact WHERE run_id = ? ORDER BY type",
                (int(row[0]),),
            ).fetchall()
            runs.append(
                {
                    "task": row[1],
                    "slot": row[2],
                    "day": row[3],
                    "status": row[4],
                    "attempt": int(row[5]),
                    "started_at": row[6],
                    "finished_at": row[7],
                    "period_from": row[8],
                    "period_to": row[9],
                    "error": row[10] or "",
                    "facts": [
                        {"type": item[0], "count": int(item[1]), "amount": item[2]}
                        for item in facts
                    ],
                }
            )
        last_collected = conn.execute(
            """
            SELECT max(day) FROM run
            WHERE task = 'collect' AND status = 'ok' AND day IS NOT NULL
            """
        ).fetchone()[0]
        last_report = conn.execute(
            "SELECT max(slot) FROM run WHERE task = 'report' AND status = 'ok'"
        ).fetchone()[0]
        last_run = conn.execute(
            "SELECT max(slot) FROM run WHERE task = 'collect'"
        ).fetchone()[0]
    except sqlite3.Error as exc:
        raise ToolError(f"отказ хранилища: {type(exc).__name__}: {exc}") from exc
    finally:
        conn.close()
    return {
        "runs": runs,
        "last_collected_day": last_collected,
        "last_report_slot": last_report,
        "last_run_slot": last_run,
    }


def fetch_turnover_rows(date_from: str, date_to: str) -> list[dict[str, Any]]:
    """Чтение журнала дня 17: день, тип, число, сумма. Пустой день — пустой список."""
    from app.transactions_server import _dates as date_args

    start, end = date_args(date_from, date_to)
    try:
        with connect() as conn:
            found = conn.execute(
                """
                SELECT to_char("dateTime", 'YYYY-MM-DD') AS day,
                       type,
                       count(*)::bigint,
                       sum(amount)
                FROM transaction
                WHERE "dateTime" >= %s::date
                  AND "dateTime" < (%s::date + interval '1 day')
                GROUP BY 1, 2
                ORDER BY 1, 2
                """,
                (start, end),
            ).fetchall()
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"отказ хранилища: {type(exc).__name__}: {exc}") from exc
    return [
        {
            "day": day,
            "type": kind,
            "count": int(count),
            "amount": amount_text(amount),
        }
        for day, kind, count, amount in found
    ]


def build_server(db_path: str | Path | None = None) -> MCPServer:
    path = Path(db_path) if db_path is not None else day18_db_path()

    @asynccontextmanager
    async def lifespan(_instance: MCPServer):
        ensure_schema(path)
        yield

    server = MCPServer("scheduler", lifespan=lifespan, log_level="WARNING")

    @server.tool(
        description=(
            "Сколько проводок каждого типа было по дням и на какую сумму amount. "
            "Читает журнал дня 17, ничего не меняет. "
            "Вход: date_from и date_to, календарные даты включительно. "
            "Пары день–тип без проводок не возвращает."
        )
    )
    def fetch_turnover(date_from: str, date_to: str) -> str:
        return json.dumps(fetch_turnover_rows(date_from, date_to), ensure_ascii=False)

    @server.tool(
        description=(
            "Записывает запуск слота: одна строка на пару task+slot. "
            "Повтор не-ok слота обновляет строку и заменяет факты целиком; "
            "строку ok не меняет и отвечает «слот уже собран». "
            "Успешный ответ содержит «записан» и число успешных сборов. "
            "Вход: task, slot, day, status, attempt, period_from, period_to, facts, error."
        )
    )
    def save_run(
        task: str,
        slot: str,
        day: str | None,
        status: str,
        attempt: int,
        period_from: str,
        period_to: str,
        facts: list[dict[str, Any]],
        error: str,
    ) -> str:
        return json.dumps(
            save_run_row(
                path,
                task=task,
                slot=slot,
                day=day,
                status=status,
                attempt=attempt,
                period_from=period_from,
                period_to=period_to,
                facts=facts,
                error=error,
            ),
            ensure_ascii=False,
        )

    @server.tool(
        description=(
            "Читает запуски окна слотов включительно: статусы, попытки, дни и факты. "
            "Плюс по всей базе last_collected_day, last_report_slot и last_run_slot. "
            "Вход: slot_from и slot_to включительно."
        )
    )
    def read_runs(slot_from: str, slot_to: str) -> str:
        return json.dumps(read_runs_window(path, slot_from, slot_to), ensure_ascii=False)

    return server


def main() -> None:
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
