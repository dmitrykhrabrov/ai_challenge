"""Поиск тикетов Jira по JQL и чтение небольшого дерева страниц Confluence.

Без токена читается data/atlassian_fixture/catalog.json.
С ATLASSIAN_MODE=cloud запрос уходит в Cloud REST.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from app.atlassian_query import build_jql, issues_from_records, page_tree, search_issues
from app.config import (
    ATLASSIAN_API_TOKEN,
    ATLASSIAN_EMAIL,
    ATLASSIAN_MODE,
    ATLASSIAN_URL,
    ATLASSIAN_USER,
)

_JIRA_FIELDS = [
    "summary",
    "description",
    "reporter",
    "assignee",
    "status",
    "created",
    "resolutiondate",
    "parent",
    "issuelinks",
    "comment",
]

JIRA_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "jira_search",
        "description": (
            "Найти тикеты Jira. Можно передать готовый jql или фильтры: "
            "ключевые слова, автор, исполнитель, созданные мной, мои завершённые, "
            "даты создания и завершения, связанный тикет, родитель. "
            "На тестовых данных ищется локальный набор, не живая Jira."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "jql": {"type": "string", "description": "Готовый JQL. Добавляется к фильтрам через AND."},
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Все слова должны встретиться в тексте тикета",
                },
                "keywords_any": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Достаточно любого из слов",
                },
                "reporter": {"type": "string", "description": "Автор. me или currentUser — текущий пользователь"},
                "assignee": {"type": "string", "description": "Исполнитель. me или currentUser — текущий пользователь"},
                "mine_created": {"type": "boolean", "description": "Только созданные мной"},
                "mine_done": {"type": "boolean", "description": "Мои завершённые: я исполнитель и статус Done"},
                "created_from": {"type": "string", "description": "Создан не раньше, YYYY-MM-DD"},
                "created_to": {"type": "string", "description": "Создан раньше этой даты, YYYY-MM-DD"},
                "resolved_from": {"type": "string", "description": "Завершён не раньше, YYYY-MM-DD"},
                "resolved_to": {"type": "string", "description": "Завершён раньше этой даты, YYYY-MM-DD"},
                "linked_issue": {"type": "string", "description": "Ключ связанного тикета, например PAY-1"},
                "link_type": {"type": "string", "description": "Тип связи: blocks, relates"},
                "parent": {"type": "string", "description": "Ключ родителя"},
                "limit": {"type": "integer", "description": "Сколько тикетов вернуть, по умолчанию 20"},
            },
            "additionalProperties": False,
        },
    },
}

CONFLUENCE_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "confluence_pages",
        "description": (
            "Прочитать небольшое дерево страниц Confluence: заголовок, родитель, путь, "
            "версия, метки и текст. root_id ограничивает дерево одной веткой. "
            "Без токена читается локальный тестовый набор."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "root_id": {"type": "string", "description": "Id корневой страницы. Пусто — все корни"},
                "space": {"type": "string", "description": "Оставить только этот space"},
                "include_body": {
                    "type": "boolean",
                    "description": "Вернуть текст страниц. Для списка можно выключить",
                },
            },
            "additionalProperties": False,
        },
    },
}


def jira_search(
    jql: str = "",
    keywords: list[str] | None = None,
    keywords_any: list[str] | None = None,
    reporter: str = "",
    assignee: str = "",
    mine_created: bool = False,
    mine_done: bool = False,
    created_from: str = "",
    created_to: str = "",
    resolved_from: str = "",
    resolved_to: str = "",
    linked_issue: str = "",
    link_type: str = "",
    parent: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    query = build_jql(
        keywords=keywords,
        keywords_any=keywords_any,
        reporter=reporter or None,
        assignee=assignee or None,
        mine_created=mine_created,
        mine_done=mine_done,
        created_from=created_from or None,
        created_to=created_to or None,
        resolved_from=resolved_from or None,
        resolved_to=resolved_to or None,
        linked_issue=linked_issue or None,
        link_type=link_type or None,
        parent=parent or None,
        jql=jql or None,
    )
    try:
        source = _source()
        if source == "cloud":
            rows = _cloud_jql(query, limit)
        else:
            catalog = _load_catalog()
            found = search_issues(
                issues_from_records(catalog.get("issues") or []),
                query,
                current_user=str(catalog.get("current_user") or ATLASSIAN_USER or "Марина"),
                limit=limit,
            )
            rows = [_issue_row(issue) for issue in found]
            source = "fixture"
    except (ValueError, httpx.HTTPError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc), "jql": query}
    return {"ok": True, "source": source, "jql": query, "count": len(rows), "issues": rows}


def confluence_pages(
    root_id: str = "",
    space: str = "",
    include_body: bool = True,
) -> dict[str, Any]:
    try:
        source = _source()
        if source == "cloud":
            pages = _cloud_tree(root_id)
        else:
            catalog = _load_catalog()
            pages = list(catalog.get("pages") or [])
            source = "fixture"
    except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    if space:
        pages = [page for page in pages if str(page.get("space") or "") == space]
    tree = page_tree(pages, root_id or None)
    if not include_body:
        for page in tree:
            page["body"] = ""
    return {"ok": True, "source": source, "count": len(tree), "pages": tree}


def _source() -> str:
    if ATLASSIAN_MODE != "cloud":
        return "fixture"
    missing = [
        name
        for name, value in (
            ("ATLASSIAN_URL", ATLASSIAN_URL),
            ("ATLASSIAN_EMAIL", ATLASSIAN_EMAIL),
            ("ATLASSIAN_API_TOKEN", ATLASSIAN_API_TOKEN),
        )
        if not value
    ]
    if missing:
        raise ValueError("режим cloud без " + ", ".join(missing))
    return "cloud"


def _catalog_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "atlassian_fixture" / "catalog.json"


def _load_catalog() -> dict[str, Any]:
    path = _catalog_path()
    if not path.is_file():
        raise ValueError(f"нет тестового набора: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _issue_row(issue) -> dict[str, Any]:
    return {
        "key": issue.key,
        "summary": issue.summary,
        "reporter": issue.reporter,
        "assignee": issue.assignee,
        "status": issue.status,
        "statusCategory": issue.status_category,
        "created": issue.created,
        "resolutiondate": issue.resolutiondate,
        "parent": issue.parent,
        "links": issue.links,
    }


def _auth() -> tuple[str, str]:
    return ATLASSIAN_EMAIL, ATLASSIAN_API_TOKEN


def _cloud_jql(jql: str, limit: int) -> list[dict[str, Any]]:
    url = ATLASSIAN_URL.rstrip("/") + "/rest/api/3/search/jql"
    response = httpx.post(
        url,
        auth=_auth(),
        json={"jql": jql, "maxResults": max(1, int(limit)), "fields": _JIRA_FIELDS},
        timeout=30.0,
    )
    response.raise_for_status()
    payload = response.json()
    rows = []
    for issue in payload.get("issues") or []:
        fields = issue.get("fields") or {}
        status = fields.get("status") or {}
        rows.append(
            {
                "key": issue.get("key"),
                "summary": fields.get("summary") or "",
                "reporter": ((fields.get("reporter") or {}).get("displayName") or ""),
                "assignee": ((fields.get("assignee") or {}).get("displayName") or ""),
                "status": status.get("name") or "",
                "statusCategory": ((status.get("statusCategory") or {}).get("name") or ""),
                "created": str(fields.get("created") or "")[:10],
                "resolutiondate": str(fields.get("resolutiondate") or "")[:10],
                "parent": ((fields.get("parent") or {}).get("key") or ""),
                "links": _cloud_links(fields.get("issuelinks") or []),
            }
        )
    return rows


def _cloud_links(raw: list[dict[str, Any]]) -> list[dict[str, str]]:
    links = []
    for item in raw:
        type_name = ((item.get("type") or {}).get("name") or "")
        if item.get("outwardIssue"):
            links.append({"type": type_name, "key": item["outwardIssue"].get("key") or ""})
        if item.get("inwardIssue"):
            links.append({"type": type_name, "key": item["inwardIssue"].get("key") or ""})
    return links


def _cloud_tree(root_id: str) -> list[dict[str, Any]]:
    if not root_id:
        raise ValueError("для Cloud укажите root_id страницы")
    base = ATLASSIAN_URL.rstrip("/") + "/wiki/api/v2"
    pages: list[dict[str, Any]] = []

    def pull(page_id: str, parent: str) -> None:
        response = httpx.get(
            f"{base}/pages/{page_id}",
            auth=_auth(),
            params={"body-format": "storage"},
            timeout=30.0,
        )
        response.raise_for_status()
        page = response.json()
        body = ((page.get("body") or {}).get("storage") or {}).get("value") or ""
        pages.append(
            {
                "id": str(page.get("id") or page_id),
                "title": page.get("title") or "",
                "parent_id": parent,
                "space": ((page.get("spaceId") and str(page.get("spaceId"))) or ""),
                "version": (page.get("version") or {}).get("number"),
                "updated": str((page.get("version") or {}).get("createdAt") or "")[:10],
                "labels": [],
                "body": body,
            }
        )
        children = httpx.get(
            f"{base}/pages/{page_id}/children",
            auth=_auth(),
            timeout=30.0,
        )
        children.raise_for_status()
        for child in (children.json().get("results") or []):
            pull(str(child.get("id")), str(page.get("id") or page_id))

    pull(root_id, "")
    return pages
