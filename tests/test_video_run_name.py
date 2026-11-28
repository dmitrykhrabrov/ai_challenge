"""Имя папки ролика: номер задания берётся из имени скрипта."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video"))

from record_ui import task_id_for  # noqa: E402


class TaskIdTest(unittest.TestCase):
    def test_day_number_from_script_name(self) -> None:
        self.assertEqual(task_id_for(Path("video/script_day17.json")), "day17")
        self.assertEqual(task_id_for(Path("script_day8.json")), "day8")
        self.assertEqual(task_id_for(Path("video/script_day08.json")), "day8")

    def test_day0_without_number(self) -> None:
        self.assertEqual(task_id_for(Path("video/script.json")), "day0")


if __name__ == "__main__":
    unittest.main()
