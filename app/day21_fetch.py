"""Day 21: скачивание корпуса Flowable 8.

32 файла: 6 docs (Markdown), 22 Java, 4 BPMN. Версии зафиксированы:
engine/docs — тег ``flowable-8.0.0``, примеры — commit
``8a2ad495b4348f5314c65cbeca3e2d27fad94f55``. Каждый файл сверяется по
sha256 и размеру; манифест — ``data/flowable8/manifest.sources.json``
(копия ``sources.json``), человекочитаемая версия —
``learn/day-21/sources.md``.

Режимы:
    python -m app.day21_fetch fetch
    python -m app.day21_fetch fetch --offline

``--offline`` не ходит в сеть: отсутствие файла или несовпадение sha256 —
ошибка. Частичный корпус манифест не обновляет.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app import config

ROOT = config.ROOT
CORPUS_DIR = config.DAY21_CORPUS_DIR
SOURCES_MD = ROOT / "learn" / "day-21" / "sources.md"

ENGINE_REF = "flowable-8.0.0"
EXAMPLES_REF = "8a2ad495b4348f5314c65cbeca3e2d27fad94f55"
ENGINE_RAW = "https://raw.githubusercontent.com/flowable/flowable-engine/flowable-8.0.0/"
EXAMPLES_RAW = (
    "https://raw.githubusercontent.com/flowable/flowable-examples/"
    "8a2ad495b4348f5314c65cbeca3e2d27fad94f55/"
)

DOCS_PREFIX = "docs/docusaurus/docs/"
JAVA_PREFIX = "modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/"

_DOCS = [
    ("bpmn/ch07a-BPMN-Introduction.md", 20749, "a832542e4637f082c43b1edf7db744b082f861d1cd1d3f59ffb4001798d566e8"),
    ("bpmn/ch08-ProcessInstanceMigration.md", 5729, "e2b3064f0acf5e347ec11ad7e9e2f94195b68c8e758ff3d25b4454adbe522b0b"),
    ("bpmn/ch11-IDM.md", 5067, "b5291fa59ae264d46934e9f300b0b5b46cd9ec33c4e5c321cde7e4f472d50dd2"),
    ("bpmn/ch12-Design.md", 670, "8409858901da25659628a3088ce31c165ce599c020322e21e0ed28513a3f6967"),
    ("disclaimer.md", 881, "05a14cbfaa3c3350ab8a2538f578b047819040350d6ad90653f56eb0480d7346"),
    ("oss-introduction.md", 3440, "f48394d99e8862f175a74a22fa082b328a5339082b58f2ccb97098bd1978a679"),
]

_JAVA = [
    ("FlowElement.java", 2681, "1a4c077935af8b9427c1b7b6f2746947c71a57ec4ffa61c2cb9847b250b6283d"),
    ("FlowNode.java", 3882, "da2bad5895dfa303333cec0027602933026e2da2837e0b07081aa9e0bd95b631"),
    ("SequenceFlow.java", 3806, "998c09f1c5e0e0846cb3f1878ad58d32588e3f688d4418e14fb87c07fe11a890"),
    ("Lane.java", 2007, "d914e23d8d119275258331d4ecf4a2ebe78323a79a276fc56301622ccfecacb9"),
    ("Gateway.java", 1092, "f5cf8f32c7c89987e5730a654c92491ff45dd6407ad3c373b48d3cd07c81feda"),
    ("ExclusiveGateway.java", 955, "4f73da41975818617608fd3e1677190010688d5f1644119438b572d013c396ef"),
    ("InclusiveGateway.java", 955, "bb0432fa4f20a935413067511f8741d0a8579e49064a0bb41ab30ad46290b0c4"),
    ("ParallelGateway.java", 950, "f3867216918ac542c16bc26d453bc8e15cf7849681a426ac07b27cf76ec8a8b2"),
    ("EventGateway.java", 935, "ac4ac21d23420706423dc3d3329782be223c839e321c71b2fffd3bdb7912f50e"),
    ("ComplexGateway.java", 945, "3f4b30ea22eaced289d45e7688ca90e6dd5bfac4000db64ca5f901448c8f29e5"),
    ("EndEvent.java", 909, "10137f4d55c58fc1e0f4936a47fa023415fba4f2b9b0fc506384844e46596ebe"),
    ("CancelEventDefinition.java", 994, "360413afc27c26e8fb2b41891cd3a16f0ef8ec5e3c69465aa63649fd3182557f"),
    ("EventDefinition.java", 753, "23aa51a5e5ff048f23ab124bc104a15a8215d1b2f09c9bd6a9688af2fafea17f"),
    ("Artifact.java", 739, "a212537812f81237dcdbd4f6ad4e749697c153c121bee8066f5462ace467df3d"),
    ("AssociationDirection.java", 879, "038390fcfc2c4c9bee4c3ae13a7c7c66c7710fa0a164b20b737df715fdf7394d"),
    ("HasInParameters.java", 842, "175766209119ce7e4f7d9fd4dd917e542abfcdfa11ef8cf7e73cc289b1acd65c"),
    ("HasOutParameters.java", 848, "4fc898b335f76b34005c36f0ebd79e2da68a3eb314b70aa3654f2f6ddc2fb4a1"),
    ("HasExecutionListeners.java", 893, "42545f36e209eec29ece61f0e08b6d8e82bc88220d886a0209bc97760c54de4c"),
    ("LongDataObject.java", 1171, "fe7f73be93d8b6633a7772e48b7c917ca39c6c2a53892a31274b7775386d92da"),
    ("BooleanDataObject.java", 1180, "31c206644a1e89e1c2495c107e599d02288c43e270e1354044fee2fd1e8a3b8d"),
    ("DoubleDataObject.java", 1183, "72207a4f4206ecdad4c53a33398c726a940b8e66287bf8d72f93a4976c05514e"),
    ("IntegerDataObject.java", 1189, "df7f58d064aeb337b67de6a52eb2cca91e26f18cd58dc165378bb0232f52e330"),
]

_BPMN = [
    (
        "demo/demo-jax-2018/demo-hello-world/src/main/resources/processes/my-process.bpmn20.xml",
        11614,
        "3c1125b93d068b89edd9d0b9fae6bab9c5e6dbd3137b969d77c96c6b129a141c",
    ),
    (
        "demo/demo-jax-2018/demo-process-mongo/src/main/resources/demo-app/loan.bpmn",
        13016,
        "7476361d4d18820e9d603316ed005ec3461f34df562e3aa3592638cb485e8dc6",
    ),
    (
        "spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml",
        6877,
        "39c9a746d1f6b5bf4ea2549b1ce54b0a49c0ca8aaa13d8fefe73438bd68b1dd8",
    ),
    (
        "flowable-intro/src/main/resources/intro.bpmn20.xml",
        609,
        "7b16b0231aa2246e470a89ee9fe994ecc99a91d1c5083889aa0c1e2ca05b658b",
    ),
]


def _build_sources() -> list[dict[str, Any]]:
    """Единая таблица источников: URL, путь в репозитории и локальный путь."""
    rows: list[dict[str, Any]] = []
    for path, size, sha in _DOCS:
        local = "docs/bpmn/disclaimer.md" if path == "disclaimer.md" else f"docs/{path}"
        rows.append(
            {
                "part": "docs",
                "doc_type": "docs",
                "source": DOCS_PREFIX + path,
                "local_path": local,
                "url": ENGINE_RAW + DOCS_PREFIX + path,
                "bytes": size,
                "sha256": sha,
            }
        )
    for name, size, sha in _JAVA:
        rows.append(
            {
                "part": "java",
                "doc_type": "java",
                "source": JAVA_PREFIX + name,
                "local_path": f"java/{name}",
                "url": ENGINE_RAW + JAVA_PREFIX + name,
                "bytes": size,
                "sha256": sha,
            }
        )
    for path, size, sha in _BPMN:
        rows.append(
            {
                "part": "bpmn",
                "doc_type": "bpmn",
                "source": path,
                "local_path": f"bpmn/{path}",
                "url": EXAMPLES_RAW + path,
                "bytes": size,
                "sha256": sha,
            }
        )
    return rows


SOURCES: list[dict[str, Any]] = _build_sources()
EXPECTED_COUNT = 32
EXPECTED_BYTES = 98440


class FetchError(RuntimeError):
    """Корпус не собран: ошибка пути, хэша или сети."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str) -> bytes:
    """Прямой HTTPS. Прокси из окружения здесь не используется: .env-прокси
    может быть выключен, а корпус должен скачиваться на dev без него."""
    headers = {"User-Agent": "ai-challenge-day21/1.0"}
    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            response = httpx.get(
                url,
                timeout=60.0,
                verify=config.SSL_VERIFY,
                trust_env=False,
                follow_redirects=True,
                headers=headers,
            )
            response.raise_for_status()
            return response.content
        except Exception as exc:  # noqa: BLE001 - сеть, TLS, 4xx/5xx
            last_error = exc
    raise FetchError(f"не скачался {url}: {last_error}")


