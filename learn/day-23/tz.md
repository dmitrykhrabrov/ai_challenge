# ТЗ day-23 (P1 MVP)

Постановка — `postanovka.md`, текст дня — `assignment.md`, требования — `requirements.md` (`согласовано: да`). P1 — задание дня 23 и ролик для открытого репозитория. P2 (архитектурное ядро) — отдельная ветка, в открытый репозиторий не коммитится и в приёмку P1 не входит; P1-код не зависит от P2.

P1: 4 варианта (`vector`, `vector_filter`, `hybrid`, `hybrid_rewrite`), 2 версии индекса (`fixed`, `structural`), 10 утверждённых вопросов + token set, cross-encoder `mmarco`, FTS5/BM25, rewrite, 80+24 строки, 52 rerank-запроса, sensitivity 0,3/0,5/0,7, таблица и ролик.

## 1. Модули и команды

| Модуль | Ответственность |
|---|---|
| `app/day23_lexical.py` | FTS5-индекс из JSON-чанков, BM25-запрос, дедуп |
| `app/day23_rerank.py` | загрузка mmarco cross-encoder, batch-скор, sigmoid, таймауты, кэш |
| `app/day23_rewrite.py` | LLM rewrite, промпт, валидация токенов, rewrite-лог |
| `app/day23_retrieval.py` | dense-пул, RRF, варианты, порог/топ-K, конверт |
| `app/day23_eval.py` | CLI `lexical-build`, `retrieval`, `search`, `rerank-check`, `report` |
| `app/rag.py` | `retrieval_variant` в `ask_rag`, score/decide-контракт, аддитивные поля |
| `app/api/schemas.py` | `RagAskRequest`, `RagRetrieval`: `retrieval_variant` |
| `app/api/routes/rag.py` | передаёт `retrieval_variant` в `ask_rag` |
| `app/config.py` | `DAY23_*` параметры: k, порог, batch, threads, timeout, модель |

`app/day21_search.py`, `app/day21_index.py`, `app/day22_routing_*`, `app/day22_rag_eval.py`, `app/static/rag.html` не ломаются. `search_documents` остаётся с прежним контрактом; пул 20 — новый `search_pool`, `search_candidates` не расширяется (он режет k до 10). `transformers` и `torch` уже в `requirements.txt`; `sentence-transformers` не добавляется.

Команды (из корня, PowerShell, `.venv` создан):

```
.\.venv\Scripts\python.exe -m app.day23_eval lexical-build
.\.venv\Scripts\python.exe -m app.day23_eval retrieval --run-id <id> --variant all --index all
.\.venv\Scripts\python.exe -m app.day23_eval retrieval --run-id <id> --variant vector_filter --index structural
.\.venv\Scripts\python.exe -m app.day23_eval search --query "<вопрос>" --variant vector --index structural --json
.\.venv\Scripts\python.exe -m app.day23_eval search --query "<вопрос>" --variant vector_filter --index structural --threshold 0.5 --json
.\.venv\Scripts\python.exe -m app.day23_eval search --query "<вопрос>" --variant hybrid --index structural --json
.\.venv\Scripts\python.exe -m app.day23_eval search --query "<вопрос>" --variant hybrid_rewrite --index structural --json
.\.venv\Scripts\python.exe -m app.day23_eval search --query "<вопрос>" --variant hybrid_rewrite --index structural --rewrite off --json
.\.venv\Scripts\python.exe -m app.day23_eval rerank-check --pairs 20
.\.venv\Scripts\python.exe -m app.day23_eval report --run-id <id>
```

`retrieval` с `--variant all --index all` делает 10+3 вопроса ×4×2 = 104 строки и A/B; `--variant`/`--index` сужают. `search` — один запрос, без записи журнала (stdout JSON, диагностика в stderr). `report` пересчитывает sensitivity 0,3/0,5/0,7 по закэшированным score и пишет `learn/day-23/rag-eval.md`. `rerank-check` — live-проверка модели/латентности, в non-live тесты не входит.

## 2. Индексы и lexical-build

Используются `data/day21` `fixed` (127 чанков) и `structural` (223); корпус, эмбеддер, JSON-индексы и `chunk_id` не меняются. `ast_java` не входит.

