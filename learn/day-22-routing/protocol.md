# Протокол day-22-routing

Дата: 2026-12-05. Роль: тестировщик. Статус на входе: test.
Согласовано: `scenarios.md` (`согласовано: да`), 7 сценариев, у всех `ролик: нет`.
Прогон с терминала и по файлам; чат-реплик нет, ролик не записывался.

## S-questions. Граничный набор зафиксирован до прогона

Статус: пройден.

- `learn/day-22-routing/eval-questions.md`: ровно 5 строк `b01`–`b05`; у каждой есть вопрос, тип, 1–3 ожидаемые строки, `source`, `section`.
- Типы: b01 docs, b02 docs, b03 java, b04 bpmn, b05 bpmn; ожидаемых строк 1, 2, 2, 2, 1.
- b01–b03 дословно совпадают с `learn/day-22/e4-smart.md` (проверено по строке `| b0N | вопрос |`).
- b04 — про элементы процесса `vacationRequest` после старта; b05 — про условие `sequenceFlow flow3`. В текстах вопросов слова `lane` нет (в комментарии b04 lane упомянут как обоснование замены — это не lane-вопрос).
- Все ожидаемые строки найдены в тексте корпуса: `repositoryService.createDeployment()`; `validateMigration`, `isMigrationValid`; `setSourceFlowElement`, `getTargetFlowElement`; `flow1`, `handleRequest`; `vacationApproved == 'Approve'`. Элементов `<lane ` в 4 BPMN-файлах корпуса — 0.
- Файл не правился после старта: mtime `2026-12-05 15:23:42`, журнал `route1.jsonl` — `15:36:43`.

## S-main-questions. Основной набор не изменён

Статус: пройден.

- `learn/day-22/eval-questions.md`: 10 вопросов q01–q10; `утверждено: да`; `run_id: day22-run1`.
- Состав: 2 Java (q01, q02), 2 docs (q03, q04), 1 BPMN (q05), 1 перефраз (q06), 1 иголка (q07), 1 сравнение (q08), 2 контроля (q09 `control`, q10 `control_lex`).
- `git diff -- learn/day-22/eval-questions.md` пуст; строк b01–b05 в файле нет.

## S-index. Сборка routed-индекса

Статус: пройден.

- Хэши `data/day21/manifest.json` и `data/day21/indexes/{fixed,structural,ast_java}.json` сняты до сборки и после: совпали (sha256, в т.ч. `manifest.json` `7a986959…`, `structural.json` `0c2bb209…`). `git status --short data/day21` пуст.
- `.\.venv\Scripts\python.exe -m app.day22_routing_index build` — код возврата 0.
  Вывод: `text: 121 чанков, 121 точек, коллекция day22r_text`; `code: 163 чанков, 163 точек, коллекция day22r_code`; `Порог: 0.30, k: 5`.
- `data/day22-routing/manifest.json`: `schema = day22-routing-index/1`, `built_at = 2026-12-05T12:46:07+00:00`, `corpus_hash = 1b569b31d0cb…`, `threshold = 0.3`, `k = 5`, `topology = two_index_merge`.
- Корпус: 32 файла, 75 959 символов, 6 docs / 22 java / 4 bpmn. `parse_errors = 0`, список файлов пуст.
- Маршруты: `docs → recursive → day22r_text`, `java → ast_java → day22r_code`, `bpmn → structural → day22r_text`.
- Коллекции: `day22r_text` — 121 чанк/121 точка, doc_types `[bpmn, docs]`; `day22r_code` — 163 чанка/163 точки, doc_types `[java]`. В Qdrant только `day22r_text` и `day22r_code`.
- Ветвление по JSON-индексам: в `text.json` нет `doc_type = java`; в `code.json` нет `docs`/`bpmn`; у bpmn-чанков только `strategy = structural`, `recursive` среди bpmn — 0; у docs — `recursive`; java — `ast_java`. Максимальный recursive-чанк 796 символов (≤ 800). Уникальных `chunk_id` 284 из 284.

## S-compare. Прогон сравнения

Статус: пройден.

