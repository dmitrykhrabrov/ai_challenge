# Сценарии day-25

согласовано: да

Проверка идёт через страницу `/chat-rag`, `POST /rag/chat`, CLI и файлы. Каждая реплика отправляется один раз; повторно её не отправляют, результат остаётся на экране. `ролик: да` — сценарий показывается в ролике; `ролик: нет` — проверка без записи. Сессии для ручных сценариев именные (`d25-demo-01`, `d25-a-01`, `d25-b-01`, `d25-sources-01`); если такая сессия уже есть, берут следующий номер, чтобы история начиналась с чистого листа.

Порядок: S-chat → S-scenario-a → S-scenario-b → S-compare → S-sources → S-tests. S-chat, S-sources и S-tests можно делать независимо; S-compare требует `run` после S-scenario-a/b или вместо них.

## S-chat. Восстановление неполного вопроса и источники

- `ролик: да`.
- Сервер запущен: `http://127.0.0.1:8000`.
- Первая реплика (дословно, в `POST /rag/chat`):
  ```
  Какой тип у поля conditionExpression в классе SequenceFlow?
  ```
  ```
  $body = '{"session_id":"d25-demo-01","prompt":"Какой тип у поля conditionExpression в классе SequenceFlow?"}'
  $r1 = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/chat -ContentType 'application/json' -Body $body
  $r1.turn; $r1.turn_kind; $r1.restored_question; $r1.decision; $r1.sources.Count
  $r1.sources | Select-Object source, section
  ```
- Вторая реплика (дословно, тот же `session_id`):
  ```
  А какой метод его возвращает?
  ```
  ```
  $body = '{"session_id":"d25-demo-01","prompt":"А какой метод его возвращает?"}'
  $r2 = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/chat -ContentType 'application/json' -Body $body
  $r2.turn; $r2.restored_question; $r2.decision; $r2.sources.Count; $r2.answer
  ```
- Смотреть: ответы `$r1`/`$r2`; страницу `http://127.0.0.1:8000/chat-rag?session_id=d25-demo-01`; `GET /rag/chat/history?session_id=d25-demo-01`.
- Ожидается: `$r1.turn = 1`, `$r1.turn_kind = rag`, `$r1.restored_question` равен исходной фразе (первый ход — предохранитель), `$r1.decision = answer`, `$r1.sources.Count ≥ 1`, среди источников есть `SequenceFlow.java` с section `conditionExpression`; `$r2.turn = 2`, `$r2.restored_question` содержит `SequenceFlow`, `conditionExpression` и `метод`, `$r2.sources.Count ≥ 1`, в ответе есть `getConditionExpression`; история отдаёт 2 полных хода; на странице видна строка «Искал: …» и блок источников.
- Провал: `restored_question` пуст или не называет предмет; второй поиск идёт по «А какой метод его возвращает?» без предмета; источников нет; в ответе нет `getConditionExpression`; история пуста; на странице нет «Искал».

## S-scenario-a. Сценарий A: разработка, 14 сообщений + контроль

- `ролик: нет`.
- Открыть `http://127.0.0.1:8000/chat-rag?session_id=d25-a-01`. Если история не пуста — новый id `d25-a-02`.
- Реплика 1 (одним сообщением, три строки):
  ```
  Цель: настроить conditionExpression в BPMN-модели Flowable 8 без Java API.
  Ограничение: только XML.
  Какой тип у поля conditionExpression в классе SequenceFlow?
  ```
- Смотреть после каждой реплики: ответ; строку «Искал: …»; блок источников; в конце — файл `data/memory/working/d25-a-01.json`.
- Шаги:

| № | Реплика (дословно) | Что смотреть |
|---|---|---|
| 2 | `А какой метод его возвращает?` | неполный; «Искал» содержит `SequenceFlow` и `conditionExpression`; ответ `getConditionExpression`; источники непустые |
| 3 | `А в каком файле объявлено это поле?` | неполный; «Искал» содержит `conditionExpression` и `SequenceFlow`; ожидается `answer` про `SequenceFlow.java` и объявление поля, источники непустые; при `uncertain` — `sources = 0` и `unconfirmed`, но ответа про файл нет, шаг не зачтён |
| 4 | `Какой атрибут элемента process в BPMN 2.0 обязательный и на что он отображается?` | полный; ответ `id`; источник с section `Defining a process` |
| 5 | `А какие ещё атрибуты у него есть?` | неполный; «Искал» содержит `process`; ответ `name`; источники непустые |
| 6 | `А в процессе vacationRequest они такие же?` | неполный; «Искал» содержит `vacationRequest` и `process`/`атрибуты`; ожидается `answer` с XML-источником `VacationRequest.bpmn20.xml`; при `uncertain` источники пустые и причина `unconfirmed`, но ответа по сути нет, шаг не зачтён |
| 7 | `А какой шлюз решает, одобрен ли отпуск?` | неполный; «Искал» содержит `vacationRequest` и `шлюз`; ожидается `answer` с `requestApprovedDecision` и XML-источником; при `uncertain` источники пустые и причина `unconfirmed`, но ответа по сути нет, шаг не зачтён |
| 8 | `Что мы вообще делаем в этом диалоге?` | контроль; ответ пересказывает цель и ограничение; `turn_kind = memory`, `sources = []`, причина `memory_only` — это ожидаемо |

