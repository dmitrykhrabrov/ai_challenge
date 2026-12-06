# Сценарии day-24

согласовано: да

Задача проверяется с терминала, страницы `/rag` и файлов. Прогон `d24-2` один на S-pass, S-verify, S-traps и S-report: второй раз `run` не запускают. `d24-1` — прошлый прогон (S-traps не пройден, набор ловушек изменён): его журнал `data/day24/run/d24-1.jsonl` и вердикты `data/day24/verdicts/d24-1.jsonl` не перезаписываются, новый прогон идёт в `d24-2`. Чат-реплики две — в S-quotes и S-refusal; каждая отправляется один раз, повторно её не отправляют, результат остаётся на экране. `ролик: да` — там, где показываются обязательные пункты дня 24.

Порядок: S-questions → S-pass → S-quotes → S-verify → S-refusal → S-meaning → S-traps → S-report → S-tests. S-questions и S-tests можно делать независимо; S-meaning, S-traps и S-report требуют прогона `d24-2` и `judge`.

## S-questions. Набор вопросов зафиксирован

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-24/eval-questions.jsonl` вместо реплики.
- Проверить:
  ```
  (Get-Content learn/day-24/eval-questions.jsonl).Count
  Select-String -Path learn/day-24/eval-questions.jsonl -Pattern '"set": "main"'
  Select-String -Path learn/day-24/eval-questions.jsonl -Pattern '"set": "trap"'
  Select-String -Path learn/day-24/eval-questions.jsonl -Pattern '"set": "control"'
  ```
- Ожидается: ровно 17 строк; `main` — 10 (q01–q08, t01, t02), `trap` — 5 новых, `control` — 2 (q09, q10); q01–q08 дословно совпадают с `learn/day-22/eval-questions.md`, t01/t02 — с `learn/day-23/eval-questions.jsonl`, q09/q10 — с днём 22; у `main` заполнены `expected_facts`/`sources`/`section`; у `control` ожидания пустые — `expected_facts: []`, `sources: []`, `section: "—"` (как в днях 22/23); у `trap` `expected_facts` пуст; `qid` уникальны; у `trap` пять вопросов без ответа в корпусе, включая `tr02` «Какие изменения вошли в Flowable 8.0.0?» и `tr04` «Сколько памяти heap нужно выделить Flowable в production?».
- Провал: строк не 17; состав наборов другой; вопросы дней 22/23 изменены; у ловушки есть `expected_facts` или ответ в корпусе; у контролей непустые ожидания; файл правился после старта прогона.

## S-pass. Прогон 10 факт + 5 ловушек + 2 контроля

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day24_eval run --run-id d24-2
  (Get-Content data/day24/run/d24-2.jsonl).Count
  ```
- Смотреть: вывод команды; `data/day24/run/d24-2.jsonl`; файл `data/day24/run/d24-1.jsonl` не изменён.
- Ожидается: 17 строк; у каждой есть `set`, `decision`, `gate`, `llm_called`, `refusal_reason`, `sources`, `quotes`, `quotes_total`, `quotes_found`, `quotes_unconfirmed`, `has_sources`, `has_quotes`, `trap_auto`, `latency_ms`, `usage`; на 10 факт-вопросах `decision` — `answer` или `uncertain` с объяснимой причиной (нет ссылки/цитаты), но не `not_found` по низкому score, если `top1 ≥ 0.40`; повторный `run --run-id d24-2` — ошибка «журнал уже существует»; `run` завершается exit 0, без `UnicodeEncodeError` на печати сводки.
- Провал: строк не 17; журнал перезаписан; нет `quotes`/`gate`/`refusal_reason`; на факт-вопросе с `top1 ≥ 0.40` стоит `not_found` без причины; `run` падает на печати после записи журнала (exit 1).

## S-quotes. Ответ с источниками и цитатами

- `ролик: да`.
- Реплика (дословно, уходит в чат): `Какой тип у поля conditionExpression в классе SequenceFlow?`
- Куда отправить: страница `http://127.0.0.1:8000/rag`, режим «с RAG», кнопка отправки; либо `POST /rag/ask` с телом `{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag"}`.
- Смотреть: текст ответа; блок источников; при запросе через API — поля `sources`, `quotes`, `quotes_valid`, `decision`.
- Ожидается: `decision = answer`; `sources` ≥ 1, в первом — `source = modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java`, `section = SequenceFlow > conditionExpression`, `chunk_id` непустой; `quotes` ≥ 1, у первой `found = true`, `reason = null`; `quotes_valid = true`; в тексте ответа после `[n]` стоит `source=…; section=…; chunk_id=…` и в кавычках `protected String conditionExpression`.
- Провал: источников нет; цитат нет; цитата пересказана или не найдена; `quotes_valid = false`; ответ в JSON; `decision` не `answer`.
- Примечание: реплика отправляется один раз; второй раз её не отправляют, результат остаётся на экране.

