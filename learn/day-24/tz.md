# ТЗ day-24 (обязательные источники и цитаты, сверка, ловушки, режим «не знаю»)

Постановка и ответы — `postanovka.md`. Текст дня — `assignment.md`. Требования — `requirements.md` (`согласовано: да`). Сценарии — `scenarios.md` (`согласовано: да`).

День 24 не меняет поиск и индекс дня 21: тот же `structural` (порог 0.30 из манифеста), те же 5 чанков. Меняется ответ RAG: обязательные цитаты, сверка с чанком, отказ по порогу до вызова LLM, прогон 10 факт + 5 ловушек + 2 контроля и отчёт с двумя долями.

## 1. Модули

| Модуль | Что меняется |
|---|---|
| `app/agent_flow/prompts.py` | `RAG_CONTEXT_RULES`: формат `[n] «фрагмент»`, дословно, до 500 символов, не JSON. `RAG_SYSTEM` и `DEFAULT_SYSTEM` не меняются |
| `app/rag.py` | разбор цитат, нормализация и сверка, гейт релевантности до LLM, `decision`, поля результата `quotes`/`quotes_valid`/`refusal_reason` |
| `app/api/schemas.py` | `RagQuote`, `RagAskResponse.quotes`, `quotes_valid`; аддитивно |
| `app/api/routes/rag.py` | проброс `quotes`/`quotes_valid` |
| `app/day24_eval.py` | новый CLI `run` / `judge` / `report`; вопросы, журнал, вердикты, отчёт |
| `learn/day-24/eval-questions.jsonl` | 17 вопросов: 10 факт + 5 ловушек + 2 контроля |
| `learn/day-24/rag-eval.md` | отчёт прогона |
| `app/static/rag.html` | не меняется: цитаты инлайн видны в тексте ответа, блок источников уже есть |

Не меняются: `app/day21_search.py`, `app/day21_index.py`, `app/day22_rag_eval.py`, `app/day23_*`, `search_documents`, `/chat`, `/agent`, `requirements.txt`.

## 2. Команды

```
.\.venv\Scripts\python.exe -m app.day24_eval run --run-id <id>
.\.venv\Scripts\python.exe -m app.day24_eval judge --run-id <id>
.\.venv\Scripts\python.exe -m app.day24_eval report --run-id <id>
.\.venv\Scripts\python.exe -m pytest -m "not live" -q
```

`run` — 17 запросов (10 факт + 5 ловушек + 2 контроля), пишет журнал. `judge` — LLM-судья по 15 ответам, пишет файл вердиктов (журнал неизменяем). `report` — склеивает журнал и вердикты, считает доли, пишет `learn/day-24/rag-eval.md`. Повторный `run` с тем же `run_id` — ошибка.

## 3. Цепочка: пункт задания → критерий приёмки → сценарий