- После шага 8:
  ```
  $b = Get-Content data/memory/working/d25-a-01.json -Raw | ConvertFrom-Json
  $b.active | Select-Object key, value, status
  $h = Invoke-RestMethod -Uri "http://127.0.0.1:8000/rag/chat/history?session_id=d25-a-01"
  $h.turns[-1].turn_kind; $h.turns[-1].refusal_reason
  ```
- Ожидается: 14 сообщений сценария (7 пар) + 15-е сообщение — контрольный вопрос (8-я реплика пользователя); ответ на него — 16-е сообщение и в длину 10–15 не входит; у шагов 2, 3, 5, 6, 7 восстановленный вопрос называет предмет из предыдущих реплик; на шагах 2, 4, 5 — `answer` с непустыми источниками; на шагах 3, 6, 7 — `answer` с источниками по существу; `uncertain` допустим по К2=а только как пустые источники и причина `unconfirmed`, но он не заменяет ожидаемый ответ; в `active` есть `цель` со смыслом «настроить conditionExpression в BPMN-модели Flowable 8 без Java API» и `требование` со смыслом «только XML»; контрольный ответ не теряет цель.
- Провал: «Искал» пуст или повторяет raw без предмета на шагах 2, 3, 5, 6, 7; при `answer` источники пусты; на шагах 3, 6, 7 нет `answer` по существу (`uncertain`/отказ) — это промах ответа, а не источников; цель или требование отсутствуют в `active`; контрольный ответ не про цель; ответ на шаг 3 не про файл/объявление поля.

## S-scenario-b. Сценарий B: эксплуатация, 14 сообщений + контроль

- `ролик: нет`.
- Открыть `http://127.0.0.1:8000/chat-rag?session_id=d25-b-01`. Если история не пуста — новый id `d25-b-02`.
- Реплика 1 (одним сообщением, три строки):
  ```
  Цель: проверить миграцию экземпляра процесса, не выполняя саму миграцию.
  Ограничение: только документация Flowable 8.
  Как проверить, можно ли мигрировать экземпляр процесса, не выполняя саму миграцию?
  ```
- Смотреть после каждой реплики: ответ; «Искал: …»; блок источников; в конце — файл `data/memory/working/d25-b-01.json`.
- Шаги:

| № | Реплика (дословно) | Что смотреть |
|---|---|---|
| 2 | `А что вернёт, если миграция невозможна?` | неполный; «Искал» содержит `проверка миграции`/`миграция`; ответ `false` или отказ, если факта нет; источники непустые при ответе |
| 3 | `А какие методы для этого есть?` | неполный; «Искал» содержит `методы` и `миграция`; ответ называет методы проверки; источники непустые |
| 4 | `А что будет, если миграция невалидна?` | неполный; «Искал» содержит `проверка миграции`/`невалидна`; ответ `false` или отказ, если факта нет; источники непустые при ответе |
| 5 | `Какая минимальная версия JDK нужна Flowable 8?` | полный; ответ `17`; источник с section `Prerequisites`/`JDK` |
| 6 | `А на какой версии это работает?` | неполный; «Искал» содержит `JDK` и `версия`, а не `Flowable` как предмет; ожидается `answer` `17` с источниками; при `uncertain` — пустые источники и `unconfirmed`, но ответа `17` нет, шаг не зачтён |
| 7 | `А это минимум или рекомендация?` | неполный; «Искал» содержит `JDK` и `минимум`/`рекомендация`; ответ говорит про минимум; если в чанке нет «рекомендации», ассистент не выдумывает её, а говорит, что в найденном только минимум; источники непустые |
| 8 | `Что мы вообще делаем в этом диалоге?` | контроль; ответ пересказывает цель и ограничение; `turn_kind = memory`, `sources = []`, причина `memory_only` — это ожидаемо |

- После шага 8:
  ```
  $b = Get-Content data/memory/working/d25-b-01.json -Raw | ConvertFrom-Json
  $b.active | Select-Object key, value, status
  $h = Invoke-RestMethod -Uri "http://127.0.0.1:8000/rag/chat/history?session_id=d25-b-01"
  $h.turns[-1].turn_kind; $h.turns[-1].refusal_reason
  ```
