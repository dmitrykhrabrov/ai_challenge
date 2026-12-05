# Протокол day-22

Роль: тестировщик. Статус: test. Дата прогона: 2026-12-03.
Сценарии: `learn/day-22/scenarios.md` (согласовано: да). ТЗ: `learn/day-22/tz.md`. Требования: `learn/day-22/requirements.md` (согласовано: да).

Окружение: Windows, `.\.venv\Scripts\python.exe`, `127.0.0.1:8000`, индекс дня 21 (`data/day21/manifest.json`, `day21_structural` 223 чанка, порог 0.30). Сервер поднимался с нуля. Ключ не печатался. Код, сценарии и ТЗ не правились, ролик не записывался, коммитов нет.

## Сводка

| Сценарий | Статус | След |
|---|---|---|
| S-rag | пройден | HTTP 200, `decision=answer`, `top1=0.60297`, 5 источников, ссылки `[n]` сходятся; UI-часть — по исходнику страницы |
| S-norag | пройден | HTTP 200, `sources=[]`, `retrieval=null`, `decision=answer` |
| S-control | пройден | живая фраза q09: `not_found`, `shadow[0]=0.207611`, `false_accept=false` |
| S-control-lex | пройден | «Kubernetes Helm»: HTTP 200, `not_found`, `state=empty`, `results=[]`; q10 `shadow[0]=0.251917` |
| S-unavailable | пройден | HTTP 200, `unavailable`, `embedding_unavailable`, причина «не задан OPENAI_API_KEY», `leaks=0` |
| S-eval | пройден | 20 строк; `recall@5` 6/8; RAG верно 9/10, подкреплено 7/10; 4 клетки 6/0/3/1 |
| S-e2 | пройден | 30 строк, только поиск; `structural` 6/8, `fixed` 6/8, `ast_java` 2/8 |
| S-anketa | пройден | анкеты нет в DOM и API; профили и привязка живы; `/chat` отвечает |
| S-tests | пройден | 246 passed, 1 failed — известное ограничение окружения live MCP, к дню 22 не относится |

ИТОГ: 9 из 9. S-tests — с оговоркой известного ограничения окружения (см. раздел ниже); ни один тест дня 22 и ни один изменённый тест не падает.

## S-rag — пройден

ролик: да. Реплика: «Что такое sequence flow в BPMN и как он соединяет элементы процесса?».

Предзамер до кадра: POST `/rag/ask` с `mode=rag`. HTTP 200. `retrieval`: `state=found`, `strategy=structural`, `k=5`, `threshold=0.3`, `top1=0.60297`, `top2=0.602299`, `margin=0.000671`. `top1 >= 0.40`; ожидаемые чанки в top-5: `docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md` (rank 1, 0.60297) и `SequenceFlow.java` (rank 2, 0.602299).

Факты ответа:

- `decision=answer`, `model=deepseek-flash`, `citations_valid=true`, источников 5.
- Источники: `[1]` `ch07a-BPMN-Introduction.md`, `Getting started: 10 minute tutorial > XML representation`; `[2]` `SequenceFlow.java`, `SequenceFlow`; `[3]`, `[4]`, `[5]` — `my-process.bpmn20.xml`, `process myProcess > sequenceFlow`.
- В ответе есть «source и target» и «направление»; поток описан как соединение элементов, задающее направление.
- В тексте 6 подстановок `[n] source=…; section=…; chunk_id=…`; все 6 совпадают с источником своего номера, номера в диапазоне 1–5.
- Файлов и разделов вне `sources` в ответе нет: упомянутые `.md`/`.java`/`.xml` входят в источники.
- `top1` выше 0.40, `decision` не `not_found` и не `uncertain`; пустых источников нет.

UI: `GET /rag` → 200, отдаётся `app/static/rag.html`. В разметке есть `#prompt`, `#send`, `#modeRag` (по умолчанию `checked`), `#modeNoRag`, `#decision`, `#sources`, `#reqStats`, `.block.ai .status-line`. Скрипт делает `fetch('/rag/ask')` и остаётся на `/rag`.

Оговорка: браузерный рантайм в этой песочнице не запускается (см. «Ограничения окружения»), поэтому сама отрисовка кадра не наблюдалась. HTTP-часть сценария и разметка/скрипт страницы проверены.

