"""MCP-сервер журнала проводок. Stdio. Следы печатает клиент, не этот процесс."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

CSV_PATH = Path(r"C:\Users\khrabrov\Downloads\PS_20174392719_1491204439457_log.csv")
EXPECTED_ROWS = 6_362_620
STATEMENT_TIMEOUT_MS = 8_000
CONNECT_TIMEOUT_S = 5

TYPES = ("CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER")

COPY_SQL = """
COPY transaction (
    step, type, amount,
    "nameOrig", "oldbalanceOrg", "newbalanceOrig",
    "nameDest", "oldbalanceDest", "newbalanceDest",
    "isFraud", "isFlaggedFraud", "dateTime"
) FROM STDIN WITH (FORMAT CSV, HEADER TRUE)
"""

DDL = """
CREATE TABLE IF NOT EXISTS transaction (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    step integer NOT NULL,
    "dateTime" timestamp without time zone NOT NULL,
    type text NOT NULL,
    amount numeric NOT NULL,
    "nameOrig" text NOT NULL,
    "oldbalanceOrg" numeric NOT NULL,
    "newbalanceOrig" numeric NOT NULL,
    "nameDest" text NOT NULL,
    "oldbalanceDest" numeric NOT NULL,
    "newbalanceDest" numeric NOT NULL,
    "isFraud" smallint NOT NULL,
    "isFlaggedFraud" smallint NOT NULL,
    CONSTRAINT transaction_type_known CHECK (
        type IN ('CASH_IN', 'CASH_OUT', 'DEBIT', 'PAYMENT', 'TRANSFER')
    ),
    CONSTRAINT transaction_fraud_flag CHECK ("isFraud" IN (0, 1)),
    CONSTRAINT transaction_flagged_flag CHECK ("isFlaggedFraud" IN (0, 1))
)
"""


def needs_reload(row_count: int) -> bool:
    """Полная замена, когда строк не 6 362 620."""
    return row_count != EXPECTED_ROWS


def pg_settings() -> dict[str, Any]:
    return {
        "host": os.getenv("TRANSACTIONS_PGHOST", "127.0.0.1"),
        "port": int(os.getenv("TRANSACTIONS_PGPORT", "5432")),
        "dbname": os.getenv("TRANSACTIONS_PGDATABASE", "transactions"),
        "user": os.getenv("TRANSACTIONS_PGUSER", "postgres"),
        "password": os.getenv("TRANSACTIONS_PGPASSWORD", ""),
    }


def connect(dbname: str | None = None, *, statement_ms: int = STATEMENT_TIMEOUT_MS) -> psycopg.Connection:
    settings = pg_settings()
    if dbname is not None:
        settings["dbname"] = dbname
    return psycopg.connect(
        **settings,
        connect_timeout=CONNECT_TIMEOUT_S,
        options=f"-c statement_timeout={statement_ms}",
    )


def ensure_database() -> None:
    settings = pg_settings()
    try:
        with connect():
            return
    except psycopg.OperationalError as exc:
        if settings["dbname"] not in str(exc) or "does not exist" not in str(exc):
            raise
    admin = connect("postgres", statement_ms=0)
    try:
        admin.autocommit = True
        name = settings["dbname"].replace('"', "")
        admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        admin.close()


def _amount_text(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _datetime_text(value: Any) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S")


def startup_lines(row_count: int, amount: Decimal, moment: Any, ids: list[int]) -> str:
    lines = [
        f"строк {row_count}",
        f"amount {_amount_text(amount)}",
        f"dateTime {_datetime_text(moment)}",
    ]
    for index, item_id in enumerate(ids, start=1):
        lines.append(f"example_id_{index} {item_id}")
    return "\n".join(lines)


def load_csv(conn: psycopg.Connection) -> None:
    conn.execute("TRUNCATE transaction RESTART IDENTITY")
    with conn.cursor() as cur:
        with cur.copy(COPY_SQL) as copy:
            with CSV_PATH.open("r", encoding="utf-8", newline="") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    copy.write(chunk)


def prepare_journal(conn: psycopg.Connection) -> str:
    conn.execute(DDL)
    count = conn.execute("SELECT count(*) FROM transaction").fetchone()[0]
    if needs_reload(int(count)):
        if not CSV_PATH.is_file():
            raise ToolError(f"нет файла загрузки: {CSV_PATH}")
        load_csv(conn)
        conn.execute(
            'CREATE INDEX IF NOT EXISTS transaction_dt ON transaction ("dateTime")'
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS transaction_type ON transaction (type)"
        )
        conn.commit()
    else:
        conn.execute(
            'CREATE INDEX IF NOT EXISTS transaction_dt ON transaction ("dateTime")'
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS transaction_type ON transaction (type)"
        )
        conn.commit()
    count = conn.execute("SELECT count(*) FROM transaction").fetchone()[0]
    row = conn.execute(
        """
        SELECT amount, "dateTime"
        FROM transaction
        ORDER BY id
        LIMIT 1
        """
    ).fetchone()
    ids = [
        item[0]
        for item in conn.execute(
            "SELECT id FROM transaction ORDER BY id LIMIT 4"
        ).fetchall()
    ]
    if row is None or len(ids) < 4:
        raise ToolError("в журнале нет четырёх проводок")
    return startup_lines(int(count), row[0], row[1], ids)


def set_fraud_mark_guard(is_fraud: int) -> None:
    if is_fraud not in (0, 1):
        raise ToolError("is_fraud должен быть 0 или 1")


def reclassify_guard(kind: str) -> None:
    if kind not in TYPES:
        raise ToolError("type вне пяти кодов")


def _dates(date_from: str, date_to: str) -> tuple[str, str]:
    for value in (date_from, date_to):
        parts = value.split("-")
        if len(parts) != 3 or not all(part.isdigit() for part in parts):
            raise ToolError("дата должна быть календарной, ГГГГ-ММ-ДД")
        year, month, day = (int(part) for part in parts)
        if not (1 <= month <= 12 and 1 <= day <= 31 and year >= 1):
            raise ToolError("дата должна быть календарной, ГГГГ-ММ-ДД")
    if date_from > date_to:
        raise ToolError("date_from позже date_to")
    return date_from, date_to


def _rows(sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    try:
        with connect() as conn:
            return list(conn.execute(sql, params).fetchall())
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"отказ хранилища: {type(exc).__name__}: {exc}") from exc


def _one(sql: str, params: tuple[Any, ...]) -> tuple[Any, ...] | None:
    rows = _rows(sql, params)
    return rows[0] if rows else None


def publish_startup(server: MCPServer, text: str) -> None:
    """Отчёт старта уходит клиенту в initialize. Свойство сервера только для чтения."""
    server._lowlevel_server.instructions = text


def build_server() -> MCPServer:
    @asynccontextmanager
    async def lifespan(instance: MCPServer):
        ensure_database()
        with connect(statement_ms=0) as conn:
            publish_startup(instance, prepare_journal(conn))
        yield

    server = MCPServer("transactions", lifespan=lifespan, log_level="WARNING")

    @server.tool(
        description=(
            "Сколько проводок каждого типа было по дням и на какую сумму amount. "
            "Вход: date_from и date_to, календарные даты включительно. "
            "Пары день–тип без проводок не возвращает."
        )
    )
    def daily_turnover(date_from: str, date_to: str) -> str:
        start, end = _dates(date_from, date_to)
        found = _rows(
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
        )
        payload = [
            {
                "day": day,
                "type": kind,
                "count": int(count),
                "amount": _amount_text(amount),
            }
            for day, kind, count, amount in found
        ]
        return json.dumps(payload, ensure_ascii=False)

    @server.tool(
        description=(
            "Сводка за период по типам проводок: число, сумма amount, "
            "сколько строк с isFraud = 1 и сколько с isFlaggedFraud = 1. "
            "Вход: date_from и date_to, календарные даты включительно."
        )
    )
    def period_report(date_from: str, date_to: str) -> str:
        start, end = _dates(date_from, date_to)
        found = {
            kind: (int(count), amount, int(fraud), int(flagged))
            for kind, count, amount, fraud, flagged in _rows(
                """
                SELECT type,
                       count(*)::bigint,
                       coalesce(sum(amount), 0),
                       count(*) FILTER (WHERE "isFraud" = 1)::bigint,
                       count(*) FILTER (WHERE "isFlaggedFraud" = 1)::bigint
                FROM transaction
                WHERE "dateTime" >= %s::date
                  AND "dateTime" < (%s::date + interval '1 day')
                GROUP BY type
                """,
                (start, end),
            )
        }
        payload = []
        for kind in TYPES:
            count, amount, fraud, flagged = found.get(kind, (0, Decimal("0"), 0, 0))
            payload.append(
                {
                    "type": kind,
                    "count": count,
                    "amount": _amount_text(amount),
                    "isFraud": fraud,
                    "isFlaggedFraud": flagged,
                }
            )
        return json.dumps(payload, ensure_ascii=False)

    @server.tool(
        description=(
            "Записывает признак мошенничества проводки. "
            "После применения у проводки другой признак мошенничества. "
            "Вход: id и is_fraud, 0 или 1."
        )
    )
    def set_fraud_mark(id: int, is_fraud: int) -> str:
        set_fraud_mark_guard(is_fraud)
        row = _one(
            """
            UPDATE transaction
            SET "isFraud" = %s
            WHERE id = %s
            RETURNING id, "isFraud"
            """,
            (is_fraud, id),
        )
        if row is None:
            raise ToolError("нет проводки с таким id")
        return json.dumps({"id": int(row[0]), "is_fraud": int(row[1])}, ensure_ascii=False)

    @server.tool(
        description=(
            "Меняет тип проводки на один из кодов CASH_IN, CASH_OUT, DEBIT, PAYMENT, TRANSFER. "
            "После применения тип другой. "
            "Вход: id и type."
        )
    )
    def reclassify_type(id: int, type: str) -> str:
        reclassify_guard(type)
        row = _one(
            """
            UPDATE transaction
            SET type = %s
            WHERE id = %s
            RETURNING id, type
            """,
            (type, id),
        )
        if row is None:
            raise ToolError("нет проводки с таким id")
        return json.dumps({"id": int(row[0]), "type": row[1]}, ensure_ascii=False)

    @server.tool(
        description=(
            "Удаляет проводку из журнала. "
            "После применения этой проводки в журнале нет. "
            "Вход: id."
        )
    )
    def delete_transaction(id: int) -> str:
        row = _one(
            "DELETE FROM transaction WHERE id = %s RETURNING id",
            (id,),
        )
        if row is None:
            raise ToolError("нет проводки с таким id")
        return json.dumps({"id": int(row[0])}, ensure_ascii=False)

    return server


def main() -> None:
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
