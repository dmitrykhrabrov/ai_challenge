# Протокол day-16

Один запуск. Чат `chat-20261128-104910-b08938`. Кнопка `New chat`, затем `Пропустить` у анкеты: без этого `Send` был закрыт. Одна реплика, одна кнопка `Send`:

«Посчитай, сколько будет 17 умножить на 24, и посмотри, какие файлы в репозитории сейчас изменены.»

Следы — терминал uvicorn этого запуска. В оболочке, где переменная проверялась до старта, `YANDEX_360_MAIL_OAUTH_TOKEN` не была задана. Процесс приложения подхватывает `.env` (`app/config.py`). В следе почта соединилась, ветка «нет токена» не наблюдалась. Токен в протокол не пишется.

## S-connect

пройден

В терминале три отдельных блока, до списков и до `=== request-body ===`:

- `=== mcp-connect filesystem ===` — `установлено`. Следом строка самого сервера filesystem про stdio и allowed directories.
- `=== mcp-connect git ===` — `установлено`.
- `=== mcp-connect yandex_mail ===` — `установлено`.

Своего протокола на месте этих серверов в следе нет: список filesystem пришёл от stdio-сервера, ответ `git_status` несёт `serverInfo.name` = `mcp-git`, список почты — имена `mail.*`.

## S-list

пройден

Тот же `Send`. Три блока:

- `=== mcp-list filesystem ===` — JSON, 14 имён: `read_file`, `read_text_file`, `read_media_file`, `read_multiple_files`, `write_file`, `edit_file`, `create_directory`, `list_directory`, `list_directory_with_sizes`, `directory_tree`, `move_file`, `search_files`, `get_file_info`, `list_allowed_directories`.
- `=== mcp-list git ===` — JSON, 14 имён: `git_status`, `git_diff_unstaged`, `git_diff_staged`, `git_diff`, `git_commit`, `git_add`, `git_reset`, `git_log`, `git_create_branch`, `git_checkout`, `git_merge`, `git_show`, `git_branch`, `git_remote`. `git_push` в списке нет.
- `=== mcp-list yandex_mail ===` — JSON, 13 имён с точкой, как вернул сервер, среди них `mail.list_folders` и `mail.delete_message`. Фразы «список не получен» нет.

## S-body

пройден

Тот же `Send`, один `POST /agent/stream`. В терминале три блока `=== request-body ===`: первый до вызовов, дальше те же `tools` плюс результаты. Это шаги одного запуска, не два отдельных `Send`.

Первое тело — один JSON. Есть `messages` и `tools`. В `messages` лежит эта реплика. В `tools` 53 схемы. Ключи схемы: `type`, `function` (`name`, `description`, `parameters`). Метки «локальный» / «MCP» в объектах нет.

Имена реестра дня 6 в `tools` есть все: `get_current_time`, `calculator`, `yandex_mail_search`, `yandex_calendar_search`, `bitrix_tasks_search`, `epub_to_text`, `read_local_text`, `session_usage`, `save_memory`, `save_profile`, `ask_agent`, `jira_search`, `confluence_pages`.

Схемы MCP этого запуска после фильтра: имена filesystem и git из списка, кроме `move_file`. `move_file` в списке был, в `tools` его нет. `git_push` нет ни в списке git, ни в `tools`. Почтовые имена в `tools` без точки: `mail_search_messages`, `mail_list_folders`, `mail_list_messages_in_folder`, `mail_list_labels`, `mail_list_messages_by_label`, `mail_get_message`, `mail_read_message`, `mail_create_draft`, `mail_update_draft`, `mail_move_messages`, `mail_add_message_labels`, `mail_remove_message_labels`, `mail_delete_message`. В `function.name` символов вне букв, цифр, `_` и `-` нет.

Описания схем с подтверждением непустые. Сверка описаний с списком сервера совпала у `read_text_file`, `git_status`, `mail_list_folders`, `edit_file`, `write_file`, `mail_delete_message`.

Ответа модели `Invalid 'tools[...].function.name'` нет. Строки `Подтверждение:` в терминале нет. Вызовов имён с подтверждением нет. Серия `git_add`, `git_commit`, `git_create_branch`, `git_checkout` на сервер не уходила.

## S-name

пройден

Отдельной реплики не было, смотрел тот же `=== request-body ===`. Сырого имени из списков S-list, которое уже лежит в реестре дня 6, в этом запуске нет. В `tools` нет имён с префиксом `filesystem_`, `yandex-mail_` или `local_`. Имена `git_*` — это сырые имена сервера git, не вторая схема при совпадении.

Молчаливой замены нет. Решение по прогону: «Считать отсутствие совпадения успехом». Пара одинаковых сырых имён этим прогоном не требуется.

## S-mixed

пройден

Тот же `Send`. В чате один ход, `stopped=final`, три вызова. Имена и аргументы из ответа модели:

- `calculator` с `{"expression":"17*24"}` — результат `408`. Имя есть в `HANDLERS` (`app/tools/__init__.py`).
- `git_status` с `{"repo_path":"C:\\Users\\khrabrov\\Projects\\ai-challenge"}` — результат через сервер, в теле `serverInfo.name` = `mcp-git`. Имени `git_status` в `HANDLERS` нет.
- дополнительно `list_allowed_directories` без аргументов, тоже через сервер.

Итог в чате опирается на оба требуемых результата: «17 × 24 = 408» и список изменённых файлов (ветка master, изменённые и неотслеживаемые пути). Тело этого запуска — блоки `=== request-body ===` из S-body.

## S-answers

пройден

`learn/day-16/answers.md` содержит три раздела. Текст совпадает с разделом 7 `tz.md`: модель не получает метку «локальный» или «MCP»; при совпадении сырых имён вторая схема идёт с префиксом пути; после выбора имени реестр дня 6 исполняется локально, имя из списка сервера — через MCP; в тот же запрос добавляются схемы сервера; MCP закрывает задачу готовым инструментом, своей реализации в агенте нет.

С прогоном сходится то, что в этом запуске видно: в `tools` метки нет, `calculator` исполнился локально, `git_status` — через сервер `mcp-git`, своей записи `git_status` в `HANDLERS` нет. Фраза ответа про префикс при совпадении сырого имени этим запуском не проверялась: совпадения не было, см. S-name.

## Факт протокола

Шесть сценариев пройдены. S-name закрыт решением: отсутствие совпадения сырых имён в этом прогоне — успех. Молчаливой замены не было.
