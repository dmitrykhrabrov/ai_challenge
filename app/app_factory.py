"""Сборка FastAPI-приложения: lifespan, роутеры, статика.

Lifespan повторяет порядок прежнего ``app/main.py``: хаб создаётся и
открывается первым, планировщик стартует после него и останавливается
раньше; закрытие обоих — в ``finally``. Фабрики хаба и планировщика
передаются снаружи, поэтому ``app.main`` сохраняет прежние точки подмены
(``app.main.McpHub``, ``app.scheduler.Scheduler``).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.routes import agent as agent_routes
from app.api.routes import chat as chat_routes
from app.api.routes import chat_rag as chat_rag_routes
from app.api.routes import memory as memory_routes
from app.api.routes import meta as meta_routes
from app.api.routes import profiles as profiles_routes
from app.api.routes import rag as rag_routes
from app.api.routes import sessions as sessions_routes
from app.api.routes.meta import STATIC_DIR

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

# Порядок включения повторяет порядок объявления маршрутов в app/main.py.
ROUTERS = (
    meta_routes.router,
    sessions_routes.router,
    memory_routes.router,
    profiles_routes.router,
    chat_routes.router,
    agent_routes.router,
    rag_routes.router,
    # День 25: чат-слой подключается последним.
    chat_rag_routes.router,
)


def make_lifespan(
    hub_factory: Callable[[], Any],
    scheduler_factory: Callable[[], Any],
) -> Lifespan:
    """Собрать lifespan: hub.open → scheduler.start → ... → stop → close.

    След соединения MCP печатается при старте процесса, до первого Send.
    Планировщик дня 18 стартует после hub и останавливается раньше его:
    своя задача и свой Stdio-клиент, в массив tools модели не попадает.
    """

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub = hub_factory()
        _app.state.mcp_hub = hub
        scheduler = scheduler_factory()
        _app.state.day18_scheduler = scheduler
        await hub.open()
        await scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            await hub.close()

    return lifespan


def _default_hub_factory() -> Any:
    """Хаб процесса. Импорт ленивый: app_factory не тянет MCP при импорте."""
    from app.mcp_hub import McpHub

    return McpHub()


def _default_scheduler_factory() -> Any:
    from app.scheduler import Scheduler

    return Scheduler()


# Рабочий lifespan по умолчанию: create_app() без аргументов соберёт хаб и
# планировщик так же, как прежний app/main.py.
DEFAULT_LIFESPAN = make_lifespan(_default_hub_factory, _default_scheduler_factory)


def create_app(*, lifespan: Lifespan | None = DEFAULT_LIFESPAN) -> FastAPI:
    """Создать приложение.

    По умолчанию подключается ``DEFAULT_LIFESPAN`` (MCP-хаб и планировщик).
    ``create_app(lifespan=None)`` собирает приложение без них — так его
    поднимают unit-тесты, которым не нужны сеть и внешние процессы.
    """
    app = FastAPI(title="AI Challenge", version="0.5.0", lifespan=lifespan)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    for router in ROUTERS:
        app.include_router(router)
    return app
