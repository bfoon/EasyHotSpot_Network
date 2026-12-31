"""EasyOffice: documents, spreadsheets and presentations in Files; the PDF tools; Planner; Forms; presenting live."""
import base64
import io
import json
import shutil
import unittest
import zipfile

from django.core.cache import cache
from django.test import Client
from pypdf import PdfReader

from apps.files.models import File, Folder
from apps.office import store, templates_lib
from apps.office.models import Form, FormResponse, Plan
from tests.test_files import Base, png
from tests.test_files_preview import docx, pptx, xlsx

J = "application/json"


def pdf(pages=3, word="Page"):
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b)
    for i in range(pages):
        c.setFont("Helvetica", 24)
        c.drawString(72, 700, f"{word} {i + 1}")
        c.drawString(72, 600, "SECRET-NUMBER-4711" if i == 0 else "nothing to hide")
        c.showPage()
    c.save()
    return b.getvalue()


def text_of(data):
    return [(p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages]


class OfficeBase(Base):
    def setUp(self):
        super().setUp()
        cache.clear()

    def call(self, u, url, data=None, status=200, method="post"):
        c = self.as_(u)
        r = c.post(url, json.dumps(data or {}), content_type=J) if method == "post" else c.get(url, HTTP_ACCEPT=J)
        self.assertEqual(r.status_code, status, r.content[:500])
        return r.json() if r["Content-Type"].startswith("application/json") else r

    def new(self, u, kind, template="blank", **kw):
        return self.call(u, "/files/office/api/new/", {"kind": kind, "template": template, **kw})

    def put(self, u, name, data):
        return self.upload(u, self.root(u), name, data)

    def file_bytes(self, fid):
        from apps.files import storage
        return storage.read_bytes(File.objects.get(pk=fid).blob)


# ─────────────────────────── Docs, Sheets, Slides ───────────────────────────
class EditorTests(OfficeBase):
    def test_every_template_opens_and_exports_in_every_format(self):
        import openpyxl
        from apps.office.views import EXPORTS
        for kind, items in templates_lib.GALLERY.items():
            for key, _name, _icon in items:
                d = self.new(self.awa, kind, key)
                f = File.objects.get(pk=d["file"]["id"])
                self.assertTrue(f.name.endswith(store.KINDS[kind]), f.name)
                self.assertEqual(self.as_(self.awa).get(d["url"]).status_code, 200)
                for fmt in EXPORTS[kind]:
                    r = self.as_(self.awa).get(f"/files/office/api/{f.pk}/export/{fmt}/")
                    self.assertEqual(r.status_code, 200, (kind, key, fmt))
                    data = r.content
                    if fmt == "pdf":
                        self.assertTrue(data.startswith(b"%PDF") and len(PdfReader(io.BytesIO(data)).pages) >= 1)
                    elif fmt in ("docx", "pptx"):
                        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
                        self.assertIn("word/document.xml" if fmt == "docx" else "ppt/presentation.xml", names)
                    elif fmt == "xlsx":
                        openpyxl.load_workbook(io.BytesIO(data))
        # formulas reach Excel as formulas
        d = self.new(self.awa, "sheet", "budget")
        wb = openpyxl.load_workbook(io.BytesIO(self.as_(self.awa).get(f"/files/office/api/{d['file']['id']}/export/xlsx/").content))
        self.assertEqual(wb.active["D2"].value, "=B2-C2")

    def test_saving_keeps_one_version_per_sitting_and_refuses_a_stale_copy(self):
        d = self.new(self.awa, "doc")
        fid, url = d["file"]["id"], f"/files/office/api/{d['file']['id']}/"
        rev = self.call(self.awa, url, method="get")["file"]["rev"]
        r1 = self.call(self.awa, url, {"content": {"html": "<p>one</p>"}, "rev": rev})
        r2 = self.call(self.awa, url, {"content": {"html": "<p>two</p>"}, "rev": r1["rev"]})
        self.assertEqual(r1["rev"], r2["rev"])                       # the same sitting: one version, not two
        self.assertEqual(store.load(File.objects.get(pk=fid))["html"], "<p>two</p>")
        r = self.call(self.awa, url, {"content": {"html": "<p>old</p>"}, "rev": rev - 1 if rev > 1 else 999}, status=409)
        self.assertTrue(r["conflict"])
        # renaming keeps the kind of file
        r = self.call(self.awa, url, {"content": {"html": "<p>x</p>"}, "rev": r2["rev"], "name": "Letter to NAWEC"})
        self.assertEqual(r["file"]["name"], "Letter to NAWEC.ehdoc")

    def test_other_people_cannot_open_or_change_it(self):
        d = self.new(self.awa, "sheet")
        url = f"/files/office/api/{d['file']['id']}/"
        self.call(self.lamin, url, status=400, method="get")
        self.call(self.lamin, url, {"content": {"sheets": []}}, status=400)
        self.assertEqual(self.as_(self.lamin).get(d["url"]).status_code, 404)

    def test_what_is_saved_is_made_safe(self):
        d = self.new(self.awa, "doc")
        url = f"/files/office/api/{d['file']['id']}/"
        evil = ('<p onclick="x()">Hi<script>alert(1)</script></p><img src="x" onerror="alert(1)"><a href="javascript:alert(1)">l</a>'
                '<iframe src="https://evil"></iframe><p style="color:red;background:url(https://evil)">c</p>')
        self.call(self.awa, url, {"content": {"html": evil}})
        html = store.load(File.objects.get(pk=d["file"]["id"]))["html"]
        for bad in ("script", "onclick", "onerror", "javascript:", "iframe", "url("):
            self.assertNotIn(bad, html)
        self.assertIn("Hi", html)
        s = self.new(self.awa, "slides")
        url = f"/files/office/api/{s['file']['id']}/"
        self.call(self.awa, url, {"content": {"slides": [{"id": "s1", "bg": "red;x", "els": [
            {"id": "a", "type": "text", "html": "<p>ok<script>bad()</script></p>", "x": "1e3", "y": 0, "w": 9, "h": 9,
             "style": {"color": "red;x:y", "align": "evil"}},
            {"id": "b", "type": "image", "src": "https://evil.example/x.png", "x": 0, "y": 0, "w": 9, "h": 9},
            {"id": "c", "type": "iframe"}]}]}})
        deck = store.load(File.objects.get(pk=s["file"]["id"]))
        els = deck["slides"][0]["els"]
        self.assertEqual([e["id"] for e in els], ["a"])
        self.assertNotIn("script", els[0]["html"])
        self.assertEqual(deck["slides"][0]["bg"], "")
        self.assertNotIn("color", els[0]["style"])
        self.assertNotIn("align", els[0]["style"])

    def test_a_download_does_not_leave_a_copy_unless_asked(self):
        d = self.new(self.awa, "doc", "letter")
        fid, before = d["file"]["id"], File.objects.count()
        r = self.as_(self.awa).post(f"/files/office/api/{fid}/export/pdf/", json.dumps({"content": {"html": "<p>Now</p>"}}), content_type=J)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertIn("Now", "".join(text_of(r.content)))
        self.assertEqual(File.objects.count(), before)
        r = self.call(self.awa, f"/files/office/api/{fid}/export/docx/?save=1", {"content": {"html": "<p>Kept</p>"}})
        self.assertTrue(File.objects.get(pk=r["file"]["id"]).name.endswith(".docx"))

    def test_pictures_go_into_exports_only_for_people_who_may_see_them(self):
        pic = self.put(self.lamin, "lamin-private.png", png())
        src = f"/api/v1/files/files/{pic.pk}/content?inline=1"
        mine = self.new(self.lamin, "doc")
        theirs = self.new(self.awa, "doc")
        for u, d in ((self.lamin, mine), (self.awa, theirs)):
            self.call(u, f"/files/office/api/{d['file']['id']}/", {"content": {"html": f'<p>x</p><p><img src="{src}"></p>'}})
        media = lambda u, d: [n for n in zipfile.ZipFile(io.BytesIO(self.as_(u).get(f"/files/office/api/{d['file']['id']}/export/docx/").content)).namelist() if "media/" in n]
        self.assertTrue(media(self.lamin, mine))                    # her own picture: in her Word file
        self.assertEqual(media(self.awa, theirs), [])               # someone else's: not carried out

    def test_word_excel_and_powerpoint_files_open_for_editing(self):
        for name, data, kind, want in (("price.docx", docx(), "doc", "Price list"), ("sales.xlsx", xlsx(), "sheet", "Plan"),
                                       ("deck.pptx", pptx(), "slides", "Year one")):
            src = self.put(self.awa, name, data)
            d = self.call(self.awa, "/files/office/api/import/", {"file": str(src.pk)})
            f = File.objects.get(pk=d["file"]["id"])
            self.assertEqual(store.kind_of(f), kind)
            self.assertIn(want, json.dumps(store.load(f)))
            self.assertTrue(File.objects.filter(pk=src.pk, trashed_at=None).exists())   # the original stays
        self.assertNotIn("<script>", json.dumps(store.load(File.objects.get(name="price.ehdoc"))))

    def test_mail_merge_makes_a_page_for_every_row(self):
        d = self.new(self.awa, "doc")
        fid = d["file"]["id"]
        self.call(self.awa, f"/files/office/api/{fid}/", {"content": {"html": "<h1>Receipt</h1><p>Received from {{Name}}: GMD {{ amount }}</p>"}})
        csv = self.put(self.awa, "payers.csv", b"Name,Amount\nAwa Jallow,1250\nLamin <Ceesay>,800\n,\nFatou Bah,99\n")
        self.assertEqual(self.call(self.awa, f"/files/office/api/fields/?file={csv.pk}", method="get")["rows"], 4)
        r = self.call(self.awa, f"/files/office/api/{fid}/merge/", {"source": str(csv.pk)})
        self.assertEqual(r["count"], 3)
        pages = text_of(self.file_bytes(r["file"]["id"]))
        self.assertEqual(len(pages), 3)
        self.assertIn("Awa Jallow: GMD 1250", pages[0])
        self.assertIn("Lamin <Ceesay>", pages[1])

    def test_office_files_have_previews_in_files(self):
        for kind, key, want in (("doc", "minutes", "doc"), ("sheet", "budget", "table"), ("slides", "pitch", "slides")):
            d = self.new(self.awa, kind, key)
            cache.clear()
            r = self.get(self.awa, f"files/{d['file']['id']}/peek")
            self.assertEqual(r["type"], want)
        self.assertEqual(File.objects.get(pk=d["file"]["id"]).kind, "slides")

    def test_launcher_and_tools_open_for_file_server_people(self):
        for path in ("/files/office/", "/files/pdf/", "/files/planner/", "/files/forms/"):
            self.assertEqual(self.as_(self.awa).get(path).status_code, 200, path)
        r = Client().get("/files/office/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/login/"))
        from apps.core.menu import build_menu
        from apps.core.modules import enabled_keys
        items = [i["url"] for g in build_menu(enabled_keys(use_cache=False), "files") for i in g["items"]]
        for path in ("/files/office/", "/files/pdf/", "/files/planner/", "/files/forms/"):
            self.assertIn(path, items)


