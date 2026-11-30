"""Доменные исключения агента → HTTP-ответ.

Правила и коды прежние (``app/main.py:213-225``): ``RuntimeError`` → 500,
``HTTPStatusError`` → статус апстрима, сеть/TLS → 502, ``ValueError`` → 502,
остальное → 500. Имя ``_agent_http_errors`` сохранено для старых импортов.
"""

from __future__ import annotations

from fastapi import HTTPException
from httpx import ConnectError, HTTPStatusError, ProxyError, TimeoutException


def agent_http_errors(exc: Exception) -> HTTPException:
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=500, detail=str(exc))
    if isinstance(exc, HTTPStatusError):
        return HTTPException(
            status_code=exc.response.status_code,
            detail=f"DeepSeek API error: {exc.response.text}",
        )
    if isinstance(exc, (ConnectError, ProxyError, TimeoutException)):
        return HTTPException(status_code=502, detail=f"Сеть/TLS до DeepSeek: {exc}")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=502, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


# Прежнее приватное имя из app/main.py.
_agent_http_errors = agent_http_errors
