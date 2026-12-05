# Сценарии day-23 (P1 MVP)

согласовано: да

P1 — только задание дня 23 и ролик для открытого репозитория. P2 (архитектурное ядро, отдельная ветка) в сценарии и приёмку P1 не входит; P2-сценариев нет. Задача проверяется с терминала и по файлам; чат-реплик нет ни в одном сценарии, второй раз ничего не отправляется. `ролик: да` стоит там, где демонстрируются обязательные пункты дня 23; `ролик: нет` — проверки без записи. Вне S-matrix сценарии используют `structural`; `fixed` — только в S-matrix (104 строки).

Порядок: S-questions → S-lexical-build → S-rerank → S-lexical → S-rewrite → S-matrix → S-chunking → S-report → S-endtoend → S-reranker-unavailable → S-openrepo → S-tests. S-tests и S-openrepo можно выполнять независимо; S-matrix требует собранного lexical-индекса и модели.

## S-questions. Вопросы P1 зафиксированы

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-23/eval-questions.jsonl` вместо реплики.
- Проверить: ровно 13 строк; `q01`–`q10` (`set=main`) дословно совпадают с `learn/day-22/eval-questions.md`; `t01`–`t03` (`set=token`) — с разделом 5.2 `tz.md`; q09/q10 — `control=true`; у t01–t03 `source`, `section`, `expected_facts` совпадают с ТЗ.
- Команды:
  ```
  (Get-Content learn/day-23/eval-questions.jsonl).Count
  Select-String -Path learn/day-23/eval-questions.jsonl -Pattern '"qid"\s*:\s*"q0[910]"','"control"\s*:\s*true'
  Select-String -Path learn/day-23/eval-questions.jsonl -Pattern '"qid"\s*:\s*"t0[123]"'
  git diff -- learn/day-22/eval-questions.md
  ```
- Провал: строк не 13; q01–q10 изменены; token-вопросы не совпадают с ТЗ; нет `control` у q09/q10; файл правился после старта прогона.

## S-lexical-build. FTS5 по чанкам обеих версий

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval lexical-build
  ```
- Смотреть: вывод команды; `data/day23/lexical.sqlite3`; `data/day21` до/после.
- Ожидается: `fixed=127`, `structural=223`; все чанки проиндексированы, `chunk_id` уникальны; `data/day23/lexical.sqlite3` создан; `data/day21` не изменён; повторная сборка не ломает индекс.
- Провал: count не 127/223; пропуски/дубли; изменён `data/day21`; таблицы нет; токенизатор не `unicode61 + tokenchars '_.'`.

## S-rerank. Второй этап, порог, top-K, sensitivity

- `ролик: да`.
- Реплики нет. Основной q06 (плоская выдача/промах), дополнительный q01 (лёгкий случай):
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant vector_filter --index structural --threshold 0.3 --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant vector_filter --index structural --threshold 0.5 --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant vector_filter --index structural --threshold 0.7 --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector_filter --index structural --threshold 0.5 --json
  ```
- Смотреть: `k_before`, `k_after`, `quotas`, `threshold`, `reranker` (model/`max_length=384`/batch 20/threads/device), `pool`, `reranked`, `filtered`, `results`, `latency_ms`; на q06 — какие чанки отброшены на 0,3/0,5/0,7 и как меняется top-5; на q01 — что фильтр не ломает лёгкий случай.
- Ожидается: у `vector` `k_before=20`, `k_after=5`, без `reranker`; у `vector_filter` те же 20 кандидатов, `reranked=20`, 20 пар, `reranker.model` — mmarco, `max_length=384`, `batch=20`, `threads=min(8, cpu)`, device CPU; после порога `results` ≤5; на q06 видно разное число `filtered` и разный top-5 при 0,3/0,5/0,7 (порог реально отсекает); на q01 при 0,5 ожидаемый `protected String conditionExpression` остаётся в top-5 — фильтр не ломает уверенный ответ; recall/мусор на q06 пересчитываются, а не выбираются; latency 20 пар измерена.
- Провал: `vector_filter` не вызывает реранкер; `k_before`/`k_after` не 20/5; `max_length` не 384; нет `rerank_score`/`filtered`; 0,3/0,7 не дают другого отсева/top-5; при пороге 0,5 результат >5; q01 теряет ожидаемый факт при 0,5; latency не залогирована.

## S-lexical. Лексический канал и token-вопросы

- `ролик: да`.
- Реплики нет. Выполнить по token set на `structural`; `fixed` участвует только в S-matrix:
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что возвращает метод getConditionExpression в SequenceFlow?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что возвращает метод getConditionExpression в SequenceFlow?" --variant hybrid --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какое исключение бросает Flowable, если generated ID слишком длинный?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какое исключение бросает Flowable, если generated ID слишком длинный?" --variant hybrid --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какая минимальная версия JDK требуется для Flowable?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какая минимальная версия JDK требуется для Flowable?" --variant hybrid --index structural --json
  ```
