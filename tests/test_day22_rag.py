"""Day 22: RAG-конвейер, ссылки, decision, моды, журнал и анкета."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.agent_flow.prompts import RAG_CONTEXT_RULES, RAG_SYSTEM
from app.day22_rag_eval import e1_row, fact_present, load_questions, validate_questions
from app.rag import (
    apply_citations,
    ask_rag,
    build_context,
    build_messages,
    decide,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]


def _item(
    chunk_id: str,
    score: float,
    text: str,
    *,
    source: str = "docs/a.md",
    section: str = "S",
) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "score": score,
        "source": source,
        "section": section,
        "text": text,
        "chars": len(text),
        "kind": "text",
    }


def _search(*items: dict[str, Any], ok: bool = True, error_kind: str | None = None) -> dict[str, Any]:
    return {
        "ok": ok,
        "error_kind": error_kind,
        "error": "поиск недоступен: не задан OPENAI_API_KEY" if not ok else None,
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "results": list(items) if ok else [],
    }


def _llm(content: str, calls: list[dict[str, Any]] | None = None):
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append({"messages": messages, **kwargs})
        return {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    return call


def _info() -> dict[str, Any]:
    return {
        "threshold": 0.3,
        "corpus_hash": "hash",
        "built_at": "2026-12-02T10:51:40+00:00",
        "embedder": "openai:text-embedding-3-small",
    }


# --- сборка контекста ------------------------------------------------------


def test_build_context_order_dedup_and_full_text() -> None:
    long_text = "слово " * 600
    results = [
        _item("c1", 0.50, "первый", section="A"),
        _item("c2", 0.70, "второй", section="B"),
        _item("c3", 0.60, long_text, section="C"),
        _item("c4", 0.40, "четвёртый", section="D"),
        _item("c5", 0.30, "пятый", section="E"),
        _item("c1", 0.90, "дубль chunk_id", section="A"),
        _item("c6", 0.20, "четвёртый", section="D"),  # дубль текста c4
    ]
    context, blocks = build_context(results)

    assert len(blocks) == 5
    assert [block["n"] for block in blocks] == [1, 2, 3, 4, 5]
    scores = [block["score"] for block in blocks]
    assert scores == sorted(scores, reverse=True)
    assert len({block["text"] for block in blocks}) == 5
    assert len({block["chunk_id"] for block in blocks}) == 5
    assert blocks[0]["chunk_id"] == "c1" and blocks[0]["score"] == 0.9

    by_id = {block["chunk_id"]: block for block in blocks}
    assert by_id["c2"]["source"] == "docs/a.md"
    assert by_id["c2"]["section"] == "B"
    assert by_id["c3"]["text"] == long_text
    assert len(by_id["c3"]["text"]) == len(long_text)
    assert context.startswith("[1] source=docs/a.md; section=A; chunk_id=c1")
    assert long_text in context


def test_build_messages_rag_has_context_no_rag_has_not() -> None:
    _context, blocks = build_context([_item("c1", 0.9, "текст чанка")])

    rag = build_messages("вопрос", blocks, "rag")
    assert rag[0]["role"] == "system"
    assert RAG_CONTEXT_RULES in rag[0]["content"]
    assert rag[1]["content"].startswith("Контекст:")
    assert "[1] source=docs/a.md; section=S; chunk_id=c1" in rag[1]["content"]
    assert "текст чанка" in rag[1]["content"]

    no_rag = build_messages("вопрос", [], "no_rag")
    assert no_rag[0]["content"] == RAG_SYSTEM
    assert RAG_CONTEXT_RULES not in no_rag[0]["content"]
    assert "Контекст:" not in no_rag[1]["content"]
    assert "[1]" not in no_rag[1]["content"]


# --- ссылки ----------------------------------------------------------------


def test_citations_substitute_cut_and_validate() -> None:
    results = [
        _item("c1", 0.9, "one", section="A"),
        _item("c2", 0.8, "two", section="B"),
        _item("c3", 0.7, "three", section="C"),
    ]
    _context, blocks = build_context(results)
    text, citations, valid, sources = apply_citations(
        "Ответ [2]. Лишняя [6]. Ещё [1].",
        blocks,
        results,
    )
    assert "source=docs/a.md; section=B; chunk_id=c2" in text
    assert "source=docs/a.md; section=A; chunk_id=c1" in text
    assert "[6]" not in text
    assert valid is False
    assert [item["n"] for item in citations] == [2, 6, 1]
    assert [item["valid"] for item in citations] == [True, False, True]
    assert {item["chunk_id"] for item in sources} == {"c1", "c2"}


def test_citations_foreign_section_is_cut() -> None:
    results = [_item("c1", 0.9, "one", section="A")]
    _context, blocks = build_context(results)
    blocks[0]["section"] = "Чужой раздел"
    text, citations, valid, sources = apply_citations("Ответ [1].", blocks, results)
    assert "[1]" not in text
    assert len(citations) == 1
    assert citations[0]["n"] == 1 and citations[0]["valid"] is False
    assert sources == []
    assert valid is False


def test_citations_no_reference_is_not_supported() -> None:
    results = [_item("c1", 0.9, "one", section="A")]
    _context, blocks = build_context(results)
    text, citations, valid, sources = apply_citations("Ответ без ссылок.", blocks, results)
    assert text == "Ответ без ссылок."
    assert citations == []
    assert sources == []
    assert valid is False


def test_sources_only_cited_chunks_and_unique_mentions() -> None:
    results = [
        _item("c1", 0.9, "one", section="A"),
        _item("c2", 0.8, "two", section="B"),
    ]
    _context, blocks = build_context(results)
    _text, citations, valid, sources = apply_citations("[1] и снова [1]", blocks, results)
    assert valid is True
    assert len(citations) == 1
    assert len(sources) == 1
    assert sources[0]["chunk_id"] == "c1"
    assert all(item["chunk_id"] != "c2" for item in sources)


# --- decision --------------------------------------------------------------


def test_decide_priority_and_boundaries() -> None:
    one = [_item("c1", 0.40, "one")]
    assert decide(ok=False, results=[], top1=None, cited=False) == "unavailable"
    assert decide(ok=True, results=[], top1=None, cited=True) == "not_found"
    assert decide(ok=True, results=one, top1=0.39, cited=True) == "uncertain"
    assert decide(ok=True, results=one, top1=0.40, cited=True) == "answer"
    assert decide(ok=True, results=one, top1=0.90, cited=False) == "uncertain"


@pytest.mark.parametrize(
    ("search", "expected_decision", "llm_called"),
    [
        (_search(ok=False, error_kind="embedding_unavailable"), "unavailable", False),
        (_search(ok=True), "not_found", False),
        (_search(_item("c1", 0.39, "one")), "not_found", False),
    ],
)
def test_ask_rag_decision_paths(
    search: dict[str, Any],
    expected_decision: str,
    llm_called: bool,
) -> None:
    calls: list[dict[str, Any]] = []

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return search

    result = asyncio.run(
        ask_rag("вопрос", "rag", llm_call=_llm("ответ [1]", calls), search_fn=search_fn)
    )
    assert result["decision"] == expected_decision
    assert bool(calls) is llm_called
    if expected_decision == "unavailable":
        assert result["retrieval"]["state"] == "error"
        assert result["retrieval"]["error_kind"] == "embedding_unavailable"
        assert "не задан OPENAI_API_KEY" in result["answer"]
        assert result["sources"] == []


def test_ask_rag_calls_llm_once_for_valid_and_invalid_reference() -> None:
    results = [_item("c1", 0.9, "one"), _item("c2", 0.8, "two")]

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(*results)

    for content in ("ответ [1]", "ответ [9]"):
        calls: list[dict[str, Any]] = []
        asyncio.run(
            ask_rag("вопрос", "rag", llm_call=_llm(content, calls), search_fn=search_fn)
        )
        assert len(calls) == 1


def test_no_rag_does_not_search() -> None:
    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("в no_rag поиск не вызывается")

    result = asyncio.run(
        ask_rag("вопрос", "no_rag", llm_call=_llm("ответ из памяти"), search_fn=search_fn)
    )
    assert result["decision"] == "answer"
    assert result["retrieval"] is None
    assert result["sources"] == []
    assert result["citations_valid"] is False


# --- моды и изоляция -------------------------------------------------------


def test_modes_isolated_in_messages_and_no_tools() -> None:
    calls: list[dict[str, Any]] = []

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(_item("c1", 0.9, "текст"))

    asyncio.run(
        ask_rag("вопрос", "rag", llm_call=_llm("ответ [1]", calls), search_fn=search_fn)
    )
    asyncio.run(
        ask_rag("вопрос", "no_rag", llm_call=_llm("ответ", calls), search_fn=search_fn)
    )
    rag_call, no_rag_call = calls
    assert "[1] source=docs/a.md" in rag_call["messages"][1]["content"]
    assert "[1] source=docs/a.md" not in no_rag_call["messages"][1]["content"]
    assert RAG_CONTEXT_RULES in rag_call["messages"][0]["content"]
    assert RAG_CONTEXT_RULES not in no_rag_call["messages"][0]["content"]
    for call in calls:
        assert "tools" not in call
        assert call["temperature"] == 0.2


def test_stateless_request_creates_no_session_or_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.session_store.AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr("app.config.PROFILE_DIR", tmp_path / "profiles")

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(_item("c1", 0.9, "текст"))

    asyncio.run(
        ask_rag("вопрос", "rag", llm_call=_llm("ответ [1]"), search_fn=search_fn)
    )
    asyncio.run(
        ask_rag("вопрос", "no_rag", llm_call=_llm("ответ"), search_fn=search_fn)
    )
    assert not (tmp_path / "sessions").exists()
    assert not (tmp_path / "profiles").exists()


# --- теневая выдача и журнал ----------------------------------------------


def test_shadow_uses_k10_threshold0_and_does_not_change_answer() -> None:
    results = [_item(f"c{i}", 0.9 - i / 100, f"text{i}") for i in range(5)]
    shadow_items = [_item(f"s{i}", 0.8 - i / 100, f"shadow{i}") for i in range(10)]
    shadow_calls: list[dict[str, Any]] = []

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(*results)

    async def shadow_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        shadow_calls.append(kwargs)
        return _search(*shadow_items)

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("ответ [1]"),
            search_fn=search_fn,
            shadow_fn=shadow_fn,
            with_shadow=True,
            include_text=True,
        )
    )
    assert shadow_calls == [{"k": 10, "threshold": 0.0, "strategy": "structural"}]
    assert len(result["retrieval"]["results"]) == 5
    assert len(result["shadow"]) == 10
    # День 24: ссылки без цитат не дают answer.
    assert result["decision"] == "uncertain"
    assert result["quotes"] == []
    assert result["shadow"][0]["score"] >= result["shadow"][1]["score"]


def test_fact_in_top5_and_shadow_and_false_accept_on_synthetic() -> None:
    question = {
        "id": "q01",
        "type": "needle",
        "expected": ["нужная строка"],
        "sources": [],
    }

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(_item("c1", 0.9, "без факта"))

    async def shadow_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(_item("s1", 0.5, "тут есть нужная строка"))

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("ответ [1]"),
            search_fn=search_fn,
            shadow_fn=shadow_fn,
            with_shadow=True,
            include_text=True,
        )
    )
    row = e1_row("run", question, "rag", result, _info())
    assert row["fact_in_top5"] is False
    assert row["fact_in_shadow"] is True
    assert row["false_accept"] is False

    control = {"id": "q09", "type": "control", "expected": [], "sources": []}

    async def empty_search(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(ok=True)

    async def false_accept_shadow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _search(_item("s1", 0.30, "kubernetes"))

    control_result = asyncio.run(
        ask_rag(
            "kubernetes helm",
            "rag",
            llm_call=_llm("ответ"),
            search_fn=empty_search,
            shadow_fn=false_accept_shadow,
            with_shadow=True,
        )
    )
    control_row = e1_row("run", control, "rag", control_result, _info())
    assert control_result["decision"] == "not_found"
    assert control_row["false_accept"] is True


def test_fact_present_all_and_alternative() -> None:
    assert fact_present([{"text": "alpha beta"}], ["alpha", "beta"]) is True
    assert fact_present([{"text": "alpha"}], ["alpha", "beta"]) is False
    assert fact_present([{"text": "alpha"}], ["alpha", "beta"], any_of=True) is True
    assert fact_present([{"text": "alpha"}], ["gamma"], any_of=True) is False
    assert fact_present([{"text": "alpha"}], []) is False


# --- анкета и запрещённые имена -------------------------------------------


def test_eval_questions_parse_and_composition() -> None:
    questions, _approved = load_questions()
    validate_questions(questions)
    assert len(questions) == 10
    assert all(item["question"] for item in questions)
    assert all(item["expected"] for item in questions if not item["type"].startswith("control"))


def test_index_has_no_anketa_block_or_hint() -> None:
    text = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="anketa"' not in text
    assert "setAnketaOpen" not in text
    assert "Новый чат без профиля открывает анкету." not in text
    assert "Пропуск ставит обычный профиль." not in text
    assert "Если реплика спорит с записанным" in text


def test_forbidden_anketa_names_absent_from_python_code() -> None:
    save = "save_" + "anketa"
    schema = "Anketa" + "Body"
    fill = "fill_" + "anketa"
    for folder in ("app", "tests", "video"):
        for path in (ROOT / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for name in (save, schema, fill):
                assert name not in text, f"{name} остался в {path}"
