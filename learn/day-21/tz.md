# ТЗ day-21

Текст дня — `assignment.md`. Постановка — `postanovka.md`. Требования — `requirements.md` (`согласовано: да`). Решения: Д1.1 — docs из репозитория на теге `flowable-8.0.0`; Д2.1 — 55–80 тыс. символов, 32 файла без изменений; Д3.2 — BPMN из `flowable-examples`; Д4.1 — `tree-sitter` + `tree-sitter-java`; Д5.1 — аналитика в `learn/day-21/analysis/`; Д6.1 — шесть кадров. Установка `qdrant-client`, `tree-sitter`, `tree-sitter-java` подтверждена; пакеты входят в `requirements.txt`, устанавливаются на dev.

## Что в доработке

### 1. Скачивание

Скрипт `app/day21_fetch.py`, команды `fetch` и `--offline`. Источник — `learn/day-21/sources.json`: URL, локальный путь, sha256, bytes, часть (`docs`/`java`/`bpmn`), `doc_type`. Версия: engine и docs — тег `flowable-8.0.0`; `flowable-examples` — commit `8a2ad495b4348f5314c65cbeca3e2d27fad94f55`, плюс sha256 каждого файла. Манифест `data/flowable8/manifest.sources.json` и `learn/day-21/sources.md`.

Идемпотентность: совпал sha256 — не качаем; `--offline` без сети, отсутствие файла — ошибка; несовпадение sha256 — ошибка; частичный корпус сборку не запускает. `data/flowable8/` и `data/day21/` в `.gitignore`.

Ассет для сверки: `flowable-8.0.0.zip`, 101 332 703 Б, sha256 `d0f9ad0b7b2170881d66928178cf31c66084f1d6e3ffe6237afb32d8e9f4ad1d`; ZIP не качается.

### 2. Корпус

Ровно 32 файла. Пути — от корня `data/flowable8`, источник — от корня соответствующего репозитория.

Docs, `docs/docusaurus/docs` (6 файлов, 36 536 Б; после очистки 33–34 тыс. символов):

```
bpmn/ch07a-BPMN-Introduction.md        20 749
bpmn/ch08-ProcessInstanceMigration.md   5 729
bpmn/ch11-IDM.md                        5 067
bpmn/ch12-Design.md                       670
bpmn/disclaimer.md                        881
oss-introduction.md                     3 440
```

Java, `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model` (22 файла, 29 788 Б):

```
FlowElement.java            2 681    FlowNode.java               3 882
SequenceFlow.java           3 806    Lane.java                   2 007
Gateway.java                1 092    ExclusiveGateway.java         955
InclusiveGateway.java         955    ParallelGateway.java          950
EventGateway.java             935    ComplexGateway.java           945
EndEvent.java                 909    CancelEventDefinition.java    994
EventDefinition.java          753    Artifact.java                 739
AssociationDirection.java     879    HasInParameters.java          842
HasOutParameters.java         848    HasExecutionListeners.java    893
LongDataObject.java         1 171    BooleanDataObject.java      1 180
DoubleDataObject.java       1 183    IntegerDataObject.java      1 189
```

BPMN, `flowable-examples` (4 файла, 32 116 Б XML; после удаления диаграммной части 10–14 тыс. символов):

```
demo/demo-jax-2018/demo-hello-world/src/main/resources/processes/my-process.bpmn20.xml   11 614
demo/demo-jax-2018/demo-process-mongo/src/main/resources/demo-app/loan.bpmn             13 016
spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml              6 877
flowable-intro/src/main/resources/intro.bpmn20.xml                                        609
```

В `demo` только две текстовые BPMN; чтобы набрать 4–6, добавлены `spring-boot-example` и `flowable-intro`. Состав зафиксирован; `quick-benchmark/benchmark-process.bpmn20.xml` 25 656 Б не входит, потому что нарушает правило «файл >20 тыс. — отдельным решением». Отдельным решением допускается только `ch07a-BPMN-Introduction.md` 20 749 Б.

Правило отбора: docs ≤ 35 тыс. символов после очистки, Java ≤ 30 тыс., BPMN ≤ 15 тыс.; кроме `ch07a`, файлы больше 20 тыс. байт не берутся; картинки, шрифты, `.class`, архивы, pom и Java-код примеров не качаются. Код нашего `app/` в корпус не входит. Корпус 55–80 тыс. символов, 28–40 страниц.

`doc_id` — путь от корня `data/flowable8`, `doc_hash` — sha256, `corpus_hash` — sha256 отсортированных `source:doc_hash`.

### 3. Разбор

Markdown — заголовки, списки, таблицы, код. Java — пакет и импорты отдельно, класс/интерфейс/enum, поля, методы, `section` = `Class > member`. BPMN — process, subProcess, laneSet/lane, flowNode по типам, sequenceFlow, extensionElements, formProperty; `section` = `process > lane > элемент`; `bpmndi`/`omgdc`/`omgdi` отбрасываются.

