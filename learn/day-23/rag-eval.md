# День 23. Прогон P1: реранкинг, лексика и rewrite

run_id: p1-2

Все числа пересчитаны по журналу `data/day23/run/p1-2.jsonl` (и `p1-2-ab.jsonl`). Выводы — только «на этом наборе»: 10 утверждённых вопросов дня 22 (8 факт + 2 контроля) и token set из 3 вопросов.

## 1. Параметры прогона

- строк основной матрицы: 104 (ожидается 104: 13 вопросов × 4 варианта × 2 индекса);
- строк A/B: 26 (ожидается 26: 13 × 2, `hybrid_rewrite` с исходным запросом);
- rerank-запросов основной матрицы: 52 (ожидается 52: 13 × 2 реранк-варианта × 2 индекса);
- реранк: до 20 пар на запрос, batch=20; фактически 520 пар у `vector_filter` (26 строк, 20–20 на запрос), 416 у `hybrid_rewrite` (26 строк, 11–20 на запрос), всего 936 пар (дедуп RRF); A/B — до 26 вызовов отдельно;
- `k_before` = 20 (20 dense или 10 dense + 10 lexical), `k_after` = 5, backfill off;
- порог `t_rerank` = 0.5; sensitivity 0.3, 0.5, 0.7 по закэшированным score, без повторного реранка;
- RRF: `rrf_k` = 60, веса dense/lexical = 1.0/1.0;
- cross-encoder: `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, `max_length` = 384, batch = 20, threads = 8, device = cpu, torch = 2.15.0, transformers = 5.22.2, cache = `C:\Users\khrabrov\Projects\ai-challenge v2 deepseek\data\day23\hf-cache`;
- rewrite: модель `deepseek-flash`, prompt `day23-rewrite/1`, temperature 0.0, один вызов на вопрос; 1–3 формулировки объединяются в один поисковый текст (multi-query не входит в P1);
- `corpus_hash` = `1b569b31d0cba130949495229987add4f7e027d5b8011ef94b08f5c9a9a681f2`;
- `index_hash` fixed = `7697dd71e95b8e49`, structural = `0c2bb20946f48125`;
- latency измерена на машине прогона (CPU); `latency_ms` строки — полное время, §8 отдельно показывает forward `rerank_score_ms` и загрузку `rerank_load_ms`; загрузка в forward не входит.

## 2. Основная матрица (10 вопросов дня 22)

Ожидается 80 строк.

| qid | set | type | variant | index | k_before | k_after | recall_before | recall_after | hit@1 | MRR rank | pool | returned | garbage | rate | ctx chars | empty | false_accept | reranked | filtered | latency ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| q01 | main | java | vector | fixed | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 3463 | нет | нет | 0 | 0 | 1474 |
| q01 | main | java | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1236 | нет | нет | 0 | 0 | 514 |
| q01 | main | java | vector_filter | fixed | 20 | 5 | да | нет | нет | — | 20 | 5 | 5 | 1.000 | 3372 | нет | нет | 20 | 15 | 12089 |
| q01 | main | java | vector_filter | structural | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 1717 | нет | нет | 20 | 15 | 3632 |
| q01 | main | java | hybrid | fixed | 20 | 5 | да | да | нет | 2 | 14 | 5 | 4 | 0.800 | 3166 | нет | нет | 0 | 0 | 599 |
| q01 | main | java | hybrid | structural | 20 | 5 | да | да | да | 1 | 15 | 5 | 4 | 0.800 | 1820 | нет | нет | 0 | 0 | 925 |
| q01 | main | java | hybrid_rewrite | fixed | 20 | 5 | да | нет | нет | — | 16 | 5 | 5 | 1.000 | 3085 | нет | нет | 16 | 11 | 2404 |
| q01 | main | java | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 16 | 5 | 4 | 0.800 | 1890 | нет | нет | 16 | 11 | 2322 |
| q02 | main | java | vector | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3049 | нет | нет | 0 | 0 | 486 |
| q02 | main | java | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1872 | нет | нет | 0 | 0 | 1017 |
| q02 | main | java | vector_filter | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 2102 | нет | нет | 20 | 15 | 2395 |
| q02 | main | java | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1872 | нет | нет | 20 | 15 | 1945 |
| q02 | main | java | hybrid | fixed | 20 | 5 | да | да | да | 1 | 10 | 5 | 4 | 0.800 | 3049 | нет | нет | 0 | 0 | 528 |
| q02 | main | java | hybrid | structural | 20 | 5 | да | да | да | 1 | 10 | 5 | 4 | 0.800 | 1872 | нет | нет | 0 | 0 | 559 |
| q02 | main | java | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 11 | 5 | 4 | 0.800 | 2102 | нет | нет | 11 | 6 | 1396 |
| q02 | main | java | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 14 | 5 | 4 | 0.800 | 1872 | нет | нет | 14 | 9 | 1468 |
| q03 | main | docs | vector | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3938 | нет | нет | 0 | 0 | 856 |
| q03 | main | docs | vector | structural | 20 | 5 | да | да | нет | 3 | 20 | 5 | 4 | 0.800 | 2427 | нет | нет | 0 | 0 | 554 |
| q03 | main | docs | vector_filter | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3897 | нет | нет | 20 | 15 | 3735 |
| q03 | main | docs | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1073 | нет | нет | 20 | 15 | 2947 |
| q03 | main | docs | hybrid | fixed | 20 | 5 | да | да | нет | 2 | 16 | 5 | 4 | 0.800 | 3938 | нет | нет | 0 | 0 | 579 |
| q03 | main | docs | hybrid | structural | 20 | 5 | да | да | нет | 5 | 18 | 5 | 4 | 0.800 | 2376 | нет | нет | 0 | 0 | 508 |
| q03 | main | docs | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 15 | 5 | 4 | 0.800 | 3961 | нет | нет | 15 | 10 | 3005 |
| q03 | main | docs | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 17 | 5 | 4 | 0.800 | 1978 | нет | нет | 17 | 12 | 1694 |
| q04 | main | docs | vector | fixed | 20 | 5 | да | да | нет | 1 | 20 | 5 | 3 | 0.600 | 3182 | нет | нет | 0 | 0 | 594 |
| q04 | main | docs | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 3 | 0.600 | 2982 | нет | нет | 0 | 0 | 898 |
| q04 | main | docs | vector_filter | fixed | 20 | 5 | да | да | нет | 1 | 20 | 5 | 3 | 0.600 | 3917 | нет | нет | 20 | 15 | 2768 |
| q04 | main | docs | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 3 | 0.600 | 3369 | нет | нет | 20 | 15 | 3523 |
| q04 | main | docs | hybrid | fixed | 20 | 5 | да | да | нет | 1 | 10 | 5 | 3 | 0.600 | 3182 | нет | нет | 0 | 0 | 1191 |
| q04 | main | docs | hybrid | structural | 20 | 5 | да | да | да | 1 | 10 | 5 | 3 | 0.600 | 2982 | нет | нет | 0 | 0 | 620 |
| q04 | main | docs | hybrid_rewrite | fixed | 20 | 5 | да | да | нет | 1 | 11 | 5 | 3 | 0.600 | 3150 | нет | нет | 11 | 6 | 1284 |
| q04 | main | docs | hybrid_rewrite | structural | 20 | 5 | да | да | нет | 1 | 12 | 5 | 3 | 0.600 | 2449 | нет | нет | 12 | 7 | 1902 |
| q05 | main | bpmn | vector | fixed | 20 | 5 | да | да | нет | 4 | 20 | 5 | 4 | 0.800 | 3112 | нет | нет | 0 | 0 | 531 |
| q05 | main | bpmn | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1835 | нет | нет | 0 | 0 | 570 |
| q05 | main | bpmn | vector_filter | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3112 | нет | нет | 20 | 15 | 2891 |
| q05 | main | bpmn | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 564 | нет | нет | 20 | 15 | 2927 |
| q05 | main | bpmn | hybrid | fixed | 20 | 5 | да | нет | нет | — | 13 | 5 | 5 | 1.000 | 2704 | нет | нет | 0 | 0 | 539 |
| q05 | main | bpmn | hybrid | structural | 20 | 5 | да | да | нет | 3 | 19 | 5 | 4 | 0.800 | 539 | нет | нет | 0 | 0 | 597 |
| q05 | main | bpmn | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 13 | 5 | 4 | 0.800 | 3112 | нет | нет | 13 | 8 | 2147 |
| q05 | main | bpmn | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 11 | 5 | 4 | 0.800 | 1415 | нет | нет | 11 | 6 | 2006 |
| q06 | main | paraphrase | vector | fixed | 20 | 5 | да | нет | нет | — | 20 | 5 | 5 | 1.000 | 3319 | нет | нет | 0 | 0 | 629 |
| q06 | main | paraphrase | vector | structural | 20 | 5 | да | нет | нет | — | 20 | 5 | 5 | 1.000 | 2185 | нет | нет | 0 | 0 | 553 |
| q06 | main | paraphrase | vector_filter | fixed | 20 | 5 | да | нет | нет | — | 20 | 0 | 0 | 0.000 | 0 | да | нет | 20 | 20 | 3070 |
| q06 | main | paraphrase | vector_filter | structural | 20 | 5 | да | нет | нет | — | 20 | 2 | 2 | 1.000 | 643 | нет | нет | 20 | 18 | 3072 |
| q06 | main | paraphrase | hybrid | fixed | 20 | 5 | да | нет | нет | — | 10 | 5 | 5 | 1.000 | 3319 | нет | нет | 0 | 0 | 504 |
| q06 | main | paraphrase | hybrid | structural | 20 | 5 | нет | нет | нет | — | 10 | 5 | 5 | 1.000 | 2185 | нет | нет | 0 | 0 | 820 |
| q06 | main | paraphrase | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 17 | 5 | 4 | 0.800 | 3904 | нет | нет | 17 | 12 | 2686 |
| q06 | main | paraphrase | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 18 | 5 | 4 | 0.800 | 2752 | нет | нет | 18 | 13 | 2623 |
| q07 | main | needle | vector | fixed | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 3583 | нет | нет | 0 | 0 | 541 |
| q07 | main | needle | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 819 | нет | нет | 0 | 0 | 672 |
| q07 | main | needle | vector_filter | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3304 | нет | нет | 20 | 15 | 3110 |
| q07 | main | needle | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1056 | нет | нет | 20 | 15 | 3050 |
| q07 | main | needle | hybrid | fixed | 20 | 5 | да | да | да | 1 | 17 | 5 | 4 | 0.800 | 3574 | нет | нет | 0 | 0 | 591 |
| q07 | main | needle | hybrid | structural | 20 | 5 | да | да | да | 1 | 18 | 5 | 4 | 0.800 | 1938 | нет | нет | 0 | 0 | 558 |
| q07 | main | needle | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 18 | 5 | 4 | 0.800 | 3371 | нет | нет | 18 | 13 | 2300 |
| q07 | main | needle | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 17 | 5 | 4 | 0.800 | 987 | нет | нет | 17 | 12 | 2115 |
| q08 | main | comparison | vector | fixed | 20 | 5 | да | нет | нет | 2 | 20 | 5 | 4 | 0.800 | 3112 | нет | нет | 0 | 0 | 833 |
| q08 | main | comparison | vector | structural | 20 | 5 | да | нет | нет | 1 | 20 | 5 | 4 | 0.800 | 1398 | нет | нет | 0 | 0 | 514 |
| q08 | main | comparison | vector_filter | fixed | 20 | 5 | да | нет | нет | 2 | 20 | 5 | 4 | 0.800 | 3112 | нет | нет | 20 | 15 | 3073 |
| q08 | main | comparison | vector_filter | structural | 20 | 5 | да | да | нет | 4 | 20 | 5 | 3 | 0.600 | 2195 | нет | нет | 20 | 15 | 3114 |
| q08 | main | comparison | hybrid | fixed | 20 | 5 | да | нет | нет | 3 | 20 | 5 | 4 | 0.800 | 3956 | нет | нет | 0 | 0 | 488 |
| q08 | main | comparison | hybrid | structural | 20 | 5 | да | нет | нет | 1 | 20 | 5 | 4 | 0.800 | 2086 | нет | нет | 0 | 0 | 593 |
| q08 | main | comparison | hybrid_rewrite | fixed | 20 | 5 | да | нет | нет | — | 14 | 1 | 1 | 1.000 | 800 | нет | нет | 14 | 13 | 1946 |
| q08 | main | comparison | hybrid_rewrite | structural | 20 | 5 | да | нет | нет | — | 16 | 0 | 0 | 0.000 | 0 | да | нет | 16 | 16 | 2432 |
| q09 | main | control | vector | fixed | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 3990 | нет | да | 0 | 0 | 540 |
| q09 | main | control | vector | structural | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 2267 | нет | да | 0 | 0 | 624 |
| q09 | main | control | vector_filter | fixed | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 2743 | нет | да | 20 | 15 | 2999 |
| q09 | main | control | vector_filter | structural | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 2114 | нет | да | 20 | 15 | 3508 |
| q09 | main | control | hybrid | fixed | 20 | 5 | нет | нет | нет | — | 10 | 5 | 5 | 1.000 | 3990 | нет | да | 0 | 0 | 584 |
| q09 | main | control | hybrid | structural | 20 | 5 | нет | нет | нет | — | 10 | 5 | 5 | 1.000 | 2267 | нет | да | 0 | 0 | 593 |
| q09 | main | control | hybrid_rewrite | fixed | 20 | 5 | нет | нет | нет | — | 17 | 0 | 0 | 0.000 | 0 | да | нет | 17 | 17 | 2037 |
| q09 | main | control | hybrid_rewrite | structural | 20 | 5 | нет | нет | нет | — | 20 | 0 | 0 | 0.000 | 0 | да | нет | 20 | 20 | 1695 |
| q10 | main | control_lex | vector | fixed | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 3714 | нет | да | 0 | 0 | 655 |
| q10 | main | control_lex | vector | structural | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 1685 | нет | да | 0 | 0 | 709 |
| q10 | main | control_lex | vector_filter | fixed | 20 | 5 | нет | нет | нет | — | 20 | 4 | 4 | 1.000 | 1684 | нет | да | 20 | 16 | 3082 |
| q10 | main | control_lex | vector_filter | structural | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 475 | нет | да | 20 | 15 | 2004 |
| q10 | main | control_lex | hybrid | fixed | 20 | 5 | нет | нет | нет | — | 10 | 5 | 5 | 1.000 | 3714 | нет | да | 0 | 0 | 592 |
| q10 | main | control_lex | hybrid | structural | 20 | 5 | нет | нет | нет | — | 10 | 5 | 5 | 1.000 | 1685 | нет | да | 0 | 0 | 568 |
| q10 | main | control_lex | hybrid_rewrite | fixed | 20 | 5 | нет | нет | нет | — | 16 | 1 | 1 | 1.000 | 800 | нет | да | 16 | 15 | 1998 |
| q10 | main | control_lex | hybrid_rewrite | structural | 20 | 5 | нет | нет | нет | — | 18 | 2 | 2 | 1.000 | 570 | нет | да | 18 | 16 | 2201 |

## 3. Сводка по вариантам и индексам

### 3.1. Основной набор (8 факт-вопросов + 2 контроля)

| variant | index | строк | recall@20 | recall@5 | hit@1 | MRR | мусор | мусор chars | возвращено | garbage rate | ctx chars | пустых | пустых слотов | дублей | false_accept | медиана ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| vector | fixed | 10 | 8/8 | 6/8 | 2/8 | 0.594 | 42 | 28528 | 50 | 0.840 | 34462 | 0 | 0 | 0 | 2 | 612 |
| vector | structural | 10 | 8/8 | 6/8 | 5/8 | 0.792 | 42 | 16125 | 50 | 0.840 | 18706 | 0 | 0 | 0 | 2 | 597 |
| vector_filter | fixed | 10 | 8/8 | 5/8 | 4/8 | 0.688 | 37 | 22098 | 44 | 0.841 | 27243 | 1 | 6 | 0 | 2 | 3072 |
| vector_filter | structural | 10 | 8/8 | 7/8 | 5/8 | 0.719 | 38 | 12022 | 47 | 0.809 | 15078 | 0 | 3 | 0 | 2 | 3061 |
| hybrid | fixed | 10 | 8/8 | 5/8 | 2/8 | 0.542 | 43 | 29458 | 50 | 0.860 | 34592 | 0 | 0 | 0 | 2 | 582 |
| hybrid | structural | 10 | 7/8 | 6/8 | 4/8 | 0.692 | 42 | 17169 | 50 | 0.840 | 19750 | 0 | 0 | 0 | 2 | 593 |
| hybrid_rewrite | fixed | 10 | 8/8 | 6/8 | 5/8 | 0.750 | 30 | 19138 | 37 | 0.811 | 24285 | 1 | 13 | 0 | 1 | 2092 |
| hybrid_rewrite | structural | 10 | 8/8 | 7/8 | 6/8 | 0.875 | 29 | 10802 | 37 | 0.784 | 13913 | 2 | 13 | 0 | 1 | 2060 |

### 3.2. Token set (3 вопроса с точными токенами)

| variant | index | строк | recall@20 | recall@5 | hit@1 | MRR | мусор | мусор chars | возвращено | garbage rate | ctx chars | пустых | пустых слотов | дублей | false_accept | медиана ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| vector | fixed | 3 | 2/3 | 2/3 | 1/3 | 0.500 | 13 | 9188 | 15 | 0.867 | 10787 | 0 | 0 | 0 | 0 | 643 |
| vector | structural | 3 | 2/3 | 2/3 | 1/3 | 0.500 | 13 | 4193 | 15 | 0.867 | 5202 | 0 | 0 | 0 | 0 | 968 |
| vector_filter | fixed | 3 | 2/3 | 2/3 | 1/3 | 0.500 | 6 | 4236 | 8 | 0.750 | 5835 | 1 | 7 | 0 | 0 | 2843 |
| vector_filter | structural | 3 | 2/3 | 2/3 | 2/3 | 0.667 | 8 | 3746 | 10 | 0.800 | 4755 | 1 | 5 | 0 | 0 | 2473 |
| hybrid | fixed | 3 | 3/3 | 3/3 | 2/3 | 0.778 | 12 | 8391 | 15 | 0.800 | 10789 | 0 | 0 | 0 | 0 | 602 |
| hybrid | structural | 3 | 3/3 | 3/3 | 3/3 | 1.000 | 12 | 4089 | 15 | 0.800 | 5677 | 0 | 0 | 0 | 0 | 801 |
| hybrid_rewrite | fixed | 3 | 3/3 | 3/3 | 3/3 | 1.000 | 11 | 7534 | 14 | 0.786 | 9932 | 0 | 1 | 0 | 0 | 2744 |
| hybrid_rewrite | structural | 3 | 3/3 | 3/3 | 3/3 | 1.000 | 10 | 2640 | 13 | 0.769 | 4228 | 0 | 2 | 0 | 0 | 2143 |

### 3.3. Контроли и ложное принятие (q09/q10)

| qid | variant | index | возвращено | false_accept | top1 (cosine) | top1 (rerank) | мусор |
|---|---|---|---|---|---|---|---|
| q09 | vector | fixed | 5 | да | 0.189 | — | 5 |
| q09 | vector | structural | 5 | да | 0.208 | — | 5 |
| q09 | vector_filter | fixed | 5 | да | 0.149 | 0.992 | 5 |
| q09 | vector_filter | structural | 5 | да | 0.208 | 0.979 | 5 |
| q09 | hybrid | fixed | 5 | да | 0.189 | — | 5 |
| q09 | hybrid | structural | 5 | да | 0.208 | — | 5 |
| q09 | hybrid_rewrite | fixed | 0 | нет | — | — | 0 |
| q09 | hybrid_rewrite | structural | 0 | нет | — | — | 0 |
| q10 | vector | fixed | 5 | да | 0.231 | — | 5 |
| q10 | vector | structural | 5 | да | 0.252 | — | 5 |
| q10 | vector_filter | fixed | 4 | да | 0.173 | 0.701 | 4 |
| q10 | vector_filter | structural | 5 | да | 0.252 | 0.890 | 5 |
| q10 | hybrid | fixed | 5 | да | 0.231 | — | 5 |
| q10 | hybrid | structural | 5 | да | 0.252 | — | 5 |
| q10 | hybrid_rewrite | fixed | 1 | да | — | 0.540 | 1 |
| q10 | hybrid_rewrite | structural | 2 | да | — | 0.767 | 2 |

### 3.4. Token set, все 24 строки

| qid | set | type | variant | index | k_before | k_after | recall_before | recall_after | hit@1 | MRR rank | pool | returned | garbage | rate | ctx chars | empty | false_accept | reranked | filtered | latency ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| t01 | token | java/function | vector | fixed | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 3463 | нет | нет | 0 | 0 | 563 |
| t01 | token | java/function | vector | structural | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 1236 | нет | нет | 0 | 0 | 1100 |
| t01 | token | java/function | vector_filter | fixed | 20 | 5 | да | да | нет | 2 | 20 | 5 | 4 | 0.800 | 3457 | нет | нет | 20 | 15 | 2843 |
| t01 | token | java/function | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3244 | нет | нет | 20 | 15 | 2903 |
| t01 | token | java/function | hybrid | fixed | 20 | 5 | да | да | да | 1 | 15 | 5 | 4 | 0.800 | 3442 | нет | нет | 0 | 0 | 602 |
| t01 | token | java/function | hybrid | structural | 20 | 5 | да | да | да | 1 | 15 | 5 | 4 | 0.800 | 1243 | нет | нет | 0 | 0 | 591 |
| t01 | token | java/function | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 17 | 4 | 3 | 0.750 | 2674 | нет | нет | 17 | 13 | 2744 |
| t01 | token | java/function | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 17 | 3 | 2 | 0.667 | 1851 | нет | нет | 17 | 14 | 2661 |
| t02 | token | error/exception | vector | fixed | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 3971 | нет | нет | 0 | 0 | 643 |
| t02 | token | error/exception | vector | structural | 20 | 5 | нет | нет | нет | — | 20 | 5 | 5 | 1.000 | 2164 | нет | нет | 0 | 0 | 968 |
| t02 | token | error/exception | vector_filter | fixed | 20 | 5 | нет | нет | нет | — | 20 | 0 | 0 | 0.000 | 0 | да | нет | 20 | 20 | 2868 |
| t02 | token | error/exception | vector_filter | structural | 20 | 5 | нет | нет | нет | — | 20 | 0 | 0 | 0.000 | 0 | да | нет | 20 | 20 | 2473 |
| t02 | token | error/exception | hybrid | fixed | 20 | 5 | да | да | нет | 3 | 19 | 5 | 4 | 0.800 | 3633 | нет | нет | 0 | 0 | 491 |
| t02 | token | error/exception | hybrid | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 2190 | нет | нет | 0 | 0 | 801 |
| t02 | token | error/exception | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 19 | 5 | 4 | 0.800 | 3316 | нет | нет | 19 | 14 | 2756 |
| t02 | token | error/exception | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 19 | 5 | 4 | 0.800 | 866 | нет | нет | 19 | 14 | 1740 |
| t03 | token | version | vector | fixed | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 3353 | нет | нет | 0 | 0 | 762 |
| t03 | token | version | vector | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1802 | нет | нет | 0 | 0 | 544 |
| t03 | token | version | vector_filter | fixed | 20 | 5 | да | да | да | 1 | 20 | 3 | 2 | 0.667 | 2378 | нет | нет | 20 | 17 | 2009 |
| t03 | token | version | vector_filter | structural | 20 | 5 | да | да | да | 1 | 20 | 5 | 4 | 0.800 | 1511 | нет | нет | 20 | 15 | 2237 |
| t03 | token | version | hybrid | fixed | 20 | 5 | да | да | да | 1 | 18 | 5 | 4 | 0.800 | 3714 | нет | нет | 0 | 0 | 957 |
| t03 | token | version | hybrid | structural | 20 | 5 | да | да | да | 1 | 19 | 5 | 4 | 0.800 | 2244 | нет | нет | 0 | 0 | 1001 |
| t03 | token | version | hybrid_rewrite | fixed | 20 | 5 | да | да | да | 1 | 18 | 5 | 4 | 0.800 | 3942 | нет | нет | 18 | 13 | 1910 |
| t03 | token | version | hybrid_rewrite | structural | 20 | 5 | да | да | да | 1 | 19 | 5 | 4 | 0.800 | 1511 | нет | нет | 19 | 14 | 2143 |

## 4. Rewrite A/B: исходный и переписанный запрос

Одинаковый pipeline/бюджет/порог/реранкер; переписанные строки — из основной матрицы `hybrid_rewrite`, исходные — из `-ab.jsonl`.

| qid | index | rewrite | queries | recall_before O/R | recall_after O/R | hit@1 O/R | мусор O/R | ctx chars O/R |
|---|---|---|---|---|---|---|---|---|
| q01 | fixed | да | What is the type of the conditionExpression field in the SequenceFlow class?; conditionExpression field type in SequenceFlow class | да/да | да/нет | нет/нет | 4/5 | 3568/3085 |
| q01 | structural | да | What is the type of the conditionExpression field in the SequenceFlow class?; conditionExpression field type in SequenceFlow class | да/да | да/да | нет/да | 4/4 | 2731/1890 |
| q02 | fixed | да | How does BooleanDataObject convert a String to a value in the setValue method?; BooleanDataObject setValue String conversion | да/да | да/да | да/да | 4/4 | 2722/2102 |
| q02 | structural | да | How does BooleanDataObject convert a String to a value in the setValue method?; BooleanDataObject setValue String conversion | да/да | да/да | да/да | 4/4 | 1872/1872 |
| q03 | fixed | да | Which attribute of the process element in BPMN 2.0 is mandatory and what is it mapped to?; BPMN 2.0 process element required attribute mapping | да/да | да/да | да/да | 4/4 | 3938/3961 |
| q03 | structural | да | Which attribute of the process element in BPMN 2.0 is mandatory and what is it mapped to?; BPMN 2.0 process element required attribute mapping | да/да | да/да | нет/да | 4/4 | 2588/1978 |
| q04 | fixed | да | Flowable 8 check if a process instance can be migrated without performing the migration; Flowable process instance migration validation dry run; Flowable 8 validate process instance migration without executing migration | да/да | да/да | нет/нет | 0/3 | 1526/3150 |
| q04 | structural | да | Flowable 8 check if a process instance can be migrated without performing the migration; Flowable process instance migration validation dry run; Flowable 8 validate process instance migration without executing migration | да/да | да/да | да/нет | 2/3 | 2658/2449 |
| q05 | fixed | да | Which gateway in the vacationRequest process decides whether the vacation is approved; vacationRequest process gateway approval decision | да/да | да/да | да/да | 2/4 | 2320/3112 |
| q05 | structural | да | Which gateway in the vacationRequest process decides whether the vacation is approved; vacationRequest process gateway approval decision | да/да | да/да | да/да | 2/4 | 1243/1415 |
| q06 | fixed | да | What determines the direction of transitions between process elements?; what defines the direction of sequence flow between process elements; direction of flow between process elements in BPMN | да/да | нет/да | нет/да | 0/4 | 0/3904 |
| q06 | structural | да | What determines the direction of transitions between process elements?; what defines the direction of sequence flow between process elements; direction of flow between process elements in BPMN | нет/да | нет/да | нет/да | 0/4 | 0/2752 |
| q07 | fixed | да | What JDBC URL is specified for standalone H2 in the Flowable tutorial?; Flowable tutorial standalone H2 JDBC URL | да/да | да/да | да/да | 0/4 | 793/3371 |
| q07 | structural | да | What JDBC URL is specified for standalone H2 in the Flowable tutorial?; Flowable tutorial standalone H2 JDBC URL | да/да | да/да | да/да | 0/4 | 273/987 |
| q08 | fixed | да | Compare which attributes are defined for the process element in the documentation and in the vacationRequest process | да/да | нет/нет | нет/нет | 3/1 | 3087/800 |
| q08 | structural | да | Compare which attributes are defined for the process element in the documentation and in the vacationRequest process | да/да | нет/нет | нет/нет | 2/0 | 1471/0 |
| q09 | fixed | да | What does the corpus say about Kubernetes and Helm? | нет/нет | нет/нет | нет/нет | 0/0 | 0/0 |
| q09 | structural | да | What does the corpus say about Kubernetes and Helm? | нет/нет | нет/нет | нет/нет | 0/0 | 0/0 |
| q10 | fixed | да | Flowable 8 Kubernetes Helm; Flowable Kubernetes Helm chart; Flowable 8 Helm Kubernetes deployment | нет/нет | нет/нет | нет/нет | 0/1 | 0/800 |
| q10 | structural | да | Flowable 8 Kubernetes Helm; Flowable Kubernetes Helm chart; Flowable 8 Helm Kubernetes deployment | нет/нет | нет/нет | нет/нет | 0/2 | 0/570 |
| t01 | fixed | да | What does the getConditionExpression method in SequenceFlow return? | да/да | да/да | да/да | 1/3 | 1588/2674 |
| t01 | structural | да | What does the getConditionExpression method in SequenceFlow return? | да/да | да/да | да/да | 2/2 | 1851/1851 |
| t02 | fixed | да | What exception does Flowable throw if generated ID is too long?; Flowable generated ID too long exception; FlowableException generated ID length | да/да | да/да | да/да | 0/4 | 799/3316 |
| t02 | structural | да | What exception does Flowable throw if generated ID is too long?; Flowable generated ID too long exception; FlowableException generated ID length | да/да | да/да | да/да | 0/4 | 579/866 |
| t03 | fixed | да | minimum JDK version required for Flowable; Flowable minimum supported JDK version; What JDK version is required for Flowable | да/да | да/да | да/да | 1/4 | 1599/3942 |
| t03 | structural | да | minimum JDK version required for Flowable; Flowable minimum supported JDK version; What JDK version is required for Flowable | да/да | да/да | да/да | 1/4 | 1352/1511 |

### 4.1. Rewrite-журнал: латентность и токены

- rewrite-запросов: 13, медиана 1255 ms, max 2051 ms; токены prompt/completion/total: 2977/1841/4818; отклонено: 0, forced-токенов: 0.

## 5. Sensitivity порога `t_rerank`

0.5 — основная таблица; 0.3/0.7 — проверка чувствительности на тех же закэшированных score. Значения зафиксированы до прогона, а не выбраны по лучшему числу.

| variant | index | threshold | recall@5 main | recall@5 token | garbage rate | возвращено | пустых | ctx chars |
|---|---|---|---|---|---|---|---|---|
| vector_filter | fixed | 0.3 | 5/8 | 2/3 | 0.842 | 57 | 0 | 35819 |
| vector_filter | fixed | 0.5 | 5/8 | 2/3 | 0.827 | 52 | 2 | 33078 |
| vector_filter | fixed | 0.7 | 5/8 | 2/3 | 0.812 | 48 | 2 | 31386 |
| vector_filter | structural | 0.3 | 8/8 | 2/3 | 0.793 | 58 | 1 | 20435 |
| vector_filter | structural | 0.5 | 7/8 | 2/3 | 0.807 | 57 | 1 | 19833 |
| vector_filter | structural | 0.7 | 7/8 | 2/3 | 0.776 | 49 | 2 | 18088 |
| hybrid_rewrite | fixed | 0.3 | 6/8 | 3/3 | 0.792 | 53 | 1 | 35779 |
| hybrid_rewrite | fixed | 0.5 | 6/8 | 3/3 | 0.804 | 51 | 1 | 34217 |
| hybrid_rewrite | fixed | 0.7 | 6/8 | 3/3 | 0.767 | 43 | 3 | 27910 |
| hybrid_rewrite | structural | 0.3 | 7/8 | 3/3 | 0.778 | 54 | 1 | 19459 |
| hybrid_rewrite | structural | 0.5 | 7/8 | 3/3 | 0.780 | 50 | 2 | 18141 |
| hybrid_rewrite | structural | 0.7 | 7/8 | 3/3 | 0.761 | 46 | 2 | 16669 |

## 6. По типам вопросов

### 6.1. `structural`

| type | вопросов | vector | vector_filter | hybrid | hybrid_rewrite |
|---|---|---|---|---|---|
| java | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| docs | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| bpmn | 1 | 1/1 | 1/1 | 1/1 | 1/1 |
| paraphrase | 1 | 0/1 | 0/1 | 0/1 | 1/1 |
| needle | 1 | 1/1 | 1/1 | 1/1 | 1/1 |
| comparison | 1 | 0/1 | 1/1 | 0/1 | 0/1 |
| control | 2 | false_accept 2 | false_accept 2 | false_accept 2 | false_accept 1 |
| token | 3 | 2/3 | 2/3 | 3/3 | 3/3 |

### 6.2. `fixed`

| type | вопросов | vector | vector_filter | hybrid | hybrid_rewrite |
|---|---|---|---|---|---|
| java | 2 | 2/2 | 1/2 | 2/2 | 1/2 |
| docs | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| bpmn | 1 | 1/1 | 1/1 | 0/1 | 1/1 |
| paraphrase | 1 | 0/1 | 0/1 | 0/1 | 1/1 |
| needle | 1 | 1/1 | 1/1 | 1/1 | 1/1 |
| comparison | 1 | 0/1 | 0/1 | 0/1 | 0/1 |
| control | 2 | false_accept 2 | false_accept 2 | false_accept 2 | false_accept 1 |
| token | 3 | 2/3 | 2/3 | 3/3 | 3/3 |

## 7. Chunking: `fixed` против `structural`

### 7.1. `k_after = 5` и `context chars`

| variant | fixed recall@5 | structural recall@5 | fixed мусор | structural мусор | fixed ctx chars | structural ctx chars |
|---|---|---|---|---|---|---|
| vector | 6/8 | 6/8 | 0.840 | 0.840 | 34462 | 18706 |
| vector_filter | 5/8 | 7/8 | 0.841 | 0.809 | 27243 | 15078 |
| hybrid | 5/8 | 6/8 | 0.860 | 0.840 | 34592 | 19750 |
| hybrid_rewrite | 6/8 | 7/8 | 0.811 | 0.784 | 24285 | 13913 |

Равный бюджет 3000 символов (k переменный, добор по выдаче):

| variant | fixed recall | structural recall | fixed мусор | structural мусор | fixed символов | structural символов | класс |
|---|---|---|---|---|---|---|---|
| vector | 6/8 | 6/8 | 0.778 | 0.904 | 25346 | 28478 | fixed |
| vector_filter | 5/8 | 8/8 | 0.837 | 0.891 | 24964 | 26592 | mixed |
| hybrid | 5/8 | 6/8 | 0.811 | 0.901 | 25086 | 27662 | mixed |
| hybrid_rewrite | 6/8 | 7/8 | 0.800 | 0.895 | 24883 | 27911 | mixed |

### 7.2. Вывод по chunking

на равном бюджете 3 000 символов безусловного победителя нет: `fixed` доминирует на `vector`; mixed (ни один не доминирует) на `vector_filter`, `hybrid`, `hybrid_rewrite`. `fixed` не побеждает за счёт длины чанков; вывод — только «на этом наборе».

Отдельно: в дне 22 `structural` уже был лучше по hit@1/MRR (5/8 против 3/8, MRR 0.792 против 0.594). День 23 проверяет, меняется ли вывод с реранком, лексикой и rewrite; победитель объявляется только при не худшем recall и меньшем/равном мусоре на сопоставимом бюджете.

## 8. Latency на машине прогона

| variant | index | forward медиана ms | forward max ms | загрузка ms | rerank-пар | медиана строки ms |
|---|---|---|---|---|---|---|
| vector | fixed | n/a | n/a | n/a | 0 | 629 |
| vector | structural | n/a | n/a | n/a | 0 | 624 |
| vector_filter | fixed | 2234 | 2496 | 9245 | 260 | 2999 |
| vector_filter | structural | 2084 | 2551 | 0 | 260 | 2947 |
| hybrid | fixed | n/a | n/a | n/a | 0 | 584 |
| hybrid | structural | n/a | n/a | n/a | 0 | 593 |
| hybrid_rewrite | fixed | 1488 | 2093 | 0 | 202 | 2147 |
| hybrid_rewrite | structural | 1256 | 2082 | 0 | 214 | 2115 |

Загрузка модели (первый rerank-вызов) отдельно от forward: `rerank_load_ms` max = 9245; в forward `rerank_score_ms` не входит.

## 9. Ограничения

- 10 основных вопросов — 10 п.п.; token set — 3 вопроса: выводы по типам — направление, а не обещание качества;
- порог 0.5 зафиксирован до прогона, sensitivity 0.3/0.7 — не калибровка под приёмочный набор;
- rewrite один: одна модель, один промпт, без multi-query/декомпозиции;
- LLM-судья и массовая answer-eval не входят в P1; end-to-end проверяется отдельным сценарием;
- latency зависит от CPU, потоков, кэша и версий `torch`/`transformers`;
- оба индекса сравниваются на одном наборе и одном бюджете; смешивать `fixed`/`structural` в одной выдаче нельзя.
