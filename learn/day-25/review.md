# Старший: day-25 (сверка fix-2 после повторного прогона, 5/6)

Сверил: `assignment.md`, `tz.md` (§1, §3, §5.1, §7, §9, §11), `scenarios.md`, `fix-2.md`, `protocol.md` (раздел «Повторный прогон fix-1»), прежний `review.md`; код — `app/agent_flow/prompts.py` (`CHAT_RESTORE_*`, `CHAT_HISTORY_RULES`, `RAG_CONTEXT_RULES`), `app/day25_chat.py` (`build_llm_context`, `clean_uncited_quotes`, `make_wrapped_llm`, `run_turn`), `app/rag.py` (`parse_quotes`, `check_quote`, `extract_quotes`, `apply_citations`, `_answer_if_supported`, `decide`), `app/day25_eval.py` (плечи raw/restored), `tests/test_day24_quotes.py`, `tests/test_day25_chat.py`. Данные — `data/day25/protocol/fix1_a_turn03/06/07.json`, `data/day25/run/d25-2.jsonl`, `learn/day-25/rag-eval.md`, чанк `af91aaa5…` в `data/day21/indexes/structural.json`. `answers.md` не читал. Код, `tz.md`, `scenarios.md`, `fix-2.md` не менял; записан только этот файл.

## 1. Провал A6 и адресность правки

След `fix1_a_turn06.json` подтверждает провал: `decision = uncertain`, `refusal_reason = unconfirmed`, `quotes = []`, `sources = []`; `retrieval.top1 = 0.628751`, rank 1 — `VacationRequest.bpmn20.xml`, section `process vacationRequest`; в ответе перечислены `process id=… name=… isExecutable=…` и ссылки `[1]`/`[5]`. То есть чанк найден, но модель не дала `[n] «фрагмент»`; `clean_uncited_quotes` (`app/day25_chat.py:233-277`) оставил без цитат, день 24 дал `uncertain`.

`fix-2.md:7` ставит тот же диагноз, `fix-2.md:13-19` меняет ровно одно: добавляет `CHAT_ANSWER_RULES` и подаёт его в ответном system-сообщении. Правила 1–4 требуют дословный фрагмент после `[n]`, разрешают вложенные `"` внутри `«…»` и запрещают выдавать за цитату отдельные XML-значения. Это отвечает A6 и не вводит нового механизма: ни автоподстановки, ни повтора LLM (`fix-2.md:20`).

## 2. Правка не расширена на A3/A7/B6

- `fix-2.md:20-21` перечисляет только `prompts.py` и `day25_chat.py`; `fix-2.md:40-42` прямо исключает правку сценария A6, `ask_rag`, парсер цитат, `clean_uncited_quotes`, день 24, переиндексацию и реранкер.
- A3 и A7 уже отвечают в формате `[n] «…»` (`fix1_a_turn03.json` — `[1] «protected String conditionExpression;»`, `fix1_a_turn07.json` — три цитаты, все `found = true`); новое правило это поведение повторяет, а не меняет. `fix-2.md:33` не требует их перепроверять.
- B6 (`ambiguous`, кандидаты) не затрагивается: `parse_restore_json`, `filter_restore_candidates`, `prefer_previous_jdk_question` в `fix-2.md` не входят.
- Оговорка: правило общее для всех ответов чата, а не ветка «если A6». Это минимальный способ повлиять на один ответ LLM, но регрессию A3/A7/B6 всё равно надо увидеть в повторном прогоне (см. §5).

## 3. День 24 не ослаблен

- `app/rag.py` не меняется: `parse_quotes`, `check_quote`, `extract_quotes`, `apply_citations`, `decide` те же; `decide` при отсутствии валидной ссылки или неподтверждённой цитате даёт `uncertain` (`app/rag.py:584-613`), `_answer_if_supported` требует `found` у всех цитат (`app/rag.py:470-479`).
- `RAG_CONTEXT_RULES` не меняется (`app/agent_flow/prompts.py:107`; diff `prompts.py` — только добавление `CHAT_*`). Тест `tests/test_day24_quotes.py:22` проходит.
- Правило не создаёт `[n]` и не подтверждает цитату: если фрагмента нет, `[n]` не ставится, ответ остаётся `uncertain`/`sources = []`/`unconfirmed` (`fix-2.md:20,27`). Это ровно поведение дня 24, а не ослабление.

## 4. Критерий A6 достижим

- Текст чанка `af91aaa5…` — ровно `process id="vacationRequest" name="Vacation request" isExecutable="true"` (72 символа). `check_quote` находит его точной подстрокой: `found = true`, `reason = null`; `_word_count` даёт 8 > `QUOTE_MIN_WORDS = 3`, длина < 500 — пороги `short`/`too_long` не мешают.
- `clean_uncited_quotes` сохраняет сбалансированную `«…»` сразу после `[n]`, `parse_quotes` привязывает её к `n = 1`, `apply_citations` даёт валидный источник → `decide = answer`, `sources` непустые. Это подтверждает существующий `test_a6_cleanup_keeps_valid_quote_and_sources` (прогнал: 23 passed вместе с `test_day24_quotes.py`).
- Критерий уже наблюдался в данных: `a06 raw` в `d25-2` дал `decision = answer` и `[1] «process id="vacationRequest" name="Vacation request" isExecutable="true"»` при том же чанке. Значит, модель так может; A6 restored провалился на соблюдении формата, а не на коде.
- В прогоне eval restored-плечо идёт через `make_wrapped_llm` (`app/day25_eval.py:388`), raw-плечо — через голый `ask_rag` (`:398`). Новое правило попадёт в `a06 restored` и не изменит `a06 raw` — как и требует `fix-2.md:34`.

