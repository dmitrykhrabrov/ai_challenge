"""Day 21: разбор корпуса Flowable 8, три стратегии нарезки, индекс.

Пайплайн:
1. ``load_corpus`` читает 32 файла из ``data/flowable8`` и сверяет sha256.
2. Разбор: Markdown (заголовки/списки/таблицы/код), Java (пакет, импорты,
   класс, поля, методы), BPMN (process/lane/flowNode/sequenceFlow/
   extensionElements/formProperty; ``bpmndi`` отбрасывается).
3. Нарезка: ``fixed`` (800/700), ``structural`` (единицы раздел/класс/метод/
   process/lane, ≤ 800, 800–1200 с ``oversized``), ``ast_java`` на
   tree-sitter (class/method/field, импорты отдельно, fallback на structural).
4. Эмбеддинги OpenAI ``text-embedding-3-small`` (1536, cosine, L2), кэш по
   ``text_hash``, Qdrant local и JSON-экспорт.

Размер чанка и инварианты — по ``chars`` без префикса; ``embedded_chars`` —
с префиксом ``title | section``. ``chunk_id`` = sha256(doc_id|section|
нормализованный текст|occurrence).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

from app import config
from app.day21_fetch import SOURCES

SCHEMA = "day21-index/1"
EMBEDDER_ID = "openai:text-embedding-3-small"
EMBEDDING_DIM = 1536
METRIC = "cosine"
NORMALIZATION = "l2"

FIXED_SIZE = 800
FIXED_STEP = 700
STRUCTURAL_SOFT = 800
STRUCTURAL_HARD = 1200
STRUCTURAL_TARGET = 700
OVERLAP = 100
AST_MAX = 1200
AST_LARGE_BYTES = 20_000

COLLECTIONS = {
    "fixed": "day21_fixed",
    "structural": "day21_structural",
    "ast_java": "day21_ast",
}

STRATEGY_PARAMS: dict[str, dict[str, Any]] = {
    "fixed": {"size": FIXED_SIZE, "step": FIXED_STEP, "overlap": FIXED_SIZE - FIXED_STEP},
    "structural": {
        "target": STRUCTURAL_TARGET,
        "soft_max": STRUCTURAL_SOFT,
        "hard_max": STRUCTURAL_HARD,
        "overlap": OVERLAP,
        "units": "section|java class/member|bpmn process/lane",
    },
    "ast_java": {
        "grammar": "tree-sitter-java",
        "max_chars": AST_MAX,
        "large_file_bytes": AST_LARGE_BYTES,
        "fallback": "structural",
    },
}

SCOPE = {"fixed": "corpus", "structural": "corpus", "ast_java": "code"}

CALIBRATION_CONTROL = ["kubernetes", "helm"]
CALIBRATION_THEMATIC = [
    "Lane в BPMN-модели Flowable",
    "sequence flow",
    "process instance migration",
    "exclusive gateway",
]


class CorpusError(RuntimeError):
    """Корпус неполный или хэши не совпали."""


class EmbeddingUnavailable(RuntimeError):
    """Нет ключа/сети для эмбеддингов. Тихий fallback запрещён."""


# ---------------------------------------------------------------------------
# Модели
# ---------------------------------------------------------------------------


@dataclass
class Unit:
    section: str
    kind: str
    start: int
    end: int
    text: str


@dataclass
class Document:
    doc_id: str
    source: str
    title: str
    doc_type: str
    doc_hash: str
    text: str
    units: list[Unit] = field(default_factory=list)


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    source: str
    title: str
    section: str
    kind: str
    start: int
    end: int
    chars: int
    embedded_chars: int
    text_hash: str
    strategy: str
    params: dict[str, Any]
    embedder: str
    dim: int
    occurrence: int
    oversized: bool
    parse_error: bool
    indexed_at: str
    text: str
    starts_unit: bool = False
    unit_index: int = -1

    def meta(self, *, include_text: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "source": self.source,
            "title": self.title,
            "section": self.section,
            "kind": self.kind,
            "start": self.start,
            "end": self.end,
            "chars": self.chars,
            "embedded_chars": self.embedded_chars,
            "text_hash": self.text_hash,
            "strategy": self.strategy,
            "params": self.params,
            "embedder": self.embedder,
            "dim": self.dim,
            "occurrence": self.occurrence,
            "oversized": self.oversized,
            "parse_error": self.parse_error,
            "indexed_at": self.indexed_at,
        }
        if include_text:
            payload["text"] = self.text
        return payload


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _grammar_version() -> str:
    """Версия грамматики попадает в манифест, requirements фиксирует её же."""
    try:
        from importlib.metadata import version

        return version("tree-sitter-java")
    except Exception:  # noqa: BLE001 - пакет ещё не установлен
        return "unknown"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def embedding_text(title: str, section: str, text: str) -> str:
    """Текст, который уходит в эмбеддер: префикс title+section."""
    return f"{title} | {section}\n{text}"


def _percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(fraction * len(ordered))) - 1))
    return ordered[index]


# ---------------------------------------------------------------------------
# Разбор Markdown
# ---------------------------------------------------------------------------


def _clean_inline(line: str) -> str:
    value = html.unescape(line)
    value = re.sub(r"<!--.*?-->", "", value)
    value = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"`([^`]*)`", r"\1", value)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"(\*\*|__)(.+?)\1", r"\2", value)
    value = re.sub(r"[ \t]+$", "", value)
    return value


def parse_markdown(doc_id: str, source: str, raw: str, doc_hash: str) -> Document:
    lines: list[str] = []
    sections: list[str] = []
    kinds: list[str] = []
    heading_flags: list[bool] = []
    block_ids: list[int] = []
    heading_stack: list[tuple[int, str]] = []
    title = ""
    in_fence = False
    block_id = 0
    for raw_line in raw.splitlines():
        stripped = raw_line.strip()
        is_heading = False
        if in_fence:
            if stripped.startswith("```"):
                in_fence = False
                continue
            cleaned = raw_line.rstrip()
            kind = "code"
        elif stripped.startswith("```"):
            in_fence = True
            continue
        elif raw_line.startswith("    ") or raw_line.startswith("\t"):
            # Indented code block: разметку внутри не трогаем (XML/Java примеры),
            # но убираем сам отступ разметки.
            cleaned = raw_line[4:] if raw_line.startswith("    ") else raw_line[1:]
            cleaned = cleaned.rstrip()
            kind = "code"
        else:
            match = re.match(r"^(#{1,6})\s+(.*?)\s*$", raw_line)
            if match:
                level = len(match.group(1))
                heading = _clean_inline(match.group(2)).strip()
                if level == 1 and not title:
                    title = heading
                heading_stack = [item for item in heading_stack if item[0] < level]
                heading_stack.append((level, heading))
                cleaned = heading
                kind = "text"
                is_heading = True
                block_id += 1
            else:
                cleaned = _clean_inline(raw_line)
                if stripped.startswith("|"):
                    kind = "table"
                elif re.match(r"^\s*([-*+]|\d+\.)\s+", raw_line):
                    kind = "list"
                else:
                    kind = "text"
        lines.append(cleaned)
        sections.append(" > ".join(item[1] for item in heading_stack))
        kinds.append(kind)
        heading_flags.append(is_heading)
        block_ids.append(block_id)

    text = "\n".join(lines)
    starts: list[int] = []
    offset = 0
    for index, line in enumerate(lines):
        if index:
            offset += 1
        starts.append(offset)
        offset += len(line)

    units: list[Unit] = []
    index = 0
    while index < len(lines):
        block = block_ids[index]
        end_index = index
        while end_index + 1 < len(lines) and block_ids[end_index + 1] == block:
            end_index += 1
        start = starts[index]
        end = starts[end_index] + len(lines[end_index])
        if text[start:end].strip():
            body_kinds = [
                kinds[pos]
                for pos in range(index, end_index + 1)
                if lines[pos].strip() and not heading_flags[pos]
            ]
            if body_kinds and all(kind == "table" for kind in body_kinds):
                kind = "table"
            elif body_kinds and all(kind == "list" for kind in body_kinds):
                kind = "list"
            elif body_kinds and all(kind == "code" for kind in body_kinds):
                kind = "code"
            else:
                kind = "text"
            units.append(
                Unit(
                    section=sections[index],
                    kind=kind,
                    start=start,
                    end=end,
                    text=text[start:end],
                )
            )
        index = end_index + 1

    if not title:
        title = Path(doc_id).stem
    return Document(
        doc_id=doc_id,
        source=source,
        title=title,
        doc_type="docs",
        doc_hash=doc_hash,
        text=text,
        units=units,
    )


# ---------------------------------------------------------------------------
# Разбор Java (structural, без tree-sitter)
# ---------------------------------------------------------------------------


def _code_mask(text: str) -> list[bool]:
    """True там, где символ относится к коду, а не к строке/комментарию."""
    mask = [True] * len(text)
    index = 0
    state = "code"
    while index < len(text):
        char = text[index]
        nxt = text[index + 1] if index + 1 < len(text) else ""
        if state == "code":
            if char == "/" and nxt == "/":
                mask[index] = mask[index + 1] = False
                state = "line"
                index += 2
                continue
            if char == "/" and nxt == "*":
                mask[index] = mask[index + 1] = False
                state = "block"
                index += 2
                continue
            if char in "\"'":
                mask[index] = False
                state = char
            index += 1
        elif state == "line":
            if char == "\n":
                state = "code"
            else:
                mask[index] = False
            index += 1
        elif state == "block":
            mask[index] = False
            if char == "*" and nxt == "/":
                mask[index + 1] = False
                state = "code"
                index += 2
                continue
            index += 1
        else:  # строка
            mask[index] = False
            if char == "\\":
                if index + 1 < len(text):
                    mask[index + 1] = False
                index += 2
                continue
            if char == state:
                state = "code"
            index += 1
    return mask


def _brace_depths(text: str) -> tuple[list[int], list[bool]]:
    depths = [0] * len(text)
    mask = _code_mask(text)
    depth = 0
    for index, char in enumerate(text):
        depths[index] = depth
        if not mask[index]:
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
    return depths, mask


def _line_start(text: str, position: int) -> int:
    return text.rfind("\n", 0, position) + 1


def _line_end(text: str, position: int) -> int:
    found = text.find("\n", position)
    return len(text) if found < 0 else found


_JAVA_TYPE = re.compile(
    r"\b(class|interface|enum|record)\s+([A-Za-z_]\w*)"
)


def _java_members(section: str, piece: str) -> str:
    type_match = _JAVA_TYPE.search(piece)
    if type_match:
        return f"{section} > {type_match.group(2)}"
    signature = piece.split("{", 1)[0]
    signature = signature.split(";", 1)[0]
    method_match = re.findall(r"([A-Za-z_]\w*)\s*\(", signature)
    if method_match and "(" in signature:
        return f"{section} > {method_match[-1]}"
    field_match = re.findall(r"([A-Za-z_]\w*)\s*(?:=|;)", piece)
    if field_match:
        return f"{section} > {field_match[-1]}"
    return f"{section} > member"


def _build_java_units(text: str, mask: list[bool], depths: list[int]) -> list[Unit]:
    matches = list(_JAVA_TYPE.finditer(text))
    types: list[tuple[int, int, str]] = []
    for match in matches:
        start = _line_start(text, match.start())
        if depths[start] != 0 or not mask[match.start()]:
            continue
        open_brace = text.find("{", match.end())
        if open_brace < 0 or depths[open_brace] != 0:
            continue
        close_brace = -1
        for index in range(open_brace + 1, len(text)):
            if text[index] == "}" and depths[index] == 1:
                close_brace = index
                break
        if close_brace < 0:
            continue
        types.append((start, open_brace, match.group(2)))
    if not types:
        stripped = text.strip()
        if not stripped:
            return []
        start = text.find(stripped)
        return [Unit("source", "code", start, start + len(stripped), stripped)]

    ranges: list[tuple[int, int, str, str]] = []
    if types[0][0] > 0 and text[: types[0][0]].strip():
        ranges.append((0, types[0][0], "package/imports", "code"))
    for position, (start, open_brace, name) in enumerate(types):
        next_start = types[position + 1][0] if position + 1 < len(types) else len(text)
        ranges.append((start, open_brace + 1, name, "code"))
        member_start = open_brace + 1
        index = open_brace + 1
        while index < next_start:
            if depths[index] == 1 and mask[index] and text[index] in ";}":
                if index + 1 > member_start:
                    piece = text[member_start : index + 1]
                    if piece.strip() and not re.fullmatch(r"[\s};]*", piece):
                        ranges.append(
                            (member_start, index + 1, _java_members(name, piece), "code")
                        )
                member_start = index + 1
            index += 1
        if member_start < next_start and text[member_start:next_start].strip():
            piece = text[member_start:next_start]
            ranges.append((member_start, next_start, _java_members(name, piece), "code"))

    return _ranges_to_units(text, ranges)


def _ranges_to_units(
    text: str,
    ranges: list[tuple[int, int, str, str]],
    *,
    synthetic: dict[int, str] | None = None,
) -> list[Unit]:
    """Сортирует диапазоны и делает их непрерывными: промежутки уходят
    следующему чанку, последний забирает хвост."""
    ranges = [item for item in ranges if item[1] > item[0]]
    if not ranges:
        return []
    ranges.sort(key=lambda item: (item[0], item[1]))
    units: list[Unit] = []
    previous_end = 0
    for index, (start, end, section, kind) in enumerate(ranges):
        if end <= previous_end:
            continue
        start = previous_end
        end = min(max(end, start + 1), len(text))
        if end <= start:
            continue
        unit_text = text[start:end]
        if synthetic and index in synthetic:
            unit_text = synthetic[index]
        if unit_text.strip():
            units.append(Unit(section=section, kind=kind, start=start, end=end, text=unit_text))
        previous_end = end
    if units and units[-1].end < len(text):
        tail = text[units[-1].end :]
        if tail.strip():
            last = units[-1]
            units[-1] = Unit(
                section=last.section,
                kind=last.kind,
                start=last.start,
                end=len(text),
                text=text[last.start : len(text)],
            )
    return units


def parse_java(doc_id: str, source: str, raw: str, doc_hash: str) -> Document:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    depths, mask = _brace_depths(text)
    units = _build_java_units(text, mask, depths)
    title = Path(doc_id).stem
    for match in _JAVA_TYPE.finditer(text):
        if mask[match.start()] and depths[_line_start(text, match.start())] == 0:
            title = match.group(2)
            break
    return Document(
        doc_id=doc_id,
        source=source,
        title=title,
        doc_type="java",
        doc_hash=doc_hash,
        text=text,
        units=units,
    )


# ---------------------------------------------------------------------------
# Разбор BPMN
# ---------------------------------------------------------------------------

_FLOW_NODE_TAGS = {
    "startEvent",
    "endEvent",
    "intermediateCatchEvent",
    "intermediateThrowEvent",
    "boundaryEvent",
    "userTask",
    "serviceTask",
    "scriptTask",
    "manualTask",
    "businessRuleTask",
    "sendTask",
    "receiveTask",
    "callActivity",
    "task",
    "exclusiveGateway",
    "parallelGateway",
    "inclusiveGateway",
    "eventBasedGateway",
    "complexGateway",
    "subProcess",
    "adHocSubProcess",
    "transaction",
}
_OTHER_TAGS = {
    "sequenceFlow",
    "dataObject",
    "dataObjectReference",
    "association",
    "textAnnotation",
    "group",
    "messageFlow",
}
_BPMN_SKIP = {
    "BPMNDiagram",
    "BPMNPlane",
    "BPMNEdge",
    "BPMNShape",
    "BPMNLabel",
    "extensionElements",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _bpmn_attrs(element: ET.Element) -> str:
    parts: list[str] = []
    for key, value in element.attrib.items():
        name = _local(key)
        if name.startswith("xmlns") or name == "schemaLocation":
            continue
        if not value or len(value) > 120:
            continue
        parts.append(f'{name}="{value}"')
    return " ".join(parts)


def _bpmn_line(tag: str, element: ET.Element) -> str:
    attrs = _bpmn_attrs(element)
    return f"{tag} {attrs}".strip()


def _raw_xml(element: ET.Element) -> str:
    """XML элемента без префиксов ns0/ns1 — читается как код документа."""
    raw = ET.tostring(element, encoding="unicode")
    raw = re.sub(r'\s+ns\d+="[^"]*"', "", raw)
    raw = re.sub(r"ns\d+:", "", raw)
    # incoming/outgoing дублируют sourceRef/targetRef sequenceFlow.
    raw = re.sub(r"<incoming>.*?</incoming>", "", raw)
    raw = re.sub(r"<outgoing>.*?</outgoing>", "", raw)
    return re.sub(r">\s+<", "><", raw)


def _bpmn_extension_lines(element: ET.Element) -> list[str]:
    lines: list[str] = []
    extensions = None
    for child in element:
        if _local(child.tag) == "extensionElements":
            extensions = child
            break
    if extensions is None:
        return lines
    for child in extensions.iter():
        if child is extensions:
            continue
        tag = _local(child.tag)
        if tag in _BPMN_SKIP:
            continue
        attrs = _bpmn_attrs(child)
        text = (child.text or "").strip()
        line = f"{tag} {attrs}".strip()
        if text:
            line = f"{line} — {text}"
        lines.append(line)
    return lines


def _bpmn_child_lines(element: ET.Element) -> list[str]:
    """Содержимое элемента: conditionExpression, incoming/outgoing, documentation."""
    lines: list[str] = []
    skip = (
        _FLOW_NODE_TAGS
        | _OTHER_TAGS
        | {"laneSet", "lane", "flowNodeRef", "extensionElements"}
    )
    for child in element:
        tag = _local(child.tag)
        if tag in skip:
            continue
        attrs = _bpmn_attrs(child)
        text = (child.text or "").strip()
        line = f"{tag} {attrs}".strip()
        if text:
            line = f"{line} — {text}"
        if line:
            lines.append(line)
    return lines


def parse_bpmn(doc_id: str, source: str, raw: str, doc_hash: str) -> Document:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise CorpusError(f"BPMN не разобрался: {doc_id}: {exc}") from exc
    blocks: list[tuple[str, list[str]]] = []
    block_index: dict[str, int] = {}
    title = Path(doc_id).stem

    def add(section: str, line: str) -> None:
        if section not in block_index:
            block_index[section] = len(blocks)
            blocks.append((section, []))
        blocks[block_index[section]][1].append(line)

    processes = [element for element in root.iter() if _local(element.tag) == "process"]
    for process in processes:
        process_id = process.get("id") or "process"
        process_name = process.get("name") or ""
        if title == Path(doc_id).stem and (process_name or process.get("id")):
            title = process_name or process_id
        process_section = f"process {process_id}"
        add(process_section, _bpmn_line("process", process))
        for child in process:
            if _local(child.tag) == "documentation":
                add(process_section, f"documentation {(child.text or '').strip()}")
        lane_names: dict[str, str] = {}
        node_lane: dict[str, str] = {}
        for element in process.iter():
            if _local(element.tag) != "lane":
                continue
            lane_id = element.get("id") or "lane"
            lane_names[lane_id] = element.get("name") or lane_id
            refs = [
                (ref.text or "").strip()
                for ref in element
                if _local(ref.tag) == "flowNodeRef" and (ref.text or "").strip()
            ]
            section = f"{process_section} > lane {lane_id}"
            add(section, _bpmn_line("lane", element))
            for ref in refs:
                node_lane[ref] = lane_id
                add(section, f"flowNodeRef {ref}")
        sequence_flows: list[str] = []
        other_lines: list[str] = []

        def walk(parent: ET.Element, prefix: str) -> None:
            for child in parent:
                tag = _local(child.tag)
                if tag in _BPMN_SKIP or tag in {"documentation", "laneSet", "lane", "flowNodeRef"}:
                    continue
                child_id = child.get("id") or ""
                if tag == "sequenceFlow":
                    line = _bpmn_line(tag, child)
                    extra = _bpmn_child_lines(child)
                    if extra:
                        line = line + " " + " ".join(extra)
                    sequence_flows.append(line)
                    continue
                if tag in _FLOW_NODE_TAGS:
                    lane_id = node_lane.get(child_id)
                    lane_part = f" > lane {lane_id}" if lane_id else ""
                    section = f"{prefix}{lane_part} > {tag} {child_id}".strip()
                    if tag in {"subProcess", "adHocSubProcess", "transaction"}:
                        add(section, _bpmn_line(tag, child))
                        for line in _bpmn_child_lines(child):
                            add(section, line)
                        for line in _bpmn_extension_lines(child):
                            add(section, line)
                        walk(child, f"{prefix} > subProcess {child_id}")
                    else:
                        add(section, _raw_xml(child))
                    continue
                if tag in _OTHER_TAGS:
                    lane_id = node_lane.get(child_id)
                    lane_part = f" > lane {lane_id}" if lane_id else ""
                    section = f"{prefix}{lane_part} > {tag}".strip()
                    add(section, _raw_xml(child))
                    continue
                # dataObjectReference и прочие слои процесса — в общий блок.
                if child_id:
                    other_lines.append(_bpmn_line(tag, child))

        walk(process, process_section)
        if sequence_flows:
            add(f"{process_section} > sequenceFlow", "\n".join(sequence_flows))
        if other_lines:
            add(f"{process_section} > elements", "\n".join(other_lines))

    lines: list[str] = []
    units: list[Unit] = []
    offset = 0
    for section, block_lines in blocks:
        block_text = "\n".join(block_lines)
        if not block_text.strip():
            continue
        if lines:
            offset += 2
        start = offset
        lines.append(block_text)
        offset += len(block_text)
        units.append(Unit(section=section, kind="xml", start=start, end=offset, text=block_text))
    text = "\n\n".join(lines)
    return Document(
        doc_id=doc_id,
        source=source,
        title=title,
        doc_type="bpmn",
        doc_hash=doc_hash,
        text=text,
        units=units,
    )


# ---------------------------------------------------------------------------
# Загрузка корпуса
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def corpus_hash(entries: Iterable[tuple[str, str]]) -> str:
    joined = "\n".join(f"{source}:{digest}" for source, digest in sorted(entries))
    return _sha256_text(joined)


def load_corpus(corpus_dir: Path | str | None = None) -> list[Document]:
    root = Path(corpus_dir) if corpus_dir is not None else config.DAY21_CORPUS_DIR
    missing = [row["local_path"] for row in SOURCES if not (root / row["local_path"]).is_file()]
    if missing:
        raise CorpusError(
            f"корпус неполный: нет {len(missing)} файлов, первый — {root / missing[0]}; "
            "сначала python -m app.day21_fetch fetch"
        )
    documents: list[Document] = []
    for row in SOURCES:
        path = root / row["local_path"]
        digest = _sha256_file(path)
        if digest != row["sha256"]:
            raise CorpusError(f"sha256 не совпал: {path}")
        raw = path.read_text(encoding="utf-8-sig")
        if row["doc_type"] == "docs":
            document = parse_markdown(row["local_path"], row["source"], raw, digest)
        elif row["doc_type"] == "java":
            document = parse_java(row["local_path"], row["source"], raw, digest)
        else:
            document = parse_bpmn(row["local_path"], row["source"], raw, digest)
        documents.append(document)
    return documents


# ---------------------------------------------------------------------------
# Нарезка
# ---------------------------------------------------------------------------


def _section_at(document: Document, position: int) -> tuple[str, str]:
    for unit in document.units:
        if unit.start <= position < unit.end:
            return unit.section, unit.kind
    if document.units:
        return document.units[-1].section, document.units[-1].kind
    return "document", "text"


def _make_chunk(
    document: Document,
    *,
    text: str,
    start: int,
    end: int,
    section: str,
    kind: str,
    strategy: str,
    params: dict[str, Any],
    embedder: str,
    dim: int,
    occurrence: dict[tuple[str, str, str], int],
    oversized: bool,
    parse_error: bool,
    starts_unit: bool,
    unit_index: int,
) -> Chunk:
    normalized = _normalize_text(text)
    key = (document.doc_id, section, normalized)
    number = occurrence.get(key, 0) + 1
    occurrence[key] = number
    chunk_id = _sha256_text(f"{document.doc_id}|{section}|{normalized}|{number}")
    embedded = embedding_text(document.title, section, text)
    return Chunk(
        chunk_id=chunk_id,
        doc_id=document.doc_id,
        source=document.source,
        title=document.title,
        section=section,
        kind=kind,
        start=start,
        end=end,
        chars=len(text),
        embedded_chars=len(embedded),
        text_hash=_sha256_text(embedded),
        strategy=strategy,
        params=params,
        embedder=embedder,
        dim=dim,
        occurrence=number,
        oversized=oversized,
        parse_error=parse_error,
        indexed_at=_now(),
        text=text,
        starts_unit=starts_unit,
        unit_index=unit_index,
    )


def chunk_fixed(
    document: Document,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    occurrence: dict[tuple[str, str, str], int] = {}
    text = document.text
    start = 0
    while start < len(text):
        end = min(start + FIXED_SIZE, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind(" "), window.rfind("\n"))
            if cut >= FIXED_STEP:
                end = start + cut + 1
        piece = text[start:end]
        if piece.strip():
            section, kind = _section_at(document, start)
            chunks.append(
                _make_chunk(
                    document,
                    text=piece,
                    start=start,
                    end=end,
                    section=section,
                    kind=kind,
                    strategy="fixed",
                    params=STRATEGY_PARAMS["fixed"],
                    embedder=embedder,
                    dim=dim,
                    occurrence=occurrence,
                    oversized=False,
                    parse_error=False,
                    starts_unit=False,
                    unit_index=-1,
                )
            )
        start += FIXED_STEP
    return chunks


def _snap_end(text: str, start: int, end: int) -> int:
    low = min(end, start + 350)
    for marker in ("\n\n", "\n", ". ", "! ", "? ", "; ", ": "):
        found = text.rfind(marker, low, end)
        if found >= low:
            return found + len(marker)
    found = text.rfind(" ", low, end)
    if found >= low:
        return found + 1
    return end


def _snap_tail_start(text: str, boundary: int, position: int) -> int:
    for index in range(boundary, position):
        if index > 0 and text[index - 1] == "\n":
            return index
        if index > 1 and text[index - 1] == " " and text[index - 2] in ".!?…;:":
            return index
    index = boundary
    while index < position and not text[index].isspace():
        index += 1
    return min(index, position)


def _split_unit(text: str) -> list[tuple[str, int, int]]:
    """Делит длинную единицу на куски ≤ 800: цель 700 + overlap ≤ 100."""
    pieces: list[tuple[str, int, int]] = []
    position = 0
    while position < len(text):
        end = min(position + STRUCTURAL_TARGET, len(text))
        if end < len(text):
            end = _snap_end(text, position, end)
        prefix_start = position
        if position > 0:
            prefix_start = _snap_tail_start(text, max(0, position - OVERLAP), position)
        piece = text[prefix_start:end]
        if piece.strip():
            pieces.append((piece, prefix_start, end))
        if end >= len(text):
            break
        position = end
    return pieces


def chunk_structural(
    document: Document,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    occurrence: dict[tuple[str, str, str], int] = {}
    for unit_index, unit in enumerate(document.units):
        text = unit.text
        if not text.strip():
            continue
        if len(text) <= STRUCTURAL_SOFT:
            chunks.append(
                _make_chunk(
                    document,
                    text=text,
                    start=unit.start,
                    end=unit.end,
                    section=unit.section,
                    kind=unit.kind,
                    strategy="structural",
                    params=STRATEGY_PARAMS["structural"],
                    embedder=embedder,
                    dim=dim,
                    occurrence=occurrence,
                    oversized=False,
                    parse_error=False,
                    starts_unit=True,
                    unit_index=unit_index,
                )
            )
            continue
        if len(text) <= STRUCTURAL_HARD:
            chunks.append(
                _make_chunk(
                    document,
                    text=text,
                    start=unit.start,
                    end=unit.end,
                    section=unit.section,
                    kind=unit.kind,
                    strategy="structural",
                    params=STRATEGY_PARAMS["structural"],
                    embedder=embedder,
                    dim=dim,
                    occurrence=occurrence,
                    oversized=True,
                    parse_error=False,
                    starts_unit=True,
                    unit_index=unit_index,
                )
            )
            continue
        for piece_index, (piece, relative_start, relative_end) in enumerate(_split_unit(text)):
            chunks.append(
                _make_chunk(
                    document,
                    text=piece,
                    start=unit.start + relative_start,
                    end=unit.start + relative_end,
                    section=unit.section,
                    kind=unit.kind,
                    strategy="structural",
                    params=STRATEGY_PARAMS["structural"],
                    embedder=embedder,
                    dim=dim,
                    occurrence=occurrence,
                    oversized=len(piece) > STRUCTURAL_HARD,
                    parse_error=False,
                    starts_unit=piece_index == 0,
                    unit_index=unit_index,
                )
            )
    return chunks


# ---------------------------------------------------------------------------
# AST Java
# ---------------------------------------------------------------------------

_PARSER: Any = None


def _java_parser() -> Any:
    global _PARSER
    if _PARSER is not None:
        return _PARSER
    import tree_sitter
    import tree_sitter_java

    language = tree_sitter.Language(tree_sitter_java.language())
    try:
        parser = tree_sitter.Parser(language)
    except TypeError:  # старый API tree-sitter
        parser = tree_sitter.Parser()
        parser.set_language(language)
    _PARSER = parser
    return parser


def _node_text(text: str, node: Any) -> str:
    return text[node.start_byte : node.end_byte]


def _has_parse_errors(root: Any) -> bool:
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or getattr(node, "is_missing", False):
            return True
        stack.extend(node.children)
    return bool(root.has_error)


def _ast_type_ranges(text: str, node: Any, path: str) -> list[dict[str, Any]]:
    ranges: list[dict[str, Any]] = []
    name_node = node.child_by_field_name("name")
    name = _node_text(text, name_node) if name_node is not None else path.split(" > ")[-1]
    section = f"{path} > {name}".strip(" >") if path else name
    body = node.child_by_field_name("body")
    if body is None:
        return [{"start": node.start_byte, "end": node.end_byte, "section": section, "kind": "code"}]
    header_end = body.start_byte + 1
    ranges.append({"start": node.start_byte, "end": header_end, "section": section, "kind": "code", "node": node})
    for child in body.children:
        child_type = child.type
        if child_type in {"method_declaration", "constructor_declaration"}:
            child_name_node = child.child_by_field_name("name")
            child_name = _node_text(text, child_name_node) if child_name_node else "method"
            ranges.append(
                {
                    "start": child.start_byte,
                    "end": child.end_byte,
                    "section": f"{section} > {child_name}",
                    "kind": "code",
                    "node": child,
                }
            )
        elif child_type == "field_declaration":
            field_name = "field"
            for declarator in child.children:
                if declarator.type == "variable_declarator":
                    name_child = declarator.child_by_field_name("name")
                    if name_child is not None:
                        field_name = _node_text(text, name_child)
                        break
            ranges.append(
                {
                    "start": child.start_byte,
                    "end": child.end_byte,
                    "section": f"{section} > {field_name}",
                    "kind": "code",
                    "node": child,
                }
            )
        elif child_type in {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        }:
            ranges.extend(_ast_type_ranges(text, child, section))
        elif child_type == "block":
            ranges.append(
                {
                    "start": child.start_byte,
                    "end": child.end_byte,
                    "section": f"{section} > initializer",
                    "kind": "code",
                    "node": child,
                }
            )
    return ranges


def _split_large_method(text: str, node: Any, section: str) -> list[dict[str, Any]]:
    body = node.child_by_field_name("body")
    if body is None:
        return [{"start": node.start_byte, "end": node.end_byte, "section": section, "kind": "code"}]
    signature = text[node.start_byte : body.start_byte + 1]
    statements = [
        child
        for child in body.children
        if child.type not in {"{", "}"}
    ]
    pieces: list[dict[str, Any]] = []
    current: list[Any] = []
    current_chars = len(signature)
    for statement in statements:
        size = statement.end_byte - statement.start_byte
        if current and current_chars + size > AST_MAX:
            body_text = text[current[0].start_byte : current[-1].end_byte]
            pieces.append(
                {
                    "start": current[0].start_byte,
                    "end": current[-1].end_byte,
                    "section": section,
                    "kind": "code",
                    "text": f"{signature}\n{body_text}\n}}",
                }
            )
            current = []
            current_chars = len(signature)
        current.append(statement)
        current_chars += size
    if current:
        body_text = text[current[0].start_byte : current[-1].end_byte]
        pieces.append(
            {
                "start": current[0].start_byte,
                "end": node.end_byte,
                "section": section,
                "kind": "code",
                "text": f"{signature}\n{body_text}\n}}",
            }
        )
    return pieces


def ast_units(document: Document) -> list[Unit]:
    parser = _java_parser()
    source = document.text.encode("utf-8")
    tree = parser.parse(source)
    root = tree.root_node
    if _has_parse_errors(root):
        raise ValueError("в дереве есть ERROR/MISSING")
    text = document.text
    ranges: list[dict[str, Any]] = []
    imports_end = 0
    for child in root.children:
        if child.type in {"package_declaration", "import_declaration"}:
            imports_end = max(imports_end, child.end_byte)
        elif child.type in {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        }:
            ranges.extend(_ast_type_ranges(text, child, ""))
    if imports_end:
        ranges.append({"start": 0, "end": imports_end, "section": "package/imports", "kind": "code"})
    if not ranges:
        raise ValueError("в файле нет объявлений типов")
    ranges.sort(key=lambda item: (item["start"], item["end"]))
    # Длинные методы в файле > 20 КБ режутся по вложенным узлам.
    prepared: list[dict[str, Any]] = []
    for item in ranges:
        node = item.get("node")
        if (
            len(source) > AST_LARGE_BYTES
            and item["end"] - item["start"] > AST_MAX
            and node is not None
            and node.type in {"method_declaration", "constructor_declaration"}
        ):
            prepared.extend(_split_large_method(text, node, item["section"]))
        else:
            prepared.append(item)
    prepared.sort(key=lambda item: (item["start"], item["end"]))
    units: list[Unit] = []
    previous_end = 0
    for index, item in enumerate(prepared):
        start = previous_end
        end = min(max(item["end"], start + 1), len(text))
        if end <= start:
            continue
        piece_text = item.get("text") or text[start:end]
        if piece_text.strip():
            units.append(Unit(item["section"], "code", start, end, piece_text))
        previous_end = end
    if units and units[-1].end < len(text):
        last = units[-1]
        units[-1] = Unit(last.section, last.kind, last.start, len(text), text[last.start:])
    return units


def chunk_ast(
    document: Document,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    occurrence: dict[tuple[str, str, str], int] = {}
    fallback = False
    try:
        units = ast_units(document)
    except Exception:  # noqa: BLE001 - любое падение парсера = fallback
        fallback = True
        units = document.units
    for unit_index, unit in enumerate(units):
        chunks.append(
            _make_chunk(
                document,
                text=unit.text,
                start=unit.start,
                end=unit.end,
                section=unit.section,
                kind=unit.kind,
                strategy="ast_java_fallback" if fallback else "ast_java",
                params=STRATEGY_PARAMS["ast_java"],
                embedder=embedder,
                dim=dim,
                occurrence=occurrence,
                oversized=len(unit.text) > AST_MAX,
                parse_error=fallback,
                starts_unit=True,
                unit_index=unit_index,
            )
        )
    return chunks


def chunk_document(
    document: Document,
    strategy: str,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    if strategy == "fixed":
        return chunk_fixed(document, embedder=embedder, dim=dim)
    if strategy == "structural":
        return chunk_structural(document, embedder=embedder, dim=dim)
    if strategy == "ast_java":
        if document.doc_type != "java":
            return []
        return chunk_ast(document, embedder=embedder, dim=dim)
    raise ValueError(f"неизвестная стратегия: {strategy}")


def plan_chunks(
    documents: list[Document],
    strategy: str,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for document in documents:
        chunks.extend(
            chunk_document(document, strategy, embedder=embedder, dim=dim)
        )
    chunks.sort(key=lambda item: (item.doc_id, item.start, item.chunk_id))
    return chunks


# ---------------------------------------------------------------------------
# Метрики и сравнение
# ---------------------------------------------------------------------------


def _inside_code(document: Document, position: int) -> bool:
    if position <= 0 or position >= len(document.text):
        return False
    if document.doc_type == "java":
        depths, _mask = _brace_depths(document.text)
        return depths[position] > 1
    if document.doc_type == "docs":
        before = document.text[:position]
        return before.count("```") % 2 == 1
    return False


def _line_bounds(text: str, position: int) -> tuple[int, int, str]:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    if end < 0:
        end = len(text)
    return start, end, text[start:end]


def _mid_line(document: Document, position: int, pattern: re.Pattern[str]) -> bool:
    start, end, line = _line_bounds(document.text, position)
    if not pattern.match(line):
        return False
    return start < position < end


def assess_context(document: Document, chunk: Chunk) -> dict[str, Any]:
    """Явный предикат no_context.

    no_context = нет собственного заголовка/сигнатуры/шапки И одновременно
    начало с середины предложения/таблицы/тела метода/пункта, либо chars<200.
    """
    text = chunk.text
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    looks_header = bool(
        re.match(
            r"^(<|@|process |lane |sequenceFlow |dataObject |"
            r"public |protected |private |abstract |final |static |class |interface |enum |record |"
            r"void |[A-Za-z_][\w<>\[\], ]*\s+[A-Za-z_]\w*\s*\(|[-*+]\s|\d+\.\s|\|)",
            first_line.strip(),
        )
    )
    own_context = chunk.starts_unit or looks_header
    position = chunk.start
    mid_sentence = False
    if 0 < position < len(document.text):
        before = document.text[max(0, position - 200) : position].rstrip()
        if before:
            mid_sentence = before[-1] not in ".!?…:;"
        else:
            mid_sentence = False
    mid_code = _inside_code(document, position)
    mid_table = _mid_line(document, position, re.compile(r"^\s*\|"))
    mid_list = _mid_line(document, position, re.compile(r"^\s*([-*+]|\d+\.)\s+"))
    short = len(text) < 200
    triggers: list[str] = []
    if mid_sentence:
        triggers.append("mid_sentence")
    if mid_code:
        triggers.append("mid_code")
    if mid_table:
        triggers.append("mid_table")
    if mid_list:
        triggers.append("mid_list")
    if short:
        triggers.append("short")
    no_context = (not own_context) and bool(triggers)
    reasons: list[str] = []
    if no_context:
        reasons.append("no_header")
        reasons.extend(triggers)
    return {
        "no_context": no_context,
        "reasons": reasons,
        "own_context": own_context,
        "triggers": triggers,
    }


def _break_flags(document: Document, position: int) -> list[str]:
    text = document.text
    if position <= 0 or position >= len(text):
        return []
    flags: list[str] = []
    before = text[:position].rstrip()
    current = text[position]
    if before and before[-1] not in ".!?…:;\n" and (
        current.isalnum() or current in "\"«("
    ):
        flags.append("sentence")
    if _inside_code(document, position):
        flags.append("code")
    if _mid_line(document, position, re.compile(r"^\s*\|")):
        flags.append("table")
    if _mid_line(document, position, re.compile(r"^\s*([-*+]|\d+\.)\s+")):
        flags.append("list")
    return flags


def compute_metrics(
    documents: list[Document],
    chunks: list[Chunk],
    strategy: str,
) -> dict[str, Any]:
    by_doc: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        by_doc.setdefault(chunk.doc_id, []).append(chunk)
    for items in by_doc.values():
        items.sort(key=lambda item: (item.start, item.end, item.chunk_id))
    sizes = [chunk.chars for chunk in chunks]
    total_unique = len({chunk.text_hash for chunk in chunks})
    breaks = {"sentence": 0, "code": 0, "table": 0, "list": 0}
    chunks_with_break: set[str] = set()
    boundaries = 0
    documents_by_id = {document.doc_id: document for document in documents}
    for doc_id, items in by_doc.items():
        boundaries += max(0, len(items) - 1)
        document = documents_by_id.get(doc_id)
        if document is None:
            continue
        for index in range(len(items) - 1):
            flags = _break_flags(document, items[index].end)
            if flags:
                chunks_with_break.add(items[index].chunk_id)
            for flag in flags:
                breaks[flag] += 1
    no_context = 0
    no_context_reasons: dict[str, int] = {}
    for chunk in chunks:
        assessment = assess_context(documents_by_id[chunk.doc_id], chunk)
        if assessment["no_context"]:
            no_context += 1
            for reason in assessment["reasons"]:
                no_context_reasons[reason] = no_context_reasons.get(reason, 0) + 1
    return {
        "strategy": strategy,
        "scope": SCOPE[strategy],
        "documents": len(by_doc),
        "chunks": len(chunks),
        "chars": {
            "min": min(sizes) if sizes else 0,
            "median": int(sorted(sizes)[len(sizes) // 2]) if sizes else 0,
            "p90": _percentile(sizes, 0.9),
            "max": max(sizes) if sizes else 0,
            "mean": round(sum(sizes) / len(sizes), 1) if sizes else 0.0,
            "total": sum(sizes),
        },
        "boundaries": boundaries,
        "duplicates": len(chunks) - total_unique,
        "breaks": breaks,
        "chunks_with_break": len(chunks_with_break),
        "no_context": no_context,
        "no_context_reasons": no_context_reasons,
        "oversized": sum(1 for chunk in chunks if chunk.oversized),
        "parse_error": sum(1 for chunk in chunks if chunk.parse_error),
    }


def _subset(documents: list[Document], doc_type: str) -> list[Document]:
    return [document for document in documents if document.doc_type == doc_type]


def _summary(
    documents: list[Document],
    metrics: dict[str, dict[str, Any]],
    *,
    built: bool,
    threshold: float,
    calibration_ok: bool | None,
) -> str:
    lines = ["# День 21: сравнение нарезок", ""]
    for strategy in ("fixed", "structural", "ast_java"):
        item = metrics[strategy]
        chars = item["chars"]
        lines.append(
            f"{strategy}: {item['chunks']} чанков, "
            f"{chars['min']}/{chars['median']}/{chars['p90']}/{chars['max']} символов "
            f"(min/median/p90/max), разрывы п/к/т/л: "
            f"{item['breaks']['sentence']}/{item['breaks']['code']}/"
            f"{item['breaks']['table']}/{item['breaks']['list']}, "
            f"без контекста: {item['no_context']}, oversized: {item['oversized']}."
        )
    corpus_chars = sum(len(document.text) for document in documents)
    lines.append("")
    lines.append(f"Корпус: {len(documents)} файлов, {corpus_chars} символов.")
    lines.append(
        "Коллекции: day21_fixed, day21_structural, day21_ast; "
        f"порог {threshold:.2f}."
    )
    if built:
        lines.append("Индекс собран, эмбеддер text-embedding-3-small, 1536, cosine.")
    else:
        lines.append("Индекс не собран: нет эмбеддингов (нужен OPENAI_API_KEY).")
    if calibration_ok is False:
        lines.append("Калибровка порога не сошлась: контрольные запросы не пусты.")
    summary = "\n".join(lines)
    if len(summary) > 1200:
        raise RuntimeError(f"summary.md длиннее 1200 символов: {len(summary)}")
    return summary + "\n"


def _compare_markdown(
    documents: list[Document],
    metrics: dict[str, dict[str, Any]],
    *,
    threshold: float,
    calibration: dict[str, Any] | None,
) -> str:
    lines = [
        "# День 21: сравнение нарезок",
        "",
        f"Корпус: {len(documents)} файлов, "
        f"{sum(len(document.text) for document in documents)} символов; "
        f"документов docs/java/bpmn: "
        f"{len(_subset(documents, 'docs'))}/{len(_subset(documents, 'java'))}/"
        f"{len(_subset(documents, 'bpmn'))}.",
        "",
        "| Стратегия | Область | Чанки | min | median | p90 | max | Границы | Дубли | "
        "Разрыв предложения | кода | таблицы | списка | Без контекста | oversized | parse_error |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for strategy in ("fixed", "structural", "ast_java"):
        item = metrics[strategy]
        chars = item["chars"]
        lines.append(
            f"| {strategy} | {item['scope']} | {item['chunks']} | {chars['min']} | "
            f"{chars['median']} | {chars['p90']} | {chars['max']} | {item['boundaries']} | "
            f"{item['duplicates']} | {item['breaks']['sentence']} | {item['breaks']['code']} | "
            f"{item['breaks']['table']} | {item['breaks']['list']} | {item['no_context']} | "
            f"{item['oversized']} | {item['parse_error']} |"
        )
    java = _subset(documents, "java")
    if java:
        lines.extend(
            [
                "",
                "## AST на тех же .java",
                "",
                "| Версия | Чанки | min | median | p90 | max | Разрывы кода | Без контекста |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        for strategy in ("ast_java", "fixed", "structural"):
            key = strategy if strategy == "ast_java" else f"{strategy}_java"
            item = metrics[key]
            chars = item["chars"]
            lines.append(
                f"| {strategy} | {item['chunks']} | {chars['min']} | {chars['median']} | "
                f"{chars['p90']} | {chars['max']} | {item['breaks']['code']} | "
                f"{item['no_context']} |"
            )
    lines.extend(
        [
            "",
            "## Причины no_context",
            "",
        ]
    )
    for strategy in ("fixed", "structural", "ast_java"):
        item = metrics[strategy]
        reasons = ", ".join(
            f"{name}={count}" for name, count in sorted(item["no_context_reasons"].items())
        )
        lines.append(f"- {strategy}: {reasons or 'нет'}")
    lines.extend(
        [
            "",
            "## Индекс",
            "",
            "- Коллекции: `day21_fixed`, `day21_structural`, `day21_ast`.",
            f"- Порог: {threshold:.2f}.",
        ]
    )
    if calibration:
        control = ", ".join(
            f"{query}={score:.3f}" for query, score in calibration.get("control", {}).items()
        )
        lines.append(
            f"- Калибровка: ok={calibration.get('ok')}; контроль: {control or '—'}; "
            f"тематический минимум: {calibration.get('thematic_min')}."
        )
    summary_line = (
        "Сумма границ равна сумме (K−1) по документам; fixed/structural покрывают "
        "весь корпус, ast_java — 22 Java-файла."
    )
    lines.extend(["", summary_line, ""])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Эмбеддинги
# ---------------------------------------------------------------------------


def _normalize_vector(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        raise EmbeddingUnavailable("эмбеддер вернул нулевой вектор")
    return [value / norm for value in vector]


def _embed_transport_kwargs() -> dict[str, Any]:
    """Прокси из окружения передаётся явно.

    ``trust_env=False`` отключает авто-чтение HTTP(S)_PROXY, поэтому при
    заданном прокси подставляем его сами. Без прокси — читаем окружение.
    """
    proxy = config.http_proxy()
    if proxy:
        return {"proxy": proxy, "trust_env": False}
    return {"trust_env": True}


def openai_embed_texts(texts: list[str]) -> list[list[float]]:
    key = config.openai_api_key()
    if not key:
        raise EmbeddingUnavailable(
            "OPENAI_API_KEY не задан: эмбеддинги недоступны, тихого fallback нет"
        )
    result: list[list[float]] = []
    batch_size = max(1, int(config.OPENAI_EMBEDDING_BATCH))
    for offset in range(0, len(texts), batch_size):
        batch = texts[offset : offset + batch_size]
        try:
            response = httpx.post(
                config.OPENAI_EMBEDDING_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": config.OPENAI_EMBEDDING_MODEL,
                    "input": batch,
                    "encoding_format": "float",
                },
                timeout=config.EMBEDDING_TIMEOUT_S,
                verify=config.SSL_VERIFY,
                **_embed_transport_kwargs(),
            )
        except Exception as exc:  # noqa: BLE001 - сеть/TLS
            raise EmbeddingUnavailable(f"эмбеддинги недоступны: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise EmbeddingUnavailable(
                f"эмбеддинги недоступны: HTTP {response.status_code}"
            )
        payload = response.json()
        rows = sorted(payload.get("data") or [], key=lambda item: item.get("index", 0))
        if len(rows) != len(batch):
            raise EmbeddingUnavailable("эмбеддер вернул не все векторы")
        for row in rows:
            vector = row.get("embedding")
            if not isinstance(vector, list) or len(vector) != config.OPENAI_EMBEDDING_DIM:
                raise EmbeddingUnavailable("эмбеддер вернул вектор неверной размерности")
            result.append(_normalize_vector([float(value) for value in vector]))
    return result


def _cache_path(out_dir: Path) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", config.OPENAI_EMBEDDING_MODEL)
    return out_dir / "cache" / f"embeddings-{safe}.npz"


def _load_cache(path: Path, dim: int) -> dict[str, list[float]]:
    if not path.is_file():
        return {}
    try:
        import numpy as np

        with np.load(path, allow_pickle=False) as data:
            hashes = [str(item) for item in data["hashes"].tolist()]
            vectors = data["vectors"]
        if vectors.ndim != 2 or vectors.shape[1] != dim:
            return {}
        return {
            digest: [float(value) for value in vectors[index]]
            for index, digest in enumerate(hashes)
        }
    except Exception:  # noqa: BLE001 - битый кэш не блокирует сборку
        return {}


def _save_cache(path: Path, cache: dict[str, list[float]], dim: int) -> None:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    hashes = list(cache.keys())
    vectors = np.asarray([cache[digest] for digest in hashes], dtype="float32")
    np.savez_compressed(path, hashes=np.asarray(hashes, dtype=str), vectors=vectors)


def embed_chunks(
    chunks: list[Chunk],
    *,
    out_dir: Path,
    embed_fn: Callable[[list[str]], list[list[float]]],
) -> dict[str, list[float]]:
    cache = _load_cache(_cache_path(out_dir), chunks[0].dim if chunks else EMBEDDING_DIM)
    dim = chunks[0].dim if chunks else EMBEDDING_DIM
    unique: dict[str, str] = {}
    for chunk in chunks:
        unique.setdefault(chunk.text_hash, embedding_text(chunk.title, chunk.section, chunk.text))
    missing = [digest for digest in unique if digest not in cache]
    if missing:
        vectors = embed_fn([unique[digest] for digest in missing])
        if len(vectors) != len(missing):
            raise EmbeddingUnavailable("эмбеддер вернул не все векторы")
        for digest, vector in zip(missing, vectors):
            if len(vector) != dim:
                raise EmbeddingUnavailable("эмбеддер вернул вектор неверной размерности")
            cache[digest] = _normalize_vector([float(value) for value in vector])
        _save_cache(_cache_path(out_dir), cache, dim)
    return cache


# ---------------------------------------------------------------------------
# Qdrant и JSON
# ---------------------------------------------------------------------------


def _point_id(chunk: Chunk) -> str:
    return str(uuid.UUID(chunk.chunk_id[:32]))


def _qdrant_client(path: Path) -> Any:
    from qdrant_client import QdrantClient

    path.mkdir(parents=True, exist_ok=True)
    return QdrantClient(path=str(path))


def _write_collection(client: Any, collection: str, chunks: list[Chunk], vectors: dict[str, list[float]]) -> int:
    from qdrant_client.models import Distance, PointStruct, VectorParams

    if client.collection_exists(collection):
        client.delete_collection(collection)
    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=chunks[0].dim if chunks else EMBEDDING_DIM, distance=Distance.COSINE),
    )
    points: list[Any] = []
    for chunk in chunks:
        payload = chunk.meta(include_text=True)
        points.append(
            PointStruct(
                id=_point_id(chunk),
                vector=vectors[chunk.text_hash],
                payload=payload,
            )
        )
        if len(points) >= 256:
            client.upsert(collection_name=collection, points=points, wait=True)
            points = []
    if points:
        client.upsert(collection_name=collection, points=points, wait=True)
    return client.count(collection_name=collection, exact=True).count


def _write_json_index(
    out_dir: Path,
    strategy: str,
    chunks: list[Chunk],
    *,
    corpus_hash_value: str,
    built_at: str,
) -> Path:
    path = out_dir / "indexes" / f"{strategy}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SCHEMA,
        "strategy": strategy,
        "collection": COLLECTIONS[strategy],
        "scope": SCOPE[strategy],
        "params": STRATEGY_PARAMS[strategy],
        "embedder": EMBEDDER_ID,
        "dim": chunks[0].dim if chunks else EMBEDDING_DIM,
        "metric": METRIC,
        "normalization": NORMALIZATION,
        "corpus_hash": corpus_hash_value,
        "built_at": built_at,
        "chunks": [chunk.meta(include_text=True) for chunk in chunks],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Калибровка
# ---------------------------------------------------------------------------


def calibrate_threshold(
    client: Any,
    collection: str,
    *,
    embed_fn: Callable[[list[str]], list[list[float]]],
    base_threshold: float,
) -> dict[str, Any]:
    queries = list(CALIBRATION_CONTROL) + list(CALIBRATION_THEMATIC)
    vectors = embed_fn(queries)
    scores: dict[str, float] = {}
    for query, vector in zip(queries, vectors):
        try:
            points = client.query_points(
                collection_name=collection,
                query=_normalize_vector(vector),
                limit=1,
            ).points
        except Exception:  # noqa: BLE001 - пустая/битая коллекция
            points = []
        scores[query] = round(points[0].score, 6) if points else 0.0
    control = {query: scores[query] for query in CALIBRATION_CONTROL}
    thematic = {query: scores[query] for query in CALIBRATION_THEMATIC}
    control_max = max(control.values()) if control else 0.0
    thematic_min = min(thematic.values()) if thematic else 0.0
    threshold = base_threshold
    if control_max >= threshold:
        threshold = round(control_max + 0.02, 2)
    ok = control_max < threshold and thematic_min > threshold
    if not ok:
        threshold = base_threshold
    return {
        "threshold": threshold,
        "base": base_threshold,
        "ok": ok,
        "control": control,
        "thematic": thematic,
        "control_max": round(control_max, 6),
        "thematic_min": round(thematic_min, 6),
    }


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------


def _write_reports(
    documents: list[Document],
    chunks_by_strategy: dict[str, list[Chunk]],
    metrics: dict[str, dict[str, Any]],
    *,
    out_dir: Path,
    corpus_hash_value: str,
    threshold: float,
    calibration: dict[str, Any] | None,
    built: bool,
    index_info: dict[str, Any] | None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    compare = {
        "schema": "day21-compare/1",
        "corpus": {
            "files": len(documents),
            "chars": sum(len(document.text) for document in documents),
            "docs": len(_subset(documents, "docs")),
            "java": len(_subset(documents, "java")),
            "bpmn": len(_subset(documents, "bpmn")),
            "corpus_hash": corpus_hash_value,
        },
        "embedder": {
            "id": EMBEDDER_ID,
            "model": config.OPENAI_EMBEDDING_MODEL,
            "dim": config.OPENAI_EMBEDDING_DIM,
            "metric": METRIC,
            "normalization": NORMALIZATION,
        },
        "grammar": {"tree-sitter-java": _grammar_version()},
        "strategies": metrics,
        "ast_vs_java": {
            "ast_java": metrics["ast_java"],
            "fixed": metrics["fixed_java"],
            "structural": metrics["structural_java"],
        },
        "threshold": threshold,
        "calibration": calibration,
        "index": index_info,
        "built": built,
    }
    (out_dir / "compare.json").write_text(
        json.dumps(compare, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "compare.md").write_text(
        _compare_markdown(documents, metrics, threshold=threshold, calibration=calibration),
        encoding="utf-8",
    )
    summary = _summary(
        documents,
        metrics,
        built=built,
        threshold=threshold,
        calibration_ok=(calibration or {}).get("ok"),
    )
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    metrics_payload = {
        "schema": "day21-metrics/1",
        "corpus": compare["corpus"],
        "embedder": compare["embedder"],
        "strategies": metrics,
        "threshold": threshold,
        "calibration": calibration,
        "index": index_info,
        "built": built,
        "qdrant": {
            "collections": COLLECTIONS,
            "points": (index_info or {}).get("points", {}),
        },    }
    (out_dir / "metrics.json").write_text(
        json.dumps(metrics_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _plan_all(
    documents: list[Document],
    *,
    embedder: str,
    dim: int,
) -> dict[str, list[Chunk]]:
    return {
        strategy: plan_chunks(documents, strategy, embedder=embedder, dim=dim)
        for strategy in ("fixed", "structural", "ast_java")
    }


def _metrics_all(
    documents: list[Document],
    chunks_by_strategy: dict[str, list[Chunk]],
) -> dict[str, dict[str, Any]]:
    metrics: dict[str, dict[str, Any]] = {}
    for strategy, chunks in chunks_by_strategy.items():
        metrics[strategy] = compute_metrics(documents, chunks, strategy)
    java_docs = _subset(documents, "java")
    java_ids = {document.doc_id for document in java_docs}
    for strategy in ("fixed", "structural"):
        subset_chunks = [chunk for chunk in chunks_by_strategy[strategy] if chunk.doc_id in java_ids]
        metrics[f"{strategy}_java"] = compute_metrics(java_docs, subset_chunks, strategy)
        metrics[f"{strategy}_java"]["scope"] = "code"
    return metrics


def build_indexes(
    documents: list[Document],
    *,
    out_dir: Path | str | None = None,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    embedder: str = EMBEDDER_ID,
    dim: int | None = None,
    calibrate: bool = True,
    threshold: float | None = None,
) -> dict[str, Any]:
    """Собрать три коллекции и отчёты из готовых документов."""
    target = Path(out_dir) if out_dir is not None else config.DAY21_INDEX_DIR
    target.mkdir(parents=True, exist_ok=True)
    actual_dim = dim or config.OPENAI_EMBEDDING_DIM
    chunks_by_strategy = _plan_all(documents, embedder=embedder, dim=actual_dim)
    metrics = _metrics_all(documents, chunks_by_strategy)
    corpus_hash_value = corpus_hash(
        (document.source, document.doc_hash) for document in documents
    )
    base_threshold = float(
        threshold if threshold is not None else config.DAY21_SEARCH_THRESHOLD
    )
    all_chunks = [chunk for chunks in chunks_by_strategy.values() for chunk in chunks]
    if embed_fn is None:
        embed_fn = openai_embed_texts
    vectors = embed_chunks(all_chunks, out_dir=target, embed_fn=embed_fn)
    built_at = _now()
    client = _qdrant_client(target / "qdrant")
    points: dict[str, int] = {}
    try:
        for strategy, chunks in chunks_by_strategy.items():
            points[strategy] = _write_collection(
                client, COLLECTIONS[strategy], chunks, vectors
            )
        calibration: dict[str, Any] | None = None
        if calibrate:
            calibration = calibrate_threshold(
                client,
                COLLECTIONS["structural"],
                embed_fn=embed_fn,
                base_threshold=base_threshold,
            )
    finally:
        client.close()

    effective_threshold = base_threshold
    if calibration:
        effective_threshold = max(base_threshold, float(calibration["threshold"]))
    index_info = {
        "built": True,
        "built_at": built_at,
        "qdrant_path": str((target / "qdrant").relative_to(config.ROOT)) if (target / "qdrant").is_relative_to(config.ROOT) else str(target / "qdrant"),
        "points": points,
        "json": {},
    }
    for strategy, chunks in chunks_by_strategy.items():
        path = _write_json_index(
            target,
            strategy,
            chunks,
            corpus_hash_value=corpus_hash_value,
            built_at=built_at,
        )
        index_info["json"][strategy] = str(path.relative_to(config.ROOT)) if path.is_relative_to(config.ROOT) else str(path)

    manifest = {
        "schema": SCHEMA,
        "built_at": built_at,
        "corpus_hash": corpus_hash_value,
        "corpus": {
            "files": len(documents),
            "chars": sum(len(document.text) for document in documents),
            "docs": len(_subset(documents, "docs")),
            "java": len(_subset(documents, "java")),
            "bpmn": len(_subset(documents, "bpmn")),
        },
        "embedder": {
            "id": embedder,
            "provider": "openai",
            "model": config.OPENAI_EMBEDDING_MODEL,
            "version": "v1",
            "dim": actual_dim,
            "metric": METRIC,
            "normalization": NORMALIZATION,
            "preprocessing": "title | section + text",
            "cache": "text_hash",
        },
        "grammar": {"tree-sitter-java": _grammar_version()},
        "threshold": effective_threshold,
        "calibration": calibration,
        "strategies": {
            strategy: {
                "collection": COLLECTIONS[strategy],
                "params": STRATEGY_PARAMS[strategy],
                "scope": SCOPE[strategy],
                "chunks": len(chunks),
                "points": points[strategy],
                "json": index_info["json"][strategy],
            }
            for strategy, chunks in chunks_by_strategy.items()
        },
        "docs": [
            {
                "doc_id": document.doc_id,
                "source": document.source,
                "title": document.title,
                "doc_type": document.doc_type,
                "doc_hash": document.doc_hash,
                "chars": len(document.text),
            }
            for document in documents
        ],
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _write_reports(
        documents,
        chunks_by_strategy,
        metrics,
        out_dir=target,
        corpus_hash_value=corpus_hash_value,
        threshold=effective_threshold,
        calibration=calibration,
        built=True,
        index_info=index_info,
    )
    return manifest


def build(
    *,
    corpus_dir: Path | str | None = None,
    out_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Сборка из ``data/flowable8``. Без ключа — отчёты по нарезке и ошибка."""
    documents = load_corpus(corpus_dir)
    out = Path(out_dir) if out_dir is not None else config.DAY21_INDEX_DIR
    if not config.openai_api_key():
        chunks_by_strategy = _plan_all(documents, embedder=EMBEDDER_ID, dim=config.OPENAI_EMBEDDING_DIM)
        metrics = _metrics_all(documents, chunks_by_strategy)
        corpus_hash_value = corpus_hash(
            (document.source, document.doc_hash) for document in documents
        )
        _write_reports(
            documents,
            chunks_by_strategy,
            metrics,
            out_dir=out,
            corpus_hash_value=corpus_hash_value,
            threshold=float(config.DAY21_SEARCH_THRESHOLD),
            calibration=None,
            built=False,
            index_info=None,
        )
        raise EmbeddingUnavailable(
            "OPENAI_API_KEY не задан: чанки и сравнение сохранены, индекс и "
            "эмбеддинги не собраны. Добавьте ключ в .env и повторите build."
        )
    return build_indexes(documents, out_dir=out)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(prog="python -m app.day21_index")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="собрать три индекса и сравнение")
    args = parser.parse_args(argv)
    if args.command != "build":
        parser.error(f"неизвестная команда: {args.command}")
    try:
        manifest = build()
    except CorpusError as exc:
        print(f"ОШИБКА КОРПУСА: {exc}", file=sys.stderr)
        return 2
    except EmbeddingUnavailable as exc:
        print(f"ОШИБКА ЭМБЕДДИНГОВ: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - сборка не должна падать трейсом
        print(f"ОШИБКА СБОРКИ: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for strategy, info in manifest["strategies"].items():
        print(
            f"{strategy}: {info['chunks']} чанков, {info['points']} точек, "
            f"коллекция {info['collection']}"
        )
    print(f"Манифест: {config.DAY21_INDEX_DIR / 'manifest.json'}")
    print(f"Порог: {manifest['threshold']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
