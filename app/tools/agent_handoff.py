"""Сообщение другой роли: в её чат уходит текст, не чужой журнал."""

from __future__ import annotations

from typing import Any

from app.day10 import deliver_to_analyst, pin_from_sender, role_session

SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "ask_agent",
        "description": (
            "Передать сообщение другой роли (manager, lawyer, analyst). "
            "В её чат попадает только этот текст. Если attach_version=true и отправитель — менеджер, "
            "ей закрепляется последняя выпущенная версия договора. "
            "Из другого чата флаг версию не закрепляет. "
            "Чужой журнал не прикладывается. В ответ вернётся реплика той роли."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "role": {
                    "type": "string",
                    "enum": ["manager", "lawyer", "analyst"],
                    "description": "Кому отправить",
                },
                "text": {
                    "type": "string",
                    "description": "Текст письма",
                },
                "message": {
                    "type": "string",
                    "description": "То же письмо, если удобнее поле message",
                },
                "attach_version": {
                    "type": "boolean",
                    "description": "Закрепить последнюю версию. Срабатывает только из чата менеджера",
                },
            },
            "required": ["role", "message"],
            "additionalProperties": False,
        },
    },
}


def ask_agent(
    role: str,
    text: str,
    attach_version: bool = False,
    sender_role: str = "",
    message: str = "",
) -> dict[str, Any]:
    """Запасной синхронный вход. Без роли отправителя версию не закрепляет."""
    role_name = (role or "").strip().lower()
    target = role_session(role_name)
    if not target:
        return {"ok": False, "error": f"чат роли {role_name} не открыт"}
    body = (text or message or "").strip()
    pinned = False
    pin_note = ""
    if attach_version:
        pinned_result = pin_from_sender(sender_role, target)
        pinned = bool(pinned_result.get("pinned"))
        pin_note = str(pinned_result.get("note") or pinned_result.get("error") or "")
        if pinned_result.get("error"):
            return {"ok": False, "error": pinned_result["error"], "pinned": False}
        if pinned and role_name == "analyst":
            delivered = deliver_to_analyst(body)
            delivered["pinned"] = True
            return delivered
    return {
        "ok": True,
        "role": role_name,
        "session_id": target,
        "pinned": pinned,
        "note": pin_note or "вызов принят циклом агента",
    }
