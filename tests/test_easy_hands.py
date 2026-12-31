"""Easy on what is highlighted: more looks in Sheets, Docs and Slides, plans of the Planner, functions of one's own, and
a formula from words."""
import datetime
import io
import json
from unittest import mock

import openpyxl

from apps.ai.models import AiSettings
from apps.beside import mind, words
from apps.beside.hands import Cant, open_file
from apps.beside.models import Turn
from apps.office import functions as FN
from apps.office.models import Bucket, Plan, SheetFunction, Task, TaskComment
from apps.office.xl import to_xlsx
from tests.test_beside import Model
from tests.test_files import Base

BOOK = {"v": 1, "sheets": [{"id": "s1", "name": "Sales", "cells": {
    "A1": {"v": "Item"}, "B1": {"v": "Price"}, "C1": {"v": "Cost"}, "D1": {"v": "Left"},
    "A2": {"v": "Rice"}, "B2": {"v": 100}, "C2": {"v": 60}, "D2": {"f": "=PROFIT(B2,C2)"},
    "A3": {"v": "Oil"}, "B3": {"v": 90}, "C3": {"v": 95}, "D3": {"f": "=PROFIT(B3,C3)"},
    "D4": {"f": "=SUM(D2:D3)"}}, "colw": {"B": 90}, "validation": {"C2:C3": {"list": ["1"]}}, "charts": [], "cf": [], "merges": []}],
    "fns": {"PROFIT": {"name": "PROFIT", "args": [{"n": "price"}, {"n": "cost"}], "f": "=price-cost", "h": "What is left"}}}


class FunctionTests(Base):
    def test_a_call_is_written_out(self):
        f = FN.clean_all({"a": {"name": "tax", "args": ["amount", {"n": "rate", "d": "15%"}], "f": "ROUND(amount*rate,2)"}, "b": {"name": "WITH_TAX", "args": ["x"], "f": "=x+TAX(x)"}, "c": {"name": "SUM", "f": "=1"}, "d": 7})
        self.assertEqual(sorted(f), ["TAX", "WITH_TAX"])
        self.assertEqual(FN.expand("=TAX(B2)", f), "=(ROUND(B2*15%,2))")
        self.assertEqual(FN.expand('=IF(A1="TAX(1)",tax(B2+1, 0.1),SUM(B2:B9))', f), '=IF(A1="TAX(1)",(ROUND((B2+1)*0.1,2)),SUM(B2:B9))')
        self.assertEqual(FN.expand("=WITH_TAX('My sheet'!B2)", f), "=('My sheet'!B2+(ROUND('My sheet'!B2*15%,2)))")
        self.assertEqual(FN.expand("=SUM(B2:B9)", f), "=SUM(B2:B9)")
        loop = {"AA_": {"name": "AA_", "args": [], "f": "=BB_()"}, "BB_": {"name": "BB_", "args": [], "f": "=AA_()"}}
        self.assertIn("#REF!", FN.expand("=AA_()", loop))

    def test_what_cannot_be_a_function(self):
        for d in ({"name": "SUM", "f": "=1"}, {"name": "AB12", "f": "=1"}, {"name": "X Y Z", "args": ["a"], "f": "=a+"}, {"name": "GOOD", "f": "=B2*2"}, {"name": "GOOD", "args": ["a"], "f": "=a*b"}, {"name": "GOOD", "args": ["a", "A"], "f": "=a"},
                  {"name": "GOOD", "args": ["a"], "f": "=GOOD(a)"}, {"name": "GOOD", "args": ["a"], "f": '=WEBSERVICE(a)'}, {"name": "GOOD", "args": ["a1"], "f": "=a1"}, "x"):
            with self.assertRaises(FN.Bad, msg=str(d)):
                FN.clean(d)

    def test_the_shelf(self):
        c, e = self.client, self.other_client()
        c.force_login(self.awa)
        post = lambda cl, d: cl.post("/files/office/api/functions/", json.dumps(d), content_type="application/json")      # noqa: E731
        r = post(c, {"name": "profit", "args": ["price", "cost"], "f": "price-cost", "h": "What is left"})
        self.assertEqual((r.status_code, r.json()["fn"]["name"]), (200, "PROFIT"))
        self.assertEqual(post(c, {"name": "profit", "args": ["p"], "f": "p*2"}).status_code, 200)              # the same one, changed
        self.assertEqual(SheetFunction.objects.count(), 1)
        self.assertEqual(post(c, {"name": "BAD", "args": [], "f": "=B2"}).status_code, 400)
        e.force_login(self.lamin)
        self.assertEqual(e.get("/files/office/api/functions/").json()["functions"], [])
        post(c, {"name": "PROFIT", "args": ["p"], "f": "p*3", "shared": True})
        got = e.get("/files/office/api/functions/").json()["functions"]
        self.assertEqual([(x["name"], x["mine"], x["f"]) for x in got], [("PROFIT", False, "=p*3")])
        self.assertEqual(e.post(f"/files/office/api/functions/{got[0]['id']}/delete/").status_code, 404)
        self.assertEqual(c.post(f"/files/office/api/functions/{got[0]['id']}/delete/").json()["functions"], [])

    def other_client(self):
        from django.test import Client
        return Client()

    def test_excel_gets_ordinary_formulas_and_the_colours(self):
        b = json.loads(json.dumps(BOOK))
        b["sheets"][0]["cells"]["B2"]["s"] = {"st": 1, "fs": 16, "bd": 1}
        b["sheets"][0]["cf"] = [{"range": "D2:D3", "type": "lt", "value": "0", "style": {"bg": "#fee2e2", "c": "#991b1b"}}, {"range": "B2:B3", "type": "bar", "style": {"bg": "#257de0"}}, {"range": "B2:B3", "type": "scale"}, {"range": "A2:A3", "type": "dup", "style": {"bg": "#fee2e2"}}]
        ws = openpyxl.load_workbook(io.BytesIO(to_xlsx(b)))["Sales"]
        self.assertEqual(ws["D2"].value, "=(B2-C2)")
        self.assertEqual((ws["B2"].font.strike, ws["B2"].font.size, ws["B2"].border.left.style), (True, 12, "thin"))
        self.assertEqual(sum(len(x.rules) for x in ws.conditional_formatting), 4)


