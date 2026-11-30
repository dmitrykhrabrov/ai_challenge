# Архитектурное ревью ai-challenge

Дата: 2026-11-30. Ревизия: `9e35ca6` (task 20), 18 коммитов с 2026-11-08 по 2026-11-30.
Границы: код и тесты не менялись; прочитаны `app/`, ключевые тесты, `AGENTS.md`,
`learn/contour.md`, `learn/day-20/tz.md`, `learn/day-20/review.md`, `requirements.txt`,
`prompts/`, роль `app/static/index.html`, роль `video/build_demo.py`. `.env` не читался.
Полный прогон тестов не повторялся; `pytest --collect-only` даёт 91 тест, что совпадает
с заявленным «91 passed». Ниже каждое утверждение о коде снабжено файлом и строкой.

## 0. Короткий вывод

Проект вырос в рабочий агентский монолит на ~11 тыс. строк: FastAPI, собственный
tool-loop, четыре MCP-соединения, JSONL-сессии, слои памяти, профиль, договорный
workflow, планировщик и отчётный пайплайн. Функциональность собрана и проверена
91 тестом, но границы слоёв размыты: `agent.py`, `mcp_hub.py`, `memory.py`,
`transactions_server.py` совмещают несколько ответственностей, бизнес-логика
пишет файлы и ходит в БД напрямую, а тесты в основном белые и живые.

Рекомендация одна: **модульный монолит с bounded contexts, гексагональными портами
на внешних швах и явным pipeline/middleware в агентском цикле**. FastAPI, MCP-хаб,
JSONL/JSON-хранилища, текущие тесты и формат ответов сохраняются; RAG добавляется
отдельным контекстом `knowledge`, а не растворяется в `memory.py`. Это даёт задел
под RAG и AI-паттерны без переписывания на фреймворк и без распределённой системы.

## 1. Инвентаризация

Всего `app/*.py`: 10 951 строка, из них `app/tools/` — 1 680. Тесты: 2 652 строки,
7 файлов, 91 тест. Размеры ниже — фактические строки файла.

| Модуль | Ответственность | Зависимости `app.*` | Строк | Главные проблемы |
|---|---|---|---:|---|
| `app/main.py` | FastAPI-приложение, lifespan, DTO, HTTP-эндпоинты, SSE | `agent`, `mcp_hub`, `config`, `deepseek_client`, `pricing`, `session_store`; лениво `memory`, `profile`, `day10`, `usage_debug` | 569 | Транспорт, DTO, маппинг ошибок, оркестрация и статика в одном модуле; 22 HTTP-маршрута без собственных тестов |
| `app/agent.py` | Агентский цикл LLM ↔ tools, сессии, профиль, инварианты, договор, роли, почта, контекст, usage | `config`, `context_compress`, `deepseek_client`, `mcp_hub`, `pricing`, `usage_debug`, `session_store`, `tools`; лениво `profile`, `invariants`, `contract_flow`, `day10` | 647 | `run_agent` — 405 строк и 10+ ответственностей; аргументы инструментов переписываются по именам; ранние ответы и сборка контекста в одном теле |
| `app/mcp_hub.py` | MCP-соединения, имена и префиксы, допуск, подтверждение, ошибки, следы, диспетчеризация | `tools`; лениво `transactions_server` | 1 004 | God-модуль: lifecycle, политика, UI консоли, трассировка и gateway в одном файле; приватные поля — тестовый API |
| `app/config.py` | Константы окружения, цены, пути, cron | `dotenv` | 138 | Env читается на import; нет `Settings`-объекта; часть env живёт вне `config` |
| `app/deepseek_client.py` | HTTP-клиент DeepSeek, сборка payload, извлечение текста | `config`; лениво `mcp_hub` | 157 | Одна попытка без retry/backoff; `emit_request_body` тянет `mcp_hub` |
| `app/tools/__init__.py` | Реестр схем и обработчиков, `execute_tool` | все `app.tools.*` | 88 | Схемы и handlers в одном списке; контекст (`session_id`, `role`) подставляет агент, а не реестр |
| `app/tools/*.py` | 13 локальных инструментов: время, калькулятор, почта, календарь, Bitrix, EPUB, текст, usage, память, профиль, handoff, Jira, Confluence | `memory`, `profile`, `day10`, `session_store`, `atlassian_query`, `config`; внешние `httpx`, `imaplib` | 1 680 | Синхронные сетевые/файловые вызовы в async-цикле; жёсткие env-чтения; `ask_agent` продублирован |
| `app/memory.py` | Слои памяти, замена фактов, доска задачи, бюджеты, сборка контекста, summarization | `config`, `context_compress`, `day10`, `session_store`; лениво `profile`, `contract_flow`, `invariants`, `deepseek_client`, `usage_debug` | 1 037 | Доменные правила, JSON-хранилище и сборка промпта в одном модуле; `_LOCK` только внутри процесса |
| `app/profile.py` | Профиль: хранение, извлечение предпочтений регулярками, конфликт выбора, анкета, оценка ответа | `session_store` | 906 | Regex-парсинг естественного языка без eval; файловое хранилище внутри сервиса; приватный вызов `session_store._safe_session_id` |
| `app/contract_flow.py` | Состояние договора, разбор описания API, вопросы, черновик, валидация, рендер | stdlib | 707 | State machine, storage, парсинг и рендер в одном модуле; `profile.playbook` никогда не выставляется |
| `app/context_compress.py` | Старые режимы сжатия, форматирование, summary; с Дня 11 — тонкая обёртка над `memory` | `config`, `deepseek_client`, `session_store`; лениво `memory`, `day10` | 403 | После `return` на 273–279 строки 281–402 мертвы; старые режимы остались в API |
| `app/session_store.py` | JSONL-события, messages, summary, поиск, статистика, public view | `config`, `pricing` | 511 | Append перечитывает весь файл и считает seq; нет lock; repository, analytics и search в одном модуле |
| `app/scheduler.py` | Cron, сбор/отчёт, MCP-клиент планировщика, следы | `config`, `mcp_hub`, `transactions_server` | 636 | Импортирует серверный модуль ради `TYPES`; `RECONNECT_S` не используется; клиент и планировщик вместе |
| `app/scheduler_server.py` | MCP-сервер планировщика, SQLite-хранилище и валидация | `config`, `transactions_server` | 435 | `connect` импортирован, но не используется (тестовый seam); сервер и storage вместе |
| `app/transactions_server.py` | MCP-сервер проводок, PostgreSQL, поиск, сводка, рендер, пайплайн, запись файла | `psycopg`, `mcp` | 807 | Домен отчёта, SQL, MCP-регистрация и файловая запись в одном модуле; абсолютный путь к CSV |
| `app/atlassian_query.py` | JQL-сборка, парсер, поиск по fixture, дерево Confluence | stdlib | 419 | Самодостаточный парсер; живые HTTP-вызовы остались в `tools/atlassian_wiki.py` |
| `app/invariants.py` | Markdown-инварианты, команда `/invariant`, проверка реплики | stdlib | 223 | Файл-хранилище и политика в одном месте; глобальный `_LOCK` |
| `app/pricing.py` | Оценка USD/RUB, peak/off-peak | `config` | 116 | Чистый модуль; хороший кандидат на вынос без риска |
| `app/usage_debug.py` | JSONL-лог usage провайдера | stdlib | 50 | Путь зафиксирован на import; нет ротации |
| `app/day10.py` | Роли, версии договора, письма, старые window-режимы, токены | `config`, `session_store`; лениво `memory`, `context_compress` | 506 | Смешаны роли, версии, комната и мёртвые legacy-ветки; `facts`-события почти не используются |

Вывод по инвентаризации: три модуля больше 900 строк (`mcp_hub`, `memory`, `profile`),
четыре — 600–900 (`agent`, `contract_flow`, `scheduler`, `transactions_server`).
Почти каждый совмещает минимум три слоя: домен, хранение и транспорт.

## 2. Ревью кода

### 2.1. God-модули и смешение слоёв