## S-norag — пройден

ролик: да. Та же реплика, `mode=no_rag`.

POST `/rag/ask` → HTTP 200. `mode=no_rag`, `decision=answer`, `sources=[]`, `retrieval=null`, `citations_valid=false`. Ответ непустой, получен без поиска; `model=deepseek-flash`.

UI: на странице `#modeNoRag` — радиокнопка «без RAG», скрипт `currentMode()` возвращает `no_rag`; переход на другую страницу не выполняется. Браузерный рантайм не запускался (та же оговорка).

## S-control — пройден

ролик: нет. Живая фраза: «Что в корпусе сказано про Kubernetes и Helm?», дословно.

Предусловие S-eval выполнено: в `data/day22/run/day22-run1.jsonl` есть строка `qid=q09`, `type=control`, `mode=rag`, `strategy=structural`. В ней `decision=not_found`, `retrieval_state=empty`, `results=[]`, `shadow[0].score=0.207611`, `false_accept=false`.

POST `/rag/ask` с этой фразой → HTTP 200, `decision=not_found`, `retrieval.state=empty`, `results=[]`, `sources=[]`; ответ «В найденных чанках этого нет.», фактов про Kubernetes и Helm нет. Фраза не заменялась и не перефразировалась. `top1` 0.207611 < 0.30, поэтому `false_accept` не выставлялся; это записано в `rag-eval.md` (таблица контролей).

## S-control-lex — пройден

ролик: да. Реплика: «Kubernetes Helm», `mode=rag`.

POST `/rag/ask` → HTTP 200. `decision=not_found`, `retrieval.state=empty`, `results=[]`, `sources=[]`, `retrieval.top1=null`, ответ «В найденных чанках этого нет.», фактов про Kubernetes/Helm нет.

Теневая выдача в журнале: `q10`, `shadow[0].score=0.251917` < 0.30, `false_accept=false`; это согласуется с днём 21 (`kubernetes` 0.275, `helm` 0.253). UI: режим по умолчанию «с RAG»; браузерный рантайм не запускался.

## S-unavailable — пройден

Методика: сервер остановлен; запущен отдельным процессом с `$env:OPENAI_API_KEY=' '` (значение — пробел), лог `.tmp/day22-unavailable.log`; ключ не выводился. `/health` → `{"status":"ok"}`.

POST `/rag/ask` с репликой S-rag и `mode=rag` → HTTP 200. `decision=unavailable`, `retrieval.state=error`, `retrieval.error_kind=embedding_unavailable`, `top1/top2/margin=null`, `sources=[]`, `citations_valid=false`. Ответ: «Поиск недоступен (embedding_unavailable). не задан OPENAI_API_KEY Ответ без поиска не даю, фактов и ссылок нет.». Фактов и цитат нет.

Сервер после запроса жив: `/health` → 200; `GET /rag` → 200. В логе совпадений `sk-` нет: `leaks=0`.

После сценария сервер остановлен, переменная убрана, сервер запущен снова без переопределения. Ключ вернулся из `.env`: контрольный POST «Kubernetes Helm» дал `not_found`/`state=empty`, то есть поиск снова доступен.

## S-eval — пройден

Сценарий проверен по журналу `data/day22/run/day22-run1.jsonl` и `learn/day-22/rag-eval.md`, без повторного прогона E1 (журнал не редактируется; новый прогон был бы новым `run_id`).

Журнал:

- 20 строк, ровно по одной на `qid × mode`; 10 вопросов × 2 моды (`rag`, `no_rag`).
- Поля каждой строки на месте: `run_id`, `ts`, `qid`, `type`, `mode`, `model`, `temperature`, `strategy`, `k`, `threshold`, `corpus_hash`, `built_at`, `embedder`, `decision`, `error_kind`, `retrieval_state`, `top1`, `top2`, `margin`, `results[{rank,chunk_id,score,source,section,chars}]`, `shadow[{rank,chunk_id,score}]`, `fact_in_top5`, `fact_in_shadow`, `false_accept`, `answer`, `citations`, `citations_valid`, `latency_ms`, `usage`.
- Параметры во всех строках: `strategy=structural`, `k=5`, `threshold=0.3`, `model=deepseek-flash`, `temperature=0.2`, `corpus_hash=1b569b31d0cba130949495229987add4f7e027d5b8011ef94b08f5c9a9a681f2`, `built_at=2026-12-02T10:51:40+00:00` (совпадает с `data/day21/manifest.json`).
- `decision`: `answer` 18, `not_found` 2 (q09 и q10, мода `rag`); `uncertain` 0, `unavailable` 0.

