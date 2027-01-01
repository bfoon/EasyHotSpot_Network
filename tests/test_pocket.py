"""EHS Photos and EHS Files for phones (apps/pocket)."""
import base64
import hashlib
import io
import json
import os
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFilter

from apps.files import access, storage
from apps.files.models import BackupEntry, File, FileAccess
from apps.files.tasks import make_previews
from apps.pocket import looks
from apps.pocket.models import Album, Look, Mine
from tests.test_easysign import sample_pdf
from tests.test_office import OfficeBase


def photo(color=(40, 110, 200), shift=0, blur=0, gps=None, when="2026:08:14 15:20:00", size=(900, 600)):
    im = Image.new("RGB", size, color)
    d = ImageDraw.Draw(im)
    for i in range(0, size[0], 90):
        d.rectangle([i + shift, (i * 7) % 400, i + 44 + shift, (i * 7) % 400 + 130], fill=((i * 3) % 255, 200, 30))
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    ex = Image.Exif()
    ex[271], ex[272] = "Tecno", "Camon 20"
    ex.get_ifd(0x8769)[36867] = when
    if gps:
        g = ex.get_ifd(0x8825)
        for k, v, ref in ((2, gps[0], "N" if gps[0] >= 0 else "S"), (4, gps[1], "E" if gps[1] >= 0 else "W")):
            a = abs(v)
            g[k], g[k - 1] = (float(int(a)), float(int(a % 1 * 60)), round(a * 3600 % 60, 2)), ref
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90, exif=ex)
    return b.getvalue()


class Base(OfficeBase):
    def as_(self, u):
        c = Client()
        c.force_login(u)
        return c

    def J(self, c, url, d=None, ok=200):
        r = c.get(url) if d is None else c.post(url, json.dumps(d), content_type="application/json")
        self.assertEqual(r.status_code, ok, r.content[:400])
        return r.json()

    def P(self, c, what, d=None, ok=200):
        return self.J(c, f"/api/v1/pocket/{what}", d, ok)

    def send(self, c, data, name, folder=None, **more):
        body = {"name": name, "size": len(data), **more}
        if folder:
            body["folder"] = str(folder)
        up = self.J(c, "/api/v1/files/uploads", body)["upload"]
        r = c.put(f"/api/v1/files/uploads/{up['id']}?offset=0", data, content_type="application/octet-stream")
        self.assertEqual(r.status_code, 200, r.content)
        f = self.J(c, f"/api/v1/files/uploads/{up['id']}/finish", {})["file"]
        make_previews(str(File.objects.get(pk=f["id"]).blob_id))
        return File.objects.get(pk=f["id"])

    def root(self, u):
        return access.personal_root(u).pk