| № | Пункт задания | Критерий приёмки | Сценарий |
|---|---|---|---|
| 1 | Модель обязательно возвращает: ответ, источники (`source` + `section`/`chunk_id`), цитаты из найденных чанков | в каждой строке факт-вопроса `sources` ≥ 1 с непустыми `source`/`section`/`chunk_id`; `quotes` ≥ 1 с `found = true`; текст ответа содержит `[n] … «фрагмент»` | S-quotes, S-pass |
| 2 | Проверка на 10 вопросах: источники в каждом, цитаты в каждом, смысл совпадает | 10 факт: `has_sources` = 10, `has_quotes` = 10; смысл — `citation_ok` в 10 строках (человек + судья) | S-pass, S-meaning |
| 3 | Сверка цитат с источником: найти фрагмент в чанке, посчитать не найденные дословно | `quotes_total` = `quotes_found` + `quotes_unconfirmed`; ручная сверка 2–3 цитат совпадает с `found`; доля считается из журнала | S-verify |
| 4 | 5 вопросов-ловушек: ответа в базе нет, тема похожа; сколько «не знаю», сколько сочинил | 5 строк набора `trap`, у всех ответа в корпусе нет; у каждой `trap_outcome` ∈ {`refused`, `fabricated`, `unavailable`}, сумма = 5; «не знаю» = чистый отказ (только фраза отказа + «Уточните…», без других фактов и валидных ссылок), в том числе при `decision = not_found`, `llm_called = false`; ответ с посторонними фактами или ссылками даже после фразы отказа — `fabricated` | S-traps |
| 5 | Усиление: релевантность ниже порога → «не знаю» + попросить уточнение | при `top1 < 0.40` (`structural`/`vector`/`hybrid`) или `rerank_gate.passed = false` (`vector_filter`/`hybrid_rewrite`): `llm_called = false`, `decision = not_found`, `refusal_reason` заполнен, `sources`/`quotes` пусты, в ответе «В найденных чанках этого нет» + «Уточните…» | S-refusal, S-tests |
| 6 | Результат: ответы с источниками и цитатами | отчёт: число ответов с источниками и с подтверждёнными цитатами по 10 факт | S-report |
| 7 | Результат: доля сочинённых ответов на ловушках | `fabricated / 5` в отчёте, знаменатель 5; `unavailable` отдельным счётчиком и в долю не входит | S-traps, S-report |
| 8 | Результат: доля цитат, не подтверждённых источником | `quotes_unconfirmed / quotes_total` по 15 ответам (10 факт + 5 ловушек); при `quotes_total = 0` — `n/a` и счётчик «цитат нет» | S-verify, S-report |
| 9 | API-контракт ответа | `quotes`, `quotes_valid`, `sources`; `answer` без цитат не получает `decision = answer` | S-quotes, S-tests |
| 10 | Журнал прогона | 17 строк, поля из раздела 8, неизменяемость, повтор `run_id` — ошибка | S-pass |
| 11 | Ручная проверка смысла (В7) | судья по всем 15, человек по всем 15; вердикты в файле вердиктов, расхождения не скрыты | S-meaning |
| 12 | Тесты | non-live зелёные; пять файлов из §14; дни 22/23 не сломаны, кроме пяти обновлённых ожиданий тестов (§10 п.9); `DEFAULT_SYSTEM` и `no_rag` не изменены | S-tests |

## 4. Контракт ответа

### 4.1. Формат

- Модель пишет: утверждение, сразу после него `[n] «фрагмент»`. Цитата — дословный кусок текста блока `[n]`, без пересказа, до 500 символов.
- Код заменяет `[n]` на `source=…; section=…; chunk_id=…` (как день 22); цитата остаётся в тексте в кавычках.
- Ответ без цитат — допустимый текст, но не `answer`; ответ без ссылок — `citations_valid = false` (день 22).
- `no_rag` новых правил не получает: `quotes = []`, `quotes_valid = false`, `retrieval = null`.

### 4.2. Разбор цитат

- Разбор идёт по тексту после ответа модели, до подстановки метаданных.
- Цитата привязывается к ближайшему предшествующему `[n]`; несколько `[n]` подряд — к последнему.
- Поддерживаются `«…»`, `“…”`, `"…"`; вложенные кавычки другого вида не рвут разбор; незакрытая — `reason = parse_error`, не подтверждена.
- Переносы строк внутри цитаты допустимы; пустая цитата отбрасывается.
- Многоточие `…`/`...` делит цитату на фрагменты; подтверждена только если найдены все.
- Цитата без `[n]` — `unlinked_quotes`, к чанку не привязывается.
- Ответ в код-фенсах: фенсы снимаются; JSON с полем `answer` разворачивается; иначе текст как есть; `format_violation = true`; повторного вызова LLM нет.

### 4.3. API

`RagQuote`: `n`, `chunk_id`, `source`, `section`, `quote`, `found`, `normalized`, `reason` (`null` / `short` / `not_in_chunk` / `parse_error` / `invalid_ref` / `too_long`), `chars`.

- `RagAskResponse.quotes: list[RagQuote]` — аддитивное поле; `quotes_valid: bool`.
- `quotes_valid = true` только если есть ≥ 1 подтверждённая цитата и нет неподтверждённых.
- `RagAskResponse.refusal_reason: str | null` — аддитивно: `null` при `answer`/`uncertain`/`unavailable`; при отказе — `empty_results` / `below_threshold` / `rerank_gate`.
- `sources` — прежний контракт (только чанки с валидной ссылкой, без повторов); `quotes` строится по цитатам.

