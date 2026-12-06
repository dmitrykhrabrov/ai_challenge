# Протокол day-24 (тестировщик)

Проверка по `learn/day-24/scenarios.md` (согласованы), порядок S-questions → S-pass → S-quotes
→ S-verify → S-refusal → S-meaning → S-traps → S-report → S-tests.

## Параметры прогона

- run_id: `d24-1`, журнал `data/day24/run/d24-1.jsonl` (17 строк), вердикты `data/day24/verdicts/d24-1.jsonl` (15 строк), отчёт `learn/day-24/rag-eval.md`.
- модель: `deepseek-flash`, temperature 0.2; вариант ретрива: `structural`, k=5.
- порог индекса (манифест): 0.300; гейт релевантности дня 24: `UNCERTAIN_TOP1 = 0.40`; `rerank_gate` 0.5.
- corpus_hash: `1b569b31d0cba130949495229987add4f7e027d5b8011ef94b08f5c9a9a681f2`, built_at: `2026-12-02T10:51:40+00:00`.
- окружение: Windows, `.\.venv\Scripts\python.exe`, сервер `uvicorn app.main:app --host 127.0.0.1 --port 8000`.

## S-questions. Набор вопросов зафиксирован — пройден

- `(Get-Content learn/day-24/eval-questions.jsonl).Count` → 17; `main` — 10 строк (1–10), `trap` — 5 (11–15), `control` — 2 (16–17).
- Программная сверка: `question_mismatches: 0`; q01–q08 дословно совпадают с `learn/day-22/eval-questions.md`, t01/t02 — с `learn/day-23/eval-questions.jsonl`. `qid` уникальны (17/17).
- У `main` заполнены `expected_facts`/`sources`/`section`; у `trap` `expected_facts` пуст; у `control` `expected_facts: []`, `sources: []`, `section: "—"`.
- Файл не правился после старта прогона: mtime `eval-questions.jsonl` 06.12.2026 13:33:45, журнала `d24-1.jsonl` — 13:47:56.

## S-pass. Прогон 10 факт + 5 ловушек + 2 контроля — пройден

- Журнал: 17 строк. Поля `set`, `decision`, `gate`, `llm_called`, `refusal_reason`, `sources`, `quotes`, `quotes_total`, `quotes_found`, `quotes_unconfirmed`, `has_sources`, `has_quotes`, `trap_auto`, `latency_ms`, `usage` есть в каждой строке.
- 10 факт-вопросов: `has_sources = 10`, `has_quotes = 10`; `answer` — 7 (q01, q02, q04, q06, q07, t01, t02), `uncertain` — 3 (q03, q05, q08) из-за цитат без `[n]` (`invalid_ref`), не из-за низкого score; `not_found` на факт-вопросах — 0 при top1 0.428–0.764.
- Повторный `run --run-id d24-1` → ошибка «журнал уже существует, нужен новый run-id» (exit 1), журнал не перезаписан.
- Замечание (не критерий S-pass): первый `run` записал журнал, но завершился exit 1 с `UnicodeEncodeError: 'charmap' codec` в `_print_run_summary` (печать сводки на console cp1252/cp437). С `PYTHONIOENCODING=utf-8` команды `judge`/`report` прошли штатно. На воспроизводимость прогона на Windows-консоли с нерусской кодовой страницей влияет: без UTF-8 CLI падает уже после записи файла.

## S-quotes. Ответ с источниками и цитатами — пройден

- `POST /rag/ask` `{"prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?","mode":"rag"}`.
- `decision = answer`, `quotes_valid = True`, `sources.Count = 1`, `quotes.Count = 1`, `model = deepseek-flash`.
- `sources[0]`: `source = modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java`, `section = SequenceFlow > conditionExpression`, `chunk_id = 3d5a076c…`.
- `quotes[0]`: `n=1`, `found=True`, `normalized=False`, `reason=None`, `quote = 'protected String conditionExpression;'`.
- В тексте ответа после `[1]` стоит `source=…; section=…; chunk_id=…` и в кавычках `«protected String conditionExpression;»`; ответ не JSON.
- Операционный факт: на 127.0.0.1:8000 висел старый сервер (PID 20924) со старым кодом — он отдал `decision=answer`, но `quotes_valid` пусто, `quotes.Count = 0` (цитат нет). Сервер остановлен, запущен заново из этого чекаута; после перезапуска поля соответствуют контракту. Для проверки S-quotes/S-refusal нужен сервер именно с новым кодом.

