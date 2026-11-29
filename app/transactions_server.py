"""MCP-сервер журнала проводок. Stdio. Следы печатает клиент, не этот процесс."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import time
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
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

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "data" / "day19"
REPORT_REL_DIR = "data/day19"
DAY19_FAULT_ENV = "DAY19_FAULT_STEP"
PIPELINE_TOOL = "run_report_pipeline"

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


def report_rel_path(date_from: str, date_to: str) -> str:
    """Путь отчёта в том виде, в каком он печатается в следе и подтверждении."""
    return f"{REPORT_REL_DIR}/report-{date_from}_{date_to}.md"


def _decimal_value(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ToolError(f"{field_name}: нужна десятичная строка")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ToolError(f"{field_name}: нужна десятичная строка") from exc


def _int_value(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ToolError(f"{field_name}: нужно целое неотрицательное число")
    return value


def search_rows(date_from: str, date_to: str) -> dict[str, Any]:
    """Шаг 1: чтение журнала по дням и типам. Пустой период — успех со status empty."""
    start, end = _dates(date_from, date_to)
    found = _rows(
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
        (start, end),
    )
    if not found:
        return {"status": "empty", "rows": []}
    rows = [
        {
            "day": day,
            "type": kind,
            "count": int(count),
            "amount": _amount_text(amount),
            "isFraud": int(fraud),
            "isFlaggedFraud": int(flagged),
        }
        for day, kind, count, amount, fraud, flagged in found
    ]
    return {"status": "ok", "rows": rows}


def summarize_rows(date_from: str, date_to: str, rows: Any) -> dict[str, Any]:
    """Шаг 2: свёртка строк шага 1 по пяти типам. Файл не пишется."""
    start, end = _dates(date_from, date_to)
    if not isinstance(rows, list):
        raise ToolError("rows должен быть списком строк")
    if not rows:
        return {"status": "empty", "report": None}
    totals: dict[str, list[Any]] = {
        kind: [0, Decimal("0"), 0, 0] for kind in TYPES
    }
    days: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ToolError(f"строка rows[{index}] должна быть объектом")
        kind = row.get("type")
        if kind not in totals:
            raise ToolError(f"строка rows[{index}]: неизвестный тип {kind!r}")
        day = row.get("day")
        if not isinstance(day, str) or len(day) != 10:
            raise ToolError(f"строка rows[{index}]: day должен быть ГГГГ-ММ-ДД")
        bucket = totals[kind]
        bucket[0] += _int_value(row.get("count"), f"rows[{index}].count")
        bucket[1] += _decimal_value(row.get("amount"), f"rows[{index}].amount")
        bucket[2] += _int_value(row.get("isFraud"), f"rows[{index}].isFraud")
        bucket[3] += _int_value(
            row.get("isFlaggedFraud"), f"rows[{index}].isFlaggedFraud"
        )
        days.add(day)
    by_type = [
        {
            "type": kind,
            "count": totals[kind][0],
            "amount": _amount_text(totals[kind][1]),
            "isFraud": totals[kind][2],
            "isFlaggedFraud": totals[kind][3],
        }
        for kind in TYPES
    ]
    total_count = sum(item["count"] for item in by_type)
    total_amount = sum(
        (Decimal(item["amount"]) for item in by_type), Decimal("0")
    )
    report = {
        "period": {"date_from": start, "date_to": end},
        "by_type": by_type,
        "total_count": total_count,
        "total_amount": _amount_text(total_amount),
        "days": len(days),
    }
    return {"status": "ok", "report": report}


def _normalize_report(report: Any) -> dict[str, Any]:
    """Проверка отчёта перед рендером: пять типов в порядке TYPES и сходящиеся итоги."""
    if not isinstance(report, dict):
        raise ToolError("отчёт должен быть объектом")
    period = report.get("period")
    if not isinstance(period, dict):
        raise ToolError("в отчёте нет period")
    date_from, date_to = _dates(
        str(period.get("date_from") or ""), str(period.get("date_to") or "")
    )
    items = report.get("by_type")
    if not isinstance(items, list) or len(items) != len(TYPES):
        raise ToolError("в отчёте нужны пять типов")
    by_type = []
    total_count = 0
    total_amount = Decimal("0")
    total_fraud = 0
    total_flagged = 0
    for index, kind in enumerate(TYPES):
        item = items[index]
        if not isinstance(item, dict) or item.get("type") != kind:
            raise ToolError("типы в отчёте должны идти в порядке TYPES")
        count = _int_value(item.get("count"), f"by_type[{index}].count")
        amount = _decimal_value(item.get("amount"), f"by_type[{index}].amount")
        fraud = _int_value(item.get("isFraud"), f"by_type[{index}].isFraud")
        flagged = _int_value(
            item.get("isFlaggedFraud"), f"by_type[{index}].isFlaggedFraud"
        )
        by_type.append(
            {
                "type": kind,
                "count": count,
                "amount": _amount_text(amount),
                "isFraud": fraud,
                "isFlaggedFraud": flagged,
            }
        )
        total_count += count
        total_amount += amount
        total_fraud += fraud
        total_flagged += flagged
    if total_count <= 0:
        raise ToolError("пустой отчёт не пишется")
    days = _int_value(report.get("days"), "days")
    if days < 1:
        raise ToolError("days: нужен хотя бы один день с проводками")
    if _int_value(report.get("total_count"), "total_count") != total_count:
        raise ToolError("total_count не равен сумме count")
    if _decimal_value(report.get("total_amount"), "total_amount") != total_amount:
        raise ToolError("total_amount не равен сумме amount")
    return {
        "period": {"date_from": date_from, "date_to": date_to},
        "by_type": by_type,
        "total_count": total_count,
        "total_amount": _amount_text(total_amount),
        "total_fraud": total_fraud,
        "total_flagged": total_flagged,
        "days": days,
    }


def _render_report(data: dict[str, Any]) -> str:
    lines = [
        "# Отчёт по проводкам",
        "",
        f"Период: {data['period']['date_from']} — {data['period']['date_to']}",
        "",
        "| Тип | Проводок | Сумма | isFraud | isFlaggedFraud |",
        "|---|---:|---:|---:|---:|",
    ]
    for item in data["by_type"]:
        lines.append(
            f"| {item['type']} | {item['count']} | {item['amount']} "
            f"| {item['isFraud']} | {item['isFlaggedFraud']} |"
        )
    lines.append(
        f"| Итого | {data['total_count']} | {data['total_amount']} "
        f"| {data['total_fraud']} | {data['total_flagged']} |"
    )
    lines.append("")
    lines.append(f"Дней с проводками: {data['days']}")
    return "\n".join(lines) + "\n"


def report_markdown(report: Any) -> str:
    return _render_report(_normalize_report(report))


def write_report(date_from: str, date_to: str, text: str) -> Path:
    """Атомарная запись: временный файл в той же папке и замена целевого."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    target = REPORT_DIR / f"report-{date_from}_{date_to}.md"
    fd, tmp_name = tempfile.mkstemp(dir=REPORT_DIR, prefix=".report-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise
    return target


def save_markdown(report: Any) -> dict[str, Any]:
    """Шаг 3: рендер и запись Markdown. bytes и checksum снимаются с файла."""
    data = _normalize_report(report)
    text = _render_report(data)
    try:
        target = write_report(data["period"]["date_from"], data["period"]["date_to"], text)
    except OSError as exc:
        raise ToolError(f"запись не удалась: {type(exc).__name__}: {exc}") from exc
    raw = target.read_bytes()
    return {
        "status": "ok",
        "path": report_rel_path(data["period"]["date_from"], data["period"]["date_to"]),
        "bytes": len(raw),
        "checksum": f"sha256:{hashlib.sha256(raw).hexdigest()}",
        "count": data["total_count"],
    }


def _fault_step() -> str:
    return (os.getenv(DAY19_FAULT_ENV) or "").strip().lower()


def _step_record(
    step: str, status: str, code: str | None, started: float, **extra: Any
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "step": step,
        "status": status,
        "code": code,
        "duration_ms": round((time.perf_counter() - started) * 1000),
    }
    record.update(extra)
    return record


def _stopped_envelope(
    failed_step: str, code: str, error: str, steps: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "status": "stopped",
        "completed": False,
        "failed_step": failed_step,
        "code": code,
        "saved": False,
        "count": 0,
        "bytes": None,
        "checksum": None,
        "path": None,
        "report": None,
        "steps": steps,
        "error": error,
        "partial": False,
        "effects": [],
    }


def _fault_error(step: str) -> str:
    return f"сбой шага {step} по {DAY19_FAULT_ENV}"


def run_report_pipeline(date_from: str, date_to: str) -> dict[str, Any]:
    """Композиция шагов в памяти сервера. Любая ошибка или пустота — остановка."""
    fault = _fault_step()
    steps: list[dict[str, Any]] = []

    started = time.perf_counter()
    if fault == "search":
        steps.append(
            _step_record(
                "search", "error", "step_error", started, count=0, error=_fault_error("search")
            )
        )
        return _stopped_envelope("search", "step_error", f"шаг search: {_fault_error('search')}", steps)
    try:
        found = search_rows(date_from, date_to)
    except Exception as exc:  # noqa: BLE001
        detail = str(exc).strip() or type(exc).__name__
        steps.append(
            _step_record("search", "error", "step_error", started, count=0, error=detail)
        )
        return _stopped_envelope("search", "step_error", f"шаг search: {detail}", steps)
    if found["status"] == "empty":
        steps.append(
            _step_record("search", "empty", "empty", started, count=0, error=None)
        )
        return _stopped_envelope(
            "search", "empty", "за период нет проводок", steps
        )
    steps.append(
        _step_record(
            "search", "ok", None, started, count=len(found["rows"]), error=None
        )
    )

    started = time.perf_counter()
    if fault == "summarize":
        steps.append(
            _step_record(
                "summarize", "error", "step_error", started, count=0, error=_fault_error("summarize")
            )
        )
        return _stopped_envelope(
            "summarize", "step_error", f"шаг summarize: {_fault_error('summarize')}", steps
        )
    try:
        summary = summarize_rows(date_from, date_to, found["rows"])
    except Exception as exc:  # noqa: BLE001
        detail = str(exc).strip() or type(exc).__name__
        steps.append(
            _step_record("summarize", "error", "step_error", started, count=0, error=detail)
        )
        return _stopped_envelope(
            "summarize", "step_error", f"шаг summarize: {detail}", steps
        )
    if summary["status"] == "empty" or summary["report"] is None:
        steps.append(
            _step_record("summarize", "empty", "empty", started, count=0, error=None)
        )
        return _stopped_envelope(
            "summarize", "empty", "сводка пуста", steps
        )
    report = summary["report"]
    steps.append(
        _step_record("summarize", "ok", None, started, count=report["total_count"])
    )

    started = time.perf_counter()
    if fault == "save":
        steps.append(
            _step_record("save", "error", "step_error", started, error=_fault_error("save"))
        )
        return _stopped_envelope(
            "save", "step_error", f"шаг save: {_fault_error('save')}", steps
        )
    try:
        saved = save_markdown(report)
    except Exception as exc:  # noqa: BLE001
        detail = str(exc).strip() or type(exc).__name__
        steps.append(
            _step_record("save", "error", "step_error", started, error=detail)
        )
        return _stopped_envelope("save", "step_error", f"шаг save: {detail}", steps)
    steps.append(_step_record("save", "ok", None, started, bytes=saved["bytes"]))

    return {
        "status": "ok",
        "completed": True,
        "failed_step": None,
        "code": None,
        "saved": True,
        "count": saved["count"],
        "bytes": saved["bytes"],
        "checksum": saved["checksum"],
        "path": saved["path"],
        "report": report,
        "steps": steps,
        "error": None,
        "partial": False,
        "effects": [saved["path"]],
    }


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

    @server.tool(
        description=(
            "Читает журнал проводок за период и отдаёт строки по дням и типам: "
            "day, type, count, amount, isFraud, isFlaggedFraud. "
            "Вход: date_from и date_to, календарные даты включительно. "
            "Пустой период — status empty и пустой rows."
        )
    )
    def search_transactions(date_from: str, date_to: str) -> str:
        return json.dumps(search_rows(date_from, date_to), ensure_ascii=False)

    @server.tool(
        description=(
            "Сворачивает строки search_transactions по пяти типам в отчёт: "
            "count, amount, isFraud, isFlaggedFraud и days. "
            "Вход: date_from, date_to, rows. Файл не пишет, Markdown не рендерит. "
            "Пустые rows — status empty без отчёта."
        )
    )
    def summarize_transactions(
        date_from: str, date_to: str, rows: list[dict[str, Any]]
    ) -> str:
        return json.dumps(
            summarize_rows(date_from, date_to, rows), ensure_ascii=False
        )

    @server.tool(
        description=(
            "Записывает Markdown-отчёт в файл data/day19/report-<date_from>_<date_to>.md. "
            "После применения появляется файл .md. "
            "Вход: report. Пустой или неполный отчёт не пишется."
        )
    )
    def save_report(report: dict[str, Any]) -> str:
        return json.dumps(save_markdown(report), ensure_ascii=False)

    @server.tool(
        name=PIPELINE_TOOL,
        description=(
            "Строит отчёт по проводкам за период и сохраняет его в файл "
            "data/day19/report-<date_from>_<date_to>.md: чтение журнала, сводка по типам, "
            "запись Markdown. После применения появляется файл .md. "
            "Единственный признак успеха — status ok; при status stopped отчёт пуст, "
            "файл не сохранён, следующий шаг не вызывался. Вход: date_from и date_to."
        )
    )
    def pipeline_tool(date_from: str, date_to: str) -> str:
        return json.dumps(
            run_report_pipeline(date_from, date_to), ensure_ascii=False
        )

    return server


def main() -> None:
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