# ─────────────────────────── PDF tools ───────────────────────────
class PdfToolsTests(OfficeBase):
    def run_(self, op, status=200, **d):
        return self.call(self.awa, f"/files/pdf/api/{op}/", d, status=status)

    def test_organize_turn_remove_and_take_out_pages(self):
        src = self.put(self.awa, "report.pdf", pdf(3))
        r = self.run_("organize", file=str(src.pk), plan=[{"f": 0, "p": 2, "r": 90}, {"blank": True}, {"f": 0, "p": 0}])
        out = PdfReader(io.BytesIO(self.file_bytes(r["file"]["id"])))
        self.assertEqual(len(out.pages), 3)
        self.assertIn("Page 3", out.pages[0].extract_text())
        self.assertEqual(out.pages[0].rotation % 360, 90)
        self.assertEqual(out.pages[1].extract_text().strip(), "")
        self.assertTrue(r["file"]["name"].startswith("report ("))
        self.assertEqual(File.objects.get(pk=src.pk).version_no, 1)          # the original never changes

    def test_merge_pdfs_with_word_and_pictures(self):
        a = self.put(self.awa, "a.pdf", pdf(2))
        w = self.put(self.awa, "price.docx", docx())
        p = self.put(self.awa, "photo.png", png())
        r = self.run_("merge", files=[str(a.pk), str(w.pk), str(p.pk)])
        pages = text_of(self.file_bytes(r["file"]["id"]))
        self.assertGreaterEqual(len(pages), 4)
        self.assertIn("Price list", "".join(pages[2:]))

    def test_split_every_page_into_a_folder(self):
        src = self.put(self.awa, "three.pdf", pdf(3))
        r = self.run_("split", file=str(src.pk), mode="each")
        self.assertEqual(r["count"], 3)
        self.assertEqual(File.objects.filter(folder_id=r["folder"], trashed_at=None).count(), 3)
        r = self.run_("split", file=str(src.pk), mode="ranges", spec="1-2, 3")
        self.assertEqual(r["count"], 2)
        self.run_("split", status=400, file=str(src.pk), mode="ranges", spec="2-9")

    def test_password_on_and_off(self):
        src = self.put(self.awa, "pay.pdf", pdf(1))
        r = self.run_("protect", file=str(src.pk), password="kololi-2026")
        locked = File.objects.get(pk=r["file"]["id"])
        self.assertTrue(PdfReader(io.BytesIO(self.file_bytes(locked.pk))).is_encrypted)
        self.run_("unlock", status=400, file=str(locked.pk), password="wrong")
        r = self.run_("unlock", file=str(locked.pk), password="kololi-2026")
        self.assertFalse(PdfReader(io.BytesIO(self.file_bytes(r["file"]["id"]))).is_encrypted)

    def test_watermark_page_numbers_header_and_properties(self):
        src = self.put(self.awa, "doc.pdf", pdf(3))
        r = self.run_("watermark", file=str(src.pk), text="CONFIDENTIAL")
        self.assertIn("CONFIDENTIAL", text_of(self.file_bytes(r["file"]["id"]))[1])
        r = self.run_("numbers", file=str(src.pk), fmt="Page {n} of {total}", skip_first=True)
        t = text_of(self.file_bytes(r["file"]["id"]))
        self.assertNotIn("of 3", t[0])
        self.assertIn("Page 2 of 3", t[1])
        r = self.run_("headerfooter", file=str(src.pk), header="Kololi Office", footer="{n}/{total}")
        self.assertIn("Kololi Office", text_of(self.file_bytes(r["file"]["id"]))[2])
        r = self.run_("properties", file=str(src.pk), title="Price list 2027", author="Awa")
        self.assertEqual(PdfReader(io.BytesIO(self.file_bytes(r["file"]["id"]))).metadata.title, "Price list 2027")

    @unittest.skipUnless(shutil.which("pdftoppm"), "needs poppler-utils (installed on the box)")
    def test_blacked_out_text_is_gone_for_good(self):
        src = self.put(self.awa, "secret.pdf", pdf(2))
        r = self.run_("redact", file=str(src.pk), boxes=[{"p": 0, "x": 0, "y": 0, "w": 1, "h": 1}])
        t = text_of(self.file_bytes(r["file"]["id"]))
        self.assertNotIn("SECRET-NUMBER", "".join(t))
        self.assertIn("Page 2", t[1])                                  # pages without boxes keep their text
        r = self.run_("images", file=str(src.pk), fmt="jpg", dpi=72)
        self.assertEqual(r["count"], 2)

    def test_documents_and_pictures_become_pdfs(self):
        w = self.put(self.awa, "price.docx", docx())
        p = self.put(self.awa, "photo.png", png())
        d = self.new(self.awa, "sheet", "budget")
        r = self.run_("topdf", files=[str(w.pk), str(p.pk), d["file"]["id"]])
        self.assertEqual(r["count"], 3)
        names = sorted(x["name"] for x in r["files"])
        self.assertEqual(names, ["Monthly budget.pdf", "photo.pdf", "price.pdf"])
        src = self.put(self.awa, "t.pdf", pdf(2))
        r = self.run_("text", file=str(src.pk))
        self.assertIn("Page 2", self.file_bytes(r["file"]["id"]).decode())
        r = self.run_("compress", file=str(src.pk), level="screen")
        self.assertIn("before", r)

    def test_only_your_own_files(self):
        src = self.put(self.lamin, "lamin.pdf", pdf(1))
        self.run_("rotate", status=400, file=str(src.pk), plan=[{"f": 0, "p": 0, "r": 90}])
        self.run_("organize", status=400)
        self.call(self.awa, f"/files/pdf/api/info/?file={src.pk}", status=400, method="get")