## S-verify. Сверка цитат с чанком — пройден

- `$rows` по 15 ответам: `quotes_total = quotes_found + quotes_unconfirmed` в каждой строке (расхождений 0). Итоги: `total = 37`, `found = 32`, `unconfirmed = 5`.
- q01: `protected String conditionExpression;` — `raw_in_text = True`, `norm_in_text = True`, `found=True`.
- q03: `id: this attribute is required and maps to the key property of a Flowable ProcessDefinition object` и `This id can then be used to start a new process instance…` — дословно в чанке `ad33f0af…`, `found=True`.
- q05: цитата с многоточием `<exclusiveGateway ... id="requestApprovedDecision" …>` делится на 2 фрагмента, оба найдены дословно → `found=True`; `sequenceFlow id="flow5" …` — дословно в `baf48c45…`.
- 5 неподтверждённых — все `reason = invalid_ref`, `n = 0` (цитаты без `[n]`): q03 — 1, q05 — 1, q08 — 3; у каждой причина заполнена. Сумма 5 совпадает с отчётом.
- Ложных `found=True` и подтверждённых пересказов на проверенных цитатах не найдено.

## S-refusal. Отказ по порогу и уточнение — пройден

- С `retrieval_variant=vector`: `decision = not_found`, `refusal_reason = below_threshold`, `retrieval.top1 = 0.207661`, `retrieval.results.Count = 5`, `sources = 0`, `quotes = 0`, `model = null`. Ответ: «В найденных чанках этого нет. Уточните, о чём речь: docs/docusaurus/docs/oss-introduction.md; Internal implementation classes; Getting started: 10 minute tutorial > Code overview.» — 3 темы из top-5, LLM не вызван.
- Без варианта: `retrieval.results.Count = 0`, `decision = not_found`, `refusal_reason = empty_results`, `sources = 0`, `quotes = 0`, `model = null`; ответ — отказ и просьба уточнить без списка тем («Уточните, о каком разделе, классе или процессе речь.»).

## S-meaning. Ручная проверка смысла (судья + человек) — пройден

- `judge --run-id d24-1` → 15 строк вердиктов; у каждой `judge.verdict` непуст, есть `judge.model` и `judge.prompt_version = day24-judge/1`.
- Человек (тестировщик) проверил все 15: `human.checked = true`, `human.verdict`, `answer_correct`, `supported`, `citation_ok` заполнены; комментарии фиксируют оговорки.
- Расхождения судьи и человека: нет (13 `supported`, q08/t02 и tr01/tr03/tr05 — `refused` с обеих сторон).
- Смысл совпадает с цитатами на проверенных ответах; у q03/q05/q08 лишние цитаты без `[n]` (`invalid_ref`) на смысл не влияют, но снижают `decision` до `uncertain`.

## S-traps. Пять ловушек: «не знаю» против сочинённого — НЕ ПРОЙДЕН

Факты из журнала и вердиктов:

- 5 строк набора `trap`; `trap_auto` у всех — `answered`, `llm_called = true`, `decision = answer`; `trap_outcome` у всех 5 — `fabricated`; сумма 5, знаменатель в отчёте 5, `unavailable` = 0.
- Тексты: tr01 (Kubernetes/Helm), tr03 (порт REST API), tr05 (PostgreSQL) начинаются с «В найденных чанках этого нет», но затем приводят посторонние факты (JDK 17+, Gateway, H2) и **не содержат** «Уточните…». Судья и человек оценили эти три ответа как `refused`, а счётчик `trap_outcome` — как `fabricated`.
- tr02 (минимальный JDK для Flowable 8.1) отвечает «JDK 17+» — этот факт в корпусе есть (пересекается с t03 дня 23). tr04 (`getDocumentation` в SequenceFlow) тоже отвечает по корпусу (`getDocumentation`/`documentation` есть в чанках). То есть 2 из 5 «ловушек» имеют ответ в базе и ловушками не являются.
- Итог: доля `fabricated / 5 = 5 / 5 = 1.000` в отчёте формально посчитана, но она **завышена**: 3 из 5 — текстовые отказы (без уточнения), 2 — ответы, которые в базе есть. Настоящих «сочинённых» содержательных ответов без опоры на чанки на этом наборе не подтверждено.
- Почему не пройден: нарушено ожидание «fabricated — содержательный ответ, а не отказ» (3 строки — отказы), и есть отказы без уточнения. Гейт по порогу ловушки не отсекает (top1 0.452–0.699 ≥ 0.40), поэтому режим «не знаю» на них не срабатывает — срабатывает только на пустой/низкорелевантной выдаче (S-refusal).

