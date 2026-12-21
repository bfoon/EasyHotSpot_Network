"""Community emergency (SOS): phones on the Wi-Fi join the app, the panic button, who sees what, answers, voice notes
(made playable, sent everywhere, deleted after 24 hours), the Talk app, partner sites, the login page, the board."""
import datetime
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.hotspot.models import Plan, Session, Voucher
from apps.network.models import Network
from apps.panic.models import Alert, SosDevice, SosSettings, VoiceNote
from apps.panic.services import core, portal, voice

MACS = {"10.5.0.20": "aa:bb:cc:00:00:20", "10.5.0.21": "aa:bb:cc:00:00:21", "10.5.0.22": "aa:bb:cc:00:00:22",
        "10.6.0.30": "aa:bb:cc:00:00:30", "192.168.88.40": "aa:bb:cc:00:00:40"}
U = get_user_model()


def on(*keys):
    for k in keys:
        Module.objects.update_or_create(key=k, defaults={"enabled": True})
    invalidate()


def recording(seconds=2, fmt="webm"):
    """A real phone-like recording (Opus in WebM, as Android Chrome makes)."""
    out = tempfile.mktemp(suffix="." + fmt)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:a", "libopus" if fmt == "webm" else "aac", out], check=True, timeout=60)
    with open(out, "rb") as fh:
        data = fh.read()
    os.remove(out)
    return data


class Base(TestCase):
    def setUp(self):
        cache.clear()
        core._nets["at"] = 0
        on("panic", "hotspot")
        self.tmp = tempfile.mkdtemp()
        self.dirs = override_settings(DATA_DIR=Path(self.tmp), MEDIA_ROOT=Path(self.tmp) / "media")
        self.dirs.enable()
        self.market = Network.objects.create(name="Market", iface="br-hs", cidr="10.5.0.1/22", zone="hotspot")
        self.school = Network.objects.create(name="School", iface="br-sc", cidr="10.6.0.1/24", zone="hotspot")
        self.office = Network.objects.create(name="Office", iface="br-lan", cidr="192.168.88.1/24", zone="lan")
        p = mock.patch("apps.hotspot.services.auth.mac_for_ip", side_effect=lambda ip: MACS.get(ip, ""))
        p.start()
        self.addCleanup(p.stop)
        n = mock.patch("apps.monitoring.services.notify")
        self.notify = n.start()
        self.addCleanup(n.stop)
        self.boss = U.objects.create_superuser("boss", "", "pw-boss-12345")
        SosSettings.get()                                  # so that .objects.update() in the tests has a row
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.dirs.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)
        invalidate()

    def phone(self, ip, name=None, token=""):
        body = {"secure": False}
        if name is not None:
            body["name"] = name
        h = {"HTTP_AUTHORIZATION": f"Sos {token}"} if token else {}
        r = self.client.post("/sos/api/hello", json.dumps(body), content_type="application/json", REMOTE_ADDR=ip, **h)
        return r

    def join(self, ip, name=None):
        r = self.phone(ip, name)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["token"]

    def call(self, token, path, data=None, ip="10.5.0.20", method="post"):
        h = {"HTTP_AUTHORIZATION": f"Sos {token}", "REMOTE_ADDR": ip}
        if method == "get":
            return self.client.get(path, **h)
        return self.client.post(path, json.dumps(data or {}), content_type="application/json", **h)