class SheetHandTests(Base):
    def do(self, *ops, name="a.ehsheet", data=None):
        h = open_file(name, "sheet", json.dumps(data or BOOK).encode())
        res = [h.run(o) for o in ops]
        return json.loads(h.save()), res

    def test_own_functions_are_worked_out(self):
        b, res = self.do({"op": "set", "at": "Sales!B2", "to": 200}, {"op": "function", "name": "MARGIN", "args": ["p", "c"], "formula": "=PROFIT(p,c)/p"}, {"op": "fill", "at": "Sales!E2:E3", "formula": "=MARGIN(B2,C2)"})
        c = b["sheets"][0]["cells"]
        self.assertEqual((c["D2"]["r"], c["D4"]["r"], c["E2"]["r"]), (140, 135, .7))
        self.assertEqual(sorted(b["fns"]), ["MARGIN", "PROFIT"])
        with self.assertRaises(Cant):
            self.do({"op": "function", "name": "SUM", "args": [], "formula": "=1"})

    def test_looks_rules_lists_notes(self):
        b, res = self.do({"op": "format", "at": "Sales!A1:D1", "bold": True, "underline": True, "border": True, "size": 15, "fill": "green"}, {"op": "highlight", "at": "Sales!D2:D3", "rule": "lt", "value": 0, "fill": "light red", "color": "red"},
                         {"op": "merge", "at": "Sales!A6:C6"}, {"op": "width", "at": "Sales!A:B", "to": "fit"}, {"op": "freeze", "sheet": "Sales", "rows": 1}, {"op": "filter", "at": "Sales!A1:D3"}, {"op": "list", "at": "Sales!E2:E3", "items": ["Paid", "Open"]},
                         {"op": "note", "at": "Sales!B2", "text": "Checked"})
        s = b["sheets"][0]
        self.assertEqual(s["cells"]["A1"]["s"], {"b": 1, "bg": "#16a34a", "u": 1, "bd": 1, "fs": 15})
        self.assertEqual(s["cf"], [{"range": "D2:D3", "type": "lt", "value": 0, "value2": "", "style": {"bg": "#fee2e2", "c": "#dc2626"}}])
        self.assertEqual((s["merges"], s["freeze"], s["filter"]["range"], s["validation"]["E2:E3"], s["cells"]["B2"]["n"]), (["A6:C6"], {"r": 1, "c": 0}, "A1:D3", {"list": ["Paid", "Open"]}, "Checked"))
        self.assertIn("underline", res[0]["rows"][0]["after"])
        b, _r = self.do({"op": "highlight", "at": "Sales!D3", "rule": "none"}, {"op": "format", "at": "Sales!A1:D1", "clear": True}, data=b)
        self.assertEqual((b["sheets"][0]["cf"], b["sheets"][0]["cells"]["A1"]), ([], {"v": "Item"}))
        for bad in ({"op": "merge", "at": "Sales!A1:B1"}, {"op": "highlight", "at": "Sales!A1", "rule": "gt"}, {"op": "highlight", "at": "Sales!A1", "rule": "glitter"}, {"op": "unmerge", "at": "Sales!A1:B2"}, {"op": "list", "at": "Sales!A1"}):
            with self.assertRaises(Cant, msg=str(bad)):
                self.do(bad)

    def test_columns_move_and_everything_follows(self):
        b, _r = self.do({"op": "insert_cols", "sheet": "Sales", "at": "C", "count": 2}, {"op": "set", "at": "Sales!B2", "to": 160})
        s = b["sheets"][0]
        self.assertEqual((s["cells"]["F2"]["f"], s["cells"]["F2"]["r"], s["cells"]["F4"]["f"], s["cells"]["F4"]["r"]), ("=PROFIT(B2,E2)", 100, "=SUM(F2:F3)", 95))
        self.assertEqual((list(s["validation"]), s["colw"]), (["E2:E3"], {"B": 90}))
        with self.assertRaises(Cant):
            self.do({"op": "delete_cols", "sheet": "Sales", "cols": ["C"]})                    # D needs it
        b, _r = self.do({"op": "delete_cols", "sheet": "Sales", "cols": ["A"]})
        self.assertEqual((b["sheets"][0]["cells"]["C2"]["f"], b["sheets"][0]["cells"]["C2"]["r"], b["sheets"][0]["cells"]["A1"]["v"]), ("=PROFIT(A2,B2)", 40, "Price"))


