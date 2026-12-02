согласовано: да

# День 21. Требования: индекс Flowable 8 и три аналитических результата

Постановка: корпус — документация Flowable 8, исходники `flowable-engine`, примеры BPMN; код агента из корпуса уходит; `data/flowable8/` в `.gitignore`; три аналитических результата. Приняты решения: Д1.1 — docs из репозитория на теге `flowable-8.0.0`; Д2.1 — 55–80 тыс. символов, состав 32 файла без изменений, `ch07a` допускается отдельным решением; Д3.2 — BPMN из `flowable-examples`; Д4.1 — `tree-sitter` + `tree-sitter-java`; Д5.1 — аналитика в `learn/day-21/analysis/`, цифры от разработчика, в критериях да, в ролике нет; Д6.1 — шесть кадров. Установка `qdrant-client`, `tree-sitter`, `tree-sitter-java` подтверждена пользователем; пакеты входят в `requirements.txt`, устанавливаются на dev.

## 0. Источники и версия

- `docs.flowable.com` из окружения не открывается (`fetch failed`), open-source сайт отдаёт 404. Документация — из официального репозитория на теге [flowable-8.0.0](https://github.com/flowable/flowable-engine/releases/tag/flowable-8.0.0), путь `docs/docusaurus/docs`. Релиз 8.0.0 от 2026-02-27.
- Исходники — `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model` на том же теге.
- BPMN — `flowable-examples`, пин на commit `8a2ad495b4348f5314c65cbeca3e2d27fad94f55`, плюс sha256 каждого файла.
- Ассет релиза для сверки: `flowable-8.0.0.zip`, 101 332 703 Б, sha256 `d0f9ad0b7b2170881d66928178cf31c66084f1d6e3ffe6237afb32d8e9f4ad1d`; ZIP не качается.

## 1. Цель и границы

Офлайн-корпус Flowable 8, три стратегии нарезки, эмбеддинги и три сохранённых индекса, поиск с цитатами, сравнение нарезок. Плюс три аналитических результата: архитектура агента-аналитика под Flowable, нарезка BPMN на чанки, что индексировать из Flowable-проекта.

Код нашего агента в корпус не входит. День принимается по сохранённым индексам, сравнению и артефактам анализа.

## 2. Корпус

| № | Источник | Файл | Байт |
|---|---|---|---|
| 1 | docs | `bpmn/ch07a-BPMN-Introduction.md` | 20 749 |
| 2 | docs | `bpmn/ch08-ProcessInstanceMigration.md` | 5 729 |
| 3 | docs | `bpmn/ch11-IDM.md` | 5 067 |
| 4 | docs | `bpmn/ch12-Design.md` | 670 |
| 5 | docs | `bpmn/disclaimer.md` | 881 |
| 6 | docs | `oss-introduction.md` | 3 440 |
| 7 | Java | `FlowElement.java` | 2 681 |
| 8 | Java | `FlowNode.java` | 3 882 |
| 9 | Java | `SequenceFlow.java` | 3 806 |
| 10 | Java | `Lane.java` | 2 007 |
| 11 | Java | `Gateway.java` | 1 092 |
| 12 | Java | `ExclusiveGateway.java` | 955 |
| 13 | Java | `InclusiveGateway.java` | 955 |
| 14 | Java | `ParallelGateway.java` | 950 |
| 15 | Java | `EventGateway.java` | 935 |
| 16 | Java | `ComplexGateway.java` | 945 |
| 17 | Java | `EndEvent.java` | 909 |
| 18 | Java | `CancelEventDefinition.java` | 994 |
| 19 | Java | `EventDefinition.java` | 753 |
| 20 | Java | `Artifact.java` | 739 |
| 21 | Java | `AssociationDirection.java` | 879 |
| 22 | Java | `HasInParameters.java` | 842 |
| 23 | Java | `HasOutParameters.java` | 848 |
| 24 | Java | `HasExecutionListeners.java` | 893 |
| 25 | Java | `LongDataObject.java` | 1 171 |
| 26 | Java | `BooleanDataObject.java` | 1 180 |
| 27 | Java | `DoubleDataObject.java` | 1 183 |
| 28 | Java | `IntegerDataObject.java` | 1 189 |
| 29 | BPMN | `demo/demo-jax-2018/demo-hello-world/src/main/resources/processes/my-process.bpmn20.xml` | 11 614 |
| 30 | BPMN | `demo/demo-jax-2018/demo-process-mongo/src/main/resources/demo-app/loan.bpmn` | 13 016 |
| 31 | BPMN | `spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml` | 6 877 |
| 32 | BPMN | `flowable-intro/src/main/resources/intro.bpmn20.xml` | 609 |

Итого 32 файла. Docs — 36 536 Б, после снятия разметки 33–34 тыс. символов. Java — 29 788 Б. BPMN — 32 116 Б XML, после удаления `bpmndi`/`omgdc`/`omgdi` 10–14 тыс. символов. Корпус 55–80 тыс. символов, 28–40 страниц.

Капы: docs ≤ 35 тыс. символов после очистки, Java ≤ 30 тыс., BPMN ≤ 15 тыс. Правило «файл больше 20 тыс. байт — только отдельным решением» сохранено; отдельным решением допускается `bpmn/ch07a-BPMN-Introduction.md` 20 749 Б. Другие файлы больше 20 тыс. не берутся, `quick-benchmark/benchmark-process.bpmn20.xml` 25 656 Б не входит.

`doc_id` — путь от корня `data/flowable8`, `doc_hash` — sha256, `corpus_hash` — sha256 отсортированных `source:doc_hash`.

## 3. Скачивание

Скрипт `app/day21_fetch.py`, команды `fetch` и `--offline`. Источник — `learn/day-21/sources.json`: URL, локальный путь, sha256, bytes, часть (`docs`/`java`/`bpmn`), `doc_type`. Версия: тег `flowable-8.0.0` для engine и docs; `flowable-examples` — commit `8a2ad495b4348f5314c65cbeca3e2d27fad94f55` плюс sha256 каждого файла. Манифест `data/flowable8/manifest.sources.json` и `learn/day-21/sources.md`.

Идемпотентность: файл с совпавшим sha256 не качается; `--offline` не ходит в сеть, отсутствие файла — ошибка с путём; несовпадение sha256 — ошибка; частичный корпус сборку не запускает. `data/flowable8/` и `data/day21/` в `.gitignore`.

## 4. Разбор

- Markdown: заголовки, списки, таблицы, блоки кода; `section` — путь заголовков.
- Java: пакет и импорты отдельно; `class`/`interface`/`enum`, поля, методы; `section` — `Class > member`.
- BPMN: `process`, `subProcess`, `laneSet`/`lane`, `flowNode` по типам, `sequenceFlow`, `extensionElements`, `formProperty`; `section` — `process > lane > элемент`; диаграммная часть отбрасывается.

## 5. Стратегии

- `fixed`: 800 символов, шаг 700, ≤ 800 по собственному тексту.
- `structural`: единица — раздел, Java-класс/метод, process/subProcess/lane; деление внутри; слияние подкусков только внутри единицы; разные единицы не сливаются; ≤ 1200 с `oversized`.
- `ast_java` (tree-sitter + tree-sitter-java): язык Java; единицы — `class`/`interface`/`enum`, `method`/`constructor`, `field`; аннотации, сигнатура, docstring и тело вместе; импорты и пакет — отдельный чанк. Файл больше 20 тыс. байт режется по вложенным узлам, но в корпусе таких `.java` нет — ветка проверяется синтетическим тестом. Fallback — при узлах `ERROR`/`MISSING` в дереве или исключении парсера: разбор чанка переводится на `structural`, ставится `parse_error: true`, `strategy: ast_java_fallback`; проверяется синтетическим битым `.java`, потому что все файлы корпуса меньше 9 КБ и битых среди них нет.

Overlap — только внутри единицы, от границы предложения или блока, до 100 символов; между разделами, классами и процессами overlap = 0. Размер и инварианты — по `chars` без префикса.

## 6. Метаданные и эмбеддинги

Поля: `chunk_id`, `doc_id`, `source`, `title`, `section`, `kind` (`text`/`code`/`xml`/`table`/`list`), `start`, `end`, `chars`, `embedded_chars`, `text_hash`, `strategy`, `params`, `embedder`, `dim`, `occurrence`, `oversized`, `parse_error`, `indexed_at`. `chunk_id` = sha256(`doc_id|section|нормализованный текст|occurrence`).

OpenAI `text-embedding-3-small`, 1536, cosine, L2; кэш по `text_hash`; без ключа/сети — `embedding_unavailable`. Qdrant local `data/day21/qdrant`, JSON `data/day21/indexes`, манифест `data/day21/manifest.json`; три коллекции.

## 7. Поиск и сравнение

`search_documents`: `query`, `k` 1–10 (5), `strategy`, порог 0.30; поля `chunk_id`, `score`, `source`, `section`, `kind`, `text`, `chars`; пусто — `results: []`; вызов через `asyncio.to_thread`, таймаут 10 с. Ответ цитирует `source`, `section`, `chunk_id`; при пустом/ошибочном результате не выдумывает.

Порог калибруется на собранном индексе до записи: запросы «kubernetes» и «helm» вне корпуса обязаны дать пустой `results`; тематические запросы — непустой. Если при 0.30 контрольный запрос непуст, порог поднимается и фиксируется в конфиге, иначе меняется реплика S-empty.

`read_local_text` читает `.md` и `.json`; при явной просьбе пользователя «прочитай целиком, не по превью» обработчик отдаёт полный текст, а не первые 1500 символов. S-compare на это опирается.

Сравнение: чанки, min/median/p90/max `chars`, дубли, границы, разрывы предложения/кода/таблицы/списка, `no_context` с причинами, `oversized`, `parse_error`. `no_context` — явный предикат: нет собственного заголовка/сигнатуры/шапки и одновременно начало с середины предложения, таблицы, тела метода, пункта, либо `chars` < 200. Тест: на синтетике ровно 1 из 2; всегда 0 или всегда N — провал. AST сравнивается с fixed/structural на одних `.java`.

## 8. Три аналитических результата

`learn/day-21/analysis/`:

- `01-agent-architecture.md` — варианты архитектуры агента-аналитика под Flowable: минимум три, с ценой, риском и рекомендацией;
- `02-bpmn-chunking.md` — варианты нарезки BPMN: минимум три (process/lane, элементы, пути и атрибуты), с цифрами по корпусу от разработчика;
- `03-what-to-index.md` — что индексировать из Flowable-проекта: модели, формы, Java-делегаты, REST; минимум три варианта состава с ценой и критерием выбора.

Готовый вариант — список альтернатив с ценой и рекомендацией, а не один вывод. В критерии входят; в ролик нет.

## 9. Схема индекса (ER, 3НФ)

```
documents(doc_id PK, source, title, doc_type, doc_hash, indexed_at)
chunks(chunk_id PK, doc_id FK, section, kind, start, end, text_hash, occurrence, oversized, parse_error)
chunk_texts(text_hash PK, text, chars, embedded_chars)
embedders(embedder_id PK, provider, model, version, dim, preprocessing)
index_versions(index_id PK, strategy, params, scope, embedder_id FK, metric, corpus_hash, built_at)
index_chunks(index_id FK, chunk_id FK, ord)
vectors(text_hash FK, embedder_id FK, vector)
```

3НФ: вектор зависит от пары (текст, эмбеддер), `dim` — от эмбеддера, `strategy`/`params`/`scope` — от версии индекса; `text`/`chars` вынесены из `chunks`. `doc_type` — `docs`/`java`/`bpmn`; `scope` — `corpus`/`code`/`xml`.

## 10. НФТ

- НФТ-1. `tree-sitter`, `tree-sitter-java`, `qdrant-client` входят в `requirements.txt` и устанавливаются на dev (установка подтверждена пользователем); ключ OpenAI — локально.
- НФТ-2. Скачивание ≤ 120 МБ и 3 минут; сборка ≤ 5 минут.
- НФТ-3. Поиск ≤ 2 с при живом API, ≤ 11 с при таймауте.
- НФТ-4. Индекс ≤ 20 МБ.
- НФТ-5. Секреты не попадают в артефакты, следы, лог.
- НФТ-6. Тесты зелёные; characterization меняется осознанно.
- НФТ-7. Индекс строится из заранее скачанного корпуса, повторное скачивание не требуется; эмбеддинги при сборке и эмбеддинг запроса при поиске требуют сеть и ключ; без них — `embedding_unavailable`, без тихого fallback; офлайн-поиска нет.

## 11. Что не входит

Код агента в корпусе, PDF/EPUB, GraphRAG, исполнение BPMN в Flowable 8, Java-сборка, гибрид BM25, reranker, расписание, UI индекса.
