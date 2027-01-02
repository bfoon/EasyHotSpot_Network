"""Docs and Slides: looks, templates, laid-out slides, and the pen of the AI team that writes and formats only after a yes."""
import io
import json
import zipfile
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.ai.models import AiSettings, Member
from apps.core.models import Module
from apps.files import access
from apps.office import compose, deck, html, looks, pen, rich, starts, store, templates_lib
from apps.office.views import clean


User = get_user_model()


class LookTests(TestCase):
    def test_one_list_for_browser_and_box(self):
        b = looks.book()
        self.assertGreater(len(looks.fonts()), 45)
        for k, v in b["docs"].items():
            self.assertEqual(looks.clean({"of": k})["head"], v["head"])
            self.assertIn(v["body"].lower(), looks.fonts())
        for v in b["slides"].values():
            for f in ("head", "body"):
                self.assertTrue(not v.get(f) or looks.font(v[f]))
        from apps.office import fonts
        css = "".join((settings.BASE_DIR / "static" / p).read_text("utf-8") for p in ("studio/fonts.css", "office/fonts.css"))
        for name, _k in looks.fonts().values():
            self.assertTrue(fonts.family(name), name)                         # every font of the list is in the PDF too
            self.assertIn(f"font-family:'{name}'", css)

    def test_a_look_is_made_harmless(self):
        d = looks.clean({"of": "river", "head": "x;} body{", "accent": "url(x)", "size": 900, "line": "NaN", "title": "<script>", "table": "band"})
        self.assertEqual((d["head"], d["accent"], d["size"], d["title"], d["table"]), ("Outfit", "#0f6e84", 20, "rule", "band"))
        self.assertIsNone(looks.clean("x"))
        self.assertEqual(looks.clean_theme({"bg": "red", "accent": "#AABBCC", "head": "poppins", "x": 1}), {"accent": "#aabbcc", "head": "Poppins"})

    def test_pdf_and_word_wear_it(self):
        c = clean("doc", {**html.blank_doc('<div class="cover"><h1>Year</h1></div><h1>Title</h1><p>Text<sup data-note="From the survey.">1</sup> <span style="font-family:\'Great Vibes\'">hand</span> Ŋ</p>'
                                           '<table class="t-stats"><tbody><tr><td><h2>87%</h2><p>of all</p></td></tr></tbody></table><table><tbody><tr><td colspan="2">A</td></tr><tr><td>B</td><td>C</td></tr></tbody></table>'),
                          "look": {"of": "savanna"}, "mark": "DRAFT", "numbers": "of"})
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(html.to_pdf(c, "x")))
        self.assertEqual(len(r.pages), 2)
        text = r.pages[1].extract_text()
        for w in ("Title", "From the survey.", "87%", "Page 2 of 2"):
            self.assertIn(w, text)
        self.assertNotIn("Page 1", r.pages[0].extract_text())                 # nothing on the cover
        z = zipfile.ZipFile(io.BytesIO(html.to_docx(c, "x")))
        self.assertIn('w:ascii="Bricolage Grotesque"', z.read("word/styles.xml").decode())
        self.assertIn("From the survey.", z.read("word/footnotes.xml").decode())
        self.assertIn('string="DRAFT"', z.read("word/header1.xml").decode())
        self.assertIn('w:ascii="Great Vibes"', z.read("word/document.xml").decode())
        import xml.etree.ElementTree as ET
        for n in z.namelist():
            if n.endswith((".xml", ".rels")):
                ET.fromstring(z.read(n))
        back = html.import_doc(html.to_docx(c, "x"), "docx")["html"]
        self.assertIn("Great Vibes", back)

    def test_only_known_classes_stay(self):
        h = html.sanitize('<p class="lead evil">a</p><p class="lead">b</p><table class="t-band"><tr><td>x</td></tr></table><div class="cover light">c</div><p style="line-height:1.5;position:fixed">d</p>')
        self.assertEqual(h, '<p>a</p><p class="lead">b</p><table class="t-band"><tr><td>x</td></tr></table><div class="cover light">c</div><p style="line-height:1.5">d</p>')


