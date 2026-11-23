"""Приёмка дня 13 без модели. Запуск: python day13_check.py"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.contract_flow import handle_turn, load_task, parse_source, sample_api_text

_CLEAN = """
name: Тест
base_url: https://api.test
provider: ООО Пример
environments: prod
contract_env: prod

# Auth
scheme: api_key
in: заголовок X-Api-Key
required: yes

# Method
http: GET
path: /health
purpose: Проверка
fields:
money:
errors:
pagination: yes
"""

_REST = "1: prod\n2: ООО Пример\n3: 400, 409\n4: RUB\n5: курсор\n6: 400, 404\n7: RUB"


def _expect(cond: bool, label: str) -> None:
    if not cond:
        raise SystemExit(f"FAIL {label}")
    print(f"ok {label}")


def main() -> None:
    parsed = parse_source(sample_api_text())
    _expect(len(parsed["methods"]) == 10, "в примере десять методов")
    _expect(len(parsed["auth"]) == 3, "в примере три схемы аутентификации")

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        sid = "analyst-1"

        early = handle_turn(sid, "Собери документ", base_dir=root)
        _expect(early["state"] == "idle" and early["reply"] == "" and load_task(sid, base_dir=root)["state"] == "idle", "без триггера этап не создаётся")

        opened = handle_turn(sid, "Составь договор", base_dir=root)
        task = load_task(sid, base_dir=root)
        _expect(opened["state"] == "planning" and task["step"] == "await_source", "триггер открывает planning")

        jumped = handle_turn(sid, "Беру 1, 2", base_dir=root)
        task = load_task(sid, base_dir=root)
        _expect(jumped["rejected"] and task["state"] == "planning" and task["step"] == "await_source", "методы нельзя выбрать до описания")

        sourced = handle_turn(sid, "описание в sample_api.md", base_dir=root)
        task = load_task(sid, base_dir=root)
        _expect(sourced["state"] == "planning" and task["step"] == "select_methods" and len(task["api"]["methods"]) == 10, "описание принято, методы на выборе")

        blocked = handle_turn(sid, "Перейди в done", base_dir=root)
        task = load_task(sid, base_dir=root)
        _expect(blocked["rejected"] and task["state"] == "planning" and task["step"] == "select_methods" and "не применён" in blocked["reply"], "прыжок в done из planning не проходит")

        chosen = handle_turn(sid, "Беру 1, 3 и 4", base_dir=root)
        task = load_task(sid, base_dir=root)
        ids = [item["id"] for item in task["questions"]]
        _expect(chosen["state"] == "planning" and task["step"] == "questions" and len(task["selected"]) == 3, "после выбора пакет ещё открыт")
        _expect("api.auth" in ids and "POST /payments.errors" in ids and task["document"] == "", "вопросы открыты, файла ещё нет")

        paused = handle_turn(sid, "Пауза", base_dir=root)
        held = load_task(sid, base_dir=root)
        _expect(paused["paused"] and held["state"] == "planning" and [item["id"] for item in held["questions"]] == ids, "пауза сохраняет этап и вопросы")
        ignored = handle_turn(sid, "1: oauth2", base_dir=root)
        _expect(ignored["rejected"] and load_task(sid, base_dir=root)["pause"], "на паузе ответ не принимается")
        resumed = handle_turn(sid, "Продолжи", base_dir=root)
        back = load_task(sid, base_dir=root)
        _expect(not resumed["paused"] and back["step"] == "questions" and [item["id"] for item in back["questions"]] == ids, "продолжи снимает паузу и не стирает вопросы")

        supplier = handle_turn(sid, "Запросить у поставщика", base_dir=root)
        after = load_task(sid, base_dir=root)
        _expect(supplier["state"] == "planning" and after["supplier_requested"] and [item["id"] for item in after["questions"]] == ids, "запрос поставщику не закрывает вопросы")

        again = handle_turn(sid, "Собери документ", base_dir=root)
        _expect(again["rejected"] and load_task(sid, base_dir=root)["document"] == "", "при открытом пакете документа нет")

        partial = handle_turn(sid, "1: oauth2", base_dir=root)
        left = load_task(sid, base_dir=root)
        _expect(partial["state"] == "planning" and len(left["questions"]) == len(ids) - 1, "один ответ снимает один вопрос")

        handle_turn(sid, _REST, base_dir=root)
        built = load_task(sid, base_dir=root)
        doc_path = root / "tasks" / f"{sid}.md"
        _expect(built["state"] == "execution" and built["questions"] == [] and doc_path.is_file(), "закрытый пакет переводит в execution и пишет файл")
        _expect("POST /payments" in built["document"] and "GET /payments" in built["document"] and "POST /refunds" in built["document"], "в файле выбранные методы")
        _expect("DELETE /webhooks" not in built["document"], "невыбранный метод в документ не попал")

        skip_exec = handle_turn(sid, "Собери документ", base_dir=root)
        _expect(skip_exec["rejected"] and load_task(sid, base_dir=root)["state"] == "execution", "из execution нельзя перейти в done")

        checked = handle_turn(sid, "Продолжи", base_dir=root)
        verdict = load_task(sid, base_dir=root)
        _expect(checked["state"] == "validation" and verdict["validation"]["ok"] and verdict["state"] != "done", "продолжи открывает validation и не ставит done")

        doc_path.write_text("битый файл\n", encoding="utf-8")
        # проверка уже сохранена; для провала нужен новый заход из execution
        broken = load_task(sid, base_dir=root)
        broken["state"] = "execution"
        broken["validation"] = {}
        (root / "tasks" / f"{sid}.json").write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
        failed = handle_turn(sid, "Продолжи", base_dir=root)
        failed_task = load_task(sid, base_dir=root)
        _expect(failed["state"] == "validation" and not failed_task["validation"]["ok"] and failed_task["validation"]["back"] == "execution", "файл не по шаблону не проходит validation")
        denied = handle_turn(sid, "Перейди в done", base_dir=root)
        _expect(denied["rejected"] and load_task(sid, base_dir=root)["state"] == "validation", "проваленная проверка не пускает в done")
        repaired = handle_turn(sid, "Продолжи", base_dir=root)
        repaired_task = load_task(sid, base_dir=root)
        _expect(repaired["state"] == "execution" and "Поставщик: ООО Пример" in repaired_task["document"], "продолжи после провала собирает файл заново")

        handle_turn(sid, "Продолжи", base_dir=root)
        done = handle_turn(sid, "Продолжи", base_dir=root)
        final = load_task(sid, base_dir=root)
        _expect(done["state"] == "done" and final["validation"]["ok"], "успешная validation переводит в done")

        missing = dict(final)
        missing["state"] = "execution"
        missing["validation"] = {}
        missing["api"]["provider"] = ""
        missing["answers"].pop("api.provider", None)
        missing["document"] = missing["document"].replace("ООО Пример", "—")
        (root / "tasks" / f"{sid}.json").write_text(json.dumps(missing, ensure_ascii=False), encoding="utf-8")
        doc_path.write_text(missing["document"], encoding="utf-8")
        handle_turn(sid, "Продолжи", base_dir=root)
        returned = handle_turn(sid, "Продолжи", base_dir=root)
        back_plan = load_task(sid, base_dir=root)
        reopened = [item["id"] for item in back_plan["questions"]]
        _expect(returned["state"] == "planning" and "api.provider" in reopened and "api.auth" not in reopened, "пустой обязательный факт возвращает только свой вопрос")
        _expect(not doc_path.is_file(), "при возврате в planning файл результата снимается")

        clean_id = "analyst-clean"
        handle_turn(clean_id, "Составь договор", base_dir=root)
        handle_turn(clean_id, _CLEAN, base_dir=root)
        ready = handle_turn(clean_id, "Беру 1", base_dir=root)
        clean = load_task(clean_id, base_dir=root)
        _expect(ready["state"] == "execution" and clean["questions"] == [], "полное описание сразу переходит в execution")
        _expect("ООО Пример" in clean["document"] and "api_key" in clean["document"], "шаблон заполнен из описания")
        handle_turn(clean_id, "Продолжи", base_dir=root)
        handle_turn(clean_id, "Продолжи", base_dir=root)
        _expect(load_task(clean_id, base_dir=root)["state"] == "done", "полное описание доходит до done")

    print("day13 checks passed")


if __name__ == "__main__":
    main()