Условие реализации: правило должно попадать в system-сообщение и без `[WORKING]`/`[DIALOG]`. Сейчас `build_llm_context` возвращает `None`, если блоков нет (`app/day25_chat.py:193-202`), а `wrapped` вставляет сообщение только при непустом блоке (`:316-322`). Для A6 история есть, поэтому критерий не блокируется, но тест «`CHAT_ANSWER_RULES` в system-сообщении» на ходе без истории иначе не пройдёт. `tz.md:148` уже говорит, что `wrapped_llm` добавляет правила вторым system-сообщением, — разработчику сделать это безусловно.

## 5. Риски для повторного прогона (не блокирующие)

- `clean_uncited_quotes` допускает между `[n]` и `«…»` только пробелы. Если модель напишет `[1]: «…»`, валидная цитата снова будет снята. В правиле и примере двоеточия нет (`fix-2.md:15-17`); если A6 опять `uncertain`, тестировщику смотреть точные символы между `[n]` и `«`.
- Если модель процитирует `[1]`, но перескажет `[5]`, `_answer_if_supported` потребует `found` у всех цитат → снова `uncertain`. Правило 4 («нет фрагмента — нет `[n]`») должно выполняться; это стохастика модели, а не дефект кода.
- Правило общее: в повторном прогоне S-a шаги 2–7 идут подряд, поэтому A3 (шаг 3) и A7 (шаг 7) видны как регрессия формата; B6 проверяется по ответу `17` и непустым источникам, как в прошлом прогоне.

## 6. Сценарии

`scenarios.md:3` — `согласовано: да`; файл не менялся после fix-1 (mtime 09:40, `fix-2` — 10:14). Вопрос A6 (`scenarios.md:55`) тот же, ожидание — `answer` с XML-источником; `fix-2.md` его не заменяет и не ослабляет, только добавляет проверку цитаты. `eval-scenarios.json`/`eval-questions.jsonl` (09:51) под fix-2 не меняются. Гейт сценариев не нужен.

`tz.md` уже описывает fix-2 (§1 строка 15, §5.1 строка 148, §9 строка 287, §11 строка 307) и не противоречит `fix-2.md`; это состояние «как должно быть», кода под него пока нет.

## 7. Код и статус

Правки в коде нет: в `app/agent_flow/prompts.py` есть только `CHAT_RESTORE_SYSTEM`, `CHAT_RESTORE_RULES`, `CHAT_HISTORY_RULES` (строки 65–105), `CHAT_ANSWER_RULES` отсутствует; `build_llm_context` подмешивает только `CHAT_HISTORY_RULES` (`app/day25_chat.py:202`); `make_wrapped_llm` — только блок истории (`:316-322`). Значит, `fix-2` — это `dev`, а не `test`.

Что нужно разработчику:

1. `CHAT_ANSWER_RULES` — аддитивно; `RAG_SYSTEM`, `RAG_CONTEXT_RULES`, `DEFAULT_SYSTEM`, `no_rag` не трогать.
2. Второе system-сообщение — безусловно, с правилами и `[WORKING]`/`[DIALOG]`; пример цитаты — дословно из чанка.
3. Не менять `ask_rag`, `parse_quotes`, `extract_quotes`, `clean_uncited_quotes`, `apply_citations`, `decide` и день 24.
4. Тесты: наличие `CHAT_ANSWER_RULES` в system-сообщении, `RAG_CONTEXT_RULES` без изменений, A6 с целой XML-строкой → `answer`/`sources`, A6 только со значениями → `uncertain`. Два последних уже есть в `tests/test_day25_chat.py:156-186`; новые не дублировать, добавить проверку подачи правил.
5. Повторный прогон: сессия `d25-a-03`, S-a шаг 6; новый `run_id` `d25-3`; в `a06 restored` — `hit5 = 1`, `decision = answer`, `sources` с `VacationRequest.bpmn20.xml`, цитата с `isExecutable`; `a06 raw` не изменился.
6. `tz.md` и `scenarios.md` не править — `fix-2` их уже не меняет.

## 8. Что не проверял

- Live-прогон и LLM не запускал: вывод о достижимости — по тексту чанка, unit-тестам и следам `d25-2`. Полный `pytest` не гонял, только `test_day24_quotes.py` + два A6-теста (23 passed).
- Визуальный рендер `/chat-rag` не проверял (ограничение протокола).
- `answers.md` не читал; `tz.md`, `scenarios.md`, `fix-2.md` не правил.

## Вердикт

Блокирующего конфликта нет. `fix-2` отвечает именно A6, не расширена на A3/A7/B6, день 24 не ослаблен (`uncertain` без валидной цитаты остаётся, `RAG_CONTEXT_RULES` и парсер не меняются), критерий A6 достижим (чанк содержит точную строку, raw-плечо уже так отвечает), сценарии согласованы. Но правки в коде ещё нет — `CHAT_ANSWER_RULES` отсутствует, — поэтому следующий статус `dev`, после неё `test` по сценариям из `fix-2`.

```
ИТОГ: конфликта нет — fix-2 отвечает A6, не шире провала, день 24 не ослаблен, критерий A6 достижим; в коде правки ещё нет
СТАТУС: dev
ФАЙЛЫ: learn/day-25/review.md
ВОПРОС: нет
БЛОК: —
```
