"""Следы MCP: connect/list/call/close и след пайплайна отчёта.

Формат ``json.dumps(body, ensure_ascii=False)`` и заголовок ``=== title ===``
не меняются: их читают сценарии и тесты.
"""

from __future__ import annotations

import json
from typing import Any

from app.mcp.console import write_stdout


def emit_trace(title: str, body: str) -> None:
    write_stdout(f"\n=== {title} ===\n{body}")


def trace_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def pipeline_trace_body(envelope: dict[str, Any]) -> str:
    lines = [
        f"status: {trace_value(envelope.get('status'))}",
        f"completed: {trace_value(envelope.get('completed'))}",
        f"failed_step: {trace_value(envelope.get('failed_step'))}",
        f"code: {trace_value(envelope.get('code'))}",
        f"saved: {trace_value(envelope.get('saved'))}",
        f"count: {trace_value(envelope.get('count'))}",
        f"bytes: {trace_value(envelope.get('bytes'))}",
        f"checksum: {trace_value(envelope.get('checksum'))}",
        f"path: {trace_value(envelope.get('path'))}",
        "steps:",
    ]
    for step in envelope.get("steps") or []:
        if not isinstance(step, dict):
            continue
        detail = []
        if "count" in step:
            detail.append(f"count={trace_value(step.get('count'))}")
        if "bytes" in step:
            detail.append(f"bytes={trace_value(step.get('bytes'))}")
        if step.get("error"):
            detail.append(f"error={step['error']}")
        tail = f" {' '.join(detail)}" if detail else ""
        lines.append(
            f"  {trace_value(step.get('step'))} {trace_value(step.get('status'))}{tail}"
        )
    return "\n".join(lines)


def pipeline_envelope(data: dict[str, Any]) -> dict[str, Any] | None:
    """Конверт пайплайна из текстового content результата MCP."""
    content = data.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        text = item.get("text")
        if not isinstance(text, str):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "status" in parsed and "steps" in parsed:
            return parsed
    return None


def strip_report(data: dict[str, Any]) -> dict[str, Any]:
    """Копия результата без полного report: в след уходит только конверт."""
    stripped = json.loads(json.dumps(data, ensure_ascii=False))
    for item in stripped.get("content") or []:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        try:
            parsed = json.loads(item.get("text") or "")
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(parsed, dict) and "report" in parsed:
            parsed.pop("report", None)
            item["text"] = json.dumps(parsed, ensure_ascii=False)
    return stripped
