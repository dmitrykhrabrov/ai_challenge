# E4. Граничные вопросы

run_id: run1
статус: зафиксировано до первого прогона, после прогона не меняется

Граничный набор собран по правилу из `e4-smart.md`, раздел 5, до первого
прогона E4. Для каждого вопроса факт — точная подстрока текста единицы
базовой `structural` длиной больше 1200, которая пересекает границу двух
соседних чанков и целиком не лежит ни в одном из них. Левая часть факта до
границы — не больше 80 символов. Три факта из разных документов.

В ячейке ожидаемой строки `\n` означает перевод строки; сравнение идёт с
текстом чанка. Вопросы после старта прогона не меняются.

| id | вопрос | тип | ожидаемые строки | source | section | комментарий |
|---|---|---|---|---|---|---|
| b01 | Как в туториале Flowable развернуть определение процесса через API? | boundary | One way is through the API as follows. Note that all interaction with the Flowable engine happens through its *services*.\n\nDeployment deployment = repositoryService.createDeployment()\n  .addClasspathResource("FinancialReportProcess.bpmn20.xml") | docs/docusaurus/docs/bpmn/ch07a-BPMN-Introduction.md | Getting started: 10 minute tutorial > Starting a process instance | Граница чанков 2→3 единицы: S=1101, E=1185, левая часть 39 |
| b02 | Что означает true в результате проверки миграции и как затем выполнить миграцию? | boundary | Therefore, the migration will have a migration valid boolean value of true. This means we can run the actual migration without to be expected issues.\n\nprocessMigrationService.createProcessInstanceMigrationBuilder() | docs/docusaurus/docs/bpmn/ch08-ProcessInstanceMigration.md | Simple example | Граница чанков 3→4 единицы: S=1573, E=1648, левая часть 76 |
| b03 | Что делают методы setSourceFlowElement и getTargetFlowElement в SequenceFlow? | boundary |     public void setSourceFlowElement(FlowElement sourceFlowElement) {\n        this.sourceFlowElement = sourceFlowElement;\n    }\n\n    public FlowElement getTargetFlowElement() {\n        return targetFlowElement;\n    } | modules/flowable-bpmn-model/src/main/java/org/flowable/bpmn/model/SequenceFlow.java | SequenceFlow > SequenceFlow | Граница чанков 2→3 единицы: S=1276, E=1335, левая часть 66 |
