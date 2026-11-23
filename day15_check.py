"""Приёмка Дня 15 без модели. Запуск: python day15_check.py"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile

from app.memory import (
    active_long_map,
    close_task_if_said,
    prepare_memory_messages,
    write_memory,
)


def _expect(cond: bool, label: str) -> None:
    if not cond:
        raise SystemExit(f"FAIL {label}")
    print(f"ok {label}")


def _prompt_text(view) -> str:
    return "\n".join(
        str(item.get("content") or "")
        for item in view.messages
        if item.get("role") == "system"
    )


async def _run() -> None:
    with tempfile.TemporaryDirectory() as raw:
        memory = Path(raw) / "memory"
        chat = "day15"

        client = write_memory(chat, "manager", "long", "Клиент", "ООО Север", base_dir=memory)
        _expect(client.get("ok") is True and client.get("key") == "Клиент", "клиент пишется как был")

        first = write_memory(
            chat,
            "manager",
            "working",
            "срок",
            "СРОК-ПТ",
            written_at="2026-11-23T08:00:00.000Z",
            base_dir=memory,
        )
        _expect(first.get("ok") is True and first.get("layer") == "long" and first.get("key") == "дедлайн", "срок ложится в дедлайн")
        second = write_memory(
            chat,
            "manager",
            "long",
            "дедлайн",
            "СРОК-ПН",
            written_at="2026-11-23T12:00:00.000Z",
            base_dir=memory,
        )
        _expect(second.get("ok") is True and second.get("replaced") is True, "поздний срок заменяет")
        stale = write_memory(
            chat,
            "manager",
            "long",
            "срок",
            "СРОК-СТАРЫЙ",
            written_at="2026-11-23T09:00:00.000Z",
            base_dir=memory,
        )
        _expect(stale.get("ok") is False, "раннее время не затирает позднее")
        _expect(active_long_map(base_dir=memory).get("дедлайн") == "СРОК-ПН", "в складе один срок")

        status = write_memory(chat, "manager", "working", "статус", "СТАТУС-РАБОТА", base_dir=memory)
        _expect(status.get("layer") == "long" and status.get("key") == "статус", "статус в долгой памяти")
        version = write_memory(chat, "manager", "long", "версия", "3", base_dir=memory)
        _expect(version.get("ok") is True and active_long_map(base_dir=memory).get("версия") == "3", "версия одна")
        moved = write_memory(chat, "manager", "long", "версия", "4", base_dir=memory)
        _expect(moved.get("replaced") is True and active_long_map(base_dir=memory).get("версия") == "4", "версия заменена")

        decision_a = write_memory(chat, "manager", "long", "решение", "РЕШЕНИЕ-А", base_dir=memory)
        decision_b = write_memory(chat, "manager", "long", "принятое решение", "РЕШЕНИЕ-Б", base_dir=memory)
        _expect(decision_a.get("appended") is True and decision_b.get("appended") is True, "решения копятся")
        joined = active_long_map(base_dir=memory).get("решение") or ""
        _expect("РЕШЕНИЕ-А" in joined and "РЕШЕНИЕ-Б" in joined, "оба решения активны")

        history = write_memory(chat, "manager", "long", "история изменений", "сдвинули срок", base_dir=memory)
        _expect(history.get("ok") is True and history.get("key") == "история", "история списком в long")

        need = write_memory(chat, "manager", "long", "требование", "ТРЕБ-EXCEL", base_dir=memory)
        _expect(need.get("layer") == "working" and need.get("key") == "требование", "требование только на доске")
        approach = write_memory(chat, "manager", "working", "подход", "ПОДХОД-СТАРЫЙ", base_dir=memory)
        _expect(approach.get("layer") == "working", "подход на доске")
        approach_new = write_memory(chat, "manager", "working", "подход", "ПОДХОД-НОВЫЙ", base_dir=memory)
        _expect(approach_new.get("replaced") is True, "подход заменён")
        cancelled = write_memory(chat, "manager", "working", "требования", "отменено", base_dir=memory)
        _expect(cancelled.get("replaced") is True and cancelled.get("key") == "требование", "отмена требования заменяет")

        long_file = json.loads((memory / "long_term.json").read_text(encoding="utf-8"))
        deadline_logs = [
            item for item in long_file.get("changes") or [] if item.get("key") == "дедлайн"
        ]
        _expect(len(deadline_logs) == 1, "замена срока одна запись лога")
        log = deadline_logs[0]
        _expect(log.get("was") == "СРОК-ПТ" and log.get("became") == "СРОК-ПН", "в логе было и стало")
        _expect(bool(log.get("was_at")) and bool(log.get("became_at")), "в логе оба времени")
        active_deadlines = [
            item
            for item in long_file.get("records") or []
            if item.get("status") == "active" and item.get("key") == "дедлайн"
        ]
        _expect(len(active_deadlines) == 1 and active_deadlines[0].get("written_at"), "у факта время записи")

        view = await prepare_memory_messages(chat, system_text="роль", base_dir=memory)
        text = _prompt_text(view)
        long_preview = next(item for item in view.layers if item["name"] == "long")["preview"]
        work_preview = next(item for item in view.layers if item["name"] == "working")["preview"]
        _expect("СРОК-ПН" in long_preview and "СРОК-ПТ" not in long_preview, "в долгий слой старый срок не входит")
        _expect("СРОК-СТАРЫЙ" not in text, "отклонённый срок не в запросе")
        _expect("РЕШЕНИЕ-А" in long_preview and "РЕШЕНИЕ-Б" in long_preview, "список решений в запросе")
        _expect("ПОДХОД-НОВЫЙ" in work_preview and "ПОДХОД-СТАРЫЙ" not in work_preview, "на доске новый подход")
        _expect("ТРЕБ-EXCEL" not in work_preview and "отменено" in work_preview, "на доске отмена требования")
        _expect("was_at" not in text and "became_at" not in text, "лог замены не в запросе")

        kept = close_task_if_said(chat, "задача не закрыта", base_dir=memory)
        _expect(kept.get("task_closed") is False, "отрицание не закрывает задачу")
        board_before = json.loads((memory / "working" / "day15.json").read_text(encoding="utf-8"))
        _expect(any(item.get("status") == "active" for item in board_before.get("active") or []), "доска ещё с фактами")

        closed = close_task_if_said(chat, "Задача закрыта.", base_dir=memory)
        _expect(closed.get("task_closed") is True, "фраза закрывает задачу")
        board = json.loads((memory / "working" / "day15.json").read_text(encoding="utf-8"))
        _expect(not board.get("active") and not board.get("paused"), "рабочая память пустая")
        _expect(any(item.get("key") == "подход" for item in board.get("changes") or []), "лог доски сохранился")
        blocked = write_memory(chat, "manager", "working", "подход", "ПОДХОД-СНОВА", base_dir=memory)
        _expect(blocked.get("ok") is False, "после закрытия доска не пополняется")
        after = active_long_map(base_dir=memory)
        _expect(after.get("Клиент") == "ООО Север", "клиент на месте")
        _expect(after.get("дедлайн") == "СРОК-ПН", "срок на месте")
        _expect(after.get("статус") == "СТАТУС-РАБОТА", "статус на месте")
        _expect("РЕШЕНИЕ-А" in (after.get("решение") or ""), "решения на месте")
        long_after = json.loads((memory / "long_term.json").read_text(encoding="utf-8"))
        _expect(any(item.get("became") == "СРОК-ПН" for item in long_after.get("changes") or []), "лог долгой памяти на месте")

        released = close_task_if_said(chat, "какой сейчас срок", base_dir=memory)
        _expect(released.get("task_closed") is False, "следующая реплика снимает удержание")
        again = write_memory(chat, "manager", "working", "цель", "новая задача", base_dir=memory)
        _expect(again.get("ok") is True, "новая задача снова пишется на доску")

    print("day15 checks passed")


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