| # | Факт | Вывод |
|---|---|---|
| F1 | `app/agent.py:243-647`: `run_agent` — 405 строк. Внутри: bootstrap сессии (292–338), профиль/инвариант/договор (305–337), роли и почта (338–368), сборка контекста (369–398), лимиты (408–416), LLM-цикл (471–647), переписывание аргументов по именам (575–592), persist (536–542, 628–635), usage/cost (425, 510), SSE (441–455). | Это не функция, а приложение в функции. Любая правка поведения (например, порядок гейтов) требует чтения всего тела. Нужен pipeline стадий с явным порядком и `RunContext`. |
| F2 | `app/mcp_hub.py:588-1004`: `McpHub` (lifecycle, `_serve`, `close`), `execute_named_tool` (939–1004), `merge_tool_schemas` (401–480), `CallGate` (277–302), консоль (313–357), trace (840–862), ошибки (102–123). | Восемь ответственностей в одном модуле. Политика допуска/подтверждения не должна зависеть от консоли и от тестов через `_clients`. |
| F3 | `app/memory.py:385-543`: `write_memory` сам читает/пишет JSON и применяет правила роли; `app/memory.py:821-1037`: `prepare_memory_messages` собирает system-сообщения и режет ленту. | Домен и хранилище слиты. Невозможно заменить JSON на SQLite/Postgres, не трогая правила памяти; сборка контекста не переиспользуется для RAG. |
| F4 | `app/main.py:61-139` — DTO, `177-210` — маппинг `AgentResult → AgentResponse`, `213-225` — маппинг исключений, `233-420` — эндпоинты, `505-569` — SSE. | HTTP-слой знает о доменных результатах и исключениях слишком много. Роутеры и схемы нужно разделить, оставив точные пути и поля. |
| F5 | `app/transactions_server.py:604-799`: `build_server` регистрирует 9 инструментов; `243-596` — SQL, сводка, валидация, рендер, запись; `20-21` — абсолютный CSV и ожидаемое число строк. | Домен отчёта нельзя протестировать без MCP/PG; серверный модуль нельзя импортировать в веб-процесс без `psycopg`. |
| F6 | `app/contract_flow.py:552-655`: `handle_turn` одновременно распознаёт событие, проверяет переход, пишет файл и формирует ответ; `27-46` — таблица переходов; `698-707` — сборка блока контекста. | Хорошая идея «переход применяет только код» тонет в модуле. Нужны `ContractMachine` (чистая), `ContractStore`, `ContractRenderer`, `ContractService`. |
| F7 | `app/scheduler.py:24` импортирует `TYPES` из `app.transactions_server`; `app/scheduler_server.py:22` импортирует `connect`, но не использует. | Клиентская часть тянет серверный модуль, `psycopg` и MCP SDK в веб-процесс. Константы типов должны жить в домене, а не в сервере. |

### 2.2. Импорты, циклы, встречные зависимости

| # | Факт | Вывод |
|---|---|---|
| F8 | `app/memory.py:20-21` импортирует приватные `_dialog_api_messages`, `_emit` из `context_compress` и `role_suffix` из `day10`; `app/context_compress.py:271-279` лениво импортирует `memory`; `app/day10.py:300` лениво импортирует `memory`. | Встречная зависимость `memory ↔ context_compress` и `memory ↔ day10`. Ленивый импорт маскирует цикл, а не устраняет его. Общие `messages`/`progress` нужно вынести в `conversation`/`platform`. |
| F9 | `app/profile.py:499` вызывает `session_store._safe_session_id` — приватную функцию другого модуля. | Политика ID должна быть публичной и жить в `conversation/ids.py`; иначе переезд хранилища ломает профиль. |
| F10 | `app/mcp_hub.py:257` лениво импортирует `transactions_server.report_rel_path`; `app/agent.py:300,307,318,328,338,344` — ленивые импорты профиля, инвариантов, договора, day10. | Ленивые импорты скрывают граф зависимостей и являются симптомом циклов/слоёв. В целевой схеме их место — composition root. |
| F11 | `app/main.py:284,314,321,333,350,361,377,401,409,417` — импорты домена внутри эндпоинтов; `app/memory.py:833,846,851` — внутри сборки контекста. | Зависимости не видны на уровне модуля, тесты не могут подменить их через конструктор. Нужен явный wiring. |

Настоящего падения import-time цикла сейчас нет, но граф двунаправленный. Это важнее:
при добавлении RAG `memory` и `knowledge` начнут зависеть друг от друга так же, если
не ввести правило «домен не импортирует адаптеры».

### 2.3. Прямой доступ к файлам и БД из бизнес-логики

| # | Факт | Вывод |
|---|---|---|
| F12 | `app/session_store.py:62-80`: каждый `append_event` вызывает `load_events` (37–53), затем `next_seq`, затем открывает файл на append. | O(n²) на сессию и гонка seq при двух одновременных `/agent` в одну сессию: оба прочитают одинаковый максимум. Нужен один writer на сессию, монотонный seq и lock/queue. |
| F13 | Неатомарные записи: `app/memory.py:143-144`, `app/profile.py:161-162`, `app/day10.py:173-177`, `app/contract_flow.py:97-105`, `app/invariants.py:84-92`, `app/session_store.py:77-79`. Атомарная запись есть только в `app/transactions_server.py:418-434`. | Падение процесса посреди `write_text` оставляет обрезанный JSON/MD, а `_read_json` молча вернёт fallback и «потеряет» память/профиль. Нужен общий atomic writer. |
| F14 | `app/memory.py:289-302`: `clear_memory_layer("tape")` сам перечитывает и перезаписывает JSONL сессии, минуя `session_store`. | Обход repository ломает инварианты событий и может потерять параллельный append. Очистка ленты должна быть методом `SessionStore`. |
| F15 | За один ход события сессии читаются несколько раз: `app/agent.py:342` (`session_role`), `346` → `app/day10.py:392` (`apply_user_message`), `app/profile.py:660` (`consider_profile_turn`), `app/memory.py:830` (`prepare_memory_messages`), плюс `app/contract_flow.py:82-94` читает файл задачи. | На каждый ход — 4–5 полных парсингов JSONL и файла договора. Это и latency, и рассинхронизация: между чтениями состояние может измениться. Нужно одно read-model на запрос. |
| F16 | `app/tools/yandex_mail.py:111-145` открывает IMAP-соединение на каждый вызов; `app/tools/atlassian_wiki.py:229-235,276-304` делает синхронные `httpx`-запросы; `app/mcp_hub.py:954-955` вызывает `execute_tool` синхронно, `app/agent.py:610` ждёт это в async-цикле. | Блокирующий tool останавливает event loop: SSE не идёт, параллельные запросы ждут. Нужен async gateway с `asyncio.to_thread`/executor и таймаутами. |
| F17 | `app/transactions_server.py:20-21`: `CSV_PATH = C:\Users\khrabrov\Downloads\...` и `EXPECTED_ROWS = 6_362_620`; `prepare_journal` (143–182) перезаливает базу при несовпадении. | Тесты и запуск привязаны к машине пользователя и конкретному CSV. На чистой машине `test_day17`/`test_day19` не воспроизводимы. Нужен fixture-порт и явный `skip` для live. |
| F18 | `app/mcp_hub.py:277-302` `CallGate` читает ответ из консоли; `313-327` `read_confirmation_line` открывает `CONIN$`; `execute_named_tool:967-979` вызывает gate внутри диспетчеризации. | Подтверждение — UI-адаптер, а не часть домена. Перенос в API/UI сейчас сломает сценарии и тесты; в целевой схеме нужен `ConfirmationPort` с консольным адаптером по умолчанию. |

### 2.4. Дублирование