class PaperHandTests(Base):
    def test_only_some_words(self):
        h = open_file("a.ehdoc", "document", json.dumps({"html": "<p>Pay <strong>500 da</strong>lasi today, 500 dalasi tomorrow.</p><p>One</p><p>Two</p><p>Three</p>"}).encode())
        h.run({"op": "style", "at": "P1", "words": "500 dalasi", "color": "#dc2626", "bold": True})
        h.run({"op": "style", "at": "P2", "highlight": "yellow", "font": "Georgia"})
        h.run({"op": "list", "at": "P3-P4", "kind": "numbers"})
        t = json.loads(h.save())["html"]
        from lxml import html as lh
        d = lh.fragment_fromstring(t, create_parent="div")
        self.assertEqual("".join(d[0].itertext()), "Pay 500 dalasi today, 500 dalasi tomorrow.")
        red = "".join(e.text or "" for e in d[0].iter("span") if "#dc2626" in (e.get("style") or ""))
        self.assertEqual(red, "500 dalasi500 dalasi")
        self.assertIn("background-color", t)
        self.assertEqual([(e.tag, len(e)) for e in d][1:], [("p", 1), ("ol", 2)])
        with self.assertRaises(Cant):
            h.run({"op": "style", "at": "P1", "words": "euro", "bold": True})
        h = open_file("a.ehdoc", "document", json.dumps({"html": "<ul><li>a</li><li>b</li><li>c</li></ul>"}).encode())
        h.run({"op": "list", "at": "P2", "kind": "none"})
        self.assertEqual(json.loads(h.save())["html"], "<ul><li>a</li></ul><p>b</p><ul><li>c</li></ul>")

    def test_slides(self):
        doc = {"slides": [{"id": "s1", "els": [{"id": "t1", "type": "text", "x": 60, "y": 40, "w": 800, "h": 80, "html": "<p>Hello</p>", "style": {"role": "title"}}, {"id": "b1", "type": "shape", "shape": "rect", "x": 1, "y": 200, "w": 9, "h": 9, "fill": ""}]}]}
        h = open_file("a.ehslides", "slides", json.dumps(doc).encode())
        for o in ({"op": "background", "at": "all", "color": "#0b7a4b"}, {"op": "style", "at": "S1.1", "color": "white", "align": "center", "underline": True}, {"op": "place", "at": "S1#t1", "y": 90}, {"op": "paint", "at": "S1#b1", "fill": "yellow", "line": "red"},
                  {"op": "shape", "at": "S1", "kind": "circle", "x": 10, "y": 10, "w": 90, "h": 90, "text": "New"}, {"op": "grid", "at": "S1", "rows": [["a", "b"], ["c"]]}, {"op": "chart", "at": "S1", "type": "pie", "cats": ["x", "y"], "series": [{"name": "n", "values": [1, 2]}]}):
            h.run(o)
        s = json.loads(h.save())["slides"][0]
        t, b, sh, g, c = s["els"]
        self.assertEqual((s["bg"], t["y"], t["style"]["align"], b["fill"], b["stroke"], sh["shape"], g["rows"], c["chart"]["type"]), ("#0b7a4b", 90, "center", "#fde047", "#dc2626", "ellipse", [["a", "b"], ["c", ""]], "pie"))
        self.assertIn("<u>", t["html"])
        h.run({"op": "remove", "at": "S1#b1"})
        with self.assertRaises(Cant):
            h.run({"op": "remove", "at": "S1#b1"})


