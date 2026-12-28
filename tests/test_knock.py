"""Kura and Hanns: a live file nobody can change here, a questionnaire that becomes versions, presentations both ways.
Knock-Knock itself is played by ``There`` (its own tests are in KnockKnock/boxlink)."""
import io
import json
from unittest import mock

import openpyxl

from apps.files import storage
from apps.files.models import File
from apps.files.services import ops
from apps.knock import book, hooks, sync, tasks
from apps.knock.client import KnockError, clean_url
from apps.knock.models import KnockAccount, KnockLink, KnockSettings
from tests.test_files import Base


def wb(rows, name="Data", lists=False):
    w = openpyxl.Workbook()
    w.active.title = name
    for r in rows:
        w.active.append(r)
    if lists:
        from openpyxl.worksheet.datavalidation import DataValidation
        v = DataValidation(type="list", formula1='"Short text,Whole number"')
        v.add("A2:A50")
        w.active.add_data_validation(v)
    b = io.BytesIO()
    w.save(b)
    return b.getvalue()


HEAD = ["_submission_id", "age", "town"]


PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
DECK = [{"bg": "linear-gradient(135deg,#0b1220 0%,#1d4e89 100%)", "bgSize": None, "bgFx": "stars", "transition": "shatter", "notes": "Say hello", "els": [
    {"id": "a", "type": "text", "x": 60, "y": 60, "w": 500, "h": 90, "rot": 0, "anim": "rise", "text": "It's Not Always\nthe Code", "font": '"Fraunces",serif', "size": 54, "weight": 700, "italic": False, "color": "#ffffff", "align": "left", "lh": 1.1, "ls": 0, "fill": "none",
     "runs": [{"t": "It's Not Always\n"}, {"t": "the Code", "color": "#38bdf8"}], "runsBase": {"color": "#ffffff", "size": 54, "weight": 700, "italic": False, "font": '"Fraunces",serif', "ls": 0}},
    {"id": "b", "type": "rect", "x": 600, "y": 80, "w": 300, "h": 60, "fill": "rgba(17,28,51,.8)", "stroke": "#1e3a5f", "strokeW": 1, "radius": 12, "anim": "fade", "fx": {"shadow": True, "sx": 0, "sy": 6, "sblur": 14}},
    {"id": "c", "type": "object", "objectType": "water_glass", "x": 700, "y": 200, "w": 150, "h": 200, "title": "Water", "level": 67},
    {"id": "d", "type": "image", "src": "/media/a.png", "fit": "cover", "x": 1, "y": 1, "w": 50, "h": 50, "radius": 8},
    {"id": "t", "type": "object", "objectType": "teleprompter", "script": "only for me", "x": 0, "y": 0, "w": 50, "h": 50}]}]


class There:
    """Knock-Knock as the box sees it."""

    def __init__(self):
        self.rows, self.no, self.said, self.asked, self.fail = [[1, 30, "Banjul"], [2, 20, "Bakau"]], 1, [], [], None
        self.form, self.v, self.fs = wb([["Type", "Question"], ["Short text", "Name?"]], "Questions", True), 1, "f1"
        self.yes = False
        self.deck, self.ds = json.loads(json.dumps(DECK)), "s1"

    def __call__(self, url, path, key="", body=None, files=None, data=None, timeout=None):
        self.asked.append((path, body, data))
        if self.fail:
            raise self.fail
        if path == "pair/":
            return {"code": "ABCD-2345", "secret": "s", "url": url + "/box/?code=ABCD-2345"}
        if path == "pair/poll/":
            return {"key": "kkb_made_up", "user": {"name": "Awa", "email": "awa@x.gm"}} if self.yes else {"waiting": True}
        if key != "kkb_made_up":
            raise KnockError("Connect again.", 401)
        if path == "stamps/":
            if body["links"][0]["kind"] == "deck":
                return {"stamps": {x["id"]: {"stamp": self.ds, "native": True} for x in body["links"]}}
            return {"stamps": {x["id"]: {"stamp": f"d{self.no}" if x["kind"] == "data" else self.fs} for x in body["links"]}}
        if "/data/" in path:
            return wb([HEAD, *self.rows]), {"stamp": f"d{self.no}", "title": "Water", "rows": len(self.rows), "pipeline": "Main" if "pipeline" in path else ""}
        if path.endswith("/form/") and files:
            self.said.append(files["file"][1])
            if data.get("base") != self.fs and not data.get("force"):
                raise KnockError("The questionnaire was changed in Kura meanwhile.", 409, {"conflict": True})
            ws = openpyxl.load_workbook(io.BytesIO(files["file"][1])).active
            if ws["A2"].value not in ("Short text", "Whole number"):
                raise KnockError("The questionnaire has 1 problem.", 422, {"issues": [{"level": "error", "msg": "No such type", "sheet": "Questions", "cell": "A2"}]})
            self.form, self.v = files["file"][1], self.v + 1
            self.fs = f"f{self.v}"
            return {"version": self.v, "made": True, "diff": {"changed": ["name"]}, "issues": [], "state": "collecting", "stamp": self.fs}
        if "/form/" in path:
            return self.form, {"stamp": self.fs, "title": "Water", "version": self.v}
        if path == "hanns/player/":
            return {"sha": "ab" * 10, "css": ".el{}", "js": ["window.Hanns={paintSlide(){}};'</script>'"], "fonts": "https://fonts.googleapis.com/css2?family=Lato", "libs": {"Plotly": "https://cdn.plot.ly/p.js", "Bad": "https://evil.gm/x.js"}, "leaflet_css": ""}
        if path == "hanns/D1/?as=slides":
            return {"stamp": self.ds, "title": "Talk", "slides": self.deck, "media": {"/media/a.png": PNG}, "player": "ab" * 10}
        if path == "hanns/D1/" and files:
            self.deck, self.ds = json.loads(files["slides"][1]), self.ds + "x"
            return {"stamp": self.ds, "title": "Talk", "imported": 1, "kept": 0}
        if path == "bye/":
            return {}
        raise AssertionError(path)


