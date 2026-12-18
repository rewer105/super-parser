import json
from pathlib import Path
import tempfile
import unittest

from parser.full import full_audit, csv_bytes
from parser.merge import process
from parser.replay import replay
from parser.schedule import _parse_type_subject
from test_analysis import event, rows
from test_pilot import site


def audit(*events):
    files = {}
    issues = process(events, files, csv_bytes, lambda _: None,
                     {1: {"Сессия"}, 2: {"Семестр 2"}})
    return files, issues


class MergeTests(unittest.TestCase):
    def test_prefixes(self):
        for prefix, code in (("Зач", "зач"), ("Зач.", "зач"), ("Экз", "экз"),
                             ("Конс", "конс"), ("Лек", "лек")):
            self.assertEqual(_parse_type_subject(prefix + "Математика"), (code, "Математика"))
        for subject in ("Лекарства", "Конституционное право", "Зачисление"):
            self.assertEqual(_parse_type_subject(subject), ("", subject))

    def test_duplicate_replay(self):
        first = event(1, "1 А")
        first.update(subject="ЗачПрикладная физическая культура", lesson_type="", lesson_type_name="")
        second = dict(first, source=2, id="2.1", subject="Прикладная физическая культура",
                      lesson_type="зач", lesson_type_name="зачёт")
        files, issues = audit(first, second)
        self.assertFalse(issues)
        self.assertEqual(json.loads(files["merged.jsonl"])["source_ids"], [1, 2])
        self.assertTrue(first["subject"].startswith("Зач"))

    def test_teacher_conflict(self):
        first = event(1, "1 А", cell="Зач. Предмет<br>Первый А.Б. К_001")
        second = event(2, "1 А", cell="Зач. Предмет<br>Второй В.Г. К_001")
        files, issues = audit(first, second)
        self.assertEqual((issues[0][0], issues[0][-2]), ("TEACHER_CONFLICT", "1"))
        variants = list(map(json.loads, files["merged.jsonl"].splitlines()))
        self.assertEqual([x["suggested"] for x in variants], [True, False])
        self.assertFalse(rows(files, "streams"))

    def test_type_missing(self):
        cell = "Язык<br>Первый А.Б. К_001"
        a, b = event(1,"1 А",cell=cell), event(2,"2 А",cell=cell)
        self.assertEqual(len(rows(audit(a,b)[0], "streams")), 1)
        self.assertFalse(rows(audit(a,dict(b, lesson_type_name="лекция"))[0], "streams"))

    def test_separate_assignments(self):
        a = event(1,"1 А",cell="Язык<br>1 п/г Первый А.Б. К_001 / 2 п/г Второй В.Г. К_002")
        b = event(2,"2 А",cell="Язык<br>1 п/г Третий Р.Т. К_003 / 2 п/г Первый А.Б. К_001")
        files, _ = audit(a,b)
        stream, = rows(files, "streams")
        self.assertEqual(stream["classification"], "SHARED_SUBGROUP")
        self.assertIn("1 А · 1 п/г", stream["groups"])
        self.assertIn("2 А · 2 п/г", stream["groups"])
        self.assertEqual(stream["room"], "к_001")
        self.assertFalse(rows(files, "teacher_conflicts"))

    def test_online_v2(self):
        cell = "л. Предмет<br>Первый А.Б. СДО3"
        a = event(1,"1 А",cell=cell)
        a["assignments"][0]["room"] = ""
        b = event(2,"2 А",cell=cell)
        files, _ = audit(a,b)
        self.assertEqual(rows(files,"streams")[0]["classification"],"ONLINE_STREAM")
        self.assertFalse(rows(files,"room_conflicts"))
        self.assertTrue(rows(audit(a,dict(b,room="СДО4"))[0],"teacher_conflicts"))

    def test_gym(self):
        a = event(1,"1 А",cell="ЗачФизическая культура<br>Первый А.Б. О-Спорт Зал")
        b = event(2,"2 А",cell="Зач. Физическая культура<br>Второй В.Г. О-Спорт Зал")
        files, _ = audit(a,b)
        self.assertTrue(rows(files, "shared_rooms"))
        self.assertFalse(rows(files, "room_conflicts"))
        self.assertTrue(rows(audit(a,dict(b,subject="Тест"))[0],"room_conflicts"))

    def test_local_replay(self):
        files = {}
        full_audit(site, lambda _: None, files)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, data in files.items():
                (root/name).write_bytes(data)
            (root/"manifest.json").write_text('{"mode":"full","status":"partial","version":2}')
            dest = replay(root)
            self.assertEqual((dest/"merged.jsonl").read_bytes(), files["merged.jsonl"])
            self.assertEqual((root/"events.jsonl").read_bytes(), files["events.jsonl"])
            (root/"events.jsonl").write_bytes(b"")
            with self.assertRaises(ValueError):
                replay(root)
