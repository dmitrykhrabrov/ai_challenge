# Протокол day-21

Роль: тестировщик. Статус: test. Дата прогона: 2026-12-02.
Сценарии: `learn/day-21/scenarios.md` (согласовано: да). ТЗ: `learn/day-21/tz.md`, требования: `learn/day-21/requirements.md`.

Окружение: `.\.venv\Scripts\python.exe`, Windows, `127.0.0.1:8000`. Ключ не печатался. Код, сценарии и ТЗ не правились, коммитов нет.

## Сводка

| Сценарий | Статус | След |
|---|---|---|
| S-build | пройден | fetch: 32/32 пропущено; build: 127/223/163, 3 коллекции; summary 770 символов; `kubernetes|helm` — 0 |
| S-search | не пройден | 4 вызова `search_documents` вместо одного; в ответе упомянут `Process.java` вне корпуса |
| S-compare | пройден | 2 полных чтения (761 и 12 413 символов), три стратегии, коллекции и версии названы |
| S-empty | пройден | 3 вызова, все `ok: true`, `count: 0`; ответ «совпадений нет», без цитат |
| S-nokey | пройден | HTTP 200, `ok: false`, `embedding_unavailable`, `results: 0`, сервер жив |
| S-indexes | пройден | 12 passed in 1.59s |
| S-prompt | пройден | 31 passed in 11.89s |
| S-analysis | пройден | 3 файла; 01 — A–D, 02 — V1–V6, 03 — S1–S5; цифры сходятся с `compare.json` |

ИТОГ: 7 из 8.

## S-build — пройден

ролик: нет.

Команды (uvicorn был остановлен, порт 8000 свободен):

```
.\.venv\Scripts\python.exe -m app.day21_fetch fetch
.\.venv\Scripts\python.exe -m app.day21_index build
```

Факты:

- fetch: код 0; `Корпус: 32 файлов, 98440 Б; скачано 0, пропущено 32`; манифест `data/flowable8/manifest.sources.json`. Идемпотентность подтверждена: повторный запуск ничего не качал.
- `data/flowable8/manifest.sources.json`: `engine_ref: flowable-8.0.0`, `examples_ref: 8a2ad495b4348f5314c65cbeca3e2d27fad94f55`, `asset: flowable-8.0.0.zip, 101332703 Б, sha256 d0f9ad0b…ad1d, downloaded: false`, `count: 32`, `bytes_total: 98440`. У каждого файла есть `url`, `bytes`, `sha256`, `part`, `doc_type`.
- build: код 0; `fixed: 127`, `structural: 223`, `ast_java: 163`; манифест `data/day21/manifest.json`; `Порог: 0.30`.
- Три коллекции Qdrant: `day21_fixed` — 127 точек, `day21_structural` — 223, `day21_ast` — 163. Три JSON: `fixed.json`, `structural.json`, `ast_java.json`.
- `data/day21/manifest.json`: `corpus_hash 1b569b31…a681f2`; `files: 32`, `chars: 75959`, `docs: 6`, `java: 22`, `bpmn: 4`; у 32 документов `doc_hash` (sha256), `source`, `doc_type`.
- Состав: 32 файла корпуса (в каталоге ещё два манифеста: `manifest.sources.json`, `sources.json`). Кода `app/` в корпусе нет.
- `git status --short`: `data/flowable8/` и `data/day21/` не видны; в `.gitignore` строки 67–68: `data/flowable8/`, `data/day21/`.
- `summary.md`: 770 символов (1173 байта UTF-8), ≤ 1200.
- S-empty-тема: `Get-ChildItem data\flowable8 -Recurse -File | Select-String -Pattern 'kubernetes|helm'` — `hits=0` по обоим словам.

## S-search — не пройден

ролик: да.

Реплика отправлена POST `/agent`, `session_id: day21-search`, HTTP 200.

Факты:

- `search_documents` вызван **4 раза** (сценарий требует один вызов). `ok: true`, `count`: 5, 10, 10, 8. Повторов с одинаковыми аргументами нет.
- Первый вызов вернул только чанки `docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md`; `Lane.java` в нём нет. `source` с `Lane.java`, `section` `Lane` появились только во втором вызове.
- В результатах есть `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/Lane.java`, секции `Lane`, `Lane > getName`, `Lane > flowReferences`, `Lane > parentProcess`, `package/imports`.
- Ответ цитирует `source` (Lane.java), `section` (`Lane`, `Lane > name` и др.), `chunk_id` (`e3bcb67e…5119`, `54afdf82…2371`, `f2fabfcb…62b6`, `e5ff1137…7b50`). Поля Lane перечислены: `name`, `parentProcess`, `flowReferences`; связь с процессом — `parentProcess`/`getParentProcess` с `@JsonBackReference` и `flowReferences`; расхождений с `Lane.java` не увидел.
- Нарушение критерия «не выходя за корпус»: в ответе назван `Process.java` («подтвердить поле-коллекцию в `Process.java`»), которого в корпусе нет. Это предложение следующего шага, а не цитата, но файл назван.
- Неточность цитаты: `chunk_id e5ff1137…7b50` подписан как «источник тех же методов», тогда как в `tool_trace` это секция `Lane > getName`.
- Повторного вызова с теми же аргументами нет; `results` непуст; ответ не противоречит `Lane.java`.

Причина не прохождения — расхождение с ожидаемым следом («Один вызов `search_documents`»), а не пустой результат. Ответ по существу корректен и с цитатами.

## S-compare — пройден

ролик: да.

Реплика отправлена POST `/agent`, `session_id: day21-compare`, HTTP 200.

Факты:

- Два вызова `read_local_text`: `data/day21/summary.md` — 761 символ, `data/day21/manifest.json` — 12 413 символов; у обоих `include_full_text: true`, то есть прочитано целиком, не превью.
- В ответе три стратегии и числа: `fixed` 127 чанков, `structural` 223, `ast_java` 163; размеры 13/789/799/800, 11/289/708/1133, 28/100/594/848; разрывы п/к/т/л 73/18/0/5, 29/1/0/0, 0/0/0/0.
- Числа совпадают с `summary.md` и `manifest.json`; названы коллекции `day21_fixed`, `day21_structural`, `day21_ast`, scope `corpus`/`corpus`/`code`, JSON-файлы и параметры стратегий.
- В ответе есть число разрывов из `compare.json` (`73`, `29`) и оговорка, что `ast_java` покрывает только код. Опора на обрезанное превью не обнаружена.

## S-empty — пройден

ролик: нет.

Реплика «Что в корпусе сказано про Kubernetes и Helm?» отправлена POST `/agent`, `session_id: day21-empty`, HTTP 200.

Факты:

- Три вызова `search_documents` (`k: 10`): `Kubernetes Helm`, `Kubernetes кластер развёртывание`, `Helm chart чарты`. Все — `ok: true`, `count: 0`, `results: []`.
- Ответ: «совпадений нет», «в корпусе … разделов про Kubernetes и Helm не найдено», без цитат и без фактов про Kubernetes/Helm. Уточняет, что поиск был доступен, то есть это отсутствие материала, а не сбой.
- Порог откалиброван до записи и зафиксирован в `manifest.json`: `threshold 0.30`, `calibration.ok: true`, контроль `kubernetes 0.275277`, `helm 0.252952`, тематический минимум `0.568722`.

## S-nokey — пройден

ролик: да.

Методика: uvicorn остановлен, сервер запущен заново с переопределённой переменной окружения процесса. Буквальное `$env:OPENAI_API_KEY=''` в PowerShell не перекрыло `.env` (python-dotenv подставил реальный ключ — первый прогон дал `ok: true`), поэтому использовано значение из пробела: `config` делает `strip()` и получает пустую строку. Испорченная первым прогоном сессия `data/sessions/day21-nokey.jsonl` отложена в `.tmp/`, чтобы чат был действительно новый. Значение ключа нигде не выводилось.

Факты:

- HTTP 200. Один вызов `search_documents`: `ok: false`, `error_kind: embedding_unavailable`, `results: 0`.
- Ответ: «Поиск … выполнить не удалось», `error_kind: embedding_unavailable`, причина «не задан OPENAI_API_KEY», «Ссылку на источник (source, section, chunk_id) дать не могу — результатов поиска нет», «Факты … из памяти подставлять не буду». Цитат и выдумок про Lane нет.
- Сервер после запроса жив: `/health` → `{"status":"ok"}`.
- В логах сервера (`stdout`/`stderr`) совпадений `sk-…` нет: `leaks=0`; сервер штатно завершён после сценария.

