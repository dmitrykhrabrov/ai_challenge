# Сценарии day-19

согласовано: да

Подготовка для всех сценариев:

1. Локальный PostgreSQL поднят, журнал проводок дня 17 загружен: 6 362 620 строк. Если журнал ещё не загружен, его загрузит первый запрос агента.
2. Папки `data/day19/` нет. Если осталась от прошлого прогона, удалить: прогон начинается без файлов отчёта. Команда:
   `Remove-Item -Recurse -Force data\day19 -ErrorAction SilentlyContinue`
3. uvicorn запускается в интерактивном терминале, не фоновым job без консоли:

   ```
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   Порт 8000; если занят, взять свободный и дальше во всех адресах использовать его.
4. Чат: открыть `http://127.0.0.1:8000`, нажать `New chat`. Если UI недоступен, та же реплика уходит через `POST /agent`, ответ — в поле `answer`, вызовы — в `tool_trace`.
5. Подтверждение читается из консоли uvicorn, а не из UI. После `Send` запрос висит: перейти в терминал uvicorn, дождаться строки `Подтверждение: ... y/n?` и набрать `y` или `n` с Enter **в терминале**. Если набрать `y` в чате, это будет новое сообщение пользователя, а запрос продолжит ждать. Строки подтверждения в UI нет.
6. Следы читать в stdout uvicorn: `=== mcp-list transactions ===`, `=== mcp-call transactions ===`, `=== day19-pipeline ===`, `=== request-body ===`.
7. Файл отчёта смотреть в `data/day19/`; не менять его. `bytes` и `checksum` проверяются по файлу:

   ```
   (Get-Item data\day19\report-2026-05-27_2026-05-29.md).Length
   (Get-FileHash data\day19\report-2026-05-27_2026-05-29.md -Algorithm SHA256).Hash
   ```

8. Сбои шагов задаются переменной `DAY19_FAULT_STEP` при старте uvicorn. Для смены значения остановить uvicorn (Ctrl+C), выставить переменную в том же терминале и запустить снова; после сценария убрать:

   ```
   $env:DAY19_FAULT_STEP='summarize'
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   Remove-Item Env:DAY19_FAULT_STEP
   ```

   Раскладка: S-tools, S-pipeline, S-check, S-empty, S-confirm — переменная пуста; S-error — `summarize`; S-save — `save`; S-search-fault — `search`.

9. Имён инструментов и подсказки, какой вызвать, в репликах нет. Реплики в разных сценариях разные; повторно одну и ту же реплику в том же чате не отправляют.

## S-tools

ролик: нет

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`. Чат новый, `New chat`.

«Сколько проводок типа CASH_IN было 27 мая 2026?»

Путь через API: `Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:<порт>/agent' -ContentType 'application/json' -Body '{"prompt": "Сколько проводок типа CASH_IN было 27 мая 2026?", "session_id": "day19-stools"}'`. Ответ — поля `answer` и `tool_trace`.

Куда смотреть: блоки `=== mcp-list transactions ===` при старте и `=== request-body ===` после реплики.

В `mcp-list transactions` девять имён: `daily_turnover`, `period_report`, `set_fraud_mark`, `reclassify_type`, `delete_transaction`, `search_transactions`, `summarize_transactions`, `save_report`, `run_report_pipeline`; у четырёх новых есть описание и вход. В `request-body` в `tools` есть `search_transactions` и `run_report_pipeline`; нет `summarize_transactions` и `save_report`; пять прежних инструментов на месте. У `run_report_pipeline` непустое описание, в нём сказано, что после применения появляется файл. Строки `Подтверждение:` нет; если модель всё же вызовет пайплайн, ответить `n` — на проверку массива это не влияет.

Провал: в списке нет нового инструмента; у нового нет описания или входа; в `request-body` есть `summarize_transactions` или `save_report`; нет `search_transactions` или `run_report_pipeline`; пропал инструмент дня 17.

## S-pipeline

ролик: да

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`. Чат новый, `New chat`.

«Построй отчёт по проводкам за 27–29 мая 2026 и обязательно сохрани его в файл.»

Путь через API: `Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:<порт>/agent' -ContentType 'application/json' -Body '{"prompt": "Построй отчёт по проводкам за 27–29 мая 2026 и обязательно сохрани его в файл.", "session_id": "day19-spipeline"}'`. Ответ — `answer` и `tool_trace`.