class JoinTests(Base):
    def test_only_from_the_box_networks(self):
        r = self.phone("203.0.113.9")                      # through a port forward, from the internet
        self.assertEqual(r.status_code, 403)
        self.assertIn("Wi-Fi", r.json()["error"])
        d = self.phone("10.5.0.20", "Awa").json()
        self.assertTrue(d["token"])
        self.assertEqual(d["info"]["area"], "My Hotspot")
        self.assertEqual([c["number"] for c in d["info"]["contacts"]], ["117", "116", "118"])   # The Gambia (GMD)
        self.assertEqual(d["info"]["me"]["network"], "Market")
        self.assertFalse(d["info"]["me"]["signed"])        # a customer without a voucher: still in
        dev = SosDevice.objects.get()
        self.assertEqual((dev.mac, dev.name, dev.network, dev.ip), ("aa:bb:cc:00:00:20", "Awa", self.market, "10.5.0.20"))
        # the same phone after its storage was cleared: known by its MAC, a fresh token
        d2 = self.phone("10.5.0.20").json()
        self.assertNotEqual(d2["token"], d["token"])
        self.assertEqual(SosDevice.objects.count(), 1)
        self.assertEqual(self.call(d["token"], "/sos/api/feed", method="get").status_code, 401)
        self.assertEqual(self.call(d2["token"], "/sos/api/feed", method="get").status_code, 200)
        # office computers count as "signed": staff and their PCs
        self.join("192.168.88.40", "Reception")
        self.assertTrue(SosDevice.objects.get(mac="aa:bb:cc:00:00:40").signed)

    def test_the_page_and_its_files(self):
        r = self.client.get("/sos/", REMOTE_ADDR="10.5.0.20")
        self.assertContains(r, "Hold for help")
        self.assertContains(r, "/sos/manifest.webmanifest")
        m = self.client.get("/sos/manifest.webmanifest").json()
        self.assertEqual((m["start_url"], m["display"]), ("/sos/", "standalone"))
        sw = self.client.get("/sos/sw.js")
        self.assertEqual(sw["Service-Worker-Allowed"], "/sos/")
        self.assertIn(b"notificationclick", sw.content)
        self.assertEqual(self.client.get("/sos/pulse").json()["a"], 0)
        Module.objects.filter(key="panic").update(enabled=False)
        invalidate()
        self.assertEqual(self.client.get("/sos/", REMOTE_ADDR="10.5.0.20").status_code, 404)


