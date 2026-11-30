"""Юнит-тесты PostgreSQL-адаптера журнала: SQL, маппинг, ошибки, пустые update."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.ports.transactions import TYPES, StorageError, amount_text
from app.repositories.transactions_pg import PostgresTransactionRepository

pytestmark = pytest.mark.unit


class DriverError(Exception):
    """Ошибка драйвера с предсказуемым именем класса в тексте StorageError."""


class FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class FakeConnection:
    def __init__(self, rows: list[tuple[Any, ...]], calls: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._rows = rows
        self.calls = calls

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> FakeResult:
        self.calls.append((sql, params))
        return FakeResult(self._rows)

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class FakeConnect:
    """Подмена ``_connect``: отдаёт строки и записывает SQL с параметрами."""

    def __init__(
        self,
        rows: list[tuple[Any, ...]] | None = None,
        *,
        error: BaseException | None = None,
    ) -> None:
        self.rows = list(rows or [])
        self.error = error
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.opened = 0

    def __call__(self, *args: Any, **kwargs: Any) -> FakeConnection:
        self.opened += 1
        if self.error is not None:
            raise self.error
        return FakeConnection(self.rows, self.calls)


def _repository(
    rows: list[tuple[Any, ...]] | None = None,
    *,
    error: BaseException | None = None,
) -> tuple[PostgresTransactionRepository, FakeConnect]:
    fake = FakeConnect(rows, error=error)
    return PostgresTransactionRepository(connect_fn=fake), fake


def _single_call(fake: FakeConnect) -> tuple[str, tuple[Any, ...]]:
    assert len(fake.calls) == 1
    return fake.calls[0]


def test_amount_text_has_no_trailing_zeros() -> None:
    assert amount_text(Decimal("100.0000")) == "100"
    assert amount_text(Decimal("0.000")) == "0"
    assert amount_text(Decimal("1.2300")) == "1.23"
    assert amount_text(Decimal("1234567.8900")) == "1234567.89"
    assert amount_text(Decimal("-2.500")) == "-2.5"
    # Прежнее приватное имя сервера остаётся тем же объектом.
    from app.transactions_server import _amount_text

    assert _amount_text is amount_text


def test_daily_turnover_passes_dates_and_maps_rows() -> None:
    repository, fake = _repository(
        [
            ("2026-05-27", "CASH_IN", 2, Decimal("10.00")),
            ("2026-05-28", "PAYMENT", 1, Decimal("0.500")),
        ]
    )

    payload = repository.daily_turnover("2026-05-27", "2026-05-29")

    assert payload == [
        {
            "day": "2026-05-27",
            "type": "CASH_IN",
            "count": 2,
            "amount": "10",
        },
        {
            "day": "2026-05-28",
            "type": "PAYMENT",
            "count": 1,
            "amount": "0.5",
        },
    ]
    sql, params = _single_call(fake)
    assert params == ("2026-05-27", "2026-05-29")
    assert sql.count("%s::date") == 2
    assert 'to_char("dateTime", \'YYYY-MM-DD\')' in sql
    assert "GROUP BY 1, 2" in sql


def test_search_rows_passes_dates_and_maps_fraud_flags() -> None:
    repository, fake = _repository(
        [
            ("2026-05-27", "TRANSFER", 7, Decimal("123.4500"), 3, 1),
            ("2026-05-29", "DEBIT", 1, Decimal("0"), 0, 0),
        ]
    )

    payload = repository.search_rows("2026-05-27", "2026-05-29")

    assert payload == [
        {
            "day": "2026-05-27",
            "type": "TRANSFER",
            "count": 7,
            "amount": "123.45",
            "isFraud": 3,
            "isFlaggedFraud": 1,
        },
        {
            "day": "2026-05-29",
            "type": "DEBIT",
            "count": 1,
            "amount": "0",
            "isFraud": 0,
            "isFlaggedFraud": 0,
        },
    ]
    sql, params = _single_call(fake)
    assert params == ("2026-05-27", "2026-05-29")
    assert sql.count("%s::date") == 2
    assert 'FILTER (WHERE "isFraud" = 1)' in sql
    assert 'FILTER (WHERE "isFlaggedFraud" = 1)' in sql


def test_period_totals_returns_five_types_in_order_and_zero_fills() -> None:
    repository, fake = _repository(
        [
            ("PAYMENT", 4, Decimal("20.2500"), 2, 1),
            ("CASH_IN", 3, Decimal("1000"), 0, 0),
        ]
    )

    payload = repository.period_totals("2026-05-27", "2026-05-29")

    assert [item["type"] for item in payload] == list(TYPES)
    assert payload == [
        {
            "type": "CASH_IN",
            "count": 3,
            "amount": "1000",
            "isFraud": 0,
            "isFlaggedFraud": 0,
        },
        {
            "type": "CASH_OUT",
            "count": 0,
            "amount": "0",
            "isFraud": 0,
            "isFlaggedFraud": 0,
        },
        {
            "type": "DEBIT",
            "count": 0,
            "amount": "0",
            "isFraud": 0,
            "isFlaggedFraud": 0,
        },
        {
            "type": "PAYMENT",
            "count": 4,
            "amount": "20.25",
            "isFraud": 2,
            "isFlaggedFraud": 1,
        },
        {
            "type": "TRANSFER",
            "count": 0,
            "amount": "0",
            "isFraud": 0,
            "isFlaggedFraud": 0,
        },
    ]
    sql, params = _single_call(fake)
    assert params == ("2026-05-27", "2026-05-29")
    assert "GROUP BY type" in sql


def test_driver_error_becomes_storage_error_with_old_text() -> None:
    repository, fake = _repository(error=DriverError("нет связи"))

    with pytest.raises(StorageError) as caught:
        repository.daily_turnover("2026-05-27", "2026-05-29")

    assert str(caught.value) == "отказ хранилища: DriverError: нет связи"
    assert isinstance(caught.value.__cause__, DriverError)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("method", "args", "params", "fragment"),
    [
        ("set_fraud_mark", (42, 1), (1, 42), 'SET "isFraud" = %s'),
        ("reclassify_type", (42, "DEBIT"), ("DEBIT", 42), "SET type = %s"),
        ("delete_transaction", (42,), (42,), "DELETE FROM transaction"),
    ],
)
def test_write_methods_return_none_without_matching_row(
    method: str,
    args: tuple[Any, ...],
    params: tuple[Any, ...],
    fragment: str,
) -> None:
    repository, fake = _repository([])

    assert getattr(repository, method)(*args) is None
    sql, actual_params = _single_call(fake)
    assert actual_params == params
    assert fragment in sql
    assert "RETURNING" in sql


def test_write_methods_map_returned_rows() -> None:
    fraud_repository, fraud_fake = _repository([(42, 1)])
    assert fraud_repository.set_fraud_mark(42, 1) == {"id": 42, "is_fraud": 1}
    assert _single_call(fraud_fake)[1] == (1, 42)

    type_repository, type_fake = _repository([(42, "DEBIT")])
    assert type_repository.reclassify_type(42, "DEBIT") == {"id": 42, "type": "DEBIT"}
    assert _single_call(type_fake)[1] == ("DEBIT", 42)

    delete_repository, delete_fake = _repository([(42,)])
    assert delete_repository.delete_transaction(42) == {"id": 42}
    assert _single_call(delete_fake)[1] == (42,)
