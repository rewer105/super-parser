import unittest
from parser.schedule import _parse_type_subject
from parser.merge import normalize


class DiffCreditTests(unittest.TestCase):
    def test_forms(self):
        for prefix in ("диф.зач", "Диф. зач. ", "дифзач ", "ДИФ.ЗАЧ "):
            for name in ("Методология", "НИР", "1 С:Бухгалтерия"):
                self.assertEqual(_parse_type_subject(prefix + name), ("диф.зач", name))

    def test_preserve_words(self):
        self.assertEqual(_parse_type_subject("диф.Зачисление"), ("диф", "Зачисление"))

    def test_replay(self):
        row = dict(lesson_type="диф", lesson_type_name="диф", subject="зачМетодология",
                   teacher="", room="")
        result = normalize(row)
        self.assertEqual(result["lesson_type_name"], "дифференцированный зачёт")
        self.assertEqual(result["subject"], "Методология")
        self.assertEqual(result, normalize(result))
        self.assertEqual(row["subject"], "зачМетодология")
