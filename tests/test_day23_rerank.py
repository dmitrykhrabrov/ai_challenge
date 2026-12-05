"""День 23: cross-encoder — batch, sigmoid, порог, отказ без fallback."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from app import config, day23_rerank
from app.day23_retrieval import search_variant

pytestmark = pytest.mark.unit


def _candidates(count: int = 20, *, prefix: str = "c") -> list[dict[str, Any]]:
    return [
        {
            "chunk_id": f"{prefix}{index:02d}",
            "score": 0.9 - index * 0.01,
            "source": "docs/a.md",
            "section": "S",
            "text": f"text {index}",
            "chars": len(f"text {index}"),
            "rank": index + 1,
        }
        for index in range(count)
    ]


def _reranker(logits: list[float], **kwargs: Any) -> day23_rerank.CrossEncoderReranker:
    def score(pairs: list[tuple[str, str]]) -> list[float]:
        return logits[: len(pairs)]

    return day23_rerank.CrossEncoderReranker(score_fn=score, **kwargs)


def test_sigmoid_monotonic_and_stable() -> None:
    assert day23_rerank.sigmoid(0.0) == 0.5
    assert 0.0 < day23_rerank.sigmoid(-20) < 0.001
    assert 0.999 < day23_rerank.sigmoid(20) <= 1.0
    assert day23_rerank.sigmoid(2) > day23_rerank.sigmoid(1)


def test_rerank_passage_includes_title_section_and_skips_empty() -> None:
    assert (
        day23_rerank.rerank_passage(
            {"title": "SequenceFlow", "section": "SequenceFlow > conditionExpression", "text": "body"}
        )
        == "SequenceFlow | SequenceFlow > conditionExpression\nbody"
    )
    # пустая section не даёт " | \n"
    assert (
        day23_rerank.rerank_passage({"title": "T", "section": "", "text": "body"})
        == "T\nbody"
    )
    assert day23_rerank.rerank_passage({"title": "", "section": "", "text": "body"}) == "body"
    assert day23_rerank.rerank_passage({"title": "", "section": "S", "text": "body"}) == "S\nbody"


def test_rerank_candidates_sends_context_passage_not_bare_text() -> None:
    seen: list[tuple[str, str]] = []

    class Capture:
        def score_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
            seen.extend(pairs)
            return {
                "scores": [0.9] * len(pairs),
                "truncated": 0,
                "max_tokens": 10,
                "score_ms": 1,
                "load_ms": 0,
            }

        def meta(self) -> dict[str, Any]:
            return {"model": "capture"}

    day23_rerank.rerank_candidates(
        "english query",
        [
            {
                "chunk_id": "c1",
                "title": "SequenceFlow",
                "section": "SequenceFlow > conditionExpression",
                "text": "protected String conditionExpression;",
                "chars": 39,
            }
        ],
        reranker=Capture(),
        threshold=0.5,
        top_k=5,
    )
    assert seen == [
        (
            "english query",
            "SequenceFlow | SequenceFlow > conditionExpression\n"
            "protected String conditionExpression;",
        )
    ]


def test_batch_and_meta_parameters() -> None:
    calls: list[int] = []

    def score(pairs: list[tuple[str, str]]) -> list[float]:
        calls.append(len(pairs))
        return [2.0] * len(pairs)

    reranker = day23_rerank.CrossEncoderReranker(score_fn=score)
    pairs = [("q", f"d{index}") for index in range(25)]
    payload = reranker.score_pairs(pairs)
    assert calls == [20, 5]  # batch=20, остаток — меньший batch
    assert len(payload["scores"]) == 25
    assert all(0.8 < value < 0.9 for value in payload["scores"])
    assert payload["score_ms"] >= 0
    assert payload["load_ms"] == 0  # score_fn: веса не грузились
    meta = reranker.meta()
    assert meta["model"] == config.DAY23_RERANKER_MODEL
    assert meta["max_length"] == 384
    assert meta["batch"] == 20
    assert meta["threads"] == min(8, __import__("os").cpu_count() or 1)
    assert meta["device"] == "cpu"


def test_rerank_candidates_sorts_filters_and_keeps_all_scores() -> None:
    logits = [2.0, 1.0, 0.0, -1.0] * 5  # 20 пар, sigmoid 0.88 / 0.73 / 0.5 / 0.27
    reranker = _reranker(logits)
    payload = day23_rerank.rerank_candidates(
        "query", _candidates(20), reranker=reranker, threshold=0.5, top_k=5
    )
    assert payload["reranked"] == 20
    assert len(payload["rerank_scores"]) == 20
    scores = [item["rerank_score"] for item in payload["results"]]
    assert scores == sorted(scores, reverse=True)
    assert len(payload["results"]) <= 5
    assert all(score >= 0.5 for score in scores)
    assert payload["rerank_gate"]["threshold"] == 0.5
    assert payload["rerank_gate"]["passed"] is True
    assert payload["rerank_gate"]["best_rerank_score"] == pytest.approx(0.880797, abs=1e-6)
    reasons = {item["reason"] for item in payload["filtered"]}
    assert "below_threshold" in reasons
    assert all(0.0 <= item["rerank_score"] <= 1.0 for item in payload["rerank_scores"])


def test_threshold_can_empty_the_result_without_backfill() -> None:
    reranker = _reranker([-2.0] * 20)
    payload = day23_rerank.rerank_candidates(
        "query", _candidates(20), reranker=reranker, threshold=0.5, top_k=5
    )
    assert payload["results"] == []
    assert payload["rerank_gate"]["passed"] is False
    assert len(payload["filtered"]) == 20


def test_loader_error_is_reranker_unavailable() -> None:
    def loader() -> tuple[Any, Any]:
        raise OSError("нет кэша")

    reranker = day23_rerank.CrossEncoderReranker(loader=loader)
    with pytest.raises(day23_rerank.RerankerUnavailable):
        reranker.score_pairs([("q", "d")])

    def broken(pairs: list[tuple[str, str]]) -> list[float]:
        raise RuntimeError("OOM")

    with pytest.raises(day23_rerank.RerankerUnavailable):
        day23_rerank.CrossEncoderReranker(score_fn=broken).score_pairs([("q", "d")])


def test_load_timeout_returns_without_waiting_for_download() -> None:
    """Таймаут загрузки не должен ждать зависший download на выходе."""
    def slow_loader() -> tuple[Any, Any]:
        time.sleep(0.3)
        raise OSError("поздно")

    reranker = day23_rerank.CrossEncoderReranker(
        loader=slow_loader,
        load_timeout_s=0.01,
    )
    started = time.perf_counter()
    with pytest.raises(day23_rerank.RerankerUnavailable):
        reranker.score_pairs([("q", "d")])
    elapsed = time.perf_counter() - started
    assert elapsed < 0.2  # вернулись по таймауту, а не после 0.3 с загрузки


def test_sensitivity_uses_cached_scores_without_rerun() -> None:
    calls: list[int] = []

    def score(pairs: list[tuple[str, str]]) -> list[float]:
        calls.append(len(pairs))
        return [2.0, 0.0, -2.0] * 6 + [2.0, 0.0]

    reranker = day23_rerank.CrossEncoderReranker(score_fn=score)
    payload = day23_rerank.rerank_candidates(
        "query", _candidates(20), reranker=reranker, threshold=0.5, top_k=5
    )
    assert calls == [20]
    result = day23_rerank.threshold_sensitivity(payload["rerank_scores"], (0.3, 0.5, 0.7))
    assert calls == [20]  # повторного реранка нет
    assert set(result) == {0.3, 0.5, 0.7}
    assert len(result[0.7]) <= len(result[0.3]) <= 5
    high = sum(1 for item in payload["rerank_scores"] if item["rerank_score"] >= 0.7)
    assert len(result[0.7]) == min(5, high)


def test_no_silent_fallback_in_retrieval() -> None:
    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        return {
            "ok": True,
            "index_version": index_version,
            "limit": limit,
            "results": _candidates(limit),
            "corpus_hash": "corpus",
            "index_hash": "index",
        }

    class Broken:
        def score_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
            raise day23_rerank.RerankerUnavailable("нет модели")

        def meta(self) -> dict[str, Any]:
            return {"model": "fake"}

    async def run(variant: str, reranker: Any) -> dict[str, Any]:
        return await search_variant(
            "query",
            variant=variant,
            dense_fn=dense,
            reranker=reranker,
            rewrite_result={"ok": True, "used": True, "text": "query"},
            translation_result={"ok": True, "used": True, "text": "query"},
        )

    failed = asyncio.run(run("vector_filter", Broken()))
    assert failed["ok"] is False
    assert failed["error_kind"] == "reranker_unavailable"
    assert failed["results"] == []

    alive = asyncio.run(run("vector", Broken()))
    assert alive["ok"] is True
    assert len(alive["results"]) == 5


def test_rerank_timeout_is_reranker_unavailable() -> None:
    def slow(pairs: list[tuple[str, str]]) -> list[float]:
        time.sleep(0.2)
        return [2.0] * len(pairs)

    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        return {
            "ok": True,
            "index_version": index_version,
            "limit": limit,
            "results": _candidates(limit),
        }

    payload = asyncio.run(
        search_variant(
            "query",
            variant="vector_filter",
            dense_fn=dense,
            translation_result={"ok": True, "used": True, "text": "query"},
            reranker=day23_rerank.CrossEncoderReranker(score_fn=slow),
            rerank_timeout_s=0.01,
        )
    )
    assert payload["ok"] is False
    assert payload["error_kind"] == "reranker_unavailable"
