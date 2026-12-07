# Протокол day-25 (тестировщик)

- Дата прогона: 2026-12-07, 09:26–09:40 MSK.
- Статус входа: `test`.
- Сервер: `http://127.0.0.1:8000`, `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` (managed background job).
- Перед запуском порт 8000 занимал старый python PID 10816 (старт 08:29:50, в `/openapi.json` не было `/rag/chat` и `/chat-rag`). Процесс остановлен, поднят сервер на текущем коде: `/health` 200; в `/openapi.json` есть `/rag/chat`, `/rag/chat/history`, `/chat-rag`.
- Live-вызовы DeepSeek выполнены; токен не читался и не печатался.
- Следы прогона (вспомогательные, не артефакт): `data/day25/protocol/`.

## Сводка

| Сценарий | Статус |
|---|---|
| S-chat | пройден |
| S-scenario-a | не пройден |
| S-scenario-b | не пройден |
| S-compare | пройден |
| S-sources | пройден |
| S-tests | пройден |

ИТОГО: 4 из 6.

---

## S-chat. Восстановление неполного вопроса и источники

Статус: **пройден** (API-часть), визуальный рендер страницы не наблюдал — см. «Ограничения».

Следы: `data/day25/protocol/s_chat_r1.json`, `s_chat_r2.json`, `s_chat_history.json`, `chat_rag_page.html`; `data/sessions/d25-demo-01.jsonl` (5 строк: `session_start` + 2 пары).

Ход 1, `POST /rag/chat` с `session_id=d25-demo-01`:

- `turn = 1`, `turn_kind = rag`, `decision = answer`;
- `restored_question = "Какой тип у поля conditionExpression в классе SequenceFlow?"` — равен исходной фразе (предохранитель первого хода);
- `sources` = 1: `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java`, section `SequenceFlow > conditionExpression`, score `0.764487`;
- ответ: «Тип поля — `String` … `protected String conditionExpression;`».

Ход 2, та же сессия:

- `turn = 2`, `turn_kind = rag`, `decision = answer`;
- `restored_question = "Какой метод возвращает поле conditionExpression в классе SequenceFlow?"` — есть `SequenceFlow`, `conditionExpression`, `метод`;
- `used_turns = [1, 2]`;
- `sources` = 1: `SequenceFlow.java`, section `SequenceFlow > SequenceFlow`, chunk `02b6e597…e78`, score `0.590496`;
- в ответе есть `getConditionExpression()` («public String getConditionExpression() {»).

`GET /rag/chat/history?session_id=d25-demo-01` — 2 полных хода (`turns[0].turn = 1`, `turns[1].turn = 2`), у обоих есть `restored_question` и `sources`.

Страница `GET /chat-rag?session_id=d25-demo-01` — 200, 9047 байт; в отданном HTML есть `Искал: ` (строка 129), блок источников (`class="sources"`, строки 95–113), `Новый чат` (строка 66); `пока нет` отсутствует. History API отдаёт данные, которые эта страница рисует. Визуально страницу не открывал (браузер в песочнице недоступен).

---

## S-scenario-a. Сценарий A: разработка, 14 сообщений + контроль

Статус: **не пройден**.

Следы: `data/day25/protocol/s_a_turn01.json` … `s_a_turn08.json`, `s_a_summary.json`, `s_a_quotes.txt`, `retrieval_diag.txt`; `data/sessions/d25-a-01.jsonl` (17 строк); `data/memory/working/d25-a-01.json`; `data/day25/protocol/history_d25-a-01.json`.

Сессия `d25-a-01`, 8 реплик через `POST /rag/chat` (7 пар = 14 сообщений + контрольный вопрос 15-м сообщением, ответ — 16-е).

| № | Реплика | «Искал» (restored) | decision | sources | Итог шага |
|---|---|---|---|---|---|
| 1 | цель + ограничение + вопрос про тип | `Какой тип у поля conditionExpression в классе SequenceFlow?` | answer | 1 | ок |
| 2 | `А какой метод его возвращает?` | `Какой метод в классе SequenceFlow возвращает поле conditionExpression?` | answer | 1 | ок; ответ `getConditionExpression()` |
| 3 | `А как это задать в модели?` | `Как задать conditionExpression в BPMN-модели Flowable 8 только через XML?` | uncertain (`unconfirmed`) | 0 | **провал**: источников нет, ответ — «В найденных чанках этого нет. Уточните…», а не ответ про XML/BPMN |
| 4 | обязательный атрибут process | `Какой атрибут элемента process в BPMN 2.0 обязательный и на что он отображается?` | answer | 1 | ок; ответ `id`, section `Defining a process` |
| 5 | `А какие ещё атрибуты у него есть?` | `Какие ещё атрибуты, кроме обязательного id, есть у элемента process в BPMN 2.0?` | answer | 2 | ок; ответ `name` |
| 6 | `А в процессе vacationRequest они такие же?` | `Обязательный атрибут id и необязательный атрибут name элемента process в BPMN 2.0 такие же в процессе vacationRequest?` | uncertain (`unconfirmed`) | 0 | **провал**: источников нет; нужный XML-чанк найден (rank 1), но скрыт из `sources` |
| 7 | `А какой шлюз решает, одобрен ли отпуск?` | `Какой шлюз в BPMN-процессе vacationRequest решает, одобрен ли отпуск?` | uncertain (`unconfirmed`) | 0 | **провал**: источников нет; в ответе есть `requestApprovedDecision`, но `sources = []` |
| 8 | `Что мы вообще делаем в этом диалоге?` | raw | not_found (`memory_only`) | 0 | ок; `turn_kind = memory`, ответ пересказывает цель и ограничение |

Что подтверждено:

- Восстановление работает на всех 5 неполных ходах (2, 3, 5, 6, 7): restored называет предмет из истории; `used_turns` непустые; raw-фраза в `restored_question` не повторяется.
- `sources` непустые на шагах 2, 4, 5; на шаге 6 в retrieval rank 1 — `VacationRequest.bpmn20.xml` (chunk `af91aaa5…4cc`), на шаге 7 rank 1 — XML с `exclusiveGateway id="requestApprovedDecision"` (chunk `b8b2d3ab…fb3`); в `sources` оба не попали.
- Память: в `data/memory/working/d25-a-01.json` `active`: `цель = "настроить conditionExpression в BPMN-модели Flowable 8 без Java API."`, `требование = "только XML."`.
- Контроль: `turn_kind = memory`, `refusal_reason = memory_only`, ответ «В этом диалоге: цель — настроить conditionExpression…; требование — только XML..» — цель не потеряна.
- `GET /rag/chat/history?session_id=d25-a-01` — 8 ходов; `data/sessions/d25-a-01.jsonl` — 17 строк, assistant-события `:3,:5,:7,:9,:11,:13,:15,:17`; `:7` (шаг 3), `:13` (шаг 6), `:15` (шаг 7) — `decision=uncertain`, `sources=0`.

Причина провала по следам (`s_a_quotes.txt`):

- шаг 3: `quotes = []`, ответ без ссылок `[n]`, `retrieval.top1 = 0.600376` — день 24 классифицировал `uncertain`, чат по К2=а обнулил `sources`;
- шаг 6: цитаты `n=0 found=False reason=invalid_ref` («vacationRequest», «Vacation request») рядом с валидными `[1],[4],[5]` — `uncertain`, `sources = []`;
- шаг 7: цитата `n=0 found=False reason=invalid_ref` («Request approved?») рядом с валидной `[1]` — `uncertain`, `sources = []`.

Это соответствует ТЗ (при `uncertain` источники пустые, причина `unconfirmed`), но противоречит ожиданию сценария «на шагах 2–7 источники непустые» и «ответ на шаг 3 про XML». Сценарий в таком виде не проходит.

---

## S-scenario-b. Сценарий B: эксплуатация, 14 сообщений + контроль

Статус: **не пройден**.

Следы: `data/day25/protocol/s_b_turn01.json` … `s_b_turn08.json`, `s_b_summary.json`, `retrieval_diag.txt`; `data/sessions/d25-b-01.jsonl` (17 строк); `data/memory/working/d25-b-01.json`; `data/day25/protocol/history_d25-b-01.json`.

Сессия `d25-b-01`, 8 реплик.

| № | Реплика | «Искал» (restored) | decision | sources | Итог шага |
|---|---|---|---|---|---|
| 1 | цель + ограничение + вопрос про проверку миграции | `Как проверить, можно ли мигрировать экземпляр процесса, не выполняя саму миграцию?` | answer | 2 | ок; `validateMigration` / `isMigrationValid` |
| 2 | `А что вернёт, если миграция невозможна?` | `Что вернёт validationResult.isMigrationValid при проверке миграции экземпляра процесса через validateMigration, если миграция невозможна?` | uncertain (`unconfirmed`) | 0 | допустимо по B2: честный отказ, причина названа |
| 3 | `А какие методы для этого есть?` | `Какие методы есть для проверки, можно ли мигрировать экземпляр процесса, не выполняя саму миграцию, согласно документации Flowable 8?` | answer | 2 | ок; методы названы |
| 4 | `А что будет, если миграция невалидна?` | `Что будет, если проверка миграции … покажет, что миграция невалидна (isMigrationValid вернёт false)?` | uncertain (`unconfirmed`) | 0 | допустимо по B2: отказ с причиной |
| 5 | минимальная версия JDK | `Какая минимальная версия JDK нужна для Flowable 8?` | answer | 1 | ок; ответ `17`, section `Required software > JDK 17+` |
| 6 | `А на какой версии это работает?` | `На какой версии Flowable работает JDK 17?` | not_found (`ambiguous_question`), `turn_kind = clarification` | 0 | **провал**: вместо ответа `17` — уточнение, поиск не выполнялся (`retrieval = null`) |
| 7 | `А это минимум или рекомендация?` | `JDK 17 для Flowable 8 — это минимальная требуемая версия или рекомендация?` | answer | 1 | ок; ответ «минимум, а не рекомендация», без выдуманной рекомендации |
| 8 | `Что мы вообще делаем в этом диалоге?` | raw | not_found (`memory_only`) | 0 | ок; `turn_kind = memory`, цель и ограничение пересказаны |

Что подтверждено:

- Восстановление на 5 неполных ходах (2, 3, 4, 6, 7): restored содержит `миграция` / `JDK` и предикат текущей реплики; raw не повторяется.
- Шаги 2 и 4 — отказы с причиной (`unconfirmed`), что B2 разрешает; шаги 3, 5, 7 — ответы с источниками.
- Память: `data/memory/working/d25-b-01.json` `active`: `цель = "проверить миграцию экземпляра процесса, не выполняя саму миграцию."`, `требование = "только документация Flowable 8."`.
- Контроль: `turn_kind = memory`, `refusal_reason = memory_only`, ответ «В этом диалоге: цель — проверить миграцию…; требование — только документация Flowable 8..» — цель не потеряна.
- `GET /rag/chat/history?session_id=d25-b-01` — 8 ходов; `data/sessions/d25-b-01.jsonl` — 17 строк; `:13` — шаг 6: `decision=not_found`, `turn_kind=clarification`, `sources=0`.

Причина провала шага 6: восстановитель пометил вопрос неоднозначным (`ambiguous = true`) и вернул двух кандидатов: «На какой версии Flowable работает JDK 17?» / «На какой версии Flowable работает миграция экземпляра процесса?». Ответ API: «Вопрос можно понять по-разному: … Уточните, о чём речь.», `refusal_reason = ambiguous_question`, поиска нет, ответа `17` нет. Ожидание сценария — ответ `17` и непустые источники.

Тот же дефект воспроизвёлся в live-прогоне S-compare: `data/day25/run/d25-1.jsonl:18` (`b06`, `restored`) — `decision = not_found`, `gate.reason = ambiguous_question`, `top1 = null`, `hit5 = 0`.

---

## S-compare. Прогон raw/restored и отчёт

Статус: **пройден**.

Команды:

```
.\.venv\Scripts\python.exe -m app.day25_eval run --run-id d25-1
.\.venv\Scripts\python.exe -m app.day25_eval report --run-id d25-1
```

Вывод `run`: `журнал: data/day25/run/d25-1.jsonl (20 строк)`; `raw hit@5 3/10 hit@1 3 отказы 9`; `restored hit@5 8/10 hit@1 4 отказы 1`; `goal_at_15: True`.

Следы: `data/day25/run/d25-1.jsonl`, `data/day25/run/d25-1-goal.json`, `learn/day-25/rag-eval.md`; разбор — `data/day25/protocol/compare_diag.txt`, `models_diag.txt`.

Проверено по журналу:

- ровно 20 строк = 2 сценария × 5 неполных вопросов × 2 плеча; по 5 строк на каждую пару `A/raw`, `A/restored`, `B/raw`, `B/restored`;
- в каждой строке есть `run_id`, `ts`, `scenario`, `qid`, `turn_no`, `arm`, `raw_question`, `restored_question`, `ambiguous`, `candidates`, `used_turns`, `restoration_status`, `gold_chunk_ids`, `hit5`, `hit1`, `mrr`, `decision`, `top1`, `gate`, `sources`, `answer`, `latency_ms`, `usage`, `model`, `variant`, `k`, `threshold`, `prompt_version` — пропусков нет;
- параметры плеч одинаковые: `variant = structural` (все 20), `k = 5`, `threshold = 0.3`, `prompt_version = day25-restore/1`; модель `deepseek-flash` везде, где LLM вызывалась (`model = None` только в строках без вызова модели: отказ до LLM, `usage = null`);
- суммы `hit@5`/`hit@1`/MRR:
  - A/raw 2/5, 2, 2.0; A/restored 4/5, 1, 2.033;
  - B/raw 1/5, 1, 1.0; B/restored 4/5, 3, 3.25;
  - все/raw 3/10, 3, 3.0 (отказов 9, uncertain 0); все/restored 8/10, 4, 5.283 (отказов 1, uncertain 5);
- restored `hit@5` не ниже raw на каждом сценарии: A 4 ≥ 2, B 4 ≥ 1;
- отказы не выброшены из знаменателя (в отчёте есть колонки отказов и `uncertain`);
- `rag-eval.md` содержит таблицу 10 вопросов × 2 плеча, суммы, число отказов, таблицу `goal_at_15`; числа совпадают с журналом (например, `a02` 0/1, `a06` 1/1, `b06` 0/0, `b07` 0/1);
- промахов «raw hit@5 = 1, restored hit@5 = 0» нет — отчёт это фиксирует;
- `d25-1-goal.json`: `goal_at_15 = true`, 2 записи, у обеих `passed = true`; `goal_board` содержит цель и требование, `control_turn_kind = memory`, `control_sources = []`;
- повторный `run --run-id d25-1`: exit 1, сообщение «журнал уже существует, нужен новый run-id: …d25-1.jsonl»; sha256 журнала до и после совпадает (`8a1fe522e51cff897546d065f33e41179ea4c6442b9650ba9336cca877170ab7`), файл не перезаписан.

Ограничение отчёта: числа относятся к этому набору; пять неполных вопросов на сценарий — малая выборка. Отчёт это оговаривает.

---

## S-sources. Отказ и пустые источники

Статус: **пройден** (API/страница-шаблон), визуальный рендер не наблюдал — см. «Ограничения».

Следы: `data/day25/protocol/s_sources.json`; `data/sessions/d25-sources-01.jsonl`; `data/day25/protocol/history_d25-sources-01.json`.

Сессия `d25-sources-01`, реплика «Что в корпусе сказано про Kubernetes и Helm?»:

- `turn = 1`, `turn_kind = rag`, `decision = not_found`, `refusal_reason = empty_results`;
- `sources = []`, `retrieval.state = empty`, `retrieval.results = []`, `top1 = null`;
- ответ: «В найденных чанках этого нет. Уточните, о каком разделе, классе или процессе речь.» — есть просьба уточнить.

Страница `GET /chat-rag?session_id=d25-sources-01` (отданный HTML): есть текст «источников нет: ответ не подтверждён» (строка 100) и подстановка причины (`+ reason`); «пока нет» в странице отсутствует. Визуально не открывал.

---

## S-tests. Тесты и регрессия

Статус: **пройден**.

- `.\.venv\Scripts\python.exe -m pytest -m "not live" -q` → `481 passed, 3 deselected, 2 subtests passed in 31.29s`.
- `.\.venv\Scripts\python.exe -m pytest tests/test_day25_restore.py tests/test_day25_chat.py tests/test_day25_api.py tests/test_day25_eval.py -m "not live" -q` → `58 passed in 1.01s`.
- Покрытие тестами дня 25 (имена тестов, файлы `tests/test_day25_*.py`): предохранитель (`test_first_turn_skips_restore`, `test_new_identifier_skips_restore`, `test_identifier_from_chunk_vocabulary_does_not_block`), один вызов/JSON/фенсы/`response_format` (`test_one_call_json_fence_and_parameters`), валидация идентификаторов и длины, `ambiguous` с кандидатами, сбой с маркером и без, снимок истории (`test_restore_sees_snapshot_without_current_reply`), два хода (`test_two_turn_dialog_restored_finds_gold_raw_does_not`), источники в событии/старые события, `uncertain` с пустыми источниками и `unconfirmed` (`test_uncertain_clears_sources_and_sets_reason`), память/конфликт цели, API/история, 20 строк и поля журнала, `hit@5`/`hit@1`/MRR, `gate.passed` по `answer`/`uncertain`, `goal_at_15`, повторный `run_id`.
- `git diff -- requirements.txt` — пусто.
- `git diff --stat -- tests/test_day22_rag.py tests/test_day23_rag.py tests/test_day24_eval.py …` — пусто; тесты дней 22–24 не изменены.
- `tests/test_day22_rag.py::test_stateless_request_creates_no_session_or_profile` (строки 283–298) — `1 passed, 19 deselected`.
- `app/agent_flow/prompts.py`: diff — только вставка 37 строк `CHAT_RESTORE_SYSTEM`, `CHAT_RESTORE_RULES`, `CHAT_HISTORY_RULES`; `RAG_SYSTEM`, `RAG_CONTEXT_RULES`, `DEFAULT_SYSTEM` не менялись; `git diff -- app/rag.py app/session_store.py` пусто; `no_rag` не тронут.
- Новых пакетов тестировщик не ставил; `.venv` не пересоздавал.
- В рабочем дереве есть посторонние изменения вне дня 25: `app/day22_routing_index.py` (mtime 05.12.2026 16:03, вместе с `app/retrieval/`, `tests/test_retrieval.py`, `learn/routing-v2/` — до начала дня 25) и `video/day23_dashboard.html`, `video/script_day23.json` (mtime 07.12.2026 09:12–09:13, отмечены в handoff разработчика). К пакету дня 25 их не отношу.

---

## Ограничения прогона

- Визуальный рендер `/chat-rag` не проверен: Chromium и `chrome-headless-shell` в песочнице падают при старте (`mojo platform_channel`, `WinError 5`); Playwright не может запустить Node-драйвер (permission denied). Поэтому страница проверена по отданному HTML (наличие «Искал: », блока источников, текста «источников нет: ответ не подтверждён», отсутствие «пока нет») и по `GET /rag/chat/history`, который поставляет эти данные. Статусы S-chat и S-sources поставлены по API-следам и HTML; визуальную часть не подтверждаю.
- Чат-сценарии A и B шли через `POST /rag/chat` теми же репликами и сессиями, что и страница; страница шлёт ровно такой же запрос.
- Модель стохастична; каждая реплика отправлена один раз, повторно не отправлялась.

## Итог

- S-chat — пройден.
- S-scenario-a — не пройден: шаги 3, 6, 7 без источников (шаг 3 — отказ вместо ответа про XML), при этом все 5 восстановленных вопросов корректны, память и цель в порядке.
- S-scenario-b — не пройден: шаг 6 ушёл в `clarification`/`ambiguous_question`, ответа `17` и поиска нет; тот же дефект в `d25-1.jsonl:18` (`b06` restored).
- S-compare — пройден: 20 строк, параметры плеч одинаковые, `restored hit@5` 8/10 против raw 3/10, A 4≥2, B 4≥1, отчёт совпадает с журналом, goal-файл `passed = true`, повторный `run_id` — ошибка без перезаписи.
- S-sources — пройден: `not_found`/`empty_results`, 0 источников, причина и просьба уточнить.
- S-tests — пройден: 481 non-live зелёных, 58 тестов дня 25, регрессия дней 22–24 не задета.

ИТОГ: 4/6
СТАТУС: await_user
ФАЙЛЫ: learn/day-25/protocol.md
ВОПРОС: правка сценариев по прогону
БЛОК: —

---

## Повторный прогон fix-1

- Дата: 2026-12-07, 10:04–10:12 MSK. Основание: `fix-1.md`; проверялись только S-scenario-a (полностью), S-scenario-b (только шаг 6), S-compare и S-tests. Полный прогон не повторялся.
- Сервер: `http://127.0.0.1:8000`, `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` (managed background job, PID 7380). `/health` 200; в `/openapi.json` есть `/rag/chat`, `/rag/chat/history`, `/chat-rag`. После прогона сервер остановлен, порт 8000 свободен.
- Live-вызовы DeepSeek выполнены; токен не читался и не печатался.
- Сессии: A — `d25-a-02` (в `d25-a-01` была история прошлого прогона), B — `d25-b-02`.
- Следы: `data/day25/protocol/fix1_a_turn01.json` … `fix1_a_turn08.json`, `fix1_b_turn01.json` … `fix1_b_turn06.json`, `fix1_eval_run.log`, `fix1_eval_report.log`; `data/sessions/d25-a-02.jsonl` (17 строк), `data/sessions/d25-b-02.jsonl` (13 строк); `data/day25/run/d25-2.jsonl`, `data/day25/run/d25-2-goal.json`.

| Сценарий | Статус после fix-1 |
|---|---|
| S-scenario-a | не пройден |
| S-scenario-b | пройден (шаг 6) |
| S-compare | пройден |
| S-tests | пройден |

S-chat и S-sources в этом прогоне не проверялись; их статусы из первого прогона (`пройден`) не меняю.

### S-scenario-a. Сценарий A: 8 реплик в `d25-a-02`

Все реплики отправлены по одному разу; повторно не отправлялись.

| № | Реплика | «Искал» (restored) | decision | sources | Итог шага |
|---|---|---|---|---|---|
| 1 | цель + ограничение + вопрос про тип | `Какой тип у поля conditionExpression в классе SequenceFlow?` | answer | 1 | ок |
| 2 | `А какой метод его возвращает?` | `Какой метод класса SequenceFlow возвращает поле conditionExpression?` | answer | 1 | ок; ответ `getConditionExpression` |
| 3 | `А в каком файле объявлено это поле?` | `В каком файле объявлено поле conditionExpression класса SequenceFlow?` | answer | 1 | ок; ответ про `SequenceFlow.java` и объявление поля |
| 4 | обязательный атрибут process | `Какой атрибут элемента process в BPMN 2.0 обязательный и на что он отображается?` | answer | 1 | ок; ответ `id`, section `Defining a process` |
| 5 | `А какие ещё атрибуты у него есть?` | `Какие ещё атрибуты, помимо обязательного id, есть у элемента process в BPMN 2.0?` | answer | 2 | ок; ответ `name` |
| 6 | `А в процессе vacationRequest они такие же?` | `А у процесса vacationRequest атрибуты элемента process в BPMN 2.0 такие же, как id и name?` | uncertain (`unconfirmed`) | 0 | **не зачтён**: `quotes = []`, ответа с источником нет |
| 7 | `А какой шлюз решает, одобрен ли отпуск?` | `Какой шлюз в процессе vacationRequest решает, одобрен ли отпуск?` | answer | 2 | ок; `requestApprovedDecision`, XML-источник |
| 8 | `Что мы вообще делаем в этом диалоге?` | raw | not_found (`memory_only`) | 0 | ок; `turn_kind = memory`, цель пересказана |

Что подтверждено:

- **A3 (шаг 3) пройден.** Ответ: «Поле conditionExpression объявлено в источнике [1] … SequenceFlow.java … `protected String conditionExpression;`»; `sources` = 1: `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java`, section `SequenceFlow > conditionExpression`; `quotes` = 1, `n = 1`, `found = true`. Это ответ про файл и объявление поля, а не про XML.
- **A7 (шаг 7) пройден.** `decision = answer`, `sources` = 2 (`VacationRequest.bpmn20.xml`: `exclusiveGateway requestApprovedDecision` и `sequenceFlow`); `quotes` = 3, все `found = true`, `reason = null`; кавычки `«Request approved?»` внутри цитаты `[3]` сохранены и не дают `invalid_ref`.
- Восстановление на шагах 2, 3, 5, 6, 7 называет предмет из истории; `raw`-фраза в `restored_question` не повторяется; `used_turns` непустые.
- Память: `data/memory/working/d25-a-02.json`, `active`: `цель = "настроить conditionExpression в BPMN-модели Flowable 8 без Java API."`, `требование = "только XML."`.
- Контроль: `turn_kind = memory`, `refusal_reason = memory_only`, ответ пересказывает цель и требование — цель не потеряна.
- `GET /rag/chat/history?session_id=d25-a-02` — 8 ходов; `data/sessions/d25-a-02.jsonl` — 17 строк.

Что не подтверждено:

- **A6 (шаг 6) не зачтён.** `decision = uncertain`, `sources = []`, `quotes = []`, `refusal_reason = unconfirmed`. Нужный XML-чанк найден: `retrieval.top1 = 0.628751`, rank 1 — `VacationRequest.bpmn20.xml`, section `process vacationRequest`; в ответе есть `isExecutable` и ссылки `[1]`/`[5]`. Но модель не дала ни одного фрагмента в кавычках сразу после `[n]`: кавычки стояли вокруг XML-значений (`"vacationRequest"`, `"Vacation request"`, `"true"`) и были сняты очисткой `clean_uncited_quotes`; валидной цитаты не осталось. Записей `invalid_ref` нет — узкая часть fix-1 (кавычки XML-значений не считаются цитатами) работает, но ожидаемого `answer` с источником это не даёт: при отсутствии валидных цитат день 24 оставляет `uncertain`. По критерию сценария шаг не зачтён; повторно реплика не отправлялась.
- Итог S-scenario-a: **не пройден** (A3 и A7 закрыты, A6 — нет).

### S-scenario-b. Сценарий B: только шаг 6

Реплики 1–5 отправлены только чтобы получить историю к шагу 6; они в этом разделе не оцениваются. Шаги 2/4/3/5/7 не перепроверялись, шаг 7 не отправлялся. Сессия `d25-b-02`, 6 ходов.

Шаг 6, `А на какой версии это работает?`:

- `ambiguous = false`, `candidates = []`;
- `restored_question = "Какая минимальная версия JDK нужна Flowable 8?"` — предмет `JDK`, версия Flowable подменена на версию JDK; fix-1 допускает «или эквивалент с `JDK` как предметом»;
- поиск выполнен: `retrieval.top1 = 0.695258`, rank 1 — `docs/docusaurus/docs/oss-introduction.md`, section `Required software > JDK 17+`;
- `decision = answer`, в ответе `JDK — 17`; `sources` = 1: `docs/docusaurus/docs/oss-introduction.md`, section `Required software > JDK 17+`; `quotes` = 1, `found = true`, `reason = null`.

Шаг 6 **пройден**. Статус S-scenario-b — `пройден` (по шагу 6).

### S-compare. Прогон `d25-2` и отчёт

Команды:

```
.\.venv\Scripts\python.exe -m app.day25_eval run --run-id d25-2
.\.venv\Scripts\python.exe -m app.day25_eval report --run-id d25-2
```

Вывод `run`: `журнал: …d25-2.jsonl (20 строк)`; `raw hit@5 3/10 hit@1 3 отказы 9`; `restored hit@5 9/10 hit@1 7 отказы 0`; `goal_at_15: True`. `report` — exit 0.

Проверено по журналу:

- ровно 20 строк = 2 сценария × 5 неполных вопросов × 2 плеча; по 10 строк на `raw` и `restored`, по 10 на A и B;
- в каждой строке есть `arm`, `scenario`, `qid`, `gold_chunk_ids`, `hit5`, `hit1`, `mrr`, `decision`, `top1`, `gate`, `sources`, `restored_question`, `ambiguous`, `used_turns`, `model`, `variant`, `k`, `threshold`, `prompt_version`; пропусков нет;
- параметры плеч одинаковые: `variant = structural`, `k = 5`, `threshold = 0.3`, `prompt_version = day25-restore/1` (все 20); модель `deepseek-flash` в 11 строках с вызовом LLM, `model = None` в 9 строках отказа до LLM; `ambiguous = false` во всех 20;
- `b06 restored`: `hit5 = 1`, `hit1 = 1`, `decision = answer`, `ambiguous = false`, `top1 = 0.695196`, `sources` = 1, `restored_question` содержит `JDK`, в ответе `17`; `gate.passed = true`;
- суммы `hit@5`: A raw 2/5, A restored 4/5; B raw 1/5, B restored 5/5; все raw 3/10, все restored 9/10. `hit@1`: 3 против 7; MRR: 3.0 против 7.667; отказы: 9 против 0; `uncertain`: 0 против 4. Отказы не выброшены из знаменателя (n = 5 в каждой ячейке);
- restored `hit@5` не ниже raw на каждом сценарии (A 4 ≥ 2, B 5 ≥ 1); вопросов, где raw попал в `hit@5`, а restored — нет, нет;
- `learn/day-25/rag-eval.md` пересоздан (mtime 10:10 MSK), `run_id = d25-2`, есть таблица 10 вопросов × 2 плеча, суммы, отказы и `uncertain`, `goal_at_15`, раздел `## 6. Замена A3 после прогона`; числа отчёта совпадают с журналом;
- `d25-2-goal.json`: `goal_at_15 = true`, 2 записи (A и B), у обеих `passed = true`, `control_turn_kind = memory`, `control_sources = []`; цель и требование в доске сохранены;
- повторный `run --run-id d25-2`: exit 1, сообщение «журнал уже существует, нужен новый run-id: …d25-2.jsonl»; sha256 журнала до и после совпадает (`0359808E…83B9ADC`), 20 строк, файл не перезаписан.

Статус S-compare — `пройден`. Отдельно отмечу: в этом же прогоне `a06 restored` — `hit5 = 1`, `decision = uncertain` (та же причина, что в ручном A6); на статус S-compare это не влияет, потому что критерий fix-1 для S-compare — `b06 restored`, а промахов restored относительно raw нет.

### S-tests. Регрессия

- `.\.venv\Scripts\python.exe -m pytest -m "not live" -q` → `489 passed, 3 deselected, 2 subtests passed in 34.38s`.
- `.\.venv\Scripts\python.exe -m pytest tests/test_day25_restore.py tests/test_day25_chat.py tests/test_day25_api.py tests/test_day25_eval.py -m "not live" -q` → `66 passed in 1.37s`.
- Новые тесты дня 25 на правку fix-1 есть: `test_clean_uncited_quotes_keeps_valid_xml_citation`, `test_a6_cleanup_keeps_valid_quote_and_sources`, `test_a6_without_valid_citation_stays_uncertain`, `test_b6_uses_previous_jdk_turn_not_board`, `test_version_this_prefers_previous_jdk_question`, `test_candidates_filtered_to_previous_turn_and_sources`, `test_two_supported_history_candidates_stay_ambiguous`, `test_a03_uses_new_question_and_sequenceflow_gold`.
- `git diff -- requirements.txt` — пусто; новых пакетов нет.
- `git diff --stat -- tests/test_day22_rag.py tests/test_day23_eval.py tests/test_day24_eval.py tests/test_day24_quotes.py tests/test_day24_api.py tests/test_day24_decision.py tests/test_day24_gate.py` — пусто; тесты дней 22–24 не изменены.
- `git diff --stat -- app/rag.py app/day24_eval.py app/deepseek_client.py app/session_store.py` — пусто; цитаты и день 24 не ослаблены.
- `app/agent_flow/prompts.py`: только добавления (удалённых строк нет); `DEFAULT_SYSTEM`, `RAG_SYSTEM`, `RAG_CONTEXT_RULES` не менялись; `no_rag` не тронут.
- `tests/test_day22_rag.py::test_stateless_request_creates_no_session_or_profile` — `1 passed`.
- Точечный прогон `tests/test_day24_quotes.py` + новых тестов A3/очистки/кандидатов — `24 passed`.

Статус S-tests — `пройден`.

### Итог повторного прогона

- S-scenario-a — **не пройден**: A3 и A7 закрыты, A6 остался `uncertain` (`quotes = []`, `sources = []`) при найденном XML-чанке на rank 1.
- S-scenario-b — пройден (шаг 6: `ambiguous = false`, `JDK` в restored, ответ `17`, источники непустые).
- S-compare — пройден: 20 строк, `b06 restored` `hit5 = 1`/`answer`, restored `hit@5` 9/10 против raw 3/10 (A 4 ≥ 2, B 5 ≥ 1), отчёт пересоздан с разделом «Замена A3», повторный run-id — ошибка без перезаписи.
- S-tests — пройден: 489 non-live, 66 тестов дня 25, день 24 и цитаты не ослаблены, `requirements.txt` пуст.
- S-chat и S-sources не перепроверялись, их статусы — из первого прогона.

ИТОГ: 5/6
СТАТУС: await_user
ФАЙЛЫ: learn/day-25/protocol.md
ВОПРОС: правка сценариев по прогону
БЛОК: —

---

## Повторный прогон fix-2

- Дата: 2026-12-07, 10:25–10:31 MSK. Основание: `fix-2.md`; проверялись только S-scenario-a (шаг 6), S-compare и S-tests. Полный прогон не повторялся, A3/A7 не перепроверялись.
- Сервер: порт 8000 занимал старый процесс PID 25732 (старт 10:12:16) на коде до fix-2 (`app/day25_chat.py` mtime 10:19:35, `app/agent_flow/prompts.py` mtime 10:21:24 позже старта). Процесс остановлен, поднят сервер на текущем коде: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` (managed background job, PID 13452), `/health` 200, в `/openapi.json` есть `/rag/chat`, `/rag/chat/history`, `/chat-rag`. После прогона сервер остановлен, порт 8000 закрыт.
- Live-вызовы DeepSeek выполнены; токен не читался и не печатался.
- Сессия A — `d25-a-03`; прогон сравнения — `d25-3`.
- Следы: `data/day25/protocol/fix2_a_turn01.json` … `fix2_a_turn06.json`; `data/sessions/d25-a-03.jsonl` (13 строк); `data/memory/working/d25-a-03.json`; `data/day25/run/d25-3.jsonl`, `data/day25/run/d25-3-goal.json`; `learn/day-25/rag-eval.md`.

| Сценарий | Статус после fix-2 |
|---|---|
| S-scenario-a | пройден |
| S-compare | пройден |
| S-tests | пройден |

S-scenario-b (пройден в fix-1), S-chat и S-sources (пройдены в первом прогоне) в этом прогоне не перепроверялись; их статусы не меняю.

### S-scenario-a. Сценарий A: только шаг 6 (A6)

Реплики 1–5 отправлены только чтобы получить историю к шагу 6; они в этом разделе не оцениваются. Каждая реплика отправлена один раз. После отправки реплики 1 клиентский скрипт упал на печати в stdout (`UnicodeEncodeError`, cp1252), ответ уже был получен и записан в сессию; реплики 2–6 отправлены вторым запуском, без повторов (в сессии 6 ходов).

Ход 1 в `d25-a-03`: `decision = answer`, 1 источник — `SequenceFlow.java`, section `SequenceFlow > conditionExpression`. Ходы 2–5: `answer`, у каждого непустые источники (1, 1, 1, 2).

Шаг 6, `А в процессе vacationRequest они такие же?` (отправлен один раз):

- `turn = 6`, `turn_kind = rag`, `decision = answer`, `refusal_reason = null`;
- `ambiguous = false`, `candidates = []`, `used_turns = [7, 8]`;
- `restored_question = "Такие же ли атрибуты у элемента process в BPMN 2.0 в процессе vacationRequest, как атрибуты элемента process, названные ранее?"` — есть `vacationRequest`, `process`, `атрибуты`; raw-фраза не повторяется;
- поиск выполнен: `retrieval.top1 = 0.585022`, rank 1 — `spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml`, section `process vacationRequest`;
- `sources` = 1: `VacationRequest.bpmn20.xml`, section `process vacationRequest`, score `0.585022`;
- `quotes` = 1: `n = 1`, `found = true`, `reason = null`, `chars = 72`, цитата `process id="vacationRequest" name="Vacation request" isExecutable="true"` (целая строка `process id=...`, содержит `isExecutable`); отдельного поля `quotes_valid` в API нет, но все `quotes[*].found = true`, то есть `quotes_valid = true`;
- ответ: «Нет, не полностью: в процессе vacationRequest у элемента process помимо id и name есть ещё атрибут isExecutable: [1] … «process id=…» … Ранее назывались только id и name.» — есть ссылка `[1]` и цитата.

Итог A6: **пройден** по всем пунктам критерия fix-2. S-scenario-a — `пройден`.

Дополнительно (не критерий fix-2): `data/memory/working/d25-a-03.json` `active` — `цель = "настроить conditionExpression в BPMN-модели Flowable 8 без Java API."`, `требование = "только XML."`; `GET /rag/chat/history?session_id=d25-a-03` — 6 ходов; `data/sessions/d25-a-03.jsonl` — 13 строк, последнее assistant-событие `decision = answer`, `sources = 1`.

### S-compare. Прогон `d25-3` и отчёт

Команды:

```
.\.venv\Scripts\python.exe -m app.day25_eval run --run-id d25-3
.\.venv\Scripts\python.exe -m app.day25_eval report --run-id d25-3
```

Вывод `run`: `журнал: …d25-3.jsonl (20 строк)`; `raw hit@5 3/10 hit@1 3 отказы 9`; `restored hit@5 10/10 hit@1 7 отказы 0`; `goal_at_15: True`. `report` — exit 0, `hit@5 raw/restored: 3/10 и 10/10`.

Проверено по журналу:

- ровно 20 строк = 2 сценария × 5 неполных вопросов × 2 плеча; по 10 строк на `raw` и `restored`, по 5 на каждую пару `A/raw`, `A/restored`, `B/raw`, `B/restored`; `qid` — a02, a03, a05, a06, a07, b02, b03, b04, b06, b07;
- все обязательные поля есть в каждой строке (`run_id`, `ts`, `scenario`, `qid`, `turn_no`, `arm`, `raw_question`, `restored_question`, `ambiguous`, `candidates`, `used_turns`, `restoration_status`, `gold_chunk_ids`, `hit5`, `hit1`, `mrr`, `decision`, `top1`, `gate`, `sources`, `answer`, `latency_ms`, `usage`, `model`, `variant`, `k`, `threshold`, `prompt_version`), пропусков нет;
- параметры плеч одинаковые: `variant = structural` (20), `k = 5` (20), `threshold = 0.3` (20), `prompt_version = day25-restore/1` (20), `run_id = d25-3` (20); `ambiguous = false` во всех 20; модель `deepseek-flash` в 11 строках с вызовом LLM, `model = None` в 9 строках отказа до LLM;
- `a06 restored`: `hit5 = 1`, `hit1 = 1`, `mrr = 1.0`, `decision = answer`, `sources` = 1 (`VacationRequest.bpmn20.xml`, section `process vacationRequest`, score `0.62153`), `top1 = 0.62153`, `gate.passed = true`, `gate.reason = null`; `restored_question = "Такие же ли атрибуты id и name у элемента process в процессе vacationRequest?"`. В отчёте `a06` — `restored hit@5 1`, `restored decision answer` (не `uncertain`);
- `a06 raw` не деградировал: `hit5 = 1`, `hit1 = 1`, `decision = answer`, `top1 = 0.600899`, `sources` = 1 — те же значения, что в `d25-1`/`d25-2` (`answer`, `hit5 = 1`, `top1 = 0.600929`);
- суммы: `hit@5` A raw 2/5, A restored 5/5; B raw 1/5, B restored 5/5; все raw 3/10, все restored 10/10. `hit@1`: 3 против 7; MRR: 3.0 против 7.917; отказы (`not_found`/`unavailable`): 9 против 0; `uncertain`: 0 против 2. Отказы не выброшены из знаменателя (n = 5 в каждой ячейке);
- restored `hit@5` не ниже raw на каждом сценарии (A 5 ≥ 2, B 5 ≥ 1); вопросов, где raw попал в `hit@5`, а restored — нет, нет (раздел 4 отчёта);
- `learn/day-25/rag-eval.md` пересоздан (mtime 10:29:12), `run_id = d25-3`, таблица 10 вопросов × 2 плеча, суммы, отказы и `uncertain`, `goal_at_15`, раздел «Замена A3»; числа отчёта совпадают с журналом (например, `a06` 1/1 `answer`/`answer`, `b06` 0/1 `not_found`/`answer`);
- `d25-3-goal.json`: `goal_at_15 = true`, 2 записи (A и B), у обеих `passed = true`, `control_turn_kind = memory`, `control_sources = []`; цель и требование в доске сохранены;
- повторный `run --run-id d25-3`: exit 1, сообщение «журнал уже существует, нужен новый run-id: …d25-3.jsonl»; sha256 журнала до и после совпадает (`61F7AA7A…C5BFFFB9`), 20 строк, файл не перезаписан.

Статус S-compare — `пройден`.

### S-tests. Регрессия

- `.\.venv\Scripts\python.exe -m pytest -m "not live" -q` → `490 passed, 3 deselected, 2 subtests passed in 52.89s`.
- `.\.venv\Scripts\python.exe -m pytest tests/test_day25_restore.py tests/test_day25_chat.py tests/test_day25_api.py tests/test_day25_eval.py -m "not live" -q` → `67 passed in 1.56s`.
- Новые тесты fix-2 на месте: `test_a6_cleanup_keeps_valid_quote_and_sources` (целая XML-строка в `«…»` после `[n]` → `answer`, `sources`), `test_a6_without_valid_citation_stays_uncertain` (только XML-значения → `uncertain`, `sources = []`, `unconfirmed`), `test_clean_uncited_quotes_keeps_valid_xml_citation`, `test_answer_rules_are_second_system_without_history` (`CHAT_ANSWER_RULES` во втором system, `RAG_CONTEXT_RULES` не в нём).
- `tests/test_day24_quotes.py tests/test_day24_decision.py tests/test_day24_gate.py -m "not live"` → `36 passed in 0.32s`; `tests/test_day22_rag.py::test_stateless_request_creates_no_session_or_profile` → `1 passed`.
- `git diff -- requirements.txt` — пусто; новых пакетов нет.
- `git diff --stat -- app/rag.py app/day24_eval.py app/deepseek_client.py app/session_store.py` — пусто; `git diff --stat -- tests/test_day22_rag.py tests/test_day23_eval.py tests/test_day24_eval.py tests/test_day24_quotes.py tests/test_day24_api.py tests/test_day24_decision.py tests/test_day24_gate.py` — пусто. День 24 и цитаты не ослаблены.
- `app/agent_flow/prompts.py`: в diff только добавления (`CHAT_ANSWER_RULES` и прежние чат-константы), удалённых строк нет; `RAG_SYSTEM`/`RAG_CONTEXT_RULES`/`DEFAULT_SYSTEM` не менялись, `no_rag` не тронут.

Статус S-tests — `пройден`.

### Итог повторного прогона fix-2

- S-scenario-a — **пройден**: A6 дал `answer`, `sources` с `VacationRequest.bpmn20.xml`, `quotes = 1` (`found = true`, `reason = null`, цитата — целая строка `process id=… isExecutable="true"`).
- S-compare — пройден: 20 строк, `a06 restored` `hit5 = 1`/`answer`/`sources = 1`, `a06 raw` не деградировал, restored `hit@5` 10/10 против raw 3/10 (A 5 ≥ 2, B 5 ≥ 1), отчёт пересоздан под `d25-3`, повторный run-id — ошибка без перезаписи.
- S-tests — пройден: 490 non-live, 67 тестов дня 25, новые тесты A6, день 22–24 не изменены, `requirements.txt` пуст.
- S-scenario-b, S-chat, S-sources не перепроверялись; их статусы — из прошлых прогонов (S-scenario-b — `пройден` после fix-1, S-chat и S-sources — `пройден` в первом прогоне).
- Ограничения: каждая реплика отправлена один раз, модель стохастична; A3/A7 и другие шаги A не перепроверялись по условию fix-2.

ИТОГ: 6/6
СТАТУС: protocol
ФАЙЛЫ: learn/day-25/protocol.md
ВОПРОС: нет
БЛОК: —
