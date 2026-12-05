"""День 23: cross-encoder второго этапа и порог отсечения.

Модель P1 — ``cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`` (Apache-2.0,
мультиязычная mmarco-пара «RU-запрос + EN-чанк»). Реализация — ``transformers``
(``AutoTokenizer`` + ``AutoModelForSequenceClassification``) и ``torch``;
``sentence-transformers`` не используется.

Параметры P1: ``max_length=384``, ``batch=20``, CPU-потоки
``min(8, cpu_count)``, таймаут загрузки 300 с, таймаут одного запроса 60 с.
Порог `t_rerank` применяется к ``sigmoid(logit)``; при недоступности модели
возвращается ``RerankerUnavailable`` — тихого fallback на heuristic нет.

Веса живут в HF-кэше пользователя и в git не попадают. Для тестов
``score_fn``/``loader`` инжектируются, сеть не используется.
"""

from __future__ import annotations

import math
import os
import threading
import time
from importlib import metadata
from typing import Any, Callable

from app import config

ERROR_KIND = "reranker_unavailable"


class RerankerUnavailable(RuntimeError):
    """Модель не загрузилась, упала или не уложилась в таймаут."""

    error_kind = ERROR_KIND


def sigmoid(value: float) -> float:
    """Устойчивая логистическая функция: большие |x| не переполняются."""
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def rerank_passage(item: dict[str, Any]) -> str:
    """Пассаж для cross-encoder: ``title | section\\n text``.

    Пустые ``title``/``section`` опускаются, чтобы не появлялся мусорный
    префикс ``" | "`` у чанков без секции (9 fixed / 8 structural).
    """
    title = str(item.get("title") or "").strip()
    section = str(item.get("section") or "").strip()
    text = str(item.get("text") or "")
    header = " | ".join(part for part in (title, section) if part)
    return f"{header}\n{text}" if header else text


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None
    except Exception:  # noqa: BLE001 - версия не должна ломать прогон
        return None


def default_threads() -> int:
    return max(1, min(8, os.cpu_count() or 1))


