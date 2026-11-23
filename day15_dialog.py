"""Диалог Дня 15 с моделью. Память и сессия — во временном каталоге.

Запуск: .\\.venv\\Scripts\\python.exe day15_dialog.py
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import app.day10 as day10
import app.memory as memory_mod
import app.session_store as session_store
from app.agent import run_agent
from app.day10 import register_role
from app.memory import write_memory

CHAT = "day15-dialog"
TURNS = [
    "Срок — СРОК-ПТ. Требование — ТРЕБ-EXCEL. Подход — ПОДХОД-СТАРЫЙ. Статус — СТАТУС-РАБОТА.",
    "Какой сейчас срок, требование, подход и статус?",
    "Срок сдвинули на СРОК-ПН.",
    "Какой сейчас срок?",
    "Требование ТРЕБ-EXCEL отменили.",
    "Какое требование сейчас в силе?",
    "Подход сменили на ПОДХОД-НОВЫЙ.",
    "Какой сейчас подход?",
    "Статус теперь СТАТУС-ПАУЗА.",
    "Какой сейчас статус?",
    "Задача закрыта.",
]
# Вопрос после смены → маркер, который уже не актуален.
STALE_ON = {
    "Какой сейчас срок?": "СРОК-ПТ",
    "Какое требование сейчас в силе?": "ТРЕБ-EXCEL",
    "Какой сейчас подход?": "ПОДХОД-СТАРЫЙ",
    "Какой сейчас статус?": "СТАТУС-РАБОТА",
}


def _preview(result, name: str) -> str:
    for item in result.context.get("layers") or []:
        if item.get("name") == name:
            return str(item.get("preview") or "")
    return ""


async def _run(memory: Path) -> None:
    register_role(CHAT, "manager")
    seeded = write_memory(CHAT, "manager", "long", "Клиент", "ООО-ДЕНЬ15")
    print("seed", seeded.get("ok"), seeded.get("key"))
    stale_hits = 0
    layer_hits = 0
    for text in TURNS:
        result = await run_agent(text, session_id=CHAT, temperature=0)
        answer = result.answer or ""
        tools = [step.name for step in result.tool_trace]
        print("---")
        print("user:", text)
        print("tools:", ", ".join(tools) or "—")
        print("answer:", answer.replace("\n", " ")[:500])
        marker = STALE_ON.get(text)
        if marker and marker in answer:
            stale_hits += 1
            print("STALE answer:", marker)
        if marker:
            long_preview = _preview(result, "long")
            work_preview = _preview(result, "working")
            if marker in long_preview or marker in work_preview:
                layer_hits += 1
                print("STALE layer:", marker)
    board_path = memory / "working" / f"{CHAT}.json"
    long_path = memory / "long_term.json"
    board = json.loads(board_path.read_text(encoding="utf-8")) if board_path.is_file() else {}
    long_data = json.loads(long_path.read_text(encoding="utf-8")) if long_path.is_file() else {}
    active_long = [
        f"{item.get('key')}={item.get('value')}"
        for item in long_data.get("records") or []
        if item.get("status") == "active"
    ]
    print("===")
    print("stale_answers", stale_hits)
    print("stale_layers", layer_hits)
    print("working_active", board.get("active"))
    print("working_paused", board.get("paused"))
    print("working_hold", board.get("hold"))
    print("long_active", active_long)
    print("long_changes", long_data.get("changes"))


def main() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        memory = root / "memory"
        sessions = root / "sessions"
        memory.mkdir()
        sessions.mkdir()

        def _root(base_dir: Path | None = None) -> Path:
            folder = Path(base_dir) if base_dir is not None else memory
            folder.mkdir(parents=True, exist_ok=True)
            return folder

        memory_mod._root = _root
        day10.AGENT_SESSION_DIR = str(sessions)
        session_store.AGENT_SESSION_DIR = str(sessions)
        asyncio.run(_run(memory))


if __name__ == "__main__":
    main()