# ─────────────────────────── Planner ───────────────────────────
class PlannerTests(OfficeBase):
    API = "/files/planner/api/"

    def plan(self, u=None, template="install"):
        d = self.call(u or self.awa, self.API, {"name": "Kololi installation", "template": template})
        return Plan.objects.get(pk=d["id"])

    def test_a_plan_from_a_template_with_buckets_and_tasks(self):
        p = self.plan()
        self.assertEqual(p.buckets.count(), 5)
        self.assertEqual(p.tasks.count(), 4)
        self.assertEqual(self.as_(self.awa).get(f"/files/planner/{p.pk}/").status_code, 200)
        b = p.buckets.first()
        t = self.call(self.awa, f"{self.API}{p.pk}/tasks/", {"title": "Climb the mast", "bucket": str(b.pk), "due": "2027-01-05",
                                                                  "priority": 3, "labels": ["red", "nope"], "assignees": [self.awa.pk]})["task"]
        self.assertEqual((t["labels"], t["priority"], t["assignees"], t["due"]), (["red"], 3, [self.awa.pk], "2027-01-05"))
        self.assertContains(self.as_(self.awa).get("/files/planner/"), "Climb the mast")          # in My tasks

    def test_done_bucket_finishes_tasks_and_repeating_ones_come_back(self):
        p = self.plan(template="simple")
        todo, done = p.buckets.get(name="To do"), p.buckets.get(name="Done")
        t = self.call(self.awa, f"{self.API}{p.pk}/tasks/", {"title": "Check backups", "bucket": str(todo.pk), "due": "2027-01-31",
                                                                  "repeat": "monthly", "checklist": [{"t": "disk", "done": True}]})["task"]
        r = self.call(self.awa, f"{self.API}task/{t['id']}/", {"bucket": str(done.pk)})
        self.assertTrue(r["task"]["done"])
        self.assertEqual(r["repeat"]["due"], "2027-02-28")                    # the end of the next month
        self.assertFalse(r["repeat"]["checklist"][0]["done"])
        r = self.call(self.awa, f"{self.API}task/{t['id']}/", {"done": False})
        self.assertEqual(r["task"]["bucket"], str(todo.pk))
        self.call(self.awa, f"{self.API}task/{t['id']}/comment/", {"text": "Disk 2 is 80% full"})
        self.assertEqual(self.call(self.awa, f"{self.API}task/{t['id']}/", method="get")["comments"][0]["text"], "Disk 2 is 80% full")

    def test_only_its_people_see_a_plan(self):
        p = self.plan()
        self.call(self.lamin, f"{self.API}{p.pk}/", status=404, method="get")
        t = p.tasks.first()
        self.call(self.lamin, f"{self.API}task/{t.pk}/", {"title": "mine now"}, status=404)
        self.call(self.awa, f"{self.API}{p.pk}/", {"members": [self.lamin.pk]})
        self.assertEqual(self.call(self.lamin, f"{self.API}{p.pk}/", method="get")["plan"]["name"], "Kololi installation")
        self.call(self.lamin, f"{self.API}{p.pk}/delete/", status=403)        # members work in it; the owner removes it
        self.call(self.awa, f"{self.API}{p.pk}/delete/")
        self.assertFalse(Plan.objects.filter(pk=p.pk).exists())

    def test_a_plan_goes_out_as_csv_calendar_and_spreadsheet(self):
        p = self.plan()
        csv = self.as_(self.awa).get(f"{self.API}{p.pk}/export/csv/").content.decode("utf-8-sig")
        self.assertIn("Visit the site and measure the distances", csv)
        ics = self.as_(self.awa).get(f"{self.API}{p.pk}/export/ics/").content.decode()
        self.assertIn("BEGIN:VEVENT", ics)
        d = self.call(self.awa, f"{self.API}{p.pk}/export/sheet/", method="get")
        self.assertIn("/files/office/sheet/", d["url"])


