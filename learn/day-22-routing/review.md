# Сверка day-22-routing

Дата: 2026-12-05. Роль: старший. Статус на входе: senior.

Прочитано: `learn/roles/senior.md`, `assignment.md`, `postanovka.md`, `requirements.md` (`согласовано: да`), `tz.md`, `scenarios.md` (`согласовано: да`), `learn/day-22/requirements.md`, `learn/day-22/tz.md`, `learn/day-22/rag-eval.md`, `learn/day-22/e4-smart.md`, `learn/day-22/eval-questions.md`, `app/day21_index.py`, `app/day21_search.py`, `app/rag.py`, `app/day22_rag_eval.py`, `app/tools/search_documents.py`, `data/day21/manifest.json`, `video/AGENTS.md`.

## Цепочка

| № | Пункт задания и постановки | Критерий ТЗ | Сценарий |
|---|---|---|---|
| 1 | разбиение корпуса по `doc_type` | ТЗ 2, 3: docs → recursive, java → ast_java, bpmn → structural; чанк не попадает в чужую ветку | S-index, S-tests |
| 2 | docs → нативный recursive, без LangChain, 800/100 | ТЗ 3.1, 7: разделители, инвариант координат, покрытие, code fence, детерминизм | S-index, S-tests |
| 3 | java → ast_java в новой code-коллекции | ТЗ 3.2, 4: `day22r_code`; `chunk_id`/текст выбранного файла равны `day21_ast`; fallback помечен | S-index, S-tests |
| 4 | BPMN/XML → structural, process/lane | ТЗ 3.3, 7: bpmn только structural; `section` содержит process/lane; синтетический BPMN с `<lane>` | S-index, S-tests |
| 5 | переиндексация, новые коллекции, day21 не трогаем | ТЗ 2, 5: `day22r_text`/`day22r_code`; хэши `data/day21/*` до/после; `git status` | S-index |
| 6 | маршрутизация поиска: два индекса и слияние | ТЗ 4, 6: один эмбеддинг, слияние по score, дедуп, top-5, `per_index`; ошибка одного индекса → `unavailable` | S-compare, S-tests |
| 7 | k и порог зафиксированы до прогона | ТЗ 4, 6: `k=5`, `threshold=0.30`, без перекалибровки | S-compare, S-report |
| 8 | те же 10 вопросов плюс граничные | ТЗ 5, 6: 15 вопросов; b01–b03 дословно из `e4-smart.md`; b04 — process/flowNode, b05 — sequenceFlow | S-questions, S-main-questions, S-compare |
| 9 | сравнение с текущей structural, только поиск, 30 строк | ТЗ 6: 30 строк, LLM не вызывается; `recall@5`, `hit@1`, MRR, `empty`, `false_accept`, `split_fact`; отчёт | S-compare, S-report |
| 10 | день 22 не переписывать | ТЗ 1, 8: `/rag` остаётся structural; `test_day22_rag.py` зелёный; `DEFAULT_SYSTEM` тот же | S-rag, S-tests |
| 11 | без новых пакетов | ТЗ 1, 7: `requirements.txt` не изменён; нет импортов LangChain/tiktoken | S-tests, S-index |

Все 11 пунктов задания и постановки в ТЗ есть, у каждого есть критерий и хотя бы один id сценария из `scenarios.md`. Сценарии: `согласовано: да`, семь сценариев, у всех `ролик: нет` и пометка «Реплики нет».

## Решения

| Решение | requirements | ТЗ | Сверка |
|---|---|---|---|
| О1 | Б: два индекса и слияние | Б: `two_index_merge`, `per_index` | совпадает |
| О2 | А: Java пересобрать в `day22r_code`, `chunk_id` равны `day21_ast` | А: `chunk_ast`, сверка с `data/day21/indexes/ast_java.json` | совпадает |
| О3 | А: recursive 800/100, разделители `\n\n → \n → . / ! / ? / ; → пробел → символ` | А: те же параметры и разделители | совпадает |
| О4 | А: `k=5`, порог 0.30 без калибровки | А: `threshold: 0.30`, `k: 5` | совпадает |
| О5 | 5 граничных: b01–b03, b04 process/flowNode, b05 sequenceFlow | То же; lane — синтетический тест | совпадает |
| О6 | А: `/rag` остаётся structural | А: раздел 8, routed только в команде сравнения | совпадает |