class TemplateTests(TestCase):
    def test_every_template_opens_and_goes_out(self):
        for kind, all_ in (("doc", starts.DOCS), ("slides", starts.DECKS)):
            for key in all_:
                with self.subTest(kind=kind, key=key):
                    c, name = templates_lib.make(kind, key)
                    before = json.dumps(c, sort_keys=True)
                    c = clean(kind, c)
                    self.assertNotRegex(before, r"\{(me|today|month|year|next)\}|:::")
                    mod = html if kind == "doc" else deck
                    self.assertEqual(mod.to_pdf(c, name)[:4], b"%PDF")
                    (html.to_docx if kind == "doc" else deck.to_pptx)(c, name)
                    if kind == "doc":
                        self.assertTrue(c["look"])
                        self.assertEqual(json.dumps(c["html"]), json.dumps(json.loads(before)["html"]))

    def test_ones_own(self):
        u = User.objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        Module.objects.update_or_create(key="files", defaults={"enabled": True})
        f = store.new_office(u, access.personal_root(u), "doc", "Our letter", templates_lib.make("doc", "letter", u)[0])
        d = self.client.post(f"/files/office/api/{f.pk}/template/", json.dumps({"name": "House letter"}), content_type="application/json").json()
        self.assertTrue(d["ok"], d)
        r = self.client.get("/files/office/")
        key = f"my:{d['file']['id']}"
        self.assertIn(key, [t["key"] for t in r.context["starts"]["kinds"]["doc"]])
        new = self.client.post("/files/office/api/new/", json.dumps({"kind": "doc", "template": key}), content_type="application/json").json()
        self.assertEqual(store.load(store.get_file(u, new["file"]["id"])[0])["html"], store.load(f)["html"])
        other = User.objects.create_user("awa", "a@x.gm", "pw")
        self.client.force_login(other)
        self.assertNotEqual(self.client.get(f"/files/office/api/template/doc/{key}/").status_code, 200)


class ComposeTests(TestCase):
    TEXT = ("# Fair Wi-Fi\nsub: For Banjul\n# Three reasons\n- Cheap: GMD 25 a day\n- Fast: 20 Mbps\n- Near: in every market\n> Say hello\n# Sales\n| Month | 2026 |\n|---|---|\n| Jan | 120 |\n| Feb | 1,900 |\n"
            "# In numbers\n- 87% come back\n- 14 markets\n# Thank you\nsub: Questions?")

    def test_words_become_slides(self):
        d = compose.deck(compose.read(self.TEXT), "kente")
        self.assertEqual([s["layout"] for s in d["slides"]], ["title", "cards", "chart", "numbers", "end"])
        self.assertEqual(d["slides"][1]["notes"], "Say hello")
        chart = next(e for e in d["slides"][2]["els"] if e["type"] == "chart")["chart"]
        self.assertEqual(chart["series"], [["2026", [120, 1900]]])
        for s in clean("slides", json.loads(json.dumps(d)))["slides"]:
            for e in s["els"]:
                self.assertTrue(-1 <= e["x"] and e["x"] + e["w"] <= 961 and e["y"] + e["h"] <= 541, (s["layout"], e))
        self.assertIn("@soft", json.dumps(d))
        self.assertNotIn("@", "".join(str(e.get("fill")) + str((e.get("style") or {}).get("color")) for s in looks.dressed(d)["slides"] for e in s["els"]))

    def test_another_layout_loses_no_word(self):
        for d in (starts.deck(k) for k in starts.DECKS):
            for i, s in enumerate(d["slides"], 1):
                got, _rest = compose.ideas(s, i)
                for x in got:
                    self.assertTrue(compose.holds(s, x["slide"]), (s["layout"], x["kind"]))
        s = compose.slide({"kind": "points", "title": "T", "points": [f"point number {i}" for i in range(9)]})
        self.assertIsNone(compose.relay(s, "numbers"))                          # only four would fit
        own = {"layout": "x", "els": [{"type": "text", "html": "<p>A</p><p>b</p>"}, {"type": "qr", "text": "x"}]}
        self.assertIsNone(compose.relay(own, "cards"))                          # a QR code would go

    def test_marks_of_a_document(self):
        h = rich.dress(":::cover\n# Big\nUnder it\n:::\n[[page]]\n:::cols\nA\n---\nB\n:::\nText [^ a source ] end\n:::numbers\n- 87%: come back\n:::\n:::warn\nnever closed")
        self.assertIn('<div class="cover"><h1>Big</h1><p class="lead">Under it</p></div><table class="t-cols">', h)
        self.assertIn('<sup data-note="a source">1</sup>', h)
        self.assertIn("<h2>87%</h2><p>come back</p>", h)
        self.assertIn('<div class="callout warn">', h)
        self.assertNotIn("<script", rich.dress("<script>x</script>\n:::note\n<img src=x onerror=y>\n:::"))


