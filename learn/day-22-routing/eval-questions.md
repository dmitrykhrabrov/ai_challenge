# Day 22-routing. Граничные вопросы

Зафиксировано до прогона: 2026-12-05. Набор b01–b05 не правится после старта
прогона; изменение набора — новый `run_id`.

b01–b03 — вопросы из `learn/day-22/e4-smart.md` дословно (факты, разрезанные
в базовой `structural`). b04 заменяет «BPMN lane»: в корпусе нет элементов
`<lane>` (только `BPMNPlane` диаграммы), поэтому проверяется process/flowNode
на реальном корпусе, а поддержка lane — синтетическим юнит-тестом. b05 —
XML `sequenceFlow` с `conditionExpression`.

Ожидаемые строки — точные подстроки текста корпуса; проверены до прогона.

| id | вопрос | тип | ожидаемые строки | source | section | комментарий |
|---|---|---|---|---|---|---|
| b01 | Как в туториале Flowable развернуть определение процесса через API? | docs | `repositoryService.createDeployment()` | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md | Getting started: 10 minute tutorial > Starting a process instance | Факт про deployment через repositoryService; в structural разрезан |
| b02 | Что означает true в результате проверки миграции и как затем выполнить миграцию? | docs | `validateMigration`; `isMigrationValid` | docs/docusaurus/docs/bpmn/ch08-ProcessInstanceMigration.md | Simple example | Две строки факта в одном разделе; в structural разрезаны |
| b03 | Что делают методы setSourceFlowElement и getTargetFlowElement в SequenceFlow? | java | `setSourceFlowElement`; `getTargetFlowElement` | modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java | SequenceFlow > setSourceFlowElement | Java-вопрос идёт в code-коллекцию ast_java; в structural факт разрезан |
| b04 | Какие элементы процесса vacationRequest идут после стартового события? | bpmn | `flow1`; `handleRequest` | spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml | process vacationRequest > sequenceFlow | process/flowNode на реальном корпусе; lane в корпусе нет и покрыт синтетическим тестом |
| b05 | Какое условие задано у sequenceFlow flow3 в процессе vacationRequest? | bpmn | `vacationApproved == 'Approve'` | spring-boot-example/src/main/resources/processes/VacationRequest.bpmn20.xml | process vacationRequest > sequenceFlow | XML sequenceFlow с conditionExpression |
