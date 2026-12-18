import unittest
from unittest.mock import patch, Mock

from parser.catalog import BASE, DOC, ROOTS, address, inspect_html, Index
from parser.pilot import audit, CONTROL, HISTORICAL, discover, guard, run


def schedule(name="1 ИСОСП (б)", cell="л. Математика<br>Тестов А.Б. К_001"):
    return f"""<p>Расписание занятий учебной группы: {name}
    Неделя: 1-я (07.09.2026 - 13.09.2026)</p>
    <table><tr><td>Пары</td></tr><tr><td>Время</td></tr>
    <tr><td>Пнд</td><td>{cell}</td></tr></table>"""


def site(url):
    if url in ROOTS.values():
        idx = list(ROOTS.values()).index(url)
        return "OK", f'<a href="{DOC}{idx}.html">1 ИСОСП (б)</a>', url
    if url == HISTORICAL:
        return "HTTP_404", "", url
    return "OK", schedule(), url


class PilotTests(unittest.TestCase):
    def test_origins(self):
        for ref in ("http://orel.ranepa.ru/raspisanie/a", "//other.invalid/", "file:///etc",
                    DOC + "%2e%2e/notes", DOC + "%252e%252e/notes", "/admin",
                    "https://orel.ranepa.ru@other.invalid/raspisanie/"):
            self.assertFalse(address(BASE, ref))
        self.assertEqual(address(BASE, DOC+"a b.html#part"), BASE+DOC+"a%20b.html")

    def test_dns(self):
        with patch("socket.getaddrinfo", return_value=[(0, 0, 0, 0, ("127.0.0.1", 443))]):
            self.assertIsNone(run(lambda _: None))

    def test_guard(self):
        for method, kind in (("GET", "script"), ("POST", "document")):
            route = Mock()
            route.request.method, route.request.resource_type = method, kind
            route.request.url = CONTROL
            guard(route)
            route.abort.assert_called_once()

    def test_statuses(self):
        self.assertEqual(inspect_html("<script>loading</script>")[0], "PLACEHOLDER")
        self.assertEqual(inspect_html(schedule(cell=""))[0], "EMPTY_REVIEW")
        self.assertEqual(inspect_html("<table></table>")[0], "PARSE_ERROR")
        self.assertEqual(inspect_html(schedule()+schedule("2 ТЕСТ"))[0], "MULTIPLE_GROUPS")

    def test_subgroups(self):
        html = schedule(cell="пр. Тест<br>1 п/г Первый А.Б. / 2 п/г Второй В.Г. К_001")
        event = inspect_html(html)[2][0]
        self.assertEqual(event.room, "— / К_001")
        self.assertIn("2 п/г Второй В.Г.", event.teacher)

    def test_nested_cycle(self):
        root = ROOTS["ГМУ"]
        def fetch(url):
            if url == root:
                return "OK", '<a href="part/">Курс</a>', url
            if url == root+"part/":
                return "OK", f'<a href="../">Курс</a><a href="{CONTROL}">Группа</a>', url
            return site(url)
        links, _, pages = discover(fetch)
        self.assertEqual(pages["ГМУ"], 2)
        self.assertIn(CONTROL, links["ГМУ"])

    def test_terms(self):
        index = Index(BASE)
        index.feed(f'<h3>Очная</h3><a href="{CONTROL}">X</a>'
                   f'<h3>Очная 2 семестр</h3><a href="{CONTROL}">X</a>')
        self.assertEqual([x[2] for x in index.links], ["Очная", "Очная 2 семестр"])

    def test_private_summary(self):
        lines = []
        calls = []
        def fetch(url):
            calls.append(url)
            return site(url)
        self.assertTrue(audit(fetch, lines.append))
        self.assertEqual(len(calls), 7+5+1)
        self.assertEqual(len(set(calls)), len(calls))
        for value in ("Тестов", "К_001", "Математика", "ИСОСП", "https://"):
            self.assertNotIn(value, str(lines))

    def test_control_mismatch(self):
        def fetch(url):
            return ("OK", schedule("2 ТЕСТ"), url) if url == CONTROL else site(url)
        lines = []
        self.assertFalse(audit(fetch, lines.append))
        self.assertIn("GROUP_MISMATCH", str(lines))

    def test_missing_root(self):
        def fetch(url):
            return ("TIMEOUT", "", url) if url == ROOTS["ГИА"] else site(url)
        self.assertFalse(audit(fetch, lambda line: None))
