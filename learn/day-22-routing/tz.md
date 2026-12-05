# ТЗ day-22-routing

Постановка — `postanovka.md`, текст дня — `assignment.md`, требования — `requirements.md` (`согласовано: да`). Принятые решения: О1 = Б (два индекса и слияние), О2 = А (Java пересобрать в новую code-коллекцию), О3 = А (recursive 800/100), О4 = А (k=5, порог 0.30 без перекалибровки), О5 = 5 граничных вопросов, О6 = А (`/rag` остаётся на `structural`). Сравнение — только поиск, без LLM. День 22 и `day21_*` не переписываются.

## 1. Модули и команды

Новые модули, существующий код дня 21 переиспользуется как библиотека:

- `app/day22_routing_index.py` — сборка routed-индекса. Команда:
  ```
  .\.venv\Scripts\python.exe -m app.day22_routing_index build
  ```
  Читает `data/flowable8` через `load_corpus`, пишет `data/day22-routing/`.
- `app/day22_routing_search.py` — `search_routed(query, *, k=5, threshold=0.30, index_dir=None)`, асинхронная функция. Возвращает конверт `ok/results/error_kind` плюс диагностику маршрута.
- `app/day22_routing_eval.py` — прогон сравнения. Команда:
  ```
  .\.venv\Scripts\python.exe -m app.day22_routing_eval retrieval --run-id <id>
  ```

`app/day21_index.py`, `app/day21_search.py`, `app/rag.py`, `app/api/routes/rag.py`, `app/day22_rag_eval.py` не меняются. Новые модули импортируют из них `load_corpus`, `chunk_ast`, `chunk_structural`, `parse_markdown`, `parse_java`, `parse_bpmn`, `openai_embed_texts`, `search_documents`.

## 2. Индекс и манифест

Корпус: те же 32 файла, `corpus_hash` `1b569b31d0cb…`, 75 959 символов, 6 docs / 22 java / 4 bpmn. sha256 каждого файла сверяется тем же `load_corpus`; несовпадение — ошибка.

Маршруты:

| doc_type | Нарезка | Коллекция |
|---|---|---|
| `docs` | `recursive` (нативная) | `day22r_text` |
| `bpmn` | `structural` (`chunk_structural`) | `day22r_text` |
| `java` | `ast_java` (`chunk_ast`) | `day22r_code` |

`data/day22-routing/manifest.json` содержит:

- `schema` (новый, не `day21-index/1`), `built_at`, `corpus_hash`;
- `corpus`: файлы, символы, docs/java/bpmn;
- `embedder`: `openai:text-embedding-3-small`, 1536, cosine, l2, `title | section`, кэш `text_hash`;
- `threshold: 0.30`, `k: 5`, `topology: "two_index_merge"`;
- `routes`: список `{doc_type, strategy, collection}`;
- `collections`: `text` и `code`, для каждой — число чанков/точек, JSON-путь;
- `params`: `recursive` (size 800, overlap 100, разделители), `structural` (target 700, soft 800, hard 1200, overlap 100), `ast_java` (max_chars 1200, large_file_bytes 20000, fallback structural);
- `docs[]`: `doc_id`, `source`, `title`, `doc_type`, `doc_hash`, `chars`;
- `parse_errors`: число чанков с `parse_error = true` (ожидается 0; иначе перечислены файлы).

Сборка удаляет и создаёт только `day22r_text` и `day22r_code` в `data/day22-routing/qdrant`. Коллекции `day21_fixed`, `day21_structural`, `day21_ast`, `day22_e4_*` не затрагиваются. Перед сборкой снимаются хэши `data/day21/manifest.json` и `data/day21/indexes/*.json`; после сборки они совпадают. При ошибке на любом документе или эмбеддинге манифест не пишется, команда возвращает код 2 и причину.

## 3. Нарезка

### 3.1. docs → recursive

