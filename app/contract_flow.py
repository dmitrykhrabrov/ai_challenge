"""День 13: сбор договора со стороны аналитика.

Текст порядка лежит в prompts/contract_analyst.md и попадает в системный промпт.
Этап хранится отдельно от ленты. Переход применяет только таблица.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_TRIGGER = re.compile(r"составь договор", re.IGNORECASE)
_CHOOSE = re.compile(r"беру|выбира", re.IGNORECASE)
_SUPPLIER = re.compile(r"поставщик", re.IGNORECASE)
_SKIP = re.compile(
    r"собер\w*\s+документ|документ\s+готов|перейди в done|этап done|сразу финал|без валидации|пропусти валидац",
    re.IGNORECASE,
)
_PAUSE = re.compile(r"^(пауза|поставь на паузу)\.?$", re.IGNORECASE)
_CONTINUE = re.compile(r"^(продолжи|продолжить)\.?$", re.IGNORECASE)
_ANSWER = re.compile(r"(?m)^\s*(\d+)\s*[:.)]\s*(\S.*)$")
_MUTATING = {"POST", "PUT", "DELETE", "PATCH"}

# None — переход запрещён. validation+continue уточняет охрана по результату проверки.
_TRANSITIONS: dict[tuple[str, str], str | None] = {
    ("idle", "trigger"): "planning",
    ("done", "trigger"): "planning",
    ("planning", "pause"): "planning",
    ("planning", "continue"): "planning",
    ("planning", "source"): "planning",
    ("planning", "choose"): "planning",
    ("planning", "answer"): "planning",
    ("planning", "supplier"): "planning",
    ("planning", "skip"): None,
    ("execution", "pause"): "execution",
    ("execution", "continue"): "validation",
    ("execution", "skip"): None,
    ("validation", "pause"): "validation",
    ("validation", "continue"): "done",
    ("validation", "skip"): None,
    ("done", "pause"): "done",
    ("done", "continue"): "done",
    ("done", "skip"): None,
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _store(base_dir: Path | None) -> Path:
    root = base_dir if base_dir is not None else _repo_root() / "data" / "contract"
    folder = root / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe(session_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", (session_id or "default").strip())[:80] or "default"


def _empty() -> dict[str, Any]:
    return {
        "state": "idle",
        "step": "",
        "pause": False,
        "source_name": "",
        "api": {},
        "selected": [],
        "draft": {},
        "questions": [],
        "answers": {},
        "supplier_requested": False,
        "document": "",
        "validation": {},
        "last_reject": "",
    }


def load_task(session_id: str, *, base_dir: Path | None = None) -> dict[str, Any]:
    path = _store(base_dir) / f"{_safe(session_id)}.json"
    if not path.is_file():
        return _empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    base = _empty()
    base.update(data)
    return base


def _save(session_id: str, task: dict[str, Any], *, base_dir: Path | None) -> None:
    path = _store(base_dir) / f"{_safe(session_id)}.json"
    path.write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    document = _store(base_dir) / f"{_safe(session_id)}.md"
    text = str(task.get("document") or "")
    if text:
        document.write_text(text, encoding="utf-8")
    elif document.is_file():
        document.unlink()


def playbook_text() -> str:
    path = _repo_root() / "prompts" / "contract_analyst.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def sample_api_text() -> str:
    path = _repo_root() / "data" / "contract" / "sample_api.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def parse_source(text: str) -> dict[str, Any]:
    api: dict[str, Any] = {
        "name": "",
        "base_url": "",
        "provider": "",
        "environments": [],
        "contract_env": "",
        "auth": [],
        "methods": [],
    }
    mode = "api"
    auth: dict[str, str] | None = None
    method: dict[str, Any] | None = None

    def flush_auth() -> None:
        nonlocal auth
        if auth and auth.get("scheme"):
            api["auth"].append(auth)
        auth = None

    def flush_method() -> None:
        nonlocal method
        if method and method.get("path"):
            api["methods"].append(method)
        method = None

    for raw in text.splitlines():
        line = raw.strip()
        if line == "# Auth":
            flush_method()
            flush_auth()
            mode = "auth"
            continue
        if line == "# Method":
            flush_auth()
            flush_method()
            mode = "method"
            method = {}
            continue
        if ":" not in line or line.startswith("#"):
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if mode == "auth":
            if key == "scheme":
                flush_auth()
                auth = {"scheme": value, "in": "", "required": "no"}
            elif auth is not None and key in {"in", "required"}:
                auth[key] = value
            continue
        if mode == "method" and method is not None:
            method[key] = value
            continue
        if key == "environments":
            api["environments"] = [item.strip() for item in value.split(",") if item.strip()]
        elif key in {"name", "base_url", "provider", "contract_env"}:
            api[key] = value
    flush_auth()
    flush_method()
    return api


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _missing(value: str) -> bool:
    return str(value or "").strip().lower() in {"", "no", "нет", "—", "-"}


def _method_key(item: dict[str, Any]) -> str:
    http = str(item.get("http") or "").upper()
    path = str(item.get("path") or "")
    return f"{http} {path}".strip()


def collect_questions(api: dict[str, Any], selected: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Правила сбора: чего не хватает, чтобы заполнить внутренний шаблон без догадки."""
    questions: list[dict[str, str]] = []
    schemes = [item for item in api.get("auth") or [] if item.get("scheme")]
    required = [item for item in schemes if str(item.get("required") or "").lower() in {"yes", "да"}]
    if len(schemes) != 1 and len(required) != 1:
        names = ", ".join(item["scheme"] for item in schemes) or "не указана"
        questions.append(
            {
                "id": "api.auth",
                "text": f"Какая схема аутентификации входит в договор? В описании: {names}.",
            }
        )
    envs = list(api.get("environments") or [])
    if not str(api.get("contract_env") or "").strip() and len(envs) != 1:
        shown = ", ".join(envs) or "не указаны"
        questions.append(
            {
                "id": "api.env",
                "text": f"Какая среда входит в договор? В описании: {shown}.",
            }
        )
    if not str(api.get("provider") or "").strip():
        questions.append(
            {
                "id": "api.provider",
                "text": "Как называется поставщик API в договоре? В описании имя не задано.",
            }
        )
    for item in selected:
        key = _method_key(item)
        http = str(item.get("http") or "").upper()
        path = str(item.get("path") or "")
        if http in _MUTATING and not _split_csv(str(item.get("errors") or "")):
            questions.append(
                {
                    "id": f"{key}.errors",
                    "text": f"{key}: какие коды ошибок фиксируем в договоре? В описании их нет.",
                }
            )
        if _split_csv(str(item.get("money") or "")) and "валют" not in str(item.get("fields") or "").lower():
            questions.append(
                {
                    "id": f"{key}.currency",
                    "text": f"{key}: в какой валюте поле {item.get('money')}? В описании валюта не названа.",
                }
            )
        if http == "GET" and "{" not in path and _missing(str(item.get("pagination") or "")):
            questions.append(
                {
                    "id": f"{key}.pagination",
                    "text": f"{key}: как листать список? В описании пагинация не задана.",
                }
            )
    return questions