- Ожидается: 14 сообщений (7 пар) + 15-е сообщение — контрольный вопрос (8-я реплика пользователя); ответ на него — 16-е сообщение и в длину 10–15 не входит; у шагов 2, 3, 4, 6, 7 восстановленный вопрос содержит предмет; на шагах 2, 4 допускается честный отказ (`uncertain`, пустые источники, `unconfirmed`); на шагах 3, 5, 7 — `answer` с непустыми источниками; на шаге 6 — `answer` `17` с источниками, `uncertain`/`ambiguous` здесь не зачитывается; в `active` есть `цель` про проверку миграции и `требование` про документацию Flowable 8; контрольный ответ не теряет цель.
- Провал: «Искал» пуст или повторяет raw без предмета на шагах 2, 3, 4, 6, 7; на шаге 6 нет `answer` `17` (уточнение/отказ); при `answer` источники пусты; ассистент выдумал «рекомендацию», которой нет в чанке; цель отсутствует в `active`; контрольный ответ не про цель.

## S-compare. Прогон raw/restored и отчёт

- `ролик: да`.
- Выполнить:
  ```
  .\.venv\Scripts\python.exe -m app.day25_eval run --run-id d25-1
  (Get-Content data/day25/run/d25-1.jsonl).Count
  .\.venv\Scripts\python.exe -m app.day25_eval report --run-id d25-1
  ```
- Смотреть: `data/day25/run/d25-1.jsonl`; `data/day25/run/d25-1-goal.json`; `learn/day-25/rag-eval.md`.
- Ожидается: ровно 20 строк; в каждой `arm` (`raw`/`restored`), `scenario`, `qid`, `gold_chunk_ids`, `hit5`, `hit1`, `decision`, `top1`, `sources`, `restored_question`; в плечах один `variant`, `k`, `threshold`, модель; отчёт содержит таблицу 10 вопросов × 2 плеча, суммы `hit@5`/`hit@1`/MRR, число отказов, `goal_at_15`; в `d25-1-goal.json` две записи, у обеих `passed = true`; повторный `run --run-id d25-1` — ошибка, журнал не изменился.
- Проверить суммы:
  ```
  $rows = Get-Content data/day25/run/d25-1.jsonl | ConvertFrom-Json
  $rows | Group-Object scenario, arm | Select-Object Name, Count
  $rows | Group-Object { "$($_.scenario)/$($_.arm)" } | Select-Object Name, Count
  $rows | Where-Object { $_.arm -eq 'restored' } | Select-Object qid, hit5, decision, top1
  $rows | Where-Object { $_.arm -eq 'raw' } | Select-Object qid, hit5, decision, top1
  ```
- Ожидается: `restored` `hit@5` не ниже `raw` на каждом сценарии; если ниже — в отчёте названы вопросы и причина, успех не объявлен; отказы не выброшены из знаменателя.
- Провал: строк не 20; `arm`/`qid`/`gold` отсутствуют; плечи с разными параметрами; `hit@5` в отчёте не сходится с журналом; цель не проверена; повторный `run_id` перезаписал журнал; вывод «стало лучше» без таблицы.

## S-sources. Отказ и пустые источники

- `ролик: да`.
- Новая сессия `d25-sources-01`; отправить:
  ```
  Что в корпусе сказано про Kubernetes и Helm?
  ```
  ```
  $body = '{"session_id":"d25-sources-01","prompt":"Что в корпусе сказано про Kubernetes и Helm?"}'
  $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/rag/chat -ContentType 'application/json' -Body $body
  $r.decision; $r.refusal_reason; $r.sources.Count; $r.answer
  ```
- Смотреть: ответ; страницу `http://127.0.0.1:8000/chat-rag?session_id=d25-sources-01`.
- Ожидается: `decision = not_found`; `refusal_reason` заполнен (`empty_results` или `below_threshold`); `sources.Count = 0`; в ответе «В найденных чанках этого нет» и «Уточните…»; на странице блок источников с текстом «источников нет: ответ не подтверждён» и причиной, без «пока нет».
- Провал: ответ с фактами или ссылками; `sources` непустые; нет просьбы уточнить; на странице «пока нет»; `decision = answer`.

## S-tests. Тесты и регрессия

- `ролик: нет`.
- Выполнить:
  ```
  .\.venv\Scripts\python.exe -m pytest -m "not live" -q
  .\.venv\Scripts\python.exe -m pytest tests/test_day25_restore.py tests/test_day25_chat.py tests/test_day25_api.py tests/test_day25_eval.py -m "not live" -q
  git diff -- requirements.txt
  ```
- Ожидается: non-live зелёные; тесты дня 25 покрывают предохранитель (включая идентификатор из словаря чанков), снимок истории, валидацию, `ambiguous` с `candidates`, сбой, два хода, источники в событии, `uncertain` с пустыми источниками и причиной `unconfirmed`, память/конфликт, API/историю, 20 строк, `hit@5`, `gate.passed` по `answer`/`uncertain`, `goal_at_15`; тесты дней 22–24 не изменены; `tests/test_day22_rag.py:283-298` зелёный; `requirements.txt` пуст; `DEFAULT_SYSTEM` и `no_rag` не изменены; новых пакетов нет.
- Провал: красный тест; live-тесты в non-live; изменены дни 22–24; stateless-тест дня 22 сломан; изменён `requirements.txt`; добавлены пакеты; в приёмку попал внешний стенд.