# ─────────────────────────── Forms ───────────────────────────
class FormsTests(OfficeBase):
    def form(self, template, **settings):
        d = self.call(self.awa, "/files/forms/api/new/", {"template": template})
        f = Form.objects.get(pk=d["id"])
        if settings:
            f.settings = {**f.settings, **settings}
            f.save()
        return f

    def answer(self, f, answers, status=200, files=None, client=None, **extra):
        c = client or Client()
        data = {"answers": json.dumps(answers), "seconds": "12", **extra, **(files or {})}
        r = c.post(f"/f/form/{f.token}/", data)
        self.assertEqual(r.status_code, status, r.content[:400])
        return r.json()

    def test_anyone_answers_with_the_link(self):
        f = self.form("event")
        r = Client().get(f"/f/form/{f.token}/")
        self.assertContains(r, "Event registration")
        good = {"q1": "Awa Jallow", "q2": "+220 777 1234", "q4": "Sunday", "q5": 2, "q6": ["Lunch"], "q7": True}
        d = self.answer(f, good)
        self.assertEqual(d["number"], 1)
        f.refresh_from_db()
        self.assertEqual(f.responses_count, 1)
        self.assertEqual(FormResponse.objects.get(form=f).answers["q4"], "Sunday")
        self.assertEqual(Client().get("/f/form/nope-nope/").status_code, 404)

    def test_answers_are_checked_again_on_the_box(self):
        f = self.form("event")
        e = self.answer(f, {"q1": "", "q2": "not a phone", "q4": "Monday", "q5": 40, "q6": ["Caviar"]}, status=400)["errors"]
        self.assertEqual(set(e), {"q1", "q2", "q4", "q5", "q6", "q7"})
        # a question that is not shown is not asked for, and not kept
        f = self.form("feedback")
        self.answer(f, {"q1": 5, "q4": "hidden answer"})
        self.assertNotIn("q4", FormResponse.objects.filter(form=f).latest("created").answers)
        self.answer(f, {"q1": 2, "q4": "The Wi-Fi was slow"})
        self.assertEqual(FormResponse.objects.filter(form=f).latest("created").answers["q4"], "The Wi-Fi was slow")
        self.answer(f, {"q1": 9}, status=400)                                  # 1 to 5 stars
        self.assertEqual(self.answer(f, {"q1": 4}, website="http://spam")["ok"], True)
        self.assertEqual(FormResponse.objects.filter(form=f).count(), 2)        # the robot's answer was not kept

    def test_a_quiz_is_marked_and_its_answers_stay_secret(self):
        f = self.form("quiz")
        page = Client().get(f"/f/form/{f.token}/").content.decode()
        self.assertNotIn("A router\\u0022, \\u0022points", page)
        self.assertNotIn('"answer"', page)
        d = self.answer(f, {"q1": "A router", "q2": ["Chrome", "Firefox"], "q3": "No", "q4": 8, "q5": " banjul "})
        self.assertEqual((d["score"], d["max"]), (4.0, 6.0))
        self.assertFalse(d["marks"]["q2"]["ok"])
        self.assertTrue(d["marks"]["q5"]["ok"])

    def test_once_closed_and_full(self):
        f = self.form("blank", once=True)
        c = Client()
        self.answer(f, {"q1": "Awa"}, client=c)
        self.answer(f, {"q1": "Awa again"}, client=c, status=409)
        f.accepting = False
        f.save()
        self.assertContains(Client().get(f"/f/form/{f.token}/"), "not taking answers")
        self.answer(f, {"q1": "x"}, status=410)
        f = self.form("blank", limit=1)
        self.answer(f, {"q1": "one"})
        self.answer(f, {"q1": "two"}, status=410)
        f = self.form("blank", login=True)
        r = Client().get(f"/f/form/{f.token}/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/login/"))

    def test_photos_and_signatures_go_into_files(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = self.form("fault")
        base = {"q1": "Slow", "q5": "+220 777 1234", "q3": {"lat": 13.45, "lng": -16.58, "acc": 12}}
        e = self.answer(f, base, files={"file_q4": SimpleUploadedFile("notes.txt", b"hello", "text/plain")}, status=400)["errors"]
        self.assertIn("q4", e)                                                 # this question asks for pictures
        self.answer(f, base, files={"file_q4": SimpleUploadedFile("router.png", png(), "image/png")})
        got = FormResponse.objects.filter(form=f).latest("created").answers
        pic = File.objects.get(pk=got["q4"][0]["id"])
        self.assertEqual(pic.folder.parent.name, "Form uploads")
        self.assertEqual(pic.owner_id, self.awa.pk)                        # the form's owner keeps what people send
        o = self.form("order")
        sig = "data:image/png;base64," + base64.b64encode(png(size=(60, 30))).decode()
        self.answer(o, {"q1": "Shop", "q2": "+220 999 0000", "q6": sig})
        s = FormResponse.objects.filter(form=o).latest("created").answers["q6"]
        self.assertTrue(File.objects.get(pk=s["id"]).name.endswith("signature.png"))

    def test_answers_go_out_as_csv_excel_and_a_live_spreadsheet(self):
        import openpyxl
        f = self.form("blank", live_sheet=True)
        self.answer(f, {"q1": "Awa"})
        self.answer(f, {"q1": "Lamin"})
        api = f"/files/forms/api/{f.pk}/"
        csv = self.as_(self.awa).get(api + "export/csv/").content.decode("utf-8-sig")
        self.assertIn("Lamin", csv)
        wb = openpyxl.load_workbook(io.BytesIO(self.as_(self.awa).get(api + "export/xlsx/").content))
        self.assertEqual(wb.active["C3"].value, "Lamin")
        f.refresh_from_db()
        sheet = store.load(File.objects.get(pk=f.settings["sheet"]))
        self.assertEqual(sheet["sheets"][0]["cells"]["C3"]["v"], "Lamin")
        self.assertEqual(len(self.call(self.awa, api + "responses/", method="get")["responses"]), 2)
        self.assertTrue(self.as_(self.awa).get(api + "qr.png").content.startswith(b"\x89PNG"))
        self.assertTrue(self.as_(self.awa).get(api + "poster.pdf").content.startswith(b"%PDF"))

    def test_a_column_added_beside_the_answers_stays(self):
        f = self.form("blank", live_sheet=True)
        self.answer(f, {"q1": "Awa"})
        f.refresh_from_db()
        sf = File.objects.get(pk=f.settings["sheet"])
        book = store.load(sf)
        book["sheets"][0]["cells"].update({"D1": {"v": "Letters"}, "D2": {"f": "=LEN(C2)"}})
        store.save(sf, self.awa, book)
        self.answer(f, {"q1": "Lamin"})
        cells = store.load(File.objects.get(pk=sf.pk))["sheets"][0]["cells"]
        self.assertEqual([cells[k].get("f") or cells[k].get("v") for k in ("D1", "D2", "C3", "D3")], ["Letters", "=LEN(C2)", "Lamin", "=LEN(C3)"])

    def test_only_its_editors_see_a_form_and_its_answers(self):
        f = self.form("feedback")
        api = f"/files/forms/api/{f.pk}/"
        self.call(self.lamin, api, status=404, method="get")
        self.call(self.lamin, api + "responses/", status=404, method="get")
        self.assertEqual(self.as_(self.lamin).get(api + "export/csv/").status_code, 404)
        r = self.call(self.awa, api, {"questions": [{"id": "q1", "type": "short", "title": "<b>Name</b>", "image": "https://evil/x.png",
                                                     "logic": {"q": "q0", "op": "drop table"}}, {"type": "nope"}],
                                      "settings": {"redirect": "javascript:alert(1)", "color": "red", "cover": "https://evil/x.png"}})
        q = r["form"]["questions"]
        self.assertEqual(len(q), 1)
        self.assertNotIn("image", q[0])
        self.assertNotIn("logic", q[0])
        self.assertEqual({k: r["form"]["settings"].get(k) for k in ("redirect", "color", "cover")}, {"redirect": None, "color": None, "cover": None})

    def test_pictures_on_the_public_page_follow_the_owner(self):
        mine = self.put(self.awa, "cover.png", png())
        other = self.put(self.lamin, "lamin.png", png())
        f = self.form("blank", cover=f"/api/v1/files/files/{mine.pk}/content?inline=1")
        page = Client().get(f"/f/form/{f.token}/").content.decode()
        self.assertIn(f"/f/form/{f.token}/img/{mine.pk}/", page)
        self.assertEqual(Client().get(f"/f/form/{f.token}/img/{mine.pk}/").status_code, 200)
        self.assertEqual(Client().get(f"/f/form/{f.token}/img/{other.pk}/").status_code, 404)    # not used by the form
        f.settings = {**f.settings, "cover": f"/api/v1/files/files/{other.pk}/content?inline=1"}
        f.save()
        self.assertEqual(Client().get(f"/f/form/{f.token}/img/{other.pk}/").status_code, 404)    # used, but not hers


# ─────────────────────────── presenting live ───────────────────────────
class LiveTests(OfficeBase):
    def test_the_audience_follows_the_presenter(self):
        pic = self.put(self.awa, "slide.png", png())
        d = self.new(self.awa, "slides", "pitch")
        fid = d["file"]["id"]
        deck = store.load(File.objects.get(pk=fid))
        deck["slides"][0]["notes"] = "Say hello to the mayor"
        deck["slides"][1]["els"].append({"id": "p", "type": "image", "src": f"/api/v1/files/files/{pic.pk}/content?inline=1", "x": 0, "y": 0, "w": 9, "h": 9})
        self.call(self.awa, f"/files/office/api/{fid}/", {"content": deck})
        r = self.call(self.awa, f"/files/office/api/{fid}/live/", {"slide": 2})
        token = r["url"].rstrip("/").split("/")[-1]
        phone = Client()
        self.assertContains(phone.get(f"/f/live/{token}/"), "Fast Wi-Fi")
        self.assertEqual(phone.get(f"/f/live/{token}/state/").json()["slide"], 2)
        shown = json.dumps(phone.get(f"/f/live/{token}/deck/").json())
        self.assertNotIn("mayor", shown)                                     # speaker notes stay with the speaker
        self.assertIn(f"/f/live/{token}/img/{pic.pk}/", shown)
        self.assertEqual(phone.get(f"/f/live/{token}/img/{pic.pk}/").status_code, 200)
        other = self.put(self.lamin, "other.png", png())
        self.assertEqual(phone.get(f"/f/live/{token}/img/{other.pk}/").status_code, 404)
        self.call(self.lamin, f"/files/office/api/{fid}/live/", {"slide": 0}, status=400)
        self.call(self.awa, f"/files/office/api/{fid}/live/", {"on": False})
        self.assertEqual(phone.get(f"/f/live/{token}/state/").status_code, 404)


class FolderTests(OfficeBase):
    def test_results_land_next_to_the_original_or_in_your_own_files(self):
        root = Folder.objects.get(pk=self.root(self.awa))
        d = self.new(self.awa, "doc", folder=str(root.pk))
        self.assertEqual(str(File.objects.get(pk=d["file"]["id"]).folder_id), str(root.pk))
        d = self.new(self.lamin, "doc", folder=str(root.pk))                 # not her folder: her own files
        self.assertNotEqual(str(File.objects.get(pk=d["file"]["id"]).folder_id), str(root.pk))
