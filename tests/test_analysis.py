import csv
import io
import json
import unittest

from parser.analysis import analyze, interval, match_group, record
from parser.catalog import inspect_html, ROOTS, DOC
from parser.full import csv_bytes, full_audit
from test_pilot import schedule, site


def rows(files, name):
    return list(csv.DictReader(io.StringIO(files[name+".csv"].decode("utf-8-sig"))))


def event(idx, group, faculty="ТТиС", cell=None, time=""):
    html = schedule(group, cell) if cell else schedule(group)
    html = html.replace("<td>Время</td>", f"<td>Время</td><td>{time}</td>")
    return record(inspect_html(html)[2][0], idx, 1, faculty, [])


def reports(*events):
    files = {}
    analyze(events, files, csv_bytes, lambda _: None)
    return files


class Matching(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(match_group("ГМУ", "1 ГОСП (б))", "1 ГОСП (б)"), "EXTRA_BRACKET")
        self.assertEqual(match_group("Юридический", "4 НБЗС Тест", "4 НБЗС-Тест"), "NAME_SEPARATOR")
        self.assertEqual(match_group("Юридический", "4 НБЗС Тест", "4 НБЗС"), "GROUP_MISMATCH")
        self.assertEqual(match_group("Аспирантура", "11 АОВ", "11 АОВ(а)"), "POSTGRAD_SUFFIX")
        self.assertEqual(match_group("ТТиС", "11 АОВ", "11 АОВ(а)"), "GROUP_MISMATCH")

    def test_program_levels(self):
        for course in (1, 2):
            self.assertEqual(match_group("ТТиС", f"{course} ПИОВ (б)", f"{course} ПИОВ (м)"),
                             "LEVEL_MISMATCH")
        self.assertEqual(match_group("ТТиС", "1 ТПОСП (б)", "1 ТРОСП (б)"), "GROUP_MISMATCH")

    def test_quarantine(self):
        def fetch(url):
            if url == ROOTS["ТТиС"]:
                return "OK", f'<a href="{DOC}conflict.html">1 ПИОВ (б)</a>', url
            if url.endswith("/conflict.html"):
                return "OK", schedule("1 ПИОВ (м)"), url
            return site(url)
        files = {}
        self.assertFalse(full_audit(fetch, lambda _: None, files))
        held = [e for e in map(json.loads, files["events.jsonl"].splitlines())
                if "LEVEL_MISMATCH" in e["review"]]
        self.assertEqual(len(held), 1)
        self.assertFalse(held[0]["faculty"])
        self.assertNotIn(held[0]["group"], files["groups.csv"].decode())
        self.assertIn(b"LEVEL_MISMATCH", files["unresolved.csv"])

    def test_times(self):
        self.assertEqual(interval("00:00–00:00", "Колледж", 1), ("08:00", "09:30", "bells"))
        self.assertEqual(interval("9:05 – 10:15", "Колледж", 1), ("09:05", "10:15", "document"))
        self.assertEqual(interval("12:00-11:00", "ГМУ", 2)[2], "unknown")

    def test_stream_with_duplicate(self):
        files = reports(event(1,"1 А"), event(2,"2 А"), event(3,"1 А"), event(4,"3 А"))
        streams = rows(files, "streams")
        self.assertEqual(len(streams), 1)
        self.assertEqual(streams[0]["event_ids"], "1.1 2.1 4.1")
        self.assertFalse(rows(files, "room_conflicts"))
        self.assertFalse(rows(files, "teacher_conflicts"))

    def test_overlap(self):
        files = reports(event(1,"1 А"), event(2,"2 Б", "Колледж"))
        self.assertFalse(rows(files, "streams"))
        self.assertEqual(len(rows(files, "teacher_conflicts")), 1)
        self.assertEqual(rows(files, "room_conflicts")[0]["overlap_end"], "09:20")

    def test_touching(self):
        files = reports(event(1,"1 А"), event(2,"2 Б",time="09:20-10:00"))
        self.assertFalse(rows(files, "teacher_conflicts"))

    def test_missing_room_and_subgroups(self):
        cell = "пр. Тест<br>1 п/г Первый А.Б. / 2 п/г Второй В.Г. К_001"
        files = reports(event(1,"1 А",cell=cell),event(2,"2 А",cell=cell))
        self.assertEqual(rows(files, "streams")[0]["classification"], "SHARED_SUBGROUP")
        self.assertEqual([r["room"] for r in rows(files,"subgroups")], ["","К_001"] * 2)
        cell = "л. Тест<br>Первый А.Б."
        files = reports(event(1,"1 А",cell=cell),event(2,"2 А",cell=cell))
        self.assertFalse(rows(files,"streams"))
        self.assertEqual(len(rows(files,"teacher_conflicts")),1)
    def test_many_groups_one_teacher(self):
        events = [event(i, f"{i} А", cell=f"л. Тест<br>Первый А.Б. К_{i}") for i in range(100)]
        found = rows(reports(*events), "teacher_conflicts")
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0]["event_ids"].split()), 100)
