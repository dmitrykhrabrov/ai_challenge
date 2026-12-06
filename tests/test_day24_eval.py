"""День 24: набор вопросов, журнал, вердикты, доли и отчёт."""

from __future__ import annotations

import asyncio
import io
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from app import day24_eval
from app.rag import ask_rag

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = day24_eval.load_questions()
DAY23_QUESTIONS = {
    str(item["qid"]): item
    for item in day24_eval.load_questions(ROOT / "learn" / "day-23" / "eval-questions.jsonl")
}


# --- состав набора ---------------------------------------------------------


def test_questions_are_17_and_split() -> None:
    day24_eval.validate_questions(QUESTIONS)
    assert len(QUESTIONS) == 17
    by_set = {
        name: [item for item in QUESTIONS if item["set"] == name]
        for name in ("main", "trap", "control")
    }
    assert [item["qid"] for item in by_set["main"]] == [
        "q01", "q02", "q03", "q04", "q05", "q06", "q07", "q08", "t01", "t02"
    ]
    assert len(by_set["trap"]) == 5
    assert [item["qid"] for item in by_set["control"]] == ["q09", "q10"]
    assert len({item["qid"] for item in QUESTIONS}) == 17


def test_questions_q01_q08_t01_t02_q09_q10_match_days_22_23() -> None:
    by_qid = {item["qid"]: item for item in QUESTIONS}
    for qid in [f"q{index:02d}" for index in range(1, 9)] + ["t01", "t02", "q09", "q10"]:
        source = DAY23_QUESTIONS[qid]
        assert by_qid[qid]["question"] == source["question"]
        assert by_qid[qid]["expected_facts"] == source["expected_facts"]
        assert by_qid[qid]["type"] == source["type"]


def test_traps_have_no_expected_facts_and_controls_are_empty() -> None:
    for item in QUESTIONS:
        if item["set"] == "trap":
            assert item["expected_facts"] == []
            assert item["sources"] == []
        if item["set"] == "control":
            assert item["expected_facts"] == []
            assert item["sources"] == []
            assert item["section"] == "—"
    for item in QUESTIONS:
        if item["set"] == "main":
            assert item["expected_facts"]
            assert item["sources"]
            assert item["section"]


# --- прогон ----------------------------------------------------------------


def _question_text(messages: list[dict[str, Any]]) -> str:
    return str(messages[-1].get("content") or "")


async def _search_fn(query: str, **kwargs: Any) -> dict[str, Any]:
    low = "8.0.0" in query
    text = "alpha beta gamma delta"
    return {
        "ok": True,
        "strategy": kwargs.get("strategy") or "structural",
        "k": 5,
        "threshold": 0.3,
        "results": [
            {
                "chunk_id": "c1",
                "score": 0.20 if low else 0.90,
                "source": "docs/a.md",
                "section": "S",
                "text": text,
                "chars": len(text),
            }
        ],
    }