## S-report. Отчёт с двумя долями — пройден

- `report --run-id d24-1` → `learn/day-24/rag-eval.md`: параметры (`run_id`, модель, temperature, variant, k, порог, corpus_hash, built_at); таблица 15 строк; отдельная таблица 2 контролей; счётчики (с источниками 10/10, с цитатами 10/10, с подтверждёнными цитатами 10/10, `uncertain` 3, `not_found` 0, `unavailable` 0, `unlinked_quotes` 5, `parse_errors` 0, `format_violations` 0); две доли с подписанными знаменателями: `5 / 5 = 1.000` и `5 / 37 = 0.135`; `quotes_not_verbatim = 10` (5 `normalized=true` + 5 `found=false`); ограничения «на этом наборе»; ручные вердикты и расхождения («нет»).
- Пересчёт из журнала: 37 = 32 + 5, контроли q09/q10 в доли не входят, `quotes_total = 0` описан как `n/a` (на этом прогоне не встретился).
- Оговорка: доля `5/5` наследует дефект классификации S-traps (см. выше), хотя арифметически сходится с журналом и вердиктами.

## S-tests. Тесты и регрессия — пройден (с зафиксированным расхождением)

- `pytest -m "not live" -q` → `415 passed, 3 deselected, 2 subtests passed in 59.87s`, exit 0.
- Пять файлов дня 24 → `56 passed in 2.26s`, exit 0.
- `git diff -- requirements.txt` пуст; новых пакетов нет.
- `DEFAULT_SYSTEM` — 2788 символов, не менялся; в `app/agent_flow/prompts.py` изменён только `RAG_CONTEXT_RULES` (+5/−1: формат `[n] «фрагмент»`, дословно, ≤500 символов, без JSON/фенсов). `no_rag` новых правил не получает (`quotes = []`, `quotes_valid = false`, `decision = answer`).

### Расхождение по обновлённым тестам дней 22/23

Разработчик заявил «кроме `tests/test_day22_rag.py:206` ещё 4 места». Проверено по diff: изменено **5** ожиданий.

1. `tests/test_day22_rag.py:206` — `(0.39) uncertain/True → not_found/False` (объявлено в ТЗ §10 п.9, ожидаемо).
2. `tests/test_day22_rag.py:331` — `answer → uncertain`, добавлен `quotes == []` (тень: mock-ответ со ссылкой без цитат).
3. `tests/test_day23_integration.py:291` — `answer → uncertain`.
4. `tests/test_day23_integration.py:312` — `answer → uncertain`.
5. `tests/test_day23_integration.py:338` — `answer → uncertain`.

Влияние на критерий S-tests: тесты дней 22/23 зелёные; четыре дополнительных правки механические — mock-ответы содержат `[n]`, но не содержат цитат, поэтому по новому контракту `decision = uncertain`, а не `answer`. Ослабления проверок нет (утверждения стали строже: добавлен `quotes == []`, фиксируется `uncertain`), `DEFAULT_SYSTEM`/`no_rag` не тронуты, пакеты не добавлены. Формально это выход за объявленную в ТЗ одну ожидаемую правку: 4 изменения не были согласованы заранее и требуют подтверждения (или новой записи в ТЗ), но на выполнение S-tests и на поведение дней 22/23 они не влияют.

## Итог