class PanicTests(Base):
    def test_a_panic_reaches_every_phone(self):
        awa = self.join("10.5.0.20", "Awa")
        musa = self.join("10.5.0.21", "Musa")
        nurse = self.join("10.5.0.22", "Nurse Binta")
        SosDevice.objects.filter(name="Nurse Binta").update(responder=True)
        v0 = core.pulse()["v"]
        time.sleep(0.002)
        r = self.call(awa, "/sos/api/panic", {"kind": "help"})
        self.assertEqual(r.status_code, 201)
        a = Alert.objects.get()
        self.assertEqual((a.kind, a.level, a.status, a.sender, a.network, a.title), ("help", "emergency", "active", "Awa",
                                                                                 self.market, "Help needed — Awa"))
        with open(core.pulse_path()) as fh:                # nginx answers phones from this file
            p = json.load(fh)
        self.assertGreater(p["v"], v0)
        self.assertEqual(p["a"], 1)
        self.notify.assert_called_once()
        self.assertEqual(self.notify.call_args[0][:2], ("critical", "panic"))
        # the sender adds what and where (and the GPS spot once the phone has it)
        self.call(awa, f"/sos/api/alerts/{a.pk}", {"action": "update", "kind": "medical", "place": "Behind the fish market",
                                                     "lat": 13.4549, "lon": -16.5790, "accuracy": 12})
        a.refresh_from_db()
        self.assertEqual((a.kind, a.place, a.lat, a.accuracy, a.title), ("medical", "Behind the fish market", 13.4549, 12,
                                                                         "Medical emergency — Awa"))
        # pressing again: the same alert, not a second one
        r = self.call(awa, "/sos/api/panic", {"kind": "medical"})
        self.assertEqual((r.status_code, r.json()["new"]), (200, False))
        self.assertEqual(Alert.objects.count(), 1)
        # what others see: the place for everyone, the exact spot and phone for responders
        f = self.call(musa, "/sos/api/feed", ip="10.5.0.21", method="get").json()
        seen = f["alerts"][0]
        self.assertEqual((seen["title"], seen["place"], seen["has_spot"], seen["mine"]),
                         ("Medical emergency — Awa", "Behind the fish market", True, False))
        self.assertNotIn("lat", seen)
        g = self.call(nurse, "/sos/api/feed", ip="10.5.0.22", method="get").json()["alerts"][0]
        self.assertEqual((g["lat"], g["lon"]), (13.4549, -16.579))
        self.assertTrue(self.call(awa, "/sos/api/feed", method="get").json()["alerts"][0]["mine"])
        # answers
        self.call(musa, f"/sos/api/alerts/{a.pk}", {"action": "seen"}, ip="10.5.0.21")
        self.call(nurse, f"/sos/api/alerts/{a.pk}", {"action": "coming"}, ip="10.5.0.22")
        self.call(nurse, f"/sos/api/alerts/{a.pk}", {"action": "coming"}, ip="10.5.0.22")   # one state per phone
        mine = self.call(awa, "/sos/api/feed", method="get").json()["alerts"][0]
        self.assertEqual((mine["counts"]["coming"], mine["counts"]["seen"]), (1, 1))
        # only the sender changes or cancels it
        r = self.call(musa, f"/sos/api/alerts/{a.pk}", {"action": "cancel"}, ip="10.5.0.21")
        self.assertEqual(r.status_code, 403)
        self.call(awa, f"/sos/api/alerts/{a.pk}", {"action": "cancel"})
        a.refresh_from_db()
        self.assertEqual((a.status, a.ended_by), ("false", "Awa"))

    def test_limits_and_misuse(self):
        t = self.join("10.5.0.20")
        for i in range(3):
            a = Alert.objects.get(pk=self.call(t, "/sos/api/panic").json()["alert"]["id"])
            core.end(a, "test", "false")
        r = self.call(t, "/sos/api/panic")
        self.assertEqual(r.status_code, 403)
        self.assertIn("call the numbers", r.json()["error"])
        b = self.join("10.5.0.21")
        SosDevice.objects.filter(mac="aa:bb:cc:00:00:21").update(blocked=True)
        self.assertEqual(self.call(b, "/sos/api/panic", ip="10.5.0.21").status_code, 403)
        self.assertEqual(self.call(b, "/sos/api/feed", ip="10.5.0.21", method="get").status_code, 200)   # still listens
        # only people with a voucher, when the owner wants it so
        SosSettings.objects.update(who="signed")
        c = self.join("10.5.0.22")
        r = self.call(c, "/sos/api/panic", ip="10.5.0.22")
        self.assertIn("voucher", r.json()["error"])
        plan = Plan.objects.create(name="Day", price=10)
        v = Voucher.objects.create(code="12345678", plan=plan)
        Session.objects.create(voucher=v, ip="10.5.0.22", mac="aa:bb:cc:00:00:22", status="active")
        self.phone("10.5.0.22", token=c)                   # the app's next hello notices the login
        self.assertEqual(self.call(c, "/sos/api/panic", ip="10.5.0.22").status_code, 201)

    def test_one_network_only(self):
        SosSettings.objects.update(scope="network")
        market = self.join("10.5.0.20")
        school = self.join("10.6.0.30")
        self.call(market, "/sos/api/panic")
        self.assertEqual(len(self.call(market, "/sos/api/feed", method="get").json()["alerts"]), 1)
        self.assertEqual(self.call(school, "/sos/api/feed", ip="10.6.0.30", method="get").json()["alerts"], [])
        core.official(self.boss, "Water cut at the school", level="info", network=self.school)
        self.assertEqual(len(self.call(school, "/sos/api/feed", ip="10.6.0.30", method="get").json()["alerts"]), 1)
        self.assertEqual(len(self.call(market, "/sos/api/feed", method="get").json()["alerts"]), 1)

    def test_old_alerts_end_and_spots_are_forgotten(self):
        t = self.join("10.5.0.20")
        self.call(t, "/sos/api/panic", {"lat": 13.45, "lon": -16.57})
        a = Alert.objects.get()
        self.assertEqual(a.lat, 13.45)
        Alert.objects.update(created=timezone.now() - datetime.timedelta(hours=25))
        self.assertEqual(core.auto_end(), 1)
        voice.purge()
        a.refresh_from_db()
        self.assertEqual((a.status, a.lat, a.spot_cleared), ("ended", None, True))
        Alert.objects.update(created=timezone.now() - datetime.timedelta(days=31))
        voice.purge()
        self.assertFalse(Alert.objects.exists())