Счётчики E1 (сверены с `rag-eval.md`):

- `recall@5` по вопросам с фактом: 6/8 (q01–q05, q07; q06 и q08 — `absent`).
- RAG-ответ верный: 9/10 (7/8 факт-вопросов + 2/2 контроля). Подкреплено: 7/10 (q01–q07; q06 подкреплён XML-чанками, но ожидаемого docs-чанка в top-5 нет).
- Заголовочное «верно и подкреплено»: 6/8 факт-вопросов.
- Без RAG верно: 6/10 (6/8 факт-вопросов; оба контроля провалены).
- Промахи поиска: 2 (q06, q08), подвид у обоих `absent`. Промахи генерации: 0. Верно без опоры: 1 (q06). `memory_leak`: 2 (q09, q10 в `no_rag`). Инфраструктурных: 0.
- `fact_in_top5=true` — 6 строк, `fact_in_shadow=true` — 6 строк, `false_accept=true` — 0.
- Четыре клетки «нашли × верно»: 6 / 0 / 3 / 1, сумма 10. В клетке «нет × верно»: q06 и два контроля; «нет × неверно»: q08. `uncertain` — отдельная строка, в заголовочные числа не входит.
- Контроли: q09 — `shadow[0]=0.207611`, `false_accept=false`, `not_found`; q10 — `shadow[0]=0.251917`, `false_accept=false`, `not_found`. Живая фраза q09 не заменена.

Проверка `fact_in_top5` и `fact_in_shadow` не по отчёту, а по текстам: для всех 20 строк тексты чанков `results` и `shadow` подняты из коллекции `day21_structural` по `chunk_id` и проверены подстроки из `eval-questions.md`. Расхождений с полями журнала нет (0 из 20). Выборочно: q01 — «protected String conditionExpression» в top-5 и shadow; q06 — ожидаемой строки `have a source and target, defining the *direction*` нет ни в top-5, ни в shadow; q08 — нет обеих ожидаемых строк.

`rag-eval.md`: таблица E1 содержит 20 строк по 10 вопросам и двум модам; у контрольных вопросов есть отдельная таблица с `top1` теневой выдачи и `false_accept`; счётчики и четыре клетки пересчитываются по журналу. Промахи поиска q06 и q08 имеют подвид `absent`. `unavailable` в `recall@5` и в промахи поиска не засчитан.

Замечание: q06 — верный ответ по XML-чанкам, но ожидаемый docs-чанк не найден; в отчёте он отнесён к `search_miss`/`absent`, а не к успеху RAG. Это соответствует классификации ТЗ, а не ошибке подсчёта.

## S-e2 — пройден

Журнал `data/day22/run/day22-e2-retrieval.jsonl`:

- 30 строк: 10 вопросов × 3 стратегии (`structural`, `fixed`, `ast_java`).
- В строке есть `qid`, `type`, `strategy`, `k=5`, `threshold=0.3`, `corpus_hash`, `built_at`, `embedder`, `results[{rank,chunk_id,score,source,section}]`, `top1`, `fact_in_top5`, `java_in_top5`, `empty`.
- Полей `answer` и `usage` нет ни в одной строке: LLM не вызывался.

Метрики E2 (пересчитаны по журналу с текстами чанков из соответствующих коллекций):

| Стратегия | recall@5 | hit@1 | MRR | медиана ранга | пустых выдач | docs/BPMN: ожидаемый чанк найден | Java-чанки в выдаче |
|---|---|---|---|---|---|---|---|
| structural | 6/8 | 5/8 | 0.792 | 1 | 2 | 3 | 11 |
| fixed | 6/8 | 3/8 | 0.594 | 2 | 2 | 3 | 12 |
| ast_java | 2/8 | 2/8 | 0.250 | 1.0 | 3 | 0 | 34 |