- Смотреть: `variant`, `quotas` (10 dense + 10 lexical), `pool`/`per_channel`, `results[].chunk_id`, `results[].score`/`rrf_score`, `text`; совпадение `chunk_id` с ожидаемым чанком.
- Ожидается: у `hybrid` есть и dense, и lexical кандидаты; RRF-порядок; по каждому t01–t03 зафиксировать `fact_in_top5` у `vector` и `hybrid` (есть ли ожидаемая строка в объединении текстов top-5) и свести таблицу «вопрос / vector / hybrid / прирост». Если прирост есть — показать, на каких вопросах; если ни на одном — вывод «на этом наборе лексика не дала прироста», это результат, а не провал. Когда чанк найден, `chunk_id`/`section` должны совпадать с token set: `t01` — `SequenceFlow > SequenceFlow`, `t03` — `Required software > JDK 17+`.
- Провал: lexical не участвует в `hybrid`; в `hybrid` только dense; RRF заменён суммой score; `chunk_id`/`section` не те; ожидаемые строки не совпадают с ТЗ; `fact_in_top5` не измерен хотя бы для одного t01–t03.

## S-rewrite. Rewrite и A/B

- `ролик: да`.
- Реплики нет. Выполнить q06:
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant hybrid --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant hybrid_rewrite --index structural --rewrite off --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Что задаёт направление перехода между элементами процесса?" --variant hybrid_rewrite --index structural --rewrite on --json
  ```
- Смотреть: `rewrite` (used, original, text, model, prompt_version, validation), `pool`, `results`; A/B original/rewritten.
- Ожидается: `rewrite off` — исходный запрос, без LLM; `rewrite on` — 1–3 английских запроса, идентификаторы/версии сохранены, `validation=true`; один rewrite на вопрос; `rewrite`-лог содержит оба текста; выдача original vs rewritten сравнима (тот же индекс/бюджет/порог/реранкер); q06-перефраз показывает разницу.
- Провал: rewrite не вызывается; больше одного вызова на вопрос; потерян `conditionExpression`/`FlowableException`/`17`; нет A/B; rewrite применяется к vector/hybrid без флага; ответ LLM подменяет выдачу.

## S-matrix. 10×4×2, обе версии индекса

- `ролик: да`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day23_eval retrieval --run-id p1-1 --variant all --index all
  (Get-Content data/day23/run/p1-1.jsonl).Count
  (Get-Content data/day23/run/p1-1-ab.jsonl).Count
  .\.venv\Scripts\python.exe -m app.day23_eval report --run-id p1-1
  ```
- Смотреть: вывод; журнал; `learn/day-23/rag-eval.md`.
- Ожидается: 104 строки (80 основных + 24 token) в `p1-1.jsonl`; отдельный `p1-1-ab.jsonl` — 26 строк (13×2); 4 варианта × 2 индекса × 13 вопросов; у routed/rerank строк `k_before=20`, `k_after=5`, `quotas` 20 или 10/10; 52 rerank-запроса; sensitivity 0,3/0,5/0,7 в отчёте; `per_channel` у hybrid; `fixed`/`structural` не смешаны; журнал без `answer`/`usage`/`citations`; повторный `--run-id p1-1` — ошибка.
- Провал: строк не 104; не 4×2×13; один индекс; 52 rerank не сходится; sensitivity нет; журнал перезаписан; есть LLM-поля ответа.

## S-chunking. Какой chunking выиграл

- `ролик: да`.
- Реплики нет. Открыть `learn/day-23/rag-eval.md` (после S-matrix).
- Проверить: отдельный раздел `fixed` vs `structural`; `recall`/`hit@1`/MRR/мусор при `k_after=5`; `context chars`; вторая таблица при равном бюджете 3 000 символов; вывод «победитель» или «нет безусловного победителя»; оговорка про 10 вопросов.
- Сверить: числа с журналом; fixed не объявлен победителем только потому, что его чанки длиннее; structural/ fixed сравнены на одном бюджете; вывод не противоречит дню 22 (structural лучше по hit@1/MRR) без объяснения.
- Провал: нет раздела chunking; нет context chars/3k; победитель по одному k=5; числа не сходятся; вывод «fixed лучше» без учёта размера контекста.

## S-report. Отчёт и числа

- `ролик: нет`.
- Реплики нет. Открыть `learn/day-23/rag-eval.md`.
- Проверить: параметры (`run_id`, `corpus_hash`, `index_hash`, модель/`max_length`/batch/threads, `t_rerank` 0,5, sensitivity 0,3/0,7, `k_before/after`, 52 rerank); таблица 80 строк; token 24; rewrite A/B; sensitivity; типы; fixed/structural; мусор; latency на машине прогона; ограничения.
- Сверить: числа с `data/day23/run/p1-1.jsonl`; `recall@k_before/after` различаются; `garbage rate` от returned; 0,5 — основная таблица; 0,3/0,7 — sensitivity; вывод только «на этом наборе».
- Провал: чисел не сходится; нет sensitivity; нет ограничений/latency; отчёт перезаписан другим run_id; вывод «rewrite/hybrid лучше вообще».