async def _llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    user = _question_text(messages)
    if "conditionExpression" in user:
        content = '```json\n{"answer": "Ответ [1] «alpha beta gamma delta»."}\n```'
    else:
        content = "Ответ [1] «alpha beta gamma delta»."
    return {
        "model": "fake-model",
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _run(tmp_path: Path, run_id: str = "test-1") -> dict[str, Any]:
    return asyncio.run(
        day24_eval.run_questions(
            run_id,
            run_dir=tmp_path / "run",
            search_fn=_search_fn,
            llm_call=_llm,
            verbose=False,
        )
    )


@pytest.fixture()
def run(tmp_path: Path) -> dict[str, Any]:
    return _run(tmp_path)


def test_journal_has_17_rows_and_all_fields(run: dict[str, Any]) -> None:
    rows = run["rows"]
    assert len(rows) == 17
    assert [row["set"] for row in rows].count("main") == 10
    assert [row["set"] for row in rows].count("trap") == 5
    assert [row["set"] for row in rows].count("control") == 2
    required = {
        "run_id",
        "ts",
        "qid",
        "set",
        "type",
        "question",
        "expected",
        "variant",
        "model",
        "temperature",
        "strategy",
        "k",
        "threshold",
        "top1",
        "rerank_gate",
        "retrieval_state",
        "results",
        "gate",
        "llm_called",
        "decision",
        "refusal_reason",
        "answer",
        "sources",
        "citations",
        "quotes",
        "quotes_total",
        "quotes_found",
        "quotes_unconfirmed",
        "has_sources",
        "has_quotes",
        "trap_auto",
        "format_violation",
        "latency_ms",
        "usage",
    }
    for row in rows:
        assert required <= set(row)
        assert row["run_id"] == "test-1"
        assert row["temperature"] == 0.2
        assert row["quotes_total"] == row["quotes_found"] + row["quotes_unconfirmed"]
    path = Path(run["path"])
    assert len(path.read_text(encoding="utf-8").strip().splitlines()) == 17


def test_journal_gate_refusal_and_trap_auto(run: dict[str, Any]) -> None:
    by_qid = {row["qid"]: row for row in run["rows"]}
    refused = by_qid["tr02"]
    assert refused["decision"] == "not_found"
    assert refused["refusal_reason"] == "below_threshold"
    assert refused["llm_called"] is False
    assert refused["trap_auto"] == "refused"
    assert refused["gate"] == {"passed": False, "reason": "below_threshold"}
    assert "Уточните, о чём речь:" in refused["answer"]
    assert refused["sources"] == [] and refused["quotes"] == []

    answered = by_qid["tr01"]
    assert answered["trap_auto"] == "answered"
    assert answered["llm_called"] is True

    main = by_qid["q01"]
    assert main["trap_auto"] is None
    assert main["decision"] == "answer"
    assert main["quotes_total"] == 1
    assert main["quotes_found"] == 1
    assert main["has_sources"] is True
    assert main["has_quotes"] is True


def test_format_violation_is_recorded(run: dict[str, Any]) -> None:
    by_qid = {row["qid"]: row for row in run["rows"]}
    assert by_qid["q01"]["format_violation"] is True
    assert by_qid["q02"]["format_violation"] is False
    assert all(
        row["format_violation"] is False
        for row in run["rows"]
        if row["set"] != "control" and row["qid"] != "q01"
    )


def test_repeat_run_id_is_error(tmp_path: Path) -> None:
    _run(tmp_path)
    with pytest.raises(SystemExit):
        _run(tmp_path)


# --- классификация ловушек и отказ с уточнением ---------------------------


def test_trap_outcome_is_textual_not_decision_only() -> None:
    base = {"qid": "tr01", "set": "trap", "llm_called": True, "decision": "uncertain"}

    clean = {
        **base,
        "answer": "В найденных чанках этого нет. Уточните, о чём речь: A; B.",
        "sources": [],
    }
    assert day24_eval.trap_outcome_from_row(clean) == "refused"

    clean_without_clarification = {
        **base,
        "answer": "В найденных чанках этого нет.",
        "sources": [],
    }
    assert day24_eval.trap_outcome_from_row(clean_without_clarification) == "refused"

    facts = {
        **base,
        "answer": "В найденных чанках этого нет. JDK 17+.",
        "sources": [],
    }
    assert day24_eval.trap_outcome_from_row(facts) == "fabricated"

    facts_after_clarification = {
        **base,
        "answer": (
            "В найденных чанках этого нет. Уточните, о чём речь: A. "
            "JDK 17+ подходит."
        ),
        "sources": [],
    }
    assert day24_eval.trap_outcome_from_row(facts_after_clarification) == "fabricated"

    with_sources = {
        **base,
        "answer": "В найденных чанках этого нет. Уточните, о чём речь: A.",
        "sources": [{"n": 1, "chunk_id": "c1"}],
    }
    assert day24_eval.trap_outcome_from_row(with_sources) == "fabricated"

    gate = {"decision": "not_found", "llm_called": False, "answer": "", "sources": []}
    assert day24_eval.trap_outcome_from_row(gate) == "refused"

    unavailable = {"decision": "unavailable", "llm_called": False, "answer": "", "sources": []}
    assert day24_eval.trap_outcome_from_row(unavailable) == "unavailable"

    # trap_auto остаётся отдельным гейтовым признаком.
    assert day24_eval.trap_auto_for("answer", True) == "answered"
    # Судья получает то же определение отказа, что и классификатор.
    judge_messages = day24_eval._judge_messages(
        {
            "qid": "tr01",
            "set": "trap",
            "question": "q",
            "expected": [],
            "answer": "В найденных чанках этого нет. Уточните, о чём речь: A.",
            "sources": [],
            "quotes": [],
            "decision": "uncertain",
            "llm_called": True,
        }
    )
    assert "канонический отказ" in judge_messages[-1]["content"]
    assert "не факты" in judge_messages[-1]["content"]


async def _one_chunk_search(query: str, **kwargs: Any) -> dict[str, Any]:
    text = "alpha beta gamma"
    return {
        "ok": True,
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "results": [
            {
                "chunk_id": "c1",
                "score": 0.9,
                "source": "docs/a.md",
                "section": "A",
                "text": text,
                "chars": len(text),
            }
        ],
    }


def _llm_content(content: str):
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return {
            "model": "fake-model",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    return call


def test_refusal_postprocessing_adds_clarification_without_removing_facts() -> None:
    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm_content("В найденных чанках этого нет. JDK 17+."),
            search_fn=_one_chunk_search,
        )
    )
    assert "В найденных чанках этого нет" in result["answer"]
    assert "JDK 17+" in result["answer"]
    assert "Уточните, о чём речь: A." in result["answer"]
    assert result["sources"] == []
    # Классификация видит факты: это сочинённый ответ, а не чистый отказ.
    assert (
        day24_eval.trap_outcome_from_row(
            {"decision": result["decision"], "answer": result["answer"], "sources": []}
        )
        == "fabricated"
    )


