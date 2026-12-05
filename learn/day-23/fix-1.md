# fix-1 day-23 P1. Реранкер на русском запросе, verdict chunking и метаданные отчёта

Статус: правка по прогону. Код не пишется этой ролью; ниже — что изменить, критерий и какие сценарии перепроверить. Сценарии не меняются: S-rerank, S-chunking и S-report остаются в силе.

## 1. S-rerank: mmarco получает русский запрос и даёт низкие score

### Что не так

`vector_filter` на `structural` передаёт в cross-encoder исходный русский вопрос. Результат: q01 ожидаемый чанк `3d5a076c` (`SequenceFlow > conditionExpression`) получает `rerank_score=0.059` и отбрасывается при 0,5; q06 при 0,3/0,5/0,7 даёт `filtered=20`, `returned=0`, `best=0.188`. При этом `hybrid_rewrite` с английским rewrite на q06 даёт `0.996`. Это не дефект сценария: сценарий проверяет контракт «второй этап + порог + top-K», а ломается вход реранкера.

### Что меняем

1. **Вход реранкера — английский поисковый запрос.** Для всех реранк-вариантов (`vector_filter`, `hybrid_rewrite`) cross-encoder получает `rerank_query` на английском:
   - `hybrid_rewrite` — существующий rewrite (retrieval и reranker используют его);
   - `vector_filter` — отдельный перевод/rewrite только для реранкера; dense-поиск по-прежнему идёт по исходному запросу. Это не меняет retrieval-запрос `vector_filter` и не превращает его в `hybrid_rewrite`.
   - перевод/rewrite считается один раз на вопрос и переиспользуется для обоих индексов; в журнале — `rerank_query`, `rerank_query_source` (`rewrite`/`translation`/`original`), `rewrite.used` остаётся признаком retrieval-rewrite.
2. **Пассаж реранкера — с контекстом чанка.** В пару идёт не только `text`, но `title | section\n text` (как в embedding-препроцессинге): q01-чанк 43 символа, без section модель видит только объявление поля. Это должно поднять q01 выше 0,5, не меняя порог. Если после этого q01 всё ещё ниже 0,5 — это дефект входа/модели, а не повод снижать порог.
3. **Порог не трогать.** `t_rerank=0.5`, sensitivity 0,3/0,5/0,7 остаются; 0,3 не должен отсекать все 20 на q06, 0,5/0,7 — давать различимый top-5.
4. **Ошибки.** Если перевод/rewrite для реранкера недоступен, `vector_filter`/`hybrid_rewrite` возвращают явную ошибку (`rewrite_unavailable` или `reranker_unavailable` по фактической причине), без подстановки русского запроса и без heuristic-fallback. `vector`/`hybrid`/baseline не зависят от этого шага.
5. **Тесты.** Fake reranker/LLM: проверить, что в `rerank_candidates` уходит английский `rerank_query` и пассаж с section; q01/q06 на fake-парах; отсутствие fallback; live — отдельный маркер.

### Критерий

- q01 `vector_filter` при 0,5: `protected String conditionExpression` есть в top-5, `rerank_gate.passed=true`; q01 не теряет факт.
- q06 `vector_filter`: при 0,3/0,5/0,7 разное число `filtered` и разный top-5; не все 20 отброшены на 0,3; `best_rerank_score` не 0.188 (английский вход).
- `hybrid_rewrite` q06 сохраняет `rerank_score≈0.996` и находит ожидаемый чанк.
- 52 rerank-запроса и sensitivity по кэшу не меняются; latency не растёт на порядок.
- Перепроверить: S-rerank, S-rewrite (A/B), S-endtoend, S-reranker-unavailable, S-matrix (recall/мусор).

## 2. S-chunking: verdict «победитель fixed» противоречит таблице

### Что не так

`chunking_verdict` объявляет `fixed` победителем, если `better_fixed` непуст, а `better_structural` пуст. По факту `fixed` доминирует только у `vector`; у `vector_filter`/`hybrid`/`hybrid_rewrite` `structural` выше recall, но больше мусора — это mixed, а не победа fixed. По правилу «не хуже recall и не больше мусора» безусловного победителя нет.

