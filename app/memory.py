"""День 11–15: слои памяти, замена фактов и доска задачи.

Что записать, выбирает модель через save_memory. Здесь замок роли, время
записи, замена одного значения, список решений и очистка доски при закрытии
задачи. Лента режется на ходе: окно модели — единственная константа,
остальное доли остатка или замер этого запроса.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import CONTEXT_WINDOW, MEMORY_DIR
from app.context_compress import ContextPrepareResult, _dialog_api_messages, _emit
from app.day10 import facts_for_request, message_tokens, role_suffix, session_role
from app import session_store

_LOCK = threading.Lock()
_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")

# Доли окна и остатка. Не размеры сегодняшнего промпта.
_SAFETY = 0.10
_A_OUT = 0.08
_A_TOOLS = 0.15
_LONG_SHARE = 0.15
_WORK_SHARE = 0.10
_TAIL_SHARE = 0.60
_DROP_SHARE = 0.10
_SUMMARY_GROWTH = 1.20
_BOUNDARY_LOOKBACK = 6

_SUMMARY_INSTRUCTION = (
    "Сожми фрагмент диалога. Сохрани дословно, строкой как в исходной реплике: "
    "числа, суммы, валюты, проценты, сроки, даты и время, длительности; "
    "имена собственные — люди, компании, города, адреса, объекты, названия документов и версий; "
    "номера и идентификаторы договоров, версий, задач, тикетов, страниц, писем, файлов и кодов; "
    "запреты, оговорки и условия целиком; штрафы, неустойки, потолки и авансы вместе с числами; "
    "принятые решения и статусы; открытые вопросы и обещания, которые ещё не выполнены. "
    "Сожми приветствия, служебные подтверждения, ход рассуждения, повторы "
    "и длинные тела результатов инструментов: оставь вывод и ключевые значения. "
    "Не заменяй число, имя или запрет общими словами. "
    "Не добавляй фактов, которых во фрагменте не было. "
    "Ответ — обычный текст."
)

_CARD = (
    "клиент",
    "контакт",
    "дедлайн",
    "бюджет",
    "решение",
    "город выезда",
    "код доступа",
    "запрет",
)
_TERMS = (
    "штраф",
    "потолок",
    "неустойка",
    "аванс",
    "претензия",
    "споры",
    "субподряд",
)
# Долгие факты менеджера, которых нет в карточке и условиях.
_MANAGER_LONG = (
    "статус",
    "версия",
    "история",
)
# alias, канонический ключ, вид: scalar — одно значение, list — список, task — доска.
_ALIASES: tuple[tuple[str, str, str], ...] = (
    ("принятое решение", "решение", "list"),
    ("история изменений", "история", "list"),
    ("история изменения", "история", "list"),
    ("требования", "требование", "task"),
    ("требование", "требование", "task"),
    ("решения", "решение", "list"),
    ("решение", "решение", "list"),
    ("история", "история", "list"),
    ("дедлайн", "дедлайн", "scalar"),
    ("deadline", "дедлайн", "scalar"),
    ("срок", "дедлайн", "scalar"),
    ("статус", "статус", "scalar"),
    ("status", "статус", "scalar"),
    ("версия", "версия", "scalar"),
    ("version", "версия", "scalar"),
    ("подход", "подход", "task"),
    ("открыто", "открыто", "task"),
    ("цель", "цель", "task"),
)
_LIST_KEYS = {"решение", "история"}
_TASK_DONE = re.compile(
    r"(?:"
    r"задач[ауи]\s+(?:закрыт\w*|заверш\w*|выполнен\w*)"
    r"|(?<!не )(?:закрой\w*|закрыть|заверши\w*|завершить)\s+задач\w*"
    r"|работу закончил\w*"
    r")",
    re.IGNORECASE,
)


def _root(base_dir: Path | None = None) -> Path:
    if base_dir is not None:
        root = Path(base_dir)
    else:
        root = MEMORY_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_id(session_id: str) -> str:
    sid = _SAFE.sub("_", (session_id or "default").strip() or "default")[:80]
    return sid or "default"


def _long_path(base_dir: Path | None) -> Path:
    return _root(base_dir) / "long_term.json"


def _work_path(session_id: str, base_dir: Path | None) -> Path:
    folder = _root(base_dir) / "working"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{_safe_id(session_id)}.json"


def _read_json(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return fallback
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return fallback
    return data if isinstance(data, dict) else fallback


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _written_dt(value: str | None) -> datetime:
    raw = str(value or "").strip()
    if not raw:
        return datetime.min.replace(tzinfo=timezone.utc)
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _record(
    key: str,
    value: str,
    *,
    layer: str,
    scope: str,
    source: str,
    written_at: str,
) -> dict[str, str]:
    return {
        "key": key,
        "value": value,
        "layer": layer,
        "scope": scope,
        "status": "active",
        "source_session": source,
        "written_at": written_at,
    }


def _classify(key: str) -> tuple[str, str]:
    """Канонический ключ и вид. Незнакомый ключ остаётся как есть."""
    low = key.strip().casefold()
    for alias, canon, kind in _ALIASES:
        if low == alias or low.startswith(alias + " "):
            return canon, kind
    return key.strip(), "plain"


def _is_list_key(key: str) -> bool:
    return key.strip().casefold() in _LIST_KEYS


def _consider_scalar(
    items: list[dict[str, Any]],
    key: str,
    value: str,
    stamp: str,
) -> tuple[str, dict[str, str] | None]:
    """new, same, replaced или kept. Замена ставит прежним active статус replaced."""
    actives = [
        item
        for item in items
        if isinstance(item, dict)
        and item.get("status") == "active"
        and str(item.get("key") or "") == key
    ]
    if not actives:
        return "new", None
    newest = max(actives, key=lambda item: _written_dt(str(item.get("written_at") or "")))
    if _written_dt(stamp) < _written_dt(str(newest.get("written_at") or "")):
        return "kept", {"value": str(newest.get("value") or "")}
    if str(newest.get("value") or "") == value:
        return "same", None
    change = {
        "key": key,
        "was": str(newest.get("value") or ""),
        "became": value,
        "was_at": str(newest.get("written_at") or ""),
        "became_at": stamp,
    }
    for item in actives:
        item["status"] = "replaced"
    return "replaced", change


def _key_ok(key: str, prefixes: tuple[str, ...]) -> bool:
    low = key.strip().casefold()
    return any(low.startswith(prefix) for prefix in prefixes)


def allow_write(role: str, layer: str, key: str) -> tuple[bool, str]:
    """Замок после вызова модели. Пустая роль в долгую память не пишет."""
    layer_name = (layer or "").strip().lower()
    if layer_name not in {"working", "long"}:
        return False, "layer должен быть working или long"
    if not key.strip() or not str(key):
        return False, "пустой ключ"
    role_name = (role or "").strip().lower()
    if layer_name == "working":
        return True, ""
    if role_name == "analyst" or role_name not in {"manager", "lawyer"}:
        return False, "этой роли нельзя писать в долговременную память"
    card = _key_ok(key, _CARD)
    term = _key_ok(key, _TERMS)
    if role_name == "lawyer" and term:
        return True, ""
    extra = _key_ok(key, _MANAGER_LONG)
    if role_name == "manager" and (card or term or extra):
        return True, ""
    if role_name == "lawyer" and card:
        return False, "юрист не записывает ключи карточки в долговременную память"
    return False, "этот ключ не пишется в долговременную память"


def clear_memory_layer(
    layer: str,
    session_id: str = "",
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Очистить один слой. Соседние файлы не трогает."""
    layer_name = (layer or "").strip().lower()
    if layer_name == "long":
        path = _long_path(base_dir)
        with _LOCK:
            data = _read_json(path, {"records": []})
            records = [item for item in (data.get("records") or []) if isinstance(item, dict)]
            for item in records:
                if item.get("status") == "active":
                    item["status"] = "replaced"
            data["records"] = records
            _write_json(path, data)
        return {"ok": True, "layer": "long"}
    if layer_name == "working":
        if not (session_id or "").strip():
            return {"ok": False, "error": "нет чата"}
        path = _work_path(session_id, base_dir)
        with _LOCK:
            prev = _read_json(path, {"active": [], "paused": [], "changes": []})
            changes = [item for item in (prev.get("changes") or []) if isinstance(item, dict)]
            _write_json(path, {"active": [], "paused": [], "changes": changes})
        return {"ok": True, "layer": "working"}
    if layer_name == "tape":
        if not (session_id or "").strip():
            return {"ok": False, "error": "нет чата"}
        events = session_store.load_events(session_id)
        kept = [
            event
            for event in events
            if event.get("type") not in {"message", "context_summary"}
        ]
        path = session_store.session_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in kept)
        path.write_text(body, encoding="utf-8")
        return {"ok": True, "layer": "tape", "kept": len(kept)}
    return {"ok": False, "error": "layer должен быть long, working или tape"}


