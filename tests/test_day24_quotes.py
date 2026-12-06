"""День 24: разбор цитат, нормализация и сверка с текстом чанка."""

from __future__ import annotations

from typing import Any

import pytest

from app.agent_flow.prompts import RAG_CONTEXT_RULES
from app.rag import (
    QUOTE_MAX_CHARS,
    check_quote,
    extract_quotes,
    normalize_answer_format,
    normalize_text,
    parse_quotes,
)

pytestmark = pytest.mark.unit


def test_prompt_requires_verbatim_quote_format() -> None:
    assert "[n] «фрагмент»" in RAG_CONTEXT_RULES
    assert "дословный" in RAG_CONTEXT_RULES
    assert "без пересказа" in RAG_CONTEXT_RULES
    assert "500" in RAG_CONTEXT_RULES
    assert "JSON" in RAG_CONTEXT_RULES
    # Отказ обязан содержать просьбу уточнить.
    assert "В найденных чанках этого нет" in RAG_CONTEXT_RULES
    assert "Уточните" in RAG_CONTEXT_RULES


def _block(n: int, text: str, *, chunk_id: str = "", section: str = "S") -> dict[str, Any]:
    return {
        "n": n,
        "chunk_id": chunk_id or f"c{n}",
        "source": "docs/a.md",
        "section": section,
        "score": 0.9,
        "text": text,
    }


def _citation(n: int, *, valid: bool = True) -> dict[str, Any]:
    return {
        "n": n,
        "chunk_id": f"c{n}" if valid else "",
        "source": "docs/a.md" if valid else "",
        "section": "S" if valid else "",
        "valid": valid,
    }


def _quotes(answer: str, chunk_text: str, *, n: int = 1) -> tuple[list[dict[str, Any]], bool, int]:
    return extract_quotes(answer, [_block(n, chunk_text)], [_citation(n)])


# --- извлечение цитат ------------------------------------------------------


def test_simple_quote_attaches_to_citation_and_is_verbatim() -> None:
    answer = "Тип поля — [1] «protected String conditionExpression»."
    entries, unlinked = parse_quotes(answer)
    assert unlinked == 0
    assert len(entries) == 1
    assert entries[0]["n"] == 1
    assert entries[0]["quote"] == "protected String conditionExpression"

    quotes, valid, unlinked = _quotes(answer, "protected String conditionExpression")
    assert valid is True
    assert unlinked == 0
    assert quotes[0]["found"] is True
    assert quotes[0]["normalized"] is False
    assert quotes[0]["reason"] is None
    assert quotes[0]["chunk_id"] == "c1"


def test_nested_quotes_of_other_kind_do_not_break_parsing() -> None:
    answer = "[1] «Он сказал “protected String conditionExpression” в коде»"
    entries, _ = parse_quotes(answer)
    assert len(entries) == 1
    assert "“protected String conditionExpression”" in entries[0]["quote"]
    quotes, valid, _ = _quotes(answer, "Он сказал “protected String conditionExpression” в коде")
    assert valid is True and quotes[0]["found"] is True


def test_same_kind_nested_quotes_are_treated_as_nested() -> None:
    answer = "[1] «внешняя «protected String conditionExpression» конец»"
    entries, _ = parse_quotes(answer)
    assert len(entries) == 1
    assert entries[0]["quote"] == "внешняя «protected String conditionExpression» конец"


def test_newline_inside_quote_is_joined() -> None:
    answer = "[1] «protected String\nconditionExpression»"
    entries, _ = parse_quotes(answer)
    assert entries[0]["quote"] == "protected String conditionExpression"
    quotes, valid, _ = _quotes(answer, "protected String conditionExpression")
    assert valid is True and quotes[0]["found"] is True


def test_ellipsis_requires_all_fragments() -> None:
    chunk = "alpha beta gamma delta epsilon zeta"
    answer = "[1] «alpha beta gamma … delta epsilon zeta»"
    quotes, valid, _ = _quotes(answer, chunk)
    assert valid is True
    assert quotes[0]["found"] is True

    partial = "[1] «alpha beta gamma … нет такого куска»"
    quotes, valid, _ = _quotes(partial, chunk)
    assert valid is False
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "not_in_chunk"


def test_several_citations_in_a_row_quote_goes_to_last() -> None:
    answer = "[1][2] «alpha beta gamma»"
    entries, _ = parse_quotes(answer)
    assert [entry["n"] for entry in entries] == [2]


def test_quote_without_citation_is_unlinked_and_invalid() -> None:
    answer = "Просто «alpha beta gamma» без номера."
    entries, unlinked = parse_quotes(answer)
    assert entries[0]["n"] == 0
    assert unlinked == 1
    quotes, valid, unlinked = extract_quotes(answer, [_block(1, "alpha beta gamma")], [])
    assert unlinked == 1
    assert valid is False
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "invalid_ref"


def test_unclosed_quote_is_parse_error() -> None:
    answer = "[1] «alpha beta gamma"
    entries, _ = parse_quotes(answer)
    assert entries[0]["reason"] == "parse_error"
    quotes, valid, _ = _quotes(answer, "alpha beta gamma")
    assert valid is False
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "parse_error"


