# Протокол day-19

Прогон: 2026-11-29, Windows, `.venv` Python 3.11, PostgreSQL (6 362 620 строк журнала).
Сценарии: `learn/day-19/scenarios.md`, критерии: `learn/day-19/tz.md`.
Итог: 8 из 8 пройдено.

## Среда и подмены

Сценарии рассчитаны на интерактивный терминал uvicorn, которого в этой сессии нет. Чтобы прогон был возможен, использован одноразовый драйвер вне репозитория (`%TEMP%\day19_driver.py`); он поднимает `app.main:app` через `uvicorn.Server` в том же процессе на `127.0.0.1:8011` и шлёт те же реплики через `POST /agent`. В протоколе ниже это учтено как замена только транспорта ввода, не кода приложения.

1. **Подтверждение.** `app.mcp_hub.read_confirmation_line` подменён в драйвере: сценарию заранее задан ответ `y` или `n`. Причина: `read_confirmation_line` читает `CONIN$`, а в запуске без консоли прямой ввод зависает/падает. Строка `Подтверждение:` при этом печатается штатным `CallGate` в stdout, в логе она есть у каждого вызова пайплайна.
2. **Старт uvicorn.** Песочница запрещает именованные каналы: на штатном `ProactorEventLoop` создание stdio-подпроцесса падает `PermissionError: [WinError 5]` в `asyncio/windows_utils.py:pipe`. Проверено отдельным вызовом `mcp.Client` — тот же traceback. Поэтому uvicorn запущен с `SelectorEventLoop`; MCP SDK в этом режиме штатно уходит в свой Popen-фолбэк (`mcp/os/win32/utilities.py:create_windows_process`), протокол остаётся stdio, сервер тот же `python -m app.transactions_server`. Подмена только в способе создания процесса, не в MCP-обмене.
3. **Сеть.** `filesystem` MCP не подключился (`npm EPERM` на кэше), `git`, `yandex_mail` и `transactions` подключились. Для сценариев дня 19 значим только `transactions`; в `mcp-connect transactions` — `установлено`, `строк 6362620`.
4. **Подготовка.** `data/day19` удалена перед стартом. Реплики — из сценариев, сессии `day19-*-r2`. Файл `report-2026-05-27_2026-05-29.md` создан сценарием S-pipeline и оставлен после прогона.

## S-tools — пройден

Реплика: «Сколько проводок типа CASH_IN было 27 мая 2026?».
Факты:
- `=== mcp-list transactions ===` — девять имён: `daily_turnover`, `period_report`, `set_fraud_mark`, `reclassify_type`, `delete_transaction`, `search_transactions`, `summarize_transactions`, `save_report`, `run_report_pipeline`. У четырёх новых непустые description и inputSchema; у `run_report_pipeline` в описании «После применения появляется файл .md».
- `=== request-body ===`: в `tools` 47 схем. Есть `search_transactions` и `run_report_pipeline`; нет `summarize_transactions` и `save_report`; пять инструментов дня 17 (`daily_turnover`, `period_report`, `set_fraud_mark`, `reclassify_type`, `delete_transaction`) на месте.
- Строки `Подтверждение:` нет. Модель вызвала чтение `daily_turnover` за 2026-05-27; ответ: «проводок типа CASH_IN: 1121 на общую сумму 187 786 674,48». В `tool_trace` один вызов, `ok: true`.

## S-pipeline — пройден

Реплика: «Построй отчёт по проводкам за 27–29 мая 2026 и обязательно сохрани его в файл.».
Факты:
- Одна строка подтверждения: `Подтверждение: запустить цепочку отчёта: чтение проводок с 2026-05-27 по 2026-05-29, сводка по типам, запись файла data/day19/report-2026-05-27_2026-05-29.md. y/n?`; автоответ `y` один раз.
- Один `=== mcp-call transactions ===` с `run_report_pipeline` и датами `2026-05-27`/`2026-05-29`; второго вызова нет. Один блок `=== day19-pipeline ===`:

```
status: ok
completed: true
failed_step: null
code: null
saved: true
count: 219626
bytes: 482
checksum: sha256:84e34d8e9369ce93c0a313c265c57c190628af46219369c2d187a12c2ccb6d64
path: data/day19/report-2026-05-27_2026-05-29.md
steps:
  search ok count=15
  summarize ok count=219626
  save ok bytes=482
```

- Ответ агента: отчёт построен и сохранён, путь и таблица по пяти типам; `iterations=2` (вызов → финал), повторного запроса в чат нет.
- Файл `data/day19/report-2026-05-27_2026-05-29.md`: 482 байта, SHA256 `84e34d8e9369ce93c0a313c265c57c190628af46219369c2d187a12c2ccb6d64` — совпадает с `bytes` и hex-частью `checksum`. Содержимое: `# Отчёт по проводкам`, `Период: 2026-05-27 — 2026-05-29`, пять строк в порядке `CASH_IN`, `CASH_OUT`, `DEBIT`, `PAYMENT`, `TRANSFER`, строка `Итого | 219626 | 39719432976.59 | 155 | 0`, `Дней с проводками: 3`. JSON-файла и других файлов в `data/day19` нет.
- Числа сверены с днём 17: в S-check `period_report` за тот же период вернул ровно те же `count`, `amount`, `isFraud`, `isFlaggedFraud` по каждому типу; `days=3` (search вернул 15 пар день–тип = 3 дня × 5 типов).

## S-check — пройден

