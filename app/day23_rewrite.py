"""День 23: переформулировка запроса LLM до поиска.

Один вызов LLM на вопрос. Промпт: перевести вопрос на английский, сохранить
идентификаторы/URL/версии/имена исключений/коды, не отвечать на вопрос и не
выдумывать имена классов; вернуть JSON-список из 1–3 поисковых строк.

Валидация обязательна: латинские и версионные токены исходного вопроса
должны присутствовать хотя бы в одной формулировке, иначе токен добавляется
принудительно; выдуманные имена классов (camelCase/PascalCase, ``_``/``.``)
отклоняются с fallback на исходный вопрос. Всё пишется в rewrite-журнал.

Rewrite не считается поисковой выдачей: его результат — только текст
запроса. Один rewrite переиспользуется для обеих версий индекса и обоих
каналов; повторный rewrite на индекс запрещён на уровне прогона.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from app import config, day23_lexical
from app.deepseek_client import extract_text

ERROR_KIND = "rewrite_unavailable"
PROMPT_VERSION = config.DAY23_REWRITE_PROMPT_VERSION
MAX_QUERIES = 3

REWRITE_SYSTEM = (
    "Ты готовишь поисковый запрос по технической документации и коду Flowable 8 "
    "(корпус на английском языке). Ты не отвечаешь на вопрос пользователя."
)

REWRITE_PROMPT = """Переформулируй вопрос пользователя в поисковый запрос.

Правила:
- переведи вопрос на английский язык;
- сохрани без изменений идентификаторы, имена классов и методов, URL, версии,
  коды и имена исключений (например getConditionExpression, SequenceFlow,
  FlowableException, JDK 17, jdbc.url);
- не отвечай на вопрос, не добавляй факты и пояснения;
- не выдумывай имена классов и методов;
- верни JSON-массив из 1–3 строк, каждая строка — поисковая формулировка.

Вопрос: {question}
"""

# Идентификатор: camelCase/PascalCase, snake_case или точечный путь.
IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
VERSION_RE = re.compile(r"\d+(?:\.\d+)+")


class RewriteUnavailable(RuntimeError):
    """LLM недоступна: тихого fallback на «как будто переписали» нет."""

    error_kind = ERROR_KIND


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def required_tokens(question: str) -> list[str]:
    """Латинские токены и версии, которые rewrite обязан сохранить."""
    tokens: list[str] = []
    seen: set[str] = set()
    for match in IDENTIFIER_RE.finditer(question or ""):
        token = match.group(0)
        if len(token) < 2:
            continue
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        tokens.append(token)
    for match in VERSION_RE.finditer(question or ""):
        token = match.group(0)
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        tokens.append(token)
    return tokens


def token_set(text: str) -> set[str]:
    return {token.lower() for token in day23_lexical.term_tokens(text or "")}


def _norm_token(token: str) -> str:
    """Сравнение имён без хвостовой точки: ``vacationRequest.`` == ``vacationRequest``."""
    return str(token or "").lower().rstrip(".")


def identifier_tokens(text: str) -> list[str]:
    """Только «имена»: camelCase/PascalCase или с ``_``/``.`` внутри."""
    found: list[str] = []
    seen: set[str] = set()
    for token in day23_lexical.term_tokens(text or ""):
        if len(token) < 3:
            continue
        has_inner_upper = any(char.isupper() for char in token[1:])
        has_separator = "_" in token or "." in token
        if not (has_inner_upper or has_separator):
            continue
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(token)
    return found


@lru_cache(maxsize=4)
def _vocabulary_cached(index_version: str, path: str) -> frozenset[str]:
    chunks = day23_lexical.load_chunks(index_version, indexes_dir=Path(path).parent)
    words: set[str] = set()
    for chunk in chunks:
        words.update(token_set(str(chunk.get("text") or "")))
    return frozenset(words)


def chunk_vocabulary(index_version: str = "structural") -> frozenset[str]:
    """Словарь токенов чанков: проверка «не выдумано ли имя»."""
    path = day23_lexical.index_json_path(index_version)
    return _vocabulary_cached(index_version, str(path))


def parse_rewrite_response(text: str) -> tuple[list[str], str | None]:
    """Разобрать ответ LLM в список 1–3 строк; вернуть причину отказа."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end <= start:
        object_start = raw.find("{")
        object_end = raw.rfind("}")
        if 0 <= object_start < object_end:
            try:
                payload = json.loads(raw[object_start : object_end + 1])
            except json.JSONDecodeError:
                return [], "json"
            values = payload.get("queries") if isinstance(payload, dict) else None
        else:
            return [], "json"
    else:
        try:
            values = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            return [], "json"
    if not isinstance(values, list):
        return [], "json"
    queries = [str(item).strip() for item in values if str(item).strip()]
    if not queries:
        return [], "empty"
    if len(queries) > MAX_QUERIES:
        return [], "too_many"
    return queries, None