class VoiceTests(Base):
    def setUp(self):
        super().setUp()
        on("talk")
        from apps.talk.models import TalkUser
        self.fatou = TalkUser.objects.create(number="3001", name="Fatou", kind="guest", mac="aa:bb:cc:00:00:99",
                                             last_seen=timezone.now())
        self.old = TalkUser.objects.create(number="3002", name="Gone", kind="guest", mac="aa:bb:cc:00:00:98",
                                           last_seen=timezone.now() - datetime.timedelta(days=3))

    def send(self, token, data, name="voice.webm", mime="audio/webm", ip="10.5.0.20", alert=""):
        f = SimpleUploadedFile(name, data, content_type=mime)
        return self.client.post("/sos/api/voice", {"audio": f, "seconds": "2", "alert": alert}, REMOTE_ADDR=ip,
                                HTTP_AUTHORIZATION=f"Sos {token}")

    def test_a_voice_note_to_everyone_then_gone(self):
        from apps.talk.models import Message
        t = self.join("10.5.0.20", "Awa")
        other = self.join("10.5.0.21", "Musa")
        r = self.send(t, recording(2))
        self.assertEqual(r.status_code, 201, r.content)
        v = VoiceNote.objects.get()
        self.assertEqual((v.mime, v.sender), ("audio/mpeg", "Awa"))   # one format every phone plays
        self.assertIn(v.seconds, (2, 3))
        self.assertTrue(os.path.exists(voice.path_of(v)))
        self.assertFalse([n for n in os.listdir(voice.folder()) if ".in." in n])   # the recording itself is not kept
        self.assertAlmostEqual((v.expires_at - v.created).total_seconds(), 86400, delta=5)
        f = self.call(other, "/sos/api/feed", ip="10.5.0.21", method="get").json()
        url = f["voice"][0]["url"]
        self.assertTrue(url.startswith(f"/sos/api/voice/{v.pk}?t="))
        got = self.client.get(url, REMOTE_ADDR="10.5.0.21")
        self.assertEqual(got.status_code, 200)
        self.assertEqual(b"".join(got.streaming_content)[:3], b"ID3")
        self.assertEqual(self.client.get(f"/sos/api/voice/{v.pk}").status_code, 404)   # no token: nothing
        # into the Talk app of everyone seen today
        m = Message.objects.get(kind="voice")
        self.assertEqual((m.to, m.sender, m.mime), ("3001", "100", "audio/mpeg"))
        v.refresh_from_db()
        self.assertEqual(v.talk_ids, [str(m.pk)])
        talk_file = os.path.join(__import__("apps.talk.messaging", fromlist=["x"]).media_root(), m.file)
        self.assertTrue(os.path.exists(talk_file))
        # 24 hours later: never served, then deleted everywhere
        VoiceNote.objects.update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
        self.assertEqual(self.client.get(url, REMOTE_ADDR="10.5.0.21").status_code, 404)
        self.assertEqual(voice.purge()["voice"], 1)
        self.assertFalse(VoiceNote.objects.exists())
        self.assertFalse(os.path.exists(voice.path_of(v)))
        self.assertFalse(Message.objects.filter(kind="voice").exists())
        self.assertFalse(os.path.exists(talk_file))

    def test_iphone_recordings_and_bad_files(self):
        t = self.join("10.5.0.20")
        self.assertEqual(self.send(t, recording(1, "m4a"), "voice.m4a", "audio/mp4").status_code, 201)
        self.assertEqual(VoiceNote.objects.get().mime, "audio/mpeg")
        r = self.send(t, b"x" * 50)
        self.assertIn("empty", r.json()["error"])
        r = self.send(t, b"%PDF-1.7" + b"x" * 500, "doc.pdf", "application/pdf")
        self.assertIn("not a sound", r.json()["error"])
        # no ffmpeg on the box: kept as recorded
        with mock.patch("shutil.which", return_value=None):
            self.send(t, recording(1), alert="not-a-uuid")
        self.assertEqual(VoiceNote.objects.order_by("-created").first().mime, "audio/webm")

    def test_the_panic_in_the_talk_app(self):
        from apps.talk.models import Message
        t = self.join("10.5.0.20", "Awa")
        self.call(t, "/sos/api/panic", {"kind": "fire"})
        m = Message.objects.get(kind="text")
        self.assertEqual((m.to, m.sender), ("3001", "100"))
        self.assertIn("🚨 EMERGENCY", m.text)
        self.assertIn("/sos/", m.text)
        self.assertEqual(Alert.objects.get().talk_ids, [str(m.pk)])
        self.assertFalse(Message.objects.filter(to="3002").exists())   # not seen in a day: not sent
        SosSettings.objects.update(talk=False)
        core.official(self.boss, "Flood warning")
        self.assertEqual(Message.objects.count(), 1)


