"""A formula from plain words without an AI (static/office/wish.js), and what people add beside a form's answers."""
import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

from apps.office.forms import _book, _own_columns


@skipUnless(shutil.which("node"), "node is not on this computer")
class Sentences(SimpleTestCase):
    def test_all_of_them(self):
        r = subprocess.run(["node", str(Path(__file__).with_name("wish_cases.js"))], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        d = json.loads(r.stdout)
        self.assertEqual(d["bad"], [])
        self.assertGreater(d["n"], 60)


class Peek(SimpleTestCase):
    def test_dates_look_like_dates_in_the_quick_view(self):
        import datetime
        import io
        import zipfile

        import openpyxl

        from apps.files.peek import _xlsx
        wb = openpyxl.Workbook()
        w = wb.active
        w.append([datetime.date(2026, 12, 1), 46357, 12.5, datetime.datetime(2026, 12, 1, 9, 30), datetime.time(8, 15), 0.1])
        w["C1"].number_format, w["F1"].number_format = '#,##0.00 "days"', "0%"
        out = io.BytesIO()
        wb.save(out)
        self.assertEqual(_xlsx(zipfile.ZipFile(out))["sheets"][0]["rows"][0], ["2026-12-01", "46357", "12.5", "2026-12-01 09:30", "08:15", "0.1"])


class Form:
    settings = {}


HEAD = ["No.", "Sent", "First day", "Last day"]


def rows(*n):
    return [[i, "2026-12-01 10:00", f"2026-12-{i:02d}", f"2026-12-{i + 2:02d}"] for i in n]


class BesideTheAnswers(SimpleTestCase):
    def step(self, old, head, rs, was):
        new = _book(Form, head, rs)["sheets"][0]
        _own_columns(old, new, head, was)
        return new

    def f(self, sheet, ref):
        return (sheet["cells"].get(ref) or {}).get("f")

    def start(self):
        s = _book(Form, HEAD, rows(1, 2))["sheets"][0]
        s["cells"].update({"E1": {"v": "Days"}, "E2": {"f": "=D2-C2+1", "r": 3}, "E3": {"f": "=D3-C3+1"}, "F2": {"v": "seen"}, "E5": {"f": "=SUM(E2:E3)", "s": {"b": 1}}})
        s["cells"]["C2"]["s"] = {"bg": "#fef08a"}
        return s

    def test_a_new_answer_keeps_them_and_the_formula_goes_on(self):
        for was in (4, None):
            n = self.step(self.start(), HEAD, rows(1, 2, 3, 4), was)
            self.assertEqual([self.f(n, f"E{r}") for r in (2, 3, 4, 5)], ["=D2-C2+1", "=D3-C3+1", "=D4-C4+1", "=D5-C5+1"])
            self.assertEqual((n["cells"]["E1"]["v"], n["cells"]["F2"]["v"], n["cells"]["C2"]["s"]["bg"], self.f(n, "E7")), ("Days", "seen", "#fef08a", "=SUM(E2:E5)"))
            self.assertEqual(n["cells"]["D5"]["v"], "2026-12-06")

    def test_an_answer_that_was_deleted_takes_its_notes_along(self):
        n = self.step(self.start(), HEAD, rows(2, 3), 4)
        self.assertEqual((self.f(n, "E2"), self.f(n, "E3"), "F2" in n["cells"]), ("=D2-C2+1", "=D3-C3+1", False))

    def test_a_new_question(self):
        n = self.step(self.start(), HEAD + ["Why"], [r + ["tired"] for r in rows(1, 2, 3)], 4)
        self.assertEqual((n["cells"]["E1"]["v"], n["cells"]["F1"]["v"], self.f(n, "F4"), n["cells"]["G2"]["v"], self.f(n, "F6")), ("Why", "Days", "=D4-C4+1", "seen", "=SUM(F2:F4)"))

    def test_a_formula_put_there_before_the_first_answer(self):
        s = _book(Form, HEAD, [])["sheets"][0]
        s["cells"].update({"H1": {"v": "Days away"}, "H2": {"f": '=IF(OR(C2="",D2=""),"",D2-C2+1)'}, "H3": {"f": '=IF(OR(C3="",D3=""),"",D3-C3+1)'}})
        n = self.step(s, HEAD, rows(1, 2, 3, 4), 4)
        self.assertEqual([self.f(n, f"H{r}") for r in (2, 3, 5)], [f'=IF(OR(C{r}="",D{r}=""),"",D{r}-C{r}+1)' for r in (2, 3, 5)])