### 4. Чанкер

fixed — 800/700, ≤ 800 по `chars`. structural — единица: раздел, класс/метод, process/subProcess/lane; деление внутри; слияние только внутри единицы; между единицами overlap = 0; ≤ 1200 с `oversized`. Overlap — от границы предложения/блока, до 100 символов, только внутри единицы.

`ast_java` на `tree-sitter` + `tree-sitter-java`: язык Java; единицы — `class`/`interface`/`enum`, `method`/`constructor`, `field`; аннотации, сигнатура, docstring и тело вместе; импорты и пакет — отдельный чанк; файл >20 тыс. байт режется по вложенным узлам (метод → блок), сигнатура повторяется; в корпусе таких `.java` нет, ветка проверяется синтетическим тестом. Fallback — при узлах `ERROR`/`MISSING` в дереве или исключении парсера: чанк переводится на `structural`, `parse_error: true`, `strategy: ast_java_fallback`; проверяется синтетическим битым `.java`, потому что все файлы корпуса меньше 9 КБ и битых среди них нет. Версия грамматики фиксируется в `requirements.txt` и манифесте.

Размер и инварианты — по `chars` без префикса; `embedded_chars` — с префиксом. `chunk_id` = sha256(`doc_id|section|нормализованный текст|occurrence`).

### 5. Эмбеддинги и хранилище

OpenAI `text-embedding-3-small`, 1536, cosine, L2, batch, кэш по `text_hash`. Qdrant local `data/day21/qdrant`, три коллекции; JSON-экспорт `data/day21/indexes`, манифест `data/day21/manifest.json`, `compare.md`, `compare.json`, `summary.md` ≤ 1200 символов (три стратегии, число чанков, разрывы, имена коллекций). `data/flowable8/` и `data/day21/` в `.gitignore`. Сборка идёт из заранее скачанного корпуса; эмбеддинги при сборке и эмбеддинг запроса при поиске требуют сеть и ключ; без них — `embedding_unavailable`, без тихого fallback; офлайн-поиска нет.

### 6. Поиск

`search_documents`: `query`, `k` 1–10 (5), `strategy`; порог 0.30; результат — `chunk_id`, `score`, `source`, `section`, `kind`, `text`, `chars`; пусто — `results: []`; нет ключа — `embedding_unavailable`; нет коллекции — `index_unavailable`; вызов через `asyncio.to_thread`, таймаут 10 с.

Порог калибруется на собранном индексе до записи: «kubernetes» и «helm» обязаны дать пустой `results`, тематические запросы — непустой. Если при 0.30 контроль непуст, порог поднимается и фиксируется, иначе меняется реплика S-empty.

`read_local_text` читает `.md`/`.json`; при явной просьбе «прочитай целиком, не по превью» отдаёт полный текст, а не 1500 символов. S-compare на это опирается. Промпт: цитировать только `source`, `section`, `chunk_id` из `results` последнего поиска; файлы вне результатов не называть даже как следующий шаг; `chunk_id` подписывать его секцией; не больше двух поисковых вызовов на вопрос; при пустом/ошибочном результате не выдумывать.

### 7. Сравнение

Метрики по стыкам: чанки, min/median/p90/max `chars`, дубли, границы, разрывы предложения/кода/таблицы/списка, `no_context` с причинами, `oversized`, `parse_error`. `no_context` — явный предикат; тест на синтетике даёт ровно 1 из 2. AST сравнивается с fixed/structural на одних `.java`.

### 8. Аналитика

`learn/day-21/analysis/01-agent-architecture.md`, `02-bpmn-chunking.md`, `03-what-to-index.md`. В каждом ≥3 варианта с ценой, риском и рекомендацией; в `02` — цифры по корпусу от разработчика. В критерии входят, в ролик нет.

## Цепочка

