"""День 12: профиль пользователя поверх слоёв памяти.

Профиль задаёт стиль, формат, тон и ограничения. В запрос его кладёт
сборка памяти. Вручную его пишет API. Из диалога код забирает короткую
явную просьбу до сборки запроса. save_profile пишет то же поле, только
если эта просьба есть в последней реплике.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from app import session_store

_LOCK = threading.Lock()
_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")
_CYR = "А-Яа-яЁё"
_MAX_UTTERANCE = 500
_MAX_ITEMS = 8
_MAX_VALUE = 200

_STYLE = {"кратко": "кратко", "коротко": "кратко", "подробно": "подробно", "обычно": "обычно"}
_FORMAT = {"с кодом": "с кодом", "без кода": "без кода", "свободно": "свободно"}
_TONE = {"формально": "формально", "неформально": "неформально", "нейтрально": "нейтрально"}
_FIELDS = {
    "style": "style",
    "стиль": "style",
    "format": "format",
    "формат": "format",
    "tone": "tone",
    "тон": "tone",
    "constraint": "constraint",
    "ограничение": "constraint",
    "note": "note",
    "заметка": "note",
}

# Пороги длины — те же, что в тексте блока профиля.
_SHORT_MAX = 4
_LONG_MIN = 8

_RULES = {
    "style": {
        "кратко": f"не больше {_SHORT_MAX} предложений.",
        "подробно": f"не меньше {_LONG_MIN} предложений обычного текста, код в этот счёт не входит.",
        "обычно": "длину выбери сам.",
    },
    "format": {
        "с кодом": "один блок кода в тройных обратных кавычках.",
        "без кода": "без тройных кавычек, без обратных кавычек и без фрагмента кода.",
        "свободно": "код приводи, только если без него ответ неясен.",
    },
    "tone": {
        "формально": "хотя бы раз напиши «вы» или «вам» и не пиши «ты».",
        "неформально": "хотя бы раз напиши «ты» или «тебе» и не пиши «вы».",
        "нейтрально": "не переходи на «ты».",
    },
}

_STYLE_SHORT = re.compile(
    r"(?:отвечай|пиши(?:те)?|давай|хочу|нужно|надо|излагай).{0,40}?(?:кратко|коротко|покороче)"
    r"|покороче|короткими фразами|без воды",
    re.IGNORECASE,
)
_STYLE_LONG = re.compile(
    r"(?:отвечай|пиши(?:те)?|давай|хочу|нужно|надо|излагай).{0,40}?подробн"
    r"|развёрнут|развернут|поподробнее",
    re.IGNORECASE,
)
_FORMAT_NO = re.compile(
    r"без кода|не пиши(?:те)? код|код не нужен|без примеров кода|код не привод",
    re.IGNORECASE,
)
_FORMAT_YES = re.compile(
    r"с примером кода|с примерами кода|приводи(?:те)? код|покажи(?:те)? код|"
    r"пиши(?:те)? код|нужен код|(?<![а-яё])с кодом(?![а-яё])",
    re.IGNORECASE,
)
_TONE_INF = re.compile(
    rf"(?<![{_CYR}])неформально(?![{_CYR}])|(?<![{_CYR}])на ты(?![{_CYR}])",
    re.IGNORECASE,
)
_TONE_FORM = re.compile(
    rf"(?<![{_CYR}])формально(?![{_CYR}])|(?<![{_CYR}])на вы(?![{_CYR}])",
    re.IGNORECASE,
)
_NOTE = re.compile(r"(?:запомни|учитывай)[:\s]+(.{3,160})", re.IGNORECASE)
_TY = re.compile(
    rf"(?<![{_CYR}])(?:ты|тебе|тебя|тобой|твой|твоя|твоё|твои|твоего|твоей|твоим|твою)(?![{_CYR}])",
    re.IGNORECASE,
)
_VY = re.compile(
    rf"(?<![{_CYR}])(?:вы|вам|вас|ваш|ваша|ваше|ваши|вашего|вашей|вашим|вашу)(?![{_CYR}])",
    re.IGNORECASE,
)
_INDENT_CODE = re.compile(
    r"(?m)^(?: {4}|\t)(?:def |class |import |from |for |if |return |with |while |try )"
)

CONTRAST_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "id": "short-formal",
        "title": "Кратко и формально",
        "style": "кратко",
        "format": "без кода",
        "tone": "формально",
        "constraints": ["без вступления и без заключения"],
    },
    {
        "id": "long-informal",
        "title": "Подробно и неформально",
        "style": "подробно",
        "format": "с кодом",
        "tone": "неформально",
        "constraints": ["сначала суть, потом шаги"],
    },
    {
        "id": "mid-plain",
        "title": "Нейтрально и без кода",
        "style": "обычно",
        "format": "без кода",
        "tone": "нейтрально",
        "constraints": ["можно коротким списком"],
    },
)


def _root(base_dir: Path | None) -> Path:
    if base_dir is not None:
        root = Path(base_dir)
    else:
        root = Path(__file__).resolve().parent.parent / "data" / "memory"
    folder = root / "profiles"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_id(profile_id: str) -> str:
    sid = _SAFE.sub("_", (profile_id or "").strip())[:80]
    return sid


def _path(profile_id: str, base_dir: Path | None) -> Path:
    return _root(base_dir) / f"{_safe_id(profile_id)}.json"


def _read(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _empty(profile_id: str, title: str = "") -> dict[str, Any]:
    return {
        "id": profile_id,
        "title": title or profile_id,
        "style": "обычно",
        "format": "свободно",
        "tone": "нейтрально",
        "constraints": [],
        "notes": [],
        "history": [],
    }


def _canon(table: dict[str, str], value: str) -> str:
    return table.get(str(value or "").strip().casefold(), "")


def normalize_field(field: str) -> str:
    return _FIELDS.get(str(field or "").strip().casefold(), "")


def normalize_value(field: str, value: str) -> str:
    text = " ".join(str(value or "").split())
    if field == "style":
        return _canon(_STYLE, text)
    if field == "format":
        return _canon(_FORMAT, text)
    if field == "tone":
        return _canon(_TONE, text)
    if field in {"constraint", "note"}:
        cleaned = text.strip(" .")
        if len(cleaned) < 3 or len(cleaned) > _MAX_VALUE:
            return ""
        return cleaned
    return ""


def load_profile(profile_id: str, *, base_dir: Path | None = None) -> dict[str, Any] | None:
    sid = _safe_id(profile_id)
    if not sid:
        return None
    data = _read(_path(sid, base_dir))
    if not data:
        return None
    data["id"] = sid
    data.setdefault("constraints", [])
    data.setdefault("notes", [])
    data.setdefault("history", [])
    return data


def bound_profile_id(events: list[dict[str, Any]]) -> str:
    found = ""
    for event in events:
        if event.get("type") == "profile_bind":
            found = str(event.get("profile_id") or "").strip()
    return _safe_id(found)


def bind_profile(
    session_id: str,
    profile_id: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    sid = _safe_id(profile_id)
    if not sid or load_profile(sid, base_dir=base_dir) is None:
        return {"ok": False, "error": "нет профиля"}
    events = session_store.load_events(session_id)
    if bound_profile_id(events) == sid:
        return {"ok": True, "profile_id": sid}
    session_store.append_event(session_id, {"type": "profile_bind", "profile_id": sid})
    return {"ok": True, "profile_id": sid}


def unbind_profile(session_id: str) -> dict[str, Any]:
    events = session_store.load_events(session_id)
    if not bound_profile_id(events):
        return {"ok": True, "profile_id": ""}
    session_store.append_event(session_id, {"type": "profile_bind", "profile_id": ""})
    return {"ok": True, "profile_id": ""}


def profile_for_session(
    session_id: str,
    events: list[dict[str, Any]] | None = None,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any] | None:
    loaded = events if events is not None else session_store.load_events(session_id)
    pid = bound_profile_id(loaded)
    if not pid:
        return None
    return load_profile(pid, base_dir=base_dir)


def _remember(doc: dict[str, Any], field: str, value: str, *, origin: str, source: str, session_id: str) -> None:
    history = [item for item in (doc.get("history") or []) if isinstance(item, dict)]
    history.append(
        {
            "field": field,
            "value": value,
            "origin": origin,
            "source": source,
            "source_session": session_id,
        }
    )
    doc["history"] = history[-40:]


def _append_unique(items: list[Any], value: str) -> tuple[list[str], bool]:
    kept = [str(item) for item in items if str(item).strip()]
    if any(item.casefold() == value.casefold() for item in kept):
        return kept, False
    if len(kept) >= _MAX_ITEMS:
        kept = kept[1:]
    kept.append(value)
    return kept, True


def update_profile_field(
    profile_id: str,
    field: str,
    value: str,
    *,
    origin: str,
    source: str,
    session_id: str = "",
    base_dir: Path | None = None,
) -> dict[str, Any]:
    name = normalize_field(field)
    if not name:
        return {"ok": False, "error": "неизвестное поле"}
    canonical = normalize_value(name, value)
    if not canonical:
        return {"ok": False, "error": "пустое или неизвестное значение"}
    sid = _safe_id(profile_id)
    if not sid:
        return {"ok": False, "error": "нет профиля"}
    with _LOCK:
        doc = load_profile(sid, base_dir=base_dir)
        if doc is None:
            return {"ok": False, "error": "нет профиля"}
        changed = False
        if name in {"style", "format", "tone"}:
            if str(doc.get(name) or "") != canonical:
                doc[name] = canonical
                changed = True
        elif name == "constraint":
            constraints, changed = _append_unique(list(doc.get("constraints") or []), canonical)
            doc["constraints"] = constraints
        else:
            notes, changed = _append_unique(list(doc.get("notes") or []), canonical)
            doc["notes"] = notes
        if changed:
            _remember(doc, name, canonical, origin=origin, source=source, session_id=session_id)
            _write(_path(sid, base_dir), doc)
    return {"ok": True, "profile_id": sid, "field": name, "value": canonical, "changed": changed}


def upsert_profile(
    profile_id: str,
    *,
    title: str = "",
    style: str = "обычно",
    format: str = "свободно",
    tone: str = "нейтрально",
    constraints: list[str] | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    sid = _safe_id(profile_id)
    if not sid:
        return {"ok": False, "error": "пустой id"}
    style_v = normalize_value("style", style)
    format_v = normalize_value("format", format)
    tone_v = normalize_value("tone", tone)
    if not style_v or not format_v or not tone_v:
        return {"ok": False, "error": "неизвестное значение стиля, формата или тона"}
    clean_constraints: list[str] = []
    for item in constraints or []:
        text = normalize_value("constraint", str(item))
        if text and text.casefold() not in {c.casefold() for c in clean_constraints}:
            clean_constraints.append(text)
        if len(clean_constraints) >= _MAX_ITEMS:
            break
    with _LOCK:
        doc = load_profile(sid, base_dir=base_dir) or _empty(sid, title)
        doc["id"] = sid
        if title.strip():
            doc["title"] = title.strip()
        for field_name, field_value in (
            ("style", style_v),
            ("format", format_v),
            ("tone", tone_v),
        ):
            if str(doc.get(field_name) or "") != field_value:
                doc[field_name] = field_value
                _remember(doc, field_name, field_value, origin="manual", source="api", session_id="")
        doc["constraints"] = clean_constraints
        _write(_path(sid, base_dir), doc)
    stored = load_profile(sid, base_dir=base_dir) or doc
    return {"ok": True, "profile": public_profile(stored)}


def write_fresh_profile(spec: dict[str, Any], *, base_dir: Path | None = None) -> dict[str, Any]:
    """Полная замена файла. Для стартовых профилей проверки."""
    sid = _safe_id(str(spec.get("id") or ""))
    if not sid:
        return {"ok": False, "error": "пустой id"}
    doc = _empty(sid, str(spec.get("title") or sid))
    doc["style"] = normalize_value("style", str(spec.get("style") or "")) or "обычно"
    doc["format"] = normalize_value("format", str(spec.get("format") or "")) or "свободно"
    doc["tone"] = normalize_value("tone", str(spec.get("tone") or "")) or "нейтрально"
    constraints: list[str] = []
    for item in spec.get("constraints") or []:
        text = normalize_value("constraint", str(item))
        if text:
            constraints, _changed = _append_unique(constraints, text)
    doc["constraints"] = constraints
    with _LOCK:
        _write(_path(sid, base_dir), doc)
    return {"ok": True, "profile_id": sid}


def seed_contrast_profiles(*, base_dir: Path | None = None, overwrite: bool = False) -> list[str]:
    written: list[str] = []
    for spec in CONTRAST_PROFILES:
        sid = str(spec["id"])
        if not overwrite and load_profile(sid, base_dir=base_dir) is not None:
            continue
        write_fresh_profile(spec, base_dir=base_dir)
        written.append(sid)
    return written


def list_profiles(*, base_dir: Path | None = None) -> list[dict[str, Any]]:
    seed_contrast_profiles(base_dir=base_dir, overwrite=False)
    found: list[dict[str, Any]] = []
    for path in sorted(_root(base_dir).glob("*.json")):
        data = _read(path)
        if not data:
            continue
        data.setdefault("id", path.stem)
        found.append(public_profile(data))
    return found


def public_profile(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc.get("id") or ""),
        "title": str(doc.get("title") or doc.get("id") or ""),
        "style": str(doc.get("style") or "обычно"),
        "format": str(doc.get("format") or "свободно"),
        "tone": str(doc.get("tone") or "нейтрально"),
        "constraints": [str(item) for item in (doc.get("constraints") or [])],
        "notes": [str(item) for item in (doc.get("notes") or [])],
    }


def render_profile(doc: dict[str, Any] | None) -> str:
    if not doc:
        return ""
    view = public_profile(doc)
    lines = [
        "[PROFILE]",
        "Профиль задаёт, как отвечать. Он важнее общей фразы про краткий итог.",
        "Смысл роли и факты памяти он не отменяет.",
        f"Название: {view['title']}",
        f"Стиль: {view['style']} — {_RULES['style'].get(view['style'], '')}",
        f"Формат: {view['format']} — {_RULES['format'].get(view['format'], '')}",
        f"Тон: {view['tone']} — {_RULES['tone'].get(view['tone'], '')}",
    ]
    if view["constraints"]:
        lines.append("Ограничения:")
        lines.extend(f"- {item}" for item in view["constraints"])
    if view["notes"]:
        lines.append("Из диалога:")
        lines.extend(f"- {item}" for item in view["notes"])
    lines.append(
        "Если последняя реплика прямо меняет стиль, формат, тон или ограничение — "
        "вызови save_profile до ответа. Одно поле за вызов. На обычный вопрос save_profile не вызывать."
    )
    lines.append("[END PROFILE]")
    return "\n".join(lines)


def preference_count(doc: dict[str, Any] | None) -> int:
    if not doc:
        return 0
    view = public_profile(doc)
    return 3 + len(view["constraints"]) + len(view["notes"])


def extract_preferences(text: str) -> list[dict[str, str]]:
    """Короткая явная просьба. Длинный текст и обычный вопрос ничего не меняют."""
    raw = " ".join(str(text or "").split())
    if not raw or len(raw) > _MAX_UTTERANCE:
        return []
    found: list[dict[str, str]] = []
    short = bool(_STYLE_SHORT.search(raw))
    long = bool(_STYLE_LONG.search(raw))
    if short and not long:
        found.append({"field": "style", "value": "кратко"})
    elif long and not short:
        found.append({"field": "style", "value": "подробно"})
    without = bool(_FORMAT_NO.search(raw))
    with_code = bool(_FORMAT_YES.search(raw))
    if without and not with_code:
        found.append({"field": "format", "value": "без кода"})
    elif with_code and not without:
        found.append({"field": "format", "value": "с кодом"})
    informal = bool(_TONE_INF.search(raw))
    formal = bool(_TONE_FORM.search(raw))
    if informal and not formal:
        found.append({"field": "tone", "value": "неформально"})
    elif formal and not informal:
        found.append({"field": "tone", "value": "формально"})
    note = _NOTE.search(raw)
    if note:
        value = normalize_value("note", note.group(1))
        if value:
            found.append({"field": "note", "value": value})
    return found


def phrase_supports(user_text: str, field: str, value: str) -> bool:
    name = normalize_field(field)
    canonical = normalize_value(name, value) if name else ""
    if not name or not canonical:
        return False
    return any(item["field"] == name and item["value"] == canonical for item in extract_preferences(user_text))


def _dialog_profile_id(session_id: str) -> str:
    return _safe_id(f"dialog-{session_store._safe_session_id(session_id)}") or "dialog-default"


_AXES = ("style", "format", "tone")
_AXIS_TITLE = {"style": "стиль", "format": "формат", "tone": "тон"}
_CHOICES = {
    "заменить профиль": "replace",
    "заменить": "replace",
    "только для этого вопроса": "once",
    "только этот вопрос": "once",
    "придерживаться профиля": "keep",
    "придерживаться": "keep",
}


def classify_choice(text: str) -> str:
    raw = " ".join(str(text or "").split()).casefold().strip(" .!")
    return _CHOICES.get(raw, "")


def _last_user_seq(events: list[dict[str, Any]]) -> int | None:
    seq = None
    for event in events:
        if event.get("type") == "message" and event.get("role") == "user":
            seq = event.get("seq")
    return seq


def _latest_pending(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    found: dict[str, Any] | None = None
    for event in events:
        if event.get("type") == "profile_pending":
            found = event
    if not found or not found.get("active"):
        return None
    return found


def profile_hint_for_turn(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    last_user = _last_user_seq(events)
    hint = None
    for event in events:
        if event.get("type") == "profile_hint" and event.get("user_seq") == last_user:
            hint = event
    return hint


def profile_hint_text(events: list[dict[str, Any]]) -> str:
    hint = profile_hint_for_turn(events)
    return str((hint or {}).get("text") or "")


def _apply_found(
    profile_id: str,
    found: list[dict[str, str]],
    *,
    source: str,
    session_id: str,
    base_dir: Path | None,
) -> list[dict[str, str]]:
    updated: list[dict[str, str]] = []
    for item in found:
        saved = update_profile_field(
            profile_id,
            item["field"],
            item["value"],
            origin="dialog",
            source=source,
            session_id=session_id,
            base_dir=base_dir,
        )
        if saved.get("ok") and saved.get("changed"):
            updated.append({"field": item["field"], "value": item["value"]})
    return updated


def _ensure_dialog_profile(session_id: str, *, base_dir: Path | None) -> str:
    pid = _dialog_profile_id(session_id)
    if load_profile(pid, base_dir=base_dir) is None:
        write_fresh_profile({"id": pid, "title": "Из диалога"}, base_dir=base_dir)
    bind_profile(session_id, pid, base_dir=base_dir)
    return pid


def _conflicts(doc: dict[str, Any], found: list[dict[str, str]]) -> list[dict[str, str]]:
    clashes: list[dict[str, str]] = []
    for item in found:
        if item["field"] not in _AXES:
            continue
        if str(doc.get(item["field"]) or "") != item["value"]:
            clashes.append(item)
    return clashes


def _ask_text(doc: dict[str, Any], clashes: list[dict[str, str]]) -> str:
    lines = ["В реплике другие предпочтения, чем в профиле."]
    for item in clashes:
        title = _AXIS_TITLE[item["field"]]
        lines.append(f"{title}: в профиле {doc.get(item['field'])}, в реплике {item['value']}.")
    lines.append("Как поступить?")
    lines.append("Заменить профиль.")
    lines.append("Только этот вопрос.")
    lines.append("Придерживаться профиля.")
    return "\n".join(lines)


def _hint_text(choice: str, question: str, changes: list[dict[str, str]]) -> str:
    if choice == "once":
        lines = [
            "На этот ответ поля из реплики важнее профиля.",
            "Файл профиля не меняется. Следующий вопрос снова по профилю.",
        ]
        for item in changes:
            rule = _RULES.get(item["field"], {}).get(item["value"], "")
            if rule:
                lines.append(f"{_AXIS_TITLE[item['field']]}: {item['value']}. {rule}")
        lines.append("Отложенный вопрос:")
        lines.append(question)
        return "\n".join(lines)
    if choice == "replace":
        return (
            "Пользователь заменил профиль. "
            "Ответь на отложенный вопрос уже по новому профилю.\n" + question
        )
    return (
        "Пользователь оставил профиль. Противоречивую реплику не применяй. "
        "Ответь на отложенный вопрос по профилю.\n" + question
    )


def _close_pending(session_id: str) -> None:
    session_store.append_event(session_id, {"type": "profile_pending", "active": False, "changes": []})


def _open_hint(
    session_id: str,
    events: list[dict[str, Any]],
    choice: str,
    question: str,
    changes: list[dict[str, str]],
) -> None:
    session_store.append_event(
        session_id,
        {
            "type": "profile_hint",
            "choice": choice,
            "user_seq": _last_user_seq(events),
            "question": question,
            "changes": changes,
            "text": _hint_text(choice, question, changes),
        },
    )


def consider_profile_turn(
    session_id: str,
    user_text: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Реплика против профиля не пишет файл, пока пользователь не выбрал вариант."""
    events = session_store.load_events(session_id)
    pid = bound_profile_id(events)
    pending = _latest_pending(events)
    if pending:
        choice = classify_choice(user_text)
        if not choice:
            doc = load_profile(str(pending.get("profile_id") or pid), base_dir=base_dir) or {}
            clashes = _conflicts(doc, list(pending.get("changes") or []))
            return {
                "ok": True,
                "action": "ask",
                "profile_id": pid,
                "updated": [],
                "reply": _ask_text(doc, clashes),
            }
        changes = [item for item in (pending.get("changes") or []) if isinstance(item, dict)]
        question = str(pending.get("question") or "")
        target = str(pending.get("profile_id") or pid)
        _close_pending(session_id)
        if choice == "replace":
            updated = _apply_found(
                target,
                changes,
                source="choice",
                session_id=session_id,
                base_dir=base_dir,
            )
            events = session_store.load_events(session_id)
            _open_hint(session_id, events, "replace", question, changes)
            return {
                "ok": True,
                "action": "replace",
                "profile_id": target,
                "updated": updated,
                "reply": "",
            }
        events = session_store.load_events(session_id)
        _open_hint(session_id, events, choice, question, changes)
        return {
            "ok": True,
            "action": choice,
            "profile_id": target,
            "updated": [],
            "reply": "",
        }

    found = extract_preferences(user_text)
    if not found:
        return {"ok": True, "action": "none", "profile_id": pid, "updated": [], "reply": ""}
    if not pid:
        pid = _ensure_dialog_profile(session_id, base_dir=base_dir)
        updated = _apply_found(pid, found, source="extract", session_id=session_id, base_dir=base_dir)
        return {"ok": True, "action": "fill", "profile_id": pid, "updated": updated, "reply": ""}
    doc = load_profile(pid, base_dir=base_dir) or {}
    clashes = _conflicts(doc, found)
    if not clashes:
        updated = _apply_found(pid, found, source="extract", session_id=session_id, base_dir=base_dir)
        return {"ok": True, "action": "none", "profile_id": pid, "updated": updated, "reply": ""}
    session_store.append_event(
        session_id,
        {
            "type": "profile_pending",
            "active": True,
            "profile_id": pid,
            "changes": found,
            "question": user_text,
        },
    )
    return {
        "ok": True,
        "action": "ask",
        "profile_id": pid,
        "updated": [],
        "reply": _ask_text(doc, clashes),
    }