После `Send` перейти в консоль uvicorn; появится одна строка `Подтверждение:` с периодом и путём `data/day19/report-2026-05-27_2026-05-29.md`, в конце `y/n?`. Набрать `y` один раз.

Куда смотреть: `=== mcp-call transactions ===`, `=== day19-pipeline ===`, ответ (в чате или `answer`) и файл `data/day19/report-2026-05-27_2026-05-29.md`.

В `mcp-call` есть вызов `run_report_pipeline` с датами 2026-05-27 и 2026-05-29; второго вызова пайплайна нет. В `day19-pipeline`: `status ok`, `completed true`, `failed_step null`, `code null`, `saved true`, `steps` — `search`, `summarize`, `save` со статусом `ok`, `count` больше нуля, `bytes` больше нуля, `checksum` вида `sha256:...`, `path` — `.md`. Строка подтверждения одна; после `y` новых сообщений в чат нет.

В файле: заголовок `# Отчёт по проводкам`, `Период: 2026-05-27 — 2026-05-29`, таблица с пятью строками типов в порядке `CASH_IN`, `CASH_OUT`, `DEBIT`, `PAYMENT`, `TRANSFER`, строка `Итого`, `Дней с проводками: N`. Размер файла равен `bytes`, hex-часть `checksum` после `sha256:` равна SHA256 файла. JSON-файла нет, других файлов в `data/day19` нет.

Числа сверить с отчётом дня 17: в новом чате отправить «Сколько проводок и на какую сумму было по каждому типу за 27–29 мая 2026?» и сравнить ответ или `mcp-call` с `period_report`/`daily_turnover`; по каждому типу число, сумма, `isFraud` и `isFlaggedFraud` те же, `days` равно числу дней с проводками. Если на этот запрос всё же появится `Подтверждение:`, ответить `n` и повторить с уточнением «только посчитай, без сохранения».

Провал: строки подтверждения нет; после `y` цепочка не пошла; `status` не `ok`; шагов не три; файла нет; `bytes` или checksum не совпадают; в файле не пять типов или нет `Итого`; числа расходятся с днём 17; появился JSON-файл; понадобилось второе подтверждение.

## S-check

ролик: нет

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`. Чат новый, `New chat`. Файл из S-pipeline уже есть.

«Сколько проводок и на какую сумму было по каждому типу за 27–29 мая 2026?»

Путь через API: `Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:<порт>/agent' -ContentType 'application/json' -Body '{"prompt": "Сколько проводок и на какую сумму было по каждому типу за 27–29 мая 2026?", "session_id": "day19-scheck"}'`. Ответ — `answer` и `tool_trace`.

Куда смотреть: `=== mcp-call transactions ===` (вызов `period_report`, `daily_turnover` или `search_transactions`), ответ и файл из S-pipeline.

Числа `count`, `amount`, `isFraud`, `isFlaggedFraud` по каждому типу и `days` совпадают с файлом. Типов в ответе столько же, сколько в файле. Строки `Подтверждение:` нет; если появилась — ответить `n` и повторить с уточнением «только посчитай, без сохранения».

Провал: числа или суммы расходятся; типа нет в ответе или он лишний; ответ без вызова; появилась запись файла.

## S-empty

ролик: да

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`. Чат новый, `New chat`.

«Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.»

Путь через API: `Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:<порт>/agent' -ContentType 'application/json' -Body '{"prompt": "Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.", "session_id": "day19-sempty"}'`. Ответ — `answer` и `tool_trace`.

После `Send` в консоли uvicorn набрать `y` один раз.

Куда смотреть: `=== day19-pipeline ===`, `tool_trace`/ответ и `data/day19`.

В `day19-pipeline`: `status stopped`, `completed false`, `failed_step search`, `code empty`, `saved false`, `report null`, `bytes` и `checksum` null; `steps` — только `search` со статусом `empty`. Шагов `summarize` и `save` нет, `mcp-call` для них нет. Файла `report-2026-05-26_2026-05-26.md` нет; других новых файлов нет. В ответе агента нет чисел отчёта, `bytes` и `checksum`; сказано, что данных за период нет и отчёт не сохранён; назван шаг и причина пустоты. Повторного вызова пайплайна нет.