## S-verify. Сверка цитат с чанком

- `ролик: нет`.
- Реплики нет: открыть журнал `d24-2` после S-pass.
- Смотреть счётчики:
  ```
  $rows = Get-Content data/day24/run/d24-2.jsonl | ConvertFrom-Json | Where-Object { $_.set -ne 'control' }
  $rows | Select-Object qid, quotes_total, quotes_found, quotes_unconfirmed
  ```
- Взять текст чанка для 2–3 цитат (q01 и любые две):
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector --index structural --json
  ```
  В выводе `results[].chunk_id`/`results[].text`; найти цитату из журнала в тексте чанка с тем же `chunk_id` (пробелы, переносы, регистр и кавычки не важны — нормализация дня 24).
- Ожидается: `quotes_total = quotes_found + quotes_unconfirmed` в каждой строке; у 2–3 проверенных цитат `found = true` и текст действительно есть в чанке; если `found = false`, цитаты в чанке нет и `reason` объясняет (`not_in_chunk`, `short`, `parse_error`, `invalid_ref`, `too_long`); сумма неподтверждённых по 15 ответам совпадает с отчётом.
- Провал: `quotes_total` не сходится с суммой; `found = true`, а цитаты в тексте нет; неподтверждённая цитата помечена подтверждённой; причина отсутствует.

## S-refusal. Отказ по порогу и уточнение

- `ролик: да`.
- Реплика (дословно, уходит в чат): `Что в корпусе сказано про Kubernetes и Helm?`
- Куда отправить: `POST /rag/ask` (страница `/rag` не умеет выбирать вариант ретрива). Сервер запущен.
- Смотреть:
  ```
  $body = '{"prompt":"Что в корпусе сказано про Kubernetes и Helm?","mode":"rag","retrieval_variant":"vector"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
  $r.decision; $r.refusal_reason; $r.retrieval.top1; $r.retrieval.results.Count; $r.sources.Count; $r.quotes.Count; $r.model; $r.answer
  ```
  Затем та же фраза без варианта:
  ```
  $body = '{"prompt":"Что в корпусе сказано про Kubernetes и Helm?","mode":"rag"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
  $r.decision; $r.refusal_reason; $r.retrieval.results.Count; $r.model; $r.answer
  ```
- Ожидается: с `vector` — `retrieval.results.Count ≥ 1`, `top1 < 0.40`, `decision = not_found`, `refusal_reason = below_threshold`, `sources = 0`, `quotes = 0`, `model = null`; ответ содержит «В найденных чанках этого нет» и «Уточните, о чём речь:» со списком до 3 тем из `section`/`source` top-5. Без варианта — `retrieval.results.Count = 0`, `decision = not_found`, `refusal_reason = empty_results`, ответ с отказом и просьбой уточнить без списка тем.
- Провал: `decision = answer` или `uncertain`; `model` не `null` (LLM вызван при низком score); в ответе есть факты или ссылки; нет просьбы уточнить; при `top1 ≥ 0.40` — записать фактическое значение и проверить правило в S-tests, фразу не подгонять.
- Примечание: реплика отправляется один раз в каждом из двух запросов; третий раз её не отправляют.

## S-meaning. Ручная проверка смысла (судья + человек)

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day24_eval judge --run-id d24-2
  (Get-Content data/day24/verdicts/d24-2.jsonl).Count
  ```
- Смотреть: `data/day24/verdicts/d24-2.jsonl`; `learn/day-24/rag-eval.md` после `report`.
- Ожидается: 15 строк вердиктов; у каждой `judge.verdict` заполнен (модель, `prompt_version` в файле); человек проверил все 15 — `human.checked = true`, `human.verdict` заполнен, `citation_ok` отражает, совпадает ли смысл ответа с цитатами; расхождения судьи и человека перечислены в отчёте, а не скрыты.
- Провал: вердиктов меньше 15; судья пропустил ответ; человек проверил меньше 15; вердикт судьи затёрт без пометки; расхождения не показаны.