`lexical-build` читает `data/day21/indexes/fixed.json` и `structural.json`, пишет `data/day23/lexical.sqlite3`. Для каждой версии — отдельная FTS5-таблица (`chunks_fixed`, `chunks_structural`) с колонками `chunk_id UNINDEXED`, `doc_id`, `source`, `title`, `section`, `kind`, `text`. Токенизатор `unicode61 tokenchars '_.'`. Покрытие — все чанки версии, `chunk_id` уникален, дублей нет. Повторная сборка пересоздаёт только `data/day23/lexical.sqlite3`; `data/day21` read-only.

## 3. Варианты и бюджет

| variant | first stage | second stage | k_before | k_after |
|---|---|---|---|---|
| `vector` | dense top-20 | нет | 20 dense | 5 |
| `vector_filter` | dense top-20 | cross-encoder + порог | 20 dense | 5 |
| `hybrid` | dense 10 + lexical 10, RRF | нет | 10+10 | 5 |
| `hybrid_rewrite` | rewrite + dense 10 + lexical 10, RRF | cross-encoder + порог | 10+10 | 5 |

`k_before=20` — общий бюджет; квоты 20 dense или 10+10; сумма 20; backfill off. `k_after=5`; если после порога меньше, пустые слоты не добиваются. Dense-пул берётся без порога 0,30 (`search_pool`, Qdrant `limit=20`); `search_documents` не меняется. RRF: `Σ 1/(60+rank)`, rank с 1, дедуп по `chunk_id`, tie-break по `chunk_id`.

Демо/приёмка: S-lexical, S-rerank, S-rewrite, S-reranker-unavailable используют `structural`; `fixed` — только S-matrix (104 строки). CLI `--index` поддерживает оба, но вне матрицы `fixed` в сценариях не используется.

## 4. Cross-encoder реранк

