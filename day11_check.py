"""Приёмка Дня 11 без модели. Запуск: python day11_check.py"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import app.day10 as day10
import app.memory as memory_mod
import app.session_store as session_store
from app.day10 import (
    apply_user_message,
    message_tokens,
    pin_from_sender,
    pinned_version,
    publish_version,
    register_role,
)
from app.memory import (
    active_long_map,
    clear_memory_layer,
    compute_budgets,
    prepare_memory_messages,
    select_tail_start,
    write_memory,
)


def _expect(cond: bool, label: str) -> None:
    if not cond:
        raise SystemExit(f"FAIL {label}")
    print(f"ok {label}")


def _tape_rules() -> None:
    budgets = compute_budgets(131072, 700, 2400, 10**9, 10**9)
    _expect(budgets["safety"] == 13107, "safety 10% окна")
    _expect(budgets["a_out"] == 10486, "запас ответа 8% окна")
    _expect(budgets["a_tools"] == 19661, "запас инструментов 15% окна")
    _expect(budgets["room"] == 84718, "room после sys и tools")
    _expect(budgets["long_budget"] == 12708, "долгая память 15% room")
    _expect(budgets["work_budget"] == 8472, "доска 10% room")
    _expect(budgets["R"] == 63538, "остаток на ленту")

    empty = compute_budgets(131072, 700, 2400, 0, 0)
    _expect(empty["R"] == 84718, "пустые слои отдают долю в ленту")

    chain = [
        {"role": "user", "content": "старое"},
        {"role": "assistant", "content": "между"},
        {"role": "user", "content": "последнее"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": "t", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "1", "content": "x" * 400},
    ]
    start = select_tail_start(chain, 30)
    _expect(chain[start]["role"] != "tool", "хвост не начинается с tool")
    _expect(chain[start]["content"] == "последнее", "длинный ход берётся целиком и не тянет старше")


async def _run() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        sessions = root / "sessions"
        memory = root / "memory"
        sessions.mkdir()
        day10.AGENT_SESSION_DIR = str(sessions)
        session_store.AGENT_SESSION_DIR = str(sessions)

        manager = "mgr"
        lawyer = "law"
        analyst = "an"
        register_role(manager, "manager")
        register_role(lawyer, "lawyer")
        register_role(analyst, "analyst")

        apply_user_message(manager, "Карточка\nКлиент: ООО Север\n")
        events = session_store.load_events(manager)
        _expect(not any(event.get("type") == "facts" for event in events), "карточка не пишет facts")
        _expect(active_long_map(base_dir=memory) == {}, "карточка не пишет склад")

        saved = write_memory(lawyer, "lawyer", "long", "Штраф за просрочку шага", "15000 руб", base_dir=memory)
        _expect(saved.get("ok") is True, "юрист пишет штраф")
        publish_version(manager, memory_base=memory)
        day10.pin_version(analyst, 1)

        replaced = write_memory(lawyer, "lawyer", "long", "Штраф за просрочку шага", "5000000 руб", base_dir=memory)
        _expect(replaced.get("ok") is True, "повтор штрафа")
        records = (memory / "long_term.json").read_text(encoding="utf-8")
        _expect('"replaced"' in records and "5000000 руб" in records, "старое значение replaced")

        denied = write_memory(analyst, "analyst", "long", "Штраф", "1 руб", base_dir=memory)
        _expect(denied.get("ok") is False, "аналитик не пишет long")
        _expect(active_long_map(base_dir=memory).get("Штраф за просрочку шага") == "5000000 руб", "склад не изменился")

        client = write_memory(lawyer, "lawyer", "long", "Клиент", "Чужой", base_dir=memory)
        _expect(client.get("ok") is False, "юрист не пишет клиента")
        boss = write_memory(manager, "manager", "long", "Клиент", "ООО Север", base_dir=memory)
        _expect(boss.get("ok") is True and active_long_map(base_dir=memory)["Клиент"] == "ООО Север", "менеджер пишет клиента")

        board = write_memory(analyst, "analyst", "working", "Открыто", "сверить аванс", base_dir=memory)
        _expect(board.get("ok") is True, "аналитик пишет доску")
        _expect((memory / "working" / "an.json").is_file(), "доска только этого чата")
        _expect(not (memory / "working" / "mgr.json").is_file(), "чужая доска не создана")

        before = pinned_version(session_store.load_events(analyst))
        skipped = pin_from_sender("lawyer", analyst)
        _expect(skipped.get("pinned") is False, "юрист не закрепляет")
        _expect(pinned_version(session_store.load_events(analyst)) == before, "номер аналитика прежний")
        pinned = pin_from_sender("manager", analyst)
        _expect(pinned.get("pinned") is True and pinned.get("version") == 1, "менеджер закрепляет")

        apply_user_message(lawyer, "передай аналитику версию")
        _expect(pinned_version(session_store.load_events(analyst)) == 1, "фраза юриста не двигает pin")

        view = await prepare_memory_messages(analyst, system_text="роль", base_dir=memory)
        long_layer = next(item for item in view.layers if item["name"] == "long")
        _expect("15000 руб" in (long_layer.get("preview") or ""), "аналитик видит старый снимок")
        _expect("5000000 руб" not in (long_layer.get("preview") or ""), "живой штраф аналитику не виден")

        publish_version(manager, memory_base=memory)
        apply_user_message(manager, "передай аналитику")
        _expect(pinned_version(session_store.load_events(analyst)) == 2, "передача менеджера двигает pin")
        after = await prepare_memory_messages(analyst, system_text="роль", base_dir=memory)
        preview = next(item for item in after.layers if item["name"] == "long")["preview"]
        _expect("5000000 руб" in preview, "после передачи виден новый штраф")

        empty_dir = root / "empty-memory"
        empty = await prepare_memory_messages("empty-chat", system_text="роль", base_dir=empty_dir)
        names = {item["name"]: item for item in empty.layers}
        _expect(names["long"]["tokens"] == 0 and names["long"]["included"] is False, "пустой long 0")
        _expect(names["working"]["tokens"] == 0 and names["working"]["included"] is False, "пустая доска 0")
        bodies = [message["content"] for message in empty.messages if message.get("role") == "system"]
        _expect(not any(str(body).startswith("[LONG_TERM]") or str(body).startswith("[WORKING]") for body in bodies), "пустые куски не в запросе")

        tape_id = "tape"
        blob = "а" * 200
        for index in range(24):
            role = "user" if index % 2 == 0 else "assistant"
            session_store.append_message_event(tape_id, {"role": role, "content": f"{index}:{blob}"})
        before = session_store.load_events(tape_id)
        calls = {"n": 0}

        async def _fake(prefix, c_cap, *, window):
            calls["n"] += 1
            return "Штраф 15000 руб, клиент ООО Север", {}, "fake"

        memory_mod._summarize_prefix = _fake
        first = await prepare_memory_messages(tape_id, system_text="роль", base_dir=memory, window=4000)
        _expect("tape=summary" in first.note, "длинная лента идёт в пересказ")
        _expect(any(str(item.get("content") or "").startswith("[SUMMARY]") for item in first.messages), "пересказ между доской и хвостом")
        _expect("15000" in (first.summary_text or ""), "пересказ держит число")
        tail_roles = [item.get("role") for item in first.messages if item.get("role") != "system"]
        _expect(tail_roles and tail_roles[0] == "user", "дословный хвост с user")
        _expect(calls["n"] == 1, "пересказ вызван один раз")
        second = await prepare_memory_messages(tape_id, system_text="роль", base_dir=memory, window=4000)
        _expect(calls["n"] == 1, "тот же префикс не зовёт модель снова")
        _expect("tape=summary" in second.note, "повтор использует готовый пересказ")
        widened = await prepare_memory_messages(tape_id, system_text="роль", base_dir=memory, window=131072)
        _expect("tape=full" in widened.note and "W=131072" in widened.note, "большее окно возвращает ленту целиком")
        _expect(calls["n"] == 1, "на полном окне пересказ не вызывается")
        _expect(not any(str(item.get("content") or "").startswith("[SUMMARY]") for item in widened.messages), "старый пересказ не подмешивается")
        after_events = session_store.load_events(tape_id)
        raw_before = [event for event in before if event.get("type") == "message"]
        raw_after = [event for event in after_events if event.get("type") == "message"]
        _expect(raw_before == raw_after, "сырые реплики не переписаны")

        async def _boom(prefix, c_cap, *, window):
            raise RuntimeError("down")

        memory_mod._summarize_prefix = _boom
        session_store.append_message_event(tape_id, {"role": "user", "content": "z" * 4000})
        degraded = await prepare_memory_messages(tape_id, system_text="роль", base_dir=memory, window=4000)
        _expect("tape=tail" in degraded.note, "ошибка пересказа оставляет хвост")
        _expect(not any(str(item.get("content") or "").startswith("[SUMMARY]") for item in degraded.messages), "сбой не блокирует запрос")
        _expect(message_tokens(degraded.messages[-1]) > 0, "последняя реплика на месте")

        clear_memory_layer("long", base_dir=memory)
        _expect(active_long_map(base_dir=memory) == {}, "очистка long гасит склад")
        clear_memory_layer("working", analyst, base_dir=memory)
        board_left = json.loads((memory / "working" / "an.json").read_text(encoding="utf-8"))
        _expect(not board_left.get("active") and not board_left.get("paused"), "очистка доски")
        session_store.append_message_event("keep-role", {"role": "user", "content": "созвон в 15:00"})
        session_store.append_event("keep-role", {"type": "agent_role", "role": "manager"})
        cleared = clear_memory_layer("tape", "keep-role")
        _expect(cleared.get("ok") is True, "очистка ленты")
        left = session_store.load_events("keep-role")
        _expect(not any(event.get("type") == "message" for event in left), "реплики ленты сняты")
        _expect(any(event.get("type") == "agent_role" for event in left), "роль чата на месте")

    print("day11 checks passed")


def main() -> None:
    _tape_rules()
    asyncio.run(_run())


if __name__ == "__main__":
    main()