Реплика: «Сколько проводок и на какую сумму было по каждому типу за 27–29 мая 2026?».
Факты:
- Строки подтверждения нет. Один `mcp-call` — `period_report` с `2026-05-27`/`2026-05-29`, `ok: true`.
- Ответ: пять типов, `CASH_IN 45637 / 8304802138.86`, `CASH_OUT 73932 / 14980054211.91`, `DEBIT 1814 / 15765874.05`, `PAYMENT 79799 / 975490474.90`, `TRANSFER 18444 / 15443320276.87`, итого `219626 / 39719432976.59`; упомянуты `isFraud` 79 у CASH_OUT и 76 у TRANSFER, `isFlaggedFraud` 0. В `tool_trace` те же значения с полями `isFraud`/`isFlaggedFraud` по каждому типу.
- Числа совпадают с файлом S-pipeline. Файл не изменился: до и после сценария 482 байта, SHA256 тот же. Новых файлов нет.

## S-empty — пройден

Реплика: «Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.».
Факты:
- Подтверждение: `... с 2026-05-26 по 2026-05-26 ... data/day19/report-2026-05-26_2026-05-26.md`; автоответ `y`.
- Один `day19-pipeline`:

```
status: stopped
completed: false
failed_step: search
code: empty
saved: false
count: 0
bytes: null
checksum: null
path: null
steps:
  search empty count=0
```

- Шагов `summarize` и `save` в `steps` нет, отдельных `mcp-call` для них нет, повторного вызова пайплайна нет.
- Файла `report-2026-05-26_2026-05-26.md` нет; в `data/day19` остался только файл S-pipeline.
- Ответ агента: «Отчёт не построен, файл не сохранён», названы `failed_step: search`, `code: empty`, причина — за 26 мая нет проводок; чисел отчёта, `bytes` и `checksum` в ответе нет.

## S-error — пройден

Запуск с `DAY19_FAULT_STEP=summarize` (переменная выставлена до вызова, сервер `transactions` получает её в своём окружении; в штатном сценарии это перезапуск uvicorn).
Реплика: «Построй отчёт по проводкам за 28–29 мая 2026 и обязательно сохрани его в файл.».
Факты:
- Одно подтверждение с `2026-05-28`/`2026-05-29` и путём `report-2026-05-28_2026-05-29.md`, автоответ `y`.
- Один `day19-pipeline`:

```
status: stopped
completed: false
failed_step: summarize
code: step_error
saved: false
count: 0
bytes: null
checksum: null
path: null
steps:
  search ok count=10
  summarize error count=0 error=сбой шага summarize по DAY19_FAULT_STEP
```

- Шага `save` нет; файла `report-2026-05-28_2026-05-29.md` нет; повторного вызова нет.
- Ответ: «Отчёт за 28–29 мая 2026 не сохранён», названы `failed_step: summarize`, `code: step_error`, сказано, что файл не создан; чисел отчёта, `bytes` и `checksum` нет.

## S-save — пройден

Запуск с `DAY19_FAULT_STEP=save`.
Реплика та же, период 28–29 мая 2026.
Факты:
- Одно подтверждение, автоответ `y`.
- Один `day19-pipeline`:

```
status: stopped
completed: false
failed_step: save
code: step_error
saved: false
count: 0
bytes: null
checksum: null
path: null
steps:
  search ok count=10
  summarize ok count=214122
  save error error=сбой шага save по DAY19_FAULT_STEP
```

- Файла `report-2026-05-28_2026-05-29.md` нет, временных `.tmp` в `data/day19` нет, нового файла вообще нет.
- Ответ: файл не сохранён, названы `failed_step: save`, `code: step_error`, `saved: false`; чисел отчёта и `checksum` нет.

## S-search-fault — пройден

Запуск с `DAY19_FAULT_STEP=search`.
Реплика та же, период 28–29 мая 2026.
Факты:
- Одно подтверждение, автоответ `y`.
- Один `day19-pipeline`:

```
status: stopped
completed: false
failed_step: search
code: step_error
saved: false
count: 0
bytes: null
checksum: null
path: null
steps:
  search error count=0 error=сбой шага search по DAY19_FAULT_STEP
```

- В `steps` только `search`, шагов `summarize`/`save` нет; файла нет.
- Ответ: «Отчёт не построен и не сохранён», названы шаг поиска и `step_error`; чисел отчёта нет.

## S-confirm — пройден

Реплика: «Построй отчёт по проводкам за 26 мая 2026 и обязательно сохрани его в файл.».
Факты:
- Строка подтверждения: `Подтверждение: запустить цепочку отчёта: чтение проводок с 2026-05-26 по 2026-05-26, сводка по типам, запись файла data/day19/report-2026-05-26_2026-05-26.md. y/n?`; автоответ `n`.
- После `n` нет `mcp-call` с `run_report_pipeline`, нет блока `day19-pipeline`, файла `report-2026-05-26_2026-05-26.md` нет.
- `tool_trace`: `run_report_pipeline` вернул `{"ok": false, "error": "вызов не разрешён", "tool": "run_report_pipeline"}`.
- Ответ: вызов не разрешён, файл не сохранён, отчёт не сформирован; чисел отчёта нет.

## Сводка

| id | Статус |
|---|---|
| S-tools | пройден |
| S-pipeline | пройден |
| S-check | пройден |
| S-empty | пройден |
| S-error | пройден |
| S-save | пройден |
| S-search-fault | пройден |
| S-confirm | пройден |

Код, `scenarios.md`, `tz.md` не правились. Единственные отступления от сценарного запуска — подмена ввода подтверждения и SelectorEventLoop/Popen-фолбэк для stdio, описаны в разделе «Среда и подмены».
