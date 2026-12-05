# Сценарии day-22-routing

согласовано: да

Задача проверяется с терминала и по файлам; чат-реплик нет ни в одном сценарии, второй раз ничего не отправляется. Ролика нет: у всех сценариев `ролик: нет`. Команды — из корня проекта, PowerShell, `.venv` уже создан. Порядок: S-questions → S-main-questions → S-index → S-compare → S-report → S-tests → S-rag; S-tests и S-rag можно выполнять независимо.

## S-questions. Граничный набор зафиксирован до прогона

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-22-routing/eval-questions.md` вместо реплики.
- Проверить: ровно 5 строк `b01`–`b05`; у каждой есть вопрос, тип, 1–3 ожидаемые строки, `source`, `section`; b01–b03 дословно совпадают с вопросами b01–b03 из `learn/day-22/e4-smart.md`; b04 — про элементы процесса `vacationRequest` после старта; b05 — про условие `sequenceFlow flow3`; в файле нет `lane`-вопроса (в корпусе нет `<lane>`).
- Дополнительно: ожидаемые строки b01–b05 встречаются в тексте соответствующего файла корпуса. Проверить поиском:
  ```
  Select-String -Path "data/flowable8/docs/bpmn/ch07a-BPMN-Introduction.md" -Pattern "repositoryService.createDeployment()" -SimpleMatch
  Select-String -Path "data/flowable8/docs/bpmn/ch08-ProcessInstanceMigration.md" -Pattern "validateMigration","isMigrationValid" -SimpleMatch
  Select-String -Path "data/flowable8/java/SequenceFlow.java" -Pattern "setSourceFlowElement","getTargetFlowElement" -SimpleMatch
  Select-String -Path "data/flowable8/bpmn/spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml" -Pattern "flow1","handleRequest","vacationApproved == 'Approve'" -SimpleMatch
  ```
- Провал: строк меньше или больше 5; нет `source`/`section`; b01–b03 не совпадают с `e4-smart.md`; ожидаемая строка не находится в корпусе; вместо b04 снова lane-вопрос; файл правился после старта прогона.

## S-index. Сборка routed-индекса

- `ролик: нет`.
- Реплики нет. Выполнить в терминале:
  ```
  Get-FileHash data/day21/manifest.json, data/day21/indexes/fixed.json, data/day21/indexes/structural.json, data/day21/indexes/ast_java.json -Algorithm SHA256 | Format-Table Path,Hash -AutoSize
  .\.venv\Scripts\python.exe -m app.day22_routing_index build
  ```
- Смотреть: код возврата 0; вывод команды; `data/day22-routing/manifest.json`; `data/day22-routing/indexes/`; `data/day22-routing/qdrant/`.
  ```
  Get-Content data/day22-routing/manifest.json -Raw | ConvertFrom-Json | ConvertTo-Json -Depth 6
  ```
- Ожидается: `threshold = 0.3`, `k = 5`, `topology = two_index_merge`; три маршрута (`docs → recursive → day22r_text`, `bpmn → structural → day22r_text`, `java → ast_java → day22r_code`); коллекции `day22r_text` и `day22r_code` с числом чанков/точек > 0; 6 docs / 22 java / 4 bpmn; `parse_errors = 0`.
- Проверка изоляции: повторно снять хэши `data/day21/*` — совпадают с первым выводом; `git status --short data/day21` пуст.
- Проверка ветвления по индексам: в `day22r_text` нет чанков с `doc_type = java`; в `day22r_code` нет `docs`/`bpmn`; среди `bpmn`-чанков нет `strategy = recursive`.
- Провал: сборка вернула не 0; манифест не создан или неполный; bpmn ушёл в recursive; java попал в text или docs/bpmn в code; изменился хотя бы один хэш `data/day21/*`; `parse_errors > 0` без перечисленных файлов; есть пропуски покрытия текста (тест S-tests красный).

## S-main-questions. Основной набор не изменён

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-22/eval-questions.md` и сверить с `learn/day-22-routing/tz.md`, раздел 5.
- Проверить: 10 вопросов q01–q10, состав 2 Java, 2 docs, 1 BPMN, 1 перефраз, 1 иголка, 1 сравнение, 2 контроля; `утверждено: да`; `run_id: day22-run1`; файл не правился после дня 22 (`git diff -- learn/day-22/eval-questions.md` пуст).
- Провал: изменён вопрос, ожидание, `source`, `section` или состав; в файле появились b01–b05.

## S-compare. Прогон сравнения

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day22_routing_eval retrieval --run-id route1
  ```
- Смотреть: вывод команды; `data/day22-routing/run/route1.jsonl`; `learn/day-22-routing/rag-eval.md`.
  ```
  (Get-Content data/day22-routing/run/route1.jsonl).Count
  Select-String -Path data/day22-routing/run/route1.jsonl -Pattern '"answer"','"usage"','"citations"' -SimpleMatch
  Get-Content data/day22-routing/run/route1.jsonl -TotalCount 1
  ```
- Ожидается: 30 строк; `Select-String` пуст (полей ответа, usage и цитат нет); в первой строке `k = 5`, `threshold = 0.3`, `strategy` = `routed` или `structural`, `corpus_hash` и `built_at` из манифеста; у строк `routed` есть `per_index` с top-5 `text` и `code`; у строк `structural` `per_index = null`; `results` не длиннее 5, `collection` заполнена.
- Проверка неизменности журнала: повторить ту же команду с `--run-id route1` — команда должна завершиться ошибкой «журнал уже существует», файл остаётся 30 строк.
- Провал: строк не 30; есть `answer`/`usage`/`citations`; нет `per_index` у routed; `k` или порог не 5/0.30; повторный запуск перезаписал журнал; прогон упал на одном из вопросов.

## S-report. Отчёт сравнения

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-22-routing/rag-eval.md`.
- Проверить: раздел параметров (`run_id`, `built_at`, `corpus_hash`, эмбеддер, k, порог, чанки); таблица 15 вопросов × 2 стратегии; сводка по типам (java, docs, bpmn, paraphrase, needle, comparison, boundary, control) с `recall@5`, `hit@1`, MRR, пустыми, `false_accept`; отдельное сравнение `routed` vs `structural`; строка про размер top-5 и долю чанков < 200; ограничения (13 факт-вопросов, 2 контроля, 2–3 на тип).
- Сверить: число строк таблицы — 30; значения `top1`, `fact_in_top5`, `split_fact`, `empty` совпадают с журналом; сумма фактов и контролей — 15.
- Провал: отчёта нет; нет сравнения routed vs structural или вывода; числа не сходятся с журналом; baseline `structural` отсутствует; в отчёт дописаны результаты дня 22.

## S-tests. Тесты и запрет новых пакетов

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m pytest tests/test_day22_routing.py tests/test_day22_rag.py -q
  .\.venv\Scripts\python.exe -m pytest -q
  git diff -- requirements.txt
  ```
- Ожидается: все тесты зелёные; `git diff -- requirements.txt` пуст; в новых модулях нет импортов `langchain`, `tiktoken`, `langchain_text_splitters`:
  ```
  Select-String -Path app/day22_routing_index.py,app/day22_routing_search.py,app/day22_routing_eval.py -Pattern "langchain","tiktoken" -SimpleMatch
  ```
  вывод пуст.
- Провал: любой красный тест; `requirements.txt` изменён; найден импорт LangChain/tiktoken; тест Java-чанков не совпал с `day21_ast`; тест покрытия или code fence красный.

## S-rag. `/rag` остался на structural

- `ролик: нет`.
- Реплики нет. Сервер уже запущен (`http://127.0.0.1:8000`); если нет — поднять:
  ```
  .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
  ```
- Открыть `http://127.0.0.1:8000/rag`, задать вопрос q01 `Какой тип у поля conditionExpression в классе SequenceFlow?`, режим «с RAG». Проверить: ответ, `decision = answer`, источники непустые.
- Проверить API:
  ```
  $body = '{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
  $r.retrieval.strategy; $r.retrieval.k; $r.decision; $r.sources.Count
  ```
- Ожидается: `structural`, `5`, `answer`, число источников > 0; `retrieval.results` — чанки `day21_structural`.
- Провал: `retrieval.strategy` = `routed`; HTTP 500; `decision` не `answer`; источники пусты; страница `/rag` не открывается.