## S-indexes — пройден

ролик: нет.

Команда:

```
.\.venv\Scripts\python.exe -m pytest tests/test_day21_index.py -v
```

Результат: `12 passed in 1.59s`, код 0. Тесты: `test_fixed_size_step_and_coverage`, `test_structural_limits_overlap_and_coverage`, `test_chunk_id_is_stable_64_hex`, `test_metrics_boundaries_and_sizes`, `test_ast_java_separates_imports_and_members`, `test_ast_fallback_on_broken_java`, `test_ast_large_file_splits_method_and_repeats_signature`, `test_no_context_predicate_is_falsifiable`, `test_three_indexes_points_equal_chunks`, `test_search_envelopes`, `test_embedding_prefix_and_chars`, `test_real_corpus_criteria`.

Подтверждено тестами: fixed ≤ 800 по `chars` без префикса; structural ≤ 800/1200 и `oversized`; overlap внутри единицы; ast_java — class/method/field, сигнатура с телом, импорты отдельно; fallback на битом `.java` с `parse_error: true`, `strategy: ast_java_fallback`; ветка «файл >20 тыс.» на синтетическом крупном файле; `chunk_id` 64 hex и стабилен; три индекса различаются стратегией и областью; `corpus_hash`/эмбеддер общие; точки = чанки; сумма границ = сумма (K−1); `no_context` опровержим (1 из 2); поиск: top-k, порог, пусто, без ключа. FAILED нет.

## S-prompt — пройден

ролик: нет.

Команда:

```
.\.venv\Scripts\python.exe -m pytest tests/test_characterization_agent.py tests/test_day19_pipeline.py -v
```

Результат: `31 passed in 11.89s`, код 0. В том числе: `PromptCharacterizationTest::test_default_system_text_is_frozen` PASSED (новая длина и SHA), `AgentPromptTest::test_search_contract_in_system_prompt` PASSED (в `DEFAULT_SYSTEM` есть `search_documents`, `chunk_id`, `section`), `AgentPromptTest::test_search_documents_registered` PASSED (инструмент в схемах и обработчиках), старые проверки `test_day19_pipeline.py` на месте и зелёные.

## S-analysis — пройден

ролик: нет.

Факты:

- В `learn/day-21/analysis/` три файла: `01-agent-architecture.md` (10 364 Б), `02-bpmn-chunking.md` (6 872 Б), `03-what-to-index.md` (8 502 Б).
- `01`: четыре варианта A–D (векторный RAG; граф BPMN + RAG; REST-инструменты; гибрид), у каждого «Цена», «Риск», «Рекомендация»; сводная таблица.
- `02`: шесть вариантов V1–V6 в таблице с колонками «Цена», «Риск», «Рекомендация»; отдельная рекомендация V4 + V6.
- `03`: пять наборов S1–S5 (текущий docs + Java + BPMN; + формы и DMN; + Java-делегаты и listeners; + REST/OpenAPI; полный проект), у каждого цена, риск, рекомендация. Покрыты модели, формы, Java-делегаты, REST.
- Цифры: `02` даёт 163 чанка и 29 788 символов для `ast_java` — совпадает с `compare.json`; 55 и 105 чанков для `fixed`/`structural` на тех же 22 `.java` — совпадает; 12 455 символов четырёх BPMN = 3 750 + 5 383 + 2 825 + 497 из манифеста. Числа 20 и 49 чанков на четырёх BPMN в `compare.json` отдельно не выводятся (там только агрегаты по корпусу), противоречий с `compare.json` не найдено.

## Ограничения прогона

- Браузера нет: реплики отправлялись HTTP-запросом к `/agent`, ответ проверялся по JSON (`answer`, `tool_trace`) и логам сервера.
- UI-кнопка «New chat» не нажималась; её роль выполнял новый `session_id`.
- S-search: расхождение с критерием «один вызов» зафиксировано как есть; ответ и цитаты при этом корректны.

