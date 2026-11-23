"""JQL-фильтр по локальному набору тикетов и дерево страниц Confluence.

Живой Cloud вызывается из app.tools.atlassian_wiki. Здесь только разбор запроса
и обход уже загруженных записей, чтобы тот же фильтр проверялся на тестовых данных.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

_ORDER = re.compile(r"\border\s+by\b", re.IGNORECASE)


@dataclass
class Issue:
    key: str
    summary: str
    description: str
    reporter: str
    assignee: str
    status: str
    status_category: str
    created: str
    resolutiondate: str
    parent: str
    links: list[dict[str, str]]
    comments: str

    def blob(self) -> str:
        return " ".join(
            [self.summary, self.description, self.comments, self.key]
        ).lower()


def issues_from_records(rows: list[dict[str, Any]]) -> list[Issue]:
    out: list[Issue] = []
    for row in rows:
        out.append(
            Issue(
                key=str(row.get("key") or ""),
                summary=str(row.get("summary") or ""),
                description=str(row.get("description") or ""),
                reporter=str(row.get("reporter") or ""),
                assignee=str(row.get("assignee") or ""),
                status=str(row.get("status") or ""),
                status_category=str(row.get("statusCategory") or row.get("status_category") or ""),
                created=str(row.get("created") or "")[:10],
                resolutiondate=str(row.get("resolutiondate") or "")[:10],
                parent=str(row.get("parent") or ""),
                links=list(row.get("links") or []),
                comments=str(row.get("comments") or ""),
            )
        )
    return out


def build_jql(
    *,
    keywords: list[str] | None = None,
    keywords_any: list[str] | None = None,
    reporter: str | None = None,
    assignee: str | None = None,
    mine_created: bool = False,
    mine_done: bool = False,
    created_from: str | None = None,
    created_to: str | None = None,
    resolved_from: str | None = None,
    resolved_to: str | None = None,
    linked_issue: str | None = None,
    link_type: str | None = None,
    parent: str | None = None,
    jql: str | None = None,
) -> str:
    """Собрать JQL из обычных фильтров. Сырой jql добавляется как есть."""
    parts: list[str] = []
    for word in keywords or []:
        word = word.strip()
        if word:
            parts.append(f'text ~ "{_escape(word)}"')
    any_words = [w.strip() for w in (keywords_any or []) if w.strip()]
    if any_words:
        parts.append("(" + " OR ".join(f'text ~ "{_escape(w)}"' for w in any_words) + ")")
    if mine_created:
        parts.append("reporter = currentUser()")
    elif reporter:
        who = "currentUser()" if reporter.strip().lower() in {"me", "currentuser"} else f'"{_escape(reporter.strip())}"'
        parts.append(f"reporter = {who}")
    if mine_done:
        parts.append("assignee = currentUser()")
        parts.append("statusCategory = Done")
    elif assignee:
        who = "currentUser()" if assignee.strip().lower() in {"me", "currentuser"} else f'"{_escape(assignee.strip())}"'
        parts.append(f"assignee = {who}")
    if created_from:
        parts.append(f'created >= "{created_from[:10]}"')
    if created_to:
        parts.append(f'created < "{created_to[:10]}"')
    if resolved_from:
        parts.append(f'resolutiondate >= "{resolved_from[:10]}"')
    if resolved_to:
        parts.append(f'resolutiondate < "{resolved_to[:10]}"')
    if linked_issue:
        key = linked_issue.strip()
        if link_type and link_type.strip():
            parts.append(f'issue in linkedIssues("{_escape(key)}", "{_escape(link_type.strip())}")')
        else:
            parts.append(f'issue in linkedIssues("{_escape(key)}")')
    if parent:
        parts.append(f'parent = "{_escape(parent.strip())}"')
    extra = (jql or "").strip()
    if extra:
        extra = _ORDER.split(extra, maxsplit=1)[0].strip()
        if extra:
            parts.append(f"({extra})")
    if not parts:
        return "ORDER BY created DESC"
    return " AND ".join(parts) + " ORDER BY created DESC"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def search_issues(
    issues: list[Issue],
    jql: str,
    *,
    current_user: str,
    limit: int = 20,
    today: date | None = None,
) -> list[Issue]:
    raw = (jql or "").strip()
    order_field, order_desc = _order(raw)
    body = _ORDER.split(raw, maxsplit=1)[0].strip()
    matched = issues
    if body:
        parser = _Parser(body, current_user=current_user, today=today or date.today())
        pred = parser.parse()
        if parser.tokens:
            raise ValueError(f"не разобран хвост JQL: {parser.tokens[:6]}")
        matched = [issue for issue in issues if pred(issue)]
    matched.sort(key=lambda issue: _sort_value(issue, order_field), reverse=order_desc)
    return matched[: max(1, int(limit))]


def page_tree(pages: list[dict[str, Any]], root_id: str | None = None) -> list[dict[str, Any]]:
    """Плоский список в порядке дерева: корень, затем потомки. Метаданные без выдуманных полей."""
    by_parent: dict[str, list[dict[str, Any]]] = {}
    by_id = {str(p.get("id")): p for p in pages}
    for page in pages:
        parent = str(page.get("parent_id") or "")
        by_parent.setdefault(parent, []).append(page)
    for kids in by_parent.values():
        kids.sort(key=lambda p: str(p.get("title") or ""))

    roots: list[dict[str, Any]]
    if root_id:
        root = by_id.get(str(root_id))
        roots = [root] if root else []
    else:
        roots = by_parent.get("", [])

    out: list[dict[str, Any]] = []

    def walk(page: dict[str, Any], depth: int, ancestors: list[str]) -> None:
        title = str(page.get("title") or "")
        out.append(
            {
                "id": str(page.get("id") or ""),
                "title": title,
                "parent_id": str(page.get("parent_id") or ""),
                "space": page.get("space") or "",
                "version": page.get("version"),
                "updated": page.get("updated") or "",
                "labels": list(page.get("labels") or []),
                "depth": depth,
                "path": ancestors + [title],
                "body": page.get("body") or "",
            }
        )
        for child in by_parent.get(str(page.get("id")), []):
            walk(child, depth + 1, ancestors + [title])

    for root in roots:
        walk(root, 0, [])
    return out


def _order(jql: str) -> tuple[str, bool]:
    match = _ORDER.search(jql or "")
    if not match:
        return "created", True
    tail = jql[match.end() :].strip()
    parts = tail.split()
    field = (parts[0] if parts else "created").lower()
    direction = (parts[1] if len(parts) > 1 else "DESC").upper()
    return field, direction != "ASC"


def _sort_value(issue: Issue, field: str) -> str:
    if field in {"resolutiondate", "resolved"}:
        return issue.resolutiondate or ""
    if field in {"key", "issuekey"}:
        return issue.key
    return issue.created


class _Parser:
    def __init__(self, text: str, *, current_user: str, today: date) -> None:
        self.tokens = _tokenize(text)
        self.current_user = current_user
        self.today = today

    def parse(self):
        return self._or()

    def _or(self):
        left = self._and()
        while self._peek_word("or"):
            self._pop()
            right = self._and()
            left = _or_pred(left, right)
        return left

    def _and(self):
        left = self._term()
        while self._peek_word("and"):
            self._pop()
            right = self._term()
            left = _and_pred(left, right)
        return left

    def _term(self):
        if self.tokens and self.tokens[0] == "(":
            self._pop()
            inner = self._or()
            if not self.tokens or self.tokens[0] != ")":
                raise ValueError("нет закрывающей скобки")
            self._pop()
            return inner
        return self._clause()

    def _clause(self):
        if self._peek_word("issue") and self._ahead_word(1, "in"):
            self._pop()
            self._pop()
            return self._linked()
        field = self._pop()
        if field is None:
            raise ValueError("пустое условие JQL")
        op = self._pop()
        if op is None:
            raise ValueError(f"нет оператора после {field}")
        if op.lower() == "in" and field.lower() == "parent":
            raise ValueError("parent in (...) здесь не разбирается")
        value = self._value()
        return lambda issue, field=field, op=op, value=value: _cmp(issue, field, op, value, self)

    def _linked(self):
        if not self.tokens or self.tokens[0].lower() != "linkedissues":
            raise ValueError("ожидался linkedIssues")
        self._pop()
        if not self.tokens or self.tokens[0] != "(":
            raise ValueError("linkedIssues( нужно открыть скобкой")
        self._pop()
        key = str(self._value()).strip('"')
        link_type = ""
        if self.tokens and self.tokens[0] == ",":
            self._pop()
            link_type = str(self._value()).strip('"')
        if not self.tokens or self.tokens[0] != ")":
            raise ValueError("linkedIssues не закрыт")
        self._pop()
        return lambda issue, key=key, link_type=link_type: _linked_to(issue, key, link_type)

    def _value(self) -> str:
        if self._peek_word("currentuser"):
            self._pop()
            if self.tokens and self.tokens[0] == "(":
                self._pop()
                if not self.tokens or self.tokens[0] != ")":
                    raise ValueError("currentUser( не закрыт")
                self._pop()
            return self.current_user
        token = self._pop()
        if token is None:
            raise ValueError("нет значения")
        return token

    def _pop(self) -> str | None:
        if not self.tokens:
            return None
        return self.tokens.pop(0)

    def _peek_word(self, word: str) -> bool:
        return bool(self.tokens) and self.tokens[0].lower() == word

    def _ahead_word(self, index: int, word: str) -> bool:
        return len(self.tokens) > index and self.tokens[index].lower() == word


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "(),":
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < len(text) and text[j] != '"':
                if text[j] == "\\" and j + 1 < len(text):
                    buf.append(text[j + 1])
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j + 1
            continue
        if text.startswith((">=", "<=", "!="), i):
            tokens.append(text[i : i + 2])
            i += 2
            continue
        if ch in "=<>~":
            tokens.append(ch)
            i += 1
            continue
        j = i + 1
        while j < len(text) and not text[j].isspace() and text[j] not in "(),=<>~":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def _and_pred(left, right):
    return lambda issue: left(issue) and right(issue)


def _or_pred(left, right):
    return lambda issue: left(issue) or right(issue)


def _cmp(issue: Issue, field: str, op: str, raw: str, parser: _Parser) -> bool:
    name = field.lower()
    value = raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw
    if op == "~":
        return value.lower() in issue.blob()
    actual = _field(issue, name)
    if op in {">=", ">", "<", "<="}:
        left = _as_date(actual, parser.today)
        right = _as_date(value, parser.today)
        if left is None or right is None:
            return False
        if op == ">=":
            return left >= right
        if op == ">":
            return left > right
        if op == "<":
            return left < right
        return left <= right
    if op == "!=":
        return actual.lower() != value.lower()
    if op != "=":
        raise ValueError(f"оператор {op} не поддерживается на тестовых данных")
    return actual.lower() == value.lower()


def _field(issue: Issue, name: str) -> str:
    if name in {"reporter", "creator"}:
        return issue.reporter
    if name == "assignee":
        return issue.assignee
    if name in {"statuscategory", "status_category"}:
        return issue.status_category
    if name == "status":
        return issue.status
    if name == "parent":
        return issue.parent
    if name in {"key", "issuekey"}:
        return issue.key
    if name == "created":
        return issue.created
    if name in {"resolutiondate", "resolved"}:
        return issue.resolutiondate
    return ""


def _as_date(value: str, today: date) -> date | None:
    text = (value or "").strip().strip('"')
    rel = re.fullmatch(r"-(\d+)d", text)
    if rel:
        return today - timedelta(days=int(rel.group(1)))
    if text.lower() == "today":
        return today
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _linked_to(issue: Issue, key: str, link_type: str) -> bool:
    for link in issue.links:
        if str(link.get("key") or "").lower() != key.lower():
            continue
        if link_type and str(link.get("type") or "").lower() != link_type.lower():
            continue
        return True
    return False
