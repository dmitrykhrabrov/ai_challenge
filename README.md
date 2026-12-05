# ai-challenge. RAG по Flowable 8: реранкинг, лексика и rewrite (день 23)

Учебный проект: агент на Python/FastAPI + DeepSeek и воспроизводимый RAG-эксперимент
над локальным корпусом Flowable 8. День 23 добавляет к векторному поиску:

- второй этап — cross-encoder реранк + порог `t_rerank` и `top-K` до/после;
- лексический канал FTS5/BM25 рядом с dense и слияние через RRF;
- 3 вопроса с точными токенами (функция, исключение, версия) отдельно от 10 основных;
- query rewrite через LLM и A/B «исходный / переписанный запрос»;
- матрицу `13 вопросов × 4 варианта × 2 версии индекса` (104 строки) и отчёт.

## Что нужно

- Python 3.11+ и созданный `.venv`;
- `data/day21` — индексы дня 21 (`fixed`, `structural`) и локальный Qdrant
  (в репозиторий не входят, собираются по инструкции дня 21);
- ключи в `.env` (файл не коммитится, токены не печатаются):
  - `DEEPSEEK_API_KEY` — rewrite и ответы RAG;
  - `OPENAI_API_KEY` — эмбеддинги дня 21 (если индекс уже собран, нужен только на запросы).
- пакеты `torch` и `transformers` уже в `requirements.txt`; `sentence-transformers`
  не используется и не устанавливается.

## Установка

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Лексический индекс FTS5

`data/day21` только читается. Команда собирает производный
`data/day23/lexical.sqlite3`: по отдельной FTS5-таблице на версию индекса
(`chunks_fixed`, `chunks_structural`), токенизатор `unicode61 tokenchars '_.'`.

```powershell
.\.venv\Scripts\python.exe -m app.day23_eval lexical-build
# fixed: 127 чанков, structural: 223
```

## Cross-encoder mmarco

Модель: `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, мультиязычная mmarco-пара
«RU-запрос + EN-чанк», лицензия **Apache-2.0**.
Model card: <https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1>.

Параметры зафиксированы в `app/config.py` (`DAY23_RERANKER_*`): `max_length=384`,
`batch=20`, CPU-потоки `min(8, cpu_count)`, таймауты 60 с на запрос и 300 с на
загрузку. Веса скачиваются в HF-кэш и **не коммитятся**. По умолчанию кэш —
проектный `data/day23/hf-cache` (исключён из git); переопределяется через
`HF_HOME` или `TRANSFORMERS_CACHE`.

Скачать веса заранее (без таймаута загрузки; сеть нужна только здесь):

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download('cross-encoder/mmarco-mMiniLMv2-L12-H384-v1', cache_dir='data/day23/hf-cache')"
# проверка без сети: модель уже в кэше
.\.venv\Scripts\python.exe -m app.day23_eval rerank-check --pairs 20 --local-only
```

Если `HF_HOME` задан, тот же путь передаётся в `cache_dir` (или скачивание
делается один раз этой командой, а `rerank-check` берёт `HF_HOME`). Без кэша
варианты с реранком вернут `reranker_unavailable`, тихого fallback на heuristic нет.
`rerank-check` без `--local-only` тоже скачивает модель, но подчиняется таймауту
300 с; на медленной сети сначала выполните `snapshot_download`.

`.gitignore` исключает HF-кэш/веса (`.safetensors`), `data/day23/` (лексический
индекс, журналы прогонов и rewrite) и `.env`.

## Один запрос

```powershell
# только вектор, пул 20, top-5
.\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector --index structural --json

# вектор + cross-encoder, порог 0.5 (и 0.3 / 0.7 для sensitivity)
.\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector_filter --index structural --threshold 0.5 --json

# dense 10 + lexical 10, RRF
.\.venv\Scripts\python.exe -m app.day23_eval search --query "Что возвращает метод getConditionExpression в SequenceFlow?" --variant hybrid --index structural --json

# rewrite + dense + lexical + реранк/порог
.\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant hybrid_rewrite --index structural --rewrite on --json
# A/B: тот же pipeline без rewrite
.\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant hybrid_rewrite --index structural --rewrite off --json
```

В JSON видны `k_before=20`, `k_after=5`, `quotas`, `threshold`, `reranker`
(model/`max_length`/batch/threads/device/`truncated`), `per_channel`
(`dense`/`lexical`/`rerank`), `rerank_gate`, `pool`, `filtered`, `results`.
`results[].score` — cosine, `rrf_score` и `rerank_score` — отдельные поля.

## Матрица и отчёт

Вопросы — `learn/day-23/eval-questions.jsonl`, 13 строк: `q01`–`q10`
(`set=main`, `q09`/`q10` — контроли) и `t01`–`t03` (`set=token`).

```powershell
.\.venv\Scripts\python.exe -m app.day23_eval retrieval --run-id p1-1 --variant all --index all
(Get-Content data/day23/run/p1-1.jsonl).Count        # 104
(Get-Content data/day23/run/p1-1-ab.jsonl).Count     # 26
.\.venv\Scripts\python.exe -m app.day23_eval report --run-id p1-1
```

- `data/day23/run/<run_id>.jsonl` — 104 строки (13 × 4 варианта × 2 индекса), без
  ответов LLM; `data/day23/run/<run_id>-ab.jsonl` — 26 строк A/B с исходным запросом;
- `data/day23/rewrite/<run_id>.jsonl` — rewrite-лог (один LLM-вызов на вопрос);
- отчёт пересчитывается по журналу и пишется в `learn/day-23/rag-eval.md`:
  `recall@k_before/after`, hit@1, MRR, мусор, context chars, sensitivity
  0.3/0.5/0.7, типы вопросов, сравнение `fixed`/`structural` при равном бюджете
  3 000 символов и вывод «на этом наборе».

Журналы неизменяемы: повторный `--run-id` — ошибка, для нового прогона новый id.

## HTTP API

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
$body = '{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag"}'
$r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
$r.retrieval.strategy; $r.decision; $r.sources.Count

# улучшенный вариант включается явно; default /rag остаётся structural (день 22)
$body = '{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag","retrieval_variant":"hybrid_rewrite"}'
$r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
$r.retrieval.variant; $r.retrieval.k_before; $r.retrieval.threshold; $r.retrieval.rerank_gate; $r.decision
```

`retrieval_variant`: `vector`, `vector_filter`, `hybrid`, `hybrid_rewrite`.
Неизвестное значение — 422/`invalid_variant`, без тихого fallback. Страница
`GET /rag` показывает default structural.

## Тесты

```powershell
# не ходят в сеть: fake cross-encoder, fake LLM, FTS5 из временных индексов
.\.venv\Scripts\python.exe -m pytest -m "not live" -q
.\.venv\Scripts\python.exe -m pytest tests/test_day23_*.py -m "not live" -q
```

Live-проверки — отдельные команды: `rerank-check` (веса/латентность) и реальный
`hybrid_rewrite` через `.env`. В non-live тестах сети нет.

## Лицензия и атрибуция

- Cross-encoder `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` — **Apache-2.0**,
  model card: <https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1>.
- Веса модели в репозитории не распространяются: пользователь скачивает их сам
  через `transformers` в HF-кэш (см. `HF_HOME`).
- Корпус Flowable 8 приходит из открытого репозитория Flowable и в этот
  репозиторий не коммитится (`data/flowable8/`, `data/day21/` в `.gitignore`).
