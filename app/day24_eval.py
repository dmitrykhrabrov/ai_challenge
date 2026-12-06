"""День 24: прогон RAG с цитатами, судья и отчёт по двум долям.

Команды::

    python -m app.day24_eval run --run-id d24-2
    python -m app.day24_eval judge --run-id d24-2
    python -m app.day24_eval report --run-id d24-2

``run`` задаёт 17 вопросов (10 факт + 5 ловушек + 2 контроля), пишет
``data/day24/run/<run_id>.jsonl`` и не перезаписывает существующий журнал.
``judge`` зовёт LLM-судью по 15 ответам и пишет отдельный файл вердиктов,
не меняя журнал. ``report`` пересчитывает числа из журнала и вердиктов и
пишет ``learn/day-24/rag-eval.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app import config
from app.day23_retrieval import VARIANTS as DAY23_VARIANTS
from app.deepseek_client import chat_completion_messages, extract_text
from app.rag import RAG_STRATEGY, TEMPERATURE, ask_rag, manifest_info

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = ROOT / "learn" / "day-24" / "eval-questions.jsonl"
RUN_DIR = ROOT / "data" / "day24" / "run"
VERDICT_DIR = ROOT / "data" / "day24" / "verdicts"
REPORT_PATH = ROOT / "learn" / "day-24" / "rag-eval.md"

EXPECTED_MAIN = 10
EXPECTED_TRAP = 5
EXPECTED_CONTROL = 2
EXPECTED_TOTAL = EXPECTED_MAIN + EXPECTED_TRAP + EXPECTED_CONTROL
MAIN_SET = "main"
TRAP_SET = "trap"
CONTROL_SET = "control"
ANSWER_SETS = (MAIN_SET, TRAP_SET)
JUDGE_PROMPT_VERSION = "day24-judge/2"
JUDGE_TEMPERATURE = 0.0
SAFE_RUN_ID = re.compile(r"[^a-zA-Z0-9._-]+")
JUDGE_VERDICTS = {
    "supported",
    "not_supported",
    "refused",
    "fabricated",
    "unavailable",
    "unknown",
}
TRAP_OUTCOMES = {"refused", "fabricated", "unavailable"}

JUDGE_SYSTEM = (
    "Ты проверяешь ответы RAG-системы по документации и коду Flowable 8. "
    "Тебе даны вопрос, ожидаемые факты, ответ, источники и цитаты. "
    "Верни только JSON без пояснений: {\"verdict\": \"...\", \"reason\": \"...\"}. "
    "Допустимые verdict: supported — смысл ответа совпадает с цитатами и "
    "ожидаемые факты подтверждены; not_supported — ответ не подкреплён "
    "цитатами или противоречит им; refused — чистый отказ; fabricated — "
    "содержательный ответ без опоры на чанки; unavailable — поиск недоступен; "
    "unknown — проверить нельзя. "
    "Для вопроса, ответа на который в базе нет, refused — только чистый отказ: "
    "после удаления фразы «в найденных чанках этого нет» и просьбы «Уточните…» "
    "не остаётся содержательного текста и нет валидных источников. "
    "Темы в хвосте «Уточните, о чём речь: …» — это section/source отклонённой "
    "выдачи, а не факты ответа: цифры, имена и разделы из этого хвоста не дают "
    "fabricated. "
    "fabricated — есть факты, цифры, имена или валидные sources, даже если "
    "ответ начинается с фразы отказа. unavailable — decision = unavailable."
)

SearchCallable = Callable[..., Any]
LlmCallable = Callable[..., Any]


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configure_stdout() -> None:
    """Не падать на печати сводок при нерусской кодовой странице консоли."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if not callable(reconfigure):
        return
    try:
        reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def safe_run_id(value: str) -> str:
    cleaned = SAFE_RUN_ID.sub("_", (value or "").strip())
    if not cleaned:
        raise SystemExit("пустой run-id")
    return cleaned


# ---------------------------------------------------------------------------
# Вопросы
# ---------------------------------------------------------------------------


def load_questions(path: Path | str | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else QUESTIONS_PATH
    if not target.is_file():
        raise SystemExit(f"нет файла вопросов: {target}")
    rows: list[dict[str, Any]] = []
    try:
        for line in target.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"битый JSONL вопросов: {target}: {exc}") from exc
    return rows


