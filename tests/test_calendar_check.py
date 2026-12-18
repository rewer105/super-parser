import unittest

from parser.calendar_check import check_dates
from parser.full import csv_bytes
from test_analysis import event, rows, reports


def entry(uid, day, label, week, source=30, **extra):
    return dict(id=uid, source=source, date=day, weekday=label, week_number=week,
                group="Тест", review=[], **extra)


def check(*events):
    files = {}
    result = check_dates(events, files, csv_bytes, lambda _: None)
    return result, rows(files, "date_corrections")


class CalendarCheck(unittest.TestCase):
    def test_december(self):
        anchor = entry("a", "2026-12-21", "Пнд", 17)
        tail = [entry(str(i), f"2027-12-{28+i}", label, 18)
                for i, label in enumerate(("Пнд", "Втр", "Срд"))]
        result, changes = check(anchor, *tail)
        self.assertEqual(len(changes), 3)
        self.assertEqual([x["date"] for x in result[1:]], ["2026-12-28","2026-12-29","2026-12-30"])
        self.assertEqual(tail[0]["date"], result[1]["original_date"])

    def test_do_not_borrow_anchor(self):
        result, changes = check(entry("a","2026-12-21","Пнд",17,source=1),
                                entry("b","2027-12-28","Пнд",18))
        self.assertEqual(result[1]["review"], ["DATE_REVIEW"])
        self.assertFalse(changes[0]["corrected_date"])

    def test_actual_2027(self):
        result, changes = check(entry("a","2027-12-28","Втр",18))
        self.assertFalse(changes)
        self.assertEqual(result[0]["date"], "2027-12-28")

    def test_broken_header(self):
        result, changes = check(entry("a","2027-12-28","Пнд",18,
                                       week_start="2027-12-28",week_end="2027-01-03"))
        self.assertEqual(result[0]["date"], "2026-12-28")
        self.assertEqual(changes[0]["reason"], "YEAR_BY_HEADER")

    def test_inconsistent_anchor(self):
        result, _ = check(entry("a","2026-12-14","Пнд",17),
                          entry("b","2027-12-28","Пнд",18))
        self.assertEqual(result[1]["review"], ["DATE_REVIEW"])

    def test_large_gym(self):
        items = [event(i, f"Группа {i}", "Колледж",
                       "Физическая культура<br>Первый А.Б. Ч-Спорт. ком") for i in range(10)]
        for idx, item in enumerate(items):
            item["teacher"] = "Тест" + "а" * idx + " А.Б."
        files = reports(*items)
        self.assertEqual(rows(files,"shared_rooms")[0]["count"],"10")
        self.assertFalse(rows(files,"room_conflicts"))
        items[0]["subject"] = "Лекция"
        self.assertTrue(rows(reports(*items),"room_conflicts"))