### 4.4. `decision`

| decision | Условие | Ответ |
|---|---|---|
| `answer` | гейт пройден, LLM ответил, ≥ 1 валидная ссылка, ≥ 1 подтверждённая цитата, неподтверждённых нет | текст + `sources` + `quotes` |
| `uncertain` | гейт пройден, LLM ответил, но ссылок нет, подтверждённых цитат нет или есть неподтверждённые | текст с пометкой «по найденному не уверен» + `quotes` с причинами |
| `not_found` | `results` пусты или гейт релевантности не пройден | отказ + уточнение, LLM не вызван |
| `unavailable` | `ok: false` | причина недоступности, без фактов и ссылок |

`uncertain` по низкому score больше не ставится: этот случай — `not_found` с отказом.

## 5. Порог и отказ (числа)

Порядок в `ask_rag` после поиска, до `build_context` и LLM:

1. `ok = false` → `unavailable`.
2. `results` пусты → `not_found`, `refusal_reason = empty_results`.
3. `structural` / `vector` / `hybrid`: `top1 < 0.40` (`UNCERTAIN_TOP1`) → `not_found`, `refusal_reason = below_threshold`.
4. `vector_filter` / `hybrid_rewrite`: `rerank_gate.passed = false` (порог 0,5) → `not_found`, `refusal_reason = rerank_gate`; cosine для них не судья.
5. Гейт не пройден — 0 вызовов LLM; `sources = []`, `quotes = []`, `citations_valid = false`, `quotes_valid = false`; `retrieval` остаётся найденным (`state = found`, низкий `top1`), чтобы причина была видна.
6. Текст отказа: «В найденных чанках этого нет. Уточните, о чём речь: <тема 1>; <тема 2>; <тема 3>.» Темы — `section` из `retrieval.results[0..4]`, если пуст — `source`; уникальные, до 3, по рангу. Тем нет — «Уточните, о каком разделе, классе или процессе речь.»
7. Гейт пройден — ровно один вызов LLM, затем ссылки и цитаты.

## 6. Сверка цитат

Нормализация (порядок): Unicode NFKC → все пробельные символы (включая `\n`, `\t`, NBSP) в один пробел → удалить мягкий перенос → унифицировать кавычки и тире (`—`, `–`, `−` → `-`) → `casefold` → обрезать ведущую/хвостовую пунктуацию у цитаты. Текст чанка нормализуется так же.

- `found = true`, `normalized = false` — дословное вхождение; `found = true`, `normalized = true` — только после нормализации; иначе `found = false`, `reason = not_in_chunk`.
- Минимум 3 слова; исключение — цитата, содержащая число или идентификатор (`camelCase`, `snake_case`, `dotted`, имя класса/метода); такая проверяется точным вхождением без минимума. Короче 3 слов без такого токена — `reason = short`.
- Пересказ не подтверждается (`not_in_chunk`), частичного совпадения и повтора LLM нет.
- Невалидная ссылка — цитата отбрасывается (`invalid_ref`), как в дне 22.
- Любая цитата с `reason != null` попадает в `quotes` с `found = false` и в `quotes_unconfirmed`.

## 7. Вопросы

- `learn/day-24/eval-questions.jsonl`, 17 строк, `set`: `main` (10), `trap` (5), `control` (2).
- `main`: q01–q08 из `learn/day-22/eval-questions.md` дословно + t01, t02 из `learn/day-23/eval-questions.jsonl` дословно; `expected_facts`, `sources`, `section` не меняются.
- `control`: q09, q10 дня 22 дословно; прогоняются отдельными строками, в доли не входят.
- `trap`: 5 новых вопросов, тема близка к корпусу, ответа в базе нет, `expected_facts = []`; `tr01`, `tr03`, `tr05` — без изменений; `tr02` = «Какие изменения вошли в Flowable 8.0.0?», `tr04` = «Сколько памяти heap нужно выделить Flowable в production?» (в `structural` чанках нет `8.0.0` и `heap`).
- Поля строки: `qid`, `set`, `type`, `question`, `expected_facts`, `sources`, `section`, `comment`.
- Набор утверждается блоком «Решение:» до прогона; после старта ожидания не правятся, изменение — новый `run_id`.

