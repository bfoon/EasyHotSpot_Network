"""EHS Business Apps (apps/files/suite.py): the first page of the office apps, and what the desktop app needs to work without the box."""
import json
import re
from unittest import mock

from django.test import Client

from apps.files.models import File, Used
from apps.office import store, templates_lib
from apps.outside.models import OutsideKey, OutsideSettings
from tests.test_office import J, OfficeBase

APP = "Mozilla/5.0 (Windows NT 10.0) Chrome/130 EHS-Business/1.0.0"


class SuiteTests(OfficeBase):
    def doc(self, user, name="Letter"):
        from apps.files import access
        return store.new_office(user, access.personal_root(user), "doc", name, templates_lib.make("doc", "letter", user)[0])

    def boot(self, r, key="suiteBoot"):
        return json.loads(re.search(rf'<script id="{key}" type="application/json">(.*?)</script>', r.content.decode(), re.S)[1])

    def test_the_first_page_has_the_apps_and_what_was_opened(self):
        a, b, c = self.doc(self.awa, "First"), self.doc(self.awa, "Second"), self.as_(self.awa)
        c.get(f"/files/office/doc/{a.pk}/")
        c.get(f"/files/office/doc/{b.pk}/")
        c.get(f"/files/office/doc/{a.pk}/")
        d = self.boot(c.get("/files/apps/"))
        self.assertEqual([r["name"] for r in d["recent"][:2]], ["First", "Second"])
        self.assertEqual(Used.objects.filter(user=self.awa).count(), 2)
        self.assertLessEqual({"files", "docs", "sheets", "slides"}, {x["key"] for x in d["apps"]})
        self.assertNotIn("payslips", {x["key"] for x in d["apps"]})
        self.assertIn("Second", c.get("/files/apps/docs/").content.decode())

    def test_nobody_sees_the_files_of_another_one(self):
        f, c = self.doc(self.awa, "Secret plan"), self.as_(self.lamin)
        Used.objects.create(user=self.lamin, kind="file", ref=str(f.pk), at=f.updated)
        self.assertNotIn("Secret plan", c.get("/files/apps/").content.decode())
        self.assertNotIn(str(f.pk), c.get("/files/apps/tree/").content.decode())
        self.assertEqual(c.get(f"/files/apps/view/{f.pk}/").status_code, 404)

    def test_inside_the_app_the_pages_leave_out_the_menu_of_the_box(self):
        c = self.as_(self.awa)
        self.assertNotIn('class="suite"', c.get("/files/apps/").content.decode())
        self.assertIn('class="suite"', c.get("/files/apps/", HTTP_USER_AGENT=APP).content.decode())
        self.assertIn("Your office, on your own box", Client(HTTP_USER_AGENT=APP).get("/login/").content.decode())
        self.assertNotIn("Your office, on your own box", Client().get("/login/").content.decode())

    def test_the_tree_and_the_kit(self):
        f, c = self.doc(self.awa), self.as_(self.awa)
        t = c.get("/files/apps/tree/").json()
        self.assertEqual(t["user"], self.awa.username)
        row = next(x for x in t["files"] if x[0] == str(f.pk))
        self.assertEqual((row[2], row[3], row[5]), (f.name, f.version_no, f.blob.sha256))
        k = c.get("/files/apps/kit/").json()
        for p in k["pages"]:
            self.assertRegex(c.get(p).content.decode(), r'<script id="(suiteBoot|oxBoot)" type="application/json">')
        have = {p for p, _t in k["static"]}
        for p in ("/static/office/office.js", "/static/suite/home.js", "/static/studio/studio.js", "/static/vendor/pdfjs/pdf.min.js"):
            self.assertIn(p, have)
        self.assertIn("content", k["new"]["doc"]["blank"])
        self.assertFalse(File.objects.filter(name__startswith="Untitled").exists(), "an empty editor makes no file")

    def test_written_without_the_box_on_an_older_content(self):
        f = self.doc(self.awa)
        old, c = f.blob.sha256, self.as_(self.awa)
        send = lambda html, was: c.post(f"/files/office/api/{f.pk}/", json.dumps({"content": {"html": html}, "was": was}), content_type=J)      # noqa: E731
        r = send("<p>one</p>", old)
        self.assertEqual(r.status_code, 200)
        f.refresh_from_db()
        self.assertEqual(r.json()["file"]["sha"], f.blob.sha256)
        self.assertEqual(send("<p>two</p>", old).status_code, 409)
        self.assertIn("one", store.load(f)["html"])

    def test_each_program_has_a_key_of_its_own(self):
        c, s = self.as_(self.awa), OutsideSettings.get()
        self.assertEqual(Client().post("/api/v1/desktop/away").status_code, 401)
        s.open, s.who, s.url = True, "everyone", "https://box-ab12cd.apps.example"
        s.save()
        with mock.patch("apps.outside.door._tell"):
            keys = [c.post("/api/v1/desktop/away", {"name": "Laptop"}, HTTP_USER_AGENT=f"Mozilla/5.0 {a}/1.0").json()["key"] for a in ("EHS-Connect", "EHS-Business", "EHS-Code")]
        self.assertEqual(len(set(keys)), 3)
        self.assertEqual(OutsideKey.objects.count(), 3)

    def test_the_key_for_the_way_through_taptap(self):
        c = self.as_(self.awa)
        ask = lambda **d: c.post("/files/apps/away/", {"name": "Laptop", **d}, HTTP_USER_AGENT=APP).json()      # noqa: E731
        self.assertEqual(ask()["why"], "closed")
        s = OutsideSettings.get()
        s.open, s.who, s.url = True, "admins", "https://box-ab12cd.apps.example"
        s.save()
        with mock.patch("apps.outside.door._tell"):
            self.assertEqual(ask()["why"], "admins")
            s.who = "everyone"
            s.save()
            a = ask()
            self.assertEqual(a["url"], s.url)
            self.assertEqual(ask(have=a["key"])["key"], a["key"], "a good key goes on")
            self.assertEqual(OutsideKey.objects.count(), 1)
            self.assertNotEqual(ask(have="wrong")["key"], a["key"])
            self.assertEqual(OutsideKey.objects.count(), 1, "one for each computer")
            k = ask()["key"]
            other = Client()
            other.force_login(self.lamin)
            other.post("/files/apps/away/", {"drop": k})
            self.assertEqual(OutsideKey.objects.count(), 1, "only its owner ends it")
            ask(drop=k)
        self.assertEqual(OutsideKey.objects.count(), 0)
