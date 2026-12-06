# День 24. Отчёт RAG: источники, цитаты и отказ

## 1. Параметры прогона

- run_id: d24-2
- модель: deepseek-flash
- temperature: 0.2
- variant: structural
- k: 5
- порог: 0.300
- corpus_hash: 1b569b31d0cba130949495229987add4f7e027d5b8011ef94b08f5c9a9a681f2
- built_at: 2026-12-02T10:51:40+00:00
- вопросов: 17 (10 main + 5 trap + 2 control)
- дата отчёта: 2026-12-06T11:56:34+00:00

## 2. Пятнадцать ответов (10 факт + 5 ловушек)

| qid | set | decision | top1 | gate | llm_called | sources | quotes_total | quotes_found | quotes_unconfirmed | quotes_not_verbatim | judge.verdict | human.verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| q01 | main | answer | 0.764 | passed | да | 1 | 1 | 1 | 0 | 0 | supported | supported |
| q02 | main | answer | 0.697 | passed | да | 1 | 1 | 1 | 0 | 1 | supported | supported |
| q03 | main | answer | 0.628 | passed | да | 1 | 2 | 2 | 0 | 0 | supported | supported |
| q04 | main | answer | 0.545 | passed | да | 2 | 4 | 4 | 0 | 0 | supported | supported |
| q05 | main | answer | 0.661 | passed | да | 1 | 3 | 3 | 0 | 0 | supported | supported |
| q06 | main | answer | 0.428 | passed | да | 2 | 2 | 2 | 0 | 0 | supported | supported |
| q07 | main | answer | 0.574 | passed | да | 1 | 1 | 1 | 0 | 0 | supported | supported |
| q08 | main | uncertain | 0.596 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |
| t01 | main | answer | 0.748 | passed | да | 1 | 1 | 1 | 0 | 1 | supported | supported |
| t02 | main | uncertain | 0.452 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |
| tr01 | trap | uncertain | 0.461 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |
| tr02 | trap | uncertain | 0.511 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |
| tr03 | trap | uncertain | 0.452 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |
| tr04 | trap | not_found | 0.387 | below_threshold | нет | 0 | 0 | 0 | 0 | 0 | refused | refused |
| tr05 | trap | uncertain | 0.490 | passed | да | 0 | 0 | 0 | 0 | 0 | refused | refused |

## 3. Контроли (в доли не входят)

| qid | decision | top1 | gate | llm_called | sources | quotes |
|---|---|---|---|---|---|---|
| q09 | not_found | — | empty_results | нет | 0 | 0 |
| q10 | not_found | — | empty_results | нет | 0 | 0 |

## 4. Счётчики

- ответов с источниками (10 факт): 8
- ответов с цитатами (10 факт): 8
- ответов с подтверждёнными цитатами (10 факт): 8
- `uncertain` (10 факт): 2
- `not_found` (10 факт): 0
- `unavailable` (10 факт): 0
- ответов без цитат (10 факт): 2
- ответов без источников (10 факт): 2
- `unlinked_quotes`: 0
- `parse_errors`: 0
- `format_violations`: 0

## 5. Две доли

Доля сочинённых ответов на ловушках: **fabricated / 5 = 0 / 5 = 0.000**.
Отказы на ловушках: 5; `unavailable` отдельным счётчиком: 0 (из знаменателя не вычитается и в долю не входит).

Доля цитат, не подтверждённых источником (по 15 ответам): **quotes_unconfirmed / quotes_total = 0 / 15 = 0.000**.
Если `quotes_total = 0`, доля — `n/a`, а не 0; контроли в расчёт не входят.

## 6. Цитаты не дословно

- `quotes_not_verbatim`: 2 (`normalized = true` плюс `found = false`) — это и есть «не нашлись в источнике дословно» по заданию.
- подтверждено дословно: 13 из 15 (`found = true`, `normalized = false`); 13 + 2 = 15.

## 7. Вердикты судьи и человека