- `data/day22-routing/run/route1.jsonl` — 30 строк: 15 вопросов × 2 стратегии (`routed`, `structural`).
- `Select-String` по `"answer"`, `"usage"`, `"citations"` — 0 совпадений; поля `decision` в строках нет. LLM не вызывался.
- Первая строка: `run_id = route1`, `qid = q01`, `set = main`, `type = java`, `strategy = routed`, `topology = two_index_merge`, `k = 5`, `threshold = 0.3`, `corpus_hash = 1b569b31d0cb…`, `built_at = 2026-12-05T12:29:36+00:00`.
- У всех routed-строк `per_index` = `{text, code}` с top-5 (после порога); у всех structural `per_index = null`; `results` не длиннее 5; `collection` заполнена у всех результатов (`text`/`code` для routed, `day21_structural` для structural); пустые выдачи только у q09/q10 (обе стратегии).
- Повторный запуск `.\.venv\Scripts\python.exe -m app.day22_routing_eval retrieval --run-id route1` — код 1, сообщение «журнал уже существует, нужен новый run-id», файл остался 30 строк.
- Замечание: `built_at` журнала (`12:29:36`) — значение манифеста на момент прогона, оно же в отчёте; после пересборки в S-index текущий `manifest.json` имеет `built_at 12:46:07`. Журнал по ТЗ не перезаписывается, поэтому расхождение с текущим манифестом — следствие обязательной пересборки, а не перезаписи; `corpus_hash` совпадает.

## S-report. Отчёт сравнения

Статус: пройден.

- `learn/day-22-routing/rag-eval.md` содержит разделы 1–6: параметры, таблица по вопросам, сводка по типам, `routed` vs `structural`, размер контекста, ограничения.
- В параметрах: `run_id = route1`, `built_at = 2026-12-05T12:29:36+00:00`, `corpus_hash = 1b569b31d0cb…`, эмбеддер `openai:text-embedding-3-small`, `k = 5`, порог `0.30`, чанки `day22r_text 121`, `day22r_code 163`, baseline `day21_structural 223`, 30 строк журнала.
- Таблица: 30 строк (20 q + 10 b). Сверка с журналом по всем 30 парам: `top1`, `fact_in_top5`, `fact_rank`, `split_fact`, `empty`, `false_accept` совпали, расхождений 0.
- Сводка по типам: java, docs, bpmn, paraphrase, needle, comparison, boundary, control × 2 стратегии; есть `recall@5`, `hit@1`, MRR, средний ранг, пустые, `false_accept`.
- 13 факт-вопросов + 2 контроля = 15; в разделе 4 есть отдельное сравнение routed vs structural и вывод; baseline structural присутствует; результатов дня 22 в отчёт не дописано.

## S-tests. Тесты и запрет новых пакетов

Статус: пройден.

- `.\.venv\Scripts\python.exe -m pytest tests/test_day22_routing.py tests/test_day22_rag.py -q` — 43 passed, код 0.
- `.\.venv\Scripts\python.exe -m pytest -q` — 269 passed, 1 failed: `tests/test_day16_mcp.py::LiveServersTest::test_connect_list_and_readonly_call` (`PermissionError: [WinError 5] Отказано в доступе`, живые MCP-серверы). Это известный средовый сбой вне day22-routing: он же зафиксирован в `handoff.md` до задачи, код маршрутизации и дня 22 к нему не относится. Целевые тесты задачи — зелёные.
- `git diff -- requirements.txt` пуст; `Select-String` по `langchain`, `tiktoken`, `langchain_text_splitters` в трёх новых модулях — 0 совпадений.
- Покрытие считается по непробельным (`_coverage_gaps` игнорирует `isspace`), BPMN-границы проверяются как «не внутри имени/значения тега» (`_inside_tag_name_or_value`); тест Java-чанков совпал с `day21_ast`, тест code fence и покрытия зелёные.

## S-rag. `/rag` остался на structural

Статус: пройден.

- Сервер поднят: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`; `GET http://127.0.0.1:8000/rag` — 200, страница содержит форму `rag/ask` и режим.
- `POST /rag/ask` (q01, `mode = rag`): `retrieval.strategy = structural`, `retrieval.k = 5`, `decision = answer`, `sources = 2` (> 0), `answer` получен, `top1 = 0.764487`.
- `retrieval.results` — 5 чанков `structural`: chunk_id `3d5a076c…` (SequenceFlow > conditionExpression) и др., совпадают с baseline `day21_structural`, не с routed-коллекциями. `app/rag.py`: `RAG_STRATEGY = "structural"`, `RAG_K = 5`; `/rag/ask` зовёт `search_documents(..., strategy="structural")`. HTTP 500 нет.
- Сервер после проверки остановлен.

## Итог

Пройдено 7 из 7. Ролик не записывался. Код, сценарии, ТЗ, `STATE.md`, `handoff.md` не правились.

Замечание для продукта (статус не меняет): журнал `route1` и отчёт хранят `built_at` манифеста на момент прогона; после пересборки индекса значение в `manifest.json` меняется, поэтому сверять `built_at` журнала нужно с отчётом/моментом прогона, а не с текущим манифестом. `corpus_hash` при этом не меняется.