Модель: `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, лицензия Apache-2.0, model card `https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`. Реализация: `transformers` `AutoTokenizer` + `AutoModelForSequenceClassification`, `torch`, CPU, `model.eval()`, `torch.inference_mode()`; `sentence-transformers` не используется. Версии `torch`/`transformers` логируются.

Вход реранкера — английский `rerank_query`, а не исходный русский вопрос: `hybrid_rewrite` использует свой rewrite, `vector_filter` — перевод/rewrite только для реранкера (dense-поиск остаётся по исходному запросу). Перевод кэшируется на вопрос и переиспользуется с `hybrid_rewrite`, если он есть; не более одного вызова на вопрос, не на индекс. Пассаж — `title | section\n text` (контекст короткого чанка). `rerank_query`/`rerank_query_source` — в ответ и журнал; `rewrite.used` относится только к retrieval-rewrite. Это решение fix-1; без английского входа q01/q06 дают ложные низкие score.

Параметры:

- `max_length=384` (256 может обрезать fixed; 384 — компромисс). `truncated` и фактическая длина — в журнал.
- `batch=20` — один batch на 20 кандидатов; если кандидатов меньше, batch меньше.
- `threads=min(8, os.cpu_count() or 1)`; `torch.set_num_threads(threads)`; фактическое значение логируется.
- `t_rerank=0.5` по `sigmoid(logit)`; sensitivity 0,3/0,5/0,7 по закэшированным score; 0,5 — основная таблица.
- Timeout: загрузка/скачивание 300 с; один rerank-запрос (20 пар) 60 с. Превышение/ошибка/OOM → `RerankerUnavailable`.
- HF cache (`HF_HOME`/`TRANSFORMERS_CACHE`), путь логируется; веса/кэш не в git; `local_files_only` для тестов; live-скачивание — только `rerank-check`/live-маркер.
- Latency: 20 пар при 256 ~2–3,6 с; при 384 ≤~1,5×; 52 rerank-запроса — минуты, ориентир ≤10 мин после загрузки; A/B добавляет до 26 вызовов, ориентир ≤15 мин. Числа — ориентиры, фактическая latency измеряется на машине прогона и пишется в журнал/отчёт.

Порядок: для `vector_filter`/`hybrid_rewrite` берутся все кандидаты пула (до 20; у `hybrid_rewrite` после дедупа RRF фактически 11–19), считаются пары, sigmoid, сортировка по score, отбрасывание `< t_rerank`, top-5. `rerank_score` каждого кандидата хранится в журнале для sensitivity; повторный реранк для 0,3/0,7 не запускается. `vector`/`hybrid` реранк не вызывают. При `RerankerUnavailable` — `ok:false`, `error_kind="reranker_unavailable"`, результаты пусты; тихого fallback на heuristic нет; `vector`/`hybrid`/baseline работают.

## 5. Лексический канал

FTS5 по чанкам; `bm25(chunks)` FTS5, сортировка по возрастанию (значения отрицательные); top-10; дедуп по `chunk_id`. MATCH: каждый термин в кавычках, `OR`; точные идентификаторы/фразы — как фраза; `AND` — только диагностика. `unicode61 tokenchars '_.'`: `camelCase` — один токен, `_`/`.` — часть токена, регистр не важен. Пустой/битый запрос — `invalid_query`; нет таблицы — `lexical_unavailable`.

Слияние — RRF, не сумма score. Лексическая квота 10, dense 10. Если лексика пуста, `hybrid`/`hybrid_rewrite` работают на dense, `partial=true`; ошибка индекса — `ok:false`, без тихого dense-only.

## 6. Query rewrite

`rewrite_query(question, ...)` — один вызов существующего DeepSeek-клиента, `temperature=0`, JSON-список 1–3 строк. Промпт: перевести на английский; сохранить идентификаторы, URL, версии, имена исключений/коды; не отвечать; не выдумывать классы. `prompt_version`, модель, usage, latency — в rewrite-лог.

Валидация: каждый латинский/версионный токен исходника есть хотя бы в одном rewrite; иначе токен добавляется или rewrite отклоняется с fallback на исходный (`rewrite_rejected=true`, причина). Выдуманные имена — отклонить/fallback. Один rewrite на вопрос переиспользуется для обоих индексов и каналов; повторный rewrite на индекс запрещён. `hybrid_rewrite` использует rewrite для retrieval и реранкера; `vector`/`hybrid` — исходный запрос; `vector_filter` — исходный dense-запрос, но английский перевод/rewrite для реранкера (это не retrieval-rewrite). При недоступности LLM — `rewrite_unavailable` для `hybrid_rewrite`/реранкера `vector_filter`, без тихого fallback; `vector`/`hybrid`/baseline работают.

## 7. Поиск и интеграция

`search_pool(query, *, index_version, limit=20) -> dict` — новый dense-пул без порога 0,30: Qdrant `limit=20`, возвращает кандидатов с `chunk_id`, `score` (cosine), метаданными. `search_candidates` не расширяется (он режет `k` до 10) и не используется для пула.

`search_variant(query, *, variant, index_version, k_before=20, k_after=5, threshold=0.5, rewrite="auto", ...) -> dict`:

- `rewrite="auto"` — on для `hybrid_rewrite`, off для остальных; `on/off` — явный A/B.
- dense-пул 20 (`search_pool`); lexical 10; RRF; реранк/порог; top-5.
- Конверт: `ok`, `variant`, `index_version`, `k_before`, `k_after`, `quotas`, `threshold`, `reranker` (model/max_length/batch/threads/device), `rewrite` (used/text/validation), `rerank_query`/`rerank_query_source`, `pool`, `reranked`, `filtered`, `per_channel`, `results`, `error_kind`, `latency_ms`.
- `per_channel`: map `dense`/`lexical` — кандидаты, `rank`, `score` (cosine/BM25), `chunk_id`; для `vector`/`vector_filter` — только `dense`; для `hybrid`/`hybrid_rewrite` — оба; после реранка — `rerank` список с `rerank_score`/`passed`.
- `results[].score` — cosine лучшего dense-канала для этого чанка, не RRF и не rerank; для чисто лексического кандидата без dense — `null` (не 0 и не BM25). `rrf_score` — отдельное поле fused-ранга; `rerank_score` — отдельное поле sigmoid cross-encoder (null, если реранка не было). Смешивать их в `score` запрещено.
- `rerank_gate`: `threshold`, `passed` (есть ли результаты, прошедшие порог), `best_rerank_score`; для вариантов без реранка — `null`.
- Ошибки: `invalid_query`, `invalid_variant`, `invalid_index`, `embedding_unavailable`, `index_unavailable`, `lexical_unavailable`, `reranker_unavailable`, `rewrite_unavailable`, `search_timeout`, `search_failed`. Ошибки — конверт, не 500.

`app/api/schemas.py`: `RagAskRequest` получает `retrieval_variant: str | None`, `RagRetrieval` — `variant`, `per_channel`, `rerank_gate`; `app/api/routes/rag.py` передаёт `retrieval_variant` в `ask_rag` и возвращает аддитивные поля. Неизвестный вариант — 422/`invalid_variant` по текущему стилю API, без тихого fallback.

`ask_rag(prompt, mode, retrieval_variant=...)`: без варианта — день 22 (`structural`, `search_documents`, `k=5`); с вариантом — `search_variant`; реранк/порог до `build_context`; `apply_citations` не меняется. `decide()` для реранк-вариантов (`vector_filter`/`hybrid_rewrite`) опирается на `rerank_gate.passed`, а не на низкий cosine: если порог пройден и есть цитаты — `answer`; если порог не пройден — `not_found`; если порог пройден, но цитат нет — `uncertain` по цитатам, не по cosine; `uncertain` из-за `top1 < UNCERTAIN_TOP1` для реранк-варианта запрещён. Для `vector`/`hybrid`/baseline поведение `decide` прежнее. `/rag` default structural; `hybrid_rewrite` — явный вариант. `search_documents` не меняется; пул 20 — только `search_pool`.

## 8. Вопросы

Основной набор — `q01`–`q10` из `learn/day-22/eval-questions.md` дословно; 8 факт + 2 контроля; файл read-only. Машиночитаемый файл — `learn/day-23/eval-questions.jsonl`, 13 строк: q01–q10 (`set=main`) + t01–t03 (`set=token`); q09/q10 — `control=true`. Token set — 3 строки:

| id | вопрос | тип | ожидаемые строки | source | section |
|---|---|---|---|---|---|
| t01 | Что возвращает метод getConditionExpression в SequenceFlow? | java/function | `public String getConditionExpression` | `modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java` | `SequenceFlow > SequenceFlow` |
| t02 | Какое исключение бросает Flowable, если generated ID слишком длинный? | error/exception | `FlowableException` | `docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md` | `Defining a process` |
| t03 | Какая минимальная версия JDK требуется для Flowable? | version | `version 17` | `docs/docusaurus/docs/oss-introduction.md` | `Required software > JDK 17+` |

Token set не входит в основной recall; прогоняется на 4×2; `source`/`section`/ожидания проверяются до прогона. `8.0.0` в чанках нет (только манифест) — вопрос о версии Flowable не RAG; t03 использует JDK 17.

## 9. Матрица, журнал, отчёт

- Основная: 10×4×2 = 80 строк; token: 3×4×2 = 24; всего 104.
- Rerank: V2 26 + V4 26 = 52 запроса; до 20 пар (после дедупа RRF у `hybrid_rewrite` фактически 11–19), batch 20; A/B original — до 26 дополнительных; фактические пары — в журнале и отчёте.
- Rewrite A/B: 13×2×2 = 52 строки; переписанные входят в V4, исходные — контроль; отдельная таблица.
- Sensitivity: 0,3/0,5/0,7 по закэшированным score; 52 rerank не повторяются; 0,5 — основная, 0,3/0,7 — отдельная таблица.
- Журнал `data/day23/run/<run_id>.jsonl` (104 строки): `run_id`, `ts`, `qid`, `set`, `type`, `variant`, `index_version`, `k_before`, `k_after`, `quotas`, `threshold`, `reranker{model,max_length,batch,threads,device,truncated}`, `rerank_query`, `rerank_query_source`, `rerank_scores` (до 20 пар), `per_channel`, `rerank_gate`, `rrf_k`, `weights`, `rewrite`, `pool`, `reranked`, `filtered`, `results`, `garbage`, `empty`, `false_accept`, `context_chars`, `duplicates`, `neighbors`, `latency_ms`, `rerank_score_ms`, `rerank_load_ms`, `corpus_hash`, `index_hash`. Журнал неизменяемый; повторный `run_id` — ошибка; без `answer`/`usage`/`citations`.
- A/B original — отдельный `data/day23/run/<run_id>-ab.jsonl`, 26 строк (13×2); переписанные V4 — в основном журнале; таблица A/B 52 строки собирается из обоих.
- Rewrite-лог `data/day23/rewrite/<run_id>.jsonl`: исходный/переписанный, модель, prompt_version, валидация, fallback, latency/usage.
- Отчёт `learn/day-23/rag-eval.md`: параметры, 80 строк, token 24, A/B, sensitivity, типы, fixed/structural, мусор, context chars, latency на машине прогона, ограничения; числа пересчитаны по журналу; вывод «на этом наборе».
- Метрики: `recall@k_before/after`, `hit@1`, MRR, `garbage@k`/rate/chars, `empty`, `false_accept`, дубли, соседи, context chars; controls — любой непустой чанк мусор; q08 relevant — чанк с любой ожидаемой строкой, отсутствие второго — промах, не мусор.

## 10. Открытый репозиторий

- README: setup, `pip install -r requirements.txt`, скачивание модели/HF cache, `lexical-build`, `retrieval`, `report`, запуск `/rag` с `hybrid_rewrite`, где отчёт; модель/лицензия Apache-2.0/атрибуция.
- `.gitignore`: HF cache/веса, `data/day23/run/*.jsonl`, `data/day23/rewrite/*.jsonl`, локальные кэши; веса/кэш не в git.
- Проверка `git status`: только ожидаемые файлы; `requirements.txt` не изменён; `sentence-transformers` не установлен; `git status data/day21 data/day22` пуст.
- `DEFAULT_SYSTEM`/SHA не меняются; `/rag` default structural; `hybrid_rewrite` — явный вариант.

## 11. Тесты

- `tests/test_day23_lexical.py`: покрытие FTS5 всеми чанками fixed/structural; `chunk_id`; BM25/токенизатор; кавычки/фразы; пустой запрос; нет таблицы.
- `tests/test_day23_rerank.py`: fake cross-encoder; batch/`max_length`/threads; sigmoid/порог; 20 пар; `RerankerUnavailable`; отсутствие fallback; sensitivity без повторного реранка.
- `tests/test_day23_rewrite.py`: fake LLM; JSON 1–3; preserve tokens; отклонение/fallback; один вызов; rewrite-лог.
- `tests/test_day23_retrieval.py`: dense-пул 20; RRF; 10+10; top5; A/B; варианты; ошибки в конверте.
- `tests/test_day23_eval.py`: 80+24 строки; 52 rerank; sensitivity 0,3/0,5/0,7; метрики; журнал неизменяем; отчёт; fake reranker/LLM; без сети.
- `tests/test_day23_integration.py`: `ask_rag` variant; `/rag/ask`; `RagAskRequest.retrieval_variant`/`RagRetrieval`; route передаёт вариант; default structural; citations; `search_documents` не изменён; `reranker_unavailable`; `decide` без cosine-`uncertain` для реранк-варианта.
- Live: `rerank-check`/live-rewrite отдельным маркером, не в non-live; unit/integration без сети.
- Регрессия: 276 существующих non-live не сломаны; day21/day22 зелёные; `requirements.txt` не изменён; нет `sentence_transformers`/LangChain/tiktoken.

Проверки:

```
.\.venv\Scripts\python.exe -m pytest -m "not live" -q
.\.venv\Scripts\python.exe -m pytest tests/test_day23_lexical.py tests/test_day23_rerank.py tests/test_day23_rewrite.py tests/test_day23_retrieval.py tests/test_day23_eval.py tests/test_day23_integration.py -m "not live" -q
git diff -- requirements.txt
git status --short data/day21 data/day22
Select-String -Path app/day23_*.py,app/rag.py -Pattern "sentence_transformers","langchain","tiktoken" -SimpleMatch
```

## 12. Цепочка

| № | Пункт задания/постановки | Критерий приёмки | Сценарий |
|---|---|---|---|
| 1 | второй этап: reranker/фильтр | cross-encoder + порог; английский `rerank_query`; 20→5; `rerank_score` в журнале; без fallback | S-rerank |
| 2 | порог и top-K до/после | `k_before=20`, `k_after=5`, порог 0,5 + sensitivity 0,3/0,7; `recall@k_before`/`after` | S-rerank |
| 3 | лексический поиск + объединение | FTS5/BM25 по чанкам; RRF; 10+10; token-вопросы | S-lexical |
| 4 | вопросы с точными токенами | t01/t02/t03 с source/section/ожиданиями; vector vs hybrid | S-questions, S-lexical |
| 5 | query rewrite и сравнение | 1 LLM-вызов; preserve tokens; A/B original/rewritten | S-rewrite |
| 6 | 10×4×2, fixed/structural | 80+24 строки; обе версии; варианты | S-matrix |
| 7 | recall/мусор/chunking | recall before/after, garbage, context chars; verdict только при доминировании на всех вариантах; иначе «нет безусловного победителя» | S-matrix, S-chunking |
| 8 | улучшенный RAG | `hybrid_rewrite` end-to-end с цитатами; `score`/`rerank_gate`/`decide` по порогу реранка; `/rag` default structural | S-endtoend |
| 9 | видео + код | все обязательные пункты в ролике; тесты/репо | S-rerank, S-lexical, S-rewrite, S-matrix, S-chunking, S-endtoend |
| 10 | reranker unavailable | V2/V4 `reranker_unavailable`; vector/hybrid работают; без fallback | S-reranker-unavailable |
| 11 | открытый репозиторий | README/setup/.gitignore/license; веса не в git | S-openrepo |
| 12 | тесты/fake/без сети | non-live зелёные; live отдельно; 276 не сломаны | S-tests |
| 13 | P2 не входит | P2-сценариев нет; P1 не зависит | — |

## 13. Границы слоёв

1. **Индекс → lexical.** FTS5 покрывает все чанки fixed/structural; `chunk_id`; наблюдаемо S-lexical-build.
2. **Dense pool → RRF.** 20 кандидатов, 10+10, дедуп, top; наблюдаемо S-rerank/S-lexical.
3. **Реранк → порог → top5.** 20 пар, sigmoid, 0,5; sensitivity по кэшу; наблюдаемо S-rerank.
4. **Rewrite → поиск.** Один rewrite, preserve tokens, A/B; наблюдаемо S-rewrite.
5. **Варианты → матрица.** 80+24, оба индекса; наблюдаемо S-matrix.
6. **Матрица → отчёт.** Числа из журнала; sensitivity/chunking; наблюдаемо S-chunking/S-report.
7. **RAG → ответ.** `hybrid_rewrite` цитаты; `results[].score` — cosine, `rrf_score`/`rerank_score` отдельно; `decide` по `rerank_gate`; default structural; наблюдаемо S-endtoend.
8. **Отказ модели.** `reranker_unavailable`; остальные варианты живы; наблюдаемо S-reranker-unavailable.
9. **Репозиторий.** README/.gitignore/license; веса не в git; наблюдаемо S-openrepo/S-tests.

## 14. Решения по ходу

- Модель/лицензия/параметры — как в разделе 4; отклонение — вопрос разработчика.
- Порог 0,5 основной, sensitivity 0,3/0,7; 0,3/0,7 не перезапускают реранк.
- `threads=min(8, cpu_count)`; latency измеряется, а не берётся из ориентира.
- A/B original добавляет до 26 rerank-вызовов; бюджет ≤15 мин; если дольше — измерить и объяснить, не подгонять.
- `/rag` default structural; `hybrid_rewrite` — явный вариант; смена default — P2/отдельное решение.
- P2-компоненты не добавляются в P1; P2-сценариев нет.
- Основные 10 не меняются; token set — отдельно.
- `8.0.0` — метаданные, не RAG; t03 — JDK 17.
- Журнал/отчёт/вопросы — как в разделе 9; тексты/веса/кэш не в git.
- Правка по прогону (fix-1): cross-encoder получает английский `rerank_query` для всех реранк-вариантов; `vector_filter` использует перевод только для реранкера, dense-поиск — по исходному запросу; `hybrid_rewrite` — существующий rewrite. Это уточняет requirements §4.4: исходный RU-запрос остаётся для dense, в реранкер идёт английский вариант. Пассаж — `title | section\n text`, чтобы короткий q01-чанк не терялся. Порог 0,5 и sensitivity 0,3/0,5/0,7 не меняются; русского запроса в реранкер не подаём. В журнал — `rerank_query`, `rerank_query_source`.
- Правка по прогону (fix-1): `chunking_verdict` классифицирует каждый вариант как fixed/structural/mixed и объявляет победителя только при доминировании на **всех** вариантах; mixed (как vector_filter/hybrid/hybrid_rewrite) → «безусловного победителя нет». Fixed не выигрывает за счёт длины чанков.
- Правка по прогону (fix-1): `render_report` берёт reranker-метаданные из первой rerank-строки, считает фактические пары (419 у hybrid_rewrite, 939 всего), разделяет `rerank_score_ms`/`load_ms`; §8 не включает загрузку в forward-latency.

## 15. P2 (вне P1)

P2 — отдельная ветка, не коммитится в открытый репозиторий, не входит в приёмку дня 23. Туда относятся registry hash/canonical store, query routing, answer eval, русский корпус/лемматизация, масштабирование и другие архитектурные расширения. P1 не зависит от P2; P2-сценариев и P2-критериев в этом ТЗ нет.

## 16. Не входит

Переиндексация дня 21; правка дня 22; P2; новые пакеты/`sentence-transformers`; LLM-реранк/судья; multi-query/декомпозиция/MMR; 30–50 вопросов; рабочий корпус; перевод корпуса; русская лемматизация; смена default `/rag`; UI-редизайн; production SLA/масштаб.