## Проверки

- Коллекции: ровно две новые (`day22r_text` — docs + bpmn, `day22r_code` — java), слияние по score с дедупом по `chunk_id`; code-коллекция только для Java; имена не совпадают с `day21_*` и `day22_e4_*`.
- Recursive-параметры: 800/100 в requirements и ТЗ, параметры нарезки в манифесте; реализация нативная, LangChain/tiktoken запрещены.
- Порог и k: 0.30 и 5 из `data/day21/manifest.json`; в манифесте задачи и каждой строке журнала; перекалибровка в «не входит».
- Граничный набор: 5 вопросов, b01–b03 совпадают с `learn/day-22/e4-smart.md`, b04 заменяет lane на process/flowNode, b05 — XML sequenceFlow. Ожидаемые строки b01–b05 в корпусе есть (проверено по распарсенному тексту, не только по raw-файлу).
- Lane-замена: в корпусе 4 BPMN-файла, элементов `<lane>` нет (поиск по `<lane\b` — 0); замена b04 обоснована в О5 и ТЗ 3.3/5, lane остаётся в коде и покрывается синтетическим тестом.
- `/rag`: `RAG_STRATEGY = "structural"`, `RAG_K = 5`, порог из манифеста дня 21; `app/rag.py`, `app/api/routes/rag.py`, `app/static/rag.html` в «не меняются»; routed-поиск живёт в отдельной команде.
- День 22: `learn/day-22/*` и код дня 22 в «не входит»; 10 вопросов только читаются; `DEFAULT_SYSTEM` и его SHA не меняются; регрессия `tests/test_day22_rag.py` в тестах.
- День 21: `data/day21/manifest.json` (223 structural, 163 ast, threshold 0.30, `corpus_hash 1b569b31…`), корпус 32 файла / 75 959 символов / 6–22–4 — совпадают с requirements; пересборка `day21_*` запрещена.
- Новые пакеты: НФТ-1, проверки `git diff -- requirements.txt` и grep по импортам в ТЗ 7 и S-tests.
- Сравнение: только поиск, 15 вопросов × 2 стратегии = 30 строк, LLM не вызывается, поля `answer`/`usage`/`citations` в журнале отсутствуют.

## Замечания для разработчика

Статус не меняют, но влияют на реализацию:

1. `learn/day-22-routing/eval-questions.md` ещё не создан — это артефакт разработчика до прогона (ТЗ 5, S-questions): 5 строк b01–b05, формат как у дня 22 (7 колонок, включая комментарий). В пакете содержание уже зафиксировано таблицей ТЗ 5.
2. Покрытие считать как в `tests/test_day21_index.py` (`_coverage_gaps` игнорирует пробельные символы): нарезка идёт внутри единиц, на стыках единиц остаются пробельные разрывы; при буквальном «весь текст без пропусков» критерий невыполним и для docs, и для bpmn.
3. BPMN: в `day21_structural` у `my-process.bpmn20.xml` и `loan.bpmn` есть 6 чанков, начинающихся с пробела между атрибутами (`start` 2571, 3178, 3352, 3847, 4344, 4872). ТЗ 3.3/9.4 говорит «по границам строк», но ТЗ 3.2/7 требует совпадения с `day21_structural`, а тест 7 сформулирован как «не внутри тега». В тесте проверять границу по атрибуту/пробелу (не внутри имени или значения), а не строго начало строки: иначе тест противоречит обязательному совпадению с `day21_structural`.

## Итог

Конфликта пакета нет: пункты задания и постановки покрыты ТЗ, критерии и сценарии на месте, решения О1–О6 совпадают с requirements и постановкой, сценарии согласованы, lane-замена обоснована, день 22 и `day21_*` не переписываются, новых пакетов нет. Нужна правка кода — задача переходит в `dev`.
