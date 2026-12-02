"""Tool: поиск по локальному индексу документов Flowable 8 (день 21).

Ошибки — конвертом: без ключа ``embedding_unavailable``, без коллекции
``index_unavailable``; пустой результат — ``ok: true`` и ``results: []``.
"""

from __future__ import annotations

from typing import Any

from app.day21_search import search_documents as _search_documents

SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_documents",
        "description": (
            "Поиск по локальному индексу документов Flowable 8 (docs, Java, BPMN). "
            "Возвращает top-k чанков с source, section, chunk_id и текстом. "
            "Если ключа нет — ok: false, error_kind: embedding_unavailable. "
            "Пустой результат — ok: true, results: []."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Запрос на русском или английском",
                },
                "k": {
                    "type": "integer",
                    "description": "Сколько чанков вернуть, от 1 до 10 (по умолчанию 5)",
                    "minimum": 1,
                    "maximum": 10,
                },
                "strategy": {
                    "type": "string",
                    "description": (
                        "Версия нарезки: fixed, structural или ast_java "
                        "(по умолчанию structural)"
                    ),
                    "enum": ["fixed", "structural", "ast_java"],
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


async def search_documents(
    query: str,
    k: int = 5,
    strategy: str = "structural",
) -> dict[str, Any]:
    return await _search_documents(query, k=k, strategy=strategy)
