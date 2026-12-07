"""День 25: мини-чат с RAG, восстановлением вопроса и памятью задачи.

Один ход: снимок истории до записи текущей реплики → разбор явных строк
памяти → запись/конфликт цели → восстановление самостоятельного вопроса →
``ask_rag`` → ответ и источники → событие истории.

``ask_rag`` остаётся stateless: историю, доску и обёртку ``llm_call`` держит
этот модуль. Модуль также даёт CLI ``python -m app.day25_chat``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from app import session_store
from app.agent_flow.prompts import (
    CHAT_ANSWER_RULES,
    CHAT_HISTORY_RULES,
    CHAT_RESTORE_RULES,
    CHAT_RESTORE_SYSTEM,
    RAG_SYSTEM,
)
from app.day10 import message_tokens
from app.day23_lexical import term_tokens
from app.day23_rewrite import identifier_tokens
from app.deepseek_client import chat_completion_messages, extract_text
from app.memory import active_working_lines, write_memory
from app.rag import ask_rag

RESTORE_PROMPT_VERSION = "day25-restore/1"
RESTORE_TEMPERATURE = 0.0
RESTORE_MAX_CHARS = 400
HISTORY_MESSAGES = 8
HISTORY_TOKEN_LIMIT = 2000
DIALOG_MESSAGES = 6
DIALOG_CHAR_LIMIT = 1200

LlmFn = Callable[..., Awaitable[dict[str, Any]]]
SearchFn = Callable[..., Awaitable[dict[str, Any]]]

# Маркеры явной записи памяти задачи. Регистр не важен; разделитель — «:» или «—».
MEMORY_LINE_RE = re.compile(
    r"^\s*(?P<marker>цель|задача|ограничение|требование|подход|уточнено|"
    r"уже\s+уточнили|открыто|вопрос)\s*[:—–-]\s*(?P<value>.+?)\s*$",
    re.IGNORECASE,
)
MEMORY_KEYS = {
    "цель": "цель",
    "задача": "цель",
    "ограничение": "требование",
    "требование": "требование",
    "подход": "подход",
    "уточнено": "подход",
    "уже уточнили": "подход",
    "открыто": "открыто",
    "вопрос": "открыто",
}

TASK_QUESTION_RE = re.compile(
    r"(?:что\s+мы\s+(?:вообще\s+)?делаем"
    r"|какая\s+(?:у\s+нас\s+)?цель\s*(?:\?|$|в\s+(?:этом|нашем)\s+диалоге|задачи)"
    r"|что\s+уже\s+уточн"
    r"|какие\s+(?:у\s+нас\s+)?ограничени[яй]\s*"
    r"(?:\?|$|в\s+(?:этом|нашем)\s+диалоге|задачи)"
    r"|о\s+чём\s+(?:этот\s+)?диалог"
    r"|что\s+за\s+задача)",
    re.IGNORECASE,
)

INCOMPLETE_MARKER_RE = re.compile(
    r"(?<!\w)(?:это|этого|этому|этом|этим|его|ему|её|ее|ей|они|их|них|ними|ним"
    r"|она|оно|он|такой|такая|такие|такое|так|там|туда|оттуда|отсюда|здесь"
    r"|него|неё|нее|нему|ней|нём|нем)(?!\w)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
ELLIPSIS_RE = re.compile(r"(?:…|\.{3})")
WORD_RE = re.compile(r"\w+", re.UNICODE)

AFFIRM_RE = re.compile(r"(?<!\w)(?:да|подтверждаю|замени|заменить)(?!\w)", re.IGNORECASE)
DENY_RE = re.compile(r"(?<!\w)(?:нет|отмена|оставь|оставить)(?!\w)", re.IGNORECASE)
VERSION_THIS_RE = re.compile(r"на\s+какой\s+версии", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Сессия и снимок истории
# ---------------------------------------------------------------------------


def normalize_session_id(session_id: str | None) -> str:
    """Нормализовать id; пустой — создать новый (как ``new_session_id``)."""
    value = (session_id or "").strip()
    if not value:
        value = session_store.new_session_id()
    return session_store._safe_session_id(value)


def ensure_session(session_id: str | None, *, base_dir: Path | None = None) -> str:
    """Обеспечить сессию с system ``RAG_SYSTEM`` и вернуть её id."""
    sid = normalize_session_id(session_id)
    session_store.ensure_session_start(sid, system=RAG_SYSTEM, base_dir=base_dir)
    return sid


def snapshot_history(
    session_id: str,
    *,
    base_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """События и messages до записи текущего user-события."""
    events = session_store.load_events(session_id, base_dir=base_dir)
    return events, session_store.to_messages(events)


def previous_sources(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Источники последнего ответа ассистента — якорь антецедента."""
    for event in reversed(events):
        if event.get("type") != "message" or event.get("role") != "assistant":
            continue
        sources = event.get("sources")
        if isinstance(sources, list) and sources:
            return [dict(item) for item in sources if isinstance(item, dict)]
        return []
    return []


def summary_text(events: list[dict[str, Any]]) -> str:
    saved = session_store.latest_context_summary(events)
    return str((saved or {}).get("content") or "").strip()


