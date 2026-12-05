"""День 23: матрица 104 строки, A/B 26, sensitivity и отчёт по журналу."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from typing import Any

import pytest

from app import config, day23_eval

pytestmark = pytest.mark.unit

QUESTIONS = day23_eval.load_questions()


def _item(
    chunk_id: str,
    text: str,
    score: float | None,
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
    }


class FakeReranker:
    def __init__(self) -> None:
        self.calls: list[int] = []

    def score_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        self.calls.append(len(pairs))
        logits = [2.0, 2.0, 2.0, 0.0, -2.0]
        scores = []
        for index in range(len(pairs)):
            logit = logits[index] if index < len(logits) else -2.0
            scores.append(round(1.0 / (1.0 + math.exp(-logit)), 6))
        return {
            "scores": scores,
            "truncated": 0,
            "max_tokens": 12,
            "score_ms": 1,
            "load_ms": 0,
        }

    def meta(self) -> dict[str, Any]:
        return {
            "model": "fake-cross-encoder",
            "max_length": 384,
            "batch": 20,
            "threads": 8,
            "device": "cpu",
            "torch": "2.15.0",
            "transformers": "5.22.2",
            "cache": "data/day23/hf-cache",
        }


def _facts() -> dict[str, list[str]]:
    return {str(item["question"]): list(item.get("expected_facts") or []) for item in QUESTIONS}


def _dense_factory(calls: list[dict[str, Any]]) -> Any:
    facts = _facts()

    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        calls.append({"query": query, "index": index_version, "limit": limit})
        expected = facts.get(query, [])
        rows = []
        for index in range(limit):
            text = (
                " ".join(expected) + f" chunk {index}"
                if index == 0 and expected
                else f"noise chunk {index}"
            )
            rows.append(_item(f"{index_version[0]}{index:02d}", text, round(0.95 - index * 0.01, 6)))
        return {
            "ok": True,
            "index_version": index_version,
            "limit": limit,
            "results": rows,
            "corpus_hash": "corpus-test",
            "index_hash": f"idx-{index_version}",
        }

    return dense


def _lexical_factory(calls: list[dict[str, Any]]) -> Any:
    facts = _facts()

    def lexical(
        query: str, *, index_version: str, limit: int, db_path: Any = None
    ) -> dict[str, Any]:
        calls.append({"query": query, "index": index_version, "limit": limit})
        expected = facts.get(query, [])
        rows = []
        for index in range(limit):
            text = (
                " ".join(expected) + f" lexical {index}"
                if index == 0 and expected
                else f"noise lexical {index}"
            )
            rows.append(_item(f"l{index:02d}", text, -1.0 - index))
        return {"ok": True, "results": rows, "empty_query": False}

    return lexical


def _llm(questions: list[dict[str, Any]]) -> tuple[Any, list[dict[str, Any]]]:
    # rewrite (13) + перевод для vector_filter (13): один вызов на вопрос.
    queue = list(questions) * 2
    calls: list[dict[str, Any]] = []
    from app.day23_rewrite import required_tokens

    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        calls.append({"messages": messages, **kwargs})
        question = queue.pop(0)
        tokens = required_tokens(str(question["question"]))
        content = "translate " + " ".join(tokens) if tokens else "translate query"
        return {
            "model": "fake-deepseek",
            "choices": [{"message": {"content": json.dumps([content], ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    return call, calls


def _run(tmp_path: Path) -> dict[str, Any]:
    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []
    reranker = FakeReranker()
    llm, llm_calls = _llm(QUESTIONS)
    kwargs = {
        "run_dir": tmp_path / "run",
        "rewrite_dir": tmp_path / "rewrite",
        "dense_fn": _dense_factory(dense_calls),
        "lexical_fn": _lexical_factory(lexical_calls),
        "reranker": reranker,
        "llm_call": llm,
        "rewrite_vocabulary": frozenset(),
        "verbose": False,
    }
    result = asyncio.run(day23_eval.run_matrix("test-1", **kwargs))
    result["dense_calls"] = dense_calls
    result["lexical_calls"] = lexical_calls
    result["reranker"] = reranker
    result["llm_calls"] = llm_calls
    return result


@pytest.fixture(scope="module")
def matrix(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _run(tmp_path_factory.mktemp("day23"))


def test_questions_are_13_and_split(matrix: dict[str, Any]) -> None:
    assert len(QUESTIONS) == 13
    assert [item["qid"] for item in QUESTIONS if item["set"] == "main"] == [
        f"q{index:02d}" for index in range(1, 11)
    ]
    assert [item["qid"] for item in QUESTIONS if item["set"] == "token"] == [
        "t01",
        "t02",
        "t03",
    ]
    assert {item["qid"] for item in QUESTIONS if item["control"]} == {"q09", "q10"}
    for item in QUESTIONS:
        if item["set"] == "token":
            assert item["source"] and item["section"] and item["expected_facts"]


def test_matrix_has_104_rows_and_26_ab_rows(matrix: dict[str, Any]) -> None:
    rows = matrix["rows"]
    ab_rows = matrix["ab_rows"]
    assert len(rows) == 104
    assert len(ab_rows) == 26
    counts: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row["variant"], row["index_version"])
        counts[key] = counts.get(key, 0) + 1
    assert len(counts) == 8
    assert set(counts.values()) == {13}
    assert all(row["k_before"] == 20 and row["k_after"] == 5 for row in rows)
    assert {row["quotas"]["dense"] for row in rows} == {10, 20}
    assert {row["quotas"]["lexical"] for row in rows} == {0, 10}
    assert {row["index_version"] for row in rows} == {"fixed", "structural"}
    assert {row["set"] for row in rows} == {"main", "token"}


def test_journal_files_are_written_without_answer_or_usage(matrix: dict[str, Any]) -> None:
    main_path = Path(matrix["path"])
    ab_path = Path(matrix["ab_path"])
    assert main_path.is_file() and ab_path.is_file()
    lines = main_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 104
    assert len(ab_path.read_text(encoding="utf-8").strip().splitlines()) == 26
    for line in lines[:5]:
        row = json.loads(line)
        for forbidden in ("answer", "usage", "citations", "text"):
            assert forbidden not in row
        assert row["run_id"] == "test-1"
        assert row["corpus_hash"] == "corpus-test"
        assert row["index_hash"] in {"idx-fixed", "idx-structural"}

    all_rows = [json.loads(line) for line in lines]
    vf = next(
        row
        for row in all_rows
        if row["variant"] == "vector_filter" and row["qid"] == "q01"
    )
    assert vf["rewrite"]["used"] is False
    assert vf["rerank_query"] and vf["rerank_query_source"] == "translation"
    assert vf["rerank_score_ms"] == 1
    hr = next(
        row
        for row in all_rows
        if row["variant"] == "hybrid_rewrite" and row["qid"] == "q01"
    )
    assert hr["rerank_query_source"] == "rewrite"
    ab_first = json.loads(ab_path.read_text(encoding="utf-8").splitlines()[0])
    assert ab_first["rerank_query_source"] == "original"
    rewrite_log = Path(matrix["path"]).parent.parent / "rewrite" / "test-1.jsonl"
    assert len(rewrite_log.read_text(encoding="utf-8").strip().splitlines()) == 13


def test_rerank_calls_and_rewrite_reuse(matrix: dict[str, Any]) -> None:
    rerank_rows = [
        row for row in matrix["rows"] if row["variant"] in {"vector_filter", "hybrid_rewrite"}
    ]
    assert len(rerank_rows) == 52
    assert all(row["reranked"] == 20 for row in rerank_rows)
    assert len(matrix["reranker"].calls) == 52 + 26  # A/B тоже реранкает
    assert all(call == 20 for call in matrix["reranker"].calls)

    rewritten = [row for row in matrix["rows"] if row["variant"] == "hybrid_rewrite"]
    assert all(row["rewrite"]["used"] is True for row in rewritten)
    assert all(row["rewrite"]["validation"] is True for row in rewritten)
    assert all(row["rerank_query_source"] == "rewrite" for row in rewritten)
    translated = [row for row in matrix["rows"] if row["variant"] == "vector_filter"]
    assert len(translated) == 26
    assert all(row["rewrite"]["used"] is False for row in translated)
    assert all(row["rerank_query_source"] == "translation" for row in translated)
    assert all(row["rerank_query"] for row in translated)
    assert all(row["rewrite"]["used"] is False for row in matrix["ab_rows"])
    assert all(row["rerank_query_source"] == "original" for row in matrix["ab_rows"])
    assert len(matrix["llm_calls"]) == 26  # 13 rewrite + 13 переводов, не на индекс
    assert len(matrix["dense_calls"]) == 104 + 26


def test_metrics_are_computed_from_results(matrix: dict[str, Any]) -> None:
    fact_rows = [
        row
        for row in matrix["rows"]
        if not row["control"]
        and row["set"] == "main"
        and row["variant"] == "vector"
        and row["index_version"] == "structural"
    ]
    assert len(fact_rows) == 8
    assert all(row["fact_in_pool"] for row in fact_rows)
    assert all(row["fact_in_results"] for row in fact_rows)
    assert all(row["hit@1"] for row in fact_rows)
    assert all(row["mrr_rank"] == 1 for row in fact_rows)
    assert all(row["garbage"] == 4 for row in fact_rows)  # top-5: 1 факт + 4 мусора
    assert all(row["context_chars"] > 0 for row in fact_rows)

    controls = [
        row
        for row in matrix["rows"]
        if row["control"] and row["variant"] == "vector"
    ]
    assert len(controls) == 4  # q09/q10 × fixed/structural
    assert all(row["false_accept"] is True for row in controls)
    assert all(row["garbage"] == row["returned"] for row in controls)
    assert all(row["fact_in_results"] is False for row in controls)


def test_sensitivity_recomputes_from_cached_scores(matrix: dict[str, Any]) -> None:
    row = next(
        item
        for item in matrix["rows"]
        if item["variant"] == "vector_filter"
        and item["index_version"] == "structural"
        and item["qid"] == "q01"
    )
    low = day23_eval.sensitivity_for_row(row, 0.3, expected=row["expected"])
    main = day23_eval.sensitivity_for_row(row, 0.5, expected=row["expected"])
    high = day23_eval.sensitivity_for_row(row, 0.7, expected=row["expected"])
    assert low["returned"] >= main["returned"] >= high["returned"]
    assert low["returned"] > high["returned"]
    assert main["returned"] == row["returned"]
    assert main["fact"] == row["fact_in_results"]
    assert all(item["rerank_score"] >= 0.5 for item in row["rerank_scores"] if item["passed"])


def test_budget_metrics_variable_k() -> None:
    row = {
        "ok": True,
        "results": [
            {"chars": 2500, "facts": ["f"]},
            {"chars": 1000, "facts": []},
            {"chars": 100, "facts": ["f"]},
        ],
    }
    metric = day23_eval.budget_metrics(row, ["f"], budget=3000)
    assert metric["returned"] == 1
    assert metric["chars"] == 2500
    assert metric["fact"] is True
    assert metric["garbage"] == 0


def test_budget_metrics_uses_pool_beyond_top_k() -> None:
    """Равный бюджет добирает кандидатов за пределами top-5 из pool."""
    pool = [
        {"chunk_id": f"c{index}", "chars": 400, "facts": ["f"] if index == 6 else []}
        for index in range(10)
    ]
    row = {
        "ok": True,
        "pool": pool,
        "results": [
            {"chunk_id": f"c{index}", "chars": 400, "facts": ["f"] if index == 6 else []}
            for index in range(5)
        ],
    }
    metric = day23_eval.budget_metrics(row, ["f"], budget=3000)
    assert metric["returned"] == 7
    assert metric["chars"] == 2800
    assert metric["fact"] is True
    assert metric["garbage"] == 6


def test_budget_metrics_prefers_cached_rerank_order() -> None:
    """Для реранк-варианта порядок — rerank_score, а не RRF/pool."""
    row = {
        "ok": True,
        "pool": [{"chunk_id": "p1", "chars": 400, "facts": ["f"]}],
        "rerank_scores": [
            {"chunk_id": "r2", "rerank_score": 0.2, "chars": 400, "facts": []},
            {"chunk_id": "r1", "rerank_score": 0.9, "chars": 400, "facts": ["f"]},
        ],
        "results": [{"chunk_id": "r1", "chars": 400, "facts": ["f"]}],
    }
    metric = day23_eval.budget_metrics(row, ["f"], budget=3000)
    assert metric["returned"] == 2
    assert metric["fact"] is True


def test_report_is_written_and_matches_journal(matrix: dict[str, Any], tmp_path: Path) -> None:
    report = tmp_path / "rag-eval.md"
    path = day23_eval.write_report(
        "test-1",
        rows=matrix["rows"],
        ab_rows=matrix["ab_rows"],
        report_path=report,
    )
    assert path == report
    text = report.read_text(encoding="utf-8")
    for marker in (
        "run_id: test-1",
        "## 2. Основная матрица",
        "## 4. Rewrite A/B",
        "## 5. Sensitivity",
        "## 7. Chunking",
        "## 9. Ограничения",
        "на этом наборе",
        "104",
        "26",
        "52",
    ):
        assert marker in text
    # 80 основных + 24 token строк в таблицах, у каждой строки qid.
    assert text.count("| q01 |") >= 3
    assert "| t01 |" in text
    # Сводка по типам включает отдельную категорию token set.
    assert "| token |" in text
    # Метаданные — из первой rerank-строки, а не из vector.
    assert "torch = 2.15.0" in text
    assert "transformers = 5.22.2" in text
    assert "cache = `data/day23/hf-cache`" in text
    # Фактические пары из журнала, не жёсткие 20/1040.
    assert "1040 пар" in text
    assert "каждый — 20 пар" not in text
    assert "forward медиана ms" in text
    assert "rerank_load_ms" in text

    # Отчёт другого run_id не перезаписывается без --force.
    with pytest.raises(SystemExit):
        day23_eval.write_report(
            "other-run",
            rows=matrix["rows"],
            ab_rows=matrix["ab_rows"],
            report_path=report,
        )
    forced = day23_eval.write_report(
        "other-run",
        rows=matrix["rows"],
        ab_rows=matrix["ab_rows"],
        report_path=report,
        force=True,
    )
    assert "run_id: other-run" in forced.read_text(encoding="utf-8")


def test_run_matrix_refuses_existing_run_id(matrix: dict[str, Any]) -> None:
    with pytest.raises(SystemExit):
        asyncio.run(
            day23_eval.run_matrix(
                "test-1",
                run_dir=Path(matrix["path"]).parent,
                rewrite_dir=Path(matrix["path"]).parent / "rewrite",
                verbose=False,
            )
        )


def test_rerank_pair_stats_counts_actual_pairs() -> None:
    rows = [
        {"variant": "vector_filter", "ok": True, "reranked": 20} for _ in range(26)
    ]
    rows += [
        {"variant": "hybrid_rewrite", "ok": True, "reranked": value}
        for value in [16] * 23 + [17] * 3
    ]
    stats = day23_eval.rerank_pair_stats(rows)
    assert stats["variants"]["vector_filter"]["pairs"] == 520
    assert stats["variants"]["hybrid_rewrite"]["pairs"] == 419
    assert stats["total"] == 939


def test_latency_table_separates_forward_and_load() -> None:
    rows = [
        {
            "variant": "vector_filter",
            "index_version": "fixed",
            "latency_ms": 12000,
            "reranked": 20,
            "rerank_score_ms": 2600,
            "rerank_load_ms": 9053,
        },
        {
            "variant": "vector_filter",
            "index_version": "fixed",
            "latency_ms": 3000,
            "reranked": 20,
            "rerank_score_ms": 2700,
            "rerank_load_ms": 0,
        },
    ]
    text = "\n".join(day23_eval._latency_table(rows))
    assert "forward медиана ms" in text
    assert "| 2650 | 2700 | 9053 |" in text  # forward без загрузки
    assert day23_eval._max_rerank_load_ms(rows) == 9053


def test_report_without_rerank_rows_uses_na(matrix: dict[str, Any], tmp_path: Path) -> None:
    rows = [row for row in matrix["rows"] if row["variant"] == "vector"]
    report = tmp_path / "rag-eval.md"
    day23_eval.write_report(
        "no-rerank",
        rows=rows,
        ab_rows=[],
        report_path=report,
    )
    text = report.read_text(encoding="utf-8")
    assert "torch = n/a" in text
    assert "cache = n/a" in text
    assert "rerank-строк нет" in text


def test_write_jsonl_is_append_only(tmp_path: Path) -> None:
    path = tmp_path / "run.jsonl"
    day23_eval.write_jsonl(path, [{"a": 1}])
    with pytest.raises(SystemExit):
        day23_eval.write_jsonl(path, [{"a": 2}])


def test_aggregate_counts_match_manual(matrix: dict[str, Any]) -> None:
    questions = day23_eval.question_map(QUESTIONS)
    item = day23_eval.aggregate(
        matrix["rows"],
        questions,
        variant="hybrid_rewrite",
        index_version="structural",
        dataset="main",
    )
    assert item["rows"] == 10
    assert item["facts"] == 8
    assert 0 <= item["recall_after"] <= 8
    assert item["returned"] > 0
    assert item["garbage_rate"] == pytest.approx(item["garbage"] / item["returned"])


def test_chunking_verdict_is_qualified(matrix: dict[str, Any]) -> None:
    questions = day23_eval.question_map(QUESTIONS)
    verdict = day23_eval.chunking_verdict(matrix["rows"], questions)
    assert "на этом наборе" in verdict
    assert "3 000" in verdict or "безусловного" in verdict


def _chunking_rows(
    spec: dict[str, tuple[bool, int, bool, int]]
) -> list[dict[str, Any]]:
    """Одна строка на variant/index: (fixed fact, fixed garbage, structural fact, structural garbage)."""
    rows: list[dict[str, Any]] = []
    for variant, (ff, fg, sf, sg) in spec.items():
        for version, fact, garbage in (
            ("fixed", ff, fg),
            ("structural", sf, sg),
        ):
            rows.append(
                {
                    "qid": "q01",
                    "set": "main",
                    "variant": variant,
                    "index_version": version,
                    "ok": True,
                    "control": False,
                    "fact": fact,
                    "garbage": garbage,
                }
            )
    return rows


def _patch_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(row: dict[str, Any], expected: list[str], budget: int = 3000) -> dict[str, Any]:
        return {
            "fact": bool(row["fact"]),
            "garbage": int(row["garbage"]),
            "returned": 10,
            "garbage_rate": int(row["garbage"]) / 10,
            "chars": 3000,
        }

    monkeypatch.setattr(day23_eval, "budget_metrics", fake)


def _classes(monkeypatch: pytest.MonkeyPatch, spec: dict[str, tuple[bool, int, bool, int]]) -> dict[str, str]:
    _patch_budget(monkeypatch)
    return day23_eval.chunking_classes(_chunking_rows(spec), {})


def test_chunking_classes_all_fixed(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = {"vector": (True, 1, True, 2), "vector_filter": (True, 1, True, 2), "hybrid": (True, 1, True, 2), "hybrid_rewrite": (True, 1, True, 2)}
    assert set(_classes(monkeypatch, spec).values()) == {"fixed"}


def test_chunking_classes_all_structural(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = {"vector": (True, 2, True, 1), "vector_filter": (True, 2, True, 1), "hybrid": (True, 2, True, 1), "hybrid_rewrite": (True, 2, True, 1)}
    assert set(_classes(monkeypatch, spec).values()) == {"structural"}


def test_chunking_classes_mixed_and_one_fixed_is_no_winner(monkeypatch: pytest.MonkeyPatch) -> None:
    # vector: fixed доминирует; остальные варианты — равенство (mixed).
    spec = {
        "vector": (True, 1, True, 2),
        "vector_filter": (True, 1, True, 1),
        "hybrid": (True, 1, True, 1),
        "hybrid_rewrite": (True, 1, True, 1),
    }
    classes = _classes(monkeypatch, spec)
    assert classes == {
        "vector": "fixed",
        "vector_filter": "mixed",
        "hybrid": "mixed",
        "hybrid_rewrite": "mixed",
    }
    verdict = day23_eval.chunking_verdict(_chunking_rows(spec), {})
    assert "безусловного победителя нет" in verdict
    assert "`vector`" in verdict and "mixed" in verdict


def test_chunking_classes_all_mixed_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = {variant: (True, 1, True, 1) for variant in ("vector", "vector_filter", "hybrid", "hybrid_rewrite")}
    assert set(_classes(monkeypatch, spec).values()) == {"mixed"}
    assert "безусловного победителя нет" in day23_eval.chunking_verdict(_chunking_rows(spec), {})


def test_controls_table_has_top1_and_false_accept(matrix: dict[str, Any]) -> None:
    lines = day23_eval._controls_table(matrix["rows"])
    controls = [line for line in lines if "| q09 |" in line or "| q10 |" in line]
    assert len(controls) == 16  # q09/q10 × 4 варианта × 2 индекса
    assert all("да" in line for line in controls)


def test_rewrite_stats_reads_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(day23_eval, "REWRITE_DIR", tmp_path)
    log = tmp_path / "r.jsonl"
    log.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in (
                {"latency_ms": 100, "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}},
                {"latency_ms": 300, "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}, "rejected": True, "forced": ["X"]},
            )
        ),
        encoding="utf-8",
    )
    stats = day23_eval.rewrite_stats("r")
    assert stats is not None
    assert stats["count"] == 2
    assert stats["median_ms"] == 200
    assert stats["total_tokens"] == 8
    assert stats["rejected"] == 1
    assert stats["forced"] == 1
    assert day23_eval.rewrite_stats("missing") is None