class PlanTests(Base):
    def setUp(self):
        super().setUp()
        s = AiSettings.get()
        s.enabled, s.provider, s.model, s.allow_cloud_docs = True, "openai", "made-up", True
        s.set_key("made-up-key")
        s.save()
        self.plan = Plan.objects.create(name="Tower", owner=self.awa)
        self.todo, self.done = Bucket.objects.create(plan=self.plan, name="To do", position=0), Bucket.objects.create(plan=self.plan, name="Done", position=1, done=True)
        self.a = Task.objects.create(plan=self.plan, bucket=self.todo, title="Order cables", position=0, due=datetime.date(2027, 1, 4))
        self.b = Task.objects.create(plan=self.plan, bucket=self.todo, title="Paint the mast", position=1)
        TaskComment.objects.create(task=self.b, user=self.awa, text="In green")
        self.url = f"/files/easy/plan-{self.plan.pk}/"
        self.client.force_login(self.awa)

    def ask(self, text, *answers):
        m = Model(*answers)
        with mock.patch("apps.beside.tasks.think.delay") as go, mock.patch("apps.ai.llm.chat", m):
            r = self.client.post(self.url + "ask/", json.dumps({"ask": text, "at": "T1"}), content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            mind.run(go.call_args[0][0])
        return m, self.client.get(f"{self.url}turn/{r.json()['turn']['id']}/").json()["turn"]

    def turn(self, t, **d):
        return self.client.post(f"{self.url}turn/{t['id']}/", json.dumps(d), content_type="application/json")

    OPS = [{"op": "bucket", "name": "Waiting", "after": "B1"}, {"op": "change", "at": ["T1"], "days": 7, "priority": "urgent", "bucket": "Waiting", "add_steps": ["Ask three shops"]}, {"op": "delete", "at": ["T2"]}, {"op": "task", "title": "Test the link", "due": "2027-01-20", "people": ["awa"]}, {"op": "change", "at": "T1", "people": ["Nobody Known"]}]

    def test_the_plan_changes_after_yes_and_comes_back(self):
        d = self.client.get(self.url).json()
        self.assertEqual((d["look"]["kind"], d["may"], d["file"]["kind"]), ("plan", True, "plan"))
        ops = "I move it.\n```change\n" + json.dumps(self.OPS) + "\n```"
        m, t = self.ask("Move this a week and tidy up", ops, ops)
        self.assertIn("T1 | Order cables", json.dumps(m.seen[0][1], ensure_ascii=False))
        self.assertEqual([c["ok"] for c in t["changes"]], [True, True, True, True, False])
        self.assertEqual(self.plan.tasks.count(), 2)                              # nothing before yes
        r = self.turn(t, a="apply")
        self.assertEqual(r.status_code, 200, r.content)
        self.a.refresh_from_db()
        self.assertEqual((self.a.due, self.a.priority, self.a.bucket.name, self.a.checklist), (datetime.date(2027, 1, 11), 3, "Waiting", [{"t": "Ask three shops", "done": False}]))
        self.assertEqual(sorted(self.plan.tasks.values_list("title", flat=True)), ["Order cables", "Test the link"])
        r = self.turn(t, a="undo")
        self.assertEqual(r.status_code, 200, r.content)
        self.a.refresh_from_db()
        self.assertEqual((self.a.due, self.a.priority, self.a.bucket.name), (datetime.date(2027, 1, 4), 1, "To do"))
        b = Task.objects.get(pk=self.b.pk)
        self.assertEqual((b.title, b.comments.get().text, self.plan.buckets.count(), self.plan.tasks.count()), ("Paint the mast", "In green", 2, 2))
        self.assertEqual(self.turn(t, a="apply").status_code, 200)                # do it after all

    def test_not_after_somebody_worked_on_it(self):
        ops = "Yes.\n```change\n" + json.dumps([{"op": "change", "at": "T1", "title": "Order fibre"}]) + "\n```"
        _m, t = self.ask("Rename", ops)
        Task.objects.filter(pk=self.a.pk).update(title="Order copper")
        self.assertEqual(self.turn(t, a="apply").status_code, 400)
        _m, t = self.ask("Rename", ops)
        self.assertEqual(self.turn(t, a="apply").status_code, 200)
        Task.objects.filter(pk=self.b.pk).update(title="Paint it blue")
        self.assertEqual(self.turn(t, a="undo").status_code, 400)

    def test_only_people_of_the_plan(self):
        self.client.force_login(self.lamin)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get("/files/easy/plan-nonsense/").status_code, 404)
        self.assertEqual(Turn.objects.count(), 0)