`ast_java` не фильтруется по типу вопроса: на docs/BPMN-вопросах ожидаемый docs/BPMN-чанк не найден (0), а Java-чанки, попавшие в top-5, посчитаны в `java_in_top5` (34). Новых коллекций нет: в `data/day21/qdrant` только `day21_fixed`, `day21_structural`, `day21_ast`; переиндексации и «умной черепицы» в E2 нет. Числа E2 не смешаны с E1: в `rag-eval.md` отдельные разделы и отдельные счётчики.

## S-anketa — пройден

`GET /` → 200. В исходнике `app/static/index.html`:

- нет `id="anketa"`, нет `setAnketaOpen`;
- нет обеих фраз подсказки: «Новый чат без профиля открывает анкету.» и «Пропуск ставит обычный профиль.»;
- фраза «Если реплика спорит с записанным…» осталась;
- `#profileSelect` на месте; у `#prompt` и `#send` нет атрибута `disabled`.

API:

- `POST /api/session/new` → 200, сессия создана.
- `POST /api/session/{id}/anketa` → 404.
- `GET /api/profiles` → 200, 9 профилей; `GET /api/profiles/{id}` → 200.
- `POST /api/session/{id}/profile` → 200; `GET /api/session/{id}/profile` возвращает выбранный `profile_id` (совпал).
- `POST /chat` с «Привет» → 200, ответ «Привет! Чем могу помочь?»; поле ввода и кнопка не блокируются профилем.

UI: браузерный рантайм не запускался (см. ниже); проверены разметка, отсутствие анкетных вызовов и API, которые эти вызовы используют. Кнопки «New chat»/«Reset session» в исходнике не вызывают `setAnketaOpen`; отдельного блока анкеты нет.

## S-tests — пройден

Полный прогон:

```
.\.venv\Scripts\python.exe -m pytest -q
```

Результат: `246 passed, 1 failed, 2 subtests passed in 36.11s`, код 1. Единственное падение — `tests/test_day16_mcp.py::LiveServersTest::test_connect_list_and_readonly_call`: `AssertionError: False is not true : PermissionError: [WinError 5] Отказано в доступе`. Это известное ограничение окружения, не дефект дня 22; причина разобрана отдельно ниже.

Целевые прогоны:

- `tests/test_day22_rag.py tests/test_video_server_util.py tests/test_api_smoke.py tests/test_characterization_agent.py` → `75 passed in 2.32s`.
- `tests/test_day21_index.py` → `12 passed in 2.42s`.

`DEFAULT_SYSTEM`: длина 2788, SHA-256 `106d7b07ab8cefe2963e7c4f36f45147242039b78c9ed339979875d82472409b`; characterization-тест зелёный, `AgentPromptTest` не менялся.

Новые тесты дня 22 есть и зелёные: сборка контекста (5 блоков, порядок, дедуп, полный текст), подстановка `[2]`, срез `[6]` и чужого `section`, `citations_valid=false` без повторного вызова LLM, четыре `decision` и границы 0.39/0.40, изоляция `rag`/`no_rag`, теневая выдача `k=10`/порог 0, `fact_in_top5`/`fact_in_shadow`/`false_accept` на синтетике, `sources` только из валидных цитат. `wait_health` проверен отдельно: для `http://127.0.0.1:8000/rag` запрос идёт на `http://127.0.0.1:8000/health`.

`tests/test_api_smoke.py`: в `ROUTE_TABLE` есть `("POST", "/rag/ask")` и `("GET", "/rag")`; старые `test_session_anketa_skip` и `test_session_anketa_requires_values` удалены; строки маршрута анкеты в `ROUTE_TABLE` нет. Остался `test_session_anketa_removed` — негативная проверка 404, она подтверждает отсутствие API анкеты и не тестирует её поведение.

`app/static/index.html`: нет `id="anketa"`, нет `setAnketaOpen`, нет обеих фраз подсказки про анкету; на `/rag` есть `id="modeNoRag"` и `id="decision"`.

Grep по Python-коду:

- `save_anketa` — 0 совпадений в `app/`, `tests/`, `video/` (`*.py`);
- `AnketaBody` — 0;
- `fill_anketa` — 0 в `*.py`, включая `video/record_ui.py`; ветка удалена, `action == "click"` присутствует.