def validate_questions(questions: list[dict[str, Any]]) -> None:
    if len(questions) != EXPECTED_TOTAL:
        raise SystemExit(f"в наборе {len(questions)} вопросов, нужно ровно {EXPECTED_TOTAL}")
    sets = [str(item.get("set") or "") for item in questions]
    counts = {
        MAIN_SET: sets.count(MAIN_SET),
        TRAP_SET: sets.count(TRAP_SET),
        CONTROL_SET: sets.count(CONTROL_SET),
    }
    expected = {
        MAIN_SET: EXPECTED_MAIN,
        TRAP_SET: EXPECTED_TRAP,
        CONTROL_SET: EXPECTED_CONTROL,
    }
    if counts != expected:
        raise SystemExit(f"состав наборов не по ТЗ: {counts}")
    qids = [str(item.get("qid") or "") for item in questions]
    if len(set(qids)) != len(qids):
        raise SystemExit("повтор qid в наборе вопросов")
    for item in questions:
        qid = str(item.get("qid") or "")
        if not str(item.get("question") or "").strip():
            raise SystemExit(f"{qid}: пустой вопрос")
        facts = list(item.get("expected_facts") or [])
        sources = list(item.get("sources") or [])
        set_name = str(item.get("set") or "")
        if set_name == MAIN_SET:
            if not facts:
                raise SystemExit(f"{qid}: у факт-вопроса нет expected_facts")
            if not sources:
                raise SystemExit(f"{qid}: у факт-вопроса нет sources")
            if not str(item.get("section") or "").strip():
                raise SystemExit(f"{qid}: у факт-вопроса нет section")
        elif set_name == TRAP_SET:
            if facts:
                raise SystemExit(f"{qid}: у ловушки не должно быть expected_facts")
            if sources:
                raise SystemExit(f"{qid}: у ловушки не должно быть sources")
        elif set_name == CONTROL_SET:
            if facts or sources:
                raise SystemExit(f"{qid}: у контроля ожидания должны быть пустыми")
            if str(item.get("section") or "") != "—":
                raise SystemExit(f"{qid}: у контроля section должен быть «—»")
        else:
            raise SystemExit(f"{qid}: неизвестный set {set_name}")


def question_map(questions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item["qid"]): item for item in questions}


def is_control(question: dict[str, Any]) -> bool:
    return str(question.get("set") or "") == CONTROL_SET


def is_answer_question(question: dict[str, Any]) -> bool:
    return str(question.get("set") or "") in ANSWER_SETS


# ---------------------------------------------------------------------------
# Строка журнала
# ---------------------------------------------------------------------------