class PageTests(Base):
    def test_the_pages_bring_the_box_but_not_for_guests(self):
        from apps.files import access
        from apps.office.store import create
        self.client.force_login(self.awa)
        f = create(self.awa, access.personal_root(self.awa), "a.ehsheet", json.dumps(BOOK).encode(), "")
        r = self.client.get(f"/files/office/sheet/{f.pk}/")
        for x in ("beside/quick.js", "beside/quick-tools.js", "office/builder.js", 'data-a="build"'):
            self.assertContains(r, x)
        r = self.client.post(f"/files/office/api/{f.pk}/", json.dumps({"content": {**BOOK, "fns": {**BOOK["fns"], "EVIL": {"name": "EVIL", "args": [], "f": '=WEBSERVICE("http://x.gm")'}}}}), content_type="application/json")
        self.assertEqual(list(self.client.get(f"/files/office/api/{f.pk}/").json()["content"]["fns"]), ["PROFIT"])
        p = Plan.objects.create(name="Tower", owner=self.awa)
        self.assertContains(self.client.get(f"/files/planner/{p.pk}/"), "beside/quick.js")


class WordsTests(Base):
    def setUp(self):
        super().setUp()
        s = AiSettings.get()
        s.enabled, s.provider, s.model, s.allow_cloud_docs = True, "openai", "made-up", True
        s.set_key("made-up-key")
        s.save()
        self.client.force_login(self.awa)

    def go(self, *answers, **d):
        with mock.patch("apps.beside.tasks.formula.delay") as f, mock.patch("apps.ai.llm.chat", Model(*answers)) as m:
            r = self.client.post("/files/easy/formula/", json.dumps({"ask": "price less cost", "columns": [{"name": "Price", "cell": "B2", "range": "B2:B9", "kind": "number"}], **d}), content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            if f.call_args:                                           # the box's own model works in the queue
                words.work(f.call_args[0][0])
        self.queued, self.first = f.called, r.json()
        return self.client.get(f"/files/easy/formula/{r.json()['job']}/").json(), m, r.json()["job"]

    def test_a_sentence_becomes_a_formula(self):
        d, m, job = self.go('{"formula": "=B2-(C2", "say": "x"}', '```json\n{"formula": "=B2-C2", "say": "The price less the cost."}\n```')
        self.assertEqual((d["status"], d["formula"], d["say"]), ("done", "=B2-C2", "The price less the cost."))
        self.assertEqual(len(m.seen), 2)
        self.client.force_login(self.lamin)
        self.assertEqual(self.client.get(f"/files/easy/formula/{job}/").status_code, 400)

    def test_an_outside_model_answers_at_once_and_is_remembered(self):
        d, m, _j = self.go('{"formula": "=B2-C2", "rows": "each", "to": "h", "head": "Left", "fmt": "money", "say": "x"}', place=1, free="H", marked="B, C")
        self.assertEqual((self.queued, self.first["status"], d["to"], d["rows"], d["fmt"]), (False, "done", "H", "each", "money"))
        self.assertIn("first free column is H", str(m.seen))
        self.assertLess(len(str(m.seen)), 6000)                         # a short question
        d, m, _j = self.go("never asked", place=1, free="H", marked="B, C", ask="Price less cost!")
        self.assertEqual((m.seen, d["formula"], d["known"]), ([], "=B2-C2", True))
        self.client.force_login(self.lamin)                              # what one asked is not told to another
        _d, m, _j = self.go('{"formula": "=B2"}', place=1, free="H", marked="B, C")
        self.assertEqual(len(m.seen), 1)

    def test_no_work_for_a_formula(self):
        d, m, _j = self.go('{"formula": ""}', place=1, ask="make the total nicer")
        self.assertEqual((d["status"], len(m.seen)), ("other", 1))

    def test_the_boxs_own_model_works_in_the_queue(self):
        with mock.patch("apps.beside.mind.engines", lambda: ([{"id": "box", "name": "small"}], "")), mock.patch("apps.ai.local.stream", lambda *a, **k: ('{"formula": "=B2*2"}', 5)):
            d, _m, _j = self.go()
            self.assertEqual((self.queued, self.first["status"], d["status"]), (True, "run", "done"))
            with mock.patch("apps.beside.tasks.warm.delay") as w:
                for _ in range(2):
                    self.client.post("/files/easy/formula/", '{"warm": 1}', content_type="application/json")
            self.assertEqual(w.call_count, 1)

    def test_a_model_that_used_the_room_for_its_thoughts(self):
        class Slow:
            n = []
            def __call__(self, cfg, *a, **k):
                self.n.append(cfg["max_tokens"])
                return {"text": "" if len(self.n) == 1 else '{"formula": "=B2"}', "stop": "length" if len(self.n) == 1 else "stop", "usage": {}}
        s = Slow()
        with mock.patch("apps.ai.llm.chat", s):
            r = self.client.post("/files/easy/formula/", json.dumps({"ask": "x y", "columns": []}), content_type="application/json")
        self.assertEqual((r.json()["status"], s.n), ("done", [600, 4000]))

    def test_what_reaches_outside_is_refused(self):
        d, _m, _j = self.go('{"formula": "=WEBSERVICE(B2)"}', "I cannot.")
        self.assertEqual((d["status"], "formula" in d), ("fail", False))
        self.assertEqual(self.client.post("/files/easy/formula/", "{}", content_type="application/json").status_code, 400)