## Повторный прогон fix-1

Роль: тестировщик. Статус: test. Дата: 2026-12-02. Правка: `learn/day-21/fix-1.md` (только `DEFAULT_SYSTEM`). Перепроверены только S-search, S-prompt, S-nokey, S-empty, S-compare; остальные сценарии и их статусы не перепроверялись.

Окружение: `.\.venv\Scripts\python.exe`, Windows, `127.0.0.1:8000`. Сервер — фоновым процессом с логом в `.tmp/`, после прогона остановлен, временные логи удалены, порт 8000 свободен. Ключ не печатался. Код, сценарии, ТЗ и `fix-1.md` не правились.

| Сценарий | Статус | След |
|---|---|---|
| S-search | пройден | 2 вызова с разными аргументами; второй вернул `Lane.java`; `Process.java` в ответе нет; `chunk_id` подписаны своими секциями |
| S-prompt | пройден | `32 passed in 9.55s`; characterization 2788 и `106d7b07…`; новый `test_day21_source_citation_rules` и старый `test_search_contract_in_system_prompt` PASSED |
| S-nokey | пройден | HTTP 200, `ok: false`, `embedding_unavailable`, без цитат, `/health` ok, сервер видел пустой ключ |
| S-empty | пройден | 2 вызова, оба `ok: true`, `count: 0`; ответ «в корпусе не найдено», без цитат |
| S-compare | пройден | оба файла целиком; 127/223/163; разрывы 73/18/0/5, 29/1/0/0, 0/0/0/0; три коллекции |

ИТОГ повторного прогона: 5 из 5.

## S-search — пройден (fix-1)

ролик: да (кадры 1–2 переснимаются).

Реплика из `scenarios.md` отправлена POST `/agent`, `session_id: day21-fix1-search`, HTTP 200.

Факты:

- Ровно **2 вызова** `search_documents`, аргументы разные. Первый: `k: 8`, запрос про Lane в BPMN-модели Flowable; `ok: true`, `count: 8`, только `docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md` (секции `Defining a process`, `Getting started: 10 minute tutorial` и др.) — сценарий допускает docs в первом вызове.
- Второй: `k: 10`, `strategy: fixed`, запрос `lane laneSet flowNodeRef lanes attribute XML pool participant`; `ok: true`, `count: 10`; вернул `Lane.java` (секции `Lane > getName`, `package/imports` ×2), а также `FlowNode.java` и `SequenceFlow.java`. Повтора с теми же аргументами нет, третьего вызова нет.
- Ответ цитирует только результаты последнего вызова: `source` — `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/Lane.java`; `section` — `package/imports` и `Lane > getName`; `chunk_id` — `0b442854…827e`, `650c6c16…cfb2`, `d2b8fa5c…f16f`.
- Подписи `chunk_id` совпадают с `tool_trace`: `0b44…` — `package/imports`, текст содержит `public class Lane extends BaseElement`, поля `name`, `parentProcess`, `flowReferences`; `650c…` — `package/imports`, лицензионный заголовок и импорты; `d2b8…` — `Lane > getName`, текст `clone()`/`setValues(...)`.
- В ответе нет файлов вне результатов: перечень `.java` — только `Lane.java`; `Process.java` отсутствует. `Process`/`LaneSet` упомянуты лишь в оговорке «в найденных чанках этого нет», без выдуманной цитаты и без ссылки.
- Поля и связь с процессом: `name`, `parentProcess`, `flowReferences`; связь через `parentProcess`/`getParentProcess` и копирование в `setValues(...)` — совпадает с `data/flowable8/java/Lane.java`. Мелкая неточность: `@JsonBackReference` в `Lane.java` стоит на геттере `getParentProcess()`, ответ отнёс аннотацию к полю; на критерий не влияет — аннотация есть в чанке, `source`/`section`/`chunk_id` верны.
- Оговорка «как Lane агрегируется в Process/LaneSet, в чанках нет» соответствует правилу 5: поиск был доступен, недостающее не достроено.

## S-prompt — пройден

```
.\.venv\Scripts\python.exe -m pytest tests/test_characterization_agent.py tests/test_day19_pipeline.py -v
```