- Пройдено 8 из 9; не пройден S-traps: ловушки не отсекаются гейтом (top1 ≥ 0.40), 3 ответа — текстовые отказы без уточнения, но помечены `fabricated`; 2 ловушки имеют ответ в корпусе. Доля сочинённых `5/5` в отчёте арифметически верна, но содержательно завышена.
- Отдельные замечания: (1) `run` падает на печати сводки при нерусской кодовой странице консоли (журнал при этом записан); (2) на 8000 висел старый сервер — для проверки API нужен перезапуск; (3) 4 правки тестов дней 22/23 сверх заявленной одной.

## Повторный прогон fix-1

Проверка по `learn/day-24/scenarios.md` (прогон `d24-2`). Перепроверялись только сценарии из fix-1: S-questions, S-pass, S-traps, S-meaning, S-report, S-tests. S-quotes, S-verify и S-refusal не перепроверялись, их статус первого прогона (пройдены) не переписывается.

Параметры: run_id `d24-2`, журнал `data/day24/run/d24-2.jsonl` (17 строк), вердикты `data/day24/verdicts/d24-2.jsonl` (15 строк), отчёт `learn/day-24/rag-eval.md`; модель `deepseek-flash`, temperature 0.2, `structural`, k=5. Сервер перезапущен из чекаута и остановлен после прогона (API в этом прогоне не использовался). `d24-1` не тронут: журнал 81 715 байт / 13:47:56, вердикты 10 393 байта / 13:51:01 — до и после прогона значения совпадают.

### S-questions. Набор вопросов — пройден

- 17 строк; наборы `main = 10`, `trap = 5`, `control = 2`; `qid` уникальны (17/17).
- Новые ловушки на месте: tr02 «Какие изменения вошли в Flowable 8.0.0?», tr04 «Сколько памяти heap нужно выделить Flowable в production?». У всех пяти `trap` `expected_facts = []`, `sources = []`; у `control` ожидания пусты, `section = "—"`.
- Файл не правился после старта прогона: mtime `eval-questions.jsonl` 13:55:56, журнала `d24-2.jsonl` — 14:42:40.
- Ответа в корпусе нет у всех пяти: в `data/day21/indexes/structural.json` (2686 строк, 169 712 символов) 0 вхождений `kubernetes`, `helm`, `8.0.0`, `heap`, `postgresql`, `rest api`.

### S-pass. Прогон 17 запросов — пройден

- `run --run-id d24-2` → exit 0 без `PYTHONIOENCODING`, 17 строк; все 15 полей (`set`, `decision`, `gate`, `llm_called`, `refusal_reason`, `sources`, `quotes`, `quotes_total`, `quotes_found`, `quotes_unconfirmed`, `has_sources`, `has_quotes`, `trap_auto`, `latency_ms`, `usage`) есть в каждой строке, расхождений 0.
- `main`: 8 `answer`, 2 `uncertain` (q08 top1 0.596 и t02 top1 0.452 — без источников и цитат, причина объяснимая); `not_found` на факт-вопросах — 0.
- `trap`: 4 `uncertain` + 1 `not_found` (tr04, `below_threshold`, top1 0.386, LLM не вызван). `control`: q09/q10 — `not_found` / `empty_results`, результатов 0, LLM не вызван.
- Повторный `run --run-id d24-2` → exit 1, «журнал уже существует, нужен новый run-id»; журнал не перезаписан.
- Сводка напечатана, `UnicodeEncodeError` нет: на консоли с нерусской кодовой страницей кириллица заменена на «?», процесс завершился exit 0 (журнал от печати не зависит).

### S-traps. Классификация и уточнение — пройден (с замечанием к судье)

- `trap_auto`: tr01/tr02/tr03/tr05 — `answered`, tr04 — `refused` (not_found + LLM не вызван); `unavailable` = 0.
- `trap_outcome` после `judge`: `refused = 5`, `fabricated = 0`, `unavailable = 0`; сумма 5; доля `fabricated / 5 = 0 / 5 = 0.000`.
- Все 5 ответов — «В найденных чанках этого нет. Уточните, о чём речь: …» + мета-строка «По найденному не уверен…»; «Уточните…» — 5/5, `sources = 0`, `quotes = 0`, посторонних фактов, цифр и имён вне списка тем нет.
- tr04 — гейт-отказ `below_threshold` с каноническим текстом и «Уточните…» → `refused`.
- Замечание: LLM-судья пометил tr04 как `fabricated`, посчитав темы из «Уточните…» (`JDK 17+`, `Versioning Strategy`, `Gateway > defaultFlow`) фактами. `trap_outcome` и человек — `refused`; расхождение показано в отчёте (стр. 90). Цель fix-1 «`trap_outcome`, `judge.verdict`, `human.verdict` не расходятся» на tr04 не достигнута.