class StaffTests(Base):
    def test_official_alerts_check_in_and_all_clear(self):
        a1 = self.join("10.5.0.20", "Awa")
        a2 = self.join("10.5.0.21", "Musa")
        c = self.client
        c.force_login(self.boss)
        r = c.post("/panic/", {"action": "official", "level": "warning", "kind": "flood",
                               "title": "Flood warning: leave the river side", "text": "Go to the school on the hill."})
        self.assertEqual(r.status_code, 302)
        a = Alert.objects.get(kind="flood")
        self.assertEqual((a.source, a.level, a.by), ("staff", "warning", self.boss))
        c.post("/panic/", {"action": "checkin"})
        chk = Alert.objects.get(kind="checkin")
        self.call(a1, f"/sos/api/alerts/{chk.pk}", {"action": "safe"})
        self.call(a2, f"/sos/api/alerts/{chk.pk}", {"action": "need"}, ip="10.5.0.21")
        st = c.get("/panic/state/").json()
        row = next(x for x in st["alerts"] if x["kind"] == "checkin")
        self.assertEqual((row["counts"]["safe"], row["counts"]["need"], row["who"]["need"]), (1, 1, ["Musa"]))
        r = c.post("/panic/", {"action": "clear"}, HTTP_ACCEPT="application/json")
        self.assertTrue(r.json()["ok"])
        self.assertEqual(Alert.objects.filter(status="active").exclude(kind="clear").count(), 0)
        self.assertEqual(Alert.objects.get(kind="clear").title, "All clear")

    def test_the_staff_answer_a_panic(self):
        t = self.join("10.5.0.20", "Awa")
        self.call(t, "/sos/api/panic")
        a = Alert.objects.get()
        c = self.client
        c.force_login(self.boss)
        page = c.get("/panic/")
        self.assertContains(page, "Emergency board")
        self.assertContains(page, "Help needed")                       # (drawn by the page's script from this)
        self.assertEqual(c.get("/panic/state/").json()["alerts"][0]["title"], "Help needed — Awa")
        c.post("/panic/", {"action": "coming", "id": a.pk})
        c.post("/panic/", {"action": "note", "id": a.pk, "text": "Bring the first aid kit"})
        f = SimpleUploadedFile("staff.webm", recording(1), content_type="audio/webm")
        r = c.post("/panic/", {"action": "voice", "id": a.pk, "audio": f, "seconds": 1}, HTTP_ACCEPT="application/json")
        self.assertTrue(r.json()["ok"], r.content)
        v = VoiceNote.objects.get()
        self.assertEqual((v.alert, v.sender), (a, "boss (staff)"))
        mine = self.call(t, "/sos/api/feed", method="get").json()
        self.assertEqual(mine["alerts"][0]["counts"]["coming"], 1)
        self.assertEqual(mine["voice"][0]["from"], "boss (staff)")
        c.post("/panic/", {"action": "handled", "id": a.pk})
        a.refresh_from_db()
        self.assertEqual(a.status, "handled")
        c.post("/panic/", {"action": "ended", "id": a.pk})
        a.refresh_from_db()
        self.assertEqual((a.status, a.ended_by), ("ended", "boss"))

    def test_phones_settings_poster_screen(self):
        self.join("10.5.0.20", "Awa")
        d = SosDevice.objects.get()
        c = self.client
        c.force_login(self.boss)
        self.assertContains(c.get("/panic/phones/"), "Awa")
        c.post("/panic/phones/", {"id": d.pk, "action": "responder"})
        d.refresh_from_db()
        self.assertTrue(d.responder)
        r = c.post("/panic/settings/", {"title": "Kololi SOS", "area": "Kololi market", "who": "anyone", "scope": "box",
                                        "exact_to": "responders", "hold_seconds": 3, "limit": 3, "auto_end_min": 60,
                                        "voice_seconds": 45, "keep_days": 30, "talk": "on", "portal": "on",
                                        "notify_admins": "on", "accept_partners": "on",
                                        "contacts_text": "Police, 117\nFire & rescue, 118\nMarket chief, +220 700 1234",
                                        "places_text": "Main gate\nMosque", "instructions": "Meeting point: the football field"})
        self.assertEqual(r.status_code, 302)
        s = SosSettings.get()
        self.assertEqual(s.contacts[2], {"name": "Market chief", "number": "+220 700 1234"})
        self.assertEqual((s.places, s.hold_seconds), (["Main gate", "Mosque"], 3))
        bad = c.post("/panic/settings/", {"title": "x", "who": "anyone", "scope": "box", "exact_to": "responders",
                                          "hold_seconds": 2, "limit": 3, "auto_end_min": 60, "voice_seconds": 60,
                                          "keep_days": 30, "contacts_text": "Police without a number"})
        self.assertEqual(bad.status_code, 400)
        poster = c.get("/panic/poster/")
        self.assertContains(poster, "<svg")
        self.assertContains(poster, "http://login.hotspot/sos/")
        self.assertContains(poster, "Meeting point: the football field")
        self.assertEqual(c.get("/panic/screen/").status_code, 200)
        c.logout()
        self.assertNotEqual(c.get("/panic/").status_code, 200)
        self.assertEqual(c.get(f"/sos/screen/{s.screen_key}/").status_code, 200)        # the TV: its secret link
        self.assertEqual(c.get("/sos/screen/wrong/").status_code, 404)
        st = c.get(f"/sos/screen/{s.screen_key}/?format=json").json()
        self.assertIn("alerts", st)

    def test_who_may_open_the_board(self):
        op = U.objects.create_user("ali", password="pw-ali-123456")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertEqual(self.client.get("/panic/").status_code, 200)        # the reception answers emergencies
        self.assertEqual(self.client.get("/panic/settings/").status_code, 403)