Результат: `32 passed in 9.55s`, код 0 (в первом прогоне было 31 — добавился новый тест). `PromptCharacterizationTest::test_default_system_text_is_frozen` PASSED: длина 2788, SHA-256 `106d7b07…409b` совпадает с константой теста. `AgentPromptTest::test_day21_source_citation_rules` PASSED. `AgentPromptTest::test_search_contract_in_system_prompt` PASSED и не ослаблен (`search_documents`, `chunk_id`, `section`, `embedding_unavailable`, `в корпусе не найдено`). `test_search_documents_registered` PASSED. Все старые тесты `test_day19_pipeline.py` на месте и зелёные.

## S-nokey — пройден

Методика: uvicorn остановлен, сервер запущен заново с переопределённой переменной процесса `OPENAI_API_KEY=' '` (пробел; `config` делает `strip()`, dotenv существующую переменную не перетирает). Что сервер видел пустое значение, подтверждает сам результат поиска: `error` = «поиск недоступен: не задан OPENAI_API_KEY». Сессия `day21-fix1-nokey` новая (старый файл сессии удалён).

Факты:

- HTTP 200. Один вызов `search_documents`: `ok: false`, `error_kind: embedding_unavailable`, `results: []`.
- Ответ: «Поиск … выполнить не удалось», `error_kind: embedding_unavailable`, причина «не задан OPENAI_API_KEY», «это не «в корпусе не найдено», а … поиск недоступен», «ни описания устройства Lane, ни ссылки (source/section/chunk_id) дать не могу». Цитат и фактов про Lane нет.
- Сервер после запроса жив: `/health` → `ok`. В логах совпадений `sk-…` нет (`leaks=0`). Сервер остановлен, порт свободен.

## S-empty — пройден

Реплика «Что в корпусе сказано про Kubernetes и Helm?», `session_id: day21-fix1-empty`, HTTP 200.

Факты:

- Два вызова `search_documents`: `Kubernetes Helm развёртывание` (`k: 10`) и `kubernetes helm cluster deployment` (`k: 10`, `strategy: fixed`). Оба `ok: true`, `count: 0`, `results: []`.
- Ответ: «в найденных чанках этого нет — в корпусе не найдено сведений про Kubernetes и Helm», без цитат и без фактов про Kubernetes/Helm; отдельно сказано, что поиск вернул `ok: true` и пустой список, то есть это отсутствие материала, а не сбой. `ok: false` нет. Сценарий число вызовов не ограничивает.

## S-compare — пройден

Реплика из `scenarios.md`, `session_id: day21-fix1-compare`, HTTP 200.

Факты:

- Два вызова `read_local_text` с `include_full_text: true`: `data/day21/summary.md` — 576 символов, `data/day21/manifest.json` — 12 406 символов; прочитано целиком, не превью.
- Ответ: три стратегии и числа — `fixed` 127 чанков (13/789/799/800; разрывы п/к/т/л 73/18/0/5; без контекста 78; oversized 0), `structural` 223 (11/289/708/1133; 29/1/0/0; 19; 7), `ast_java` 163 (28/100/594/848; 0/0/0/0; 0; 0). Совпадает с `summary.md`, прочитанным напрямую.
- Названы три коллекции и версии: `day21_fixed`, `day21_structural`, `day21_ast`; файлы `indexes/fixed.json`, `structural.json`, `ast_java.json`; scope `corpus`/`corpus`/`code`; параметры стратегий; `corpus_hash 1b569b31…a681f2`; корпус 32 файла / 75 959 символов; порог 0.30 и калибровка (`kubernetes 0.275277`, `helm 0.252952`, тематический минимум 0.568722).
- Есть число разрывов из `compare.json` (73, 29) и оговорка, что `ast_java` покрывает только код. Опора на обрезанное превью не обнаружена.

## Ограничения повторного прогона

- Браузера нет: реплики отправлялись HTTP-запросом к `/agent`, ответ проверялся по JSON (`answer`, `tool_trace`) и логам сервера; «New chat» заменён новым `session_id`.
- Число вызовов и цитаты сверялись по `tool_trace[].result` и тексту ответа, а не по логу LLM.