| № | Пункт дня | Критерий приёмки | Сценарий | Ролик |
|---|---|---|---|---|
| 1 | «Возьмите набор документов», «20–30 страниц или эквивалент» | 32 файла из таблицы, корпус 55–80 тыс. символов (28–40 страниц), docs 33–34 тыс., Java 29 788 Б, BPMN 10–14 тыс.; манифест с URL/тегом/sha256; кода агента нет; `ch07a` допущен отдельным решением. | S-build | — |
| 2 | «README / статьи / код / pdf → текст» | Docs, Java и BPMN разобраны по структуре; `section` заполнен; PDF/EPUB не входят. | S-build, S-indexes | — |
| 3 | «разбиение на чанки» | fixed ≤ 800 по `chars`; structural ≤ 800/1200; ast_java — class/method/field, сигнатура с телом, импорты отдельно; потерь текста нет, слова не рвутся. | S-indexes | — |
| 4 | «минимум 2 стратегии» | Три стратегии, три коллекции; fixed/structural по всему корпусу, ast_java по 22 `.java`; `chunk_id` различаются. | S-indexes, S-compare | S-compare |
| 5 | «метаданные (source, title, section, chunk_id)» | У чанка есть `source`, `title`, `section`, `chunk_id`, `kind`, `chars`, `text_hash`, `occurrence`; в ответе поиска — `source`, `section`, `chunk_id`. | S-indexes, S-search | S-search |
| 6 | «генерация эмбеддингов» | OpenAI, 1536, cosine; повторная сборка без новых запросов. | S-build | — |
| 7 | «сохранение индекса» | Три коллекции и JSON; точки = чанки; `data/flowable8/` и `data/day21/` вне git. | S-build, S-indexes | — |
| 8 | «сохраните обе версии» | Три версии одновременно, различаются по манифесту, общий `corpus_hash` и эмбеддер. | S-compare | S-compare |
| 9 | «сколько чанков и какого размера» | `compare.md`/`summary.md`: число и min/median/p90/max по каждой; `summary.md` ≤ 1200; числа сходятся с манифестом. | S-compare | S-compare |
| 10 | «сколько разрывают предложение, функцию, таблицу, список» | Счёт по стыкам, сумма границ = сумма (K−1); counts по четырём типам; на синтетике точные числа. | S-indexes | — |
| 11 | «сколько чанков без контекста» | Предикат опровержим: на синтетике ровно 1 из 2; причины сходятся с итогом. | S-indexes | — |
| 12 | «поиск top-k с цитатами» | До двух вызовов (повтор с теми же аргументами запрещён), top-k по score не ниже порога, цитаты только из результата; ответ про Lane следует корпусу. | S-search | S-search, кадры 1–2 |
| 13 | «пустой результат» | «kubernetes» и «helm» вне корпуса: `results: []`, «не найдено»; порог откалиброван до записи. | S-empty | — |
| 14 | «без ключа» | `embedding_unavailable`, HTTP 200, без цитат, сервер жив. | S-nokey | S-nokey, кадры 5–6 |
| 15 | «промпт и тесты» | `DEFAULT_SYSTEM` обновлён, characterization с новой длиной и SHA, `AgentPromptTest` дополнен, тесты зелёные. | S-prompt | — |
| 16 | Три аналитических результата | Три файла в `learn/day-21/analysis/`, в каждом ≥3 варианта с ценой, риском и рекомендацией; в `02` — цифры по корпусу. | S-analysis | — |
| 17 | «Результат: индекс + метаданные + варианты нарезки», «Видео + Код» | Код, индексы и отчёты воспроизводятся; ролик показывает поиск, сравнение и отсутствие ключа. | S-search, S-compare, S-nokey | кадры 1–6 |

## Ролик

Браузер, `video/build_demo.py`, кадров терминала нет. Сборка и скачивание — подготовка. Две записи, шесть кадров: запись 1 — S-search (1–2) и S-compare (3–4); запись 2 — S-nokey (5–6). S-build, S-empty, S-indexes, S-prompt, S-analysis — протокол. Аналитика в ролик не входит.

## Границы слоёв

1. Скачивание — манифест: URL, commit/тег, sha256, bytes; offline-проверка. Наблюдаемо: `sources.md`.
2. Корпус — разбор: три `doc_type`, `section`. Наблюдаемо: JSON.
3. Разбор — чанкер: размеры без префикса, overlap внутри единицы. Наблюдаемо: JSON и pytest.
4. Чанкер — ast_java: дерево, `ERROR`/`MISSING` → fallback. Наблюдаемо: `parse_error`.
5. Эмбеддинг — Qdrant: три коллекции, 1536, точки = чанки.
6. Qdrant — инструмент: top-k, порог, цитаты, пусто/ошибка.
7. Инструмент — промпт: цитаты и запрет выдумок; полный текст по явной просьбе.
8. Сборка — аналитика: цифры из `compare.json` совпадают с текстом `02`.

## Не входит

Код агента в корпусе, PDF/EPUB, GraphRAG, исполнение BPMN, Java-сборка, гибрид BM25, reranker, расписание, UI индекса, кадры терминала, аналитика в ролике.

## Решения по ходу

Правка по прогону day-21. S-search сделал 4 вызова `search_documents`; первый дал только docs, `Lane.java` — во втором; в ответе назван `Process.java`, которого в корпусе нет (проверено: файла нет, в манифесте 0 совпадений), и один `chunk_id` подписан не той секцией. Решение: сценарий S-search допускает 1–2 вызова (ожидание «ровно один» нереалистично: анти-повтор разрешает два, модель переформулирует), критерий не ослаблен — выдуманный источник и неверная подпись `chunk_id` остаются провалом. Поведение ответа закрывается правилом в `DEFAULT_SYSTEM`: только `source`/`section`/`chunk_id` из `results`, файлы вне результатов не называть даже как следующий шаг, `chunk_id` подписывать его секцией, не больше двух поисковых вызовов. Правка кода — `fix-1.md`.
