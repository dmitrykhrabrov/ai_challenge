"""E4: эксперимент «умная черепица» поверх structural дня 21.

Отдельный эксперимент, не правка дня 22. Базовая линия — существующая
коллекция ``day21_structural``. Строятся три новые коллекции в отдельном
каталоге ``data/day22/e4``: ``day22_e4_overlap0``, ``day22_e4_overlap200``,
``day22_e4_split700``. Коллекции ``day21_*`` не пересобираются.

Запуск::

    python -m app.day22_e4 build
    python -m app.day22_e4 run --run-id e4-run1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import config
from app.day21_index import (
    EMBEDDER_ID,
    EMBEDDING_DIM,
    METRIC,
    NORMALIZATION,
    STRUCTURAL_HARD,
    STRUCTURAL_SOFT,
    STRUCTURAL_TARGET,
    Chunk,
    Document,
    _make_chunk,
    _normalize_vector,
    _now,
    _qdrant_client,
    _snap_end,
    _snap_tail_start,
    _write_collection,
    corpus_hash,
    embed_chunks,
    load_corpus,
    openai_embed_texts,
)
from app.day22_rag_eval import fact_present, load_questions

ROOT = Path(__file__).resolve().parent.parent
E4_DIR = config.DATA_DIR / "day22" / "e4"
E4_QDRANT = E4_DIR / "qdrant"
E4_INDEXES = E4_DIR / "indexes"
E4_MANIFEST = E4_DIR / "manifest.json"
E4_CACHE = E4_DIR / "cache"
DAY21_CACHE = config.DAY21_INDEX_DIR / "cache" / "embeddings-text-embedding-3-small.npz"
RUN_DIR = config.DATA_DIR / "day22" / "run"
QUESTION_PATH = ROOT / "learn" / "day-22" / "e4-questions.md"
REPORT_PATH = ROOT / "learn" / "day-22" / "e4-smart.md"
RUN_ID = "run1"
K = 5
THRESHOLD_MAIN = 0.0
THRESHOLD_DIAG = 0.30

VARIANTS: dict[str, dict[str, Any]] = {
    "structural": {
        "collection": "day21_structural",
        "qdrant": config.DAY21_QDRANT_DIR,
        "target": STRUCTURAL_TARGET,
        "split_over": STRUCTURAL_HARD,
        "overlap": 100,
        "note": "базовая линия, не пересобирается",
    },
    "overlap0": {
        "collection": "day22_e4_overlap0",
        "qdrant": E4_QDRANT,
        "target": STRUCTURAL_TARGET,
        "split_over": STRUCTURAL_HARD,
        "overlap": 0,
        "note": "концы те же, начало ровно конец предыдущего куска",
    },
    "overlap200": {
        "collection": "day22_e4_overlap200",
        "qdrant": E4_QDRANT,
        "target": STRUCTURAL_TARGET,
        "split_over": STRUCTURAL_HARD,
        "overlap": 200,
        "note": "перекрытие до 200 вместо 100",
    },
    "split700": {
        "collection": "day22_e4_split700",
        "qdrant": E4_QDRANT,
        "target": STRUCTURAL_TARGET,
        "split_over": 700,
        "overlap": 100,
        "note": "делятся все единицы > 700",
    },
}
VARIANTS_ORDER = ("structural", "overlap0", "overlap200", "split700")


def _split_unit_param(text: str, *, target: int, overlap: int) -> list[tuple[str, int, int]]:
    """Делит длинную единицу: цель ``target``, перекрытие ``overlap``."""
    pieces: list[tuple[str, int, int]] = []
    position = 0
    while position < len(text):
        end = min(position + target, len(text))
        if end < len(text):
            end = _snap_end(text, position, end)
        prefix_start = position
        if position > 0 and overlap > 0:
            prefix_start = _snap_tail_start(text, max(0, position - overlap), position)
        piece = text[prefix_start:end]
        if piece.strip():
            pieces.append((piece, prefix_start, end))
        if end >= len(text):
            break
        position = end
    return pieces


def _params(variant: str) -> dict[str, Any]:
    spec = VARIANTS[variant]
    return {
        "target": int(spec["target"]),
        "split_over": int(spec["split_over"]),
        "overlap": int(spec["overlap"]),
        "units": "section|java class/member|bpmn process/lane",
    }


def plan_variant_chunks(documents: list[Document], variant: str) -> list[Chunk]:
    """Чанки варианта: те же единицы, меняются только параметры деления."""
    if variant not in VARIANTS or variant == "structural":
        raise ValueError("базовая structural не строится этим кодом")
    spec = VARIANTS[variant]
    target = int(spec["target"])
    split_over = int(spec["split_over"])
    overlap = int(spec["overlap"])
    params = _params(variant)
    chunks: list[Chunk] = []
    for document in documents:
        occurrence: dict[tuple[str, str, str], int] = {}
        for unit_index, unit in enumerate(document.units):
            text = unit.text
            if not text.strip():
                continue
            if len(text) <= split_over:
                chunks.append(
                    _make_chunk(
                        document,
                        text=text,
                        start=unit.start,
                        end=unit.end,
                        section=unit.section,
                        kind=unit.kind,
                        strategy=variant,
                        params=params,
                        embedder=EMBEDDER_ID,
                        dim=EMBEDDING_DIM,
                        occurrence=occurrence,
                        oversized=len(text) > STRUCTURAL_SOFT,
                        parse_error=False,
                        starts_unit=True,
                        unit_index=unit_index,
                    )
                )
                continue
            for piece_index, (piece, relative_start, relative_end) in enumerate(
                _split_unit_param(text, target=target, overlap=overlap)
            ):
                chunks.append(
                    _make_chunk(
                        document,
                        text=piece,
                        start=unit.start + relative_start,
                        end=unit.start + relative_end,
                        section=unit.section,
                        kind=unit.kind,
                        strategy=variant,
                        params=params,
                        embedder=EMBEDDER_ID,
                        dim=EMBEDDING_DIM,
                        occurrence=occurrence,
                        oversized=len(piece) > STRUCTURAL_HARD,
                        parse_error=False,
                        starts_unit=piece_index == 0,
                        unit_index=unit_index,
                    )
                )
    chunks.sort(key=lambda item: (item.doc_id, item.start, item.chunk_id))
    return chunks


def _index_payload(
    documents: list[Document],
    variant: str,
    chunks: list[Chunk],
    *,
    corpus_hash_value: str,
    built_at: str,
    points: int,
) -> dict[str, Any]:
    return {
        "schema": "day22-e4/1",
        "variant": variant,
        "collection": VARIANTS[variant]["collection"],
        "params": _params(variant),
        "embedder": EMBEDDER_ID,
        "dim": EMBEDDING_DIM,
        "metric": METRIC,
        "normalization": NORMALIZATION,
        "corpus_hash": corpus_hash_value,
        "built_at": built_at,
        "corpus": {
            "files": len(documents),
            "chars": sum(len(document.text) for document in documents),
        },
        "points": points,
        "chunks": [chunk.meta(include_text=True) for chunk in chunks],
    }


def build_collections() -> dict[str, Any]:
    documents = load_corpus()
    corpus_hash_value = corpus_hash((document.source, document.doc_hash) for document in documents)
    base_manifest = json.loads((config.DAY21_INDEX_DIR / "manifest.json").read_text(encoding="utf-8"))
    if base_manifest.get("corpus_hash") != corpus_hash_value:
        raise SystemExit(
            "corpus_hash не совпал с днём 21: "
            f"{corpus_hash_value} != {base_manifest.get('corpus_hash')}"
        )
    E4_DIR.mkdir(parents=True, exist_ok=True)
    E4_CACHE.mkdir(parents=True, exist_ok=True)
    if DAY21_CACHE.is_file() and not (
        E4_CACHE / "embeddings-text-embedding-3-small.npz"
    ).is_file():
        shutil.copyfile(DAY21_CACHE, E4_CACHE / "embeddings-text-embedding-3-small.npz")

    chunks_by_variant: dict[str, list[Chunk]] = {}
    for variant in ("overlap0", "overlap200", "split700"):
        chunks_by_variant[variant] = plan_variant_chunks(documents, variant)
    all_chunks = [chunk for chunks in chunks_by_variant.values() for chunk in chunks]
    vectors = embed_chunks(all_chunks, out_dir=E4_DIR, embed_fn=openai_embed_texts)
    built_at = _now()
    points: dict[str, int] = {}
    client = _qdrant_client(E4_QDRANT)
    try:
        for variant, chunks in chunks_by_variant.items():
            points[variant] = _write_collection(
                client,
                VARIANTS[variant]["collection"],
                chunks,
                vectors,
            )
    finally:
        client.close()

    E4_INDEXES.mkdir(parents=True, exist_ok=True)
    json_paths: dict[str, str] = {}
    for variant, chunks in chunks_by_variant.items():
        payload = _index_payload(
            documents,
            variant,
            chunks,
            corpus_hash_value=corpus_hash_value,
            built_at=built_at,
            points=points[variant],
        )
        path = E4_INDEXES / f"{variant}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        json_paths[variant] = str(path.relative_to(config.ROOT))
    base_chunks = base_manifest["strategies"]["structural"]["chunks"]
    manifest = {
        "schema": "day22-e4/1",
        "run_id": RUN_ID,
        "built_at": built_at,
        "corpus_hash": corpus_hash_value,
        "corpus": {
            "files": len(documents),
            "chars": sum(len(document.text) for document in documents),
            "docs": len([d for d in documents if d.doc_type == "docs"]),
            "java": len([d for d in documents if d.doc_type == "java"]),
            "bpmn": len([d for d in documents if d.doc_type == "bpmn"]),
        },
        "embedder": {
            "id": EMBEDDER_ID,
            "model": config.OPENAI_EMBEDDING_MODEL,
            "dim": EMBEDDING_DIM,
            "metric": METRIC,
            "normalization": NORMALIZATION,
            "cache": "text_hash",
        },
        "threshold_main": THRESHOLD_MAIN,
        "threshold_diag": THRESHOLD_DIAG,
        "variants": {
            variant: {
                "collection": VARIANTS[variant]["collection"],
                "params": _params(variant),
                "chunks": base_chunks if variant == "structural" else len(chunks_by_variant[variant]),
                "points": base_manifest["strategies"]["structural"]["points"]
                if variant == "structural"
                else points[variant],
                "json": base_manifest["strategies"]["structural"]["json"]
                if variant == "structural"
                else json_paths[variant],
                "note": VARIANTS[variant]["note"],
            }
            for variant in VARIANTS_ORDER
        },
    }
    E4_MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        "E4 collections: "
        + ", ".join(
            f"{v}={manifest['variants'][v]['chunks']}" for v in VARIANTS_ORDER
        )
    )
    return manifest


def _clean(cell: str) -> str:
    return cell.strip().strip("`").strip()


def parse_boundary_questions(text: str) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [_clean(cell) for cell in stripped.strip("|").split("|")]
        if len(cells) < 7 or not cells[0].startswith("b"):
            continue
        questions.append(
            {
                "id": cells[0],
                "question": cells[1],
                "type": "boundary",
                "expected": [cells[3].replace("\\n", "\n")],
                "sources": [cells[4]],
                "section": cells[5],
                "comment": cells[6],
            }
        )
    return questions


def load_boundary_questions() -> list[dict[str, Any]]:
    if not QUESTION_PATH.is_file():
        raise SystemExit(f"нет файла граничных вопросов: {QUESTION_PATH}")
    questions = parse_boundary_questions(QUESTION_PATH.read_text(encoding="utf-8"))
    if len(questions) != 3:
        raise SystemExit(f"граничных вопросов {len(questions)}, нужно 3")
    return questions


def load_all_questions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    common, _approved = load_questions()
    return common, load_boundary_questions()


def _search(
    variant: str,
    vector: list[float],
    *,
    threshold: float,
    k: int = K,
) -> list[dict[str, Any]]:
    from qdrant_client import QdrantClient

    spec = VARIANTS[variant]
    client = QdrantClient(path=str(spec["qdrant"]))
    try:
        points = client.query_points(
            collection_name=spec["collection"],
            query=vector,
            limit=k,
        ).points
    finally:
        client.close()
    items: list[dict[str, Any]] = []
    for point in points:
        score = float(getattr(point, "score", 0.0) or 0.0)
        if score < threshold:
            continue
        payload = dict(getattr(point, "payload", None) or {})
        items.append(
            {
                "chunk_id": payload.get("chunk_id"),
                "doc_id": payload.get("doc_id"),
                "start": int(payload.get("start") or 0),
                "end": int(payload.get("end") or 0),
                "score": round(score, 6),
                "source": payload.get("source"),
                "section": payload.get("section"),
                "chars": int(payload.get("chars") or 0),
                "text": payload.get("text") or "",
            }
        )
    items.sort(key=lambda item: item["score"], reverse=True)
    for rank, item in enumerate(items, start=1):
        item["rank"] = rank
    return items


def _pair_counts(results: list[dict[str, Any]]) -> tuple[int, int]:
    duplicate = 0
    neighbor = 0
    for left_index in range(len(results)):
        for right_index in range(left_index + 1, len(results)):
            left = results[left_index]
            right = results[right_index]
            if left.get("doc_id") != right.get("doc_id"):
                continue
            left_start, left_end = int(left["start"]), int(left["end"])
            right_start, right_end = int(right["start"]), int(right["end"])
            if left_start < right_end and right_start < left_end:
                duplicate += 1
                continue
            distance = max(left_start, right_start) - min(left_end, right_end)
            if 0 <= distance <= 50:
                neighbor += 1
    return duplicate, neighbor


def _first_fact_rank(results: list[dict[str, Any]], expected: list[str]) -> int | None:
    if not expected:
        return None
    for item in results:
        text = str(item.get("text") or "")
        if any(line in text for line in expected):
            return int(item.get("rank") or 0) or None
    return None


def _row(
    run_id: str,
    question: dict[str, Any],
    variant: str,
    results: list[dict[str, Any]],
    *,
    threshold: float,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    expected = question["expected"]
    fact = fact_present(results, expected)
    duplicate, neighbor = _pair_counts(results)
    top5_chars = sum(int(item.get("chars") or 0) for item in results)
    top1 = results[0]["score"] if results else None
    return {
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "qid": question["id"],
        "type": question["type"],
        "strategy": variant,
        "k": K,
        "threshold": threshold,
        "corpus_hash": manifest["corpus_hash"],
        "built_at": manifest["built_at"],
        "embedder": manifest["embedder"]["id"],
        "results": [
            {
                "rank": item["rank"],
                "chunk_id": item["chunk_id"],
                "score": item["score"],
                "source": item["source"],
                "section": item["section"],
                "text": item["text"],
            }
            for item in results
        ],
        "top1": top1,
        "fact_in_top5": fact,
        "java_in_top5": sum(
            1 for item in results if str(item.get("source") or "").endswith(".java")
        ),
        "empty": not results,
        "dup_pairs": duplicate,
        "neighbor_pairs": neighbor,
        "top5_chars": top5_chars,
    }


def _journal_row(row: dict[str, Any]) -> dict[str, Any]:
    """Строка журнала без текстов чанков: поля как у E2."""
    clean = dict(row)
    clean["results"] = [
        {key: value for key, value in item.items() if key != "text"}
        for item in row.get("results") or []
    ]
    return clean


def _metrics(
    rows: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    variant: str,
) -> dict[str, Any]:
    by_id = {item["id"]: item for item in questions}
    fact_ids = [item["id"] for item in questions if item["expected"]]
    all_rows = [row for row in rows if row["strategy"] == variant]
    main_rows = [
        row
        for row in all_rows
        if row["threshold"] == THRESHOLD_MAIN and row["qid"] in fact_ids
    ]
    diag_rows = [
        row
        for row in all_rows
        if row["threshold"] == THRESHOLD_DIAG and row["qid"] in by_id
    ]
    recall = sum(1 for row in main_rows if row["fact_in_top5"])
    hit1 = 0
    ranks: list[int] = []
    top1_values: list[float] = []
    dup_questions = 0
    dup_total = 0
    neighbor_questions = 0
    neighbor_total = 0
    top5_chars: list[int] = []
    empty = 0
    for row in main_rows:
        question = by_id[row["qid"]]
        expected = question["expected"]
        if fact_present(row["results"][:1], expected):
            hit1 += 1
        rank = _first_fact_rank(row["results"], expected)
        if rank:
            ranks.append(rank)
        top1 = row.get("top1")
        if top1 is not None:
            top1_values.append(float(top1))
        if int(row.get("dup_pairs") or 0) > 0:
            dup_questions += 1
        dup_total += int(row.get("dup_pairs") or 0)
        if int(row.get("neighbor_pairs") or 0) > 0:
            neighbor_questions += 1
        neighbor_total += int(row.get("neighbor_pairs") or 0)
        top5_chars.append(int(row.get("top5_chars") or 0))
        if row["empty"]:
            empty += 1
    total = len(main_rows)
    mrr = sum(1.0 / rank for rank in ranks) / total if total else 0.0
    return {
        "total": total,
        "recall": recall,
        "hit1": hit1,
        "mrr": mrr,
        "top1_mean": sum(top1_values) / len(top1_values) if top1_values else None,
        "top1_median": sorted(top1_values)[len(top1_values) // 2] if top1_values else None,
        "dup_questions": dup_questions,
        "dup_pairs": dup_total,
        "neighbor_questions": neighbor_questions,
        "neighbor_pairs": neighbor_total,
        "avg_top5_chars": sum(top5_chars) / len(top5_chars) if top5_chars else 0.0,
        "empty": empty,
        "empty_diag": sum(1 for row in diag_rows if row["empty"]),
    }


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _report(
    run_id: str,
    common: list[dict[str, Any]],
    boundary: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> str:
    lines = [
        f"## E4. Результат прогона `{run_id}`",
        "",
        f"Собрано {manifest['built_at']}, `corpus_hash` `{manifest['corpus_hash'][:12]}…`. "
        "Сравнение при пороге 0; 0.30 — только диагностика пустых выдач. "
        "k=5, один запрос на вопрос; базовые `day21_*` не пересобирались.",
        "",
        "### Коллекции",
        "",
        "| Вариант | Коллекция | Чанков | Параметры |",
        "|---|---|---|---|",
    ]
    for variant in VARIANTS_ORDER:
        info = manifest["variants"][variant]
        params = info["params"]
        lines.append(
            f"| {variant} | {info['collection']} | {info['chunks']} | "
            f"target={params['target']}, split_over={params['split_over']}, "
            f"overlap={params['overlap']} |"
        )
    for title, rows, questions in (
        ("Общий набор: 8 факт-вопросов из 10", common, load_questions()[0]),
        ("Граничный набор: 3 вопроса", boundary, load_boundary_questions()),
    ):
        lines += [
            "",
            f"### {title}",
            "",
            "| Вариант | recall@5 | hit@1 | MRR | top1 средний | top1 медиана | "
            "дубли: вопросов / пар | соседи: вопросов / пар | средний top-5, chars | "
            "пустых @0 | пустых @0.30 (все вопросы) |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        metrics = {variant: _metrics(rows, questions, variant) for variant in VARIANTS_ORDER}
        for variant in VARIANTS_ORDER:
            item = metrics[variant]
            lines.append(
                f"| {variant} | {item['recall']}/{item['total']} | "
                f"{item['hit1']}/{item['total']} | {_fmt(item['mrr'])} | "
                f"{_fmt(item['top1_mean'])} | {_fmt(item['top1_median'])} | "
                f"{item['dup_questions']}/{item['total']} / {item['dup_pairs']} | "
                f"{item['neighbor_questions']}/{item['total']} / {item['neighbor_pairs']} | "
                f"{item['avg_top5_chars']:.0f} | {item['empty']} | {item['empty_diag']} |"
            )
    lines += [
        "",
        "`top1` между коллекциями не сравнивается: тексты чанков разные, "
        "распределение score сдвигается; в журнале `top1` есть по каждому вопросу.",
        "",
        "### Граничные вопросы",
        "",
        "| id | вопрос | документ |",
        "|---|---|---|",
    ]
    for question in load_boundary_questions():
        lines.append(f"| {question['id']} | {question['question']} | {question['sources'][0]} |")
    lines += [
        "",
        "Факты b01–b03 в базовой `structural` разрезаны и не лежат целиком ни в "
        "одном чанке; проверка выполнена до прогона. Ответ набора — «спасает ли "
        "перекрытие разрезанный факт», а не доля таких вопросов в корпусе.",
        "",
        "### Журнал",
        "",
        f"`data/day22/run/e4-{run_id}.jsonl` — 13 вопросов × 4 варианта × 2 порога = 104 строки; "
        "основные строки при пороге 0, диагностические при 0.30.",
        "",
    ]
    return "\n".join(lines)


def run(run_id: str) -> Path:
    manifest = json.loads(E4_MANIFEST.read_text(encoding="utf-8"))
    common, boundary = load_all_questions()
    questions = common + boundary
    rows: list[dict[str, Any]] = []
    for question in questions:
        vector = _normalize_vector(openai_embed_texts([question["question"]])[0])
        for variant in VARIANTS_ORDER:
            for threshold in (THRESHOLD_MAIN, THRESHOLD_DIAG):
                results = _search(variant, vector, threshold=threshold)
                rows.append(
                    _row(
                        run_id,
                        question,
                        variant,
                        results,
                        threshold=threshold,
                        manifest=manifest,
                    )
                )
    path = RUN_DIR / f"e4-{run_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"журнал уже есть, нужен новый run_id: {path}")
    with path.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(_journal_row(row), ensure_ascii=False) + "\n")
    section = _report(run_id, rows, rows, manifest)
    existing = REPORT_PATH.read_text(encoding="utf-8").rstrip()
    REPORT_PATH.write_text(existing + "\n\n" + section + "\n", encoding="utf-8")
    print(f"E4: {path} ({len(rows)} строк)")
    for variant in VARIANTS_ORDER:
        for label, questions_set in (("common", common), ("boundary", boundary)):
            item = _metrics(rows, questions_set, variant)
            print(
                f"E4 {variant} {label}: recall@5 {item['recall']}/{item['total']}, "
                f"hit@1 {item['hit1']}/{item['total']}, MRR {item['mrr']:.3f}, "
                f"dup {item['dup_questions']}/{item['total']}, "
                f"avg_top5_chars {item['avg_top5_chars']:.0f}, empty {item['empty']}"
            )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.day22_e4")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("build", help="собрать три экспериментальные коллекции")
    run_parser = subparsers.add_parser("run", help="прогон 13 вопросов × 4 варианта")
    run_parser.add_argument("--run-id", default=RUN_ID)
    args = parser.parse_args(argv)
    if args.command == "build":
        build_collections()
    else:
        run(args.run_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