class PortalTests(Base):
    def test_the_login_page_and_designs(self):
        r = self.client.get("/portal/", REMOTE_ADDR="10.5.0.20")
        self.assertContains(r, "Emergency? Get help")
        self.assertNotContains(r, "Tap for details")
        t = self.join("10.5.0.20", "Awa")
        self.call(t, "/sos/api/panic", {"kind": "fire"})
        a = Alert.objects.get()
        core.update(SosDevice.objects.get(), a, kind="fire", place="Main gate")
        r = self.client.get("/portal/", REMOTE_ADDR="10.5.0.21")
        self.assertContains(r, "Fire — Awa")
        self.assertContains(r, "Tap for details and to answer")
        html = portal.with_sos("<html><body><form>login</form></body></html>", portal.for_portal("10.5.0.21"))
        self.assertIn("Fire — Awa", html)
        self.assertLess(html.index("SOS</a>"), html.index("</body>"))
        cap = json.loads(self.client.get("/portal/api/captive", REMOTE_ADDR="10.5.0.21").content)
        self.assertEqual(cap["venue-info-url"], "http://login.hotspot/sos/")
        SosSettings.objects.update(portal=False)
        self.assertNotContains(self.client.get("/portal/", REMOTE_ADDR="10.5.0.21"), "Emergency? Get help")
        self.assertEqual(portal.with_sos("<body></body>", portal.for_portal("10.5.0.21")), "<body></body>")


