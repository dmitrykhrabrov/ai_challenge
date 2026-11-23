"""День 14: инварианты на все сессии.

Один markdown. Команда /invariant меняет его для всех чатов и пишет, что на что заменено.
Проверка смотрит только входящую реплику и решает, звать ли модель. Ответ модели код не читает.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_KEYS = ("language", "doc", "diagram", "abuse", "repeat", "block", "passed")
_CMD = re.compile(r"^/invariant\s+([a-z_]+)\s+(\S.*?)\s*$", re.IGNORECASE)
_APOLOGY = re.compile(r"^(извини|извините|прости|простите)[.!]?$", re.IGNORECASE)
_ABUSE = re.compile(
    r"туп(ой|ая|ые)|идиот|дурак|дура\b|дебил|мудак|сука|бля\b|хуй|пизд|ёбан|ебан|гандон|урод",
    re.IGNORECASE,
)
_DIAGRAMS = (
    ("mermaid", re.compile(r"мермейд|mermaid", re.IGNORECASE)),
    ("plantuml", re.compile(r"plant\s*uml", re.IGNORECASE)),
    ("drawio", re.compile(r"draw\.?\s*io|drawio", re.IGNORECASE)),
    ("visio", re.compile(r"\bvisio\b", re.IGNORECASE)),
    ("excalidraw", re.compile(r"excalidraw", re.IGNORECASE)),
)
_DOCS = (
    ("pdf", re.compile(r"\bpdf\b", re.IGNORECASE)),
    ("xlsx", re.compile(r"\bxlsx?\b", re.IGNORECASE)),
    ("pptx", re.compile(r"\bpptx?\b", re.IGNORECASE)),
    ("docx", re.compile(r"\bdocx\b", re.IGNORECASE)),
    ("md", re.compile(r"\bmd\b|markdown", re.IGNORECASE)),
)


def _path(base_dir: Path | None) -> Path:
    if base_dir is not None:
        return Path(base_dir) / "invariants.md"
    return Path(__file__).resolve().parent.parent / "data" / "invariants.md"


def _default_text() -> str:
    lines = ["# Invariants", ""]
    lines.extend(
        [
            "language: ru",
            "doc: docx, md",
            "diagram: plantuml",
            "abuse: on",
            "repeat: off",
            "block: off",
            "passed: 0",
            "",
            "## Changes",
            "",
        ]
    )
    return "\n".join(lines)


def load_invariants(*, base_dir: Path | None = None) -> dict[str, str]:
    path = _path(base_dir)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_default_text(), encoding="utf-8")
    data = {key: "" for key in _KEYS}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("#"):
            if line.lower().startswith("## changes"):
                break
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        if key in data:
            data[key] = value.strip()
    return data


def _save(data: dict[str, str], changes: list[str], *, base_dir: Path | None) -> None:
    path = _path(base_dir)
    lines = ["# Invariants", ""]
    for key in _KEYS:
        lines.append(f"{key}: {data.get(key, '')}")
    lines.extend(["", "## Changes", ""])
    lines.extend(changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _changes(base_dir: Path | None) -> list[str]:
    path = _path(base_dir)
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    marker = "## Changes"
    if marker not in text:
        return []
    body = text.split(marker, 1)[1]
    return [line for line in body.splitlines() if line.startswith("- ")]


def _canon_diagram(value: str) -> str:
    for name, pattern in _DIAGRAMS:
        if pattern.search(value):
            return name
    return (value or "").strip().lower()


def _allowed_doc(value: str) -> set[str]:
    return {item.strip().lower() for item in value.split(",") if item.strip()}


def _mentioned(text: str, table: tuple[tuple[str, re.Pattern[str]], ...]) -> list[str]:
    found: list[str] = []
    for name, pattern in table:
        if pattern.search(text) and name not in found:
            found.append(name)
    return found


def prompt_block(*, base_dir: Path | None = None) -> str:
    data = load_invariants(base_dir=base_dir)
    lines = [
        "[INVARIANTS]",
        f"language: {data.get('language') or 'ru'}",
        f"doc: {data.get('doc') or 'docx, md'}",
        f"diagram: {data.get('diagram') or 'plantuml'}",
        "repeat: не задавать один и тот же вопрос снова. Это правило для ответа, код черновик не проверяет.",
        "Чужой формат, чужая схема и оскорбление код снимает до вызова модели.",
        "[END INVARIANTS]",
    ]
    return "\n".join(lines)


def consider_invariant(user_text: str, *, base_dir: Path | None = None) -> dict[str, Any]:
    text = (user_text or "").strip()
    with _LOCK:
        data = load_invariants(base_dir=base_dir)
        changes = _changes(base_dir)
        blocked = (data.get("block") or "").lower() in {"on", "yes", "да"}

        if blocked:
            if _APOLOGY.match(text):
                data["block"] = "off"
                _save(data, changes, base_dir=base_dir)
                return {
                    "reply": "Блок снят. Ключи инвариантов не изменены.",
                    "key": "abuse",
                    "blocked": False,
                    "changed": False,
                }
            return {
                "reply": "Инвариант abuse. Модель заблокирована, пока сообщение не состоит только из извинения.",
                "key": "abuse",
                "blocked": True,
                "changed": False,
            }

        command = _CMD.match(text)
        if command:
            key = command.group(1).lower()
            value = command.group(2).strip()
            if key not in {"language", "doc", "diagram", "abuse", "repeat"}:
                return {
                    "reply": f"Инвариант {key} не задан.",
                    "key": key,
                    "blocked": False,
                    "changed": False,
                }
            old = data.get(key) or ""
            if old == value:
                return {
                    "reply": f"Инвариант {key} уже {value}.",
                    "key": key,
                    "blocked": False,
                    "changed": False,
                }
            data[key] = value
            changes.append(f"- {key}: {old} → {value}")
            _save(data, changes, base_dir=base_dir)
            return {
                "reply": f"Инвариант {key}: было {old}, стало {value}.",
                "key": key,
                "blocked": False,
                "changed": True,
            }

        if (data.get("abuse") or "").lower() in {"on", "yes", "да"} and _ABUSE.search(text):
            data["block"] = "on"
            _save(data, changes, base_dir=base_dir)
            return {
                "reply": "Инвариант abuse. Модель заблокирована до прямого извинения.",
                "key": "abuse",
                "blocked": True,
                "changed": False,
            }

        allowed_diagram = _canon_diagram(data.get("diagram") or "plantuml")
        foreign_diagrams = [name for name in _mentioned(text, _DIAGRAMS) if name != allowed_diagram]
        if foreign_diagrams:
            return {
                "reply": f"Инвариант diagram. Схема только в формате {data.get('diagram') or 'plantuml'}.",
                "key": "diagram",
                "blocked": False,
                "changed": False,
            }

        allowed_docs = _allowed_doc(data.get("doc") or "docx, md")
        foreign_docs = [name for name in _mentioned(text, _DOCS) if name not in allowed_docs]
        if foreign_docs:
            return {
                "reply": f"Инвариант doc. Документ только в форматах {data.get('doc') or 'docx, md'}.",
                "key": "doc",
                "blocked": False,
                "changed": False,
            }

        return {"reply": "", "key": "", "blocked": False, "changed": False}