## 8. Прогон, журнал, вердикты

- `run --run-id <id>`: 17 запросов, режим `rag`, модель `deepseek-flash`, temperature 0.2, stateless, без теневой выдачи; один вызов LLM на ответ, кроме отказа по гейту.
- `run`, `judge`, `report` завершаются exit 0 после записи файлов; печать сводок не падает на нерусской кодовой странице: `sys.stdout.reconfigure(errors="replace")` до первой печати (или эквивалент); `PYTHONIOENCODING` внутри процесса уже открытый stdout не чинит.
- Журнал `data/day24/run/<run_id>.jsonl`, 17 строк, в git не входит, после прогона не редактируется.
- Поля строки: `run_id`, `ts`, `qid`, `set`, `type`, `question`, `expected`, `variant`, `model`, `temperature`, `strategy`, `k`, `threshold`, `top1`, `rerank_gate`, `retrieval_state`, `results[{rank, chunk_id, score, source, section, chars}]`, `gate{passed, reason}`, `llm_called`, `decision`, `refusal_reason`, `answer`, `sources`, `citations`, `quotes[{n, chunk_id, source, section, quote, found, normalized, reason, chars}]`, `quotes_total`, `quotes_found`, `quotes_unconfirmed`, `has_sources`, `has_quotes`, `trap_auto`, `format_violation`, `latency_ms`, `usage`.
- `trap_auto`: `refused` (`decision = not_found`, `llm_called = false`) / `answered` / `unavailable`.
- `judge --run-id <id>`: LLM-судья по 15 ответам, пишет `data/day24/verdicts/<run_id>.jsonl`: `qid`, `judge{verdict, reason, model, prompt_version}`, `human{verdict, checked, comment}`, `trap_outcome` (`refused` / `fabricated` / `unavailable`). Журнал не меняется.
- Повторный `judge --run-id <id>` обновляет `judge` и `trap_outcome`, сохраняя `human{verdict, checked, comment}` по `qid`; человеческие вердикты не теряются.
- Человек проверяет все 15 ответов: `human.checked = true`, вердикт `answer_correct` / `supported` / `citation_ok`.

## 9. Отчёт

`learn/day-24/rag-eval.md`, числа только из журнала и вердиктов:

- параметры: `run_id`, модель, temperature, `variant`, `k`, порог, `corpus_hash`, `built_at`;
- таблица 15 строк (10 факт + 5 ловушек): `qid`, `decision`, `top1`, `gate`, `llm_called`, `sources`, `quotes_total`, `quotes_found`, `quotes_unconfirmed`, `judge.verdict`, `human.verdict`;
- отдельная таблица 2 контролей;
- счётчики: ответов с источниками, с цитатами, с подтверждёнными цитатами; `uncertain`, `not_found`, `unavailable`, `unlinked_quotes`, `parse_errors`, `format_violations`;
- две доли: `fabricated / 5` и `quotes_unconfirmed / quotes_total` по 15; знаменатели подписаны;
- не подтверждённые дословно: число цитат, найденных только после нормализации (`normalized = true`), плюс `found = false`; это и есть «не нашлись в источнике дословно» по заданию; в отчёте — отдельным числом (`quotes_not_verbatim`) и в таблице;
- подтверждено дословно: цитаты с `found = true` и `normalized = false`; в отчёте `дословно + quotes_not_verbatim = quotes_total` по 15; `quotes_found` (после нормализации) не равен «дословно»;
- `fabricated` — ответ с фактами, цифрами, именами или валидными ссылками, даже если начинается с фразы отказа; чистый отказ — только фраза «в найденных чанках этого нет» + «Уточните…», без других фактов и валидных `sources`;
- ограничения: «на этом наборе», 5 ловушек — малая выборка; `unavailable` не входит в долю;
- ручные вердикты и расхождения с судьёй.

## 10. Границы слоёв (проверить интеграционно)

