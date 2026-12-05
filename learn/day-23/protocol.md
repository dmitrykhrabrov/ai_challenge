# Протокол day-23 (P1)

Роль: тестировщик (повторный запуск после падения без протокола). Статус: test. Дата прогона: 2026-12-05.
Сценарии: `learn/day-23/scenarios.md` (согласовано: да). ТЗ: `learn/day-23/tz.md`. Задание: `learn/day-23/assignment.md`. Постановка: `learn/day-23/postanovka.md`. Сверка: `learn/day-23/review.md`.

Окружение: Windows, `.\.venv\Scripts\python.exe`, Python 3.11.9, torch 2.15.0+cpu, transformers 5.22.2, CPU 12, `127.0.0.1:8000`. Индексы дня 21: `fixed` 127, `structural` 223. Модель `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` лежит в `data/day23/hf-cache` (в git не входит). Сервер поднимался с нуля. Ключ не печатался. Код, сценарии, ТЗ, `requirements.txt` не правились; ролик не записывался; коммитов нет. P2-сценариев нет, `app/retrieval/*` не тестировался.

## Сводка

| Сценарий | ролик | Статус | След |
|---|---|---|---|
| S-questions | нет | пройден | 13 строк; q01–q10 дословно из дня 22; t01–t03 по ТЗ §8; q09/q10 `control=true`; `git diff learn/day-22/eval-questions.md` пуст |
| S-lexical-build | нет | пройден | `fixed=127`, `structural=223`, все проиндексированы, `chunk_id` уникальны; повторная сборка та же; `data/day21` не изменён; токенизатор `unicode61 tokenchars '_.'` |
| S-rerank | да | не пройден | q06: при 0,3/0,5/0,7 одинаково `filtered=20`, `returned=0`; q01 при 0,5 потерян `protected String conditionExpression` |
| S-lexical | да | пройден | t02: vector 0/5, hybrid 1/5 (прирост); t01/t03 факт в top-5 у обоих; RRF, квоты 10+10, `chunk_id`/`section` совпали |
| S-rewrite | да | пройден | `off` — исходный запрос без LLM, 0 результатов; `on` — 3 английских запроса, `validation=true`, 5 результатов, q06-чанк rank 1 |
| S-matrix | да | пройден | 104 + 26 строк; 4 варианта × 2 индекса × 13; 52 rerank-строки; повторный `p1-1` — ошибка; журнал без LLM-полей |
| S-chunking | да | не пройден | вывод «победитель — `fixed`» противоречит собственной таблице равного бюджета: у 3 из 4 вариантов `structural` выше по recall |
| S-report | нет | пройден | отчёт `learn/day-23/rag-eval.md`: параметры, 80, 24, A/B, sensitivity 0,3/0,5/0,7, типы, latency, ограничения; числа сходятся (замечания ниже) |
| S-endtoend | да | пройден | default: `structural`, `answer`, 2 источника; `hybrid_rewrite`: `k_before=20`, `k_after=5`, `threshold=0.5`, gate `passed=true`, `answer`, 5 источников, `score`/`rrf_score`/`rerank_score` раздельно |
| S-reranker-unavailable | нет | пройден | `vector_filter`: `ok=false`, `reranker_unavailable`, 0 результатов; `vector`/`hybrid`: `ok=true` |
| S-openrepo | нет | пройден | README/setup/лицензия Apache-2.0/HF_HOME; `.gitignore` без весов/кэша/`data/day23`; `git ls-files` без весов; `requirements.txt` пуст |
| S-tests | нет | пройден | `348 passed, 3 deselected`; day23 — `72 passed`; 276 существующих = 348 − 72; live отдельным маркером; запрещённых импортов нет |

ИТОГ: 10 из 12.

## S-questions — пройден

`ролик: нет`. Файл `learn/day-23/eval-questions.jsonl` открыт вместо реплики.

- ровно 13 строк: `q01`–`q10` (`set=main`), `t01`–`t03` (`set=token`);
- вопросы q01–q10 дословно совпали с `learn/day-22/eval-questions.md` (10/10), ожидаемые строки — тоже, включая q03/q04/q08 с двумя фактами;
- `q09` (`control`), `q10` (`control_lex`) — `control=true`, `expected_facts=[]`, `source` пустой;
- t01–t03 совпали с ТЗ §8 по вопросу, `source`, `section`, `expected_facts`:
  - t01 `SequenceFlow > SequenceFlow`, `public String getConditionExpression`;
  - t02 `Defining a process`, `FlowableException`;
  - t03 `Required software > JDK 17+`, `version 17`;