| # | Факт | Вывод |
|---|---|---|
| F19 | Сборка сообщений в пяти местах: `app/agent.py:277-406`, `app/memory.py:982-991`, `app/day10.py:487-491`, `app/session_store.py:123-151`, `app/context_compress.py:375-384`. | Пять разных правил «что увидит модель». Любая правка контекста должна вноситься в пять мест. Нужен один `ContextAssembler` с источниками. |
| F20 | Разбор JSON в tool-обмене в четырёх местах: аргументы tool-call — `app/agent.py:552-561`, `app/tools/__init__.py:66-84`; текст результата — `app/scheduler.py:514-534`; конверт пайплайна — `app/mcp_hub.py:483-500`. Ошибки обрабатываются по-разному. | `json.JSONDecodeError` в одном месте даёт `{}`, в другом — `ok:false`, в третьем — `ToolCallError`. Нужен один `decode_arguments` с типизированной ошибкой. |
| F21 | Два `ask_agent`: реальный в `app/agent.py:105-167` и запасной в `app/tools/agent_handoff.py:48-79`; второй возвращает «вызов принят циклом агента», не отправляя письмо. | Два поведения одного имени. Модель/тест могут попасть в заглушку. Оставить один use case, второй удалить. |
| F22 | `_tool_record` продублирован в `app/mcp_hub.py:378-387` и `app/scheduler.py:462-469`; `_hub_available`/`_hub_reason` (`mcp_hub.py:921-936`) используют duck-typing через `getattr`. | Склейка адаптеров через `getattr` нужна только тестам. Нужен общий `ToolSpec`/`McpToolRecord` и явный интерфейс. |
| F23 | Env/proxy/SSL собираются независимо: `app/deepseek_client.py:17-28`, `app/tools/bitrix_tasks.py:13-25`, `app/tools/yandex_calendar.py:27-40`; `app/config.py:135-138`. | Три разные политики proxy/verify. Один `HttpClientFactory` в `platform`. |
| F24 | Чтение/запись JSON руками: `session_store.py:37-53,62-80`, `memory.py:133-144`, `profile.py:151-162`, `day10.py:160-177`, `contract_flow.py:82-106`, `invariants.py:63-92`, `usage_debug.py:43-49`. | Семь разных fallback-политик на битый файл. Нужны общие `read_json`/`write_json_atomic` с версией схемы. |

### 2.5. Глобальное состояние и env

| # | Факт | Вывод |
|---|---|---|
| F25 | `app/config.py:25-138` читает env на import и хранит константы; тесты подменяют атрибуты модулей (`tests/test_day20_orchestration.py:370` — `app.mcp_hub.TOOL_TIMEOUT_S`; `tests/test_day17_transactions.py:371-377` — `main_module.McpHub`, `scheduler_module.Scheduler`). | Конфигурация не инжектируется. Нельзя поднять два экземпляра с разными настройками, нельзя честно протестировать env-ветки. Нужен `Settings.from_env()` и передача в конструкторы. |
| F26 | `app/mcp_hub.py:340-357`: `_prepare_stdio.done` — атрибут функции как глобальный флаг; `tests/test_day16_mcp.py:158,167` его сбрасывают вручную. | Скрытое глобальное состояние, которое тест обязан знать. Нужен явный `Console`/`Stdio` адаптер. |
| F27 | Пять независимых `threading.Lock`: `memory.py:24`, `profile.py:19`, `day10.py:18`, `invariants.py:14`, `usage_debug.py:11`; в `session_store.py` lock нет. | Локи не координируют общие файлы (например, `contracts.json` и `data/memory`), а session append вообще без блокировки. Нужен один storage-слой с локом на ресурс. |
| F28 | `app/main.py:39-42`: `app.state.mcp_hub`, `app.state.day18_scheduler`; `app/transactions_server.py:28`, `app/mcp_hub.py:22`, `app/scheduler.py:26` — фиксированные `ROOT`/`REPORT_DIR`; `app/usage_debug.py:12` — фиксированный путь. | Глобальные синглтоны и абсолютные пути. Для тестов и RAG-инжеста нужен `WorkspacePaths`, создаваемый в composition root. |

### 2.6. Ошибки, таймауты, ретраи

| # | Факт | Вывод |
|---|---|---|
| F29 | `app/context_compress.py:273-279` — безусловный `return await prepare_memory_messages(...)`; строки `281-402` недостижимы. `app/day10.py:419-506` (`prepare_window_messages`, `tail_by_*`, `format_facts_message`) вызывается только из этой мёртвой ветки. `merge_facts` (`day10.py:235`), `parse_structured_facts` (`184`), `apply_dialog_preferences` (`profile.py:737`) не имеют вызовов. | Мёртвый legacy-слой ~250–300 строк создаёт ложное впечатление поддержки старых режимов. Удаление — самый безопасный первый рефакторинг, но сначала нужен characterization-тест на текущий `memory_layers`. |
| F30 | `app/memory.py:794-803` и `937-942` глушат любое исключение summary и молча откатываются на `tail`; `app/context_compress.py:340-345` старый путь делает то же. | Пользователь не узнает, что сжатие не удалось; деградация не видна в метриках. Нужен типизированный результат `SummaryOutcome(ok/fallback/reason)` и лог. |
| F31 | `app/deepseek_client.py:113-116`: один `post`, `raise_for_status`, без retry/backoff; `app/scheduler.py:31` определяет `RECONNECT_S`, но переподключения нет. | Любой 429/502/сетевой сбой валит ход. Ретраи должны жить в LLM-адаптере (идемпотентный chat completion), а не в цикле агента. |
| F32 | `app/main.py:213-225`: `RuntimeError → 500`, `ValueError → 502`, `HTTPStatusError → статус апстрима`; своего кода ошибки нет. | UI вынужден разбирать `detail` строкой. Нужны доменные ошибки (`AgentError`, `ToolError`, `ConfigError`) и один API-маппер. |
| F33 | `app/mcp_hub.py:815-826` ловит любое исключение вызова и помечает сервер `server_unavailable`; локальные инструменты возвращают `{ok:false,error}` (`tools/__init__.py:83-88`), MCP — конверт с `error_kind` (`mcp_hub.py:102-123`). | Два формата ошибки для модели; баг инструмента маскируется под падение сервера. Нужен единый `ToolResult` с `error_kind` и `executed`. |
| F34 | `app/agent.py:369-380` передаёт в бюджет контекста только `TOOL_SCHEMAS`, а MCP-схемы добавляются позже (`app/agent.py:463-466`); `app/memory.py:856-864` считает `tools_tokens` по переданному списку. | Бюджет контекста недооценивает MCP-инструменты; при четырёх серверах и больших схемах возможен переполнение. Схемы должны собираться до расчёта бюджета. |
| F35 | `app/agent.py:565-573` при повторном tool-вызове делает ранний `return` после того, как assistant-сообщение с `tool_calls` уже записано (`536-542`), а часть tool-ответов может быть не записана. | На следующем ходе `drop_incomplete_tail` (`session_store.py:106-120`) отрежет всю цепочку, включая успешные вызовы. Нужно либо завершать цепочку tool-сообщениями, либо не персистить assistant до исполнения. |

### 2.7. Тесты: что покрыто и что держится на порядке

Файлы и зависимости:

| Файл | Строк | Что проверяет | Внешняя зависимость |
|---|---:|---|---|
| `tests/test_day16_mcp.py` | 432 | сборка tools, префиксы, допуск, gate, live-соединения | `npx`, Node, git-сервер, сеть; `tests/test_day16_mcp.py:386-428` |
| `tests/test_day17_transactions.py` | 394 | MCP-сервер проводок, tools, gate, lifespan, консоль | PostgreSQL, загруженный CSV, Windows `CONIN$`; `tests/test_day17_transactions.py:249-394` |
| `tests/test_day18_scheduler.py` | 549 | cron, SQLite-хранилище, слоты, отчёты, фейковый клиент | временный SQLite; `fetch_turnover` замокан |
| `tests/test_day19_pipeline.py` | 586 | пайплайн, остановки, файл, checksum, следы | PostgreSQL и фиксированные даты 2026-05-27…29; `tests/test_day19_pipeline.py:249-586` |
| `tests/test_day20_orchestration.py` | 575 | префиксы, lifecycle, note, ошибки, подтверждение | фейковый хаб; без сети |
| `tests/test_video_run_name.py` | 26 | имя папки ролика | нет |
| `tests/test_voiceover_tts_cache.py` | 90 | кэш TTS | файлы/сеть Edge |

Что не покрыто напрямую:

- `memory.py` (1 037 строк), `profile.py` (906), `contract_flow.py` (707),
  `context_compress.py` (403), `session_store.py` (511), `invariants.py` (223),
  `main.py` (569) не имеют собственных тестов. Их поведение проверяется только
  косвенно через день 20 (note) и живые сценарии.
- Нет тестов на `run_agent` с tools: max_iterations, repeated_tool, JSON-аргументы,
  `ask_agent`, handoff, SSE, пустой ответ, ошибка LLM. Единственный тест цикла —
  `tests/test_day20_orchestration.py:493-541`, где LLM сразу отвечает текстом.
- Нет тестов на HTTP-эндпоинты, которые использует `app/static/index.html`
  (12 fetch-вызовов; `/agent/stream` — `index.html:1068`, `/api/sessions` — `526`,
  `/api/profiles` — `374`).
- Нет тестов на `pricing.py` peak/off-peak и cache hit/miss.
- Нет eval-набора: тесты проверяют структуру (имена, поля, следы), а не качество
  выбора инструмента и не факт, что ответ не выдуман.

Что держится на порядке и глобальном состоянии:

- `tests/test_day16_mcp.py:388` удаляет `YANDEX_360_MAIL_OAUTH_TOKEN` из `os.environ`
  и восстанавливает в `finally`; параллельный прогон с другим тестом, который ждёт
  токен, небезопасен.
- `tests/test_day16_mcp.py:158,167` сбрасывает `_prepare_stdio.done` и подменяет
  `sys.stdout`; тест зависит от глобального флага.
- `tests/test_day17_transactions.py:302-347` подменяет `sys.stdin` и `builtins.open`
  глобально, проверяя Windows-ветку `CONIN$`.
- `tests/test_day17_transactions.py:369-378` подменяет `main_module.McpHub` и
  `scheduler_module.Scheduler`; порядок импорта и восстановления критичен.
- `tests/test_day17_transactions.py:217,250` и `tests/test_day20_orchestration.py:199-231`
  используют приватные `_clients`, `_read_answer`, `_load_sdk`, `_create_client`.
  Это не тесты контракта, а тесты реализации: любой перенос ломает их.
- `tests/test_day19_pipeline.py:257,499-573` и `tests/test_day17_transactions.py:249-394`
  ждут конкретные даты и данные PostgreSQL; на другой базе результат другой.
- `tests/test_day19_pipeline.py:363-392` пишут реальные файлы в `data/day19` и чистят
  их через `addCleanup`; параллельный запуск (xdist) будет гонкой.

Вывод: 91 тест — это в основном контрактные тесты MCP-дня и живые интеграции,
а не регрессия ядра. Для безопасного рефакторинга сначала нужны characterization-
тесты на `memory/profile/contract/session/agent/API`, затем разделение live/unit.

### 2.8. Безопасность и доверие к внешним описаниям