- Функция `split_recursive(text, *, chunk_size=800, chunk_overlap=100, separators=None)` в `app/day22_routing_index.py`; возвращает список `(relative_start, relative_end, text)`.
- Разделители: `["\n\n", "\n", ". ", "! ", "? ", "; ", " ", ""]`. Рекурсивное деление: выбирается первый разделитель, который даёт куски ≤ `chunk_size`; если ни один не даёт, берётся следующий; последний — посимвольно.
- Соседние куски склеиваются до `chunk_size`; перекрытие — не более 100 символов с конца предыдущего куска по границе разделителя. Куски < `chunk_size` не добиваются.
- Нарезка идёт внутри единиц `parse_markdown`; `section` = `unit.section`. Границы единиц не пересекаются.
- Блок ``` и таблица не разрезаются, если помещаются в `chunk_size`; иначе — по границам строк, закрывающая ``` в последнем куске, незакрытого блока в чанке нет.
- `start = unit.start + relative_start`, `end = unit.start + relative_end`; `document.text[start:end] == chunk.text`; пробельные края срезаются с правкой `start/end`; пустых чанков нет.
- Детерминизм: повторная сборка даёт те же `chunk_id`, `start/end`, порядок.
- Объединение `[start,end)` чанков документа покрывает весь текст документа; перекрытия допустимы.

### 3.2. java → ast_java

- Java пересобирается `chunk_ast` в `day22r_code`; параметры те же, что в `day21_ast`.
- Для контроля на одном Java-файле (например, `SequenceFlow.java`) `chunk_id`, `start/end`, `section` и текст совпадают с `chunk_id` из `data/day21/indexes/ast_java.json`. Расхождение — дефект сборки, не «допустимое отличие».
- `strategy` = `ast_java`; при fallback — `ast_java_fallback` и `parse_error = true`.
- docs и bpmn в `day22r_code` не попадают.

### 3.3. bpmn/XML → structural

- BPMN нарезается `chunk_structural` в `day22r_text`; `strategy = structural`; `section` = `process ... > lane ...` / `process ... > sequenceFlow` и т. п.
- BPMN не проходит recursive. Проверка: среди чанков с `doc_type = bpmn` нет `strategy = recursive`.
- Границы чанков — по границам строк; чанк не начинается и не заканчивается внутри XML-тега. Для единиц ≤ 1200 символов чанк равен единице.
- Объединение диапазонов покрывает текст документа.
- В корпусе нет `<lane>`; поддержка lane остаётся в `parse_bpmn` и проверяется синтетическим BPMN в тесте. Граничный b04 проверяет process/flowNode на реальном корпусе (см. «Решения по ходу»).

## 4. Поиск

`search_routed(query, *, k=5, threshold=0.30, index_dir=None)`:

1. Пустой запрос — `ok: false`, `error_kind = "invalid_query"`.
2. Один вызов `openai_embed_texts([query])`; повторный эмбеддинг того же запроса в одном поиске запрещён.
3. Каждая коллекция опрашивается с `k=5`; результаты ниже 0.30 отбрасываются.
4. Слияние: сортировка по `score` по убыванию, при равенстве — по `chunk_id`; дубли по `chunk_id` схлопываются; берётся top-5.
5. Элемент результата: `{chunk_id, score, source, section, kind, text, chars, collection}`; `collection` = `text` или `code`.
6. Диагностика: `per_index` — `{"text": [...], "code": [...]}`, по top-5 каждой коллекции после порога, элементы с `rank`; `partial` — `true`, если одна коллекция пуста, а вторая нет; `route` = `"two_index_merge"`.
7. Ошибка одной коллекции (нет коллекции, ошибка эмбеддинга, таймаут) — весь ответ `ok: false` с `error_kind`; частичная выдача как успех не отдаётся.
8. Обе пусты — `ok: true`, `results: []`, `partial: false`.

`search_documents` и `search_candidates` не меняются; `search_routed` — отдельная функция. `/rag/ask` продолжает звать `search_documents(strategy="structural")`.

## 5. Вопросы

Основной набор — 10 вопросов из `learn/day-22/eval-questions.md`, файл только читается. Состав и ожидания не меняются.

Граничный набор — `learn/day-22-routing/eval-questions.md`, 5 строк, формат как у дня 22 (`id`, вопрос, тип, ожидаемые строки, `source`, `section`, комментарий). Файл пишется до прогона, после старта не правится.

