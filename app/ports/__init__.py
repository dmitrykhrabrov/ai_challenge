"""Порты внешних швов: контракты без FastAPI, MCP и конкретных хранилищ.

Порты описывают только то, что нужно бизнес-логике. Адаптеры живут в
``app.repositories`` и подключаются в composition root (entrypoints/сервер).
"""

from __future__ import annotations

from app.ports.profiles import ProfileRepository
from app.ports.sessions import SessionRepository
from app.ports.transactions import (
    TRANSACTION_TYPES,
    TYPES,
    JournalInfo,
    StorageError,
    TransactionRepository,
    amount_text,
)

__all__ = [
    "TRANSACTION_TYPES",
    "TYPES",
    "JournalInfo",
    "ProfileRepository",
    "SessionRepository",
    "StorageError",
    "TransactionRepository",
    "amount_text",
]