def active_long_map(*, base_dir: Path | None = None) -> dict[str, str]:
    data = _read_json(_long_path(base_dir), {"records": []})
    found: dict[str, str] = {}
    lists: dict[str, list[str]] = {}
    for item in data.get("records") or []:
        if not isinstance(item, dict):
            continue
        if item.get("status") != "active" or not item.get("key"):
            continue
        key = str(item["key"])
        value = str(item.get("value") or "")
        if _is_list_key(key):
            bucket = lists.setdefault(key, [])
            if value not in bucket:
                bucket.append(value)
            continue
        found[key] = value
    for key, values in lists.items():
        found[key] = "; ".join(values)
    return found


def close_task_if_said(
    session_id: str,
    text: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Фраза закрытия очищает доску этого чата и держит её пустой до следующей реплики."""
    if not (session_id or "").strip():
        return {"task_closed": False}
    if not _TASK_DONE.search(text or ""):
        _release_hold(session_id, base_dir)
        return {"task_closed": False}
    path = _work_path(session_id, base_dir)
    with _LOCK:
        prev = _read_json(path, {"active": [], "paused": [], "changes": []})
        changes = [item for item in (prev.get("changes") or []) if isinstance(item, dict)]
        _write_json(
            path,
            {"active": [], "paused": [], "changes": changes, "hold": True},
        )
    return {"ok": True, "task_closed": True, "layer": "working"}


def _release_hold(session_id: str, base_dir: Path | None) -> None:
    path = _work_path(session_id, base_dir)
    if not path.is_file():
        return
    with _LOCK:
        board = _read_json(path, {"active": [], "paused": []})
        if not board.get("hold"):
            return
        board["hold"] = False
        _write_json(path, board)


def _load_board(session_id: str, base_dir: Path | None) -> dict[str, Any]:
    return _read_json(
        _work_path(session_id, base_dir),
        {"active": [], "paused": []},
    )


def _active_items(items: list[Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in items
        if isinstance(item, dict) and item.get("status") == "active"
    ]


def _goal_value(items: list[dict[str, Any]]) -> str:
    for item in items:
        if str(item.get("key") or "").strip().casefold() == "цель":
            return str(item.get("value") or "")
    return ""


def active_working_lines(
    session_id: str,
    base_dir: Path | None = None,
) -> list[str]:
    """Активные пункты доски задачи в формате ``ключ: значение``.

    Публичная точка чтения для чат-слоя дня 25: порядок пунктов — порядок
    доски, ``paused`` не входит. ``write_memory`` и ``_load_board`` не меняются.
    """
    board = _load_board(session_id, base_dir)
    active = _active_items(list(board.get("active") or []))
    return [f"{item.get('key')}: {item.get('value')}" for item in active]


def write_memory(
    session_id: str,
    role: str,
    layer: str,
    key: str,
    value: str,
    *,
    base_dir: Path | None = None,
    written_at: str | None = None,
) -> dict[str, Any]:
    key_text = str(key or "").strip()
    value_text = str(value or "").strip()
    if not key_text or not value_text:
        return {"ok": False, "error": "пустой ключ или значение"}
    key_text, kind = _classify(key_text)
    layer_name = (layer or "").strip().lower()
    if kind == "task":
        layer_name = "working"
    elif kind in {"scalar", "list"}:
        layer_name = "long"
    allowed, reason = allow_write(role, layer_name, key_text)
    if not allowed:
        return {"ok": False, "error": reason}
    if not (session_id or "").strip():
        return {"ok": False, "error": "нет чата для записи"}
    source = _safe_id(session_id)
    stamp = str(written_at or "").strip() or _now_stamp()
    with _LOCK:
        if layer_name == "long":
            return _write_long(
                base_dir,
                key_text,
                value_text,
                kind=kind,
                source=source,
                stamp=stamp,
            )
        return _write_working(
            session_id,
            base_dir,
            key_text,
            value_text,
            source=source,
            stamp=stamp,
        )


def _write_long(
    base_dir: Path | None,
    key_text: str,
    value_text: str,
    *,
    kind: str,
    source: str,
    stamp: str,
) -> dict[str, Any]:
    path = _long_path(base_dir)
    data = _read_json(path, {"records": [], "changes": []})
    records = [item for item in (data.get("records") or []) if isinstance(item, dict)]
    changes = [item for item in (data.get("changes") or []) if isinstance(item, dict)]
    fresh = _record(key_text, value_text, layer="long", scope="all_chats", source=source, written_at=stamp)
    if kind == "list" or _is_list_key(key_text):
        for item in records:
            if (
                item.get("status") == "active"
                and str(item.get("key") or "") == key_text
                and str(item.get("value") or "") == value_text
            ):
                return {"ok": True, "layer": "long", "key": key_text, "unchanged": True}
        records.append(fresh)
        data["records"] = records
        data["changes"] = changes
        _write_json(path, data)
        return {"ok": True, "layer": "long", "key": key_text, "appended": True}
    outcome, extra = _consider_scalar(records, key_text, value_text, stamp)
    if outcome == "kept":
        return {
            "ok": False,
            "error": "сохранено более позднее значение",
            "key": key_text,
            "value": (extra or {}).get("value") or "",
        }
    if outcome == "same":
        return {"ok": True, "layer": "long", "key": key_text, "unchanged": True}
    if outcome == "replaced" and extra:
        changes.append(extra)
    records.append(fresh)
    data["records"] = records
    data["changes"] = changes
    _write_json(path, data)
    return {"ok": True, "layer": "long", "key": key_text, "replaced": outcome == "replaced"}


def _write_working(
    session_id: str,
    base_dir: Path | None,
    key_text: str,
    value_text: str,
    *,
    source: str,
    stamp: str,
) -> dict[str, Any]:
    path = _work_path(session_id, base_dir)
    board = _load_board(session_id, base_dir)
    if board.get("hold"):
        return {"ok": False, "error": "задача закрыта, доска этого чата пустая"}
    active = [item for item in (board.get("active") or []) if isinstance(item, dict)]
    changes = [item for item in (board.get("changes") or []) if isinstance(item, dict)]
    fresh = _record(key_text, value_text, layer="working", scope=source, source=source, written_at=stamp)
    current_goal = _goal_value(_active_items(active))
    new_goal = key_text.casefold() == "цель"
    if new_goal and current_goal and current_goal != value_text:
        goal_items = [
            item
            for item in active
            if item.get("status") == "active" and str(item.get("key") or "").casefold() == "цель"
        ]
        newest_goal = max(goal_items, key=lambda item: _written_dt(str(item.get("written_at") or "")))
        if _written_dt(stamp) < _written_dt(str(newest_goal.get("written_at") or "")):
            return {
                "ok": False,
                "error": "сохранено более позднее значение",
                "key": key_text,
                "value": current_goal,
            }
        paused = [item for item in (board.get("paused") or []) if isinstance(item, dict)]
        was_at = str(newest_goal.get("written_at") or "")
        paused.append({"items": _active_items(active)})
        changes.append(
            {
                "key": "цель",
                "was": current_goal,
                "became": value_text,
                "was_at": was_at,
                "became_at": stamp,
            }
        )
        board["paused"] = paused
        board["active"] = [fresh]
        board["changes"] = changes
        _write_json(path, board)
        return {"ok": True, "layer": "working", "key": key_text, "replaced": True}
    outcome, extra = _consider_scalar(active, key_text, value_text, stamp)
    if outcome == "kept":
        return {
            "ok": False,
            "error": "сохранено более позднее значение",
            "key": key_text,
            "value": (extra or {}).get("value") or "",
        }
    if outcome == "same":
        return {"ok": True, "layer": "working", "key": key_text, "unchanged": True}
    if outcome == "replaced" and extra:
        changes.append(extra)
    active.append(fresh)
    board["active"] = active
    board["changes"] = changes
    _write_json(path, board)
    return {"ok": True, "layer": "working", "key": key_text, "replaced": outcome == "replaced"}


def _share(total: int, ratio: float) -> int:
    return int(round(max(0, total) * ratio))


def _block(lines: list[str], head: str, foot: str) -> tuple[str, int]:
    body = head + "\n" + "\n".join(lines) + "\n" + foot
    return body, message_tokens({"role": "system", "content": body})


def _fact_tokens(lines: list[str], head: str, foot: str) -> int:
    if not lines:
        return 0
    return _block(lines, head, foot)[1]


def compute_budgets(
    window: int,
    sys_tokens: int,
    tools_tokens: int,
    long_tokens: int,
    work_tokens: int,
) -> dict[str, int]:
    """Остаток на ленту. SYS и TOOLS уже измерены, слои — факт до обрезки."""
    safety = _share(window, _SAFETY)
    a_out = _share(window, _A_OUT)
    a_tools = _share(window, _A_TOOLS)
    room = window - safety - a_out - a_tools - sys_tokens - tools_tokens
    if room < 0:
        room = 0
    long_budget = min(long_tokens, _share(room, _LONG_SHARE)) if long_tokens else 0
    work_budget = min(work_tokens, _share(room, _WORK_SHARE)) if work_tokens else 0
    reserve = room - long_budget - work_budget
    if reserve < 0:
        reserve = 0
    return {
        "safety": safety,
        "a_out": a_out,
        "a_tools": a_tools,
        "room": room,
        "long_budget": long_budget,
        "work_budget": work_budget,
        "R": reserve,
    }


def _pack(lines: list[str], cap: int, head: str, foot: str) -> tuple[str | None, int]:
    """Хвост списка отбрасывается. Одна строка, которая не влезла, не режется пополам."""
    if cap <= 0 or not lines:
        return None, 0
    kept: list[str] = []
    for line in lines:
        body, tokens = _block(kept + [line], head, foot)
        if tokens <= cap:
            kept.append(line)
            continue
        if not kept:
            kept = [line]
        break
    if not kept:
        return None, 0
    body, tokens = _block(kept, head, foot)
    return body, tokens


def _pack_working(active: list[str], paused: list[str], cap: int) -> tuple[str | None, int]:
    """Активная карточка целиком. Паузы снимаются с хвоста списка."""
    if cap <= 0 or (not active and not paused):
        return None, 0
    base = list(active)
    chosen: list[str] = []
    for line in paused:
        trial = base + chosen + [line]
        _body, tokens = _block(trial, "[WORKING]", "[END WORKING]")
        if tokens <= cap:
            chosen.append(line)
            continue
        if not base and not chosen:
            chosen = [line]
        break
    lines = base + chosen
    if not lines:
        return None, 0
    return _block(lines, "[WORKING]", "[END WORKING]")


def _spans(messages: list[dict[str, Any]]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    index = 0
    total = len(messages)
    while index < total:
        message = messages[index]
        if message.get("role") == "assistant" and message.get("tool_calls"):
            end = index + 1
            while end < total and messages[end].get("role") == "tool":
                end += 1
            spans.append((index, end))
            index = end
            continue
        spans.append((index, index + 1))
        index += 1
    return spans


def select_tail_start(messages: list[dict[str, Any]], budget: int) -> int:
    """Индекс начала дословного хвоста. Цепочка tool_calls не рвётся."""
    total = len(messages)
    if total == 0:
        return 0
    budget = max(0, int(budget))
    spans = _spans(messages)

    def cost(start: int, end: int) -> int:
        return sum(message_tokens(messages[i]) for i in range(start, end))

    start_span = len(spans) - 1
    used = 0
    for span_index in range(len(spans) - 1, -1, -1):
        start, end = spans[span_index]
        span_cost = cost(start, end)
        if span_index == len(spans) - 1:
            used = span_cost
            start_span = span_index
            if span_cost > budget:
                break
            continue
        if used + span_cost > budget:
            break
        used += span_cost
        start_span = span_index
    start = spans[start_span][0]
    if messages[start].get("role") != "user":
        floor = max(0, start - _BOUNDARY_LOOKBACK)
        snap = None
        for index in range(start, floor - 1, -1):
            if messages[index].get("role") == "user":
                snap = index
                break
        if snap is not None:
            start = snap
    while start > 0 and messages[start].get("role") == "tool":
        start -= 1
    last_user = None
    for index in range(total - 1, -1, -1):
        if messages[index].get("role") == "user":
            last_user = index
            break
    if last_user is not None and start > last_user:
        start = last_user
    while start > 0 and messages[start].get("role") == "tool":
        start -= 1
    return start


def _long_lines_for(session_id: str, events: list[dict[str, Any]], *, base_dir: Path | None) -> list[str]:
    role = session_role(events)
    if role == "analyst":
        facts, _version = facts_for_request(session_id)
        return [f"{key}: {value}" for key, value in facts.items()]
    facts = active_long_map(base_dir=base_dir)
    return [f"{key}: {value}" for key, value in facts.items()]


def _working_parts(session_id: str, *, base_dir: Path | None) -> tuple[list[str], list[str]]:
    board = _load_board(session_id, base_dir)
    active = _active_items(list(board.get("active") or []))
    active_lines = [f"{item.get('key')}: {item.get('value')}" for item in active]
    paused_lines: list[str] = []
    for card in (board.get("paused") or []):
        if not isinstance(card, dict):
            continue
        items = _active_items(list(card.get("items") or []))
        label = _goal_value(items)
        if not label and items:
            label = str(items[0].get("key") or "")
        if label:
            paused_lines.append(f"Приостановлено: {label}")
    return active_lines, paused_lines


def _layer(name: str, count: int, tokens: int, included: bool, preview: str) -> dict[str, Any]:
    return {
        "name": name,
        "count": count,
        "tokens": tokens if included else 0,
        "included": included,
        "preview": preview if included else "",
    }


def _prefix_body(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for message in messages:
        content = message.get("content")
        if content is None:
            content = ""
        extra = ""
        if message.get("tool_calls"):
            extra = "\n" + json.dumps(message["tool_calls"], ensure_ascii=False)
        lines.append(f"{message.get('role') or '?'}: {content}{extra}")
    return "\n".join(lines)


def _summary_block(text: str, count: int, seq_from: int, seq_to: int) -> str:
    return (
        "[SUMMARY]\n"
        f"покрыто сообщений: {count}, seq {seq_from}–{seq_to}\n"
        f"{text.strip()}\n"
        "[END SUMMARY]"
    )


def _reuse_summary(
    saved: dict[str, Any] | None,
    *,
    prefix_tokens: int,
    c_cap: int,
    end_seq: int,
) -> bool:
    if not saved or saved.get("mode") != "memory_layers":
        return False
    if not str(saved.get("content") or "").strip():
        return False
    if saved.get("c_cap") is None or int(saved["c_cap"]) != int(c_cap):
        return False
    if int(saved.get("covers_until_seq") or -1) > end_seq:
        return False
    old_tokens = int(saved.get("prefix_tokens") or 0)
    if old_tokens <= 0:
        return int(saved.get("covers_until_seq") or -1) == end_seq
    return prefix_tokens <= old_tokens * _SUMMARY_GROWTH


async def _summarize_prefix(
    prefix: list[dict[str, Any]],
    c_cap: int,
    *,
    window: int,
) -> tuple[str | None, dict[str, int], str | None]:
    """Отдельный вызов только для ветки 3. Без system, роли, схем и слоёв памяти."""
    if c_cap < 1 or not prefix:
        return None, {}, None
    content = _SUMMARY_INSTRUCTION + "\n\n" + _prefix_body(prefix)
    prompt = {"role": "user", "content": content}
    limit = _share(window, 1 - _SAFETY - _A_OUT)
    if message_tokens(prompt) > limit:
        return None, {}, None
    from app.deepseek_client import chat_completion_messages, extract_text

    try:
        raw = await chat_completion_messages(
            [prompt],
            tools=None,
            reasoning_effort="none",
            temperature=0,
            max_tokens=max(1, int(c_cap)),
        )
    except Exception:
        return None, {}, None
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    from app.usage_debug import log_llm_usage

    log_llm_usage(usage, source="tape_summary", model=raw.get("model"))
    text = (extract_text(raw) or "").strip()
    if not text:
        return None, {}, None
    if message_tokens({"role": "system", "content": text}) > c_cap:
        return None, {}, None
    usage_i = {
        key: int(usage.get(key) or 0)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    }
    model = raw.get("model")
    return text, usage_i, model


async def prepare_memory_messages(
    session_id: str,
    *,
    system_text: str,
    base_dir: Path | None = None,
    on_progress: Any = None,
    tools: list[dict[str, Any]] | None = None,
    window: int | None = None,
) -> ContextPrepareResult:
    events = session_store.load_events(session_id)
    suffix = role_suffix(events)
    system = system_text if not suffix else f"{system_text}\n\n{suffix}"
    from app.profile import preference_count, profile_for_session, render_profile

    profile = profile_for_session(session_id, events, base_dir=base_dir)
    profile_body = render_profile(profile)
    from app.profile import profile_hint_text

    hint = profile_hint_text(events)
    if hint:
        extra = hint.strip()
        if profile_body:
            profile_body = profile_body.replace("[END PROFILE]", extra + "\n[END PROFILE]")
        else:
            profile_body = "[PROFILE]\n" + extra + "\n[END PROFILE]"
    from app.contract_flow import context_block

    contract_text = context_block(session_id, profile)
    if contract_text:
        system = f"{system}\n\n{contract_text}"
    from app.invariants import prompt_block

    invariant_text = prompt_block()
    if invariant_text:
        system = f"{system}\n\n{invariant_text}"
    profile_tokens = (
        message_tokens({"role": "system", "content": profile_body}) if profile_body else 0
    )
    sys_tokens = message_tokens({"role": "system", "content": system}) + profile_tokens
    tools_tokens = 0
    if tools:
        tools_tokens = message_tokens(
            {"role": "system", "content": json.dumps(tools, ensure_ascii=False)}
        )
    model_window = int(window or CONTEXT_WINDOW)
    dialog, seqs = _dialog_api_messages(events, after_seq=-1)

    long_lines = _long_lines_for(session_id, events, base_dir=base_dir)
    active_lines, paused_lines = _working_parts(session_id, base_dir=base_dir)
    long_fact = _fact_tokens(long_lines, "[LONG_TERM]", "[END LONG_TERM]")
    work_fact = _fact_tokens(active_lines + paused_lines, "[WORKING]", "[END WORKING]")
    budgets = compute_budgets(model_window, sys_tokens, tools_tokens, long_fact, work_fact)
    long_body, long_tokens = _pack(
        long_lines, budgets["long_budget"], "[LONG_TERM]", "[END LONG_TERM]"
    )
    work_body, work_tokens = _pack_working(active_lines, paused_lines, budgets["work_budget"])
    long_charge = 0 if not long_body else max(budgets["long_budget"], long_tokens)
    work_charge = 0 if not work_body else max(budgets["work_budget"], work_tokens)
    reserve = budgets["room"] - long_charge - work_charge
    if reserve < 0:
        reserve = 0
    tail_budget = _share(reserve, _TAIL_SHARE)
    drop_max = _share(reserve, _DROP_SHARE)
    c_cap = _share(reserve, _DROP_SHARE)

    tape_tokens = sum(message_tokens(message) for message in dialog)
    start = select_tail_start(dialog, tail_budget)
    prefix = dialog[:start]
    tail = dialog[start:]
    prefix_seqs = seqs[:start]
    kept_tokens = sum(message_tokens(message) for message in tail)
    dropped = tape_tokens - kept_tokens
    if dropped <= 0 or not prefix:
        branch = "full"
        tail = dialog
        prefix = []
        prefix_seqs = []
        start = 0
        dropped = 0
    elif dropped <= drop_max:
        branch = "tail"
    else:
        branch = "summary"

    summary_text = ""
    summary_body = ""
    covers_until = None
    compress_usage: dict[str, int] = {}
    compress_duration_ms = 0.0
    chunk_msgs = 0
    if branch == "summary" and prefix_seqs:
        end_seq = int(prefix_seqs[-1])
        prefix_tokens = sum(message_tokens(message) for message in prefix)
        saved = session_store.latest_context_summary(events)
        reused = _reuse_summary(
            saved,
            prefix_tokens=prefix_tokens,
            c_cap=c_cap,
            end_seq=end_seq,
        )
        text = ""
        model = None
        seq_from = int(prefix_seqs[0])
        if reused and saved is not None:
            text = str(saved.get("content") or "").strip()
            covers_until = int(saved.get("covers_until_seq") or end_seq)
            chunk_msgs = int(saved.get("message_count") or len(prefix))
        else:
            _emit(
                on_progress,
                "context_compress_start",
                mode="memory_layers",
                uncovered_before=len(prefix),
                chunk_msgs=len(prefix),
            )
            t0 = time.perf_counter()
            try:
                text, compress_usage, model = await _summarize_prefix(
                    prefix, c_cap, window=model_window
                )
            except Exception:
                text, compress_usage, model = None, {}, None
            compress_duration_ms = (time.perf_counter() - t0) * 1000
        text_tokens = message_tokens({"role": "system", "content": text}) if text else 0
        if text and text_tokens <= c_cap:
            if not reused:
                covers_until = end_seq
                chunk_msgs = len(prefix)
                session_store.append_context_summary(
                    session_id,
                    content=text,
                    mode="memory_layers",
                    covers_until_seq=end_seq,
                    message_count=len(prefix),
                    model=model,
                    usage=compress_usage,
                    duration_ms=compress_duration_ms,
                    prefix_tokens=prefix_tokens,
                    c_cap=c_cap,
                )
                _emit(
                    on_progress,
                    "context_compress",
                    mode="memory_layers",
                    covers_until_seq=covers_until,
                    raw_tail_count=len(tail),
                    uncovered_before=len(prefix),
                    usage=compress_usage,
                    summary_chars=len(text),
                    duration_ms=round(compress_duration_ms),
                    chunk_msgs=chunk_msgs,
                    phase="done",
                    next="llm",
                )
            summary_text = text
            summary_body = _summary_block(text, chunk_msgs, seq_from, covers_until or end_seq)
        else:
            branch = "tail"
            covers_until = None
            chunk_msgs = 0

    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    if profile_body:
        out.append({"role": "system", "content": profile_body})
    if long_body:
        out.append({"role": "system", "content": long_body})
    if work_body:
        out.append({"role": "system", "content": work_body})
    if summary_body:
        out.append({"role": "system", "content": summary_body})
    out.extend(tail)

    note = f"tape={branch}; W={model_window}; H={tape_tokens}; R={reserve}; dropped={dropped}"
    layers = [
        _layer(
            "profile",
            preference_count(profile),
            profile_tokens,
            bool(profile_body),
            profile_body,
        ),
        _layer("long", len(long_lines), long_tokens, bool(long_body), long_body or ""),
        _layer(
            "working",
            len(active_lines) + len(paused_lines),
            work_tokens,
            bool(work_body),
            work_body or "",
        ),
    ]
    if summary_body:
        layers.append(
            _layer(
                "summary",
                chunk_msgs,
                message_tokens({"role": "system", "content": summary_body}),
                True,
                summary_body,
            )
        )
    layers.append(
        _layer("tape", len(tail), sum(message_tokens(message) for message in tail), bool(tail), "")
    )
    return ContextPrepareResult(
        messages=out,
        mode="memory_layers",
        compressed=bool(summary_body),
        summary_text=summary_text or (long_body or ""),
        covers_until_seq=covers_until,
        raw_tail_count=len(tail),
        uncovered_before=len(prefix),
        compress_usage=compress_usage,
        compress_duration_ms=compress_duration_ms,
        compress_chunk_msgs=chunk_msgs,
        note=note,
        layers=layers,
    )