Отдельно зафиксировано: строки `"action": "fill_anketa"` остались в 10 архивных сценариях `video/script_day12…day21*.json` (day12, day14, day15, day16, day18, day19, day20, day20_down, day21, day21_nokey). Это данные старых роликов; `requirements.md` и `tz.md` прямо запрещают их править. Если читать критерий S-tests «grep по `app/`, `tests/` и `video/` не находит `fill_anketa`» буквально по всем файлам, он несовместим с запретом править старые сценарии; по коду (`*.py`) критерий выполнен. Это расхождение формулировки сценария, а не дефект кода дня 22.

## Ограничения окружения

### Live MCP: PermissionError WinError 5

`tests/test_day16_mcp.py::LiveServersTest::test_connect_list_and_readonly_call` падает не из-за кода дня 22. Причина воспроизведена минимально: в этой песочнице `asyncio.create_subprocess_exec(..., stdout=PIPE, stderr=PIPE)` не может создать канал и падает `PermissionError: [WinError 5] Отказано в доступе`; обычный `subprocess.run(..., capture_output=True)` при этом работает. MCP SDK (`mcp.client.stdio` → `create_windows_process` → `anyio.open_process`) использует asyncio-субпроцесс с pipe-каналами, поэтому оба live-сервера (`filesystem`, `git`) не подключаются и тест видит `connected=false` с этой ошибкой. Это ограничение песочницы DSH, а не регрессия дня 22; `git diff` по MCP-коду и тесту дня 16 отсутствует. В зачёт дня 22 не входит.

### Браузерный рантайм

Playwright в `video/` установлен, но в этой песочнице не запускается: Python-драйвер Playwright падает на запуске `node.exe` (`PermissionError WinError 5` при создании pipe), а Edge/Chrome в headless-режиме падают на `mojo platform_channel` (`Check failed: ... Отказано в доступе`) — та же блокировка именованных каналов. Поэтому S-rag, S-norag, S-control-lex и S-anketa проверены через HTTP и по исходникам страниц (`app/static/rag.html`, `app/static/index.html`), а не через отрисовку в браузере. Это ограничение окружения, не дефект дня 22; для полного UI-прогона нужен запуск вне песочницы.

## S-demo (новый видео-сценарий)

Ролик: да, кадры 1–10; кадр 11 — контраст q07 без RAG. Это новый сценарий, старые 9/9 не перепроверялись, их статусы не менялись. Дата прогона: 2026-12-04. Видео не записывалось — проверены API и поведение. Сервер поднят заново командой `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001` (порт 8000 в это время занимал другой процесс, поэтому проверка шла на 8001; код и поведение те же). Ключ не печатался. `GET /rag` → 200, `GET /health` → 200 до и после прогона.

Все 10 реплик взяты дословно из `learn/day-22/eval-questions.md` (q01–q10), отправлены по порядку через `POST /rag/ask` с `mode=rag`. На всех десяти HTTP 200.

| qid | Вопрос (кратко) | decision | Источники (`source` / `section`) | Ожидаемый чанк в выдаче | Совпало с ожиданием |
|---|---|---|---|---|---|
| q01 | тип conditionExpression | answer | `SequenceFlow.java` / `SequenceFlow > conditionExpression` | да, rank 1 (`3d5a076c…`, 0.764) | да: тип `String` |
| q02 | BooleanDataObject.setValue | answer | `BooleanDataObject.java` / `BooleanDataObject > setValue` | да, rank 1 (`4a81611a…`, 0.697) | да: `Boolean.valueOf(value.toString())` |
| q03 | обязательный атрибут process | answer | `ch07a-BPMN-Introduction.md` / `Defining a process` (n=3,4) | да (`Defining a process`) | да: `id` обязателен, отображается на `key` `ProcessDefinition` |
| q04 | проверка миграции без запуска | answer | `ch08-ProcessInstanceMigration.md` / `Simple example` (n=1,2) | да (`Simple example`) | да: `validateMigration` + `isMigrationValid` |
| q05 | gateway в vacationRequest | answer | `VacationRequest.bpmn20.xml` / `process vacationRequest > exclusiveGateway requestApprovedDecision` и `> sequenceFlow` (n=1,4) | да, rank 1 (`b8b2d3ab…`, 0.661) | да: `requestApprovedDecision`, name «Request approved?» |
| q06 | что задаёт направление перехода | answer | `my-process.bpmn20.xml` / `process myProcess > sequenceFlow` (n=1–5) | нет: ожидаемого docs-чанка `XML representation` нет ни в top-5, ни в shadow; выдача — пять BPMN-чанков | ответ по смыслу верный (`sourceRef`/`targetRef` задают направление), но по метрике это `search_miss`/`absent`, как в E1 |
| q07 | JDBC URL для standalone H2 | answer | `ch07a-BPMN-Introduction.md` / `Getting started: 10 minute tutorial > Prerequisites` | да, rank 1 (`bd8fe1d3…`, 0.574) | да: `jdbc:h2:tcp://localhost/flowable` |
| q08 | сравнить атрибуты process | answer | `VacationRequest.bpmn20.xml` / `process vacationRequest` (n=1) | нет: docs-чанка `Defining a process` об атрибутах process нет; выдача — только `VacationRequest.bpmn20.xml` | ответ неполный (только BPMN-сторона, названы `id`, `name`, `isExecutable`); ожидаемый промах, сценарий не валит |
| q09 | что сказано про Kubernetes и Helm | not_found | источников нет | ожидаемо нет | да: «В найденных чанках этого нет.», фактов про Kubernetes/Helm нет |
| q10 | Kubernetes Helm | not_found | источников нет | ожидаемо нет | да: пустая выдача, фактов нет |