class PartnerTests(Base):
    def setUp(self):
        super().setUp()
        on("team")
        from apps.team.models import Peer
        self.peer = Peer.objects.create(name="Serrekunda branch", kind="partner", node_id="p" * 32, url="http://10.0.0.9",
                                        status="online", last_seen=timezone.now())
        self.peer.key = "k" * 40
        self.peer.save()

    def signed(self, payload):
        from apps.team import wire
        path = wire.PREFIX + "sos/alert"
        body = wire.fernet(self.peer.key).encrypt(json.dumps(payload).encode())
        ts = str(int(time.time()))
        r = self.client.post(path, data=body, content_type="application/octet-stream", HTTP_X_EHS_NODE=self.peer.node_id,
                             HTTP_X_EHS_TIME=ts, HTTP_X_EHS_SIGN=wire.sign(self.peer.key, path, ts, body))
        return json.loads(wire.fernet(self.peer.key).decrypt(r.content))

    def test_alerts_between_sites(self):
        got = self.signed({"id": "abc123", "kind": "fire", "level": "emergency", "title": "Fire — Lamin",
                           "place": "Westfield junction", "area": "Serrekunda market"})
        self.assertTrue(got["ok"])
        a = Alert.objects.get()
        self.assertEqual((a.source, a.partner, a.kind, a.status), ("partner", "Serrekunda market", "fire", "active"))
        t = self.join("10.5.0.20")
        self.assertEqual(self.call(t, "/sos/api/feed", method="get").json()["alerts"][0]["partner"], "Serrekunda market")
        self.signed({"id": "abc123", "status": "ended", "title": "Fire — Lamin"})
        a.refresh_from_db()
        self.assertEqual(a.status, "ended")
        SosSettings.objects.update(accept_partners=False)
        self.assertFalse(self.signed({"id": "x2", "title": "Other"})["ok"])
        # this box's panics go to partners only when the owner says so
        with mock.patch("apps.team.wire.call", return_value={"ok": True}) as call:
            self.call(t, "/sos/api/panic")
            call.assert_not_called()
            SosSettings.objects.update(partners=True)
            core.end(Alert.objects.get(source="app"), "test", "false")
            b = self.join("10.5.0.21")
            self.call(b, "/sos/api/panic", ip="10.5.0.21")
        self.assertEqual(call.call_args[0][1], "sos/alert")
        self.assertEqual(call.call_args[0][2]["title"], "Help needed")


class TerminalTests(Base):
    def test_ehs_sos(self):
        from django.core.management import call_command
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "sos", "alert", "Fire at the market", "Leave by the north gate")
            call_command("ehs", "sos", "status")
            call_command("ehs", "sos", "clear")
            call_command("ehs", "sos", "purge")
        text = out.getvalue()
        self.assertIn("sent to every phone", text)
        self.assertIn("Fire at the market", text)
        self.assertIn("all clear", text)
        a = Alert.objects.get(title="Fire at the market")
        self.assertEqual((a.source, a.level, a.status), ("terminal", "emergency", "ended"))
