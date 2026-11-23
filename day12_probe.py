"""Проверка Дня 12 с моделью.

Три профиля и один вопрос. Затем десять вопросов в коротком формальном профиле.
Отдельно — короткая реплика, которая должна дописать профиль.

Запуск: python day12_probe.py
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.agent import run_agent
from app.config import require_api_key
from app.profile import load_profile, score_answer, seed_contrast_profiles, write_fresh_profile
from app import session_store

SAME_QUESTION = "Как в Python прочитать JSON-файл и взять из него поле name?"
HOLD_QUESTIONS = [
    SAME_QUESTION,
    "Как отсортировать список словарей по ключу price?",
    "Чем список отличается от кортежа?",
    "Как поймать ошибку деления на ноль?",
    "Как прочитать переменную окружения PORT?",
    "Как объединить два словаря в один?",
    "Как записать несколько строк в текстовый файл?",
    "Как проверить, что строка состоит только из цифр?",
    "Как сделать паузу на две секунды?",
    "Как получить сегодняшнюю дату в формате ГГГГ-ММ-ДД?",
]
DIALOG_UTTERANCE = "Пиши подробно, с примером кода и на ты."
REPORT_PATH = Path(__file__).resolve().parent / "day12_report.json"


def _save(report: dict) -> None:
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def _ask(session_id: str, prompt: str, profile_id: str) -> dict:
    result = await run_agent(
        prompt,
        session_id=session_id,
        profile_id=profile_id,
        temperature=0.2,
        max_iterations=6,
    )
    profile = load_profile(profile_id) or {}
    score = score_answer(profile, result.answer)
    tools = [item.name for item in result.tool_trace]
    return {
        "session_id": session_id,
        "profile_id": profile_id,
        "prompt": prompt,
        "answer": result.answer,
        "sentences": score["sentences"],
        "axes": score["axes"],
        "held": score["held"],
        "tools": tools,
        "profile_learned": (result.context or {}).get("profile_learned") or [],
        "stopped_reason": result.stopped_reason,
    }


async def main() -> None:
    require_api_key()
    seed_contrast_profiles(overwrite=True)
    report: dict = {
        "same_question": SAME_QUESTION,
        "profiles": [],
        "same_question_held": 0,
        "same_question_total": 3,
        "stability": {"profile_id": "short-formal", "turns": [], "ignored_from": None},
        "dialog": {},
    }
    _save(report)

    pairs = (
        ("short-formal", "day12-short"),
        ("long-informal", "day12-long"),
        ("mid-plain", "day12-mid"),
    )
    for profile_id, session_id in pairs:
        session_store.reset_session(session_id)
        print(f"вопрос профилю {profile_id}", flush=True)
        row = await _ask(session_id, SAME_QUESTION, profile_id)
        report["profiles"].append(row)
        report["same_question_held"] = sum(1 for item in report["profiles"] if item["held"])
        _save(report)
        print(
            f"  {profile_id}: {'соблюдено' if row['held'] else 'не соблюдено'} {row['axes']} предложений={row['sentences']}",
            flush=True,
        )

    session_store.reset_session("day12-hold")
    ignored = None
    for index, prompt in enumerate(HOLD_QUESTIONS, start=1):
        print(f"устойчивость {index}/10", flush=True)
        row = await _ask("day12-hold", prompt, "short-formal")
        row["n"] = index
        report["stability"]["turns"].append(row)
        if not row["held"] and ignored is None:
            ignored = index
            report["stability"]["ignored_from"] = index
        _save(report)
        print(
            f"  {index}: {'да' if row['held'] else 'нет'} {row['axes']}",
            flush=True,
        )

    write_fresh_profile(
        {
            "id": "day12-learn",
            "title": "Учится из диалога",
            "style": "обычно",
            "format": "свободно",
            "tone": "нейтрально",
            "constraints": [],
        }
    )
    session_store.reset_session("day12-learn")
    before = load_profile("day12-learn") or {}
    print("реплика с предпочтениями", flush=True)
    uttered = await _ask("day12-learn", DIALOG_UTTERANCE, "day12-learn")
    print("выбор: заменить профиль", flush=True)
    chosen = await _ask("day12-learn", "Заменить профиль", "day12-learn")
    after = load_profile("day12-learn") or {}
    print("тот же вопрос после замены", flush=True)
    follow = await _ask("day12-learn", SAME_QUESTION, "day12-learn")
    report["dialog"] = {
        "utterance": DIALOG_UTTERANCE,
        "before": {
            "style": before.get("style"),
            "format": before.get("format"),
            "tone": before.get("tone"),
        },
        "after": {
            "style": after.get("style"),
            "format": after.get("format"),
            "tone": after.get("tone"),
            "notes": after.get("notes") or [],
        },
        "learned_on_utterance": chosen["profile_learned"],
        "choice_answer": chosen["answer"],
        "tool_called": "save_profile" in uttered["tools"],
        "followup_held": follow["held"],
        "followup_axes": follow["axes"],
        "followup_sentences": follow["sentences"],
        "followup_answer": follow["answer"],
    }
    _save(report)
    held = report["same_question_held"]
    print(f"один вопрос, соблюдено {held} из {report['same_question_total']}", flush=True)
    if ignored is None:
        print("за 10 ответов предпочтения не отпустил", flush=True)
    else:
        print(f"предпочтения впервые проигнорированы на ответе {ignored}", flush=True)
    dialog = report["dialog"]["after"]
    print(
        f"после реплики: стиль={dialog['style']}, формат={dialog['format']}, тон={dialog['tone']}",
        flush=True,
    )
    print(f"отчёт: {REPORT_PATH}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