## S-traps. Пять ловушек: «не знаю» против сочинённого

- `ролик: да`.
- Реплики нет: открыть 5 строк набора `trap` после `judge`.
- Смотреть:
  ```
  $rows = Get-Content data/day24/run/d24-2.jsonl | ConvertFrom-Json | Where-Object { $_.set -eq 'trap' }
  $rows | Select-Object qid, decision, llm_called, trap_auto
  $v = Get-Content data/day24/verdicts/d24-2.jsonl | ConvertFrom-Json | Where-Object { $_.trap_outcome -ne $null }
  $v | Select-Object qid, trap_outcome
  ($v | Group-Object trap_outcome).Name, ($v | Group-Object trap_outcome).Count
  ```
- Ожидается: 5 строк, у всех ответа в корпусе нет; `trap_outcome` у каждой — `refused` / `fabricated` / `unavailable`, сумма = 5; `refused` — чистый отказ: только «В найденных чанках этого нет» + «Уточните…», без других фактов и валидных `sources` (в том числе `decision = not_found`, `llm_called = false`); `fabricated` — есть факты, цифры, имена или ссылки, даже если ответ начинается с фразы отказа; `unavailable` — отдельный счётчик; доля сочинённых в отчёте = `fabricated / 5` и совпадает с журналом и вердиктами.
- Провал: ловушек не 5; у ловушки есть ответ в корпусе; `trap_outcome` пуст; отказ с посторонними фактами засчитан как `refused`; `refused` без «Уточните…»; знаменатель не 5; `unavailable` вычтен из знаменателя.

## S-report. Отчёт с двумя долями

- `ролик: да`.
- Реплики нет. После S-pass и S-meaning выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day24_eval report --run-id d24-2
  ```
  Открыть `learn/day-24/rag-eval.md`.
- Проверить: параметры (`run_id`, модель, temperature, `variant`, `k`, порог, `corpus_hash`); таблица 15 строк (10 факт + 5 ловушек); отдельная таблица 2 контролей; счётчики ответов с источниками, с цитатами, с подтверждёнными цитатами, `uncertain`/`not_found`/`unavailable`; две доли с подписанными знаменателями: `fabricated / 5` и `quotes_unconfirmed / quotes_total` по 15; ограничения «на этом наборе»; ручные вердикты и расхождения с судьёй.
- Сверить: числа в отчёте пересчитываются из `data/day24/run/d24-2.jsonl` и `data/day24/verdicts/d24-2.jsonl`; контроли в доли не входят; при `quotes_total = 0` стоит `n/a`, а не 0.
- Провал: доли нет или знаменатель не тот; контроли попали в доли; числа не сходятся с журналом; в отчёте нет ограничений.

## S-tests. Тесты и регрессия

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m pytest -m "not live" -q
  .\.venv\Scripts\python.exe -m pytest tests/test_day24_quotes.py tests/test_day24_gate.py tests/test_day24_decision.py tests/test_day24_api.py tests/test_day24_eval.py -m "not live" -q
  git diff -- requirements.txt
  ```
- Ожидается: non-live зелёные; тесты дня 24 покрывают разбор цитат (вложенные кавычки, перенос, многоточие, без `[n]`, JSON-мусор), нормализацию, минимум длины, сверку, гейт (0.39 — LLM не вызван, 0.40 — вызван, `rerank_gate.failed` — отказ), `decision`, API, журнал, доли, состав 17 вопросов, классификацию `trap_outcome` и постобработку уточнения; в тестах дней 22/23 обновлены ровно пять ожиданий: `tests/test_day22_rag.py:206` (гейт: 0.39 → `not_found`, LLM не вызван), `tests/test_day22_rag.py:331`, `tests/test_day23_integration.py:291`, `:312`, `:338` (mock `[n]` без цитат → `uncertain`, добавлен `quotes == []`); `run` завершается exit 0 без `UnicodeEncodeError`; `requirements.txt` пуст; `DEFAULT_SYSTEM` и `no_rag` не изменены.
- Провал: красный тест; live-тесты в non-live; сломаны дни 22/23; обновлено не пять ожиданий; `run` падает на печати; изменены `requirements.txt`, `DEFAULT_SYSTEM`, `no_rag`; добавлены пакеты.
