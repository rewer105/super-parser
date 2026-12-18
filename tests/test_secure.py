import contextlib
import csv
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from parser.full import full_audit, csv_bytes, category
from parser.secure import publish, recipients
from parser.pilot import CONTROL
from test_pilot import site


def offline(emit, collect):
    return collect(site, emit)


class AuditTests(unittest.TestCase):
    def test_duplicates(self):
        files = {}
        from parser.catalog import ROOTS, DOC

        def repeated(url):
            if url == ROOTS["ГМУ"]:
                extra = f'<a href="{DOC}second.html">1 ИСОСП (б)</a>'
                return "OK", site(url)[1] + extra, url
            return site(url)
        self.assertFalse(full_audit(repeated, lambda _: None, files))
        self.assertIn(b"DUPLICATE_DOCUMENT", files["conflicts.csv"])
        self.assertIn(b"GIA_REVIEW", files["conflicts.csv"])
        self.assertEqual(len(files["sources.csv"].splitlines()), 9)
        self.assertEqual(category("X", "", CONTROL), "Семестр 2")

    def test_source_error(self):
        def fetch(url):
            if url.endswith("/0.html"):
                return "HTTP_404", "", url
            return site(url)
        files = {}
        self.assertFalse(full_audit(fetch, lambda _: None, files))
        self.assertIn(b"HTTP_404", files["errors.csv"])

    def test_formula(self):
        data = csv_bytes("value", [("  =1+1",)])
        self.assertTrue(list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))[1][0].startswith("'"))

    def test_no_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            output, keys = Path(d)/"out", Path(d)/"keys"
            for value in ("", "AGE-SECRET-KEY-FAKE", "age1pq1" + "a"*1952):
                keys.write_text(value, encoding="ascii")
                with patch("parser.secure.subprocess.run", side_effect=OSError):
                    with self.assertRaises((ValueError, OSError)):
                        publish("pilot", output, keys, self.fail)
                self.assertFalse(output.exists())


@unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "age required")
class EncryptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.keyfile = self.folder/"recipients"
        self.output = self.folder/"out"
        self.private = []
        public = []
        for i in range(3):
            path = self.folder/f"key-{i}"
            subprocess.run(["age-keygen", "-o", str(path)], capture_output=True, check=True)
            self.private.append(path)
            public.append(subprocess.check_output(["age-keygen", "-y", str(path)]).strip())
        self.keyfile.write_bytes(b"\n".join(public[:2]))

    def decrypt(self, data, index):
        return subprocess.run(["age", "-d", "-i", str(self.private[index])],
                              input=data, capture_output=True)

    def test_two_recipients(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(publish("full", self.output, self.keyfile, offline), "partial")
        self.assertEqual(output.getvalue(), "")
        self.assertEqual([p.name for p in self.output.iterdir()], ["report.zip.age"])
        data = (self.output/"report.zip.age").read_bytes()
        self.assertNotIn(b"sources.csv", data)
        for i in (0, 1):
            result = self.decrypt(data, i)
            self.assertEqual(result.returncode, 0)
            with zipfile.ZipFile(io.BytesIO(result.stdout)) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(len(z.namelist()), 17)
                self.assertEqual(json.loads(z.read("manifest.json"))["mode"], "full")
        self.assertNotEqual(self.decrypt(data, 2).returncode, 0)
        self.assertNotEqual(self.decrypt(data[:-1]+bytes([data[-1]^1]), 0).returncode, 0)

    def test_bad_checksum(self):
        key = recipients(self.keyfile)[0]
        self.keyfile.write_text(key[:-1] + ("q" if key[-1] != "q" else "p"), encoding="ascii")
        with self.assertRaises(subprocess.CalledProcessError):
            publish("pilot", self.output, self.keyfile, self.fail)
        self.assertFalse(self.output.exists())

    def test_pilot(self):
        self.keyfile.write_text(recipients(self.keyfile)[0], encoding="ascii")
        self.assertEqual(publish("pilot", self.output, self.keyfile, offline), "complete")
        data = (self.output/"report.zip.age").read_bytes()
        with zipfile.ZipFile(io.BytesIO(self.decrypt(data, 0).stdout)) as z:
            self.assertEqual(set(z.namelist()), {"summary.md", "manifest.json"})
            self.assertIn(b"HTTP_404", z.read("summary.md"))
        self.assertNotEqual(self.decrypt(data, 1).returncode, 0)