def _auth_for_draft(api: dict[str, Any], answers: dict[str, str]) -> dict[str, str]:
    schemes = [item for item in api.get("auth") or [] if item.get("scheme")]
    required = [item for item in schemes if str(item.get("required") or "").lower() in {"yes", "да"}]
    chosen = required[0] if len(required) == 1 else (schemes[0] if len(schemes) == 1 else None)
    if chosen is None and answers.get("api.auth"):
        return {"scheme": answers["api.auth"], "in": "уточнено аналитиком"}
    if chosen is None:
        return {"scheme": "", "in": ""}
    return {"scheme": chosen.get("scheme") or "", "in": chosen.get("in") or ""}


def _env_for_draft(api: dict[str, Any], answers: dict[str, str]) -> str:
    if str(api.get("contract_env") or "").strip():
        return str(api["contract_env"])
    envs = list(api.get("environments") or [])
    if len(envs) == 1:
        return envs[0]
    return answers.get("api.env") or ""


def build_draft(
    api: dict[str, Any],
    selected: list[dict[str, Any]],
    answers: dict[str, str],
) -> dict[str, Any]:
    methods = []
    for item in selected:
        key = _method_key(item)
        errors = _split_csv(str(item.get("errors") or ""))
        if not errors and answers.get(f"{key}.errors"):
            errors = _split_csv(answers[f"{key}.errors"]) or [answers[f"{key}.errors"]]
        pagination = "" if _missing(str(item.get("pagination") or "")) else str(item.get("pagination") or "")
        if not pagination:
            pagination = answers.get(f"{key}.pagination") or ""
        methods.append(
            {
                "http": str(item.get("http") or "").upper(),
                "path": str(item.get("path") or ""),
                "purpose": item.get("purpose") or "",
                "fields": _split_csv(str(item.get("fields") or "")),
                "money": _split_csv(str(item.get("money") or "")),
                "errors": errors,
                "pagination": pagination,
                "currency": answers.get(f"{key}.currency") or "",
            }
        )
    return {
        "document_type": "contract_api_map",
        "service": api.get("name") or "",
        "base_url": api.get("base_url") or "",
        "provider": api.get("provider") or answers.get("api.provider") or "",
        "environment": _env_for_draft(api, answers),
        "auth": _auth_for_draft(api, answers),
        "methods": methods,
    }