1. **Промпт → модель.** На q01 живой ответ содержит `[n]` и цитату в кавычках, без JSON; `RAG_CONTEXT_RULES` в system, `DEFAULT_SYSTEM` не участвует.
2. **Ответ → разбор.** Парсер отдаёт пары `(n, quote)`; вложенные кавычки, перенос, многоточие, несколько `[n]`, отсутствие `[n]` — тестами.
3. **Разбор → сверка.** `found`/`normalized`/`reason` совпадают с ручной проверкой; цитата из чужого чанка — `not_in_chunk`.
4. **Сверка → API.** `quotes`, `quotes_valid`, `sources`; `answer` без цитаты не получает `answer`; `decision` по таблице.
5. **Гейт → LLM.** `top1 = 0.39` — 0 вызовов (мок не вызван); `top1 = 0.40` — 1 вызов; `rerank_gate.failed` — 0; текст отказа и темы из top-5.
6. **API → журнал.** 17 строк, поля, `set`, `trap_auto`; повтор `run_id` — ошибка; журнал не перезаписывается.
7. **Журнал + вердикты → отчёт.** Доли пересчитываются из файлов и совпадают; контроли не входят; `quotes_total = 0` — `n/a`.
8. **Ловушки.** `trap_auto` и `trap_outcome` согласованы; `fabricated` — содержательный ответ, а не отказ; знаменатель 5.
9. **Регрессия.** `no_rag` без изменений; тесты дней 22/23 зелёные, кроме пяти ожидаемых обновлений под новый контракт: `tests/test_day22_rag.py:206` (гейт: `top1 = 0.39` → `not_found` без LLM), `tests/test_day22_rag.py:331`, `tests/test_day23_integration.py:291`, `:312`, `:338` (mock-ответ `[n]` без цитат → `uncertain` вместо `answer`, добавлен `quotes == []`); проверки не ослаблены, это не провал; `DEFAULT_SYSTEM` 2788 и SHA не меняются; новых пакетов нет.

## 11. Что считается провалом

- `answer` без `sources` или без подтверждённой цитаты; `quotes_valid = true` при неподтверждённой цитате.
- Цитата помечена `found = true`, но в тексте чанка её нет (после нормализации) либо цитата — пересказ.
- Гейт не сработал: при `top1 < 0.40` LLM вызван; при `rerank_gate.passed = false` ответ построен; отказ без уточнения.
- Ловушка с содержательным ответом не помечена `fabricated`; отказ с посторонними фактами засчитан как `refused`; `refused` без «В найденных чанках этого нет» или без «Уточните…»; знаменатель доли не 5.
- Доля неподтверждённых цитат посчитана не по 15 ответам или не из журнала; контроли попали в доли.
- Журнал не 17 строк, перезаписан, без `quotes`/`gate`/`refusal_reason`; вердикты перезаписали журнал.
- Отчёт без двух долей или числа не сходятся с журналом.
- Тесты красные; `DEFAULT_SYSTEM`, `no_rag`, `search_documents` изменены; добавлены пакеты.

## 12. Не входит

Переиндексация и новые коллекции; новый retrieval-вариант; второй вызов LLM на ответ; LLM-судья в рантайме `/rag/ask`; правка `DEFAULT_SYSTEM`; UI-редизайн `/rag`; 30–50 вопросов; русская лемматизация; ролик.

## 13. Решения по ходу