### Что меняем

1. Для каждого варианта на равном бюджете 3 000 символов классифицировать пару: `fixed`, `structural` или `mixed` (доминирование только при recall ≥ и garbage rate ≤).
2. Итоговый verdict: `fixed` — только если **все** варианты classified `fixed`; `structural` — только если **все** `structural`; иначе «безусловного победителя нет» с перечислением, где кто лучше.
3. Не объявлять победителя по одному варианту и не использовать `context chars` как замену recall/мусору; fixed не должен побеждать за счёт более длинных чанков.
4. В §7.2 явно указать: fixed доминирует только на `vector`, на остальных mixed; итог — нет безусловного победителя.
5. Тесты: mixed-набор (как в прогоне) → «нет победителя»; all-fixed → fixed; all-structural → structural; один variant fixed + остальные mixed → нет победителя.

### Критерий

- S-chunking проходит: §7.2 согласован с таблицей 3k; вывод «безусловного победителя нет» на текущих данных.
- Числа recall/мусора/context chars не меняются; меняется только verdict/текст.
- Перепроверить: S-chunking, S-report (§7).

## 3. S-report: метаданные реранкера, число пар, latency с загрузкой

### Что не так

1. §1 печатает `torch=None/transformers=None`, потому что `render_report` берёт `reranker` из первой `ok`-строки (это `vector`, без реранкера), а не из первой rerank-строки.
2. §1 говорит «каждый — 20 пар»; у `hybrid_rewrite` после дедупа RRF пул 11–19, фактически 419 пар на 26 строк, всего 939, а не 1040. Это расхождение с формулировкой ТЗ, а не с таблицами.
3. §8 max 11901 мс включает загрузку модели 9053 мс; §1 говорит, что загрузка в бюджет строки не входит.

### Что меняем

1. `render_report` берёт `reranker` из первой строки с непустым `reranker`; `torch`/`transformers`/`max_length`/batch/threads/device/cache — оттуда. Если rerank-строк нет — `n/a`, не `None`.
2. §1: «до 20 пар на запрос; фактические N пар (дедуп RRF), batch 20; всего M пар»; N/M считать по журналу, не хардкодить 20/1040. Для `vector_filter` — 20; для `hybrid_rewrite` — фактическое.
3. §8: разделить `rerank_score_ms` (forward, без загрузки) и `load_ms`; max/median latency считать по forward, загрузку показывать отдельной строкой. `latency_ms` строки может оставаться полным, но в отчёте не смешивать с forward.
4. `rerank-check` уже отдаёт `score_ms`/`load_ms` — использовать те же поля; в журнал добавить `rerank_score_ms`/`rerank_load_ms`.
5. Тесты: report renderer с первой vector-строкой и rerank-строкой; пары 11–19; latency с load и без; `torch` не None.

### Критерий

- §1: `torch=2.15.0`, `transformers=5.22.2`, `max_length=384`, batch 20, threads 8; §1 не утверждает 1040 пар, а показывает фактические 939/419.
- §8: max latency — forward без 9053 мс; загрузка отдельной строкой; при повторном прогоне метаданные не `None`.
- Перепроверить: S-report, S-rerank (latency), S-tests.

## 4. Что не меняется

- Сценарии S-rerank/S-chunking/S-report остаются с теми же шагами и `согласовано: да`; это правка кода/отчёта, а не ослабление критерия.
- Порог 0,5 и sensitivity 0,3/0,5/0,7 не подбираются под 10 вопросов; 52 rerank-запроса и бюджет 20/5 не меняются.
- Основные 10 вопросов, token set, fixed/structural, P2-границы не меняются.
- Код и отчёт правит разработчик; после правки — повторный прогон S-rerank, S-chunking, S-report (и затронутых S-matrix/S-endtoend), затем старший.