class CrossEncoderReranker:
    """Ленивая обёртка над cross-encoder: batch, sigmoid, meta, таймауты."""

    def __init__(
        self,
        *,
        model_name: str | None = None,
        max_length: int | None = None,
        batch_size: int | None = None,
        threads: int | None = None,
        device: str | None = None,
        load_timeout_s: float | None = None,
        local_files_only: bool | None = None,
        cache_dir: str | None = None,
        score_fn: Callable[[list[tuple[str, str]]], list[float]] | None = None,
        loader: Callable[[], tuple[Any, Any]] | None = None,
    ) -> None:
        self.model_name = model_name or config.DAY23_RERANKER_MODEL
        self.max_length = int(max_length or config.DAY23_RERANKER_MAX_LENGTH)
        self.batch_size = max(1, int(batch_size or config.DAY23_RERANKER_BATCH))
        self.threads = max(1, int(threads or config.DAY23_RERANKER_THREADS))
        self.device = (device or config.DAY23_RERANKER_DEVICE).strip().lower() or "cpu"
        self.load_timeout_s = float(load_timeout_s or config.DAY23_RERANKER_LOAD_TIMEOUT_S)
        self.local_files_only = (
            config.DAY23_RERANKER_LOCAL_ONLY if local_files_only is None else bool(local_files_only)
        )
        self.cache_dir = cache_dir or config.DAY23_RERANKER_CACHE
        self._score_fn = score_fn
        self._loader = loader
        self._tokenizer: Any = None
        self._model: Any = None
        self._torch: Any = None
        self._load_ms: int | None = None
        self._threads_applied = False

    # -- загрузка -----------------------------------------------------------

    def meta(self) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "max_length": self.max_length,
            "batch": self.batch_size,
            "threads": self.threads,
            "device": self.device,
            "torch": _version("torch"),
            "transformers": _version("transformers"),
            "cache": self.cache_dir,
            "local_files_only": self.local_files_only,
            "load_ms": self._load_ms,
        }

    def _load(self) -> None:
        if self._score_fn is not None:
            return
        if self._model is not None:
            return
        started = time.perf_counter()
        try:
            if self._loader is not None:
                tokenizer, model = self._loader()
            else:
                import torch
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                self._torch = torch
                if not self._threads_applied:
                    try:
                        torch.set_num_threads(self.threads)
                    except Exception:  # noqa: BLE001 - ограничение потоков не критично
                        pass
                    self._threads_applied = True
                tokenizer = AutoTokenizer.from_pretrained(
                    self.model_name,
                    cache_dir=self.cache_dir,
                    local_files_only=self.local_files_only,
                )
                model = AutoModelForSequenceClassification.from_pretrained(
                    self.model_name,
                    cache_dir=self.cache_dir,
                    local_files_only=self.local_files_only,
                )
        except Exception as exc:  # noqa: BLE001 - сеть/кэш/веса
            raise RerankerUnavailable(
                f"cross-encoder недоступен ({self.model_name}): {type(exc).__name__}"
            ) from exc
        try:
            model.eval()
            if hasattr(model, "to"):
                model.to(self.device)
        except Exception as exc:  # noqa: BLE001 - устройство
            raise RerankerUnavailable(f"cross-encoder не переведён в eval: {exc}") from exc
        self._tokenizer = tokenizer
        self._model = model
        self._load_ms = round((time.perf_counter() - started) * 1000)

    def ensure_loaded(self) -> None:
        """Загрузить модель с таймаутом 300 с; иначе ``RerankerUnavailable``.

        Загрузка идёт в daemon-потоке: при таймауте (сеть/скачивание весов)
        вызов возвращает ошибку сразу, а не ждёт окончания download. Иначе
        ThreadPoolExecutor на выходе из ``with`` блокируется до конца загрузки
        и таймаут превращается в зависание.
        """
        if self._score_fn is not None or self._model is not None:
            return
        outcome: dict[str, Any] = {}
        done = threading.Event()

        def worker() -> None:
            try:
                self._load()
            except BaseException as exc:  # noqa: BLE001 - ошибку решает вызывающий
                outcome["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(
            target=worker,
            name="day23-reranker-load",
            daemon=True,
        )
        thread.start()
        if not done.wait(timeout=self.load_timeout_s):
            raise RerankerUnavailable(
                f"загрузка cross-encoder не уложилась в {self.load_timeout_s:.0f} с"
            )
        error = outcome.get("error")
        if error is None:
            return
        if isinstance(error, RerankerUnavailable):
            raise error
        raise RerankerUnavailable(
            f"cross-encoder недоступен ({self.model_name}): {type(error).__name__}"
        ) from error

    # -- скоринг ------------------------------------------------------------

    def _logits(self, pairs: list[tuple[str, str]]) -> list[float]:
        if self._score_fn is not None:
            values = self._score_fn(list(pairs))
            return [float(value) for value in values]
        if self._model is None or self._tokenizer is None:
            raise RerankerUnavailable("cross-encoder не загружен")
        torch = self._torch
        queries = [pair[0] for pair in pairs]
        docs = [pair[1] for pair in pairs]
        encoded = self._tokenizer(
            queries,
            docs,
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        )
        if hasattr(encoded, "to"):
            encoded = encoded.to(self.device)
        with torch.inference_mode():
            logits = self._model(**encoded).logits
        flat = logits.reshape(-1)
        return [float(item) for item in flat.tolist()]

    def _token_lengths(self, pairs: list[tuple[str, str]]) -> list[int]:
        if self._score_fn is not None or self._tokenizer is None:
            return []
        queries = [pair[0] for pair in pairs]
        docs = [pair[1] for pair in pairs]
        encoded = self._tokenizer(queries, docs, truncation=False, add_special_tokens=True)
        return [len(item) for item in encoded["input_ids"]]

    def score_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        """Вероятности пары «запрос-чанк», batch=20, без сети после загрузки.

        ``score_ms`` — только forward (токенизация + модель), ``load_ms`` —
        фактическая загрузка весов в этом вызове (0, если модель уже была).
        """
        was_loaded = self._model is not None or self._score_fn is not None
        self.ensure_loaded()
        load_ms = 0 if was_loaded else int(self._load_ms or 0)
        pairs = [(str(a), str(b)) for a, b in pairs]
        started = time.perf_counter()
        if not pairs:
            return {
                "scores": [],
                "truncated": 0,
                "max_tokens": 0,
                "score_ms": round((time.perf_counter() - started) * 1000),
                "load_ms": load_ms,
            }
        probabilities: list[float] = []
        try:
            for start in range(0, len(pairs), self.batch_size):
                batch = pairs[start : start + self.batch_size]
                for logit in self._logits(batch):
                    probabilities.append(round(sigmoid(logit), 6))
        except RerankerUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - forward/OOM
            raise RerankerUnavailable(
                f"cross-encoder не посчитал пары: {type(exc).__name__}"
            ) from exc
        score_ms = round((time.perf_counter() - started) * 1000)
        lengths = self._token_lengths(pairs)
        truncated = sum(1 for value in lengths if value > self.max_length) if lengths else 0
        return {
            "scores": probabilities,
            "truncated": truncated,
            "max_tokens": max(lengths) if lengths else None,
            "score_ms": score_ms,
            "load_ms": load_ms,
        }


