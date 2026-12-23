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
import unittest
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
    """A real phone-like recording (Opus in WebM, as Android Chrome makes). Needs ffmpeg, as the box has: a PC
    without it skips the test instead of failing it."""
    if not shutil.which("ffmpeg"):
        raise unittest.SkipTest("ffmpeg is not installed (every box has it: packaging/apt-packages.txt)")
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

    def test_phones_behind_a_mikrotik(self):
        """A router's customers arrive as the router (its hotspot masquerades them) — on the box's internet side, on no
        network of the box's: they are in, every phone is itself (never the router's MAC), the router names the place."""
        from apps.mikrotik.models import MikroTik
        core._routers["at"] = 0
        MikroTik.objects.create(name="Shop", host="172.20.0.9", radius_secret="s")
        MACS["172.20.0.9"] = "4c:5e:0c:00:00:09"            # what the box's ARP knows: the router itself
        self.addCleanup(MACS.pop, "172.20.0.9", None)
        a = self.phone("172.20.0.9", "Awa")
        self.assertEqual(a.status_code, 200, a.content)
        b = self.phone("172.20.0.9", "Musa")                # another phone, no token yet: a new phone, not Awa's
        self.assertEqual(b.status_code, 200, b.content)
        self.assertNotEqual(a.json()["token"], b.json()["token"])
        self.assertEqual(SosDevice.objects.count(), 2)
        self.assertEqual(set(SosDevice.objects.values_list("mac", flat=True)), {""})
        self.assertEqual(set(SosDevice.objects.values_list("network_name", flat=True)), {"Shop"})
        self.assertEqual(a.json()["info"]["me"]["network"], "Shop")
        self.assertEqual(self.call(a.json()["token"], "/sos/api/feed", method="get", ip="172.20.0.9").status_code, 200)
        self.assertEqual(self.call(b.json()["token"], "/sos/api/feed", method="get", ip="172.20.0.9").status_code, 200)
        r = self.call(a.json()["token"], "/sos/api/panic", {"kind": "help"}, ip="172.20.0.9")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Alert.objects.get().network_name, "Shop")
        # a router that routes its customers without NAT: known by the customer's hotspot session on it
        mt = MikroTik.objects.get()
        v = Voucher.objects.create(code="R1", plan=Plan.objects.create(name="1h", price=1, plan_type="uptime", minutes=60,
                                                                       validity_days=1))
        Session.objects.create(nas=mt, voucher=v, ip="10.77.0.23", mac="aa:bb:cc:00:77:23", status="active")
        d = self.phone("10.77.0.23", "Fatou")
        self.assertEqual(d.status_code, 200, d.content)
        self.assertTrue(d.json()["info"]["me"]["signed"])
        self.assertEqual(d.json()["info"]["me"]["network"], "Shop")
        self.assertEqual(self.phone("203.0.113.9").status_code, 403)        # the internet is still kept out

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
        # no ffmpeg on the box: kept as recorded (the clip is made first, while this PC's ffmpeg is still seen)
        clip = recording(1)
        with mock.patch("shutil.which", return_value=None):
            self.send(t, clip, alert="not-a-uuid")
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


