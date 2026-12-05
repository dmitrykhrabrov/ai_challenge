# day-23. Вопросы разработчика

Открытых вопросов нет: ТЗ, сценарии и рецензия закрывают развилки P1.
Ниже — решения, принятые в рамках ТЗ (для тестировщика и продукта).

## Решения по ходу

1. **Порог.** `t_rerank=0.5` по `sigmoid(logit)`; sensitivity 0.3/0.5/0.7
   считается по закэшированным score, повторный реранк не запускается.
   Значения зафиксированы до прогона, под 10 вопросов не подгоняются.
2. **Индекс по умолчанию.** `/rag` без `retrieval_variant` остаётся на дне 22
   (`structural`, `search_documents`, `k=5`). `hybrid_rewrite` — явный
   вариант. Смена default не входит в день 23.
3. **Rewrite и один запрос.** Модель возвращает 1–3 поисковых формулировки;
   пайплайн объединяет их в один поисковый текст и делает один dense-поиск и
   один лексический поиск. Multi-query в P1 не входит (ТЗ §12), поэтому
   несколько отдельных выдач не сливаются.
4. **Бюджет.** `k_before=20` на вариант: 20 dense у `vector`/`vector_filter`,
   10 dense + 10 lexical у `hybrid`/`hybrid_rewrite`; `k_after=5`; backfill
   выключен; пустые слоты не добиваются.
5. **`score` у лексического кандидата.** Если чанк пришёл только из FTS5,
   `results[].score = null` (не 0 и не BM25); BM25 остаётся в
   `per_channel.lexical`. `rrf_score` и `rerank_score` — отдельные поля.
6. **Отказ модели.** Нет кэша/сети/ошибка/таймаут cross-encoder →
   `ok:false`, `error_kind="reranker_unavailable"` для `vector_filter` и
   `hybrid_rewrite`; `vector`/`hybrid`/baseline работают. Тихий fallback на
   heuristic запрещён.
7. **Rewrite-журнал.** Пишется в `data/day23/rewrite/<run_id>.jsonl` (не в
   git). В журнал матрицы `usage` rewrite не дублируется, чтобы retrieval-
   журнал не содержал LLM-полей ответа.
8. **P2.** `app/retrieval/*`, `learn/routing-v2/` и правки routing-v2 — вход
   P2, в P1-код не импортируются. P1 от P2 не зависит. `RAG_RETRIEVAL=routed`
   в P1 не обслуживается: без инжектированного `routed_fn` возвращает
   `unavailable`/`invalid_variant` с сообщением «routed — P2, вне P1», без
   импорта `app.retrieval`.
