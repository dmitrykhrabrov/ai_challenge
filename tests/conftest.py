"""Общие маркеры и пропуск живых тестов без окружения.

Живой тест помечается ``@pytest.mark.live(needs="pg")`` или ``needs="npx"``.
Без PostgreSQL с загруженным журналом / без npx он уходит в skip, а не в
падение. Остальные тесты получают маркер ``unit`` автоматически.
"""

from __future__ import annotations

import functools
import shutil

import pytest


@functools.lru_cache(maxsize=1)
def postgres_ready() -> bool:
    """PostgreSQL доступен и журнал содержит ожидаемое число строк."""
    try:
        from app.transactions_server import EXPECTED_ROWS, connect
    except Exception:  # noqa: BLE001
        return False
    try:
        with connect(statement_ms=8_000) as conn:
            row = conn.execute("SELECT count(*) FROM transaction").fetchone()
    except Exception:  # noqa: BLE001
        return False
    return bool(row) and int(row[0]) == EXPECTED_ROWS


def npx_ready() -> bool:
    return shutil.which("npx") is not None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Каждый не-живой тест получает маркер unit, чтобы работал ``-m unit``."""
    for item in items:
        if item.get_closest_marker("live") is None:
            item.add_marker(pytest.mark.unit)


@pytest.fixture(autouse=True)
def _live_prerequisites(request: pytest.FixtureRequest) -> None:
    marker = request.node.get_closest_marker("live")
    if marker is None:
        return
    needs = marker.kwargs.get("needs")
    if needs == "pg" and not postgres_ready():
        pytest.skip(
            "live: нужен PostgreSQL с журналом 6 362 620 строк "
            "(TRANSACTIONS_PG* и CSV из app/transactions_server.py)"
        )
    if needs == "npx" and not npx_ready():
        pytest.skip("live: нужен npx (офлайн-обёртка .tmp/bin/npx.cmd)")