def answer(text, seen):
    def one(cfg, system, messages, tools=None, timeout=60):
        seen.append({"to": cfg.get("name") or cfg.get("model"), "system": system, "user": messages[0]["content"]})
        t = text(system) if callable(text) else text
        if cfg.get("on_text"):
            cfg["on_text"](t[:len(t) // 2])
        return {"text": t, "tool_calls": [], "usage": {"in": 10, "out": 10}, "stop": "stop"}
    return one


class PenTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_superuser("boss", "b@x.gm", "pw", first_name="Baboucarr", last_name="Foon")
        for k in ("files", "ai"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        s = AiSettings.get()
        s.enabled, s.provider, s.base_url, s.model, s.local_only, s.allow_cloud_docs, s.local_chat_model = True, "custom", "https://kimi.example/v1", "kimi", False, True, ""
        s.set_key("k" * 20)
        s.save()
        m = Member(name="Kimi", provider="custom", base_url="https://kimi.example/v1", model="kimi", order=0, fur="sun")
        m.set_key("k" * 20)
        m.save()
        root = access.personal_root(self.u)
        self.doc = store.new_office(self.u, root, "doc", "Secret plan", html.blank_doc("<h1>Secret plan</h1><p>The safe is under the floor.</p>"))
        self.deck = store.new_office(self.u, root, "slides", "Talk", starts.deck("training"))
        self.client.force_login(self.u)
        self.seen = []

    def post(self, d, text):
        with mock.patch("apps.ai.llm.one", answer(text, self.seen)), mock.patch("apps.office.tasks.pen_work.delay", lambda *a: pen.work(*a)):
            r = self.client.post("/files/office/api/pen/", json.dumps(d), content_type="application/json").json()
        return self.client.get(f"/files/office/api/pen/{r['id']}/").json() if r.get("id") else r

    def test_it_writes_a_draft_and_nothing_into_the_file(self):
        was = store.load(self.doc)
        r = self.post({"file": str(self.doc.pk), "job": "write", "wish": "A letter to the council", "around": "▮"}, ":::right\nMe\n:::\n\nDear council,<script>x</script>\n\n- **Ask:** a lamp")
        self.assertEqual((r["state"], r["who"], r["look"]), ("done", "Kimi", "office"))
        self.assertIn('<p style="text-align:right">Me</p>', r["html"])
        self.assertNotIn("<script", r["html"])
        self.assertEqual(store.load(self.doc), was)
        self.assertIn("The person is Baboucarr Foon", self.seen[0]["user"])
        from apps.meetings.models import Loan
        x = Loan.objects.get()
        self.assertEqual((x.what, x.name, bool(x.ended), x.tokens), ("doc", "Kimi", True, 20))            # it came, worked and went
        self.assertEqual(r["by"], x.member)

    def test_a_better_one_knows_the_last(self):
        pen.like(self.u, always="Always British English")
        self.post({"file": str(self.doc.pk), "job": "write", "wish": "A letter", "how": "shorter", "prev": "The first draft"}, "Short.")
        self.assertIn("The first draft", self.seen[0]["user"])
        self.assertIn("about half", self.seen[0]["user"])
        self.assertIn("Always British English", self.seen[0]["user"])

    def test_outside_agents_get_the_file_only_when_allowed(self):
        AiSettings.objects.update(allow_cloud_docs=False)
        cache.clear()
        r = self.post({"file": str(self.doc.pk), "job": "write", "wish": "A letter", "around": "The safe is under the floor ▮", "title": "Secret plan"}, "Dear council")
        self.assertEqual((r["state"], r["blind"]), ("done", True))
        self.assertNotRegex(self.seen[0]["user"] + self.seen[0]["system"], "safe is under|Secret plan")
        r = self.post({"file": str(self.doc.pk), "job": "change", "wish": "Shorter", "text": "The safe is under the floor"}, "x")
        self.assertFalse(r["ok"])
        self.assertIn("administrator can allow", r["error"])
        r = self.post({"file": str(self.doc.pk), "job": "format", "wish": "Blue", "blocks": [{"i": 0, "t": "h1", "text": "Secret plan"}], "title": "Secret plan"}, '{"look": {"of": "river"}}')
        self.assertEqual(r["look"]["of"], "river")
        self.assertNotIn("Secret", self.seen[-1]["user"])
        self.assertEqual(len(self.seen), 2)

    def test_everything_stays_in_the_box_when_it_must(self):
        AiSettings.objects.update(local_only=True)
        cache.clear()
        r = self.post({"file": str(self.doc.pk), "job": "write", "wish": "A letter"}, "x")
        self.assertFalse(r["ok"])
        self.assertEqual(self.seen, [])
        Module.objects.filter(key="ai").update(enabled=False)
        cache.clear()
        self.assertIn("switched off", pen.ready(self.u)["why"])

    def test_formatting_only_chooses(self):
        r = self.post({"file": str(self.doc.pk), "job": "format", "wish": "Elegant", "blocks": [{"i": i, "t": "p", "text": f"Line {i}"} for i in range(6)]},
                      '```json\n{"say": "Done", "look": {"of": "magazine", "accent": "#1e3a8a", "head": "Wingdings", "size": "99"}, "roles": {"0": "h1", "2": "h1", "3-4": "ul", "77": "h2", "5": "script"}, "page": {"margin": 400}, "numbers": "of", "html": "<b>x</b>"}\n```')
        self.assertEqual(r["state"], "done", r)
        self.assertEqual((r["look"]["head"], r["look"]["accent"], r["look"]["size"]), ("Playfair Display", "#1e3a8a", 20))
        self.assertEqual(r["roles"], {"0": "h1", "2": "h2", "3": "ul", "4": "ul"})
        self.assertEqual((r["page"], r["numbers"]), ({"margin": 40}, "of"))
        self.assertNotIn("html", r)

    def test_slides(self):
        f = str(self.deck.pk)
        r = self.post({"file": f, "job": "deck", "wish": "A talk for schools", "n": 5}, ComposeTests.TEXT)
        self.assertEqual((len(r["slides"]), r["theme"]), (5, "chalk"))
        self.assertIn("5 slides", self.seen[-1]["user"])
        c = store.load(self.deck)
        r = self.post({"file": f, "job": "notes", "content": c}, "Slide 1\nHello.\n\n**Slide 3:** Look here.")
        self.assertEqual(r["notes"], {"1": "Hello.", "3": "Look here."})
        r = self.post({"file": f, "job": "redo", "cur": 2, "wish": "As cards", "content": c}, "# Four steps\nkind: cards\n- A: one\n- B: two")
        self.assertEqual((r["slides"][0]["layout"], r["slides"][0]["id"]), ("cards", c["slides"][2]["id"]))
        r = self.post({"file": f, "job": "design", "wish": "Warm", "content": c}, '{"theme": "savanna", "own": {"bg": "#ffffff", "fg": "#fafafa", "accent": "#aa3300"}, "kinds": {"5": "title", "6": "cards", "99": "big"}, "moves": "push"}')
        self.assertEqual((r["theme"], r["own"], r["moves"]), ("savanna", {"accent": "#aa3300"}, "push"))          # white on white is not taken
        for i, s in r["changed"].items():
            self.assertTrue(compose.holds(c["slides"][int(i)], s))

    def test_a_bad_answer_and_strangers(self):
        r = self.post({"file": str(self.doc.pk), "job": "format", "wish": "x"}, "I am sorry")
        self.assertEqual(r["state"], "bad")
        self.assertIn("nobody can read", r["error"])
        r = self.post({"file": str(self.doc.pk), "job": "write", "wish": "x"}, "Fine")
        cache.set(pen._k("abc"), {"u": self.u.pk, "job": "write", "state": "done", "at": 0, "html": "x"}, 60)
        other = User.objects.create_user("awa", "a@x.gm", "pw")
        self.assertEqual(pen.told(other, "abc")["state"], "bad")
        self.assertEqual(pen.told(self.u, "abc")["state"], "done")
        self.client.force_login(other)
        self.assertEqual(self.client.get("/files/office/api/pen/abc/").status_code, 403)

    def test_stop(self):
        cache.set(pen._k("t1"), {"u": self.u.pk, "job": "write", "state": "wait", "at": 9e9}, 60)
        pen.stop(self.u, "t1")
        with mock.patch("apps.ai.llm.one", answer("x", self.seen)):
            pen.work("t1", self.u.pk, {"job": "write"})
        self.assertEqual(self.seen, [])

    def test_the_brand_of_the_studio_keeps_the_looks(self):
        pen.like(self.u, looks=[{"name": "Ours", "look": looks.named("river")}])
        self.client.post("/files/office/studio/brand/", json.dumps({"colors": ["#112233"]}), content_type="application/json")
        self.assertEqual(pen.liked(self.u)["looks"][0]["name"], "Ours")


class LongBoxTests(TestCase):
    def test_a_box_longer_than_a_page(self):
        """It goes on on the next page, in the PDF too."""
        from pypdf import PdfReader
        rows = "".join(f"<tr><td>Row {i}</td><td>x</td></tr>" for i in range(60))
        for box in ('<div class="callout ok">%s</div>', "<blockquote>%s</blockquote>", '<table class="t-cols"><tbody><tr><td>%s</td><td><p>b</p></td></tr></tbody></table>'):
            for look in (None, {"of": "magazine"}):
                c = clean("doc", {**html.blank_doc(box % ("<h2>Facts</h2><ul>" + "<li>point of the list</li>" * 70 + f"</ul><h2>More</h2><table><tbody>{rows}</tbody></table><p>{'word ' * 1500}</p>")), "look": look})
                r = PdfReader(io.BytesIO(html.to_pdf(c)))
                self.assertGreaterEqual(len(r.pages), 4)
                self.assertIn("Row 59", "".join(p.extract_text() for p in r.pages))

    def test_a_box_the_agent_forgot_to_close(self):
        h = rich.dress(":::ok\n## Facts\n- a\n- 60%\n\n## Solutions\n| A | B |\n|---|---|\n| x | y |\n\nThe end.")
        self.assertEqual(h.index("</div>"), h.index("<h2>Solutions") - 6)
        self.assertEqual(rich.dress(":::ok\nOnly this\n\nthen normal\n\nand more"), '<div class="callout ok"><p>Only this</p></div><p>then normal</p><p>and more</p>')
        self.assertEqual(rich.dress(":::note\na\n\nb\n:::\nc"), '<div class="callout"><p>a</p><p>b</p></div><p>c</p>')
        self.assertEqual(rich.dress(":::lead\none"), '<p class="lead">one</p>')