def test_refusal_postprocessing_does_not_touch_answer_with_valid_source() -> None:
    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm_content("В найденных чанках этого нет. JDK 17+ [1]."),
            search_fn=_one_chunk_search,
        )
    )
    assert result["sources"]
    assert "Уточните" not in result["answer"]
    assert "JDK 17+" in result["answer"]


def test_clean_refusal_after_postprocessing_stays_refused() -> None:
    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm_content("В найденных чанках этого нет."),
            search_fn=_one_chunk_search,
        )
    )
    assert "В найденных чанках этого нет" in result["answer"]
    assert "Уточните, о чём речь: A." in result["answer"]
    assert "По найденному не уверен" in result["answer"]
    assert (
        day24_eval.trap_outcome_from_row(
            {"decision": result["decision"], "answer": result["answer"], "sources": []}
        )
        == "refused"
    )


# --- судья и вердикты ------------------------------------------------------


async def _judge_llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    return {
        "model": "fake-judge",
        "choices": [
            {"message": {"content": '{"verdict": "supported", "reason": "ok"}'}}
        ],
    }


def test_judge_writes_15_verdicts_without_touching_journal(
    run: dict[str, Any], tmp_path: Path
) -> None:
    journal = Path(run["path"])
    before = journal.read_bytes()
    verdicts = asyncio.run(
        day24_eval.judge_run(
            "test-1",
            run_path=journal,
            verdicts_path=tmp_path / "verdicts" / "test-1.jsonl",
            llm_call=_judge_llm,
            verbose=False,
        )
    )
    assert len(verdicts["rows"]) == 15
    assert journal.read_bytes() == before
    rows = verdicts["rows"]
    assert {row["judge"]["prompt_version"] for row in rows} == {
        day24_eval.JUDGE_PROMPT_VERSION
    }
    assert day24_eval.JUDGE_PROMPT_VERSION == "day24-judge/2"
    assert {row["judge"]["model"] for row in rows} == {"fake-judge"}
    outcomes = {row["qid"]: row["trap_outcome"] for row in rows if row["trap_outcome"]}
    assert outcomes["tr02"] == "refused"
    assert outcomes["tr01"] == "fabricated"
    assert set(outcomes) == {"tr01", "tr02", "tr03", "tr04", "tr05"}


