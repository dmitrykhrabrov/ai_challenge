# fix-2 day-25: A6 — цитата фрагментом, а не XML-значениями

Основание: `protocol.md`, раздел «Повторный прогон fix-1»; след `data/day25/protocol/fix1_a_turn06.json`; `data/day25/run/d25-2.jsonl` (`a06 restored`). Сценарии не меняются: `scenarios.md` — `согласовано: да`. День 24 не ослабляется.

## 1. Что не так

A6 (`А в процессе vacationRequest они такие же?`) находит нужный XML-чанк rank 1, `top1 = 0.628751`, в ответе есть `isExecutable` и ссылки `[1]`/`[5]`. Но модель не дала фрагмента в кавычках сразу после `[n]`: она перечислила XML-значения (`"vacationRequest"`, `"Vacation request"`, `"true"`) внутри прозы. `clean_uncited_quotes` снял эти кавычки как не-цитаты; `quotes = []`; день 24 оставил `uncertain`; чат по К2=а отдал `sources = []`, `unconfirmed`. Записей `invalid_ref` нет — очистка fix-1 работает, но валидной цитаты не появилось.

Это не несовместимость A6 с днём 24: требуемый фрагмент в чанке есть. Не хватает правила, которое заставляет модель процитировать его целиком, а не пересказать значения.

## 2. Что меняем

- В `app/agent_flow/prompts.py` добавляется `CHAT_ANSWER_RULES` (аддитивно; `RAG_SYSTEM` и `RAG_CONTEXT_RULES` не меняются).
- `wrapped_llm` в `app/day25_chat.py` добавляет `CHAT_ANSWER_RULES` к второму system-сообщению вместе с `[WORKING]`/`[DIALOG]`.
- Правила:
  1. После каждого `[n]` сразу идёт дословный фрагмент блока в `«…»`; не пересказ и не перечисление значений.
  2. Если фрагмент — XML, копируется строка/тег целиком, включая значения: например `[1] «process id="vacationRequest" name="Vacation request" isExecutable="true"»`. Внутренние двойные кавычки допустимы: внешние — `«…»`.
  3. Отдельные XML-значения (`"vacationRequest"`, `"Vacation request"`, `"true"`) и имена в прозе цитатой не являются; `clean_uncited_quotes` их снимает.
  4. Если дословного фрагмента нет, `[n]` не ставится; ответ остаётся `uncertain`/отказом. Выдумывать цитату нельзя.
- Автоподстановки цитаты кодом, повторного вызова LLM и «ремонта» ответа нет: без валидной цитаты остаётся `uncertain`, `sources = []`, `unconfirmed`.
- `ask_rag`, `parse_quotes`, `extract_quotes`, `clean_uncited_quotes` и день 24 не меняются.

## 3. Критерий

- A6: `decision = answer`; `sources` содержит XML-чанк `VacationRequest.bpmn20.xml`; `quotes` ≥ 1, `found = true`, `reason = null`; цитата содержит `isExecutable` или целую строку `process id=...`; `quotes_valid = true`.
- `a06 restored` в `d25-3` (или новом `run_id`): `hit5 = 1`, `decision = answer`, `sources` непустые; в отчёте `a06` больше не `uncertain`.
- Без валидной цитаты (модель не дала фрагмент) — по-прежнему `uncertain`, `sources = []`, `unconfirmed`; это не провал дня 24, а честный отказ.
- День 24: `tests/test_day24_quotes.py`, `test_day24_decision.py`, `test_day24_gate.py` без изменений; `answer` без подтверждённой цитаты не появляется.
- Новые тесты: ответ с целой XML-строкой в `«…»` после `[n]` → `answer`/`sources`; ответ только с XML-значениями → `uncertain`; `clean_uncited_quotes` сохраняет цитату сразу после `[n]`; `CHAT_ANSWER_RULES` в system-сообщении, `RAG_CONTEXT_RULES` не изменён.

## 4. Что перепроверить

- S-scenario-a, шаг 6 (A6) — ручной прогон; A3/A7 не перепроверять, они закрыты fix-1.
- S-compare — новый `run_id` (например, `d25-3`), строки `a06 raw/restored`, `restored hit@5`; `raw` не меняется; отчёт пересчитать.
- S-tests — новые тесты A6 + регрессия дня 24; `requirements.txt` пуст.
- S-scenario-b, S-chat, S-sources — не менялись; регрессия.

## 5. Не входит

- Правка сценария A6; A6 остаётся тем же вопросом.
- Изменение `ask_rag`, парсера цитат, `clean_uncited_quotes`, дня 24.
- Автоподстановка цитаты, повторный вызов LLM, «пока не получится».
- Переиндексация, новый retrieval-вариант, реранкер, LLM-судья.
