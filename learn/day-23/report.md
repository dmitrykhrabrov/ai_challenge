# Отчёт day-23

Сдано: 12 из 12 сценариев протокола; P1 — 4 варианта × 2 индекса, 80+24 строки, 52 rerank-запроса, sensitivity 0,3/0,5/0,7, FTS5/BM25, rewrite, отчёт `rag-eval.md` и ролик.

В ролик входят: S-rerank, S-lexical, S-rewrite, S-matrix, S-chunking, S-endtoend.

Прогон: `p1-2` — 104 строки основной матрицы (80 main + 24 token), 26 строк A/B, 13 строк rewrite-лога, 52 rerank-строки; отчёт `learn/day-23/rag-eval.md`. Повторный прогон fix-1 — 8 из 8 (S-rerank, S-rewrite, S-chunking, S-report, S-matrix, S-endtoend, S-reranker-unavailable, S-tests), остальные 4 сценария без изменений; итог 12 из 12.

Ролик: `data/video/day23_20261207_094121` (final.mp4, 4:54, 1280×720, VP9/AAC, озвучка ru-RU-SvetlanaNeural; все 10 вопросов и обе версии индекса в кадре).