- `git diff -- learn/day-22/eval-questions.md` пуст; файл дня 23 после старта прогона не правился (в `git status` отсутствует).

## S-lexical-build — пройден

```
.\.venv\Scripts\python.exe -m app.day23_eval lexical-build
```

Вывод: `fixed: 127 чанков, проиндексировано 127`; `structural: 223 чанков, проиндексировано 223`; БД `data/day23/lexical.sqlite3`.

- в SQLite ровно две FTS5-таблицы `chunks_fixed` / `chunks_structural`, колонки `chunk_id UNINDEXED, doc_id, source, title, section, kind, text`, `tokenize = "unicode61 tokenchars '_.'"`;
- `chunks_fixed` 127 строк / 127 уникальных `chunk_id`, `chunks_structural` 223 / 223; дублей нет;
- повторная сборка дала те же 127/223, индекс не сломан;
- SHA-256 файлов `data/day21/indexes` и `data/day21/qdrant` до и после совпали, `git status data/day21` пуст.

## S-rerank — не пройден

`ролик: да`. q06 (основной) и q01 (лёгкий) на `structural`.

Что подтвердилось:

- `vector` q06: `k_before=20`, `k_after=5`, `reranker=null`, `reranked=0`, 5 результатов;
- `vector_filter`: пул 20, `reranked=20`, 20 пар, `reranker`: `model=cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, `max_length=384`, `batch=20`, `threads=8`, `device=cpu`; latency 12,1–12,6 с на запрос; `filtered` с причиной `below_threshold`; после порога `results ≤ 5`.

Что провалилось:

1. q06 при 0,3 / 0,5 / 0,7 — один и тот же отсев: во всех трёх `reranked=20`, `filtered=20`, `returned=0`, `rerank_gate.passed=false`, `best_rerank_score=0.188293`. Разного числа отброшенных и разного top-5 нет: порог 0,3 уже отсекает все 20 кандидатов.
2. q01 при 0,5 — ожидаемый факт потерян. `vector` даёт rank 1 `3d5a076c…` (`SequenceFlow > conditionExpression`, cosine 0,764466). `vector_filter` при 0,5: `reranked=20`, `filtered=17`, `returned=3` — `43510220…`, `baf48c45…`, `358747ae…` (все `process … > sequenceFlow`), ни в одном нет `protected String conditionExpression`; ожидаемый чанк `3d5a076c…` получил `rerank_score=0.059023` и отброшен. Уверенный ответ ломается.

Следствие для матрицы: `vector_filter` даёт recall@5 6/11 (structural) против 8/11 у `vector`; строка q06 и q01 `vector_filter` пустые/без факта. При этом `hybrid_rewrite` на том же q06 с английским rewrite находит ожидаемый чанк (см. S-rewrite, `rerank_score=0.996063`), то есть проблема именно в паре «русский запрос → cross-encoder» у варианта без rewrite, а не в загрузке модели.

## S-lexical — пройден

`ролик: да`. token set на `structural`, `fixed` не использовался.

| вопрос | vector | hybrid | прирост |
|---|---|---|---|
| t01 `getConditionExpression` | факт есть, rank 2 (`02b6e597…`, `SequenceFlow > SequenceFlow`) | факт есть, rank 1 (`02b6e597…`) | нет |
| t02 `FlowableException` | факта в top-5 нет | факт есть, rank 1 (`31a0dd5a…`, `Defining a process`) | есть |
| t03 `version 17` | факт есть, rank 1 (`04fae8e0…`, `Required software > JDK 17+`) | факт есть, rank 1 (`04fae8e0…`) | нет |

- у `hybrid` `per_channel` содержит и `dense`, и `lexical` (по 10 кандидатов в каждом), `quotas={'dense':10,'lexical':10}`; у `vector` — только `dense`, 20;
- порядок задаёт `rrf_score` (отдельное поле от `score`), у чисто лексического кандидата `score=null`, не BM25;
- `chunk_id`/`section` совпали с token set: t01 `02b6e597…`/`SequenceFlow > SequenceFlow`, t02 `31a0dd5a…`/`Defining a process`, t03 `04fae8e0…`/`Required software > JDK 17+`;
- на этом наборе лексика дала прирост на t02, на t01/t03 — не дала; это измеренный результат.

## S-rewrite — пройден

`ролик: да`. q06, `structural`.

- `hybrid` (без rewrite): `rewrite.used=false`, текст — исходный русский вопрос, 5 результатов, реранка нет.
- `hybrid_rewrite --rewrite off`: `used=false`, LLM не вызывался (`model=null`, `prompt_version=null`), пул 10, `reranked=10`, `filtered=10`, `returned=0`, gate `false`.
- `hybrid_rewrite --rewrite on`: `used=true`, `model=deepseek-flash`, `prompt_version=day23-rewrite/1`, `validation=true`, `rejected=false`, latency 2203 мс; 3 английские формулировки:
  1. `What determines the direction of transition between process elements?`
  2. `sequence flow direction between process elements Flowable`
  3. `Flowable transition direction between process elements`
- `on`: пул 18, `reranked=18`, `filtered=13`, `returned=5`, `rerank_gate.passed=true`, top-1 `e7930897…` (`Getting started: 10 minute tutorial > XML representation`, `rerank_score=0.996063`, `score=0.551002`, `rrf_score=0.031778`) — ожидаемый чанк q06 найден.
- A/B: одинаковые индекс, бюджет 20/5, порог 0,5, реранкер; `off` 0 результатов, `on` 5 — разница видна.
- один rewrite на вопрос: rewrite-журнал матрицы `data/day23/rewrite/p1-1.jsonl` — 13 строк на 13 вопросов, `forced=0`, `rejected=0`; в поиске один вызов; `vector`/`hybrid` rewrite не применяют.

## S-matrix — пройден

```
.\.venv\Scripts\python.exe -m app.day23_eval retrieval --run-id p1-1 --variant all --index all
```

- `data/day23/run/p1-1.jsonl` — 104 строки: 80 `main` + 24 `token`; `p1-1-ab.jsonl` — 26 строк (13×2); rewrite-лог — 13 строк;
- все 8 комбинаций `variant × index` по 13 строк: `vector`, `vector_filter`, `hybrid`, `hybrid_rewrite` × `fixed`, `structural`;
- 52 строки реранк-вариантов (26 `vector_filter` + 26 `hybrid_rewrite`); у `vector_filter` ровно по 20 пар, у `hybrid_rewrite` — 11–19 пар из-за дедупа RRF (см. замечание к S-report);
- во всех 104 строках `k_before=20`, `k_after=5`; квоты: 52×`{'dense':20}`, 52×`{'dense':10,'lexical':10}`; `rrf_k=60`, `weights` 1.0/1.0; `threshold=0.5` только у 52 реранк-строк;
- `per_channel` не смешан: `dense` — 26, `dense+rerank` — 26, `dense+lexical` — 26, `dense+lexical+rerank` — 26;
- `fixed`/`structural` не смешаны: 52 + 52; `corpus_hash=1b569b31d0cb…`, `index_hash` fixed `7697dd71e95b8e49`, structural `0c2bb20946f48125`;
- в строках нет `answer`/`usage`/`citations`; повторный `--run-id p1-1` завершился кодом 1 с «журнал уже существует» (файл не перезаписан);
- recall@5 по 11 неконтрольным (8 main + 3 token): `vector` 8/11 на обоих индексах; `vector_filter` fixed 8/11, structural 6/11; `hybrid` fixed 8/11, structural 9/11; `hybrid_rewrite` fixed 8/11, structural 9/11.

Прогон матрицы занял ~10 мин, вместе с A/B; 52 rerank-запроса основной матрицы уложились в ориентир, A/B добавлены отдельно.

## S-chunking — не пройден

`ролик: да`. Отчёт `learn/day-23/rag-eval.md` после S-matrix.

Что есть: раздел 7 «Chunking: `fixed` против `structural`», таблица при `k_after=5` с recall/мусором/`context chars`, вторая таблица при равном бюджете 3 000 символов, оговорка про 10 вопросов, отдельный абзац про день 22.

Числа отчёта (пересчитаны по журналу, совпадают):

| variant | fixed recall 3k | structural recall 3k | fixed мусор | structural мусор |
|---|---|---|---|---|
| vector | 6/8 | 6/8 | 0.778 | 0.904 |
| vector_filter | 6/8 | 8/8 | 0.795 | 0.859 |
| hybrid | 5/8 | 6/8 | 0.811 | 0.901 |
| hybrid_rewrite | 5/8 | 6/8 | 0.825 | 0.881 |

Провал: вывод §7.2 — «на равном бюджете 3 000 символов `fixed` не хуже по recall и не больше по мусору **на всех вариантах, где хватает данных**: победитель — `fixed`». Это неверно по собственной таблице: у `vector_filter`, `hybrid`, `hybrid_rewrite` `structural` выше по recall (8 против 6, 6 против 5), а по правилу «не хуже recall и не больше мусора» ни один индекс не доминирует. Доминирование `fixed` есть только у `vector` (6=6, мусор 0.778 < 0.904), то есть один вариант из четырёх, а не «все». Корректный вывод по заложенному правилу — «безусловного победителя нет». Вывод также остаётся в противоречии с §3.1 (structural hit@1 5/8 против 2/8, MRR 0.792 против 0.594), хотя абзац про день 22 в отчёте есть.

## S-report — пройден (с замечаниями)

`ролик: нет`. Отчёт `learn/day-23/rag-eval.md` (34 609 байт), числа сверены с `data/day23/run/p1-1.jsonl` и `p1-1-ab.jsonl`.

- §1: `run_id=p1-1`, `corpus_hash`, `index_hash` fixed/structural, модель `mmarco`, `max_length=384`, `batch=20`, `threads=8`, `t_rerank=0.5`, sensitivity 0,3/0,5/0,7, `k_before=20`/`k_after=5`, 52 rerank-запроса, RRF 60;
- §2: 80 строк основной таблицы; recall@20 и recall@5 — разные столбцы и разные числа (например, `vector` structural 8/8 → 6/8);
- §3.2/3.4: 24 token-строки; §3.3 — контроли q09/q10 с `false_accept`;
- §4: A/B 52 строки (26 переписанных в основной + 26 исходных в `-ab`), rewrite-журнал: 13 запросов, медиана 1336 мс, max 1573 мс, токены 2977/2064/5041, отклонено 0;
- §5: sensitivity 0,3/0,5/0,7 по закэшированным score, 0,5 — основная; повторного реранка нет;
- §6: типы по обоим индексам; §7: chunking; §8: latency на машине прогона; §9: ограничения;
- `garbage rate` считается от returned; выводы помечены «на этом наборе»; отчёт не перезаписан другим `run_id`.

Замечания (не меняют статус, но просят правки отчёта):

1. §1 печатает `torch = None, transformers = None`, хотя в журнале у реранк-строк `torch=2.15.0`, `transformers=5.22.2`: `render_report` берёт `reranker` из первой `ok`-строки (это `vector`, без реранкера), а не из первой реранк-строки.
2. §1 утверждает «каждый — 20 пар»; у `hybrid_rewrite` из-за дедупа RRF пул 11–19, фактически 419 пар на 26 строк вместо 520; у `vector_filter` — ровно 20. Всего 939 пар, а не 1040. Это расхождение с формулировкой ТЗ §4/§9, а не с таблицами отчёта.
3. §8 max 11901 мс у `vector_filter`/`fixed` включает загрузку модели 9053 мс (первая строка), хотя §1 говорит, что загрузка в бюджет строки не входит.

## S-endtoend — пройден

`ролик: да`. Сервер: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.

Без варианта (`mode=rag`):

- HTTP 200; `retrieval.strategy=structural`, `retrieval.threshold=0.3`, `retrieval.top1=0.776759`; `decision=answer`; `sources.Count=2`; ответ 615 символов; `variant` пустой (baseline дня 22).

С `retrieval_variant=hybrid_rewrite`:

- HTTP 200; `retrieval.variant=hybrid_rewrite`, `strategy=day23`, `k_before=20`, `k_after=5`, `threshold=0.5`;
- `rerank_gate.passed=true`, `best_rerank_score=0.994287`; `decision=answer`; `sources.Count=5`;
- `per_channel`: `dense` 10, `lexical` 10, `rerank` 16;
- `results[0]`: `chunk_id=02b6e597…`, `score=0.67394` (cosine), `rrf_score=0.032002`, `rerank_score=0.994287` — три поля не подменяют друг друга;
- `sources[0].chunk_id=02b6e597…` (непустой); ошибок нет; `hybrid_rewrite` не подменён baseline.

`GET /rag` → 200; в разметке `#modeRag` отмечен по умолчанию, подсказка «Поиск: structural, k=5, порог из манифеста»; выбора `retrieval_variant` на странице нет (вариант включается явно через API, как в ТЗ). Браузерный рантайм не запускался.

