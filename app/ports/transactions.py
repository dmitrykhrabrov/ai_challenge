"""Порт журнала проводок.

Протокол не знает про PostgreSQL, MCP и FastAPI: адаптер отдаёт уже
смапленные строки в том виде, в каком их печатают инструменты.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

# Пять кодов типа проводки. Порядок важен: отчёт печатает типы в нём.
TRANSACTION_TYPES: tuple[str, ...] = (
    "CASH_IN",
    "CASH_OUT",
    "DEBIT",
    "PAYMENT",
    "TRANSFER",
)
# Старое имя остаётся публичным: его импортируют scheduler и тесты.
TYPES = TRANSACTION_TYPES


def amount_text(value: Decimal) -> str:
    """Decimal → строка без хвостовых нулей. Формат ответов не меняется."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


@dataclass(frozen=True)
class JournalInfo:
    """Строка отчёта старта: что прочитано из журнала после загрузки."""

    row_count: int
    amount: Decimal
    first_datetime: datetime
    example_ids: tuple[int, ...]


class StorageError(RuntimeError):
    """Хранилище недоступно или отклонило запрос.

    Сервер переводит её в ``ToolError`` с прежним текстом, поэтому модели
    приходит то же сообщение, что и до выноса SQL.
    """


@runtime_checkable
class TransactionRepository(Protocol):
    """Чтение и изменение журнала. Все методы, кроме ``ensure_database``,
    поднимают ``StorageError`` вместо исключений драйвера.
    """

    def ensure_database(self) -> None:
        """Создать базу, если её нет. Ошибки драйвера не маскируются."""
        ...

    def prepare_journal(self) -> JournalInfo:
        """Создать схему, при несовпадении строк перезалить CSV, вернуть старт."""
        ...

    def daily_turnover(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        """Строки day/type/count/amount по дням и типам."""
        ...

    def search_rows(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        """Строки day/type/count/amount/isFraud/isFlaggedFraud."""
        ...

    def period_totals(self, date_from: str, date_to: str) -> list[dict[str, Any]]:
        """Пять типов в порядке TYPES: count/amount/isFraud/isFlaggedFraud."""
        ...

    def set_fraud_mark(
        self, transaction_id: int, is_fraud: int
    ) -> dict[str, Any] | None:
        """Вернуть id/is_fraud или None, если проводки нет."""
        ...

    def reclassify_type(
        self, transaction_id: int, kind: str
    ) -> dict[str, Any] | None:
        """Вернуть id/type или None, если проводки нет."""
        ...

    def delete_transaction(self, transaction_id: int) -> dict[str, Any] | None:
        """Вернуть id или None, если проводки нет."""
        ...