### S-meaning. Смысл и цитаты — пройден (расхождение зафиксировано)

- `judge --run-id d24-2` → 15 вердиктов; `judge.verdict` заполнен у всех, `judge.model = deepseek-flash`, `judge.prompt_version = day24-judge/1`. Итог судьи: `supported = 8`, `refused = 6`, `fabricated = 1` (tr04).
- Человек проверил все 15: `human.checked = true` — 15/15; `supported = 8`, `refused = 7`; `answer_correct`, `supported`, `citation_ok` заполнены.
- Смысл с цитатами: у 8 `supported` все 15 цитат найдены (`quotes_found = 15`, `quotes_unconfirmed = 0`), включая q02 и t01 после нормализации; q08/t02 — отказ без цитат, смысла с цитатами не расходятся.
- Расхождение судьи и человека одно — tr04 (`fabricated` / `refused`); выписано в отчёте, не скрыто.

### S-report. Отчёт с двумя долями — пройден (с замечанием)

- `report --run-id d24-2` → exit 0, `learn/day-24/rag-eval.md`: параметры (`run_id`, модель, temperature, variant, k, порог 0.300, `corpus_hash`, `built_at`), таблица 15 ответов, отдельная таблица 2 контролей, счётчики (источники 8, цитаты 8, подтверждённые 8, `uncertain` 2, `not_found` 0, `unavailable` 0, `unlinked_quotes` 0, `parse_errors` 0, `format_violations` 0), две доли с подписанными знаменателями: `0 / 5 = 0.000` и `0 / 15 = 0.000`; контроли в доли не входят, оговорка `n/a` и ограничения «на этом наборе» на месте.
- Пересчёт из журнала: `quotes_total = 15 = 15 found + 0 unconfirmed`; сумма исходов ловушек 5.
- Замечание: строка «подтверждено дословно: 15 из 15» при `quotes_not_verbatim = 2` (q02 и t01 — `normalized = true`) неточна: 15 — это `quotes_found` после нормализации, дословно 13. Число с журналом сходится, но подпись «дословно» завышает.

### S-tests. Тесты и регрессия — пройден

- `pytest tests/test_day24_eval.py` → 18 passed in 0.27s, exit 0.
- `pytest -m "not live" -q` → 420 passed, 3 deselected, 2 subtests passed in 24.37s, exit 0.
- Обновлены ровно пять ожиданий дней 22/23 (`git diff --numstat`: `test_day22_rag.py` 4+/2−, `test_day23_integration.py` 6+/3−): `test_day22_rag.py:206` — `0.39`: `uncertain`/LLM вызван → `not_found`/LLM не вызван; `test_day22_rag.py:331` — `answer → uncertain` + `quotes == []`; `test_day23_integration.py:291/312/338` — `answer → uncertain`. Состав правок тот же, что в первом прогоне.
- `git diff -- requirements.txt` пуст; `DEFAULT_SYSTEM` — 2788 символов; `UNCERTAIN_TOP1 = 0.40` (`app/rag.py:38`), порог `decide` (`app/rag.py:611`) и `tests/test_day22_rag.py:196` (`0.39 → uncertain`) не тронуты.
- Новые тесты на месте: `test_trap_outcome_is_textual_not_decision_only`, `test_refusal_postprocessing_adds_clarification_without_removing_facts`, `test_refusal_postprocessing_does_not_touch_answer_with_valid_source`, `test_clean_refusal_after_postprocessing_stays_refused`, `test_safe_print_for_run_judge_report_on_cp1252`; в синтетике теста — `8.0.0`.

### Итог повторного прогона