class Photos(Base):
    def test_the_timeline_comes_once_and_then_only_what_changed(self):
        c = self.as_(self.awa)
        a = self.send(c, photo(gps=(13.4781, -16.6819)), "a.jpg", self.root(self.awa))
        looks.some()
        d = self.P(c, "photos")
        self.assertEqual((d["n"], len(d["rows"]), d["next"]), (1, 1, ""))
        r = d["rows"][0]
        self.assertEqual((r[0], r[2], r[3], r[4], r[8]), (str(a.pk), 900, 600, 0, "a.jpg"))
        self.assertIn("Gambia", r[10])
        self.assertEqual(r[11], "Tecno Camon 20")
        self.assertEqual(len(r[14]), 16)
        self.assertTrue(r[6] & 4)
        late = (timezone.now() + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.P(c, "photos?after=" + late.replace("+", "%2B"))["rows"], [])
        before = (timezone.now() - timedelta(seconds=1)).isoformat().replace("+", "%2B")
        b = self.send(c, photo((200, 40, 40)), "b.jpg", self.root(self.awa))
        self.assertIn(str(b.pk), {x[0] for x in self.P(c, "photos?after=" + before)["rows"]})
        self.J(c, f"/api/v1/files/files/{b.pk}/action", {"action": "trash"})
        d = self.P(c, "photos?after=" + before)
        self.assertEqual((d["gone"], d["n"]), ([str(b.pk)], 1))
        self.assertEqual(self.P(self.as_(self.lamin), "photos")["n"], 0)

    def test_pages(self):
        c = self.as_(self.awa)
        for i in range(5):
            self.send(c, photo(shift=i * 9), f"{i}.jpg", self.root(self.awa))
        with mock.patch("apps.pocket.api.PAGE", 2):
            got, frm = [], ""
            for _ in range(5):
                d = self.P(c, "photos?from=" + frm)
                got += [r[0] for r in d["rows"]]
                frm = d["next"]
                if not frm:
                    break
            self.assertEqual(len(set(got)), 5)
            self.assertTrue(self.P(c, "photos?after=2020-01-01T00:00:00")["again"])

    def test_twins_and_blurred_ones_are_told_apart(self):
        a, b, far, soft = (looks.measure(photo(**k)) for k in ({}, {"shift": 2}, {"shift": 45, "color": (200, 40, 40)}, {"blur": 9}))
        bits = lambda x, y: bin(int(x["dhash"], 16) ^ int(y["dhash"], 16)).count("1")          # noqa: E731
        self.assertLessEqual(bits(a, b), 6)
        self.assertGreater(bits(a, far), 10)
        self.assertLess(soft["sharp"], a["sharp"] / 20)
        self.assertEqual(a["color"], "blue")

    def test_places_without_internet(self):
        for la, lo, name in ((13.4383, -16.6781, "Serekunda"), (13.2714, -16.6494, "Brikama"), (51.5074, -.1278, "United Kingdom"), (14.69, -17.44, "Dakar")):
            self.assertIn(name, looks.place(la, lo))
        self.assertEqual(looks.place(0, 0), "")
        self.assertEqual(looks.place(-40, -130), "")

    def test_the_phone_sends_nothing_twice_and_the_small_copy_gives_way(self):
        c, data = self.as_(self.awa), photo()
        bs = self.P(c, "phone", {"name": "Awa's Tecno", "device": "d1"})["backup"]
        self.assertEqual(self.P(c, "phone", {"name": "Another name", "device": "d1"})["backup"]["id"], bs["id"])
        tiny = photo(size=(300, 200))
        f = self.send(c, tiny, "IMG_1.jpg", backup=bs["id"], key="DCIM/IMG_1.jpg|1", rel="2026/2026-08", mtime=1786720800)
        self.P(c, "small", {"file": str(f.pk)})
        self.assertTrue(self.P(c, "photos")["rows"][0][6] & 2)
        need = self.J(c, f"/api/v1/files/backups/{bs['id']}", {"action": "plan", "items": [{"key": "DCIM/IMG_1.jpg|1", "size": len(data), "mtime": 1786720800}]})["need"]
        self.assertEqual(need, ["DCIM/IMG_1.jpg|1"])
        g = self.send(c, data, "IMG_1.jpg", backup=bs["id"], key="DCIM/IMG_1.jpg|1", rel="2026/2026-08", mtime=1786720800)
        self.assertEqual(g.pk, f.pk)
        looks.some()
        r = self.P(c, "photos")["rows"]
        self.assertEqual((len(r), r[0][6] & 2, r[0][7]), (1, 0, len(data)))
        other = self.send(c, photo(shift=30), "IMG_1.jpg", backup=bs["id"], key="DCIM/IMG_1.jpg|2", rel="2026/2026-08", mtime=1786720999)
        self.assertNotEqual(other.pk, g.pk)                          # the counter of the camera began again: another photo
        sha = hashlib.sha256(data).hexdigest()
        k = self.P(c, "known", {"backup": bs["id"], "items": [{"key": "new|1", "sha": sha, "size": len(data)}, {"key": "x", "sha": "0" * 64, "size": 3}, {"key": "y", "sha": sha, "size": 3}]})["have"]
        self.assertEqual(k, {"new|1": str(g.pk)})
        self.assertTrue(BackupEntry.objects.filter(key="new|1", file=g).exists())
        self.P(self.as_(self.lamin), "known", {"backup": bs["id"], "items": []}, 404)

    def test_a_photo_leaves_the_phone_only_when_the_box_really_has_it(self):
        c, data = self.as_(self.awa), photo()
        f = self.send(c, data, "a.jpg", self.root(self.awa))
        row = [str(f.pk), hashlib.sha256(data).hexdigest(), len(data)]
        self.assertEqual(self.P(c, "sure", {"items": [row]})["sure"], [str(f.pk)])
        self.assertEqual(self.P(c, "sure", {"items": [[row[0], "0" * 64, row[2]]]})["sure"], [])
        self.assertEqual(self.P(self.as_(self.lamin), "sure", {"items": [row]})["sure"], [])
        p = storage.blob_path(f.blob)
        os.chmod(p, 0o600)
        raw = bytearray(p.read_bytes())
        raw[len(raw) // 2] ^= 1
        p.write_bytes(raw)                                            # one bit on the disk is wrong
        self.assertEqual(self.P(c, "sure", {"items": [row]})["sure"], [])
        p.unlink()
        self.assertEqual(self.P(c, "sure", {"items": [row]})["sure"], [])

    def test_out_of_sight(self):
        c = self.as_(self.awa)
        f = self.send(c, photo(), "a.jpg", self.root(self.awa))
        ids = [str(f.pk)]
        self.P(c, "mark", {"ids": ids, "aside": True}, 400)           # no PIN yet
        t = self.P(c, "pin", {"new": "4821"})["pass"]
        before = (timezone.now() - timedelta(seconds=1)).isoformat().replace("+", "%2B")
        self.P(c, "mark", {"ids": ids, "aside": True})
        self.assertEqual(self.P(c, "photos")["n"], 0)
        self.assertEqual(self.P(c, "photos?after=" + before)["gone"], ids)
        self.P(c, "aside", {"pass": "x"}, 403)
        self.P(c, "pin", {"new": "1111", "pin": "9999"}, 400)
        self.assertEqual(len(self.P(c, "aside", {"pass": t})["rows"]), 1)
        self.P(c, "mark", {"ids": ids, "aside": False}, 403)
        for _ in range(4):
            self.P(c, "pin", {"pin": "0000"}, 400)
        self.assertIn("Wait", self.P(c, "pin", {"pin": "4821"}, 400)["error"])
        Mine.objects.update(wait=None)
        t = self.P(c, "pin", {"pin": "4821"})["pass"]
        self.P(c, "mark", {"ids": ids, "aside": False, "pass": t})
        self.assertEqual(self.P(c, "photos")["n"], 1)

    def test_the_ai_looks_only_where_it_may(self):
        c = self.as_(self.awa)
        for cc, u in ((c, self.awa), (self.as_(self.lamin), self.lamin)):
            self.send(cc, photo(), "a.jpg", self.root(u))
        looks.some()
        with mock.patch("apps.pocket.looks.engine", return_value=({"model": "m", "base_url": "x"}, "box")), mock.patch("apps.ai.llm.chat", return_value={"text": "river, red  boat\nchildren"}) as chat:
            self.assertEqual(looks.tell(), 0)
            self.assertFalse(chat.called)
            self.P(c, "words", {"on": True})
            self.assertEqual(looks.tell(), 1)
            self.assertEqual(looks.tell(), 0)
            self.assertTrue(chat.call_args[0][2][0]["images"][0].startswith(b"\xff\xd8"))
        self.assertEqual(self.P(c, "photos")["rows"][0][13], "river, red boat children")
        self.assertEqual(Look.objects.exclude(words="").count(), 1)
        self.P(c, "words", {"on": False, "forget": True})
        self.assertEqual(Look.objects.exclude(words="").count(), 0)


    def test_the_rules_of_the_ai_settings_hold_for_photos_too(self):
        from apps.ai.models import AiSettings
        from apps.core.models import Module
        Module.objects.update_or_create(key="ai", defaults={"enabled": True})
        s = AiSettings.get()
        self.assertEqual(looks.engine(), (None, ""))
        s.enabled, s.provider, s.model = True, "openai", "m"
        s.set_key("x" * 20)
        s.save()
        self.assertEqual(looks.engine(), (None, ""))                  # an outside AI does not read what people keep in the box…
        s.allow_cloud_docs = True
        s.save()
        self.assertEqual(looks.engine()[1], "outside")                # …unless the owner of the box allows it
        s.local_only, s.local_chat_model = True, "llava"
        s.save()
        cfg, where = looks.engine()
        self.assertEqual((where, cfg["model"], "127.0.0.1" in cfg["base_url"]), ("box", "llava", True))


class Albums(Base):
    def test_who_is_in_it_sees_it_and_nothing_else(self):
        c, l = self.as_(self.awa), self.as_(self.lamin)
        f, g = (self.send(c, photo(shift=i * 20), f"{i}.jpg", self.root(self.awa)) for i in (1, 2))
        a = self.P(c, "albums", {"title": "Tobaski", "ids": [str(f.pk)]})["album"]
        self.P(l, f"albums/{a['id']}", ok=404)
        self.P(c, f"albums/{a['id']}", {"do": "people", "people": [self.lamin.pk]})
        self.assertEqual([r[0] for r in self.P(l, f"albums/{a['id']}")["album"]["rows"]], [str(f.pk)])
        self.assertEqual(l.get(f"/api/v1/files/files/{f.pk}/content").status_code, 200)
        self.assertEqual(l.get(f"/api/v1/files/files/{g.pk}/content").status_code, 404)
        self.P(l, f"albums/{a['id']}", {"do": "name", "title": "Mine now"}, 403)
        place = self.P(l, f"albums/{a['id']}", {"do": "place"})["folder"]
        mine = self.send(l, photo((200, 40, 40)), "l.jpg", place)
        self.assertEqual(self.P(c, f"albums/{a['id']}")["album"]["n"], 2)
        own = self.send(l, photo((20, 140, 40)), "own.jpg", self.root(self.lamin))
        self.assertEqual(self.P(l, f"albums/{a['id']}", {"do": "add", "ids": [str(own.pk)]})["album"]["n"], 3)
        self.assertEqual(c.get(f"/api/v1/files/files/{own.pk}/content").status_code, 200)
        self.P(c, f"albums/{a['id']}", {"do": "people", "people": []})
        self.P(l, f"albums/{a['id']}", ok=404)
        self.assertEqual(l.get(f"/api/v1/files/files/{f.pk}/content").status_code, 404)
        self.assertEqual(l.get(f"/api/v1/files/files/{mine.pk}/content").status_code, 404)

    def test_what_was_shared_before_stays_shared(self):
        c, l = self.as_(self.awa), self.as_(self.lamin)
        f = self.send(c, photo(), "a.jpg", self.root(self.awa))
        FileAccess.objects.create(file=f, user=self.lamin, level="view", by=self.awa)
        a = self.P(c, "albums", {"title": "A", "ids": [str(f.pk)]})["album"]
        self.P(c, f"albums/{a['id']}", {"do": "people", "people": [self.lamin.pk]})
        self.P(c, f"albums/{a['id']}", {"do": "delete"})
        self.assertEqual(l.get(f"/api/v1/files/files/{f.pk}/content").status_code, 200)
        self.assertTrue(File.objects.filter(pk=f.pk, trashed_at=None).exists())

    def test_nobody_gives_on_what_is_not_theirs(self):
        c, l = self.as_(self.awa), self.as_(self.lamin)
        f = self.send(c, photo(), "a.jpg", self.root(self.awa))
        FileAccess.objects.create(file=f, user=self.lamin, level="view", by=self.awa)
        a = self.P(l, "albums", {"title": "Borrowed", "ids": [str(f.pk)]})["album"]
        third = self.third()
        self.P(l, f"albums/{a['id']}", {"do": "people", "people": [third.pk]})
        self.assertEqual(self.as_(third).get(f"/api/v1/files/files/{f.pk}/content").status_code, 404)
        self.assertEqual(self.P(self.as_(third), f"albums/{a['id']}")["album"]["n"], 0)

    def third(self):
        from django.contrib.auth import get_user_model
        from apps.files.models import Member
        u = get_user_model().objects.create_user("fatou", password="x-Long-pass-1")
        Member.objects.create(user=u)
        return u

    def test_guests_bring_their_photos(self):
        c = self.as_(self.awa)
        a = self.P(c, "albums", {"title": "Wedding"})["album"]
        a = self.P(c, f"albums/{a['id']}", {"do": "party", "on": True, "days": 2})["album"]
        path = "/f/" + a["party"].split("/f/")[1]
        self.assertEqual(Client().get(path).status_code, 200)
        self.P(c, f"albums/{a['id']}", {"do": "party", "on": False})
        self.assertNotEqual(Client().get(path).status_code, 200)
        self.assertEqual(self.P(c, f"albums/{a['id']}")["album"]["party"], "")
        self.assertEqual(Album.objects.count(), 1)


class Signing(Base):
    def png(self):
        im = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
        ImageDraw.Draw(im).line([10, 80, 120, 20, 280, 70], fill=(10, 20, 90, 255), width=6)
        b = io.BytesIO()
        im.save(b, "PNG")
        return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()

    def test_sign_it_oneself_in_one_go(self):
        c = self.as_(self.awa)
        f = self.send(c, sample_pdf(), "lease.pdf", self.root(self.awa))
        spot = [{"kind": "signature", "page": 1, "x": .5, "y": .8, "w": .3, "h": .08}]
        self.assertIn("agree", self.P(c, "sign", {"file": str(f.pk), "fields": spot, "signature": self.png()}, 400)["error"])
        d = self.P(c, "sign", {"file": str(f.pk), "fields": spot, "signature": self.png(), "consent": True})
        self.assertEqual(d["status"], "completed")
        self.assertIn("signed", d["file"]["name"])
        self.P(self.as_(self.lamin), "sign", {"file": str(f.pk), "fields": spot, "signature": self.png(), "consent": True}, 404)

    def test_ask_somebody_who_then_signs_on_the_phone(self):
        c, l = self.as_(self.awa), self.as_(self.lamin)
        f = self.send(c, sample_pdf(), "lease.pdf", self.root(self.awa))
        d = self.P(c, "sign", {"file": str(f.pk), "people": [{"key": "a", "name": "Lamin", "user": self.lamin.pk}], "fields": [{"signer": "a", "kind": "signature", "page": 2, "x": .1, "y": .8, "w": .3, "h": .08}]})
        self.assertEqual(d["status"], "sent")
        w = self.P(l, "desk")["sign"]
        self.assertEqual([x["title"] for x in w], ["lease"])
        self.P(c, f"paper/{w[0]['token']}", ok=404)                       # for Lamin, not for who sent it
        p = self.P(l, f"paper/{w[0]['token']}")
        self.assertEqual((p["state"], len(p["fields"]), len(p["pages"])), ("open", 1, 2))
        self.assertEqual(l.get(p["pdf"]).status_code, 200)
        l.get(f"/f/sign/{w[0]['token']}/")                                 # opened in the browser and laid aside: it still waits
        self.assertEqual(len(self.P(l, "desk")["sign"]), 1)
        self.assertTrue(self.J(l, f"/f/sign/{w[0]['token']}/sign/", {"consent": True, "signature": self.png(), "values": {}})["completed"])
        self.assertEqual(self.P(l, "desk")["sign"], [])
        self.assertEqual(self.P(c, "desk")["sent"][0]["status"], "completed")

    def test_a_request_says_on_its_card_what_it_is_about(self):
        from unittest import mock

        from apps.flows import engine, ready
        from apps.flows.models import Colleague, Flow, FlowVersion
        Colleague.objects.update_or_create(user=self.lamin, defaults={"boss": self.awa})
        steps = [ready.yes("m", "Manager decides", ["boss"], "ok"), ready.end("ok", "OK", "approved", "Go."), ready.end("no", "No", "rejected", "{reason}")]
        d = {"title": "Buying", "about": "", "form": [ready.q("what", "short", "What?"), ready.q("amount", "number", "How much?"), ready.q("why", "long", "Why?")], "first": "m", "steps": steps}
        with mock.patch.dict(ready.READY, {"t": ("bi-x", "#0f766e", d)}):
            fl = ready.make("t", self.awa)
        engine.publish(fl, self.awa)
        self.assertTrue(Flow.objects.exists() and FlowVersion.objects.exists())
        engine.start(fl, {"what": "A freezer", "amount": 48000}, self.lamin, None, "http://box")
        t = self.P(self.as_(self.awa), "desk")["todo"]
        self.assertEqual(len(t), 1)
        self.assertEqual([x[0] for x in t[0]["facts"]], ["What?", "How much?"])         # what was not filled in is not there
        self.assertEqual(t[0]["facts"][0][1], "A freezer")
        self.assertEqual(self.P(self.as_(self.lamin), "desk")["todo"], [])


class Protect(Base):
    def test_warnings_count_when_an_admin_agrees(self):
        c, boss = self.as_(self.lamin), self.as_(self.boss)
        self.assertIsNone(self.P(c, "protect")["shield"])
        for bad in ("google.com", "nonsense", "http://x.example", "*.example.com", "a b.com", "192.168.1.1"):
            self.P(c, "protect", {"name": bad}, 400)
        d = self.P(c, "protect", {"name": "Evil.Example.com.", "why": "fake bank"})
        self.assertEqual((d["names"], d["wait"], d["mine"]), ([], [], 1))
        w = self.P(boss, "protect")["wait"]
        self.assertEqual((w[0]["name"], w[0]["why"]), ("evil.example.com", "fake bank"))
        self.P(c, "protect", {"id": w[0]["id"], "do": "yes"}, 400)
        self.assertEqual(self.P(boss, "protect", {"id": w[0]["id"], "do": "yes"})["names"], ["evil.example.com"])
        self.assertEqual(self.P(c, "protect")["names"], ["evil.example.com"])
        self.P(boss, "protect", {"id": w[0]["id"], "do": "no"})
        self.assertEqual(self.P(c, "protect")["names"], [])
        self.assertEqual(self.P(boss, "protect", {"name": "worse.example.org"})["names"], ["worse.example.org"])

    def test_what_the_shield_saw_is_for_admins(self):
        from apps.core.models import Module
        from apps.security.models import Incident
        Module.objects.update_or_create(key="security", defaults={"enabled": True})
        cache.clear()
        Incident.objects.create(title="Port scan", severity=2, key="x")
        s = self.P(self.as_(self.boss), "protect")["shield"]
        self.assertEqual((s["open"], s["rows"][0]["title"]), (1, "Port scan"))

    def test_the_profile_is_open_and_whole(self):
        import plistlib
        r = Client().get("/pocket/protect.mobileconfig")
        self.assertEqual(r.headers["Content-Type"], "application/x-apple-aspen-config")
        d = plistlib.loads(r.content)
        self.assertEqual(d["PayloadContent"][0]["DNSSettings"]["ServerURL"], "https://dns.quad9.net/dns-query")
        self.assertEqual(Client().get("/pocket/protect/").status_code, 302)
        self.assertContains(self.as_(self.lamin).get("/pocket/protect/"), "links.js")


class Pages(Base):
    def test_the_pages(self):
        self.assertEqual(Client().get("/pocket/").status_code, 200)
        self.assertEqual(Client().get("/pocket/photos/").status_code, 302)
        self.assertEqual(Client().get("/pocket/photos.apk").status_code, 404)
        self.assertEqual(Client().get("/api/v1/pocket/hello").status_code, 401)
        c = self.as_(self.awa)
        for w in ("photos", "files"):
            self.assertContains(c.get(f"/pocket/{w}/"), f"pocket/{w}.js")
            self.assertEqual(c.get(f"/pocket/{w}/manifest.webmanifest").json()["start_url"], f"/pocket/{w}/")
            self.assertEqual(c.get(f"/pocket/{w}/worker.js").status_code, 200)
        self.assertEqual(c.get("/pocket/other/").status_code, 404)
        self.assertEqual(self.P(c, "hello")["user"]["username"], self.awa.username)

    def test_an_email_address_works_as_the_name(self):
        self.awa.email = "Awa@Kairaba.gm"
        self.awa.set_password("Str0ng-pass!")
        self.awa.save()
        go = lambda n: Client().post("/api/v1/desktop/login", json.dumps({"username": n, "password": "Str0ng-pass!"}), content_type="application/json").status_code   # noqa: E731
        self.assertEqual(go("awa@kairaba.gm"), 200)
        self.assertEqual(Client().post("/login/", {"username": "awa@kairaba.gm", "password": "Str0ng-pass!"}).status_code, 302)
        self.lamin.email = "awa@kairaba.gm"                     # two people with one address: then it is nobody's name
        self.lamin.save()
        self.assertEqual(go("awa@kairaba.gm"), 401)

    def test_a_phone_stays_signed_in(self):
        c = Client(HTTP_USER_AGENT="EHS-Photos/1.0 (Android 14)")
        t = self.J(c, "/api/v1/desktop/login", {"username": self.awa.username, "password": "pw-pw-pw-pw"})
        c.get(t["enter"])
        self.assertGreater(c.session.get_expiry_age(), 300 * 86400)