_DEFAULT: CrossEncoderReranker | None = None


def default_reranker() -> CrossEncoderReranker:
    """Один экземпляр на процесс: 52 запроса не перезагружают веса."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = CrossEncoderReranker()
    return _DEFAULT


def reset_default_reranker() -> None:
    """Сбросить кэш модели (тесты/CLI после смены окружения)."""
    global _DEFAULT
    _DEFAULT = None


def rerank_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    reranker: CrossEncoderReranker | None = None,
    threshold: float = config.DAY23_THRESHOLD,
    top_k: int = config.DAY23_K_AFTER,
) -> dict[str, Any]:
    """Посчитать 20 пар, отсортировать по sigmoid, отбросить ниже порога.

    Возвращает все 20 score (для sensitivity), ``passed``-флаг каждого
    кандидата, отброшенные с причиной, gate и top-``k_after``.
    """
    model = reranker or default_reranker()
    pairs = [(query, rerank_passage(item)) for item in candidates]
    scored = model.score_pairs(pairs)
    scores = list(scored.get("scores") or [])
    if len(scores) != len(candidates):
        raise RerankerUnavailable("cross-encoder вернул не все score")

    enriched: list[dict[str, Any]] = []
    for item, score in zip(candidates, scores):
        row = dict(item)
        row["rerank_score"] = round(float(score), 6)
        row["_passed"] = row["rerank_score"] >= float(threshold)
        enriched.append(row)
    enriched.sort(key=lambda item: (-item["rerank_score"], str(item.get("chunk_id") or "")))

    results = [row for row in enriched if row["_passed"]][: max(0, int(top_k))]
    filtered: list[dict[str, Any]] = []
    for position, row in enumerate(enriched, start=1):
        if not row["_passed"]:
            filtered.append(
                {
                    "chunk_id": row.get("chunk_id"),
                    "rerank_score": row["rerank_score"],
                    "reason": "below_threshold",
                }
            )
        elif position > len(results):
            filtered.append(
                {
                    "chunk_id": row.get("chunk_id"),
                    "rerank_score": row["rerank_score"],
                    "reason": "out_of_top_k",
                }
            )
    for row in results:
        row.pop("_passed", None)
    best = enriched[0]["rerank_score"] if enriched else None
    return {
        "ok": True,
        "reranker": model.meta(),
        "rerank_scores": [
            {
                "chunk_id": row.get("chunk_id"),
                "rerank_score": row["rerank_score"],
                "passed": bool(row["rerank_score"] >= float(threshold)),
            }
            for row in enriched
        ],
        "ranked": enriched,
        "results": results,
        "filtered": filtered,
        "rerank_gate": {
            "threshold": float(threshold),
            "passed": bool(results),
            "best_rerank_score": best,
        },
        "reranked": len(enriched),
        "truncated": int(scored.get("truncated") or 0),
        "max_tokens": scored.get("max_tokens"),
        "rerank_score_ms": int(scored.get("score_ms") or 0),
        "rerank_load_ms": int(scored.get("load_ms") or 0),
    }


def threshold_sensitivity(
    rerank_scores: list[dict[str, Any]],
    thresholds: tuple[float, ...] = config.DAY23_SENSITIVITY_THRESHOLDS,
    *,
    top_k: int = config.DAY23_K_AFTER,
) -> dict[float, list[dict[str, Any]]]:
    """Применить пороги к закэшированным score: без повторного реранка."""
    ordered = sorted(
        rerank_scores,
        key=lambda item: (-float(item.get("rerank_score") or 0.0), str(item.get("chunk_id") or "")),
    )
    out: dict[float, list[dict[str, Any]]] = {}
    for threshold in thresholds:
        selected = [
            dict(item)
            for item in ordered
            if float(item.get("rerank_score") or 0.0) >= float(threshold)
        ][: max(0, int(top_k))]
        out[float(threshold)] = selected
    return out