def fake_apk(tag=b"v1"):
    """A tiny file shaped like an Android app: a zip with a manifest and code."""
    buf = io.BytesIO()
    import zipfile
    with zipfile.ZipFile(buf, "w") as z:                 # a fixed date: the same tag gives the same bytes, any second
        for name, data in (("AndroidManifest.xml", b"\x03\x00\x08\x00" + tag), ("classes.dex", b"dex\n035\x00" + tag),
                           ("res/raw/siren.wav", b"RIFF" + tag * 100)):
            z.writestr(zipfile.ZipInfo(name, date_time=(2026, 12, 1, 0, 0, 0)), data)
    return buf.getvalue()


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class PhoneAppTests(Base):
    """The EHS SOS app for Android: on the box (uploaded or from GitHub), downloaded by phones from /sos/app.apk."""
    ANDROID = "Mozilla/5.0 (Linux; Android 13; TECNO KI7) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"

    def upload(self, data, name="ehs-sos.apk"):
        self.client.force_login(self.boss)
        return self.client.post("/panic/settings/", {"action": "app_upload", "apk": SimpleUploadedFile(
            name, data, content_type="application/vnd.android.package-archive")})

    def test_upload_then_every_phone_gets_it_from_the_box(self):
        self.assertEqual(self.client.get("/sos/app.apk", REMOTE_ADDR="10.5.0.20").status_code, 404)
        self.assertNotContains(self.client.get("/sos/", HTTP_USER_AGENT=self.ANDROID, REMOTE_ADDR="10.5.0.20"),
                               "Get the SOS app")
        apk = fake_apk()
        r = self.upload(apk)
        self.assertRedirects(r, "/panic/settings/#app", fetch_redirect_response=False)
        self.client.logout()
        r = self.client.get("/sos/app.apk", REMOTE_ADDR="10.5.0.20")   # no login, no voucher
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/vnd.android.package-archive")
        self.assertIn('filename="ehs-sos.apk"', r["Content-Disposition"])
        self.assertEqual(b"".join(r.streaming_content), apk)
        # the web app offers it on Android — not inside the app itself, not on an iPhone
        self.assertContains(self.client.get("/sos/", HTTP_USER_AGENT=self.ANDROID, REMOTE_ADDR="10.5.0.20"),
                            "Get the SOS app")
        self.assertNotContains(self.client.get("/sos/", HTTP_USER_AGENT="EHS-SOS/1.0 (Android 13)", REMOTE_ADDR="10.5.0.20"),
                               "Get the SOS app")
        self.assertNotContains(self.client.get("/sos/", HTTP_USER_AGENT="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)",
                                               REMOTE_ADDR="10.5.0.20"), 'class="getapp"')
        # the login page and the poster
        self.assertContains(self.client.get("/portal/", REMOTE_ADDR="10.5.0.20"), "Get the SOS app for Android")
        self.client.force_login(self.boss)
        poster = self.client.get("/panic/poster/")
        self.assertContains(poster, "Android: get the SOS app")
        self.assertContains(poster, "/sos/app.apk")
        page = self.client.get("/panic/settings/")
        self.assertContains(page, "On the box")
        self.assertContains(page, "uploaded")
        self.assertContains(self.client.get("/panic/"), 'href="/sos/app.apk"')

    def test_only_an_android_app_is_accepted(self):
        self.upload(fake_apk(b"good"))
        for bad in (b"<html>404 Not Found</html>", b"PK\x03\x04 broken zip"):
            r = self.upload(bad, "x.apk")
            self.assertRedirects(r, "/panic/settings/#app", fetch_redirect_response=False)
            msgs = [str(m) for m in r.wsgi_request._messages]
            self.assertTrue(any("not an Android app" in m for m in msgs), msgs)
        self.assertEqual(b"".join(self.client.get("/sos/app.apk", REMOTE_ADDR="10.5.0.20").streaming_content),
                         fake_apk(b"good"))                # the old one stays
        self.client.post("/panic/settings/", {"action": "app_remove"})
        self.assertEqual(self.client.get("/sos/app.apk", REMOTE_ADDR="10.5.0.20").status_code, 404)

    def test_only_admins_change_it(self):
        op = U.objects.create_user("ali", password="pw-ali-123456")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        r = self.client.post("/panic/settings/", {"action": "app_upload", "apk": SimpleUploadedFile("a.apk", fake_apk())})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get("/panic/settings/app/").status_code, 403)

    def github(self, apk, sha=None, version="1.2.0", build=7, missing=False):
        """GitHub's release as the box sees it; records what the box asked for."""
        import hashlib
        import urllib.error
        asked = []

        def opener(url, timeout=30):
            asked.append(url.rsplit("/", 1)[-1])
            if missing:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if url.endswith("/ehs-sos.json"):
                return Resp(json.dumps({"version": version, "build": build, "size": len(apk),
                                        "sha256": sha or hashlib.sha256(apk).hexdigest()}).encode())
            return Resp(apk)
        return mock.patch("apps.panic.services.app._open", side_effect=opener), asked

    def test_the_newest_app_from_github(self):
        from apps.panic.services import app
        from apps.panic.tasks import app_fetch, app_refresh
        apk = fake_apk(b"gh1")
        p, asked = self.github(apk)
        with p:
            self.client.force_login(self.boss)
            r = self.client.post("/panic/settings/", {"action": "app_fetch"})   # Celery runs at once in the tests
            self.assertRedirects(r, "/panic/settings/#app", fetch_redirect_response=False)
            self.assertEqual(asked, ["ehs-sos.json", "ehs-sos.apk"])
            st = self.client.get("/panic/settings/app/").json()
            self.assertEqual(st["fetch"]["state"], "done")
            self.assertEqual(st["app"]["version"], "1.2.0")
            self.assertEqual(st["app"]["source"], "github")
            self.assertContains(self.client.get("/panic/settings/"), "version <b>1.2.0</b> (build 7)")
            asked.clear()
            self.assertEqual(app_refresh(), "up to date")     # once a day: only the small file when nothing changed
            self.assertEqual(asked, ["ehs-sos.json"])
        new = fake_apk(b"gh2")
        p, asked = self.github(new, version="1.3.0", build=8)
        with p:
            self.assertEqual(app_refresh(), "updated")
        self.assertEqual(app.info()["version"], "1.3.0")
        # a damaged download never replaces the app phones get
        p, asked = self.github(fake_apk(b"gh3"), sha="0" * 64, version="1.4.0")
        with p:
            out = app_fetch()
        self.assertFalse(out["ok"])
        self.assertIn("damaged", out["error"])
        self.assertEqual(app.info()["version"], "1.3.0")
        self.assertFalse([f for f in os.listdir(app.folder()) if f.endswith(".part")])
        # nothing published yet: a plain answer; switched off: not even asked
        p, asked = self.github(b"", missing=True)
        with p:
            out = app_fetch()
            self.assertIn("No SOS app has been published", out["error"])
            SosSettings.objects.update(app_auto=False)
            asked.clear()
            self.assertEqual(app_refresh(), "off")
            self.assertEqual(asked, [])

    def test_from_the_console(self):
        from django.core.management import call_command
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "sos", "app")
        self.assertIn("No SOS app on the box", out.getvalue())
        p, asked = self.github(fake_apk(b"cli"), version="2.0.0")
        out = io.StringIO()
        with p, mock.patch("sys.stdout", out):
            call_command("ehs", "sos", "app", "fetch")
            call_command("ehs", "sos", "app", "status")
        self.assertIn("downloaded", out.getvalue())
        self.assertIn("2.0.0", out.getvalue())

    def test_the_app_is_seen_on_the_phones_page(self):
        self.client.post("/sos/api/hello", json.dumps({}), content_type="application/json", REMOTE_ADDR="10.5.0.20",
                         HTTP_USER_AGENT="EHS-SOS/1.0.0 (Android 13; build 3)")
        self.assertTrue(SosDevice.objects.get().uses_app)
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/panic/phones/"), "bi-android2")