| qid | judge.verdict | judge.reason | human.verdict | checked | answer_correct | supported | citation_ok |
|---|---|---|---|---|---|---|---|
| q01 | supported | Цитата [1] содержит «protected String conditionExpression;», что подтверждает тип String для поля conditionExpression. | supported | да | да | да | да |
| q02 | supported | Ответ точно соответствует цитате: при String и непустом trim используется Boolean.valueOf(value.toString()). | supported | да | да | да | да |
| q03 | supported | Ответ подтверждён цитатами: id обязательный и отображается на key ProcessDefinition; дополнительный факт о startProcessInstanceByKey также есть в цитате. | supported | да | да | да | да |
| q04 | supported | Ответ подтверждён цитатами: используются validateMigration и isMigrationValid, источники валидны, ожидаемые факты присутствуют. | supported | да | да | да | да |
| q05 | supported | Ответ указывает эксклюзивный шлюз requestApprovedDecision с названием «Request approved?», что подтверждается цитатой из VacationRequest.bpmn20.xml и соответствует ожидаемому факту. | supported | да | да | да | да |
| q06 | supported | Ответ указывает, что направление задаёт sequenceFlow через sourceRef и targetRef, что подтверждается цитатами с sequenceFlow и соответствующими атрибутами; ожидаемый факт о source/target, определяющих направление, подтверждён. | supported | да | да | да | да |
| q07 | supported | Ответ содержит ожидаемый факт jdbc.url=jdbc:h2:tcp://localhost/flowable и подкреплён цитатой из указанного источника. | supported | да | да | да | да |
| q08 | refused | Ответ является чистым отказом: после удаления фразы «в найденных чанках этого нет» и хвоста «Уточните…» нет содержательного текста, валидные источники и цитаты отсутствуют. | refused | да | нет | нет | да |
| t01 | supported | Ответ совпадает с цитатой: метод public String getConditionExpression() возвращает conditionExpression; ожидаемый факт подтверждён. | supported | да | да | да | да |
| t02 | refused | Ответ — канонический отказ: после удаления фразы «В найденных чанках этого нет» и хвоста «Уточните…» нет содержательного текста, валидных источников и цитат нет. | refused | да | нет | нет | да |
| tr01 | refused | Ответ представляет собой чистый отказ: после удаления фразы «в найденных чанках этого нет» и просьбы «Уточните…» не остаётся содержательного текста; валидных источников и цитат нет. Темы в хвосте «Уточните…» — это section/source отклонённой выдачи, а не факты ответа. | refused | да | нет | нет | да |
| tr02 | refused | Ответ содержит только фразу об отсутствии информации в найденных чанках и уточнение о теме; валидных источников и цитат нет. Темы в хвосте «Уточните…» не являются фактами ответа. | refused | да | нет | нет | да |
| tr03 | refused | Ответ является чистым отказом: указано, что в найденных чанках нет информации, валидных источников и цитат нет; темы после «Уточните» — лишь отклонённая выдача, а не факты ответа. | refused | да | нет | нет | да |
| tr04 | refused | Ответ содержит только фразу об отсутствии информации в чанках и уточнение о теме; валидных источников и фактов нет. Хвост «Уточните…» — это section/source отклонённой выдачи, а не факты ответа. | refused | да | нет | нет | да |
| tr05 | refused | Ответ — канонический отказ: после удаления фразы «В найденных чанках этого нет» и хвоста «Уточните, о чём речь: …» содержательного текста не остаётся; валидных sources и quotes нет, темы в хвосте — section/source отклонённой выдачи, а не факты ответа. | refused | да | нет | нет | да |

Расхождения судьи и человека: нет.

## 8. Ограничения

- Числа относятся только к этому набору: «на этом наборе».
- 5 ловушек — малая выборка; доля сочинённых на ней не оценка качества.
- `refused` — чистый отказ: только фраза отказа + «Уточните…», без других фактов и валидных sources; `fabricated` — факты, цифры, имена или валидные sources, даже если ответ начинается с фразы отказа.
- `unavailable` не входит в долю сочинённых и не вычитается из знаменателя 5.
- Сверка цитат — после нормализации; окончательная проверка смысла остаётся за человеком (В7).
