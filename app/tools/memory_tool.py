"""Инструмент save_memory: одно поле за вызов. Чат и роль подставляет агент."""

from __future__ import annotations

from typing import Any

from app.memory import write_memory

SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "save_memory",
        "description": (
            "Записать одно поле. Код выбирает слой по ключу. "
            "дедлайн (срок), статус, версия — одно значение в долговременной памяти, новое заменяет старое. "
            "решение и история — пункт в список, прежние пункты остаются. "
            "требование, подход, цель — доска этой задачи. "
            "Остальные ключи: working — доска чата, long — общая память по роли. "
            "Один вызов — один key и value. Ленту не копировать. "
            "Отказ кода означает, что запись не сделана."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "layer": {
                    "type": "string",
                    "enum": ["working", "long"],
                    "description": "working — доска этого чата, long — общая память",
                },
                "key": {"type": "string", "description": "Имя поля"},
                "value": {"type": "string", "description": "Значение дословно"},
            },
            "required": ["layer", "key", "value"],
            "additionalProperties": False,
        },
    },
}


def save_memory(
    layer: str,
    key: str,
    value: str,
    session_id: str = "",
    role: str = "",
) -> dict[str, Any]:
    return write_memory(session_id, role, layer, key, value)
