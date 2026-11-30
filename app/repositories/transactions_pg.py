"""PostgreSQL-адаптер журнала проводок.

Здесь живёт весь SQL дня 17–19: DDL, COPY, чтение периода, сводка и
изменения. Бизнес-логика (``app.transactions_server``) вызывает методы
порта и не знает про ``psycopg``.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import psycopg

from app.ports.transactions import (
    TYPES,
    JournalInfo,
    StorageError,
    amount_text,
)

CSV_PATH = Path(r"C:\Users\khrabrov\Downloads\PS_20174392719_1491204439457_log.csv")
EXPECTED_ROWS = 6_362_620
STATEMENT_TIMEOUT_MS = 8_000
CONNECT_TIMEOUT_S = 5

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


def pg_settings() -> dict[str, Any]:
    return {
        "host": os.getenv("TRANSACTIONS_PGHOST", "127.0.0.1"),
        "port": int(os.getenv("TRANSACTIONS_PGPORT", "5432")),
        "dbname": os.getenv("TRANSACTIONS_PGDATABASE", "transactions"),
        "user": os.getenv("TRANSACTIONS_PGUSER", "postgres"),
        "password": os.getenv("TRANSACTIONS_PGPASSWORD", ""),
    }


def connect(
    dbname: str | None = None, *, statement_ms: int = STATEMENT_TIMEOUT_MS
) -> psycopg.Connection:
    settings = pg_settings()
    if dbname is not None:
        settings["dbname"] = dbname
    return psycopg.connect(
        **settings,
        connect_timeout=CONNECT_TIMEOUT_S,
        options=f"-c statement_timeout={statement_ms}",
    )


def _ensure_database() -> None:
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


# Публичное имя сохранено для прежних вызовов.
ensure_database = _ensure_database


class PostgresTransactionRepository:
    """Адаптер порта ``TransactionRepository`` поверх psycopg."""

    def __init__(
        self,
        connect_fn: Callable[..., Any] = connect,
        *,
        csv_path: Path = CSV_PATH,
        expected_rows: int = EXPECTED_ROWS,
    ) -> None:
        self._connect = connect_fn
        self._csv_path = csv_path
        self._expected_rows = expected_rows

    def _fetch(self, sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        try:
            with self._connect() as conn:
                return list(conn.execute(sql, params).fetchall())
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001 - текст ошибки уходит модели
            raise StorageError(
                f"отказ хранилища: {type(exc).__name__}: {exc}"
            ) from exc

    def ensure_database(self) -> None:
        _ensure_database()

    def _load_csv(self, conn: Any) -> None:
        conn.execute("TRUNCATE transaction RESTART IDENTITY")
        with conn.cursor() as cur:
            with cur.copy(COPY_SQL) as copy:
                with self._csv_path.open("r", encoding="utf-8", newline="") as handle:
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        copy.write(chunk)

    def prepare_journal(self) -> JournalInfo:
        with self._connect(statement_ms=0) as conn:
            conn.execute(DDL)
            count = int(conn.execute("SELECT count(*) FROM transaction").fetchone()[0])
            if count != self._expected_rows:
                if not self._csv_path.is_file():
                    raise StorageError(f"нет файла загрузки: {self._csv_path}")
                self._load_csv(conn)
            conn.execute(
                'CREATE INDEX IF NOT EXISTS transaction_dt ON transaction ("dateTime")'
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS transaction_type ON transaction (type)"
            )
            conn.commit()
            count = int(conn.execute("SELECT count(*) FROM transaction").fetchone()[0])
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
                raise StorageError("в журнале нет четырёх проводок")
            return JournalInfo(
                row_count=count,
                amount=row[0],
                first_datetime=row[1],
                example_ids=tuple(int(item) for item in ids),
            )

    def daily_turnover(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        found = self._fetch(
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
            (date_from, date_to),
        )
        return [
            {
                "day": day,
                "type": kind,
                "count": int(count),
                "amount": amount_text(amount),
            }
            for day, kind, count, amount in found
        ]

    def search_rows(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        found = self._fetch(
            """
            SELECT to_char("dateTime", 'YYYY-MM-DD') AS day,
                   type,
                   count(*)::bigint,
                   coalesce(sum(amount), 0),
                   count(*) FILTER (WHERE "isFraud" = 1)::bigint,
                   count(*) FILTER (WHERE "isFlaggedFraud" = 1)::bigint
            FROM transaction
            WHERE "dateTime" >= %s::date
              AND "dateTime" < (%s::date + interval '1 day')
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            (date_from, date_to),
        )
        return [
            {
                "day": day,
                "type": kind,
                "count": int(count),
                "amount": amount_text(amount),
                "isFraud": int(fraud),
                "isFlaggedFraud": int(flagged),
            }
            for day, kind, count, amount, fraud, flagged in found
        ]

    def period_totals(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        found = {
            kind: (int(count), amount, int(fraud), int(flagged))
            for kind, count, amount, fraud, flagged in self._fetch(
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
                (date_from, date_to),
            )
        }
        payload: list[dict[str, Any]] = []
        for kind in TYPES:
            count, amount, fraud, flagged = found.get(
                kind, (0, Decimal("0"), 0, 0)
            )
            payload.append(
                {
                    "type": kind,
                    "count": count,
                    "amount": amount_text(amount),
                    "isFraud": fraud,
                    "isFlaggedFraud": flagged,
                }
            )
        return payload

    def set_fraud_mark(
        self, transaction_id: int, is_fraud: int
    ) -> dict[str, Any] | None:
        rows = self._fetch(
            """
            UPDATE transaction
            SET "isFraud" = %s
            WHERE id = %s
            RETURNING id, "isFraud"
            """,
            (is_fraud, transaction_id),
        )
        if not rows:
            return None
        row = rows[0]
        return {"id": int(row[0]), "is_fraud": int(row[1])}

    def reclassify_type(
        self, transaction_id: int, kind: str
    ) -> dict[str, Any] | None:
        rows = self._fetch(
            """
            UPDATE transaction
            SET type = %s
            WHERE id = %s
            RETURNING id, type
            """,
            (kind, transaction_id),
        )
        if not rows:
            return None
        row = rows[0]
        return {"id": int(row[0]), "type": row[1]}

    def delete_transaction(self, transaction_id: int) -> dict[str, Any] | None:
        rows = self._fetch(
            "DELETE FROM transaction WHERE id = %s RETURNING id",
            (transaction_id,),
        )
        if not rows:
            return None
        return {"id": int(rows[0][0])}