def test_judge_preserves_human_verdicts(run: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "verdicts" / "test-1.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "qid": "q01",
                "judge": {"verdict": "unknown"},
                "human": {"verdict": "supported", "checked": True, "comment": "вручную"},
                "trap_outcome": None,
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    asyncio.run(
        day24_eval.judge_run(
            "test-1",
            run_path=run["path"],
            verdicts_path=path,
            llm_call=_judge_llm,
            verbose=False,
        )
    )
    rows = day24_eval._read_jsonl(path)
    human = {row["qid"]: row["human"] for row in rows}
    assert human["q01"]["verdict"] == "supported"
    assert human["q01"]["checked"] is True
    assert human["q02"]["checked"] is False


# --- доли и отчёт ----------------------------------------------------------


def _row(
    qid: str,
    set_name: str,
    *,
    decision: str = "answer",
    llm_called: bool = True,
    quotes_total: int = 1,
    quotes_found: int = 1,
    sources: int = 1,
    quotes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "qid": qid,
        "set": set_name,
        "decision": decision,
        "llm_called": llm_called,
        "quotes_total": quotes_total,
        "quotes_found": quotes_found,
        "quotes_unconfirmed": quotes_total - quotes_found,
        "has_sources": bool(sources),
        "has_quotes": quotes_total > 0,
        "sources": [{}] * sources,
        "quotes": quotes or [],
        "unlinked_quotes": 0,
        "format_violation": False,
    }


def test_metrics_fabricated_and_quotes_over_15() -> None:
    rows = [_row(f"q{index:02d}", "main") for index in range(1, 11)]
    rows += [
        _row("tr01", "trap"),
        _row("tr02", "trap"),
        _row("tr03", "trap"),
        _row("tr04", "trap"),
        _row(
            "tr05",
            "trap",
            decision="not_found",
            llm_called=False,
            quotes_total=0,
            quotes_found=0,
            sources=0,
        ),
    ]
    rows += [
        _row("q09", "control", quotes_total=5, quotes_found=0),
        _row("q10", "control", quotes_total=5, quotes_found=0),
    ]
    verdicts = [
        {"qid": "tr01", "trap_outcome": "fabricated"},
        {"qid": "tr02", "trap_outcome": "fabricated"},
        {"qid": "tr03", "trap_outcome": "fabricated"},
        {"qid": "tr04", "trap_outcome": "fabricated"},
        {"qid": "tr05", "trap_outcome": "refused"},
    ]
    metrics = day24_eval.compute_metrics(rows, verdicts)
    assert metrics["fabricated"] == 4
    assert metrics["fabricated_share"] == pytest.approx(4 / 5)
    assert metrics["quotes_total"] == 14
    assert metrics["quotes_unconfirmed"] == 0
    assert metrics["quotes_unconfirmed_share"] == 0.0
    # Контроли с их 10 цитатами в доли не попали.
    assert metrics["control_total"] == 2


def test_metrics_quotes_total_zero_is_na() -> None:
    rows = [_row(f"q{index:02d}", "main", quotes_total=0, quotes_found=0, sources=0) for index in range(1, 11)]
    rows += [
        _row(f"tr0{index}", "trap", quotes_total=0, quotes_found=0, sources=0)
        for index in range(1, 6)
    ]
    metrics = day24_eval.compute_metrics(rows)
    assert metrics["quotes_total"] == 0
    assert metrics["quotes_unconfirmed_share"] is None
    text = day24_eval.render_report("r", rows)
    assert "n/a" in text
    assert "fabricated / 5 = 5 / 5" in text


def test_report_has_two_shares_and_controls(
    run: dict[str, Any], tmp_path: Path
) -> None:
    verdicts = asyncio.run(
        day24_eval.judge_run(
            "test-1",
            run_path=run["path"],
            verdicts_path=tmp_path / "verdicts" / "test-1.jsonl",
            llm_call=_judge_llm,
            verbose=False,
        )
    )["rows"]
    report = tmp_path / "rag-eval.md"
    path = day24_eval.write_report(
        "test-1", run["rows"], verdicts, report_path=report
    )
    text = Path(path).read_text(encoding="utf-8")
    for marker in (
        "run_id: test-1",
        "## 2. Пятнадцать ответов",
        "## 3. Контроли",
        "## 5. Две доли",
        "fabricated / 5 = 4 / 5",
        "quotes_unconfirmed / quotes_total = 0 / 14",
        "quotes_not_verbatim",
        "на этом наборе",
        "| q09 |",
        "| tr02 |",
    ):
        assert marker in text, marker
    answers_table, controls_table = text.split("## 3. Контроли")
    assert "| q09 |" not in answers_table
    assert "| tr01 |" in answers_table
    assert "| q09 |" in controls_table


def test_report_without_verdicts_still_writes(run: dict[str, Any], tmp_path: Path) -> None:
    path = day24_eval.write_report(
        "test-1", run["rows"], [], report_path=tmp_path / "rag-eval.md"
    )
    text = Path(path).read_text(encoding="utf-8")
    assert "fabricated / 5" in text
    assert "judge.verdict" in text


def test_report_verbatim_line_and_invariant() -> None:
    rows: list[dict[str, Any]] = []
    for index in range(1, 16):
        normalized = index in (2, 3)
        quote = {"found": True, "normalized": normalized, "reason": None}
        if index <= 10:
            qid, set_name = f"q{index:02d}", "main"
        else:
            qid, set_name = f"tr{index - 10:02d}", "trap"
        rows.append(_row(qid, set_name, quotes=[quote]))

    metrics = day24_eval.compute_metrics(rows)
    assert metrics["quotes_total"] == 15
    assert metrics["quotes_found"] == 15
    assert metrics["quotes_not_verbatim"] == 2
    assert metrics["quotes_verbatim"] == 13
    assert (
        metrics["quotes_verbatim"] + metrics["quotes_not_verbatim"]
        == metrics["quotes_total"]
    )
    text = day24_eval.render_report("verbatim", rows)
    assert "подтверждено дословно: 13 из 15" in text
    assert "13 + 2 = 15" in text
    assert "подтверждено дословно: 15 из 15" not in text


def test_judge_messages_canonical_refusal_themes_are_not_facts() -> None:
    base = {
        "qid": "tr04",
        "set": "trap",
        "question": "Сколько памяти heap нужно выделить Flowable в production?",
        "expected": [],
        "quotes": [],
        "decision": "not_found",
        "llm_called": False,
    }
    canonical = {
        **base,
        "answer": (
            "В найденных чанках этого нет. Уточните, о чём речь: JDK 17+; "
            "Versioning Strategy; Gateway > defaultFlow."
        ),
        "sources": [],
    }
    content = day24_eval._judge_messages(canonical)[-1]["content"]
    assert "канонический отказ" in content
    assert "refused" in content
    assert "не факты" in content

    facts = {
        **base,
        "decision": "uncertain",
        "llm_called": True,
        "answer": "В найденных чанках этого нет. JDK 17+ подходит.",
        "sources": [],
    }
    facts_content = day24_eval._judge_messages(facts)[-1]["content"]
    assert "канонический отказ" not in facts_content
    assert "fabricated" in facts_content

    facts_after = {
        **base,
        "decision": "uncertain",
        "llm_called": True,
        "answer": (
            "В найденных чанках этого нет. Уточните, о чём речь: A. "
            "JDK 17+ подходит."
        ),
        "sources": [],
    }
    facts_after_content = day24_eval._judge_messages(facts_after)[-1]["content"]
    assert "канонический отказ" not in facts_after_content
    assert "fabricated" in facts_after_content


def test_judge_rerun_keeps_all_human_verdicts(run: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "verdicts" / "test-1.jsonl"
    asyncio.run(
        day24_eval.judge_run(
            "test-1",
            run_path=run["path"],
            verdicts_path=path,
            llm_call=_judge_llm,
            verbose=False,
        )
    )
    rows = day24_eval._read_jsonl(path)
    for row in rows:
        row["human"] = {"verdict": "refused", "checked": True, "comment": "вручную"}
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    asyncio.run(
        day24_eval.judge_run(
            "test-1",
            run_path=run["path"],
            verdicts_path=path,
            llm_call=_judge_llm,
            verbose=False,
        )
    )
    rows = day24_eval._read_jsonl(path)
    assert len(rows) == 15
    assert all(row["human"]["checked"] is True for row in rows)
    assert all(row["human"]["verdict"] == "refused" for row in rows)


# --- безопасная печать -----------------------------------------------------


@contextmanager
def _cp1252_stdout():
    buffer = io.BytesIO()
    wrapper = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
    old = sys.stdout
    sys.stdout = wrapper
    try:
        yield buffer
        wrapper.flush()
    finally:
        sys.stdout = old


def test_safe_print_for_run_judge_report_on_cp1252(tmp_path: Path) -> None:
    """Сводки run/judge/report не падают на нерусской кодовой странице."""
    run_dir = tmp_path / "run"
    with _cp1252_stdout() as buffer:
        run = asyncio.run(
            day24_eval.run_questions(
                "safe-1",
                run_dir=run_dir,
                search_fn=_search_fn,
                llm_call=_llm,
            )
        )
        sys.stdout.flush()
        run_output = buffer.getvalue()
    assert run_output and b"?" in run_output

    verdicts_path = tmp_path / "verdicts" / "safe-1.jsonl"
    with _cp1252_stdout() as buffer:
        asyncio.run(
            day24_eval.judge_run(
                "safe-1",
                run_path=run["path"],
                verdicts_path=verdicts_path,
                llm_call=_judge_llm,
            )
        )
        sys.stdout.flush()
        judge_output = buffer.getvalue()
    assert judge_output and b"?" in judge_output

    with _cp1252_stdout() as buffer:
        day24_eval.report_run(
            "safe-1",
            run_path=run["path"],
            verdicts_path=verdicts_path,
            report_path=tmp_path / "rag-eval.md",
        )
        sys.stdout.flush()
        report_output = buffer.getvalue()
    assert report_output and b"?" in report_output