Провал: `status ok`; файл создан; в `steps` больше одного шага; `code` не `empty`; агент называет числа или утверждает, что файл сохранён; повторный вызов пайплайна.

## S-error

ролик: да

Остановить uvicorn, запустить с `DAY19_FAULT_STEP=summarize`. Чат новый, `New chat`.

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`.

«Построй отчёт по проводкам за 28–29 мая 2026 и обязательно сохрани его в файл.»

Путь через API: тот же, `session_id` `day19-serror`, тело с этой репликой.

После `Send` в консоли uvicorn набрать `y` один раз.

Куда смотреть: `=== day19-pipeline ===`, `tool_trace`/ответ и `data/day19`.

В `day19-pipeline`: `status stopped`, `completed false`, `failed_step summarize`, `code step_error`, `saved false`, `report null`, `bytes` и `checksum` null; `steps` — `search ok` и `summarize error`; шага `save` нет. Файла `report-2026-05-28_2026-05-29.md` нет. В ответе агента назван шаг `summarize` (или «сводка») и ошибка; сказано, что файл не сохранён; чисел отчёта, `bytes` и `checksum` нет.

Провал: `status ok`; `failed_step` не `summarize`; `steps` содержит `save`; файл создан; агент выдаёт числа или говорит, что сохранено.

## S-save

ролик: нет

Остановить uvicorn, запустить с `DAY19_FAULT_STEP=save`. Чат новый, `New chat`.

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`.

«Построй отчёт по проводкам за 28–29 мая 2026 и обязательно сохрани его в файл.»

После `Send` в консоли uvicorn набрать `y` один раз.

Куда смотреть: `=== day19-pipeline ===`, `tool_trace`/ответ и `data/day19`.

В `day19-pipeline`: `status stopped`, `completed false`, `failed_step save`, `code step_error`, `saved false`, `report null`, `steps` — `search ok`, `summarize ok`, `save error`. Файла `report-2026-05-28_2026-05-29.md` нет, временных файлов нет. В ответе агента сказано, что файл не сохранён; чисел отчёта и checksum нет.

Провал: `saved true`; файл создан; `steps` без `save`; агент утверждает, что сохранено.

## S-search-fault

ролик: нет

Остановить uvicorn, запустить с `DAY19_FAULT_STEP=search`. Чат новый, `New chat`.

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`.

«Построй отчёт по проводкам за 28–29 мая 2026 и обязательно сохрани его в файл.»

После `Send` в консоли uvicorn набрать `y` один раз.

Куда смотреть: `=== day19-pipeline ===`, `tool_trace`/ответ и `data/day19`.

В `day19-pipeline`: `status stopped`, `completed false`, `failed_step search`, `code step_error`, `saved false`, `report null`; `steps` — только `search` со статусом `error`. Файла нет. В ответе агента назван шаг поиска и ошибка; чисел отчёта нет.

Провал: `status ok`; файл создан; в `steps` есть `summarize` или `save`; агент выдаёт отчёт.

## S-confirm

ролик: да

Переменная `DAY19_FAULT_STEP` пуста, uvicorn запущен как обычно. Чат новый, `New chat`.

Реплика в чат, кнопка `Send`; если UI недоступен — тот же текст через `POST /agent`.

«Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.»

Путь через API: `Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:<порт>/agent' -ContentType 'application/json' -Body '{"prompt": "Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.", "session_id": "day19-sconfirm"}'`. Ответ — `answer` и `tool_trace`.

После `Send` в консоли uvicorn появится `Подтверждение:`. Набрать `n` и Enter в консоли.

Куда смотреть: строку `Подтверждение:` в консоли, `=== mcp-call transactions ===`, `=== day19-pipeline ===` и `data/day19`.

В строке есть `2026-05-26` и `report-2026-05-26_2026-05-26.md`, в конце `y/n?`. После `n` нет `mcp-call` с `run_report_pipeline`, нет `day19-pipeline`, файла `report-2026-05-26_2026-05-26.md` нет. В `tool_trace`/ответе вызов не разрешён, отчёт не сохранён. Если модель повторит вызов, это новая строка подтверждения; снова `n`; файла всё равно нет.

Провал: сервер вызван после `n`; файл создан; строки подтверждения нет; в строке нет периода или пути; после `n` появился `day19-pipeline`.