| id | вопрос | тип | ожидаемые строки | source | section |
|---|---|---|---|---|---|
| b01 | Как в туториале Flowable развернуть определение процесса через API? | docs | `repositoryService.createDeployment()` | `docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md` | `Getting started: 10 minute tutorial > Starting a process instance` |
| b02 | Что означает true в результате проверки миграции и как затем выполнить миграцию? | docs | `validateMigration`; `isMigrationValid` | `docs/docusaurus/docs/bpmn/ch08-ProcessInstanceMigration.md` | `Simple example` |
| b03 | Что делают методы setSourceFlowElement и getTargetFlowElement в SequenceFlow? | java | `setSourceFlowElement`; `getTargetFlowElement` | `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java` | `SequenceFlow > setSourceFlowElement` |
| b04 | Какие элементы процесса vacationRequest идут после стартового события? | bpmn | `flow1`; `handleRequest` | `spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml` | `process vacationRequest > sequenceFlow` |
| b05 | Какое условие задано у sequenceFlow flow3 в процессе vacationRequest? | bpmn | `vacationApproved == 'Approve'` | `spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml` | `process vacationRequest > sequenceFlow` |

b01–b03 — вопросы из `learn/day-22/e4-smart.md` дословно. b04 заменяет «BPMN lane»: в корпусе нет `<lane>`, ближайшая проверяемая единица — process/flowNode; lane покрывается синтетическим тестом. b05 — XML sequenceFlow с conditionExpression. Ожидаемые строки — точные подстроки текста корпуса, проверяются до прогона.

## 6. Прогон и журнал

Команда `retrieval --run-id <id>`:

- 15 вопросов (10 основных + 5 граничных) × 2 стратегии = 30 строк.
- Стратегии: `routed` (через `search_routed`) и `structural` (через `search_documents(strategy="structural", k=5)` по `data/day21`).
- LLM не вызывается; полей `answer`, `usage`, `citations`, `decision` в строках нет.
- Один запрос на вопрос на стратегию; `k=5`, порог 0.30, тот же эмбеддер.

Журнал `data/day22-routing/run/<run_id>.jsonl`, по строке на пару «вопрос × стратегия»:

`run_id`, `ts`, `qid`, `set` (`main`/`boundary`), `type`, `strategy`, `topology`, `k`, `threshold`, `corpus_hash`, `built_at`, `embedder`, `results[{rank, chunk_id, score, source, section, chars, collection}]`, `per_index`, `top1`, `fact_in_top5`, `fact_rank`, `split_fact`, `empty`, `false_accept`.

- `results` — top-5 после порога; для `structural` `collection = "day21_structural"`.
- `per_index` — только для `routed`; для `structural` — `null`.
- `fact_in_top5` — все ожидаемые строки вопроса найдены в объединении текстов `results`; для контролей ожиданий нет, значение `false`.
- `fact_rank` — ранг первого чанка, где встречается хотя бы одна ожидаемая строка; `null`, если факта нет.
- `split_fact` — `true`, если хотя бы одна ожидаемая строка вопроса не встречается целиком ни в одном чанке коллекции этой стратегии (для `routed` — ни в `day22r_text`, ни в `day22r_code`; для `structural` — ни в `day21_structural`). Это свойство нарезки, а не выдачи.
- `false_accept` — только для `q09`/`q10`: `top1` выдачи ≥ 0.30.
- `empty` — `results` пуст.
- Журнал открывается на запись только при отсутствии файла; существующий `<run_id>.jsonl` не перезаписывается, команда завершается ошибкой.

Отчёт `learn/day-22-routing/rag-eval.md`:

