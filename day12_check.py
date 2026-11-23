"""Приёмка Дня 12 без модели. Запуск: python day12_check.py"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import app.session_store as session_store
from app.memory import prepare_memory_messages, write_memory
from app.profile import (
    apply_dialog_preferences,
    bind_profile,
    extract_preferences,
    load_profile,
    phrase_supports,
    save_profile_from_tool,
    score_answer,
    sentence_count,
    update_profile_field,
    write_fresh_profile,
)
from day12_probe import DIALOG_UTTERANCE, HOLD_QUESTIONS, SAME_QUESTION


def _expect(cond: bool, label: str) -> None:
    if not cond:
        raise SystemExit(f"FAIL {label}")
    print(f"ok {label}")


def _rules() -> None:
    for text in HOLD_QUESTIONS:
        _expect(extract_preferences(text) == [], f"вопрос не меняет профиль: {text[:32]}")
    _expect(SAME_QUESTION == HOLD_QUESTIONS[0], "общий вопрос — первый из серии")
    found = {item["field"]: item["value"] for item in extract_preferences(DIALOG_UTTERANCE)}
    _expect(
        found == {"style": "подробно", "format": "с кодом", "tone": "неформально"},
        "явная просьба разбирается на три поля",
    )
    _expect(extract_preferences("Пиши кратко и подробно") == [], "противоречивый стиль не пишется")
    long = "Пиши подробно. " + ("слово " * 200)
    _expect(extract_preferences(long) == [], "длинный текст не переписывает профиль")
    note = extract_preferences("Запомни: зови меня Алекс")
    _expect(note and note[0]["field"] == "note", "запомни попадает в заметку")
    _expect(sentence_count("Вам нужно открыть файл. Затем взять поле.") == 2, "два предложения")
    _expect(sentence_count("Вам фраза.\n```python\nx = 1\n```\nВам ещё фраза.") == 2, "код не считается предложением")

    short = {
        "style": "кратко",
        "format": "без кода",
        "tone": "формально",
    }
    brief = "Вам нужно открыть файл и взять поле name."
    held = score_answer(short, brief)
    _expect(held["held"] is True and held["axes"] == {"style": True, "format": True, "tone": True}, "короткий формальный ответ засчитан")
    chatty = " ".join(f"Вам фраза {i}." for i in range(5))
    _expect(score_answer(short, chatty)["axes"]["style"] is False, "пять предложений — уже не кратко")
    _expect(score_answer(short, "Вам поле `name`.")["axes"]["format"] is False, "обратные кавычки — это код")
    _expect(score_answer(short, "Тебе нужно открыть файл.")["axes"]["tone"] is False, "ты ломает формальный тон")

    long_profile = {"style": "подробно", "format": "с кодом", "tone": "неформально"}
    prose = " ".join(f"Тебе поможет шаг {i}." for i in range(8))
    detailed = prose + "\n```python\nprint(1)\n```"
    _expect(score_answer(long_profile, detailed)["held"] is True, "подробный ответ с кодом и ты засчитан")
    _expect(score_answer(long_profile, prose)["axes"]["format"] is False, "без блока кода формат не соблюдён")
    _expect(
        score_answer({"style": "обычно", "format": "без кода", "tone": "нейтрально"}, "Откройте файл и возьмите поле.")["held"]
        is True,
        "нейтральный ответ без кода засчитан",
    )


async def _files() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        sessions = root / "sessions"
        memory = root / "memory"
        sessions.mkdir()
        session_store.AGENT_SESSION_DIR = str(sessions)

        write_fresh_profile(
            {
                "id": "short-formal",
                "title": "Кратко и формально",
                "style": "кратко",
                "format": "без кода",
                "tone": "формально",
                "constraints": ["без вступления и без заключения"],
            },
            base_dir=memory,
        )
        write_fresh_profile(
            {
                "id": "long-informal",
                "title": "Подробно и неформально",
                "style": "подробно",
                "format": "с кодом",
                "tone": "неформально",
                "constraints": [],
            },
            base_dir=memory,
        )
        bound = bind_profile("chat-a", "short-formal", base_dir=memory)
        _expect(bound.get("ok") is True, "чат привязан к профилю")
        stored = write_memory("chat-a", "manager", "long", "Клиент", "ООО Север", base_dir=memory)
        _expect(stored.get("ok") is True, "долгая память пишется своим путём")

        view = await prepare_memory_messages("chat-a", system_text="роль", base_dir=memory)
        bodies = [str(item.get("content") or "") for item in view.messages if item.get("role") == "system"]
        _expect(bodies[1].startswith("[PROFILE]"), "профиль идёт следом за ролью")
        profile_at = next(i for i, body in enumerate(bodies) if body.startswith("[PROFILE]"))
        long_at = next(i for i, body in enumerate(bodies) if body.startswith("[LONG_TERM]"))
        _expect(profile_at < long_at, "профиль раньше долгой памяти")
        _expect("кратко" in bodies[1] and "без кода" in bodies[1] and "вы" in bodies[1], "в запросе стиль, формат и тон")
        layer = next(item for item in view.layers if item["name"] == "profile")
        _expect(layer["included"] is True and layer["tokens"] > 0, "слой профиля входит в запрос")

        other = await prepare_memory_messages("chat-b", system_text="роль", base_dir=memory)
        other_bodies = [str(item.get("content") or "") for item in other.messages]
        _expect(not any(body.startswith("[PROFILE]") for body in other_bodies), "чужой чат профиль не видит")
        empty = next(item for item in other.layers if item["name"] == "profile")
        _expect(empty["included"] is False and empty["tokens"] == 0, "пустой профиль 0 токенов")

        learned = apply_dialog_preferences("chat-a", DIALOG_UTTERANCE, base_dir=memory)
        _expect(learned.get("action") == "ask" and learned.get("updated") == [], "спорная реплика не пишет файл")
        held = load_profile("short-formal", base_dir=memory) or {}
        _expect(held.get("style") == "кратко" and held.get("tone") == "формально", "до выбора профиль прежний")
        replaced = apply_dialog_preferences("chat-a", "Заменить профиль", base_dir=memory)
        _expect(replaced.get("action") == "replace", "выбор замены принят")
        doc = load_profile("short-formal", base_dir=memory) or {}
        _expect(doc.get("style") == "подробно" and doc.get("format") == "с кодом", "файл профиля обновился")
        _expect(doc.get("tone") == "неформально", "тон пришёл после выбора")
        _expect(
            any(item.get("origin") == "dialog" and item.get("source") == "choice" for item in doc.get("history") or []),
            "источник записи — выбор пользователя",
        )
        untouched = load_profile("long-informal", base_dir=memory) or {}
        _expect(untouched.get("style") == "подробно" and untouched.get("tone") == "неформально", "соседний профиль не тронут")
        again = await prepare_memory_messages("chat-a", system_text="роль", base_dir=memory)
        block = next(str(item.get("content") or "") for item in again.messages if str(item.get("content") or "").startswith("[PROFILE]"))
        _expect("не меньше 8" in block and "ты" in block, "следующий запрос видит новые предпочтения")

        noted = apply_dialog_preferences("chat-a", "Запомни: зови меня Алекс", base_dir=memory)
        _expect(any(item["field"] == "note" for item in noted["updated"]), "заметка дописана")
        _expect("зови меня Алекс" in (load_profile("short-formal", base_dir=memory) or {}).get("notes", []), "заметка в файле")

        session_store.append_message_event("chat-a", {"role": "user", "content": SAME_QUESTION})
        denied = save_profile_from_tool("style", "кратко", "chat-a", base_dir=memory)
        _expect(denied.get("ok") is False, "обычный вопрос не меняет профиль через инструмент")
        _expect(phrase_supports(SAME_QUESTION, "format", "с кодом") is False, "в вопросе нет просьбы про код")
        session_store.append_message_event("chat-a", {"role": "user", "content": DIALOG_UTTERANCE})
        blocked = save_profile_from_tool("style", "кратко", "chat-a", base_dir=memory)
        _expect(blocked.get("ok") is False, "инструмент не пишет значение, которого нет в реплике")
        asked = apply_dialog_preferences("chat-a", "Можно покороче отвечать.", base_dir=memory)
        _expect(asked.get("action") == "ask", "покороче спорит с подробным профилем")
        _expect((load_profile("short-formal", base_dir=memory) or {}).get("style") == "подробно", "покороче файл не меняет")
        kept = apply_dialog_preferences("chat-a", "Придерживаться профиля", base_dir=memory)
        _expect(kept.get("action") == "keep", "профиль оставлен")
        _expect((load_profile("short-formal", base_dir=memory) or {}).get("style") == "подробно", "после отказа стиль прежний")

        write_fresh_profile(
            {
                "id": "once-short",
                "title": "Для одного вопроса",
                "style": "кратко",
                "format": "без кода",
                "tone": "формально",
                "constraints": [],
            },
            base_dir=memory,
        )
        bind_profile("chat-once", "once-short", base_dir=memory)
        once_ask = apply_dialog_preferences("chat-once", DIALOG_UTTERANCE, base_dir=memory)
        _expect(once_ask.get("action") == "ask", "перед разовым ответом есть выбор")
        once = apply_dialog_preferences("chat-once", "Только этот вопрос", base_dir=memory)
        _expect(once.get("action") == "once", "разовый ответ выбран")
        _expect((load_profile("once-short", base_dir=memory) or {}).get("style") == "кратко", "разовый ответ файл не меняет")
        from app.profile import profile_hint_text

        _expect(
            "этот ответ" in profile_hint_text(session_store.load_events("chat-once")),
            "в запрос этого хода попадает разовая пометка",
        )

        first = update_profile_field(
            "short-formal",
            "constraint",
            "без вступления и без заключения",
            origin="dialog",
            source="tool",
            session_id="chat-a",
            base_dir=memory,
        )
        second = update_profile_field(
            "short-formal",
            "constraint",
            "без вступления и без заключения",
            origin="dialog",
            source="tool",
            session_id="chat-a",
            base_dir=memory,
        )
        constraints = (load_profile("short-formal", base_dir=memory) or {}).get("constraints") or []
        _expect(first.get("changed") is False and second.get("changed") is False, "повтор ограничения не дублируется")
        _expect(constraints.count("без вступления и без заключения") == 1, "ограничение одно")
        long_text = (memory / "long_term.json").read_text(encoding="utf-8")
        _expect("Клиент" in long_text and "style" not in long_text, "в долгой памяти нет полей профиля")


def main() -> None:
    _rules()
    asyncio.run(_files())
    print("day12 checks passed")


if __name__ == "__main__":
    main()