## S-reranker-unavailable — пройден

`ролик: нет`. Окружение сценария: `HF_HOME=%TEMP%\day23-empty-hf`, `TRANSFORMERS_OFFLINE=1`, `HF_HUB_OFFLINE=1`; после сценария переменные убраны (каждый вызов — отдельный процесс PowerShell).

q01 на `structural`:

- `vector_filter`: `ok=false`, `error_kind=reranker_unavailable`, `results=[]`, `k_before=20`, `k_after=5`; код выхода 0, не 500; heuristic-выдачи нет;
- `vector`: `ok=true`, 5 результатов;
- `hybrid`: `ok=true`, 5 результатов.

То есть отказ модели возвращается конвертом, а dense/hybrid продолжают работать.

## S-openrepo — пройден

`ролик: нет`.

- `README.md` есть: setup, `pip install -r requirements.txt`, скачивание модели/HF cache, `lexical-build`, `retrieval`, `report`, `/rag` с `hybrid_rewrite`, где отчёт; модель `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, лицензия Apache-2.0, model card, `HF_HOME`, `day23_eval` — все строки найдены;
- `.gitignore`: `data/day23/`, `.cache/huggingface/`, `**/huggingface/`, `*.safetensors`; веса и журналы не попадают в git;
- `git ls-files` не содержит `*.safetensors`, `*.bin`, `huggingface`, `cache`;
- `git diff -- requirements.txt` пуст; `sentence-transformers` не установлен и не добавлен;
- `git status data/day21 data/day22` пуст;
- `git status --short`: изменения только ожидаемые — правки `app/api/routes/rag.py`, `app/api/schemas.py`, `app/config.py`, `app/rag.py`, `app/day22_routing_index.py`, `.gitignore`; новые `app/day23_*.py`, `tests/test_day23_*.py`, `README.md`, `learn/day-23/`; входы P2 (`app/retrieval/`, `learn/routing-v2/`, `tests/test_retrieval.py`), `.tmp/`, `data/memory/profiles/` были в дереве до прогона. Секретов и журналов дня 23 в status нет; `data/day23/` игнорируется.

## S-tests — пройден

```
.\.venv\Scripts\python.exe -m pytest -m "not live" -q
```

Результат: `348 passed, 3 deselected, 2 subtests passed in 55.90s`, код 0. Существующие 276 = 348 − 72 (тесты дня 23) — не сломаны.

Целевой прогон:

```
.\.venv\Scripts\python.exe -m pytest tests/test_day23_lexical.py tests/test_day23_rerank.py tests/test_day23_rewrite.py tests/test_day23_retrieval.py tests/test_day23_eval.py tests/test_day23_integration.py -m "not live" -q
```

`72 passed in 2.76s`.

- live-тесты отдельным маркером: `pytest -m live --collect-only` — 3 теста, ни один не входит в non-live;
- live-проверка реранкера: `rerank-check --pairs 20 --local-only` — код 0, 20 пар, `score_ms=9692`, `load_ms=7513`, `max_tokens=381`, `truncated=0`, `model=mmarco`, `max_length=384`, `batch=20`, `threads=8`, `device=cpu`;
- `sentence_transformers`/`langchain`/`tiktoken` в `app/day23_*.py`, `app/rag.py` — 0 совпадений;
- `git status data/day21 data/day22` пуст; `requirements.txt` не изменён.

## Не делал и не видел

- Ролик не записывал: роль тестировщика, `ролик: да` — только проверка кадровых фактов через CLI/API.
- `app/retrieval/*` (P2) не запускал и не тестировал; P2-сценариев нет.
- `fixed` вне S-matrix не использовал (S-rerank, S-lexical, S-rewrite, S-reranker-unavailable — `structural`).
- Браузерный UI `/rag` не открывал; проверены HTTP 200 и разметка страницы.
- Модель скачивал сам: `snapshot_download` в этой песочнице зависал на xet (запись в `C:\Users\<user>\.cache\huggingface\xet` запрещена), веса докачаны прямым HTTP в `data/day23/hf-cache`; после этого `rerank-check --local-only` и все live-прогоны прошли. Это ограничение окружения, а не дефект P1; README-команда скачивания сама по себе корректна.

## Файлы прогона

- `data/day23/lexical.sqlite3`
- `data/day23/run/p1-1.jsonl`, `data/day23/run/p1-1-ab.jsonl`
- `data/day23/rewrite/p1-1.jsonl`
- `learn/day-23/rag-eval.md`
- `data/day23/hf-cache/` (веса, gitignore)

## Повторный прогон fix-1

Роль: тестировщик (повторный прогон). Статус: test. Дата: 2026-12-05. Проверялись только сценарии из `learn/day-23/fix-1.md`: S-rerank, S-rewrite, S-chunking, S-report, S-matrix, S-endtoend, S-reranker-unavailable, S-tests. Сценарии, ТЗ и код не правились; `fix-1.md` и `review.md` не менялись. Прогон fix-1 — `p1-2` (`data/day23/run/p1-2.jsonl`, `p1-2-ab.jsonl`, `data/day23/rewrite/p1-2.jsonl`), отчёт `learn/day-23/rag-eval.md`. Код в `p1-2` финальный: `day23_rerank.py` 22:59, `day23_retrieval.py` 23:00, `day23_rewrite.py` 23:03, `day23_eval.py` 23:08, журнал — 23:12.

| Сценарий | Статус после fix-1 | След |
|---|---|---|
| S-rerank | пройден | q01 при 0,5: `3d5a076c` rank 2, `0.951305`, gate `passed=true`; q06 0,3/0,5/0,7 — разные `below_threshold` (13/1/14) и разный top-5, на 0,3 не все 20 отброшены |
| S-rewrite | пройден | `off` — исходный запрос (`rerank_query_source=original`), 0 результатов; `on` — rewrite, 5 результатов, q06-чанк rank 1; A/B виден |
| S-chunking | пройден | §7.2: «безусловного победителя нет»; `fixed` доминирует только на `vector`, остальные `mixed`; согласовано с таблицей 3 000 |
| S-report | пройден | §1 `torch=2.15.0`, `transformers=5.22.2`, `max_length=384`, batch 20, threads 8; фактические 520/416/936 пар; §8 forward max 2 551 мс, загрузка 9 245 мс отдельно; отчёт воспроизведён байт-в-байт |
| S-matrix | пройден | `p1-2`: 104 строки (80+24), `p1-2-ab` 26, rewrite-лог 13; 4×2×13; 52 rerank-строки; повторный `run-id` — ошибка |
| S-endtoend | пройден | default — `structural`, `answer`, 1 источник; `hybrid_rewrite` — `k_before=20`, `k_after=5`, `threshold=0.5`, gate `passed=true`, `answer`, 5 источников, `score`/`rrf_score`/`rerank_score` раздельно |
| S-reranker-unavailable | пройден | `vector_filter`: `ok=false`, `reranker_unavailable`, 0 результатов; `vector`/`hybrid`: `ok=true` |
| S-tests | пройден | `359 passed, 3 deselected`; day23 — `83 passed`; 276 существующих = 359 − 83; live — 3 теста отдельным маркером; импортов нет |

ИТОГ повторного прогона: 8 из 8.

### S-rerank — пройден

`ролик: да`. CLI `search`, `structural`, q01 и q06; модель из `data/day23/hf-cache`.

- q01 `vector`: 5 результатов, ожидаемый `3d5a076c` (`SequenceFlow > conditionExpression`) rank 1.
- q01 `vector_filter` при 0,5: пул 20, `reranked=20`, `returned=5`, `rerank_gate.passed=true`, `best_rerank_score=0.954842`; `3d5a076c` rank 2, `rerank_score=0.951305`. Ожидаемая строка `protected String conditionExpression` в top-5 есть, факт не потерян. `rerank_query_source=translation`, английский `rerank_query` в конверте.
- q06 `vector`: 5 результатов, пул 20, без реранкера.
- q06 `vector_filter` (каждый вызов — отдельный перевод, поэтому score между порогами не монотонны; sensitivity считается по закэшированным score `p1-2`):
  - 0,3: `returned=5`, `best=0.965588`, `below_threshold=13`, `out_of_top_k=2`;
  - 0,5: `returned=5`, `best=0.997058`, `below_threshold=1`, `out_of_top_k=14`;
  - 0,7: `returned=5`, `best=0.977646`, `below_threshold=14`, `out_of_top_k=1`.
  Top-5 при 0,3/0,5/0,7 разный (меняется 5-е место и порядок), на 0,3 не все 20 отброшены. Общая длина `filtered` равна 15 при всех порогах, потому что возвращается ровно 5; различается число отброшенных именно порогом.
- q06 `hybrid_rewrite` (`--rewrite on`): ожидаемый `e7930897` rank 1, `rerank_score=0.792719`, gate `passed=true`; в `p1-2` structural — `0.987785`, fixed — `0.790515`. Значение 0,996 из `p1-1` не воспроизводится точно из-за другого текста rewrite, но ожидаемый чанк находится и score выше 0,5.
- В одном вызове q06 при 0,7 LLM вернул невалидный JSON: конверт `ok=false`, `error_kind=rewrite_unavailable`, без подстановки русского запроса и без heuristic-fallback; повторный вызов прошёл. Это подтверждает требование об явной ошибке.
- 52 rerank-строки в `p1-2`; forward `rerank_score_ms` 1 488–2 551 мс, загрузка 9 245 мс только в первой строке.

### S-rewrite — пройден

`ролик: да`. q06, `structural`.

- `hybrid` (без rewrite): `rewrite.used=false`, исходный русский вопрос, пул 10, 5 результатов, реранка нет.
- `hybrid_rewrite --rewrite off`: `used=false`, LLM не вызывался (`model=null`), `rerank_query` — исходный русский, `rerank_query_source=original`, пул 10, `reranked=10`, `returned=0`, gate `passed=false`, `best=0.045103`.
- `hybrid_rewrite --rewrite on`: `used=true`, `model=deepseek-flash`, `validation=true`, `rerank_query_source=rewrite`, пул 18, `reranked=18`, `returned=5`, gate `passed=true`, `best=0.792719`; top-1 `e7930897` (ожидаемый q06-чанк).
- A/B original/rewritten: одинаковые индекс, бюджет 20/5, порог 0,5, реранкер; `off` 0 результатов, `on` 5. Один rewrite на вопрос; rewrite-лог `p1-2` — 13 строк, `rejected=0`, `forced=0`; `vector`/`hybrid` rewrite не применяют.

### S-chunking — пройден

`ролик: да`. Отчёт §7 после `p1-2`.

- §7.1 (k=5) и таблица равного бюджета 3 000 символов на месте, `context chars` есть.
- Классы по правилу «recall ≥ и мусор ≤»: `vector` — fixed (6/8 = 6/8, мусор 0,778 < 0,904); `vector_filter` — mixed (5/8 против 8/8, мусор 0,837 против 0,891); `hybrid` — mixed (5/8 против 6/8, 0,811 против 0,901); `hybrid_rewrite` — mixed (6/8 против 7/8, 0,800 против 0,895).
- §7.2: «безусловного победителя нет: `fixed` доминирует на `vector`; mixed на `vector_filter`, `hybrid`, `hybrid_rewrite`» — согласовано с таблицей. Fixed не выигрывает за счёт длины чанков.
- Числа recall/мусора/context chars отличаются от `p1-1` (например, `vector_filter` structural 8/8 вместо 6/8), потому что fix-1 изменил score q01/q06; это ожидаемо по `review.md` §5.4, verdict следует правилу, а не старому выводу.

### S-report — пройден

`ролик: нет`. Отчёт `learn/day-23/rag-eval.md` пересобран из `p1-2`; хэш до и после `report --run-id p1-2` совпал (байт-в-байт).

- §1: `run_id=p1-2`, `torch=2.15.0`, `transformers=5.22.2`, `max_length=384`, batch 20, threads 8, device cpu, cache `data/day23/hf-cache`; не `None`.
- §1 пары: 520 у `vector_filter` (26 строк, 20–20), 416 у `hybrid_rewrite` (26 строк, 11–20), всего 936; «каждый — 20» и 1040 не утверждаются. Числа отличаются от 939/419 из `fix-1.md` (это `p1-1`): в `p1-2` другой текст rewrite и другой пул после дедупа RRF; отчёт показывает фактические.
- §8: forward `rerank_score_ms` median/max — `vector_filter` fixed 2 234/2 496, structural 2 084/2 551; `hybrid_rewrite` fixed 1 488/2 093, structural 1 256/2 082; загрузка `rerank_load_ms` max 9 245 показана отдельной строкой, в forward не входит.
- 80 строк основной таблицы, 24 token, A/B 52, sensitivity 0,3/0,5/0,7, ограничения — на месте; числа сходятся с `p1-2.jsonl`.

### S-matrix — пройден

Проверен журнал fix-1 `p1-2`; полный `retrieval` заново не запускался (журнал уже существует, повторный `run-id` — ошибка). Структура:

- `p1-2.jsonl` — 104 строки (80 main + 24 token), `p1-2-ab.jsonl` — 26, rewrite-лог — 13;
- все 8 комбинаций 4 варианта × 2 индекса по 13 строк;
- 52 rerank-строки, у всех `threshold=0.5`; `k_before=20`, `k_after=5` во всех 104; квоты 52×20 dense и 52×10+10;
- `per_channel`: 26 dense, 26 dense+rerank, 26 dense+lexical, 26 dense+lexical+rerank; `fixed`/`structural` не смешаны;
- `rerank_query` заполнен во всех 52 rerank-строках, источники: 26 `translation`, 26 `rewrite`; для одного qid `rerank_query` одинаков на обоих индексах — перевод/rewrite считается один раз на вопрос, не на индекс;
- `rerank_score_ms`/`rerank_load_ms` есть во всех 52 rerank-строках;
- `score` не равен `rerank_score` ни в одной строке; `answer`/`usage`/`citations` в журнале нет;
- `corpus_hash` один, `index_hash` fixed/structural разные; повторный `retrieval --run-id p1-2` завершился кодом 1 («журнал уже существует»);
- повторная генерация отчёта из этого журнала дала тот же файл.

### S-endtoend — пройден

`ролик: да`. Сервер поднят на `127.0.0.1:8000`, запросы через Python `httpx`.

- default (`mode=rag`): HTTP 200, `retrieval.strategy=structural`, `variant` пуст, `decision=answer`, 1 источник.
- `retrieval_variant=hybrid_rewrite`: HTTP 200, `variant=hybrid_rewrite`, `strategy=day23`, `k_before=20`, `k_after=5`, `threshold=0.5`; gate `passed=true`, `best_rerank_score=0.991293`; `decision=answer`, 5 источников; `per_channel`: dense 10, lexical 10, rerank 16.
- `results[0]`: `3d5a076c`, `score=0.798279` (cosine), `rrf_score=0.031778`, `rerank_score=0.991293` — поля не подменяют друг друга; `sources[0].chunk_id` непустой.
- `GET /rag` — 200; `#modeRag` отмечен по умолчанию, подсказка про structural; `retrieval_variant` на странице нет. Браузерный рантайм не запускался.

### S-reranker-unavailable — пройден

`ролик: нет`. `HF_HOME=%TEMP%\day23-empty-hf-tt`, `TRANSFORMERS_OFFLINE=1`, `HF_HUB_OFFLINE=1`; после сценария переменные убраны (отдельные процессы).

- `vector_filter`: `ok=false`, `error_kind=reranker_unavailable`, `results=[]`, `k_before=20`, `k_after=5`; код выхода 0, heuristic-выдачи нет.
- `vector`: `ok=true`, 5 результатов; `hybrid`: `ok=true`, 5 результатов.
- `vector_filter` в offline-окружении успел вызвать перевод, но упал именно на модели; ошибка явная, не 500.

### S-tests — пройден

```
.\.venv\Scripts\python.exe -m pytest -m "not live" -q
```
`359 passed, 3 deselected, 2 subtests passed in 29.22s`, код 0. Существующие 276 = 359 − 83 (тесты дня 23) не сломаны.

Целевой прогон day23 (6 файлов) — `83 passed in 1.02s`. `pytest -m live --collect-only -q` — `3/362 tests collected (359 deselected)`, live отдельным маркером. `sentence_transformers`/`langchain`/`tiktoken` в `app/day23_*.py`, `app/rag.py` — 0 совпадений; `git diff -- requirements.txt` пуст; `git status data/day21 data/day22` пуст; код, сценарии и ТЗ не правились.

### Не делал и не видел

- Полный `retrieval --variant all --index all` заново не запускал: проверен журнал fix-1 `p1-2`, его структура и повторная генерация отчёта.
- Ролик не записывал; `S-openrepo` и `S-questions` в повторный прогон не входили и не перепроверялись.
- `rerank-check` live повторно не запускал; live-проверка реранкера подтверждена строками `p1-2` и живыми `search`/end-to-end.
- Браузерный UI `/rag` не открывал (только HTTP 200 и разметка).
- Изменён только `learn/day-23/protocol.md`.