class KnockTests(Base):
    def setUp(self):
        super().setUp()
        self.there = There()
        for m in (mock.patch("apps.knock.client.call", self.there), mock.patch("apps.knock.tasks.libraries")):
            m.start()
            self.addCleanup(m.stop)
        KnockSettings.get()

    def p(self, u, path, d=None, status=200):
        with self.captureOnCommitCallbacks(execute=True):
            return self.j(self.as_(u).post("/files/knock/api/" + path, json.dumps(d or {}), content_type="application/json"), status)

    def connect(self, u=None):
        self.there.yes = True
        return self.p(u or self.awa, "connect/", {"secret": "s"})

    def link(self, kind="data", what="raw"):
        self.connect()
        r = self.p(self.awa, "bring/", {"kind": kind, "code": "ABC123", "what": what})
        return KnockLink.objects.select_related("account", "file__blob").get(pk=r["link"]["id"])

    def data(self, f):
        return storage.read_bytes(File.objects.get(pk=f.pk).blob)

    def again(self, x):
        return KnockLink.objects.select_related("account__user", "file__blob").get(pk=x.pk)

    def test_connect_with_a_code_and_the_key_stays_secret(self):
        r = self.p(self.awa, "connect/")
        self.assertEqual(r["code"], "ABCD-2345")
        self.assertTrue(self.p(self.awa, "connect/", {"secret": "s"})["waiting"])
        self.assertNotIn("kkb_", json.dumps(self.connect()))
        a = KnockAccount.objects.get()
        self.assertNotIn("kkb_", a.key_enc)
        self.assertEqual(a.key, "kkb_made_up")
        self.assertNotIn("kkb_", self.as_(self.awa).get("/files/knock/").content.decode())
        self.p(self.lamin, "bring/", {"kind": "data", "code": "ABC123"}, 400)              # each their own account
        self.p(self.awa, "settings/", {"url": "https://x.gm"}, 400)
        self.assertEqual(clean_url("nokknock.app/x"), "https://nokknock.app")
        for bad in ("http://nokknock.app", "ftp://x", "https://a:b@x.gm", ""):
            self.assertRaises(KnockError, clean_url, bad)
        clean_url("http://192.168.1.9:8000")

    def test_answers_are_live_and_nobody_can_change_them_here(self):
        x = self.link()
        f = x.file
        self.assertTrue(self.get(self.awa, f"files/{f.pk}")["knock"]["locked"])
        page = self.as_(self.awa).get(f"/files/office/sheet/{f.pk}/")
        self.assertContains(page, "View only")
        r = self.as_(self.awa).post(f"/files/office/api/{f.pk}/", json.dumps({"content": {"sheets": []}, "rev": 1}), content_type="application/json")
        self.assertContains(r, "live from Kura", status_code=400)
        blob, _s = storage.store_bytes(self.drive, b"mine", f.mime)
        with self.assertRaises(ops.OpError):
            ops.new_version(File.objects.get(pk=f.pk), blob, self.awa)
        self.assertEqual(self.data(f), storage.read_bytes(x.file.blob))
        # news from Kura
        self.there.rows[0][1], self.there.no = 31, 2
        self.there.rows.append([3, 41, "Brikama"])
        tasks.look(str(x.pk))
        x = self.again(x)
        self.assertEqual((x.state, x.news["new"], x.news["changed"], x.news["gone"]), ("ok", 1, 1, 0))
        self.assertIn("B2", x.news["cells"])
        self.assertIn("C4", x.news["cells"])
        self.assertEqual(x.file.versions.first().note, "Kura: 1 new, 1 changed")
        # a copy is an ordinary spreadsheet
        c = self.p(self.awa, f"file/{f.pk}/", {"a": "copy"})
        self.assertTrue(c["file"]["name"].endswith(".ehsheet"))
        self.assertIsNone(c["file"]["knock"])
        self.assertFalse(any(d for p, _b, d in self.there.asked if d), "nothing was ever sent to Kura")
        # the next refresh within the hour is the same step in the history
        n = x.file.version_no
        self.there.rows.pop(0)
        self.there.no = 3
        tasks.tick()
        x = self.again(x)
        self.assertEqual((x.file.version_no, x.news["gone"]), (n, 1))

    def test_a_pipeline_without_row_numbers_still_tells_what_moved(self):
        old = wb([["age", "town"], [1, "a"], [2, "b"]])
        n = sync.whats_new(old, wb([["age", "town"], [1, "a"], [3, "b"]]))
        self.assertEqual((n["new"], n["changed"], n["gone"], n["cells"]), (0, 1, 0, ["A3"]))
        self.assertIn("columns taken out: town", sync.news_words(sync.whats_new(old, wb([["age"], [1], [2]]))))

    def test_a_questionnaire_becomes_a_version_and_keeps_its_lists(self):
        x = self.link("form")
        url = f"/files/office/api/{x.file_id}/"
        d = self.j(self.as_(self.awa).get(url))
        d["content"]["sheets"][0]["cells"]["B2"]["v"] = "Your name?"
        with self.captureOnCommitCallbacks(execute=True):
            self.j(self.client.post(url, json.dumps({"content": d["content"], "rev": d["file"]["rev"]}), content_type="application/json"))
        self.assertEqual((self.again(x).state, self.there.said), ("changed", []))            # typing does not send
        r = self.p(self.awa, f"file/{x.file_id}/", {"a": "push"})["link"]
        self.assertEqual((r["state"], r["version"]), ("ok", 2))
        w = openpyxl.load_workbook(io.BytesIO(self.there.said[0])).active
        self.assertEqual((w["B2"].value, len(w.data_validations.dataValidation)), ("Your name?", 1))
        self.assertEqual(self.again(x).file.versions.first().note, "Kura: version 2")

    def test_mistakes_and_two_people_at_once(self):
        x = self.link("form")

        def upload(kind, text):                                                              # a new version of the file goes by itself
            f = File.objects.get(pk=x.file_id)
            blob, _s = storage.store_bytes(self.drive, wb([["Type", "Question"], [kind, text]], "Questions"), f.mime)
            with self.captureOnCommitCallbacks(execute=True):
                ops.new_version(f, blob, self.awa)
            return self.again(x)
        y = upload("Nonsense", "A")
        self.assertEqual((y.state, y.news["issues"][0]["cell"], self.there.v), ("problem", "A2", 1))
        self.there.fs = "elsewhere"
        y = upload("Short text", "B")
        self.assertEqual((y.state, self.there.v), ("conflict", 1))
        sync.check(y.account, [y])
        self.assertEqual(self.again(x).state, "conflict")
        r = self.p(self.awa, f"file/{x.file_id}/", {"a": "force"})["link"]
        self.assertEqual((r["state"], self.there.v), ("ok", 2))
        # changed in Kura, nothing open here: the file follows
        self.there.form, self.there.fs = wb([["Type", "Question"], ["Short text", "From Kura"]], "Questions"), "f9"
        y = self.again(x)
        sync.check(y.account, [y])
        self.assertEqual(book.load(self.data(x.file))["sheets"][0]["cells"]["B2"]["v"], "From Kura")

    def test_no_answer_loses_nothing(self):
        x = self.link("form")
        self.there.fail = KnockError("Knock-Knock cannot be reached.")
        f = File.objects.get(pk=x.file_id)
        blob, _s = storage.store_bytes(self.drive, wb([["Type", "Question"], ["Short text", "Mine"]], "Questions"), f.mime)
        with self.captureOnCommitCallbacks(execute=True):
            ops.new_version(f, blob, self.awa)
        self.assertEqual(self.again(x).state, "error")
        self.there.fail = None
        y = self.again(x)
        sync.check(y.account, [y])
        self.assertEqual(self.again(x).state, "changed")                                    # still to be sent, not “up to date”
        self.assertIn("Mine", str(book.load(self.data(f))))
        self.there.fail = KnockError("Taken back.", 401)
        y = self.again(x)
        sync.check(y.account, [y])
        self.assertTrue(KnockAccount.objects.get().broken)

    def test_others_see_it_but_only_editors_send(self):
        x = self.link("form")
        self.as_(self.lamin)
        self.assertEqual(self.client.get(f"/files/knock/api/file/{x.file_id}/").status_code, 404)
        self.assertEqual(self.client.post(f"/files/knock/api/file/{x.file_id}/", '{"a":"push"}', content_type="application/json").status_code, 404)
        self.p(self.awa, "disconnect/")
        self.assertFalse(KnockLink.objects.exists())
        self.assertTrue(File.objects.filter(pk=x.file_id, trashed_at=None).exists())         # the file stays
        self.assertIsNone(hooks.link_of(File.objects.get(pk=x.file_id)))

    def test_untouched_slides_are_named(self):
        from apps.office import deck
        from apps.office.store import dump, new_office
        from apps.office.templates_lib import _bullets
        self.connect()
        c = {**deck.blank_deck(), "slides": [_bullets("a", "One", ["x"]), _bullets("b", "Two", ["y"])]}
        from apps.files import access
        f = new_office(self.awa, access.personal_root(self.awa), "slides", "Talk", c)
        x = KnockLink(account=KnockAccount.objects.get(), file=f, kind="deck", code="D", sha=f.blob.sha256, title="Talk")
        c["slides"].insert(0, _bullets("n", "New", ["z"]))
        c["slides"][2] = _bullets("b", "Two changed", ["y"])
        self.assertEqual(sync.untouched(x, deck.to_pptx(json.loads(dump(c)), "Talk")), [None, 0, None])