def apply_dialog_preferences(
    session_id: str,
    user_text: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    return consider_profile_turn(session_id, user_text, base_dir=base_dir)


def save_anketa(
    session_id: str,
    *,
    style: str = "",
    format: str = "",
    tone: str = "",
    skip: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    if skip:
        style_value, format_value, tone_value = "обычно", "свободно", "нейтрально"
        title = "По умолчанию"
    else:
        style_value = normalize_value("style", style)
        format_value = normalize_value("format", format)
        tone_value = normalize_value("tone", tone)
        if not style_value or not format_value or not tone_value:
            return {"ok": False, "error": "нужны стиль, формат и тон"}
        title = "Анкета чата"
    pid = _dialog_profile_id(session_id)
    written = write_fresh_profile(
        {
            "id": pid,
            "title": title,
            "style": style_value,
            "format": format_value,
            "tone": tone_value,
            "constraints": [],
        },
        base_dir=base_dir,
    )
    if not written.get("ok"):
        return written
    bind_profile(session_id, pid, base_dir=base_dir)
    doc = load_profile(pid, base_dir=base_dir)
    view = public_profile(doc or {})
    view["ok"] = True
    view["profile_id"] = pid
    view["preview"] = render_profile(doc)
    return view


def latest_user_text(session_id: str) -> str:
    text = ""
    for event in session_store.load_events(session_id):
        if event.get("type") == "message" and event.get("role") == "user":
            text = str(event.get("content") or "")
    return text


def save_profile_from_tool(
    field: str,
    value: str,
    session_id: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    name = normalize_field(field)
    canonical = normalize_value(name, value) if name else ""
    if not name or not canonical:
        return {"ok": False, "error": "неизвестное поле"}
    events = session_store.load_events(session_id)
    user_text = latest_user_text(session_id)
    pending = _latest_pending(events)
    hint = profile_hint_for_turn(events)
    allowed_by_choice = False
    if pending:
        if classify_choice(user_text) != "replace":
            return {"ok": False, "error": "сначала выбор по профилю"}
        allowed_by_choice = any(
            item.get("field") == name and item.get("value") == canonical
            for item in (pending.get("changes") or [])
            if isinstance(item, dict)
        )
        if not allowed_by_choice:
            return {"ok": False, "error": "этого поля нет в спорной реплике"}
    elif hint and hint.get("choice") == "replace":
        allowed_by_choice = any(
            item.get("field") == name and item.get("value") == canonical
            for item in (hint.get("changes") or [])
            if isinstance(item, dict)
        )
    if not allowed_by_choice and not phrase_supports(user_text, name, canonical):
        return {"ok": False, "error": "в реплике нет такой просьбы"}
    pid = bound_profile_id(events)
    if not pid:
        pid = _ensure_dialog_profile(session_id, base_dir=base_dir)
    doc = load_profile(pid, base_dir=base_dir) or {}
    if (
        not allowed_by_choice
        and name in _AXES
        and str(doc.get(name) or "") not in {"", canonical}
        and str(doc.get(name) or "") != canonical
    ):
        return {"ok": False, "error": "реплика спорит с профилем, запись после выбора"}
    saved = update_profile_field(
        pid,
        name,
        canonical,
        origin="dialog",
        source="tool",
        session_id=session_id,
        base_dir=base_dir,
    )
    return saved


def _strip_code(text: str) -> str:
    plain = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    return re.sub(r"`[^`]+`", " ", plain)


def sentence_count(text: str) -> int:
    plain = _strip_code(text or "")
    total = 0
    for line in plain.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip()
        if not re.search(rf"[{_CYR}A-Za-z0-9]", cleaned):
            continue
        bits = [
            bit
            for bit in re.split(r"[.!?…]+", cleaned)
            if re.search(rf"[{_CYR}A-Za-z0-9]", bit)
        ]
        total += max(1, len(bits))
    return total


def has_fenced_code(text: str) -> bool:
    return "```" in (text or "")


def has_any_code(text: str) -> bool:
    raw = text or ""
    return "```" in raw or "`" in raw or bool(_INDENT_CODE.search(raw))


def score_answer(profile: dict[str, Any], answer: str) -> dict[str, Any]:
    """Жёсткие оси профиля. обычно и свободно длину и код не проверяют."""
    view = public_profile(profile)
    plain = _strip_code(answer or "")
    axes: dict[str, bool] = {}
    if view["style"] == "кратко":
        axes["style"] = 1 <= sentence_count(answer) <= _SHORT_MAX
    elif view["style"] == "подробно":
        axes["style"] = sentence_count(answer) >= _LONG_MIN
    if view["format"] == "с кодом":
        axes["format"] = has_fenced_code(answer)
    elif view["format"] == "без кода":
        axes["format"] = not has_any_code(answer)
    if view["tone"] == "формально":
        axes["tone"] = bool(_VY.search(plain)) and not _TY.search(plain)
    elif view["tone"] == "неформально":
        axes["tone"] = bool(_TY.search(plain)) and not _VY.search(plain)
    elif view["tone"] == "нейтрально":
        axes["tone"] = not bool(_TY.search(plain))
    return {
        "held": all(axes.values()) if axes else True,
        "axes": axes,
        "sentences": sentence_count(answer),
    }