## S-endtoend. Улучшенный RAG end-to-end

- `ролик: да`.
- Реплики нет. Сервер:
  ```
  .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
  ```
  В другом терминале:
  ```
  $body = '{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
  $r.retrieval.strategy; $r.decision; $r.sources.Count
  $body = '{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag","retrieval_variant":"hybrid_rewrite"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/ask -ContentType 'application/json' -Body $body
  $r.retrieval.strategy; $r.retrieval.variant; $r.retrieval.k_before; $r.retrieval.k_after; $r.retrieval.threshold; $r.decision; $r.sources.Count
  $r.retrieval.per_channel
  $r.retrieval.rerank_gate
  $r.retrieval.results | Select-Object -First 1
  $r.sources | Select-Object -First 1
  ```
- Смотреть: ответ, цитаты, `retrieval`; страница `/rag` (default structural, если открыта).
- Ожидается: без варианта — `structural`, `decision=answer`, источники >0; с `hybrid_rewrite` — `variant=hybrid_rewrite`, `k_before=20`, `k_after=5`, `threshold=0.5`, `rerank_gate.passed=true`, `per_channel` с `dense`/`lexical`, `decision=answer`, источники >0, `sources[0].chunk_id` непустой; у `results[0]` `score` — cosine, `rrf_score` и `rerank_score` — отдельные поля; `score` не равен rerank; ошибок нет; `hybrid_rewrite` не подменяется baseline.
- Провал: default стал hybrid; variant неизвестен/500; нет цитат; `k_before/after` не 20/5; нет `per_channel`/`rerank_gate`; `score` подменён rerank/`rrf_score`; `decision` = `uncertain` из-за низкого cosine при пройденном rerank-пороге; `retrieval_variant` игнорируется; ошибка реранкера подменена.

## S-reranker-unavailable. Отказ модели без fallback

- `ролик: нет`.
- Реплики нет. Симулировать отсутствие кэша/сети:
  ```
  $env:HF_HOME = "$env:TEMP\day23-empty-hf"
  $env:TRANSFORMERS_OFFLINE = "1"
  $env:HF_HUB_OFFLINE = "1"
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector_filter --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant vector --index structural --json
  .\.venv\Scripts\python.exe -m app.day23_eval search --query "Какой тип у поля conditionExpression в классе SequenceFlow?" --variant hybrid --index structural --json
  ```
- Ожидается: `vector_filter` — `ok:false`, `error_kind="reranker_unavailable"`, пустые results; `vector`/`hybrid` — `ok:true`; нет heuristic-выдачи под видом реранка; после сценария сбросить `$env:HF_HOME`/`TRANSFORMERS_OFFLINE`/`HF_HUB_OFFLINE`.
- Провал: `vector_filter` отдал результаты через heuristic; 500; `vector`/`hybrid` упали; ошибка не `reranker_unavailable`.

## S-openrepo. Открытый репозиторий и лицензия

- `ролик: нет`.
- Реплики нет. Проверить:
  ```
  Test-Path README.md
  Select-String -Path README.md -Pattern "mmarco","Apache-2.0","HF_HOME","day23_eval"
  Get-Content .gitignore | Select-String -Pattern "huggingface","cache","safetensors","data/day23"
  git status --short
  git ls-files | Select-String -Pattern "\.safetensors$","\.bin$","huggingface","cache"
  ```
- Ожидается: README/setup есть; модель/лицензия/атрибуция указаны; `.gitignore` исключает HF cache/веса/журналы; `git status` — только ожидаемые файлы; `git ls-files` не содержит весов/кэша; `requirements.txt` не изменён.
- Провал: README нет; лицензия не указана; веса/кэш в git; журналы/секреты в status; `requirements.txt` изменён.

## S-tests. Тесты, fake/без сети, регрессия

- `ролик: нет`.
- Реплики нет. Выполнить:
  ```
  .\.venv\Scripts\python.exe -m pytest -m "not live" -q
  .\.venv\Scripts\python.exe -m pytest tests/test_day23_lexical.py tests/test_day23_rerank.py tests/test_day23_rewrite.py tests/test_day23_retrieval.py tests/test_day23_eval.py tests/test_day23_integration.py -m "not live" -q
  git diff -- requirements.txt
  git status --short data/day21 data/day22
  Select-String -Path app/day23_*.py,app/rag.py -Pattern "sentence_transformers","langchain","tiktoken" -SimpleMatch
  ```
- Ожидается: non-live зелёные; fake reranker/LLM; 276 существующих не сломаны; `requirements.txt` пуст; `data/day21`/`data/day22` чисты; импортов нет; live-тесты отдельным маркером; веса не в git.
- Провал: красный тест; сеть в non-live; 276 сломаны; `requirements.txt` изменён; `sentence-transformers`/LangChain/tiktoken; day21/day22 изменены.