class HannsTests(KnockTests):
    """A presentation of Hanns looks like Hanns, and loses nothing on the way there and back."""

    def bring(self):
        self.connect()
        r = self.p(self.awa, "bring/", {"kind": "deck", "code": "D1", "as": "slides"})
        return KnockLink.objects.select_related("account__user", "file__blob__drive", "file__folder").get(pk=r["link"]["id"])

    def content(self, f):
        return json.loads(self.data(f))

    def test_it_comes_as_it_is(self):
        x = self.bring()
        c = self.content(x.file)
        els = c["slides"][0]["els"]
        self.assertEqual([e["type"] for e in els], ["text", "shape", "live", "image", "live"])
        self.assertEqual(els[0]["style"]["size"], 54)
        self.assertIn("#38bdf8", els[0]["html"])
        self.assertEqual((els[1]["fill"], els[1]["rad"], els[3]["src"]), ("#111c33cc", 12, PNG))
        self.assertEqual((els[2]["hn"]["level"], c["hanns"]["player"]), (67, "ab" * 10))
        self.assertIn("gradient", c["slides"][0]["bg"])
        self.assertContains(self.as_(self.awa).get(f"/files/office/slides/{x.file_id}/"), "slides-native.js")

    def test_nothing_changed_is_nothing_changed(self):
        from apps.office import native
        x = self.bring()
        self.assertEqual(native.to_native(self.content(x.file)), DECK)
        self.assertEqual(json.loads(json.dumps(self.there.deck)), DECK)

    def test_a_change_here_only_touches_what_was_changed(self):
        x = self.bring()
        d = self.j(self.as_(self.awa).get(f"/files/office/api/{x.file_id}/"))
        els = d["content"]["slides"][0]["els"]
        els[0]["html"] = '<p>It is</p><p><span style="color:#38bdf8">always</span> <b>us</b></p>'
        els[1].update(x=610, fill="#ff0000")
        els.append({**els[1], "id": "copy"})
        els.append({"id": "new", "type": "shape", "shape": "star", "x": 5, "y": 5, "w": 50, "h": 50, "fill": ""})
        self.j(self.client.post(f"/files/office/api/{x.file_id}/", json.dumps({"content": d["content"], "rev": d["file"]["rev"]}), content_type="application/json"))
        r = self.p(self.awa, f"file/{x.file_id}/", {"a": "push"})["link"]
        self.assertEqual(r["state"], "ok", r["note"])
        s = self.there.deck[0]
        self.assertEqual((s["bgFx"], s["transition"], s["els"][2], s["els"][3]), ("stars", "shatter", DECK[0]["els"][2], DECK[0]["els"][3]))
        t = s["els"][0]
        self.assertEqual((t["text"], t["anim"], t["font"]), ("It is\nalways us", "rise", '"Fraunces",serif'))
        self.assertIn({"t": "always", "color": "#38bdf8"}, t["runs"])
        self.assertEqual((s["els"][1]["x"], s["els"][1]["fill"], s["els"][1]["radius"], s["els"][1]["fx"]), (610, "#ff0000", 12, DECK[0]["els"][1]["fx"]))
        self.assertEqual(len({e["id"] for e in s["els"]}), 7)
        self.assertEqual((s["els"][-1]["type"], s["els"][-1]["shape"]), ("shape", "star5"))

    def test_plain_slides_from_before_are_brought_again(self):
        from apps.office.deck import blank_deck
        from apps.office.store import dump
        x = self.bring()
        sync.write(x, dump(blank_deck()), "Hanns: changed there", self.awa)
        x.what = ""
        x.save()
        x = self.again(x)
        sync.check(x.account, [x])
        self.assertIn("hanns", self.content(x.file))
        n = self.again(x).file.version_no
        sync.check(x.account, [self.again(x)])
        self.assertEqual(self.again(x).file.version_no, n)

    def test_the_player_is_a_closed_room(self):
        from apps.knock.models import KnockPlayer
        self.bring()
        p = KnockPlayer.objects.get()
        self.assertEqual(list(p.libs), ["Plotly"])
        self.client.logout()                                      # phones that follow a presentation have no account
        r = self.client.get(f"/files/knock/player/{p.sha}/")
        self.assertIn("sandbox allow-scripts", r["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", r["Content-Security-Policy"])
        self.assertEqual(r["X-Frame-Options"], "SAMEORIGIN")
        self.assertNotIn("'</script>'", r.content.decode())
        self.assertEqual(self.client.get(f"/files/knock/player/{p.sha}/Plotly.js").status_code, 404)

    def test_what_only_the_speaker_sees_stays_with_him(self):
        from apps.office.preview import deck
        from apps.office.views import _public_deck
        c = self.content(self.bring().file)
        for out in (json.dumps(_public_deck(c, "tok")), json.dumps(deck(c))):
            self.assertNotIn("only for me", out)
            self.assertNotIn("Say hello", out)
            self.assertIn("water_glass", out)

    def test_paper_and_powerpoint(self):
        from apps.office import deck
        c = self.content(self.bring().file)
        self.assertTrue(deck.to_pdf(c, "x").startswith(b"%PDF"))
        back = deck.import_deck(deck.to_pptx(c, "x"), "pptx")
        e = back["slides"][0]["els"]
        self.assertEqual((e[0]["style"]["size"], e[0]["style"]["font"].split(",")[0].strip("'\"")), (54, "Fraunces"))
        self.assertIn("gradient", back["slides"][0]["bg"])
        self.assertEqual(back["slides"][0]["notes"], "Say hello")

    def test_nothing_sneaks_in(self):
        from apps.office.views import clean
        c = clean("slides", {"hanns": {"player": "../../x"}, "slides": [{"bg": "url(javascript:1)", "bgi": "https://x/y.png", "els": [
            {"type": "shape", "shape": "path", "d": 'M0 0"><script>', "fill": "red;background:url(x)", "fx": {"sh": ["a", 1, 2, "x"]}},
            {"type": "text", "html": "<p style=\"font-family:url(x);color:#fff\"><script>1</script>a</p>", "style": {"font": "a;b", "bg": "linear-gradient(1deg,url(x))"}},
            {"type": "live", "label": "<b>", "media": {"a": "javascript:1", "b": "https://x.gm/a.mp4"}}]}]})
        t = json.dumps(c)
        for bad in ("url(", "script", "javascript", "../"):
            self.assertNotIn(bad, t)
        self.assertEqual(c["slides"][0]["els"][2]["media"], {"b": "https://x.gm/a.mp4"})