1. Параметры: `run_id`, `built_at`, `corpus_hash`, эмбеддер, `k`, порог, число чанков по коллекциям.
2. Таблица по 15 вопросам × 2 стратегиям: `qid`, тип, стратегия, `top1`, `fact_in_top5`, `fact_rank`, `split_fact`, `empty`, `false_accept`, top-5 (`chunk_id:rank:score`, для `routed` — с коллекцией).
3. Сводка по типам: java, docs, bpmn, paraphrase, needle, comparison, boundary, control; `recall@5`, `hit@1`, MRR, средний ранг, пустые, `false_accept`.
4. Отдельная строка `routed` vs `structural`: что лучше, что хуже, что так же; вклад `text`/`code` по `per_index`.
5. Размер контекста: средний top-5 в символах, median/p90/max чанков, доля чанков < 200 символов, дубли/соседи в top-5.
6. Ограничения: 13 факт-вопросов и 2 контроля, 2–3 вопроса на тип; вывод только «на этом наборе»; score между коллекциями не сравнивается.

## 7. Тесты

Новый `tests/test_day22_routing.py` (unit):

- ветвление: docs → recursive, java → ast, bpmn → structural; нет java в `day22r_text`, нет docs/bpmn в `day22r_code`; неизвестный `doc_type` — ошибка;
- инвариант `document.text[start:end] == chunk.text`; `section` из единицы; покрытие диапазонов; уникальность `chunk_id`; `occurrence`;
- recursive: кусок ≤ 800, перекрытие ≤ 100, блок кода/таблица не разрезаны при влезании, незакрытого ``` нет, повтор — те же чанки;
- Java: `chunk_id`/текст выбранного файла совпадают с `day21_ast`; fallback помечен;
- BPMN: чанки совпадают с `day21_structural`; `section` содержит `process`; границы не внутри тега; синтетический BPMN с `<lane>` даёт lane-единицу;
- слияние: порядок, дедуп, top-5, детерминизм при равных score, ошибка одного индекса → `unavailable`, пустой один → `partial`, оба пусты → пусто; один эмбеддинг на запрос;
- сравнение: `recall@5`/`hit@1`/MRR/`empty`/`false_accept`/`split_fact` на подменённых выдачах; LLM не вызывается; 30 строк; повторный `run_id` не перезаписывает журнал.

Регрессия: `tests/test_day22_rag.py` зелёный; `DEFAULT_SYSTEM` и SHA не меняются; `/rag/ask` и `/rag` работают как раньше; `search_documents` не изменился; тесты дня 21 зелёные.

Проверки по коду: `git diff -- requirements.txt` пуст; в новых модулях нет импорта `langchain`, `tiktoken`, `langchain_text_splitters`; `git status --short data/day21` пуст; `day22r_*` — единственные новые коллекции.

## 8. `/rag` не меняется

- `app/rag.py`, `app/api/routes/rag.py`, `app/static/rag.html` не правятся. `RAG_STRATEGY = "structural"`, `RAG_K = 5`, порог из манифеста дня 21.
- `POST /rag/ask` на вопрос q01 возвращает `retrieval.strategy = "structural"` и `retrieval.results` из `day21_structural`; `sources` и `decision` как в день 22.
- Routed-поиск не подключён к `/rag`; переключение — отдельная задача после сравнения.

## 9. Цепочка

| № | Пункт задания и постановки | Критерий приёмки | Сценарий |
|---|---|---|---|
| 1 | «разбиение корпуса по doc_type» | в манифесте три маршрута; docs → recursive, java → ast, bpmn → structural; нет чанков не своей ветки | S-index |
| 2 | «docs → RecursiveCharacterTextSplitter, реализация нативная, без LangChain» | нет импорта LangChain; параметры 800/100 в манифесте; инварианты координат, покрытия и code fence зелёные | S-index, S-tests |
| 3 | «java → ast_java» | Java в `day22r_code`; `chunk_id` выбранного файла совпадают с `day21_ast`; fallback помечен | S-index, S-tests |
| 4 | «BPMN/XML → structural, сплиттер ломает process/lane» | bpmn только structural; `section` process/lane; границы по строкам; ни одного bpmn-чанка с `strategy=recursive` | S-index, S-tests |
| 5 | «переиндексация, новые коллекции, day21_* не трогаем» | `day22r_text`/`day22r_code` собраны; хэши `data/day21/*` и `git status data/day21` не изменились | S-index |
| 6 | «маршрутизация поиска» | два индекса, один эмбеддинг, слияние по score, дедуп, top-5, `per_index`; ошибка одного индекса → `unavailable` | S-compare, S-tests |
| 7 | «порог и k зафиксировать до прогона» | в манифесте и каждой строке журнала `k=5`, `threshold=0.30`; перекалибровки нет | S-compare, S-report |
| 8 | «те же 10 вопросов плюс граничные» | 10 не изменены; 5 граничных в новом файле; 15 вопросов в прогоне | S-main-questions, S-questions, S-compare |
| 9 | «сравнение с текущей structural» | 30 строк; `recall@5`/`hit@1`/MRR/`empty`/`false_accept`; routed vs structural; вывод по типам | S-compare, S-report |
| 10 | «день 22 не переписывать» | `/rag` на structural; `test_day22_rag.py` зелёный; `DEFAULT_SYSTEM` тот же | S-rag, S-tests |
| 11 | «без новых пакетов» | `requirements.txt` не изменён; импортов LangChain/tiktoken нет | S-tests, S-index |

## 10. Границы слоёв

1. **Корпус → нарезка.** Ветвление по `doc_type`; наблюдаемо в манифесте (`routes`, число чанков и стратегий по типам) и в тестах на синтетическом корпусе.
2. **Нарезка → коллекции.** Метаданные и координаты чанков, покрытие, отсутствие чужих типов; наблюдаемо JSON-индексами и тестами инвариантов. `day21_*` не меняются — проверка хэшей.
3. **Запрос → routed-поиск.** Один эмбеддинг, оба индекса, порог 0.30, слияние, дедуп, top-5; наблюдаемо `per_index` и тестом с подменённой выдачей.
4. **Поиск → журнал.** 30 строк, все параметры прогона, `per_index`, `fact_in_top5`, `split_fact`, `false_accept`; журнал не перезаписывается.
5. **Журнал → отчёт.** Метрики пересчитываются по журналу; таблица и вывод по типам; расхождение — дефект отчёта.
6. **День 22.** `/rag/ask` и `/rag` на `structural`, `search_documents` с прежним контрактом, `DEFAULT_SYSTEM` и его SHA не меняются; наблюдаемо API и тестами.

## 11. Решения по ходу

- О1 = Б: два индекса и слияние; `per_index` в журнале; score между коллекциями не сравнивается.
- О2 = А: Java пересобирается в `day22r_code`; `chunk_id` должны совпасть с `day21_ast`.
- О3 = А: recursive 800/100, разделители `\n\n → \n → . / ! / ? / ; → пробел → символ`, нарезка внутри единиц Markdown, защита code fence/таблиц.
- О4 = А: `k=5`, порог 0.30 из манифеста дня 21, без перекалибровки; порог 0 в вывод не входит.
- О5: 5 граничных — b01–b03 из `e4-smart.md`, b04 BPMN process/flowNode, b05 XML sequenceFlow.
- О6 = А: `/rag` остаётся на `structural`; routed только в команде сравнения.
- Сравнение — только поиск, без LLM; 10 вопросов дня 22 только читаются.
- Две стратегии (`routed`, `structural`), 30 строк; вклад `text`/`code` — в `per_index`, отдельных строк нет.
- b04 заменяет «BPMN lane»: в корпусе нет `<lane>` (только `BPMNPlane`). Lane остаётся в коде и проверяется синтетическим тестом; b04 проверяет process/flowNode на реальном корпусе. Это зафиксировано, а не подмена вопроса без следа.
- Имена модулей, команд, коллекций, файлов журнала и отчёта — как в разделах 1–6; отклонение — вопрос разработчика.
- `split_fact` считается по чанкам коллекции, а не по выдаче: это свойство нарезки; `fact_in_top5` — по выдаче.
- `false_accept` — только для контролей q09/q10 и только когда `top1` выдачи ≥ 0.30.

## 12. Не входит

Пересборка `day21_*`; правка `learn/day-22/*` и кода дня 22; LangChain/tiktoken и новые пакеты; semantic chunking; изменение 10 вопросов; повтор E1, ответы LLM, цитаты, `decision`; гибрид BM25, rerank, multi-query, query rewriting, MMR; классификатор типа вопроса; калибровка порога; UI, `/rag`, видео; 30–50 вопросов и LLM-судья.