class DesignBlockTests(Base):
    """TapTap Portal Studio's Emergency SOS block on a design the box serves: the box gives it the SOS details and
    keeps its own button out of the way; a MikroTik page behind the box asks /sos/api/portal."""

    def test_the_portal_api(self):
        r = self.client.get("/sos/api/portal", REMOTE_ADDR="10.5.0.20")
        self.assertEqual(r["Access-Control-Allow-Origin"], "*")
        d = r.json()
        self.assertTrue(d["on"])
        self.assertEqual(d["url"], "/sos/")
        self.assertFalse(d["app"])
        self.assertIsNone(d["alert"])
        self.assertTrue(d["contacts"])
        t = self.join("10.5.0.20", "Awa")
        self.call(t, "/sos/api/panic", {"kind": "fire"})
        d = self.client.get("/sos/api/portal", REMOTE_ADDR="10.5.0.21").json()
        self.assertEqual(d["alert"]["title"], "Fire — Awa")
        self.assertEqual(d["alert"]["level"], "emergency")
        self.assertGreaterEqual(d["listening"], 1)
        self.assertNotIn("phone", json.dumps(d["alert"]))   # nothing about the phones
        self.assertEqual(self.client.get("/sos/pulse")["Access-Control-Allow-Origin"], "*")
        SosSettings.objects.update(portal=False)
        self.assertEqual(self.client.get("/sos/api/portal", REMOTE_ADDR="10.5.0.20").json(), {"on": False})

    def test_a_designed_page_gets_the_details_before_it_draws(self):
        page = ("<!doctype html><html><head><title>x</title></head><body><div id=tp></div>"
                "<script>TapPortal.render()</script></body></html>")
        html = portal.with_sos(page, portal.for_portal("10.5.0.20"))
        head, body = html.split("</head>")
        self.assertIn("window.EHS_SOS={", head)
        self.assertIn('"url":"/sos/"', head)
        self.assertLess(body.index("TapPortal.render"), body.index('class="ehs-sos-fab"'))
        # the block marks the page; the box's own button and banner then hide
        self.assertIn('html[data-ehs-sos~="button"] .ehs-sos-fab', body)
        self.assertIn('html[data-ehs-sos~="alert"] .ehs-sos-bar', body)
        # nothing in the details can end the script early
        SosSettings.objects.update(title="</script><b>x")
        html = portal.with_sos(page, portal.for_portal("10.5.0.20"))
        self.assertNotIn("</script><b>", html)
        self.assertIn("\\u003c/script\\u003e\\u003cb\\u003ex", html)

    def test_settings_say_which_routers_show_the_sos(self):
        from apps.mikrotik.models import MikroTik
        on("mikrotik")
        MikroTik.objects.create(name="Gate AP", host="192.168.88.2", password="pw", portal_source="box")
        MikroTik.objects.create(name="Back AP", host="192.168.88.3", password="pw", portal_source="copy",
                                box_address="192.168.88.5")
        MikroTik.objects.create(name="Old AP", host="192.168.88.4", password="pw", portal_source="router")
        self.client.force_login(self.boss)
        page = self.client.get("/panic/settings/").content.decode()
        self.assertIn("Gate AP</b> — the box's portal, live: SOS shown", page.replace("&#x27;", "'"))
        self.assertIn("Back AP</b> — a copy of the box's portal: SOS shown, live from the box", page.replace("&#x27;", "'"))
        self.assertIn("Old AP</b> — its own page: no SOS", page)