def dialog_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Только user/assistant, последние 8 сообщений в пределах 2000 токенов."""
    items = [
        item
        for item in messages
        if item.get("role") in {"user", "assistant"}
    ]
    tail = items[-HISTORY_MESSAGES:]
    chosen: list[dict[str, Any]] = []
    total = 0
    for message in reversed(tail):
        cost = message_tokens(message)
        if chosen and total + cost > HISTORY_TOKEN_LIMIT:
            break
        chosen.append(message)
        total += cost
    return list(reversed(chosen))


def _flat(value: Any, limit: int | None = None) -> str:
    text = " ".join(str(value or "").split())
    if limit is not None and len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


# ---------------------------------------------------------------------------
# Память задачи: чтение, разбор строк, конфликт цели
# ---------------------------------------------------------------------------


def working_lines(session_id: str, *, base_dir: Path | None = None) -> list[str]:
    return active_working_lines(session_id, base_dir=base_dir)


def build_working_block(lines: list[str]) -> str:
    if not lines:
        return ""
    return "[WORKING]\n" + "\n".join(lines) + "\n[END WORKING]"


def build_dialog_block(messages: list[dict[str, Any]]) -> str:
    items = dialog_messages(messages)[-DIALOG_MESSAGES:]
    lines: list[str] = []
    for message in items:
        role = str(message.get("role") or "")
        content = _flat(message.get("content"), DIALOG_CHAR_LIMIT)
        if not content:
            continue
        lines.append(f"{role}: {content}")
    if not lines:
        return ""
    return "[DIALOG]\n" + "\n".join(lines) + "\n[END DIALOG]"


def build_llm_context(
    history_messages: list[dict[str, Any]],
    lines: list[str],
) -> str:
    """Второе system-сообщение: правила ответа, истории, ``[WORKING]``/``[DIALOG]``.

    ``CHAT_ANSWER_RULES`` входит всегда: второй system отправляется даже на
    первом ходе без истории и доски. ``CHAT_HISTORY_RULES`` и блоки — только
    когда им есть что обрамлять.
    """
    parts = [CHAT_ANSWER_RULES]
    blocks = [build_working_block(lines), build_dialog_block(history_messages)]
    blocks = [block for block in blocks if block]
    if blocks:
        parts.append(CHAT_HISTORY_RULES)
        parts.extend(blocks)
    return "\n\n".join(parts)


CLEAN_CITATION_RE = re.compile(r"\[(\d+)\]")
CLEAN_QUOTE_OPENERS = {"«": "»", "“": "”", '"': '"'}


def _quote_end(text: str, start: int) -> int:
    """Конец сбалансированной кавычки, начавшейся в ``start``."""
    opener = text[start]
    closer = CLEAN_QUOTE_OPENERS[opener]
    depth = 1
    index = start + 1
    while index < len(text):
        char = text[index]
        if opener == closer:
            if char == closer:
                depth -= 1
                if depth == 0:
                    return index + 1
        else:
            if char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    return index + 1
        index += 1
    return len(text)


def clean_uncited_quotes(text: str) -> str:
    """Убрать кавычки, которые день 24 не должен видеть как цитаты.

    Цитатой остаётся только сбалансированный фрагмент сразу после ``[n]``:
    он копируется целиком, включая вложенные ``"..."`` внутри ``«...»``.
    Вне таких фрагментов снимаются кавычки XML-значений (``="..."``),
    обратные кавычки и короткие ``«...»``/``"..."``. ``app/rag.py`` не меняется.
    """
    value = str(text or "")
    out: list[str] = []
    index = 0
    total = len(value)
    while index < total:
        marker = CLEAN_CITATION_RE.match(value, index)
        if marker:
            cursor = marker.end()
            while cursor < total and value[cursor].isspace():
                cursor += 1
            if cursor < total and value[cursor] in CLEAN_QUOTE_OPENERS:
                end = _quote_end(value, cursor)
                out.append(value[index:end])
                index = end
                continue
            out.append(marker.group(0))
            index = marker.end()
            continue
        char = value[index]
        if char in CLEAN_QUOTE_OPENERS:
            end = _quote_end(value, index)
            closer = CLEAN_QUOTE_OPENERS[char]
            inner_end = end - 1 if end > index and value[end - 1] == closer else end
            out.append(clean_uncited_quotes(value[index + 1 : inner_end]))
            index = end
            continue
        if char == "`":
            end = value.find("`", index + 1)
            if end >= 0:
                out.append(clean_uncited_quotes(value[index + 1 : end]))
                index = end + 1
                continue
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def clean_completion(completion: dict[str, Any]) -> dict[str, Any]:
    """Применить очистку к content ответа, не трогая usage/model."""
    if not isinstance(completion, dict):
        return completion
    choices = completion.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return completion
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return completion
    content = message.get("content")
    if not isinstance(content, str):
        return completion
    cleaned = clean_uncited_quotes(content)
    if cleaned == content:
        return completion
    new_completion = dict(completion)
    new_choices = list(choices)
    new_message = dict(message)
    new_message["content"] = cleaned
    new_choice = dict(choices[0])
    new_choice["message"] = new_message
    new_choices[0] = new_choice
    new_completion["choices"] = new_choices
    return new_completion


def make_wrapped_llm(
    history_messages: list[dict[str, Any]],
    lines: list[str],
    llm_call: LlmFn | None = None,
) -> LlmFn:
    """Обёртка ``ask_rag``: ``[WORKING]``/``[DIALOG]`` и чистка нецитатных кавычек."""
    base = llm_call or chat_completion_messages
    block = build_llm_context(history_messages, lines)

    async def wrapped(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        prepared = list(messages)
        prepared.insert(1, {"role": "system", "content": block})
        return clean_completion(await base(prepared, **kwargs))

    return wrapped


def parse_memory_lines(text: str) -> tuple[dict[str, str], str]:
    """Явные строки памяти: словарь (последняя побеждает) и остаток вопроса."""
    writes: dict[str, str] = {}
    rest: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        match = MEMORY_LINE_RE.match(line)
        if not match:
            rest.append(raw_line)
            continue
        marker = " ".join(match.group("marker").split()).casefold()
        key = MEMORY_KEYS.get(marker)
        value = match.group("value").strip()
        if key is None or not value:
            rest.append(raw_line)
            continue
        writes[key] = value
    return writes, "\n".join(rest).strip()


def is_task_question(text: str) -> bool:
    return bool(TASK_QUESTION_RE.search(str(text or "")))


def current_goal(lines: list[str]) -> str:
    for line in lines:
        key, _, value = line.partition(":")
        if key.strip().casefold() == "цель":
            return value.strip()
    return ""


def memory_answer(lines: list[str]) -> str:
    if not lines:
        return "В этом диалоге цель и ограничения ещё не записаны."
    labels = {
        "цель": "цель",
        "требование": "требование",
        "подход": "уже уточнено",
        "открыто": "открыто",
    }
    parts: list[str] = []
    for line in lines:
        key, _, value = line.partition(":")
        parts.append(f"{labels.get(key.strip().casefold(), key.strip())} — {value.strip()}")
    return "В этом диалоге: " + "; ".join(parts) + "."


def memory_written_answer(writes: dict[str, str]) -> str:
    labels = {
        "цель": "цель",
        "требование": "требование",
        "подход": "уточнено",
        "открыто": "открыто",
    }
    parts = [f"{labels.get(key, key)} — {value}" for key, value in writes.items()]
    return "Записал: " + "; ".join(parts) + "."


def pending_goal(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    for event in reversed(events):
        if event.get("type") != "chat_pending_goal":
            continue
        status = str(event.get("status") or "")
        if status == "pending":
            return event
        if status in {"confirmed", "rejected", "cancelled"}:
            return None
    return None


def _settle_goal(
    session_id: str,
    event: dict[str, Any],
    status: str,
    *,
    base_dir: Path | None,
) -> None:
    session_store.append_event(
        session_id,
        {
            "type": "chat_pending_goal",
            "value": str(event.get("value") or ""),
            "status": status,
        },
        base_dir=base_dir,
    )


def apply_memory_writes(
    session_id: str,
    writes: dict[str, str],
    *,
    base_dir: Path | None,
) -> dict[str, str]:
    """Записать разобранные строки в ``working``; вернуть записанное."""
    written: dict[str, str] = {}
    for key, value in writes.items():
        result = write_memory(
            session_id,
            role="",
            layer="working",
            key=key,
            value=value,
            base_dir=base_dir,
        )
        if result.get("ok"):
            written[key] = value
    return written


def goal_conflicts(
    session_id: str,
    writes: dict[str, str],
    *,
    base_dir: Path | None,
) -> tuple[bool, str, str]:
    """(конфликт, текущая цель, новая цель)."""
    new_goal = str(writes.get("цель") or "").strip()
    if not new_goal:
        return False, "", ""
    current = current_goal(working_lines(session_id, base_dir=base_dir))
    return bool(current and current != new_goal), current, new_goal


# ---------------------------------------------------------------------------
# Предохранитель и восстановление вопроса
# ---------------------------------------------------------------------------


def _norm(token: str) -> str:
    return str(token or "").casefold().rstrip(".")


def narrow_identifiers(text: str) -> list[str]:
    """Узкий набор предохранителя: имена с внутренней заглавной/``_``/``.`` и URL."""
    found = identifier_tokens(text or "")
    for url in URL_RE.findall(text or ""):
        if url not in found:
            found.append(url)
    return found


def wide_identifiers(text: str) -> list[str]:
    """Широкий набор валидации: имена, PascalCase, акронимы и версии с точками.

    Обычные строчные английские слова сюда не входят: иначе русский вопрос с
    одним английским словом («method») отвергался бы как выдуманное имя.
    """
    found = identifier_tokens(text or "")
    for token in term_tokens(text or ""):
        if len(token) < 3:
            continue
        if token[0].isupper() and any(char.isalpha() for char in token):
            if token not in found:
                found.append(token)
    return found


def chunk_vocabulary() -> frozenset[str]:
    """Словарь токенов чанков structural; при отсутствии индекса — пустой."""
    try:
        from app.day23_rewrite import chunk_vocabulary as load

        return load("structural")
    except Exception:  # noqa: BLE001 - индекс может отсутствовать в окружении
        return frozenset()


def _known_texts(
    history_messages: list[dict[str, Any]],
    lines: list[str],
) -> list[str]:
    texts = [
        str(item.get("content") or "")
        for item in history_messages
        if item.get("role") in {"user", "assistant"}
    ]
    texts.extend(lines)
    return texts


def unknown_identifiers(
    text: str,
    history_messages: list[dict[str, Any]],
    lines: list[str],
    vocabulary: frozenset[str] | set[str],
) -> list[str]:
    """Явные идентификаторы текущей реплики, которых нет в истории/доске/словаре."""
    known = {_norm(token) for token in vocabulary}
    known_text = "\n".join(_known_texts(history_messages, lines)).casefold()
    for item in _known_texts(history_messages, lines):
        known.update(_norm(token) for token in wide_identifiers(item))
    unknown: list[str] = []
    for token in narrow_identifiers(text):
        key = _norm(token)
        if token.startswith(("http://", "https://")):
            if token.casefold() in known_text:
                continue
            unknown.append(token)
            continue
        if key and key not in known:
            unknown.append(token)
    return unknown


def known_identifiers(
    history_messages: list[dict[str, Any]],
    lines: list[str],
    vocabulary: frozenset[str] | set[str],
) -> set[str]:
    known = {_norm(token) for token in vocabulary}
    for item in _known_texts(history_messages, lines):
        known.update(_norm(token) for token in wide_identifiers(item))
    return known


def restore_user_content(
    raw_question: str,
    history_messages: list[dict[str, Any]],
    lines: list[str],
    *,
    anchor_sources: list[dict[str, Any]] | None = None,
    summary: str | None = None,
) -> str:
    history = dialog_messages(history_messages)
    history_text = "\n".join(
        f"{index}. {item.get('role')}: {_flat(item.get('content'), DIALOG_CHAR_LIMIT)}"
        for index, item in enumerate(history, start=1)
        if item.get("content")
    ) or "(пусто)"
    board_text = "\n".join(lines) if lines else "(пусто)"
    source_text = "\n".join(
        f"[{item.get('n')}] {item.get('source')} / {item.get('section')} / {item.get('chunk_id')}"
        for item in (anchor_sources or [])
    ) or "(пусто)"
    summary_part = f"[SUMMARY]\n{summary}\n\n" if summary else ""
    return (
        f"[ДОСКА]\n{board_text}\n\n"
        f"[ИСТОЧНИКИ ПРОШЛОГО ХОДА]\n{source_text}\n\n"
        f"{summary_part}"
        f"[ИСТОРИЯ]\n{history_text}\n\n"
        f"[ТЕКУЩАЯ РЕПЛИКА]\n{raw_question}"
    )


def parse_restore_json(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Разобрать JSON восстановителя; допускается код-фенс вокруг объекта."""
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None, "json"
    try:
        data = json.loads(raw[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None, "json"
    if not isinstance(data, dict):
        return None, "json"
    question = data.get("question")
    if not isinstance(question, str):
        return None, "question"
    raw_ambiguous = data.get("ambiguous")
    if isinstance(raw_ambiguous, str):
        ambiguous = raw_ambiguous.strip().casefold() in {"true", "1", "yes", "да"}
    else:
        ambiguous = bool(raw_ambiguous)
    candidates = data.get("candidates")
    if candidates is None:
        candidates = []
    if not isinstance(candidates, list):
        return None, "candidates"
    used_turns = data.get("used_turns")
    if used_turns is None:
        used_turns = []
    if not isinstance(used_turns, list):
        return None, "used_turns"
    return {
        "question": question.strip(),
        "ambiguous": ambiguous,
        "used_turns": used_turns,
        "candidates": [str(item).strip() for item in candidates if str(item).strip()][:2],
    }, None


CANDIDATE_STOPWORDS = frozenset(
    {
        "какой", "какая", "какие", "каком", "каких", "какую", "какой-то",
        "что", "кто", "где", "когда", "почему", "зачем", "как", "чем",
        "или", "для", "при", "под", "над", "без", "через", "после", "перед",
        "между", "также", "ещё", "еще", "чём",
        "это", "этот", "эта", "эти", "его", "ее", "её", "их", "они",
        "она", "оно", "он", "ему", "ей", "них", "ним", "него", "неё", "нее",
        "такой", "такая", "такие", "так", "там", "здесь",
        "версия", "версии", "версию", "версией", "версиях",
        "работает", "работают", "работать", "работа",
        "можно", "нужно", "нужна", "нужен", "нужны",
        "минимальная", "минимальный", "минимальное",
        "является", "быть", "есть", "объявлено", "объявлен", "объявлена",
        "flowable", "bpmn", "java", "xml",
        "документация", "документации", "документацию",
        "элемент", "элемента", "элементе", "элементы", "элементов",
        "процесс", "процесса", "процессе", "процессы", "процессов",
        "экземпляр", "экземпляра", "экземпляре", "экземпляры",
        "класс", "класса", "классе", "классы",
        "файл", "файла", "файле", "файлы",
        "поле", "поля", "полем", "полей",
        "метод", "метода", "методе", "методы", "методов",
        "атрибут", "атрибута", "атрибуте", "атрибуты", "атрибутов",
    }
)


def _candidate_stems(text: str) -> set[str]:
    """Стем-подобные токены кандидата: первые 5 символов, без служебных слов."""
    stems: set[str] = set()
    for token in WORD_RE.findall(str(text or "").casefold()):
        if len(token) < 3 or token in CANDIDATE_STOPWORDS:
            continue
        stems.add(token[:5])
    return stems


def _support_text(
    dialog: list[dict[str, Any]],
    anchor_sources: list[dict[str, Any]] | None,
) -> str:
    """Опора кандидата: ближайшая предыдущая пара и источники прошлого хода."""
    parts: list[str] = []
    last_user = None
    for index, message in enumerate(dialog, start=1):
        if message.get("role") == "user":
            last_user = index
    if last_user is not None:
        parts.append(str(dialog[last_user - 1].get("content") or ""))
        if last_user < len(dialog):
            parts.append(str(dialog[last_user].get("content") or ""))
    for item in anchor_sources or []:
        parts.extend(
            [
                str(item.get("source") or ""),
                str(item.get("section") or ""),
                str(item.get("chunk_id") or ""),
            ]
        )
    return "\n".join(parts)


def prefer_previous_jdk_question(
    raw_question: str,
    question: str,
    history_messages: list[dict[str, Any]],
) -> str:
    """Для «а на какой версии это работает?» предмет — JDK прошлой реплики.

    Это узкий предохранитель против формулировки «на какой версии Flowable
    работает JDK 17?»: если предыдущая реплика пользователя про JDK, берём её
    вопрос как восстановленный. Новых фактов нет — только история.
    """
    if not VERSION_THIS_RE.search(str(raw_question or "")):
        return question
    dialog = dialog_messages(history_messages)
    previous_user = ""
    for message in reversed(dialog):
        if message.get("role") == "user":
            previous_user = str(message.get("content") or "")
            break
    if "jdk" not in previous_user.casefold():
        return question
    return previous_user.strip() or question


def filter_restore_candidates(
    restored: dict[str, Any],
    history_messages: list[dict[str, Any]],
    anchor_sources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Отбросить кандидатов без истории/источников; доска кандидатом не является.

    Кандидат должен опираться на ближайшую предыдущую пару реплик или на
    ``sources`` прошлого хода; кандидат без ``used_turns`` отбрасывается.
    Доска задачи в опору не входит. Если после фильтра остался один кандидат,
    ``ambiguous`` снимается, а при исходной неоднозначности его текст становится
    восстановленным вопросом.
    """
    raw_ambiguous = bool(restored.get("ambiguous"))
    raw_candidates = [str(item).strip() for item in restored.get("candidates") or [] if str(item).strip()]
    dialog = dialog_messages(history_messages)
    used_turns = restored.get("used_turns") or []
    valid_used = [
        value
        for value in used_turns
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= len(dialog)
    ]
    if not valid_used:
        return {**restored, "candidates": [], "ambiguous": False}
    support_stems = _candidate_stems(_support_text(dialog, anchor_sources))
    kept = [candidate for candidate in raw_candidates if _candidate_stems(candidate) & support_stems]
    ambiguous = len(kept) >= 2
    question = str(restored.get("question") or "")
    if raw_ambiguous and len(kept) == 1:
        question = kept[0]
    return {
        **restored,
        "question": question,
        "candidates": kept[:2],
        "ambiguous": ambiguous,
    }


def validate_restored(
    restored: dict[str, Any],
    raw_question: str,
    history_messages: list[dict[str, Any]],
    lines: list[str],
    vocabulary: frozenset[str] | set[str],
) -> tuple[bool, str | None]:
    """Валидация: длина, непустота, used_turns, отсутствие выдуманных имён."""
    question = str(restored.get("question") or "").strip()
    if not question:
        return False, "empty"
    if len(question) > RESTORE_MAX_CHARS:
        return False, "too_long"
    dialog = dialog_messages(history_messages)
    for value in restored.get("used_turns") or []:
        if not isinstance(value, int) or isinstance(value, bool):
            return False, "used_turns"
        if value < 1 or value > len(dialog):
            return False, "used_turns"
    if restored.get("ambiguous") and len(restored.get("candidates") or []) < 2:
        return False, "candidates"
    allowed = known_identifiers(history_messages, lines, vocabulary)
    allowed.update(_norm(token) for token in wide_identifiers(raw_question))
    for token in wide_identifiers(question):
        if _norm(token) not in allowed:
            return False, "invented_identifier"
    return True, None


def is_incomplete(text: str) -> bool:
    """Маркер неполноты: местоимение/«а …?»/короткий вопрос/эллипсис."""
    value = str(text or "").strip()
    if not value:
        return True
    if ELLIPSIS_RE.search(value):
        return True
    if INCOMPLETE_MARKER_RE.search(value):
        return True
    if value.endswith("?") and len(WORD_RE.findall(value)) <= 5:
        return True
    if value.casefold().startswith("а ") and value.endswith("?"):
        return True
    return False


async def restore_question(
    raw_question: str,
    history_messages: list[dict[str, Any]],
    lines: list[str],
    *,
    llm_call: LlmFn | None = None,
    vocabulary: frozenset[str] | set[str] | None = None,
    anchor_sources: list[dict[str, Any]] | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Один вызов восстановителя; повторов нет."""
    llm = llm_call or chat_completion_messages
    messages = [
        {
            "role": "system",
            "content": f"{CHAT_RESTORE_SYSTEM}\n\n{CHAT_RESTORE_RULES}",
        },
        {
            "role": "user",
            "content": restore_user_content(
                raw_question,
                history_messages,
                lines,
                anchor_sources=anchor_sources,
                summary=summary,
            ),
        },
    ]
    started = time.perf_counter()
    try:
        raw = await llm(
            messages,
            temperature=RESTORE_TEMPERATURE,
            response_format="json_object",
        )
        content = extract_text(raw)
    except Exception as exc:  # noqa: BLE001 - сеть/ключ/ответ LLM
        return {
            "status": "unavailable",
            "question": raw_question,
            "ambiguous": False,
            "used_turns": [],
            "candidates": [],
            "model": None,
            "usage": None,
            "prompt_version": RESTORE_PROMPT_VERSION,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "error": type(exc).__name__,
        }
    latency_ms = round((time.perf_counter() - started) * 1000)
    usage = raw.get("usage") if isinstance(raw, dict) else None
    parsed, error = parse_restore_json(content)
    model = raw.get("model") if isinstance(raw, dict) else None
    if parsed is None:
        return {
            "status": "invalid",
            "question": raw_question,
            "ambiguous": False,
            "used_turns": [],
            "candidates": [],
            "model": model,
            "usage": usage if isinstance(usage, dict) else None,
            "prompt_version": RESTORE_PROMPT_VERSION,
            "latency_ms": latency_ms,
            "error": error,
        }
    vocab = chunk_vocabulary() if vocabulary is None else vocabulary
    parsed = filter_restore_candidates(parsed, history_messages, anchor_sources)
    if not parsed.get("ambiguous"):
        parsed["question"] = prefer_previous_jdk_question(
            raw_question, str(parsed.get("question") or ""), history_messages
        )
    valid, reason = validate_restored(parsed, raw_question, history_messages, lines, vocab)
    if not valid:
        return {
            "status": "invalid",
            "question": raw_question,
            "ambiguous": False,
            "used_turns": [],
            "candidates": [],
            "model": model,
            "usage": usage if isinstance(usage, dict) else None,
            "prompt_version": RESTORE_PROMPT_VERSION,
            "latency_ms": latency_ms,
            "error": reason,
        }
    return {
        "status": "ok",
        "question": parsed["question"],
        "ambiguous": bool(parsed["ambiguous"]),
        "used_turns": [int(item) for item in parsed["used_turns"]],
        "candidates": parsed["candidates"],
        "model": model,
        "usage": usage if isinstance(usage, dict) else None,
        "prompt_version": RESTORE_PROMPT_VERSION,
        "latency_ms": latency_ms,
        "error": None,
    }


async def restore_turn(
    raw_question: str,
    history_messages: list[dict[str, Any]],
    lines: list[str],
    *,
    llm_call: LlmFn | None = None,
    vocabulary: frozenset[str] | set[str] | None = None,
    anchor_sources: list[dict[str, Any]] | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Предохранитель → восстановление → поведение при сбое (5.2–5.3)."""
    dialog = dialog_messages(history_messages)
    has_previous_user = any(item.get("role") == "user" for item in dialog)
    if not has_previous_user:
        return {
            "status": "skipped_first",
            "kind": "raw",
            "question": raw_question,
            "ambiguous": False,
            "used_turns": [],
            "candidates": [],
            "latency_ms": 0,
            "prompt_version": RESTORE_PROMPT_VERSION,
        }
    vocab = chunk_vocabulary() if vocabulary is None else vocabulary
    unknown = unknown_identifiers(raw_question, history_messages, lines, vocab)
    if unknown:
        return {
            "status": "skipped_new_identifier",
            "kind": "raw",
            "question": raw_question,
            "ambiguous": False,
            "used_turns": [],
            "candidates": [],
            "latency_ms": 0,
            "prompt_version": RESTORE_PROMPT_VERSION,
            "unknown_identifiers": unknown,
        }
    result = await restore_question(
        raw_question,
        history_messages,
        lines,
        llm_call=llm_call,
        vocabulary=vocab,
        anchor_sources=anchor_sources,
        summary=summary,
    )
    if result.get("status") == "ok":
        result["kind"] = "restored"
        return result
    if is_incomplete(raw_question):
        result["kind"] = "clarification"
        return result
    result["kind"] = "raw"
    result["question"] = raw_question
    return result


# ---------------------------------------------------------------------------
# Ход чата
# ---------------------------------------------------------------------------


def _turn_number(events: list[dict[str, Any]]) -> int:
    assistant = sum(
        1
        for event in events
        if event.get("type") == "message" and event.get("role") == "assistant"
    )
    return assistant + 1


def _sources_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(item) for item in (result.get("sources") or [])]


def _turn_response(
    session_id: str,
    turn: int,
    turn_kind: str,
    answer: str,
    decision: str,
    *,
    sources: list[dict[str, Any]] | None = None,
    quotes: list[dict[str, Any]] | None = None,
    restored_question: str = "",
    ambiguous: bool = False,
    candidates: list[str] | None = None,
    used_turns: list[int] | None = None,
    retrieval: dict[str, Any] | None = None,
    refusal_reason: str | None = None,
    latency_ms: int = 0,
    usage: dict[str, Any] | None = None,
    restoration_status: str = "skipped_first",
    model: str | None = None,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "turn": turn,
        "turn_kind": turn_kind,
        "answer": answer,
        "decision": decision,
        "sources": sources or [],
        "quotes": quotes or [],
        "restored_question": restored_question,
        "ambiguous": bool(ambiguous),
        "candidates": candidates or [],
        "used_turns": used_turns or [],
        "retrieval": retrieval,
        "refusal_reason": refusal_reason,
        "latency_ms": int(latency_ms),
        "usage": usage,
        "restoration_status": restoration_status,
        "model": model,
    }


def _append_assistant(
    session_id: str,
    result: dict[str, Any],
    *,
    base_dir: Path | None,
) -> None:
    session_store.append_event(
        session_id,
        {
            "type": "message",
            "role": "assistant",
            "content": result["answer"],
            "sources": result["sources"],
            "decision": result["decision"],
            "restored_question": result["restored_question"],
            "ambiguous": bool(result["ambiguous"]),
            "turn_kind": result["turn_kind"],
            "candidates": list(result["candidates"]),
            "refusal_reason": result["refusal_reason"],
        },
        base_dir=base_dir,
    )


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _candidates(restoration: dict[str, Any]) -> list[str]:
    if not restoration.get("ambiguous"):
        return []
    return list(restoration.get("candidates") or [])


async def run_turn(
    session_id: str | None,
    prompt: str,
    *,
    llm_call: LlmFn | None = None,
    search_fn: SearchFn | None = None,
    base_dir: Path | None = None,
    vocabulary: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Один ход чата. Возвращает ответ, источники и метаданные хода."""
    started = time.perf_counter()
    text = str(prompt or "").strip()
    if not text:
        raise ValueError("пустой prompt")
    sid = ensure_session(session_id, base_dir=base_dir)
    history_events, history_messages = snapshot_history(sid, base_dir=base_dir)
    turn = _turn_number(history_events)

    writes, remainder = parse_memory_lines(text)
    question = remainder.strip()
    memory_only = bool(writes) and not question
    task_question = is_task_question(question or text)

    session_store.append_message_event(
        sid,
        {"role": "user", "content": text},
        base_dir=base_dir,
    )

    # 5. Следующий ход после «Заменить цель …?».
    pending = pending_goal(history_events)
    if pending is not None:
        if AFFIRM_RE.search(text):
            goal = str(pending.get("value") or "")
            result = write_memory(
                sid,
                role="",
                layer="working",
                key="цель",
                value=goal,
                base_dir=base_dir,
            )
            _settle_goal(sid, pending, "confirmed", base_dir=base_dir)
            answer = "Цель обновлена." if result.get("ok") else "Цель не обновлена."
            response = _turn_response(
                sid,
                turn,
                "memory",
                answer,
                "not_found",
                restored_question=text,
                refusal_reason="goal_updated",
                latency_ms=_elapsed_ms(started),
                restoration_status="skipped_first",
            )
            _append_assistant(sid, response, base_dir=base_dir)
            return response
        if DENY_RE.search(text):
            _settle_goal(sid, pending, "rejected", base_dir=base_dir)
            response = _turn_response(
                sid,
                turn,
                "memory",
                "Цель оставлена.",
                "not_found",
                restored_question=text,
                refusal_reason="goal_kept",
                latency_ms=_elapsed_ms(started),
                restoration_status="skipped_first",
            )
            _append_assistant(sid, response, base_dir=base_dir)
            return response
        _settle_goal(sid, pending, "cancelled", base_dir=base_dir)

    # 6. Конфликт цели: спросить, не заменять молча.
    conflict, current, new_goal = goal_conflicts(sid, writes, base_dir=base_dir)
    if conflict:
        session_store.append_event(
            sid,
            {"type": "chat_pending_goal", "value": new_goal, "status": "pending"},
            base_dir=base_dir,
        )
        response = _turn_response(
            sid,
            turn,
            "memory",
            f"Заменить цель «{current}» на «{new_goal}»?",
            "not_found",
            restored_question=text,
            refusal_reason="goal_conflict",
            latency_ms=_elapsed_ms(started),
            restoration_status="skipped_first",
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response
    written = apply_memory_writes(sid, writes, base_dir=base_dir)

    # 5.4. Служебные ходы памяти: ответ по доске, без поиска.
    if memory_only:
        response = _turn_response(
            sid,
            turn,
            "memory",
            memory_written_answer(written) if written else "Запись не выполнена.",
            "not_found",
            restored_question=text,
            refusal_reason="memory_only",
            latency_ms=_elapsed_ms(started),
            restoration_status="skipped_first",
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response
    if task_question:
        response = _turn_response(
            sid,
            turn,
            "memory",
            memory_answer(working_lines(sid, base_dir=base_dir)),
            "not_found",
            restored_question=text,
            refusal_reason="memory_only",
            latency_ms=_elapsed_ms(started),
            restoration_status="skipped_first",
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response

    # 7. Доска после записи; история — снимок до текущего user-события.
    lines = working_lines(sid, base_dir=base_dir)
    dialog = dialog_messages(history_messages)

    # 8. Восстановление и отказ по неоднозначности/сбою.
    restoration = await restore_turn(
        question,
        history_messages,
        lines,
        llm_call=llm_call,
        vocabulary=vocabulary,
        anchor_sources=previous_sources(history_events),
        summary=summary_text(history_events),
    )
    status = str(restoration.get("status") or "unavailable")
    if status == "ok" and restoration.get("ambiguous"):
        candidates = list(restoration.get("candidates") or [])
        named = "; ".join(candidates)
        response = _turn_response(
            sid,
            turn,
            "clarification",
            f"Вопрос можно понять по-разному: {named}. Уточните, о чём речь.",
            "not_found",
            restored_question=str(restoration.get("question") or question),
            ambiguous=True,
            candidates=candidates,
            used_turns=list(restoration.get("used_turns") or []),
            refusal_reason="ambiguous_question",
            latency_ms=_elapsed_ms(started),
            restoration_status=status,
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response
    if restoration.get("kind") == "clarification":
        response = _turn_response(
            sid,
            turn,
            "clarification",
            "Не удалось восстановить вопрос по истории диалога. Уточните, о чём речь.",
            "not_found",
            restored_question=str(restoration.get("question") or question),
            ambiguous=bool(restoration.get("ambiguous")),
            candidates=[],
            used_turns=list(restoration.get("used_turns") or []),
            refusal_reason="restoration_unavailable",
            latency_ms=_elapsed_ms(started),
            restoration_status=status,
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response

    search_question = (
        str(restoration.get("question") or question)
        if status == "ok"
        else question
    )
    restored_question = str(restoration.get("question") or question)
    # 9. Поиск и ответ по RAG; история/доска уходят в llm вторым system.
    wrapped = make_wrapped_llm(dialog, lines, llm_call)
    try:
        result = await ask_rag(search_question, "rag", llm_call=wrapped, search_fn=search_fn)
    except Exception:  # noqa: BLE001 - ход сохраняется честным отказом
        response = _turn_response(
            sid,
            turn,
            "rag",
            "Поиск или модель недоступны. Ответ без поиска не даю, фактов и ссылок нет.",
            "unavailable",
            restored_question=restored_question,
            ambiguous=bool(restoration.get("ambiguous")),
            candidates=_candidates(restoration),
            used_turns=list(restoration.get("used_turns") or []),
            refusal_reason="unavailable",
            latency_ms=_elapsed_ms(started),
            restoration_status=status,
        )
        _append_assistant(sid, response, base_dir=base_dir)
        return response

    decision = str(result.get("decision") or "unavailable")
    sources = _sources_of(result)
    refusal_reason = result.get("refusal_reason")
    if decision == "uncertain":
        sources = []
        refusal_reason = "unconfirmed"
    elif decision == "unavailable" and not refusal_reason:
        refusal_reason = "unavailable"

    response = _turn_response(
        sid,
        turn,
        "rag",
        str(result.get("answer") or ""),
        decision,
        sources=sources,
        quotes=list(result.get("quotes") or []),
        restored_question=restored_question,
        ambiguous=bool(restoration.get("ambiguous")),
        candidates=_candidates(restoration),
        used_turns=list(restoration.get("used_turns") or []),
        retrieval=result.get("retrieval"),
        refusal_reason=refusal_reason,
        latency_ms=_elapsed_ms(started),
        usage=result.get("usage"),
        restoration_status=status,
        model=str(result.get("model") or "") or None,
    )
    _append_assistant(sid, response, base_dir=base_dir)
    return response


# ---------------------------------------------------------------------------
# История
# ---------------------------------------------------------------------------


def chat_history(
    session_id: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Полные пары user/assistant; неполные пары не попадают."""
    sid = normalize_session_id(session_id)
    events = session_store.load_events(sid, base_dir=base_dir)
    turns: list[dict[str, Any]] = []
    pending_user: dict[str, Any] | None = None
    for event in events:
        if event.get("type") != "message":
            continue
        role = event.get("role")
        if role == "user":
            pending_user = event
            continue
        if role != "assistant" or pending_user is None:
            continue
        turn = len(turns) + 1
        turns.append(
            {
                "turn": turn,
                "user": str(pending_user.get("content") or ""),
                "assistant": str(event.get("content") or ""),
                "sources": [dict(item) for item in (event.get("sources") or [])],
                "restored_question": str(event.get("restored_question") or ""),
                "decision": event.get("decision"),
                "refusal_reason": event.get("refusal_reason"),
                "turn_kind": event.get("turn_kind") or "rag",
                "candidates": list(event.get("candidates") or []),
            }
        )
        pending_user = None
    return {"session_id": sid, "turns": turns}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _configure_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if not callable(reconfigure):
        return
    try:
        reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def _sources_text(result: dict[str, Any]) -> str:
    sources = result.get("sources") or []
    if sources:
        return "; ".join(
            f"{item.get('source')} / {item.get('section')}" for item in sources
        )
    reason = result.get("refusal_reason") or "причина не названа"
    return f"источников нет: {reason}"


def print_turn(result: dict[str, Any], *, session_created: bool) -> None:
    if session_created:
        print(f"Сессия: {result['session_id']}")
    print(f"Искал: {result.get('restored_question') or ''}")
    print(f"Ответ: {result.get('answer') or ''}")
    print(f"Источники: {_sources_text(result)}")


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(prog="app.day25_chat", description=__doc__)
    parser.add_argument("prompt", nargs="+", help="реплика пользователя")
    parser.add_argument("--session-id", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    prompt = " ".join(args.prompt).strip()
    session_created = not (args.session_id or "").strip()
    try:
        result = asyncio.run(run_turn(args.session_id, prompt))
    except Exception as exc:  # noqa: BLE001 - CLI не печатает секреты
        print(f"Ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print_turn(result, session_created=session_created)
    return 0


if __name__ == "__main__":
    sys.exit(main())