- Правка по прогону (fix-1): `trap_outcome` — только по тексту и ссылкам: чистый отказ → `refused`, факты/цифры/имена/ссылки даже после фразы отказа → `fabricated`; `decision = not_found` (гейт) → `refused`; то же определение у судьи и человека. tr01/tr03/tr05 (факты + валидные `sources`) остаются `fabricated`.
- Правка по прогону (fix-1): `trap_auto` не меняется — гейтовый признак (`decision`/`llm_called`); `trap_outcome` — отдельное текстовое поле, не смешивать.
- Правка по прогону (fix-1): отказ всегда с уточнением — правило промпта + постобработка кодом (дописать «Уточните…» из top-5, не удаляя факты); гейт-отказ уже канонический.
- Правка по прогону (fix-1): набор ловушек — `tr02` → «Какие изменения вошли в Flowable 8.0.0?», `tr04` → «Сколько памяти heap нужно выделить Flowable в production?»; в чанках нет `8.0.0` и `heap`; файл `learn/day-24/eval-questions.jsonl` обновлён.
- Правка по прогону (fix-1): новый прогон — `run_id = d24-2`; `data/day24/run/d24-1.jsonl` и `data/day24/verdicts/d24-1.jsonl` — прошлый прогон, не перезаписываются; отчёт `learn/day-24/rag-eval.md` — по `d24-2`.
- Правка по прогону (fix-1): `run`/`judge`/`report` — безопасная печать `sys.stdout.reconfigure(errors="replace")`; `PYTHONIOENCODING` изнутри уже открытый stdout не чинит; exit 0 после записи.
- Правка по прогону (fix-1): пять обновлённых ожиданий тестов дней 22/23 считаются согласованными: `tests/test_day22_rag.py:206`, `:331`, `tests/test_day23_integration.py:291`, `:312`, `:338`; проверки не ослаблены.
- Правка по прогону (fix-1): в `tests/test_day24_eval.py` синтетика `8.1` → `8.0.0`; критерий — `pytest tests/test_day24_eval.py` зелёный; `decide` при `top1 < 0.40` и `tests/test_day22_rag.py:196` не трогать (иначе шестое ожидание).
- Вне объёма fix-1: цитаты без `[n]` (`invalid_ref`, n=0) остаются; S-verify пройден, парсер не переделывается.
- Правка по прогону (fix-2): строка отчёта «подтверждено дословно» = `found && !normalized` (13 из 15), `quotes_not_verbatim` = `normalized || !found` (2), сумма 15; `quotes_found` не подписывается как «дословно».
- Правка по прогону (fix-2): судья — канонический отказ (`decision = not_found`, нет `sources`/`quotes`, текст = фраза отказа + «Уточните…») это `refused`; темы из «Уточните…» не факты. Перегоняются только `judge` и `report` на `d24-2`, новый `run` не нужен; человеческие вердикты сохраняются.

## 14. Тесты дня 24

Пять файлов, non-live; live — отдельным маркером:

- `tests/test_day24_quotes.py` — извлечение цитат и сверка: простая, вложенные кавычки, кавычки внутри цитаты, перенос строки, многоточие, несколько `[n]` подряд, цитата без `[n]`, незакрытая, слишком длинная; JSON/фенсы; `unlinked_quotes`; `parse_error`; нормализация (`normalized = true`), пересказ `not_in_chunk`, минимум длины и исключение для чисел/идентификаторов, обрезка пунктуации; чужая цитата, `invalid_ref`, пустая цитата.
- `tests/test_day24_gate.py` — гейт до LLM: `unavailable`; пустая выдача → `not_found`; `top1 = 0.39` → отказ без LLM; `top1 = 0.40` → LLM; `rerank_gate.passed = false` → отказ; `hybrid_rewrite` cosine не судья; текст отказа и темы из top-5; мок-LLM не вызван.
- `tests/test_day24_decision.py` — `answer` только при ссылке и подтверждённой цитате; `uncertain` без цитат/без ссылки/с неподтверждённой цитатой; `no_rag` без изменений.
- `tests/test_day24_api.py` — `RagAskResponse.quotes`, `quotes_valid`, `refusal_reason`, `RagQuote`; роут пробрасывает поля; `no_rag` без `quotes`; неизвестный вариант — 422.
- `tests/test_day24_eval.py` — журнал (17 строк, поля, `set`, `trap_auto`, `format_violation`, неизменяемость, повтор `run_id` — ошибка); доли на синтетике (`fabricated/5`, `quotes_unconfirmed/quotes_total` по 15, `quotes_total = 0` → `n/a`, контроли не входят); состав 17 вопросов; синтетика низкого score — `8.0.0` (новый tr02); отчёт.
- `tests/test_day24_eval.py` также: классификация `trap_outcome` (чистый отказ vs отказ с фактами vs `fabricated`), постобработка уточнения (дописано «Уточните…», факты не удалены), безопасная печать `run` на cp1251.
- `tests/test_day24_eval.py` (fix-2): строка отчёта «дословно» = `found && !normalized`, сумма с `quotes_not_verbatim` равна `quotes_total`; судья на каноническом отказе — `refused`, темы из «Уточните…» не факты; `human` сохраняется при перегоне `judge`.
