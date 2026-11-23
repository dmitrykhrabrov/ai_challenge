"""Инструмент save_profile: одно поле профиля за вызов.

Чат подставляет код. Запись проходит, только если последняя реплика
пользователя прямо просит это поле.
"""

from __future__ import annotations

from typing import Any

from app.profile import save_profile_from_tool

SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "save_profile",
        "description": (
            "Записать одно предпочтение пользователя в его профиль. "
            "Если реплика спорит с уже записанным профилем, не вызывай инструмент: "
            "код сам спросит «заменить профиль», «только этот вопрос» или "
            "«придерживаться профиля». После «заменить профиль» можно записать "
            "спорное поле. На обычный вопрос не вызывать. "
            "field=style: кратко, подробно или обычно. "
            "field=format: с кодом, без кода или свободно. "
            "field=tone: формально, неформально или нейтрально. "
            "field=constraint или note — короткая фраза из реплики. "
            "Один вызов — одно поле. Повтор поля заменяет значение. "
            "Отказ означает, что профиль не изменён."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "enum": ["style", "format", "tone", "constraint", "note"],
                    "description": "Какое поле профиля записать",
                },
                "value": {
                    "type": "string",
                    "description": "Значение дословно в терминах профиля",
                },
            },
            "required": ["field", "value"],
            "additionalProperties": False,
        },
    },
}


def save_profile(field: str, value: str, session_id: str = "") -> dict[str, Any]:
    if not (session_id or "").strip():
        return {"ok": False, "error": "нет чата"}
    return save_profile_from_tool(field, value, session_id)