def validate_rewrite(
    question: str,
    queries: list[str],
    *,
    vocabulary: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Проверить сохранение токенов и отсутствие выдуманных имён.

    Возвращает ``valid``, ``missing``, ``forced``, ``queries`` (после
    принудительного добавления), ``reason`` и ``invented``.
    """
    if not queries:
        return {
            "valid": False,
            "missing": [],
            "forced": [],
            "invented": [],
            "queries": [],
            "reason": "empty",
        }
    combined = " ".join(queries)
    present = {_norm_token(token) for token in token_set(combined)}
    required = required_tokens(question)
    missing = [token for token in required if _norm_token(token) not in present]
    forced: list[str] = []
    patched = list(queries)
    for token in missing:
        patched[0] = f"{patched[0]} {token}".strip()
        forced.append(token)

    known = (
        {_norm_token(token) for token in vocabulary}
        if vocabulary is not None
        else {_norm_token(token) for token in chunk_vocabulary()}
    )
    question_tokens = {_norm_token(token) for token in token_set(question)}
    invented: list[str] = []
    for token in identifier_tokens(combined):
        key = _norm_token(token)
        if key in question_tokens or key in known:
            continue
        invented.append(token)
    if invented:
        return {
            "valid": False,
            "missing": missing,
            "forced": forced,
            "invented": invented,
            "queries": patched,
            "reason": "invented_names",
        }
    return {
        "valid": True,
        "missing": missing,
        "forced": forced,
        "invented": [],
        "queries": patched,
        "reason": None,
    }


def _fallback(
    question: str,
    *,
    reason: str,
    validation: dict[str, Any] | None = None,
    model: str | None = None,
    latency_ms: int = 0,
    usage: dict[str, Any] | None = None,
    qid: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "used": False,
        "original": question,
        "queries": [question],
        "text": question,
        "model": model or config.DAY23_REWRITE_MODEL,
        "prompt_version": PROMPT_VERSION,
        "temperature": config.DAY23_REWRITE_TEMPERATURE,
        "validation": False,
        "rejected": True,
        "reason": reason,
        "missing": (validation or {}).get("missing") or [],
        "forced": (validation or {}).get("forced") or [],
        "invented": (validation or {}).get("invented") or [],
        "latency_ms": latency_ms,
        "usage": usage,
        "ts": _timestamp(),
        "qid": qid,
        "run_id": run_id,
    }


def write_rewrite_log(path: Path | str, row: dict[str, Any]) -> None:
    """Дописать строку rewrite-журнала; файлы не переписываются."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


async def rewrite_query(
    question: str,
    *,
    qid: str | None = None,
    llm_call: Callable[..., Any] | None = None,
    model: str | None = None,
    temperature: float | None = None,
    vocabulary: frozenset[str] | set[str] | None = None,
    log_path: Path | str | None = None,
    run_id: str | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Один LLM-вызов rewrite с валидацией, fallback и журналом."""
    text = (question or "").strip()
    if not text:
        return {
            "ok": False,
            "used": False,
            "error_kind": "invalid_query",
            "error": "пустой вопрос",
            "original": "",
            "queries": [],
            "text": "",
            "validation": False,
            "rejected": True,
            "reason": "empty_question",
        }
    call = llm_call
    if call is None:
        from app.deepseek_client import chat_completion_messages

        call = chat_completion_messages
    chosen_model = model or config.DAY23_REWRITE_MODEL
    chosen_temperature = (
        config.DAY23_REWRITE_TEMPERATURE if temperature is None else float(temperature)
    )
    messages = [
        {"role": "system", "content": REWRITE_SYSTEM},
        {"role": "user", "content": REWRITE_PROMPT.format(question=text)},
    ]
    started = time.perf_counter()
    try:
        raw = await call(
            messages,
            temperature=chosen_temperature,
            max_tokens=max_tokens or config.DAY23_REWRITE_MAX_TOKENS,
        )
        content = extract_text(raw)
    except Exception as exc:  # noqa: BLE001 - сеть/ключ/ответ LLM
        row = {
            "ok": False,
            "used": False,
            "error_kind": ERROR_KIND,
            "error": f"rewrite недоступен: {type(exc).__name__}",
            "original": text,
            "queries": [],
            "text": text,
            "model": chosen_model,
            "prompt_version": PROMPT_VERSION,
            "temperature": chosen_temperature,
            "validation": False,
            "rejected": True,
            "reason": "llm_error",
            "missing": [],
            "forced": [],
            "invented": [],
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "usage": None,
            "ts": _timestamp(),
            "qid": qid,
            "run_id": run_id,
        }
        if log_path is not None:
            write_rewrite_log(log_path, row)
        return row

    latency_ms = round((time.perf_counter() - started) * 1000)
    usage = raw.get("usage") if isinstance(raw, dict) else None
    queries, parse_error = parse_rewrite_response(content)
    if parse_error is not None:
        row = _fallback(
            text,
            reason=f"parse:{parse_error}",
            model=raw.get("model") or chosen_model,
            latency_ms=latency_ms,
            usage=usage if isinstance(usage, dict) else None,
            qid=qid,
            run_id=run_id,
        )
    else:
        validation = validate_rewrite(text, queries, vocabulary=vocabulary)
        if not validation["valid"]:
            row = _fallback(
                text,
                reason=str(validation.get("reason") or "rejected"),
                validation=validation,
                model=raw.get("model") or chosen_model,
                latency_ms=latency_ms,
                usage=usage if isinstance(usage, dict) else None,
                qid=qid,
                run_id=run_id,
            )
        else:
            patched = list(validation["queries"])
            row = {
                "ok": True,
                "used": True,
                "original": text,
                "queries": patched,
                "text": " ".join(patched),
                "model": raw.get("model") or chosen_model,
                "prompt_version": PROMPT_VERSION,
                "temperature": chosen_temperature,
                "validation": True,
                "rejected": False,
                "reason": None,
                "missing": validation["missing"],
                "forced": validation["forced"],
                "invented": [],
                "latency_ms": latency_ms,
                "usage": usage if isinstance(usage, dict) else None,
                "ts": _timestamp(),
                "qid": qid,
                "run_id": run_id,
            }
    if log_path is not None:
        write_rewrite_log(log_path, row)
    return row