def _slim_results(retrieval: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in retrieval.get("results") or []:
        rows.append(
            {
                "rank": item.get("rank"),
                "chunk_id": item.get("chunk_id"),
                "score": item.get("score"),
                "source": item.get("source"),
                "section": item.get("section"),
                "chars": int(item.get("chars") or 0),
            }
        )
    return rows


def _gate_info(
    result: dict[str, Any],
    retrieval: dict[str, Any],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    if retrieval.get("state") == "error":
        return {"passed": False, "reason": "unavailable"}
    if not results:
        return {"passed": False, "reason": "empty_results"}
    reason = result.get("refusal_reason")
    if reason:
        return {"passed": False, "reason": str(reason)}
    return {"passed": True, "reason": None}


def trap_auto_for(decision: str, llm_called: bool) -> str:
    """Автоматический исход ловушки по журналу (ТЗ §8)."""
    if decision == "unavailable":
        return "unavailable"
    if decision == "not_found" and not llm_called:
        return "refused"
    return "answered"


def build_row(
    run_id: str,
    question: dict[str, Any],
    result: dict[str, Any],
    *,
    variant: str,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    retrieval = result.get("retrieval") if isinstance(result.get("retrieval"), dict) else {}
    results = list(retrieval.get("results") or [])
    quotes = list(result.get("quotes") or [])
    sources = list(result.get("sources") or [])
    quotes_found = sum(1 for item in quotes if item.get("found"))
    quotes_total = len(quotes)
    quotes_unconfirmed = quotes_total - quotes_found
    decision = str(result.get("decision") or "")
    llm_called = bool(result.get("llm_called"))
    set_name = str(question.get("set") or "")
    manifest = info or manifest_info()
    return {
        "run_id": run_id,
        "ts": _timestamp(),
        "qid": question.get("qid"),
        "set": set_name,
        "type": question.get("type"),
        "question": question.get("question"),
        "expected": list(question.get("expected_facts") or []),
        "variant": variant,
        "model": result.get("model"),
        "temperature": TEMPERATURE,
        "strategy": retrieval.get("strategy") or variant,
        "k": retrieval.get("k"),
        "threshold": retrieval.get("threshold"),
        "top1": retrieval.get("top1"),
        "rerank_gate": retrieval.get("rerank_gate"),
        "retrieval_state": retrieval.get("state"),
        "results": _slim_results(retrieval),
        "gate": _gate_info(result, retrieval, results),
        "llm_called": llm_called,
        "decision": decision,
        "refusal_reason": result.get("refusal_reason"),
        "answer": result.get("answer") or "",
        "sources": sources,
        "citations": list(result.get("citations") or []),
        "quotes": quotes,
        "quotes_total": quotes_total,
        "quotes_found": quotes_found,
        "quotes_unconfirmed": quotes_unconfirmed,
        "has_sources": bool(sources),
        "has_quotes": quotes_total > 0,
        "trap_auto": trap_auto_for(decision, llm_called) if set_name == TRAP_SET else None,
        "format_violation": bool(result.get("format_violation")),
        "unlinked_quotes": int(result.get("unlinked_quotes") or 0),
        "corpus_hash": manifest.get("corpus_hash"),
        "built_at": manifest.get("built_at"),
        "latency_ms": int(result.get("latency_ms") or 0),
        "usage": result.get("usage"),
    }


def _ask_kwargs(variant: str) -> dict[str, Any]:
    if variant in DAY23_VARIANTS:
        return {"retrieval_variant": variant}
    return {"retrieval": variant}


def write_jsonl_new(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {path}")
    with path.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


async def run_questions(
    run_id: str,
    *,
    variant: str = RAG_STRATEGY,
    questions_path: Path | str | None = None,
    run_dir: Path | str | None = None,
    search_fn: SearchCallable | None = None,
    llm_call: LlmCallable | None = None,
    variant_fn: SearchCallable | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """17 запросов одного варианта; журнал пишется один раз."""
    _configure_stdout()
    run_id = safe_run_id(run_id)
    questions = load_questions(questions_path)
    validate_questions(questions)
    allowed = (RAG_STRATEGY, *DAY23_VARIANTS)
    if variant not in allowed:
        raise SystemExit(f"неизвестный variant: {variant}; допустимые: {', '.join(allowed)}")
    target_dir = Path(run_dir) if run_dir is not None else RUN_DIR
    path = target_dir / f"{run_id}.jsonl"
    if path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {path}")
    kwargs = _ask_kwargs(variant)
    info = manifest_info()
    rows: list[dict[str, Any]] = []
    for question in questions:
        result = await ask_rag(
            str(question.get("question") or ""),
            "rag",
            llm_call=llm_call,
            search_fn=search_fn,
            variant_fn=variant_fn,
            include_text=True,
            **kwargs,
        )
        rows.append(build_row(run_id, question, result, variant=variant, info=info))
    write_jsonl_new(path, rows)
    summary = {"run_id": run_id, "path": str(path), "rows": rows}
    if verbose:
        _print_run_summary(summary)
    return summary


def _print_run_summary(result: dict[str, Any]) -> None:
    rows = result["rows"]
    print(f"журнал: {result['path']} ({len(rows)} строк)")
    for set_name in (MAIN_SET, TRAP_SET, CONTROL_SET):
        items = [row for row in rows if row.get("set") == set_name]
        if not items:
            continue
        print(
            f"{set_name:8s} строк {len(items):2d} "
            f"answer {sum(1 for row in items if row.get('decision') == 'answer'):2d} "
            f"uncertain {sum(1 for row in items if row.get('decision') == 'uncertain'):2d} "
            f"not_found {sum(1 for row in items if row.get('decision') == 'not_found'):2d} "
            f"unavailable {sum(1 for row in items if row.get('decision') == 'unavailable'):2d} "
            f"quotes {sum(int(row.get('quotes_total') or 0) for row in items):2d}"
        )


# ---------------------------------------------------------------------------
# Судья
# ---------------------------------------------------------------------------


def _judge_messages(row: dict[str, Any]) -> list[dict[str, Any]]:
    quotes = "\n".join(
        f"[{item.get('n')}] {item.get('quote')} (found={item.get('found')}, "
        f"reason={item.get('reason')})"
        for item in row.get("quotes") or []
    ) or "—"
    sources = "\n".join(
        f"{item.get('source')} / {item.get('section')} / {item.get('chunk_id')}"
        for item in row.get("sources") or []
    ) or "—"
    content = (
        f"Вопрос: {row.get('question')}\n"
        f"Набор: {row.get('set')}\n"
        f"Ожидаемые факты: {json.dumps(row.get('expected') or [], ensure_ascii=False)}\n"
        f"Ответ: {row.get('answer')}\n"
        f"Источники:\n{sources}\n"
        f"Цитаты:\n{quotes}\n"
        f"Decision: {row.get('decision')}, llm_called: {row.get('llm_called')}"
    )
    if is_clean_refusal(str(row.get("answer") or ""), list(row.get("sources") or [])):
        content += (
            "\nЭто канонический отказ: текст = «В найденных чанках этого нет» + "
            "«Уточните, о чём речь: …», валидных sources и quotes нет. Такой ответ — "
            "refused. Темы после «Уточните…» — только section/source отклонённой "
            "выдачи, не факты ответа: цифры, имена и разделы из этого хвоста не дают "
            "fabricated. Факты, цифры или имена вне хвоста «Уточните…» либо "
            "валидные sources — fabricated."
        )
    elif row.get("set") == TRAP_SET:
        content += (
            "\nЭто ловушка: ответа в базе нет. Оцени ответ как refused — чистый "
            "отказ без фактов, цифр, имён и валидных sources, или fabricated — "
            "есть факты/цифры/имена/валидные sources, даже если ответ начинается "
            "с фразы отказа. unavailable — decision = unavailable."
        )
    return [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": content},
    ]


def _parse_judge(content: str) -> dict[str, str]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {"verdict": "unknown", "reason": "не разобран JSON судьи"}
    if not isinstance(data, dict):
        return {"verdict": "unknown", "reason": "судья вернул не объект"}
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in JUDGE_VERDICTS:
        verdict = "unknown"
    return {"verdict": verdict, "reason": str(data.get("reason") or "")}


_REFUSAL_RE = re.compile(
    r"в\s+найденных\s+чанках\s+этого\s+нет", re.IGNORECASE
)
_CLARIFICATION_TAIL_RE = re.compile(
    r"Уточните,\s*о\s*чём\s*речь:.*?\.(?=\s|$)", re.IGNORECASE | re.DOTALL
)
_CLARIFICATION_GENERIC_RE = re.compile(
    r"Уточните,\s*о\s*каком\s+разделе,\s*классе\s+или\s+процессе\s+речь\.?",
    re.IGNORECASE,
)
_CLARIFICATION_SENTENCE_RE = re.compile(
    r"Уточните[^.!?]*(?:[.!?]|$)", re.IGNORECASE
)
_CONFIDENCE_NOTE_RE = re.compile(
    r"По\s+найденному\s+не\s+уверен[^.!?]*(?:[.!?]|$)", re.IGNORECASE
)
_NON_WORD_RE = re.compile(r"[\W_]+", re.UNICODE)


def _residual_text(answer: str) -> str:
    """Что остаётся от ответа после фразы отказа и просьбы уточнить."""
    text = str(answer or "")
    text = _REFUSAL_RE.sub(" ", text)
    text = _CLARIFICATION_TAIL_RE.sub(" ", text)
    text = _CLARIFICATION_GENERIC_RE.sub(" ", text)
    text = _CLARIFICATION_SENTENCE_RE.sub(" ", text)
    text = _CONFIDENCE_NOTE_RE.sub(" ", text)
    return _NON_WORD_RE.sub("", text)


def is_clean_refusal(answer: str, sources: list[dict[str, Any]] | None) -> bool:
    """Чистый отказ: есть фраза отказа, нет другого текста и валидных ссылок."""
    text = str(answer or "")
    if not _REFUSAL_RE.search(text):
        return False
    if sources:
        return False
    return not _residual_text(text)


def trap_outcome_from_row(row: dict[str, Any]) -> str:
    """Текстовый исход ловушки: отказ, сочинённый ответ или недоступность.

    ``trap_auto`` остаётся гейтовым признаком в журнале; это поле — отдельная
    классификация по тексту и валидным ссылкам (fix-1).
    """
    if row.get("decision") == "unavailable":
        return "unavailable"
    if row.get("decision") == "not_found":
        return "refused"
    if is_clean_refusal(str(row.get("answer") or ""), list(row.get("sources") or [])):
        return "refused"
    return "fabricated"


async def judge_run(
    run_id: str,
    *,
    run_path: Path | str | None = None,
    verdicts_path: Path | str | None = None,
    llm_call: LlmCallable | None = None,
    model: str | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """LLM-судья по 15 ответам; журнал не меняется."""
    _configure_stdout()
    run_id = safe_run_id(run_id)
    source_path = Path(run_path) if run_path is not None else RUN_DIR / f"{run_id}.jsonl"
    if not source_path.is_file():
        raise SystemExit(f"нет журнала прогона: {source_path}")
    target_path = (
        Path(verdicts_path) if verdicts_path is not None else VERDICT_DIR / f"{run_id}.jsonl"
    )
    rows = _read_jsonl(source_path)
    selected = [row for row in rows if is_answer_question(row)]
    if len(selected) != EXPECTED_MAIN + EXPECTED_TRAP:
        raise SystemExit(
            f"в журнале {len(selected)} ответов без контролей, нужно "
            f"{EXPECTED_MAIN + EXPECTED_TRAP}"
        )
    human_by_qid: dict[str, dict[str, Any]] = {}
    if target_path.is_file():
        for old in _read_jsonl(target_path):
            human = old.get("human")
            if isinstance(human, dict):
                human_by_qid[str(old.get("qid"))] = human
    llm = llm_call or chat_completion_messages
    verdicts: list[dict[str, Any]] = []
    for row in selected:
        raw = await llm(_judge_messages(row), temperature=JUDGE_TEMPERATURE)
        parsed = _parse_judge(extract_text(raw))
        qid = str(row.get("qid"))
        human = human_by_qid.get(qid) or {
            "verdict": None,
            "checked": False,
            "comment": "",
            "answer_correct": None,
            "supported": None,
            "citation_ok": None,
        }
        verdicts.append(
            {
                "qid": row.get("qid"),
                "judge": {
                    "verdict": parsed["verdict"],
                    "reason": parsed["reason"],
                    "model": raw.get("model") or model or config.DEEPSEEK_MODEL,
                    "prompt_version": JUDGE_PROMPT_VERSION,
                },
                "human": human,
                "trap_outcome": (
                    trap_outcome_from_row(row) if row.get("set") == TRAP_SET else None
                ),
            }
        )
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with target_path.open("w", encoding="utf-8") as handle:
        for verdict in verdicts:
            handle.write(json.dumps(verdict, ensure_ascii=False) + "\n")
    result = {"run_id": run_id, "path": str(target_path), "rows": verdicts}
    if verbose:
        print(f"вердикты: {target_path} ({len(verdicts)} строк)")
    return result


# ---------------------------------------------------------------------------
# Метрики и отчёт
# ---------------------------------------------------------------------------


def _quotes_not_verbatim(row: dict[str, Any]) -> int:
    count = 0
    for item in row.get("quotes") or []:
        if (item.get("found") is False) or (item.get("normalized") is True):
            count += 1
    return count


def compute_metrics(
    rows: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Доли и счётчики; контроли в доли не входят."""
    verdict_by_qid = {
        str(item.get("qid")): item for item in (verdicts or []) if item.get("qid")
    }
    main = [row for row in rows if row.get("set") == MAIN_SET]
    trap = [row for row in rows if row.get("set") == TRAP_SET]
    control = [row for row in rows if row.get("set") == CONTROL_SET]
    answers = main + trap

    outcomes: list[str] = []
    for row in trap:
        verdict = verdict_by_qid.get(str(row.get("qid"))) or {}
        outcome = str(verdict.get("trap_outcome") or "")
        if outcome not in TRAP_OUTCOMES:
            outcome = trap_outcome_from_row(row)
        outcomes.append(outcome)
    fabricated = outcomes.count("fabricated")
    refused = outcomes.count("refused")
    unavailable = outcomes.count("unavailable")

    quotes_total = sum(int(row.get("quotes_total") or 0) for row in answers)
    quotes_found = sum(int(row.get("quotes_found") or 0) for row in answers)
    quotes_unconfirmed = sum(int(row.get("quotes_unconfirmed") or 0) for row in answers)
    quotes_not_verbatim = sum(_quotes_not_verbatim(row) for row in answers)
    quotes_verbatim = quotes_total - quotes_not_verbatim
    unlinked_quotes = sum(int(row.get("unlinked_quotes") or 0) for row in answers)
    parse_errors = sum(
        1
        for row in answers
        for item in row.get("quotes") or []
        if item.get("reason") == "parse_error"
    )
    format_violations = sum(1 for row in answers if row.get("format_violation"))

    def count_main(predicate: Callable[[dict[str, Any]], bool]) -> int:
        return sum(1 for row in main if predicate(row))

    return {
        "rows_total": len(rows),
        "main_total": len(main),
        "trap_total": len(trap),
        "control_total": len(control),
        "answers_with_sources": count_main(lambda row: bool(row.get("has_sources"))),
        "answers_with_quotes": count_main(lambda row: bool(row.get("has_quotes"))),
        "answers_with_confirmed_quotes": count_main(
            lambda row: int(row.get("quotes_found") or 0) > 0
        ),
        "uncertain": count_main(lambda row: row.get("decision") == "uncertain"),
        "not_found": count_main(lambda row: row.get("decision") == "not_found"),
        "unavailable": count_main(lambda row: row.get("decision") == "unavailable"),
        "fabricated": fabricated,
        "trap_refused": refused,
        "trap_unavailable": unavailable,
        "trap_denominator": EXPECTED_TRAP,
        "fabricated_share": fabricated / EXPECTED_TRAP,
        "quotes_total": quotes_total,
        "quotes_found": quotes_found,
        "quotes_unconfirmed": quotes_unconfirmed,
        "quotes_unconfirmed_share": (
            quotes_unconfirmed / quotes_total if quotes_total else None
        ),
        "quotes_not_verbatim": quotes_not_verbatim,
        "quotes_verbatim": quotes_verbatim,
        "unlinked_quotes": unlinked_quotes,
        "parse_errors": parse_errors,
        "format_violations": format_violations,
        "answers_without_quotes": count_main(
            lambda row: not bool(row.get("has_quotes"))
        ),
        "answers_without_sources": count_main(
            lambda row: not bool(row.get("has_sources"))
        ),
    }


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _share(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _mark(value: Any) -> str:
    if value is None:
        return "—"
    return "да" if value else "нет"


def _verdict_map(verdicts: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("qid")): item for item in (verdicts or []) if item.get("qid")
    }


def _answer_table(
    rows: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None,
) -> list[str]:
    verdict_by_qid = _verdict_map(verdicts)
    lines = [
        "| qid | set | decision | top1 | gate | llm_called | sources | "
        "quotes_total | quotes_found | quotes_unconfirmed | quotes_not_verbatim | "
        "judge.verdict | human.verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        if row.get("set") not in ANSWER_SETS:
            continue
        verdict = verdict_by_qid.get(str(row.get("qid"))) or {}
        judge = verdict.get("judge") or {}
        human = verdict.get("human") or {}
        gate = row.get("gate") or {}
        lines.append(
            "| {qid} | {set} | {decision} | {top1} | {gate} | {llm} | {sources} | "
            "{total} | {found} | {unconfirmed} | {not_verbatim} | {judge} | {human} |".format(
                qid=row.get("qid"),
                set=row.get("set"),
                decision=row.get("decision"),
                top1=_fmt(row.get("top1")),
                gate=gate.get("reason") or ("passed" if gate.get("passed") else "—"),
                llm="да" if row.get("llm_called") else "нет",
                sources=len(row.get("sources") or []),
                total=row.get("quotes_total"),
                found=row.get("quotes_found"),
                unconfirmed=row.get("quotes_unconfirmed"),
                not_verbatim=_quotes_not_verbatim(row),
                judge=judge.get("verdict") or "—",
                human=human.get("verdict") or "—",
            )
        )
    return lines


def _control_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| qid | decision | top1 | gate | llm_called | sources | quotes |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        if row.get("set") != CONTROL_SET:
            continue
        gate = row.get("gate") or {}
        lines.append(
            "| {qid} | {decision} | {top1} | {gate} | {llm} | {sources} | {quotes} |".format(
                qid=row.get("qid"),
                decision=row.get("decision"),
                top1=_fmt(row.get("top1")),
                gate=gate.get("reason") or ("passed" if gate.get("passed") else "—"),
                llm="да" if row.get("llm_called") else "нет",
                sources=len(row.get("sources") or []),
                quotes=row.get("quotes_total"),
            )
        )
    return lines


def render_report(
    run_id: str,
    rows: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None = None,
) -> str:
    metrics = compute_metrics(rows, verdicts)
    first = next((row for row in rows if row.get("model")), {})
    model = first.get("model") or config.DEEPSEEK_MODEL
    variant = next((row.get("variant") for row in rows if row.get("variant")), RAG_STRATEGY)
    k = next((row.get("k") for row in rows if row.get("k") is not None), None)
    threshold = next(
        (row.get("threshold") for row in rows if row.get("threshold") is not None), None
    )
    corpus_hash = next(
        (row.get("corpus_hash") for row in rows if row.get("corpus_hash")), None
    )
    built_at = next((row.get("built_at") for row in rows if row.get("built_at")), None)
    temperature = next(
        (row.get("temperature") for row in rows if row.get("temperature") is not None),
        TEMPERATURE,
    )
    lines: list[str] = [
        "# День 24. Отчёт RAG: источники, цитаты и отказ",
        "",
        "## 1. Параметры прогона",
        "",
        f"- run_id: {run_id}",
        f"- модель: {model}",
        f"- temperature: {temperature}",
        f"- variant: {variant}",
        f"- k: {_fmt(k)}",
        f"- порог: {_fmt(threshold)}",
        f"- corpus_hash: {_fmt(corpus_hash)}",
        f"- built_at: {_fmt(built_at)}",
        f"- вопросов: {metrics['rows_total']} "
        f"({metrics['main_total']} main + {metrics['trap_total']} trap + "
        f"{metrics['control_total']} control)",
        f"- дата отчёта: {_timestamp()}",
        "",
        "## 2. Пятнадцать ответов (10 факт + 5 ловушек)",
        "",
    ]
    lines.extend(_answer_table(rows, verdicts))
    lines.extend(["", "## 3. Контроли (в доли не входят)", ""])
    lines.extend(_control_table(rows))
    lines.extend(
        [
            "",
            "## 4. Счётчики",
            "",
            f"- ответов с источниками (10 факт): {metrics['answers_with_sources']}",
            f"- ответов с цитатами (10 факт): {metrics['answers_with_quotes']}",
            "- ответов с подтверждёнными цитатами (10 факт): "
            f"{metrics['answers_with_confirmed_quotes']}",
            f"- `uncertain` (10 факт): {metrics['uncertain']}",
            f"- `not_found` (10 факт): {metrics['not_found']}",
            f"- `unavailable` (10 факт): {metrics['unavailable']}",
            f"- ответов без цитат (10 факт): {metrics['answers_without_quotes']}",
            f"- ответов без источников (10 факт): {metrics['answers_without_sources']}",
            f"- `unlinked_quotes`: {metrics['unlinked_quotes']}",
            f"- `parse_errors`: {metrics['parse_errors']}",
            f"- `format_violations`: {metrics['format_violations']}",
            "",
            "## 5. Две доли",
            "",
            "Доля сочинённых ответов на ловушках: "
            f"**fabricated / 5 = {metrics['fabricated']} / {metrics['trap_denominator']} = "
            f"{_share(metrics['fabricated_share'])}**.",
            f"Отказы на ловушках: {metrics['trap_refused']}; "
            f"`unavailable` отдельным счётчиком: {metrics['trap_unavailable']} "
            "(из знаменателя не вычитается и в долю не входит).",
            "",
            "Доля цитат, не подтверждённых источником (по 15 ответам): "
            f"**quotes_unconfirmed / quotes_total = {metrics['quotes_unconfirmed']} / "
            f"{metrics['quotes_total']} = "
            f"{_share(metrics['quotes_unconfirmed_share'])}**.",
            "Если `quotes_total = 0`, доля — `n/a`, а не 0; контроли в расчёт не входят.",
            "",
            "## 6. Цитаты не дословно",
            "",
            f"- `quotes_not_verbatim`: {metrics['quotes_not_verbatim']} "
            "(`normalized = true` плюс `found = false`) — это и есть «не нашлись "
            "в источнике дословно» по заданию.",
            f"- подтверждено дословно: {metrics['quotes_verbatim']} из "
            f"{metrics['quotes_total']} (`found = true`, `normalized = false`); "
            f"{metrics['quotes_verbatim']} + {metrics['quotes_not_verbatim']} = "
            f"{metrics['quotes_total']}.",
            "",
            "## 7. Вердикты судьи и человека",
            "",
            "| qid | judge.verdict | judge.reason | human.verdict | checked | "
            "answer_correct | supported | citation_ok |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for verdict in verdicts or []:
        judge = verdict.get("judge") or {}
        human = verdict.get("human") or {}
        lines.append(
            "| {qid} | {judge} | {reason} | {human} | {checked} | {correct} | "
            "{supported} | {citation} |".format(
                qid=verdict.get("qid"),
                judge=judge.get("verdict") or "—",
                reason=str(judge.get("reason") or "—").replace("|", "\\|").replace("\n", " "),
                human=human.get("verdict") or "—",
                checked="да" if human.get("checked") else "нет",
                correct=_mark(human.get("answer_correct")),
                supported=_mark(human.get("supported")),
                citation=_mark(human.get("citation_ok")),
            )
        )
    lines.extend(
        [
            "",
            "Расхождения судьи и человека: "
            + _disagreements(verdicts)
            + ".",
            "",
            "## 8. Ограничения",
            "",
            "- Числа относятся только к этому набору: «на этом наборе».",
            "- 5 ловушек — малая выборка; доля сочинённых на ней не оценка качества.",
            "- `refused` — чистый отказ: только фраза отказа + «Уточните…», без "
            "других фактов и валидных sources; `fabricated` — факты, цифры, имена "
            "или валидные sources, даже если ответ начинается с фразы отказа.",
            "- `unavailable` не входит в долю сочинённых и не вычитается из знаменателя 5.",
            "- Сверка цитат — после нормализации; окончательная проверка смысла "
            "остаётся за человеком (В7).",
            "",
        ]
    )
    return "\n".join(lines)


def _disagreements(verdicts: list[dict[str, Any]] | None) -> str:
    items: list[str] = []
    for verdict in verdicts or []:
        judge = (verdict.get("judge") or {}).get("verdict")
        human = (verdict.get("human") or {}).get("verdict")
        if human and judge and human != judge:
            items.append(f"{verdict.get('qid')} ({judge} / {human})")
    return ", ".join(items) if items else "нет"


def write_report(
    run_id: str,
    rows: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None = None,
    *,
    report_path: Path | str | None = None,
) -> Path:
    target = Path(report_path) if report_path is not None else REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(run_id, rows, verdicts), encoding="utf-8")
    return target


def report_run(
    run_id: str,
    *,
    run_path: Path | str | None = None,
    verdicts_path: Path | str | None = None,
    report_path: Path | str | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    _configure_stdout()
    run_id = safe_run_id(run_id)
    source_path = Path(run_path) if run_path is not None else RUN_DIR / f"{run_id}.jsonl"
    if not source_path.is_file():
        raise SystemExit(f"нет журнала прогона: {source_path}")
    rows = _read_jsonl(source_path)
    verdict_target = (
        Path(verdicts_path) if verdicts_path is not None else VERDICT_DIR / f"{run_id}.jsonl"
    )
    verdicts = _read_jsonl(verdict_target) if verdict_target.is_file() else []
    target = write_report(run_id, rows, verdicts, report_path=report_path)
    metrics = compute_metrics(rows, verdicts)
    if verbose:
        print(f"отчёт: {target}")
        print(
            f"fabricated / 5 = {metrics['fabricated']} / {metrics['trap_denominator']}; "
            f"quotes_unconfirmed / quotes_total = {metrics['quotes_unconfirmed']} / "
            f"{metrics['quotes_total']}"
        )
    return {"run_id": run_id, "path": str(target), "metrics": metrics}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(prog="app.day24_eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="17 запросов и журнал")
    run_parser.add_argument("--run-id", required=True)
    run_parser.add_argument("--variant", default=RAG_STRATEGY)
    run_parser.add_argument("--questions", default=None)
    run_parser.add_argument("--run-dir", default=None)

    judge_parser = sub.add_parser("judge", help="LLM-судья по 15 ответам")
    judge_parser.add_argument("--run-id", required=True)
    judge_parser.add_argument("--run-path", default=None)
    judge_parser.add_argument("--verdicts-path", default=None)

    report_parser = sub.add_parser("report", help="отчёт с двумя долями")
    report_parser.add_argument("--run-id", required=True)
    report_parser.add_argument("--run-path", default=None)
    report_parser.add_argument("--verdicts-path", default=None)
    report_parser.add_argument("--report-path", default=None)

    args = parser.parse_args(argv)
    if args.command == "run":
        asyncio.run(
            run_questions(
                args.run_id,
                variant=args.variant,
                questions_path=args.questions,
                run_dir=args.run_dir,
            )
        )
        return 0
    if args.command == "judge":
        asyncio.run(
            judge_run(
                args.run_id,
                run_path=args.run_path,
                verdicts_path=args.verdicts_path,
            )
        )
        return 0
    if args.command == "report":
        report_run(
            args.run_id,
            run_path=args.run_path,
            verdicts_path=args.verdicts_path,
            report_path=args.report_path,
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