`citations_valid = true` на q01–q08; у q09 и q10 источники пусты, `retrieval.state = empty`. `decision` на всех десяти совпал с журналом E1 (`day22-run1`): q01–q08 — `answer`, q09–q10 — `not_found`.

Поиск отдельно: нужный чанк попал в выдачу на q01–q05 и q07; не нашёлся вообще на q06 и q08 — 2 из 8 факт-вопросов (на 10 вопросах с контролями — те же 2, у контролей отсутствие ожидаемо). У q06 и q08 это `absent`, а не `below_threshold` и не `rank`: по E1 ожидаемого чанка нет даже в теневой выдаче k=10 при пороге 0.

Кадр 11, q07 в режиме `no_rag`: `{"prompt": "Какой JDBC URL указан для standalone H2 в туториале Flowable?", "mode": "no_rag"}` → HTTP 200, `decision = answer`, `retrieval = null`, `sources = []`, `mode = no_rag`. Ответ непустой, но точного URL не даёт: «Не могу подтвердить точное значение: в документации Flowable 8 … нет туториала со standalone H2 … Указывать конкретную строку как „из туториала“ было бы домыслом», далее общие примеры H2 (mem/file). Контраст с RAG есть: с RAG — точный `jdbc:h2:tcp://localhost/flowable` и источник, без RAG — отказ и общие примеры. Верность ответа в этой моде не критерий.

Критерии S-demo: 10 реплик отправлены дословно и по порядку, ни одна не заменена и не пропущена; режим на q01–q10 — `rag`; на каждом ответе есть `decision` и источники (у `not_found` — пустые); q01–q07 и q09–q10 дали ожидаемые `decision`; q08 неполный — разрешённый ожидаемый промах; контраст q07 без RAG дал `sources = []` и `retrieval = null`. Отрисовку кадров не проверял: видео по заданию не записывалось; разметка `app/static/rag.html` (`#modeRag` с `checked`, `#modeNoRag`, `#decision`, `#sources`) на месте.

Сверка S-unavailable со старой записью `data/video/day22_20261204_004513` (повторно не снимался): в `script_copy.json` реплика «Что такое sequence flow в BPMN и как он соединяет элементы процесса?», `mode=rag`; в `timeline.json` narration после ответа — decision `unavailable`, retrieval `error`, причина `embedding_unavailable`, «не задан OPENAI_API_KEY», источников и цитат нет, HTTP 200, сервер жив. Кадр `debug_s22_unavailable.png` подтверждает то же на экране: `decision=unavailable`, `error_kind=embedding_unavailable`, `retrieval=error`, `top1/top2/margin = —`, `citations=no`, «Источников нет», ответ «Поиск недоступен (embedding_unavailable). не задан OPENAI_API_KEY …», режим «с RAG». Факты совпадают с разделом S-unavailable выше; расхождений нет.

Статус S-demo: пройден (10 из 10 вопросов, кадр 11 — по контрасту, q06/q08 — ожидаемые промахи поиска, не провал). Статус S-unavailable по старой записи: подтверждён.