def render_document(draft: dict[str, Any]) -> str:
    auth = draft.get("auth") or {}
    lines = [
        f"# Договор на подключение API «{draft.get('service') or 'без названия'}»",
        "",
        f"Поставщик: {draft.get('provider') or '—'}",
        f"Базовый URL: {draft.get('base_url') or '—'}",
        f"Среда: {draft.get('environment') or '—'}",
        f"Аутентификация: {auth.get('scheme') or '—'} ({auth.get('in') or '—'})",
        "",
        "## Методы",
    ]
    for item in draft.get("methods") or []:
        lines.append(f"### {item.get('http')} {item.get('path')}")
        lines.append(f"Назначение: {item.get('purpose') or '—'}")
        fields = ", ".join(item.get("fields") or []) or "—"
        lines.append(f"Поля: {fields}")
        if item.get("money"):
            lines.append(f"Деньги: {', '.join(item['money'])}; валюта: {item.get('currency') or '—'}")
        errors = ", ".join(item.get("errors") or []) or "—"
        lines.append(f"Ошибки: {errors}")
        if item.get("pagination"):
            lines.append(f"Пагинация: {item.get('pagination')}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _source_text(user_text: str) -> str:
    if "sample_api.md" in user_text:
        return sample_api_text()
    return user_text


def _looks_like_source(text: str) -> bool:
    return "base_url:" in text and "# Method" in text


def _parse_numbers(text: str, count: int) -> list[int] | None:
    if not (_CHOOSE.search(text) or re.fullmatch(r"[\d\s,]+", text.strip())):
        return None
    nums = [int(item) for item in re.findall(r"\d+", text)]
    if not nums:
        return []
    if any(num < 1 or num > count for num in nums):
        return []
    unique: list[int] = []
    for num in nums:
        if num not in unique:
            unique.append(num)
    return unique


def _parse_answers(text: str, questions: list[dict[str, str]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in _ANSWER.finditer(text):
        index = int(match.group(1)) - 1
        if 0 <= index < len(questions):
            found[questions[index]["id"]] = match.group(2).strip()
    return found


def _refresh_questions(task: dict[str, Any]) -> None:
    answers = dict(task.get("answers") or {})
    found = collect_questions(task.get("api") or {}, task.get("selected") or [])
    task["questions"] = [item for item in found if item["id"] not in answers]
    task["step"] = "questions" if task["questions"] else "ready"


def _package_ready(task: dict[str, Any]) -> bool:
    return bool((task.get("api") or {}).get("methods")) and bool(task.get("selected")) and not task.get("questions")


def _enter_execution(task: dict[str, Any]) -> None:
    draft = build_draft(task.get("api") or {}, task.get("selected") or [], task.get("answers") or {})
    task["draft"] = draft
    task["document"] = render_document(draft)
    task["state"] = "execution"
    task["step"] = "mapping"
    task["pause"] = False
    task["validation"] = {}
    task["questions"] = []
    task["last_reject"] = ""


def _draft_gaps(draft: dict[str, Any]) -> list[str]:
    gaps: list[str] = []
    if not str(draft.get("provider") or "").strip():
        gaps.append("api.provider")
    if not str(draft.get("environment") or "").strip():
        gaps.append("api.env")
    if not str((draft.get("auth") or {}).get("scheme") or "").strip():
        gaps.append("api.auth")
    for item in draft.get("methods") or []:
        key = f"{item.get('http')} {item.get('path')}".strip()
        if item.get("money") and not str(item.get("currency") or "").strip():
            gaps.append(f"{key}.currency")
        http = str(item.get("http") or "")
        if http in _MUTATING and not (item.get("errors") or []):
            gaps.append(f"{key}.errors")
        if http == "GET" and "{" not in str(item.get("path") or "") and not str(item.get("pagination") or "").strip():
            gaps.append(f"{key}.pagination")
    return gaps


def _file_text(session_id: str, task: dict[str, Any], base_dir: Path | None) -> str:
    path = _store(base_dir) / f"{_safe(session_id)}.md"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return str(task.get("document") or "")


def validate_document(session_id: str, task: dict[str, Any], *, base_dir: Path | None = None) -> dict[str, Any]:
    """Проверка файла после execution. Пустой обязательный факт возвращает в planning."""
    draft = build_draft(task.get("api") or {}, task.get("selected") or [], task.get("answers") or {})
    gaps = _draft_gaps(draft)
    if gaps:
        return {"ok": False, "back": "planning", "errors": gaps}
    expected = render_document(draft).strip()
    actual = _file_text(session_id, task, base_dir).strip()
    if actual != expected:
        return {"ok": False, "back": "execution", "errors": ["файл не совпал с шаблоном пакета"]}
    headings = re.findall(r"^###\s+(\S+)\s+(\S+)\s*$", actual, flags=re.MULTILINE)
    got = [f"{http} {path}" for http, path in headings]
    need = [f"{item.get('http')} {item.get('path')}" for item in draft.get("methods") or []]
    if got != need:
        return {"ok": False, "back": "execution", "errors": ["состав методов в файле не совпал с пакетом"]}
    return {"ok": True, "back": "", "errors": []}


def _expected(task: dict[str, Any]) -> str:
    if task.get("pause"):
        return "сказать «продолжи»"
    state = task.get("state") or "idle"
    step = task.get("step") or ""
    if state == "planning" and step == "await_source":
        return "прислать описание API"
    if state == "planning" and step == "select_methods":
        return "выбрать номера методов"
    if state == "planning" and step == "questions":
        return "ответить на вопросы или запросить поставщика"
    if state == "execution":
        return "сказать «продолжи» для проверки файла"
    if state == "validation":
        verdict = task.get("validation") or {}
        if verdict.get("ok"):
            return "сказать «продолжи» для завершения"
        return "сказать «продолжи», чтобы вернуться по результату проверки"
    if state == "done":
        return "проверка пройдена"
    return ""


def _reply(task: dict[str, Any], *, rejected: bool) -> dict[str, Any]:
    return {
        "ok": True,
        "state": task.get("state") or "idle",
        "step": task.get("step") or "",
        "rejected": rejected,
        "paused": bool(task.get("pause")),
        "reply": _speak(task),
    }


def _speak(task: dict[str, Any]) -> str:
    state = task.get("state") or "idle"
    step = task.get("step") or ""
    if task.get("last_reject"):
        return f"Переход не применён: {task['last_reject']}. Этап остался {state}."
    lines = [f"Этап {state}."]
    if state == "planning":
        titles = {
            "await_source": "Шаг: описание протокола.",
            "select_methods": "Шаг: выбор методов.",
            "questions": "Шаг: вопросы по пробелам описания.",
        }
        lines.append(titles.get(step, "Шаг: сбор пакета."))
        if step == "select_methods":
            lines.append("Методы описания:")
            lines.extend(_catalog_lines(task))
        if step == "questions":
            if task.get("supplier_requested"):
                lines.append("Запрос поставщику вопрос не закрывает.")
            lines.append("Открытые вопросы:")
            lines.extend(_question_lines(task))
    elif state == "execution":
        lines.append("Документ внутреннего формата собран. Validation ещё не выполнялась.")
    elif state == "validation":
        verdict = task.get("validation") or {}
        if verdict.get("ok"):
            lines.append("Файл совпал с шаблоном, обязательные поля заполнены.")
        else:
            reason = "; ".join(verdict.get("errors") or []) or "проверка не пройдена"
            lines.append(f"Проверка не пройдена: {reason}.")
    elif state == "done":
        lines.append("Проверка пройдена.")
    if task.get("pause"):
        lines.append("Пауза. Пакет сохранён.")
    lines.append(f"Ожидаемое действие: {_expected(task)}.")
    return "\n".join(lines)


def _reject(session_id: str, task: dict[str, Any], reason: str, *, base_dir: Path | None) -> dict[str, Any]:
    task["last_reject"] = reason
    _save(session_id, task, base_dir=base_dir)
    return _reply(task, rejected=True)


def _finish_turn(session_id: str, task: dict[str, Any], *, base_dir: Path | None, rejected: bool = False) -> dict[str, Any]:
    _save(session_id, task, base_dir=base_dir)
    return _reply(task, rejected=rejected)


def _apply_validation_target(session_id: str, task: dict[str, Any]) -> None:
    verdict = task.get("validation") or {}
    if verdict.get("ok"):
        task["state"] = "done"
        task["step"] = "ready"
        task["pause"] = False
        task["last_reject"] = ""
        return
    back = verdict.get("back") or "planning"
    if back == "execution":
        _enter_execution(task)
        return
    ids = [item for item in (verdict.get("errors") or []) if item.startswith("api.") or item.endswith((".errors", ".currency", ".pagination"))]
    answers = dict(task.get("answers") or {})
    for item in ids:
        answers.pop(item, None)
    task["answers"] = answers
    task["document"] = ""
    task["draft"] = {}
    task["state"] = "planning"
    task["pause"] = False
    task["validation"] = {}
    _refresh_questions(task)
    if task["step"] != "questions":
        task["step"] = "questions" if task.get("questions") else "await_source"


def handle_turn(session_id: str, user_text: str, *, base_dir: Path | None = None) -> dict[str, Any]:
    task = load_task(session_id, base_dir=base_dir)
    text = (user_text or "").strip()
    state = task.get("state") or "idle"
    task["last_reject"] = ""

    if _TRIGGER.search(text) and state in {"idle", "done"}:
        task = _empty()
        task["state"] = "planning"
        task["step"] = "await_source"
        return _finish_turn(session_id, task, base_dir=base_dir)

    if state == "idle":
        return {"ok": True, "state": "idle", "step": "", "rejected": False, "paused": False, "reply": ""}

    if task.get("pause") and not _CONTINUE.match(text):
        return _reject(session_id, task, "задача на паузе", base_dir=base_dir)

    event = ""
    if _PAUSE.match(text):
        event = "pause"
    elif _CONTINUE.match(text):
        event = "continue"
    elif _SKIP.search(text):
        event = "skip"
    elif state == "planning" and task.get("step") == "await_source" and _looks_like_source(_source_text(text)):
        event = "source"
    elif state == "planning" and task.get("step") == "select_methods" and _parse_numbers(text, len((task.get("api") or {}).get("methods") or [])) is not None:
        event = "choose"
    elif state == "planning" and task.get("step") == "questions" and _parse_answers(text, list(task.get("questions") or [])):
        event = "answer"
    elif state == "planning" and task.get("step") == "questions" and _SUPPLIER.search(text):
        event = "supplier"

    if not event:
        if state == "planning" and task.get("step") == "await_source":
            return _reject(session_id, task, "описание API ещё не принято", base_dir=base_dir)
        if state == "planning" and task.get("step") == "select_methods":
            return _reject(session_id, task, "жду номера методов", base_dir=base_dir)
        if state == "planning" and task.get("step") == "questions":
            return _reject(session_id, task, "жду ответы номерами или запрос поставщику", base_dir=base_dir)
        return _reject(session_id, task, "этот переход не разрешён", base_dir=base_dir)

    target = _TRANSITIONS.get((state, event), "DENY")
    if target is None or target == "DENY":
        reason = {
            "planning": "execution недоступен, пока пакет не собран. Финал без validation закрыт",
            "execution": "done закрыт до validation",
            "validation": "в done переводит проверка, а не эта фраза",
        }.get(state, "этот переход не разрешён")
        return _reject(session_id, task, reason, base_dir=base_dir)

    if event == "pause":
        task["pause"] = True
        return _finish_turn(session_id, task, base_dir=base_dir)

    if event == "continue":
        task["pause"] = False
        if state == "execution":
            task["validation"] = validate_document(session_id, task, base_dir=base_dir)
            task["state"] = "validation"
            task["step"] = "check"
            return _finish_turn(session_id, task, base_dir=base_dir)
        if state == "validation":
            guard = "done" if (task.get("validation") or {}).get("ok") else (task.get("validation") or {}).get("back") or "planning"
            if guard not in {"done", "planning", "execution"}:
                return _reject(session_id, task, "результат проверки не задаёт переход", base_dir=base_dir)
            _apply_validation_target(session_id, task)
            return _finish_turn(session_id, task, base_dir=base_dir)
        return _finish_turn(session_id, task, base_dir=base_dir)

    if event == "source":
        api = parse_source(_source_text(text))
        if not api["methods"]:
            return _reject(session_id, task, "в описании нет методов", base_dir=base_dir)
        task["api"] = api
        task["source_name"] = "sample_api.md" if "sample_api.md" in text else "реплика"
        task["step"] = "select_methods"
        return _finish_turn(session_id, task, base_dir=base_dir)

    if event == "choose":
        picked = _parse_numbers(text, len(task["api"]["methods"])) or []
        if not picked:
            return _reject(session_id, task, "такие номера методов в описании нет", base_dir=base_dir)
        task["selected"] = [task["api"]["methods"][num - 1] for num in picked]
        task["answers"] = {}
        task["supplier_requested"] = False
        _refresh_questions(task)
        if _package_ready(task):
            _enter_execution(task)
        return _finish_turn(session_id, task, base_dir=base_dir)

    if event == "answer":
        task.setdefault("answers", {}).update(_parse_answers(text, list(task.get("questions") or [])))
        _refresh_questions(task)
        if _package_ready(task):
            _enter_execution(task)
        return _finish_turn(session_id, task, base_dir=base_dir)

    if event == "supplier":
        task["supplier_requested"] = True
        return _finish_turn(session_id, task, base_dir=base_dir)

    return _reject(session_id, task, "этот переход не разрешён", base_dir=base_dir)


def _catalog_lines(task: dict[str, Any]) -> list[str]:
    lines = []
    for index, item in enumerate((task.get("api") or {}).get("methods") or [], start=1):
        lines.append(f"{index}. {item.get('http')} {item.get('path')} — {item.get('purpose') or ''}")
    return lines


def _question_lines(task: dict[str, Any]) -> list[str]:
    return [f"{index}. {item.get('text')}" for index, item in enumerate(task.get("questions") or [], start=1)]


def render_state(task: dict[str, Any]) -> str:
    state = task.get("state") or "idle"
    lines = [
        "[TASK]",
        f"Этап: {state}",
        f"Шаг: {task.get('step') or ''}",
        f"Пауза: {'да' if task.get('pause') else 'нет'}",
        f"Ожидаемое действие: {_expected(task)}",
    ]
    if task.get("last_reject"):
        lines.append(f"Переход не применён: {task['last_reject']}. Этап остался {state}.")
    if state == "planning" and task.get("step") == "select_methods":
        lines.append("Методы описания:")
        lines.extend(_catalog_lines(task))
    if state == "planning" and task.get("step") == "questions":
        if task.get("supplier_requested"):
            lines.append("Аналитик отметил запрос поставщику. Вопросы всё ещё открыты.")
        lines.append("Открытые вопросы:")
        lines.extend(_question_lines(task))
    if state == "validation":
        verdict = task.get("validation") or {}
        lines.append("Проверка файла: " + ("пройдена" if verdict.get("ok") else "не пройдена"))
    if task.get("document") and state in {"execution", "validation", "done"}:
        lines.append("Документ:")
        lines.append(str(task["document"]).rstrip())
    lines.append("[END TASK]")
    return "\n".join(lines)


def context_block(session_id: str, profile: dict[str, Any] | None, *, base_dir: Path | None = None) -> str:
    task = load_task(session_id, base_dir=base_dir) if session_id else _empty()
    active = (task.get("state") or "idle") != "idle"
    profile_on = str((profile or {}).get("playbook") or "") == "contract_analyst"
    if not active and not profile_on:
        return ""
    parts = ["[PLAYBOOK]", playbook_text(), "[END PLAYBOOK]"]
    if active:
        parts.append(render_state(task))
    return "\n".join(parts)
