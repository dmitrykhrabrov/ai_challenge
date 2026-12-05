# День 22. Контрольные вопросы

утверждено: да
run_id: day22-run1

Набор из 10 вопросов по базе Flowable 8 (индекс дня 21, `structural`, 223 чанка,
порог 0.30). Вопросы пишутся как у пользователя, без подсказок про инструменты
и ожидаемое поведение. Ожидаемые строки — точные подстроки текста чанков;
`fact_in_top5` и `fact_in_shadow` считает код по объединению текстов выдачи.

Утверждение — блок `Решение:` в чате по этому файлу. После утверждения строка
`утверждено:` меняется на `да`; до этого команды `run` и `retrieval` не
запускаются. Ожидания после старта прогона не правятся: изменение набора —
новый `run_id`.

| id | вопрос | тип | ожидаемые строки | source | section | комментарий |
|---|---|---|---|---|---|---|
| q01 | Какой тип у поля conditionExpression в классе SequenceFlow? | java | protected String conditionExpression | modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java | SequenceFlow > conditionExpression | Точный тип поля, ответ в одном чанке |
| q02 | Как BooleanDataObject преобразует строку в значение в методе setValue? | java | Boolean.valueOf(value.toString()) | modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/BooleanDataObject.java | BooleanDataObject > setValue | Строковое значение приводится к boolean |
| q03 | Какой атрибут элемента process в BPMN 2.0 обязательный и на что он отображается? | docs | id: this attribute is required; maps to the key property of a Flowable ProcessDefinition object | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md | Defining a process | Обе строки в одном чанке |
| q04 | Как проверить, можно ли мигрировать экземпляр процесса, не выполняя саму миграцию? | docs | validateMigration; isMigrationValid | docs/docusaurus/docs/bpmn/ch08-ProcessInstanceMigration.md | Simple example | Ответ про validation builder и boolean |
| q05 | Какой gateway в процессе vacationRequest решает, одобрен ли отпуск? | bpmn | Request approved? | spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml | process vacationRequest > exclusiveGateway requestApprovedDecision | Имя gateway в XML процесса |
| q06 | Что задаёт направление перехода между элементами процесса? | paraphrase | have a source and target, defining the *direction* | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md | Getting started: 10 minute tutorial > XML representation | Перефраз без точных терминов, ответ про sequence flows |
| q07 | Какой JDBC URL указан для standalone H2 в туториале Flowable? | needle | jdbc.url=jdbc:h2:tcp://localhost/flowable | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md | Getting started: 10 minute tutorial > Prerequisites | Иголка: точное значение из текста |
| q08 | Сравни, какие атрибуты заданы у элемента process в документации и в процессе vacationRequest. | comparison | The process element has two attributes; name="Vacation request" | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md; spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml | Defining a process; process vacationRequest | Нужны два чанка из двух документов |
| q09 | Что в корпусе сказано про Kubernetes и Helm? | control | — | — | — | Живая внекорпусная фраза; top1 теневой выдачи меряется, при >= 0.30 пишется false_accept; фраза не подменяется |
| q10 | Kubernetes Helm | control_lex | — | — | — | Лексический контроль; день 21: kubernetes 0.275, helm 0.253; ожидается пустая выдача и not_found |

## Состав набора

- 2 Java: q01, q02.
- 2 docs: q03, q04.
- 1 BPMN: q05.
- 1 перефраз: q06.
- 1 «иголка»: q07.
- 1 сравнение двух документов: q08.
- 2 контроля: q09 (живая фраза), q10 (лексический).