def _read_existing_manifest(corpus_dir: Path) -> dict[str, Any] | None:
    path = corpus_dir / "manifest.sources.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FetchError(f"битый манифест {path}: {exc}") from exc


def _check_manifest(manifest: dict[str, Any] | None) -> None:
    """Старый манифест должен описывать тот же пин, иначе источник изменился."""
    if manifest is None:
        return
    files = manifest.get("files") or []
    if not isinstance(files, list) or len(files) != len(SOURCES):
        raise FetchError(
            f"манифест описывает {len(files)} файлов вместо {len(SOURCES)}; "
            "удалите data/flowable8/manifest.sources.json и повторите fetch"
        )
    pinned = {row["local_path"]: row for row in SOURCES}
    for item in files:
        expected = pinned.get(item.get("local_path"))
        if expected is None:
            raise FetchError(f"в манифесте лишний файл: {item.get('local_path')}")
        for key in ("sha256", "bytes", "url"):
            if item.get(key) != expected[key]:
                raise FetchError(
                    f"источник {item.get('local_path')} изменился по {key}; "
                    "обновите пин в app/day21_fetch.py"
                )


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def fetch(*, offline: bool = False, corpus_dir: Path | None = None) -> dict[str, Any]:
    """Скачать/проверить корпус и записать манифест.

    Возвращает манифест. При любой ошибке — FetchError, частичный корпус
    манифест не получает.
    """
    root = Path(corpus_dir) if corpus_dir is not None else CORPUS_DIR
    manifest = _read_existing_manifest(root)
    _check_manifest(manifest)

    downloaded = 0
    skipped = 0
    total_bytes = 0
    files: list[dict[str, Any]] = []
    for source in SOURCES:
        target = root / source["local_path"]
        expected_sha = source["sha256"]
        expected_size = int(source["bytes"])
        if target.is_file():
            actual_sha = _sha256_file(target)
            actual_size = target.stat().st_size
            if actual_sha == expected_sha and actual_size == expected_size:
                skipped += 1
                total_bytes += actual_size
                files.append({**source, "status": "skipped"})
                continue
            if offline:
                raise FetchError(
                    f"sha256/size не совпали: {target} "
                    f"({actual_sha}, {actual_size} Б вместо {expected_sha}, {expected_size} Б)"
                )
            # Онлайн-режим: битый файл перекачивается.
        elif offline:
            raise FetchError(f"нет файла в offline-режиме: {target}")

        data = _download(source["url"])
        actual_sha = _sha256(data)
        if actual_sha != expected_sha or len(data) != expected_size:
            raise FetchError(
                f"sha256/size не совпали после скачивания: {source['url']} "
                f"({actual_sha}, {len(data)} Б вместо {expected_sha}, {expected_size} Б)"
            )
        _atomic_write(target, data)
        downloaded += 1
        total_bytes += len(data)
        files.append({**source, "status": "downloaded"})

    if len(files) != EXPECTED_COUNT:
        raise FetchError(f"собрано {len(files)} файлов вместо {EXPECTED_COUNT}")
    if total_bytes != EXPECTED_BYTES:
        raise FetchError(f"суммарный размер {total_bytes} Б вместо {EXPECTED_BYTES} Б")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload: dict[str, Any] = {
        "schema": "day21-sources/1",
        "corpus": "flowable-8.0.0",
        "engine_ref": ENGINE_REF,
        "examples_ref": EXAMPLES_REF,
        "asset": {
            "name": "flowable-8.0.0.zip",
            "bytes": 101332703,
            "sha256": "d0f9ad0b7b2170881d66928178cf31c66084f1d6e3ffe6237afb32d8e9f4ad1d",
            "downloaded": False,
        },
        "fetched_at": now,
        "count": len(files),
        "bytes_total": total_bytes,
        "downloaded": downloaded,
        "skipped": skipped,
        "files": files,
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write(root / "manifest.sources.json", encoded.encode("utf-8"))
    _atomic_write(root / "sources.json", encoded.encode("utf-8"))
    _write_sources_md(payload, root)
    return payload


def _write_sources_md(manifest: dict[str, Any], corpus_dir: Path) -> None:
    lines = [
        "# Источники корпуса day-21",
        "",
        "Flowable 8.0.0. Docs и Java — тег `flowable-8.0.0`; BPMN — `flowable-examples`",
        f"commit `{EXAMPLES_REF}`. ZIP релиза не скачивается, он только для сверки.",
        "",
        f"Файлов: {manifest['count']}; байт: {manifest['bytes_total']}; "
        f"скачано сейчас: {manifest['downloaded']}; пропущено по sha256: {manifest['skipped']}.",
        f"Манифест: `{corpus_dir.as_posix()}/manifest.sources.json`.",
        "",
        "| # | Часть | Локальный путь | Байт | sha256 | URL |",
        "|---|---|---|---|---|---|",
    ]
    for index, item in enumerate(manifest["files"], start=1):
        lines.append(
            f"| {index} | {item['part']} | `{item['local_path']}` | {item['bytes']} | "
            f"`{item['sha256']}` | {item['url']} |"
        )
    lines.append("")
    SOURCES_MD.parent.mkdir(parents=True, exist_ok=True)
    SOURCES_MD.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(prog="python -m app.day21_fetch")
    sub = parser.add_subparsers(dest="command", required=True)
    fetch_parser = sub.add_parser("fetch", help="скачать и проверить корпус")
    fetch_parser.add_argument(
        "--offline",
        action="store_true",
        help="не ходить в сеть: только проверка уже скачанного",
    )
    args = parser.parse_args(argv)
    if args.command != "fetch":
        parser.error(f"неизвестная команда: {args.command}")
    try:
        manifest = fetch(offline=bool(args.offline))
    except FetchError as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 2
    print(
        f"Корпус: {manifest['count']} файлов, {manifest['bytes_total']} Б; "
        f"скачано {manifest['downloaded']}, пропущено {manifest['skipped']}"
    )
    print(f"Манифест: {CORPUS_DIR / 'manifest.sources.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