def test_too_long_quote_is_truncated_and_not_confirmed() -> None:
    long_quote = " ".join(["word"] * 200)
    answer = f"[1] «{long_quote}»"
    entries, _ = parse_quotes(answer)
    assert entries[0]["reason"] == "too_long"
    assert len(entries[0]["quote"]) <= QUOTE_MAX_CHARS
    quotes, valid, _ = _quotes(answer, long_quote)
    assert valid is False
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "too_long"
    assert quotes[0]["chars"] == len(entries[0]["quote"])


def test_empty_quote_is_dropped() -> None:
    entries, unlinked = parse_quotes("[1] «» и [1] \"\"")
    assert entries == []
    assert unlinked == 0


def test_json_and_code_fences_are_removed() -> None:
    raw = "```json\n{\"answer\": \"Ответ [1] «alpha beta gamma»\"}\n```"
    answer, violation = normalize_answer_format(raw)
    assert violation is True
    assert answer == "Ответ [1] «alpha beta gamma»"

    plain, violation = normalize_answer_format("```\nОтвет [1] «alpha beta gamma»\n```")
    assert violation is True
    assert plain == "Ответ [1] «alpha beta gamma»"

    direct, violation = normalize_answer_format('{"answer": "Ответ [1]"}')
    assert violation is True
    assert direct == "Ответ [1]"

    text, violation = normalize_answer_format("Ответ без формата")
    assert violation is False
    assert text == "Ответ без формата"


# --- нормализация и минимум длины -----------------------------------------


def test_normalization_case_whitespace_dash_and_quotes() -> None:
    value = normalize_text("  BOOLEAN\u00a0value — X!!!  ", trim=True)
    assert value == "boolean value - x"
    # Вид кавычек унифицируется и без обрезки.
    assert normalize_text("«X» “Y”") == '"x" "y"'
    assert normalize_text("«X»", trim=True) == "x"


def test_quote_found_only_after_normalization() -> None:
    chunk = "BOOLEAN.valueOf(value.toString())"
    answer = "[1] «boolean.valueOf(value.toString())»"
    quotes, valid, _ = _quotes(answer, chunk)
    assert valid is True
    assert quotes[0]["found"] is True
    assert quotes[0]["normalized"] is True


def test_paraphrase_is_not_confirmed() -> None:
    chunk = "protected String conditionExpression"
    answer = "[1] «поле conditionExpression имеет тип String»"
    quotes, valid, _ = _quotes(answer, chunk)
    assert valid is False
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "not_in_chunk"


def test_min_words_short_and_exact_token_exception() -> None:
    short, valid, _ = _quotes("[1] «alpha beta»", "alpha beta gamma")
    assert valid is False and short[0]["reason"] == "short"

    number, valid, _ = _quotes("[1] «JDK 17»", "requires JDK 17 or newer")
    assert valid is True and number[0]["found"] is True

    identifier, valid, _ = _quotes("[1] «FlowableException»", "throws FlowableException")
    assert valid is True and identifier[0]["found"] is True


def test_trailing_punctuation_is_trimmed_for_normalized_match() -> None:
    chunk = "protected String conditionExpression"
    answer = "[1] «protected String conditionExpression;»"
    quotes, valid, _ = _quotes(answer, chunk)
    assert valid is True
    assert quotes[0]["found"] is True
    assert quotes[0]["normalized"] is True


# --- сверка с чужим чанком и ссылками ------------------------------------


def test_quote_from_foreign_chunk_is_not_in_chunk() -> None:
    blocks = [_block(1, "alpha beta gamma"), _block(2, "delta epsilon zeta")]
    answer = "[1] «delta epsilon zeta»"
    quotes, valid, _ = extract_quotes(answer, blocks, [_citation(1)])
    assert valid is False
    assert quotes[0]["chunk_id"] == "c1"
    assert quotes[0]["found"] is False
    assert quotes[0]["reason"] == "not_in_chunk"


def test_invalid_reference_marks_invalid_ref() -> None:
    blocks = [_block(1, "alpha beta gamma")]
    answer = "[9] «alpha beta gamma»"
    quotes, valid, _ = extract_quotes(answer, blocks, [_citation(9, valid=False)])
    assert valid is False
    assert quotes[0]["n"] == 9
    assert quotes[0]["reason"] == "invalid_ref"
    assert quotes[0]["chunk_id"] == ""


def test_quotes_valid_requires_all_quotes_found() -> None:
    blocks = [_block(1, "alpha beta gamma"), _block(2, "delta epsilon zeta")]
    answer = "[1] «alpha beta gamma» [2] «чужой текст здесь»"
    quotes, valid, _ = extract_quotes(
        answer, blocks, [_citation(1), _citation(2)]
    )
    assert len(quotes) == 2
    assert quotes[0]["found"] is True
    assert quotes[1]["found"] is False
    assert valid is False


def test_check_quote_direct() -> None:
    assert check_quote("alpha beta gamma", "alpha beta gamma") == (True, False, None)
    assert check_quote("alpha beta", "alpha beta gamma")[2] == "short"
    assert check_quote("alpha beta gamma", "delta epsilon zeta")[2] == "not_in_chunk"