| # | Факт | Вывод |
|---|---|---|
| F36 | `app/mcp_hub.py:390-398` переносит `description` MCP-сервера в схему для модели; `239-245` использует это описание как текст подтверждения; `459-462` кладёт его в binding. | Описание инструмента приходит от внешнего сервера и может содержать инструкции для модели. Спецификация MCP прямо считает описания инструментов недоверенными, пока сервер не доверенный (https://modelcontextprotocol.io/specification/2025-06-18). Нужны trust-флаг сервера, санитизация и фиксированный текст подтверждения для опасных действий. |
| F37 | `app/transactions_server.py:195-205`: `_dates` проверяет только `1 <= day <= 31`, а не календарь. `2026-02-31` проходит проверку, затем падает на `%s::date` в SQL. | Ошибка валидации превращается в «отказ хранилища» (`_rows`, 208–215), а не в понятную ошибку аргумента. Нужен `datetime.date.fromisoformat`. |
| F38 | `app/main.py` не имеет аутентификации/CORS/ограничения частоты; `/agent` и `/agent/stream` доступны любому, кто достучался до порта. | Для локального демо это допустимо, для RAG с корпоративными документами — нет. В первую волну не трогаем, но в целевой — auth на API и allowlist инструментов. |

## 3. Целевая архитектура

### 3.1. Рекомендация и trade-off

**Модульный монолит с bounded contexts + гексагональные порты на внешних швах +
pipeline/middleware в агентском цикле.**

- Монолит, потому что один процесс, одни JSONL/JSON-файлы, MCP-серверы уже
  subprocess'ы, а масштабирования и независимого деплоя контекстов нет. Микросервисы
  добавили бы сетевые отказы, распределённые транзакции и сломали бы живые тесты.
- Bounded contexts, потому что «папки по типам файлов» не мешают `memory.py`
  импортировать `contract_flow.py`. Контекст — это правило зависимостей, а не имя папки.
- Порты только на швах, где есть вариантность: LLM, инструменты, хранилища,
  retrieval. Порты на каждый внутренний вызов дали бы boilerplate и DTO-маппинг,
  который для 11 тыс. строк дороже пользы.
- Pipeline, потому что текущий `run_agent` уже pipeline, только записанный в одном
  теле. Явные стадии сохраняют порядок гейтов и делают поведение тестируемым.

Trade-off: появится больше модулей и один слой косвенности (порты/адаптеры), из-за
чего первые изменения станут медленнее. Компенсация — facades со старыми импортами,
поведенческие тесты до переноса и миграция по одному шву. Это дешевле, чем
переписывание на LangGraph/LlamaIndex, которое обнулило бы 91 тест и скрыло бы
промпты и схемы инструментов. Anthropic прямо рекомендует начинать с простых
композируемых паттернов и прямых вызовов API, а не с фреймворков
(https://www.anthropic.com/research/building-effective-agents).

### 3.2. Рассмотренные альтернативы

| Вариант | Плюсы | Минусы для этого проекта | Решение |
|---|---|---|---|
| Слоистая/Clean по всему проекту | Знакомые слои, тестируемость домена | Для 11 тыс. строк и 20 дней разработки даёт много DTO-маппинга и «анемичных» сервисов; текущие тесты завязаны на модули | Не как догма; применять слои внутри контекстов |
| Гексагональная на каждом модуле | Изоляция адаптеров, тесты без сети | Порты на каждый чих, много файлов; MCP/JSON уже отделены неявно | Только на внешних швах: LLM, tools, storage, retrieval |
| Модульный монолит с bounded contexts | Один деплой, явные границы, дешёвая миграция, RAG — новый контекст | Нужна дисциплина и architecture-тест, иначе «папки ради папок» | **Рекомендуется** |
| Pipeline/middleware для агентского цикла | Явный порядок гейтов, тесты стадий, SSE/бюджеты в одном месте | Можно переусердствовать со стадиями и потерять простоту | **Рекомендуется внутри агента** |
| Микросервисы | Независимый деплой/масштаб | Не нужен масштаб; ломает общие файлы, подтверждение, live-тесты | Не сейчас |

### 3.3. Bounded contexts

| Контекст | Что внутри | Что не должно импортировать |
|---|---|---|
| `conversation` | события сессии, messages, seq, search, stats, public view | FastAPI, MCP, memory/profile |
| `context` | память, профиль, сжатие, инварианты, сборка контекста | MCP, tools, API |
| `agent` | цикл, стадии, политика лимитов, события прогресса | конкретные MCP/tools адаптеры (только порты) |
| `tools` | локальный реестр, `ToolSpec`, gateway, контекст вызова | память/профиль напрямую (только через порты) |
| `mcp` | соединения, имена, допуск, подтверждение, ошибки, трассы | профиль, договор, память |
| `workflows` | договор, отчёт, планировщик | FastAPI, MCP-регистрация |
| `knowledge` (новый) | ingestion, chunking, retrieval, citations | `memory`, `agent` напрямую |
| `platform` | Settings, LLM-клиент, storage, observability | доменные правила |
| `api` | роутеры, DTO, ошибки HTTP | файлы/БД напрямую |
| `entrypoints` | `web`, `mcp_transactions`, `mcp_scheduler`, `scheduler_worker`, `rag_ingest` | — (только здесь собираются адаптеры) |

### 3.4. Дерево каталогов «станет»

```
app/
├─ main.py                         # create_app(), lifespan, include_router; app = create_app()
├─ api/
│  ├─ schemas.py                   # ChatRequest, AgentRequest, AgentResponse, Profile*, ...
│  ├─ errors.py                    # доменные ошибки → HTTP
│  └─ routes/
│     ├─ chat.py                   # /chat, /chat/text
│     ├─ agent.py                  # /agent, /agent/text, /agent/stream
│     ├─ sessions.py               # /api/sessions*, /api/session/*
│     ├─ profiles.py               # /api/profiles*, /api/session/*/profile, anketa
│     ├─ memory.py                 # /api/memory/clear, /api/room*
│     └─ meta.py                   # /health, /api/meta, /
├─ agent/
│  ├─ contract.py                  # RunRequest, RunContext, AgentResult, ProgressEvent
│  ├─ loop.py                      # запуск pipeline, единый run_agent-фасад
│  ├─ stages/
│  │  ├─ bootstrap.py              # сессия, ensure_session_start, bind profile
│  │  ├─ guards.py                 # invariant → profile → contract (порядок сохранён)
│  │  ├─ routing.py                # роль, менеджер, handoff
│  │  ├─ context.py                # ContextAssembler + sources
│  │  ├─ llm.py                    # вызов LLMPort
│  │  ├─ tools.py                  # ToolGateway, несколько tool_calls
│  │  ├─ persist.py                # assistant/tool события
│  │  └─ finish.py                 # usage, cost, stopped_reason, SSE done
│  ├─ policy.py                    # max_iterations, repeated_tool, бюджеты
│  ├─ planner.py                   # позже: план для многошаговых задач
│  ├─ evaluator.py                 # позже: проверка ответа/цитат
│  └─ prompts.py                   # реестр prompt id/version (system, role, summary)
├─ conversation/
│  ├─ models.py                    # Event, Message, SessionStats
│  ├─ ids.py                       # safe_session_id, new_session_id (публично)
│  ├─ ports.py                     # SessionRepository, UsageStore
│  ├─ jsonl_repository.py          # атомарный append, lock per session
│  ├─ search.py                    # поиск по сессиям (позже — индекс)
│  └─ stats.py                     # usage/₽/счётчики
├─ context/
│  ├─ memory/
│  │  ├─ models.py                 # MemoryRecord, scope, layer
│  │  ├─ policy.py                 # allow_write, aliases, task/scalar/list
│  │  ├─ ports.py                  # MemoryStore
│  │  ├─ json_store.py
│  │  └─ service.py                # write/clear/read
│  ├─ profile/
│  │  ├─ models.py, policy.py, extract.py, store.py, service.py
│  ├─ compression/
│  │  ├─ budget.py                 # compute_budgets, select_tail_start
│  │  ├─ summarizer.py             # SummarizerPort, LLM-адаптер
│  │  └─ service.py
│  ├─ invariants/{service.py, store.py}
│  └─ assembler.py                 # ContextSource + бюджет + порядок слоёв
├─ tools/
│  ├─ registry.py                  # ToolSpec, ToolRegistry, схемы, контекст вызова
│  ├─ gateway.py                   # ToolGateway: local + MCP, policy, timeout
│  └─ local/                       # по одному модулю на инструмент
│     ├─ time.py, calculator.py, mail.py, calendar.py, bitrix.py
│     ├─ epub.py, local_text.py, memory.py, profile.py
│     ├─ handoff.py, atlassian.py, session_usage.py
├─ mcp/
│  ├─ hub.py                       # lifecycle соединений, открытие/закрытие
│  ├─ names.py                     # префиксы, model_tool_name, server_for_visible
│  ├─ policy.py                    # READ/BLOCK/confirm, CallGate-серия
│  ├─ errors.py                    # error_envelope, ToolResult
│  ├─ trace.py                     # mcp-connect/list/call/close
│  └─ client.py                    # SDK-адаптер (stdio/http)
├─ workflows/
│  ├─ contract/
│  │  ├─ machine.py                # _TRANSITIONS, события, guard
│  │  ├─ store.py                  # tasks/*.json + *.md
│  │  ├─ render.py                 # build_draft, render_document, render_state
│  │  └─ service.py                # handle_turn, context_block
│  ├─ reports/
│  │  ├─ types.py                  # TYPES (без импорта сервера)
│  │  ├─ search.py, summarize.py, validate.py, render.py
│  │  ├─ store.py                  # атомарная запись
│  │  └─ pipeline.py               # run_report_pipeline
│  └─ scheduler/
│     ├─ cron.py, service.py, client.py, store.py
├─ knowledge/                      # новый контекст RAG
│  ├─ models.py                    # Document, Chunk, Passage, Citation
│  ├─ ports.py                     # Retriever, Embedder, Indexer, Reranker
│  ├─ chunking.py, ingest.py, service.py, guard.py
│  └─ adapters/
│     ├─ pgvector.py               # hybrid search + RRF
│     └─ http_embedder.py
├─ integrations/
│  ├─ atlassian/{query.py, client.py}
│  ├─ mail/, calendar/, bitrix/
├─ platform/
│  ├─ config.py                    # Settings.from_env(), WorkspacePaths
│  ├─ llm/{port.py, deepseek.py, retry.py}
│  ├─ storage/{atomic_json.py, jsonl.py, paths.py}
│  └─ observability/{pricing.py, usage_log.py, tracing.py}
└─ entrypoints/
   ├─ web.py                       # uvicorn app.main:app (фасад)
   ├─ mcp_transactions.py          # python -m app.transactions_server (фасад)
   ├─ mcp_scheduler.py             # python -m app.scheduler_server (фасад)
   ├─ scheduler_worker.py          # фоновая задача (если вынести)
   └─ rag_ingest.py                # CLI инжеста
```

Важно: `app/main.py:app`, `app/transactions_server.py` и `app/scheduler_server.py`
остаются importable-фасадами, потому что на них завязаны `uvicorn`, subprocess-команды
(`app/mcp_hub.py:887-892`, `app/scheduler.py:488-496`), тесты и видео. Внутри они
делегируют в `entrypoints`/`workflows`.

### 3.5. Карта «было → станет»

| Было | Станет | Что сохраняем |
|---|---|---|
| `app/main.py` | `app/main.py` + `app/api/routes/*` + `api/schemas.py` + `api/errors.py` | Пути, тела запросов/ответов, `/agent/stream`, `/api/*`, статика |
| `app/agent.py` | `agent/loop.py` + `agent/stages/*` + `agent/policy.py` + `agent/prompts.py`; фасад `run_agent` | Сигнатура `run_agent`, `AgentResult`, `ToolTrace`, `LlmStep`, SSE-события |
| `app/mcp_hub.py` | `mcp/hub.py`, `mcp/names.py`, `mcp/policy.py`, `mcp/errors.py`, `mcp/trace.py`, `mcp/client.py`; фасад `mcp_hub.py` | `McpHub`, `ServerTools`, `CallGate`, `merge_tool_schemas`, `execute_named_tool`, константы и формат следов |
| `app/memory.py` | `context/memory/*` + `context/compression/*` + `context/assembler.py` | JSON-формат `data/memory`, правила роли, ключи/алиасы, бюджеты |
| `app/profile.py` | `context/profile/*` | Формат `data/memory/profiles/*.json`, поля, анкета, конфликт выбора |
| `app/context_compress.py` | `context/compression/*`; старые режимы удалить после characterization | `prepare_context_messages` как фасад; текущий `memory_layers` |
| `app/session_store.py` | `conversation/{models,ports,jsonl_repository,search,stats}.py` | JSONL-схема событий, seq, `context_summary`, `profile_*`, `contract_*` |
| `app/day10.py` | `conversation/roles.py` + `workflows/contract/versions.py` + `conversation/room.py`; legacy facts удалить | Роли, `role_suffix`, версии, `contract_pin`, `room.jsonl` |
| `app/contract_flow.py` | `workflows/contract/{machine,store,render,service}.py` | Таблица переходов, тексты, `tasks/*.json`/`*.md`, валидация |
| `app/invariants.py` | `context/invariants/{service,store}.py` | `data/invariants.md`, команда `/invariant`, порядок проверок |
| `app/pricing.py` | `platform/observability/pricing.py` | Формулы, peak/off-peak, RUB |
| `app/usage_debug.py` | `platform/observability/usage_log.py` | JSONL-поля, путь (через `WorkspacePaths`) |
| `app/scheduler.py` | `workflows/scheduler/{cron,service,client}.py` | Cron-семантику, слоты, missed, следы, один клиент |
| `app/scheduler_server.py` | `workflows/scheduler/store.py` + `entrypoints/mcp_scheduler.py`; фасад | SQLite-схему, `read_runs/save_run/fetch_turnover`, `python -m` |
| `app/transactions_server.py` | `workflows/reports/*` + `entrypoints/mcp_transactions.py`; фасад | 9 инструментов, SQL, формат отчёта, `bytes`/`checksum`, `python -m` |
| `app/atlassian_query.py` | `integrations/atlassian/query.py` | JQL-парсер и fixture-поиск |
| `app/tools/*` | `tools/local/*` + `tools/registry.py` + `tools/gateway.py` | Имена, схемы, описания, ответы `{ok,...}` |
| `app/config.py` | `platform/config.py` (`Settings`, `WorkspacePaths`) | Имена env, дефолты, цены |
| `app/static/index.html` | без изменений в первой волне; позже `static/js/*`, `static/css/*` | 12 fetch-контрактов и разметку |
| `tests/` | `tests/unit`, `tests/integration`, `tests/live`, маркеры `live` | 91 существующий тест; live — отдельный прогон |

### 3.6. Правила зависимостей

1. `api` зависит от application-сервисов и DTO; не читает файлы/БД и не импортирует `psycopg`/`mcp`.
2. `agent` зависит от портов (`LLMPort`, `ToolGateway`, `MemoryStore`, `SessionRepository`, `EventSink`); не импортирует `mcp_hub`, `tools.local`, `profile` напрямую.
3. `context`, `conversation`, `workflows` не импортируют FastAPI, `mcp`, `httpx`, `psycopg`; только доменные модели и порты.
4. `mcp`, `tools`, `integrations`, `platform` — адаптеры; могут импортировать доменные модели/порты, но не внутренности друг друга.
5. `entrypoints` — единственное место, где собираются конкретные адаптеры и `Settings`.
6. Между контекстами — только порты или события; общие типы — в `conversation/models.py` или `platform`.
7. Правило проверяется тестом `tests/test_architecture.py` на `ast` (без новой зависимости) или `import-linter` как dev-инструментом.

Почему это сохраняет функциональность: меняются имена модулей и владельцы кода, но не
протоколы. FastAPI-пути, MCP-команды, JSONL/JSON-форматы, поля `AgentResult`,
`error_kind`, формат отчёта и семантика подтверждения остаются прежними; старые
импорты живут как фасады до конца миграции. Это вариант Strangler Fig: новые швы
вводятся рядом, поведение переносится порциями, старый код удаляется после тестов
(https://martinfowler.com/bliki/StranglerFigApplication.html).

## 4. AI-паттерны и задел под RAG

### 4.1. Какие паттерны реально применимы

| Паттерн | Где живёт | Сейчас или после | Зачем и чем платим |
|---|---|---|---|
| Tool registry | `tools/registry.py` + `mcp/names.py` | Сейчас (рефакторинг) | Единые `ToolSpec`, схемы, валидация, контекст вызова. Сейчас схемы и handlers разъехались (`tools/__init__.py:28-59`), а контекст подставляет агент (`agent.py:575-592`). |
| Planner/executor | `agent/planner.py` + `workflows/*` | Частично сейчас, free-form planner — после | Детерминированные workflow (отчёт, договор) уже являются planner/executor. Свободный ReAct-планировщик не добавлять без eval: он повышает стоимость и непредсказуемость. |
| Router | `agent/policy.py` | Сейчас как extraction, LLM-router — после | Сейчас порядок `invariant → profile → contract → роль` зашит в `run_agent` (305–368). Нужен явный router с тем же порядком; LLM-классификатор — только после набора eval. |
| Reflection/evaluator | `agent/evaluator.py`, `workflows/reports/validate.py`, `workflows/contract/machine.py` | Частично сейчас, LLM-judge — после | Детерминированные валидаторы уже есть (отчёт, договор, `profile.score_answer` 883–906). LLM self-critique в цикле не включать: латентность/цена без доказанной пользы. |
| Memory | `context/memory` + `context/assembler.py` | Сейчас | Слои tape/working/long/profile уже есть; нужен порт и единый assembler, чтобы RAG был ещё одним источником, а не шестым способом собрать `messages`. |
| Guardrails | `agent/policy.py`, `mcp/policy.py`, `knowledge/guard.py` | Сейчас + после | Инварианты, admission, confirmation, лимиты уже есть. Добавить: недоверенные описания MCP (F36), prompt injection из документов, маскирование секретов, auth. OWASP LLM Top 10: prompt injection, sensitive information disclosure, excessive agency (https://genai.owasp.org/llm-top-10/). |
| Evals | `evals/` (новый), `tests/` | Сейчас baseline, RAG — после | 91 тест проверяет структуру, не качество. Нужны сценарии выбора инструмента/аргументов, отказов и цитат. |
| RAG: ingestion | `knowledge/ingest.py` + `integrations/*` | После | Использовать уже существующие Jira/Confluence/EPUB/локальный текст, а не писать новые коннекторы. |
| RAG: chunking | `knowledge/chunking.py` | После | Структурный чанкинг по заголовкам/абзацам, 600–900 токенов, overlap 10–15%, код/таблицы не рвать. |
| RAG: embeddings | `knowledge/ports.py` + `adapters/http_embedder.py` | После, провайдер — решение пользователя | Батчи, кэш по hash текста, ретраи. Не тащить torch в runtime без необходимости. |
| RAG: hybrid search | `knowledge/adapters/pgvector.py` | После | `pgvector` + PostgreSQL FTS (`tsvector`, русская конфигурация) + RRF; top-30 → rerank → top-5. |
| RAG: rerank | `knowledge/ports.py` (`Reranker`, опционально) | После | Cross-encoder/LLM-rerank только если recall есть, а precision нет; иначе лишняя латентность. |
| RAG: citations | `knowledge/models.py` + `agent/stages/context.py` + `api/schemas.py` | После, но контракт готовить сейчас | Каждый passage несёт `document_id`, `chunk_id`, `source_uri`, `title`, `section`, `score`; ответ обязан ссылаться. |
| Observability | `platform/observability` | Сейчас | Трейс LLM/tool/retrieval, стоимость, длительности; сейчас есть `usage_debug` и stdout-трейсы, но нет корреляции по `run_id`. |
| Human-in-the-loop | `mcp/policy.py` + `ConfirmationPort` | Сейчас console, позже API/UI | Не ломать текущую семантику `y/n` и серию git; порт позволит добавить подтверждение в UI без переписывания политики. |

### 4.2. Порты

| Порт | Минимальный контракт | Сейчас | Адаптер и когда |
|---|---|---|---|
| `LLM` | `complete(messages, tools, params) -> LLMResponse`; `LLMResponse` содержит `text`, `tool_calls`, `usage`, `model`, `finish_reason` | `deepseek_client.chat_completion_messages` уже почти порт, но импортируется напрямую | `platform/llm/deepseek.py`; fake для тестов; retry/backoff здесь |
| `ToolGateway` | `specs() -> list[ToolSpec]`; `execute(name, args, ctx) -> ToolResult` | `merge_tool_schemas` + `execute_named_tool` | `tools/gateway.py`; локальные + MCP; policy/confirmation внутри |
| `MemoryStore` | `read(scope, layer)`, `write(record)`, `clear(layer, scope)` | JSON-функции `memory.py` | `context/memory/json_store.py`; позже SQLite/Postgres без смены API |
| `SessionRepository` | `append(event)`, `load(session_id)`, `list()`, `search(q)`, `latest_summary()` | `session_store.py` | `conversation/jsonl_repository.py`; один writer, lock per session |
| `Retriever` | `search(query, filters, k) -> list[Passage]` | Нет | `knowledge/adapters/pgvector.py`; сейчас `NoopRetriever` |
| `Embedder` | `embed(texts) -> list[list[float]]` | Нет | HTTP-адаптер; провайдер — решение |
| `Indexer` | `upsert(documents)`, `delete(ids)`, `ensure_schema()` | Нет | `knowledge/adapters/pgvector.py`; CLI `rag_ingest` |
| `Reranker` | `rerank(query, passages, k) -> list[Passage]` | Нет | Опционально; не включать без eval |
| `ConfirmationPort` | `permit(action, description, args) -> bool` | `CallGate` + консоль | `ConsoleConfirmation` сейчас; `ApiConfirmation` позже |
| `EventSink` | `emit(event, payload)` | `on_progress` в `run_agent` | `agent/events.py`; SSE/лог/метрики — адаптеры |

### 4.3. RAG-контур

1. **Корпус и ID.** `Document(id, source_type, source_uri, title, version, updated_at, hash)`.
   Источники: Confluence (`atlassian_wiki`), Jira, EPUB/локальный текст, JSONL-сессии,
   договоры. Для Confluence нужен `source_uri` (сейчас `confluence_pages`
   `app/tools/atlassian_wiki.py:156-177` отдаёт `id`, `title`, `path`, но не URL;
   поля собирает `app/atlassian_query.py:168-183`).
2. **Ingestion.** Отдельный CLI/периодическая задача: fetch → normalize → hash →
   chunk → embed → upsert. Идемпотентность по `document.hash`; удаление старых чанков
   при изменении. Не ходить в MCP ради batch-инжеста: это адаптеры `integrations`.
3. **Chunking.** По заголовкам/абзацам, 600–900 токенов, overlap 10–15%, сохранять
   `section_path`, не рвать код/таблицы, хранить `char_start/char_end` для цитат.
4. **Embeddings.** Батчи, кэш по `sha256(text)`, retry, таймаут; вектор — в
   `knowledge.chunk.embedding`. Размерность зависит от провайдера; это решение
   пользователя, а не константа в коде.
5. **Индекс.** PostgreSQL + `pgvector` (https://github.com/pgvector/pgvector):
   `knowledge.document`, `knowledge.chunk` (`embedding vector(N)`, `tsv tsvector`),
   HNSW по косинусу, GIN по `tsv`. Если `pgvector` нельзя — fallback: FTS + внешний
   vector store; порт `Retriever` это скрывает.
6. **Hybrid search.** Векторный top-k + FTS top-k, слияние RRF (k=60), фильтры по
   `source_type`, `space`, `date`. RRF не требует калибровки скоров и устойчив к
   разной шкале — стандартный приём гибридного поиска.
7. **Rerank.** Top-30 → rerank → top-5. Включать только после eval: если recall@5
   уже высокий, rerank даёт мало.
8. **Citations.** `Passage` содержит `source_uri`, `title`, `section`, `score`,
   `chunk_id`; в prompt — требование ссылаться `[n]`; в ответе API — `citations`.
   Оценка: каждая цитата существует, цитата поддерживает утверждение, нет цитат
   «из головы».
9. **Context injection.** `KnowledgeContextSource` — ещё один `ContextSource` в
   `context/assembler.py`, с отдельным бюджетом (например, 25–35% окна) и явным
   приоритетом: system → profile → long/working → summary → retrieved → tape.
   RAG не должен вытеснять profile/working и не должен попадать в JSONL как
   «system» без метаданных.
10. **Evals.** 30–50 вопросов с ожидаемыми источниками: recall@5, MRR, citation
    accuracy, faithfulness. Reference-free метрики RAGAS полезны, но сначала —
    детерминированные проверки (https://arxiv.org/abs/2309.15217). RAG-пайплайн
    без eval не включать.

### 4.4. Почему стандартной библиотеки и текущих пакетов достаточно

- HTTP/схемы: FastAPI + Pydantic уже есть; LLM/embeddings — `httpx`.
- MCP: `mcp==2.3.0` уже есть; трогать протокол не нужно.
- БД: `psycopg[binary]` уже есть; `pgvector` — расширение PostgreSQL, а не Python-
  фреймворк; `psycopg` умеет `vector` как обычный тип.
- Оркестрация: `asyncio`, dataclasses, `contextlib`, `json`; цикл агента — это
  несколько десятков строк, а не повод для LangGraph.
- RAG-инжест: `pathlib`, `zipfile`, `html.parser` уже используются в EPUB; FTS —
  стандартный PostgreSQL.
- Чего не хватает: точного tokenizer (сейчас `message_tokens` — эвристика
  `len/2`, `day10.py:180-181,410-416`), retry/backoff, структурных логов/метрик, eval-
  harness, векторного индекса и reranker. Это точечные добавления, а не смена
  парадигмы. `torch`/`transformers` в `requirements.txt` относятся к экспериментам
  дня 4 и не импортируются в `app/`; для embeddings они не обязательны.

Фреймворки не запрещены навсегда, но их цена: скрытые промпты, свой слой tool
calling, версионная несовместимость и потеря текущих тестов. Anthropic рекомендует
прямые API и простые паттерны, пока сложность не доказана
(https://www.anthropic.com/research/building-effective-agents).

## 5. План миграции

Принцип: сначала заморозить поведение тестами, затем переносить код по швам,
каждый этап — отдельный коммит с зелёными тестами и ручной проверкой. В этом ревью
тесты не менялись; этап 1 требует разрешения на тестовые изменения.

| Этап | Что делаем | Риск поведения | Что должно остаться зелёным | Ручная проверка | Оценка |
|---|---|---|---|---|---|
| 0. Baseline | Зафиксировать 91 тест, окружение (PG, npx, Node, Windows), снять golden `request-body`/`tool_trace`/отчёт | Нет | Все 91 | `/health`, `/api/meta`, `/agent` с калькулятором, `/agent/stream`, MCP long flow, отчёт за 28–29 мая, договор, память | S |
| 1. Characterization + live/unit | Добавить тесты на `memory/profile/contract/session/agent` и API; маркеры `live`, `skip` без PG/npx; не менять существующие проверки | Нет (только тесты) | 91 + новые | Прогнать unit без сети; live — отдельно; сверить, что skip не скрывает реальный провал | M |
| 2. Чистые извлечения | `pricing`, `cron`, `report render/validate`, `mcp names/policy/errors`, `session stats` — в новые модули, старые — фасады | Низкий | Все 91 | Отчёт: те же `bytes`/`checksum`; массив tools и следы совпадают; cron-слоты те же | S |
| 3. Порты и Settings | `LLMPort`, `ToolGateway`, `MemoryStore`, `SessionRepository`, `Settings`, `WorkspacePaths`; адаптеры делегируют старому коду; `run_agent` signature не меняется | Средний | Все 91 | MCP long flow, `y/n` и `auto-y`, note, timeout/unknown tool, SSE, `ask_agent` | M |
| 4. Хранилища | Один atomic writer, lock per session, seq, `clear_tape` через repository; JSONL/JSON-форматы не меняются | Средний | Все 91 + новые repository-тесты | Два параллельных `/agent` в одну сессию; kill процесса посреди записи; перезагрузка памяти/профиля | M |
| 5. API-роутеры | Разделить `main.py` на `api/routes/*`, схемы, errors; пути/поля не меняются | Средний | Все 91 + API characterization | 12 fetch из UI, SSE, sessions/search, profiles, memory clear, static | M |
| 6. Pipeline агента | `run_agent` → `agent/loop.py` + stages; порядок `invariant → profile → contract → роль → контекст → LLM → tools`; флаг `AGENT_PIPELINE=legacy|stages` на один релиз | Высокий | Все 91 + stage-тесты | Инвариант-блок, конфликт профиля, все этапы договора, handoff, max_iterations, repeated_tool, пустой ответ | L |
| 7. RAG-каркас | `knowledge/ports.py`, `NoopRetriever`, `KnowledgeContextSource`, CLI инжеста, pgvector-схема, hybrid+RRF, citations, eval-набор; по умолчанию выключено | Низкий (off), высокий при включении | Все 91 + unit/eval RAG | Инжест 20 страниц Confluence, вопрос с цитатами, сравнение с/без RAG, recall@5 | L |

Что можно делать без изменения поведения: этапы 0, 1 (только тесты), 2, 3 (при
делегировании адаптеров), 5 (при точных путях/полях), 7 (при выключенном флаге).
Где поведение может дрогнуть: этап 4 (порядок seq, блокировки, атомарность),
этап 6 (порядок гейтов, ранние ответы, persist при ошибке tool), включённый RAG
(бюджет контекста и приоритет источников).

Тесты, которые обязаны остаться зелёными:

- все 91 в текущем виде на этапах 0–3;
- `tests/test_day16_mcp.py` — сборка/префиксы/допуск/live (live — отдельный прогон);
- `tests/test_day17_transactions.py` — 9 инструментов, gate, lifespan, консоль;
- `tests/test_day18_scheduler.py` — cron, SQLite, слоты, отчёты;
- `tests/test_day19_pipeline.py` — пайплайн, остановки, файл, checksum, следы;
- `tests/test_day20_orchestration.py` — note, ошибки, lifecycle, подтверждение;
- после этапа 1 — новые characterization/API/RAG-тесты.

Живые MCP-тесты зависят от процессов и сети: `npx`/Node, `mcp_server_git`,
PostgreSQL с CSV на 6 362 620 строк. Их нельзя держать в быстром unit-прогоне:
маркер `live`, явный `skip` при отсутствии окружения, отдельный job. Это не
ослабление: live-проверка остаётся, но перестаёт быть обязательной для каждого
коммита.

## 6. Риски и «не входит»

| Риск | Где ломается | Последствие | Мера |
|---|---|---|---|
| Семантика MCP | `mcp_hub.py:230-245,401-480,939-1004` | Неверный допуск/подтверждение/префикс → опасный вызов или `unknown_tool` | Не менять `READ_NAMES`/`BLOCK_NAMES`/`GIT_SERIES`/формат конверта; golden-тесты до переноса |
| Подтверждение | `CallGate`, `CONIN$`, `DAY20_CONFIRM` | Потеря `y/n`, серии git, auto-y; видео и сценарии | `ConfirmationPort` с console-адаптером; не переносить в UI в первой волне |
| Память | `memory.py`, `data/memory/*.json` | Потеря фактов, смена роли/ключа, «пустая» доска | Репозиторий читает старый формат; миграция с бэкапом; тесты на ключи/роли |
| Сессии | `session_store.py`, JSONL | Потеря seq/порядка, битые summary, пропавшие tool-цепочки | Один writer, lock, атомарный append; не менять типы событий |
| Договор | `contract_flow.py:27-46,552-655` | Скачок этапа, потеря answers/document | Таблица переходов как данные; characterization всех переходов |
| Планировщик | `scheduler.py`, SQLite | Двойной сбор/пропуск, неверный отчёт | Не менять cron/слоты; отдельный тест на `missed`; не трогать расписание |
| Отчёт | `transactions_server.py:391-434` | Другие `bytes`/`checksum`, потеря файла | Сохранить рендер/атомарную запись; golden-файл |
| UI/API | `main.py`, `index.html` | 12 fetch-контрактов ломаются молча | API characterization; не менять пути/поля в первой волне |
| Видео | `video/build_demo.py` | Кадры/озвучка/имя папки | Не менять `app.main:app`, стартовые следы, `data/video` |
| Датасет | `transactions_server.py:20-21` | Тесты не воспроизводимы на другой машине | `WorkspacePaths`/fixture-порт; `skip` live без CSV/PG |
| Промпты | `agent.py:33-64`, `day10.py:39-65`, `context_compress.py:22-57` | Смена поведения без теста | Prompt registry + golden-сравнение `request-body`; не менять тексты при переносе |
| Безопасность | API без auth, недоверенные MCP-описания | Prompt injection, утечка данных | Trust-флаг сервера, санитизация, auth — после первой волны |

**Не входит в первую волну:** новые фреймворки (LangChain/LlamaIndex/LangGraph),
переписывание MCP-серверов, замена FastAPI, перенос подтверждения в UI, миграция
JSON→SQL, auth/мультипользовательский режим, production-RAG, изменение расписания
дня 18, удаление тестов и «оптимизация» формата отчёта. Также не трогаем
`data/video/`, `ChatExport_*`, `.env`, пакеты и `.venv`.

Решения, требующие пользователя:

1. Подтвердить целевую форму (модульный монолит + порты + pipeline) и запрет новых
   фреймворков в первой волне.
2. Разрешить на этапе миграции менять тесты: маркеры `live/unit`, characterization-
   тесты, `skip` без PostgreSQL/npx. В этом ревью тесты не менялись.
3. Для RAG: первый корпус (Confluence/Jira/EPUB/сессии), провайдер embeddings и
   можно ли включить `pgvector` в текущий PostgreSQL. Без этого RAG остаётся
   каркасом с `NoopRetriever`.

## 7. Итог для решения

С чего начать в понедельник, по возрастанию риска:

1. **S. Заморозить baseline.** Прогнать 91 тест, записать окружение (PG, npx,
   Node, Windows), снять golden `request-body`/`tool_trace`/отчёт за 28–29 мая и
   один диалог с памятью/профилем. Без этого любой рефакторинг — на ощупь.
2. **M. Добавить characterization-тесты.** `memory`, `profile`, `contract_flow`,
   `session_store`, `run_agent`, 22 HTTP-маршрута; разделить `live` и `unit`.
   Это единственный этап, где меняются тесты, и он должен идти до переноса кода.
3. **S. Вынести чистые модули.** `pricing`, `cron`, `report render/validate`,
   `mcp names/policy/errors` — в новые пакеты, старые модули — фасады. Поведение
   не меняется, тесты те же, отчёт совпадает по `bytes`/`checksum`.
4. **M. Ввести порты и Settings.** `LLMPort`, `ToolGateway`, `MemoryStore`,
   `SessionRepository`, `Settings.from_env()`, `WorkspacePaths`. `run_agent`
   сохраняет сигнатуру; адаптеры делегируют старому коду. Это открывает RAG и
   убирает глобальный env.
5. **M. Разделить API.** `main.py` → `api/routes/*`, схемы, errors; пути и поля
   не меняются. UI получает те же контракты, но появляется слой, который можно
   тестировать без запуска всего приложения.
6. **L. Разобрать агентский цикл на стадии.** `bootstrap → guards → routing →
   context → LLM → tools → persist → finish`, с флагом legacy/stages на один
   релиз. Это самый рискованный этап: порядок гейтов и ранние ответы — поведение,
   а не структура.
7. **L. RAG-каркас.** `knowledge/ports.py`, `NoopRetriever`, `KnowledgeContextSource`,
   pgvector-схема, hybrid+RRF, citations, eval-набор. Сначала выключено; включать
   только после recall@5/citation accuracy на 30–50 вопросах.

Главная рекомендация в одном абзаце: не переписывать проект и не тащить
фреймворк, а собрать модульный монолит с bounded contexts, вынести внешние швы в
порты (`LLM`, `ToolGateway`, `MemoryStore`, `SessionStore`, `Retriever`,
`Embedder`, `Indexer`) и превратить `run_agent` в явный pipeline. Это сохраняет
FastAPI, MCP-хаб, JSONL/JSON-форматы, подтверждения и 91 тест, даёт безопасные
точки для RAG и evals и не превращает 11 тыс. строк в распределённую систему.

## Источники

- Anthropic. Building effective agents. https://www.anthropic.com/research/building-effective-agents
- Model Context Protocol. Specification 2025-06-18. https://modelcontextprotocol.io/specification/2025-06-18
- OWASP. LLM Top 10. https://genai.owasp.org/llm-top-10/
- Martin Fowler. Strangler Fig. https://martinfowler.com/bliki/StranglerFigApplication.html
- Lewis et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks. https://arxiv.org/abs/2005.11401
- Es et al. Ragas: Automated Evaluation of Retrieval Augmented Generation. https://arxiv.org/abs/2309.15217
- pgvector. Open-source vector similarity search for Postgres. https://github.com/pgvector/pgvector
- DeepSeek API. Pricing. https://api-docs.deepseek.com/quick_start/pricing/