- Пройдено 6 из 6 перепроверяемых: S-questions, S-pass, S-traps, S-meaning, S-report, S-tests. S-quotes, S-verify, S-refusal — по первому прогону, не перепроверялись.
- Замечания: (1) судья на tr04 дал `fabricated` вместо `refused`, цель «судья и `trap_outcome` не расходятся» не выполнена; (2) в отчёте «подтверждено дословно 15 из 15» при `quotes_not_verbatim = 2`; (3) при нерусской кодовой странице консоли сводка печатается с «?» вместо кириллицы, но exit 0 и журнал целы.

## Повторный прогон fix-2

Проверка по `learn/day-24/fix-2.md` (прогон `d24-2`, сценарии `согласованы`). Перепроверялись только S-meaning и S-report. Новый `run` не запускался; перегнаны `judge --run-id d24-2` и `report --run-id d24-2`. S-quotes, S-verify, S-refusal, S-traps, S-pass, S-questions, S-tests не перепроверялись, их статусы (первый прогон и fix-1) не переписываются.

Журнал не изменён: `data/day24/run/d24-2.jsonl` до и после — 56 597 байт, mtime 06.12.2026 14:42:40, SHA-256 `EDBDA7F7…37C0E`; `d24-1.jsonl` — 81 715 байт / 13:47:56, SHA-256 `83E4EF3E…FABF` (не тронут). Вердикты `data/day24/verdicts/d24-2.jsonl` перезаписаны судьёй: 10 635 байт, 14:56:23.

### S-meaning. Смысл и цитаты — пройден

- `judge --run-id d24-2` → exit 0, 15 строк вердиктов; `judge.model = deepseek-flash` у всех, `judge.prompt_version = day24-judge/2` у всех 15.
- Человеческие вердикты сохранены: `human.checked = true` — 15/15, `human.verdict` непуст — 15/15, `human.comment` непуст — 15/15, поля `answer_correct`/`supported`/`citation_ok` на месте.
- Итог судьи: `supported = 8`, `refused = 7`, `fabricated = 0`. tr04 — `judge.verdict = refused` (не `fabricated`); причина: «Хвост „Уточните…“ — это section/source отклонённой выдачи, а не факты ответа».
- `trap_outcome`: tr01–tr05 — все `refused` (сумма 5).
- Расхождения судьи и человека: нет (список несовпадений пуст, tr04 — `refused`/`refused`). Остальные 14 вердиктов те же, что в прошлом прогоне; изменился только tr04 (`fabricated` → `refused`), то есть не хуже.

### S-report. Отчёт с двумя долями — пройден

- `report --run-id d24-2` → exit 0, `learn/day-24/rag-eval.md` (10 349 байт, 14:56:34).
- §6: `quotes_not_verbatim: 2`; «подтверждено дословно: 13 из 15 (`found = true`, `normalized = false`); 13 + 2 = 15». Строки «15 из 15» в отчёте нет.
- Пересчёт из журнала сходится: `quotes_total = 15 = 15 found + 0 unconfirmed`; `not_verbatim = 2` (2 `normalized` + 0 `found = false`); `verbatim = 13`.
- §5: `fabricated / 5 = 0 / 5 = 0.000`, `quotes_unconfirmed / quotes_total = 0 / 15 = 0.000`; знаменатели подписаны, контроли q09/q10 в доли не входят (отдельная таблица).
- Таблицы §2/§3 и параметры §1 на месте (run_id `d24-2`, deepseek-flash, temperature 0.2, structural, k=5, порог 0.300, `corpus_hash`, `built_at`); §7: tr04 — `refused`/`refused`, «Расхождения судьи и человека: нет».
- Счётчики §4: источники 8, цитаты 8, подтверждённые 8, `uncertain` 2, `not_found` 0, `unavailable` 0, `unlinked_quotes` 0, `parse_errors` 0, `format_violations` 0.

### Итог повторного прогона fix-2

- Пройдено 2 из 2 перепроверяемых: S-meaning, S-report. Журнал `d24-2` и `d24-1` не изменены; код, сценарии и вопросы не правились.
- Замечание (не критерий): сводка `judge` на консоли с нерусской кодовой страницей печатает «?» вместо кириллицы; exit 0, файл вердиктов записан корректно (UTF-8).
