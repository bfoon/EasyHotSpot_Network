"""CCTV: storage and retention, the tamper-evident chain, the analyser, search in plain words, arming and alarms,
evidence (exhibits, report, package), the API and pages, ONVIF and discovery parsing, the recorder pipeline."""
import datetime
import io
import json
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.cctv import integrity, storage
from apps.cctv.models import (ArmSchedule, Camera, Case, CctvSettings, Event, Exhibit, FloorPlan, Recording, Storage,
                              Zone)
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate

U = get_user_model()
API = "/api/v1/cctv/"
FFMPEG = shutil.which("ffmpeg")


def make_clip(path, seconds=4, moving=True, size="640x360"):
    src = "testsrc2" if moving else "color=c=gray"
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{src}=size={size}:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", str(seconds), "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-g", "10", "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="cctv", defaults={"enabled": True})
        invalidate()
        self.tmp = tempfile.mkdtemp(prefix="ehs-cctv-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = Storage.objects.create(name="Box disk", path=self.tmp, is_default=True, slug="box")
        storage.ensure_dirs(self.st)
        self.boss = U.objects.create_superuser("boss", "b@x.gm", "pw")
        self.cam = Camera.objects.create(name="Gate", location="Outside", host="10.0.0.20", main_url="rtsp://10.0.0.20/1",
                                         brand="hikvision", arm_modes=["away"])

    def as_(self, u):
        self.client.force_login(u)
        return self.client

    def j(self, r, status=200):
        self.assertEqual(r.status_code, status, r.content[:500])
        return r.json()

    def get(self, url, status=200, u=None):
        return self.j(self.as_(u or self.boss).get(API + url), status)

    def post(self, url, data=None, status=200, u=None):
        return self.j(self.as_(u or self.boss).post(API + url, json.dumps(data or {}), content_type="application/json"), status)

    def rec(self, start, seconds=10, body=b"x" * 2048, cam=None):
        cam = cam or self.cam
        start = start if timezone.is_aware(start) else timezone.make_aware(start)
        rel = storage.rec_rel(cam, start)
        p = self.st.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body) if isinstance(body, bytes) else shutil.copy(body, p)
        r = Recording(camera=cam, storage=self.st, start=start, end=start + datetime.timedelta(seconds=seconds),
                      size=p.stat().st_size, path=rel, sha256=integrity.file_sha256(p), width=640, height=360, codec="h264")
        integrity.seal(r)
        r.save()
        return r


class StorageAndChainTests(Base):
    def test_marker_protects_an_unmounted_disk(self):
        self.assertEqual(storage.check_ok(self.st), (True, ""))
        (self.st.root / ".ehs-cctv").write_text("someone-else\n")
        ok, note = storage.check_ok(self.st)
        self.assertFalse(ok)
        self.assertIn("different", note)

    def test_chain_finds_changed_removed_and_inserted_recordings(self):
        t0 = timezone.now() - datetime.timedelta(hours=1)
        rs = [self.rec(t0 + datetime.timedelta(seconds=10 * i), body=f"seg{i}".encode() * 300) for i in range(5)]
        v = integrity.verify(self.cam)
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["checked"], 5)
        self.assertEqual(v["files_checked"], 5)
        rs[2].file().write_bytes(b"edited")                         # a file changed
        v = integrity.verify(self.cam)
        self.assertFalse(v["ok"])
        self.assertEqual(v["problems"][0]["what"], "file content changed")
        rs[2].file().write_bytes(b"seg2" * 300)
        Recording.objects.filter(pk=rs[3].pk).delete()               # a segment removed (row and all)
        v = integrity.verify(self.cam)
        self.assertIn("removed or inserted", v["problems"][0]["what"])
        Recording.objects.filter(pk=rs[1].pk).update(start=rs[1].start + datetime.timedelta(seconds=1))   # time edited
        self.assertTrue(any("details changed" in p["what"] for p in integrity.verify(self.cam)["problems"]))

    def test_retention_by_age_and_when_full_keeps_case_recordings(self):
        self.cam.keep_days = 7
        self.cam.save()
        old = self.rec(timezone.now() - datetime.timedelta(days=9))
        kept = self.rec(timezone.now() - datetime.timedelta(days=10))
        Recording.objects.filter(pk=kept.pk).update(protected=True)
        new = self.rec(timezone.now() - datetime.timedelta(hours=1))
        storage.retention()
        old.refresh_from_db()
        self.assertIsNotNone(old.deleted_at)
        self.assertFalse(old.file().exists())
        self.assertIsNone(Recording.objects.get(pk=kept.pk).deleted_at)
        with mock.patch.object(storage, "bytes_to_free", side_effect=[100, 0, 0, 0, 0]):
            storage.retention()
        new.refresh_from_db()
        self.assertEqual(new.deleted_why, "full")
        self.assertIsNone(Recording.objects.get(pk=kept.pk).deleted_at, "a case's recordings are never overwritten")
        self.assertTrue(integrity.verify(self.cam, files=False)["ok"], "deleted rows keep the chain checkable")

    def test_box_disk_always_keeps_its_reserve(self):
        with mock.patch.object(storage, "usage", return_value={"total": 100 * 1024 ** 3, "used": 92 * 1024 ** 3,
                                                               "free": 8 * 1024 ** 3}):
            self.assertGreater(storage.bytes_to_free(self.st), 0)   # 10 % of the box's disk must stay free


class AnalyserTests(TestCase):
    def test_person_line_loiter_colours_and_light_change(self):
        from apps.cctv.nvr.motion import Analyzer
        W, H = 480, 270
        zones = [{"id": "L", "kind": "line", "points": [[0.5, 0], [0.5, 1]], "direction": "any"},
                 {"id": "Z", "kind": "loiter", "points": [[0.75, 0], [1, 0], [1, 1], [0.75, 1]], "loiter_seconds": 3},
                 {"id": "P", "kind": "privacy", "points": [[0, 0], [0.2, 0], [0.2, 0.2], [0, 0.2]]}]
        a = Analyzer(W, H, zones)
        rng = np.random.default_rng(3)
        bg = np.full((H, W, 3), 110, np.uint8)
        kinds = []
        for i in range(80):
            f = bg + rng.integers(0, 6, (H, W, 3), dtype=np.uint8)
            if 3 <= i:
                x = min(40 + (i - 3) * 9, 400)
                f[100:150, x:x + 30] = (200, 30, 30)       # red top
                f[150:200, x:x + 30] = (30, 40, 170)       # blue trousers
                f[85:100, x + 8:x + 22] = (200, 160, 130)
            if i == 70:
                f[:] = 230                                 # the lights go on: not motion
            r = a.feed(f, i * 0.25)
            kinds += [(e["kind"], e.get("attrs", {}).get("upper"), e.get("attrs", {}).get("lower")) for e in r["events"]]
            if i == 70:
                self.assertTrue(r["global"])
        self.assertIn(("person", "red", "blue"), kinds)
        self.assertIn("line", [k[0] for k in kinds])
        self.assertIn("loiter", [k[0] for k in kinds])

    def test_covered_camera_is_tamper(self):
        from apps.cctv.nvr.motion import Analyzer
        a = Analyzer(320, 180, [])
        out = []
        for i in range(70):
            f = np.full((180, 320, 3), 120 if i < 5 else 3, np.uint8)
            out += [e["kind"] for e in a.feed(f, i * 0.25)["events"]]
        self.assertEqual(out.count("tamper"), 1)

    def test_colour_names(self):
        from apps.cctv.nvr.motion import color_names
        self.assertEqual(color_names(np.array([[220, 30, 40]] * 60 + [[80, 80, 80]] * 20))[0][0], "red")
        self.assertEqual(color_names(np.array([[245, 245, 245]] * 50))[0][0], "white")
        self.assertEqual(color_names(np.array([[20, 60, 200]] * 50))[0][0], "blue")
        self.assertEqual(color_names(np.array([[120, 70, 30]] * 50))[0][0], "brown")

    def test_sound_meter(self):
        from apps.cctv.nvr.motion import SoundMeter
        s = SoundMeter(-20)
        quiet = (np.sin(np.arange(8000) / 5) * 200).astype("<i2").tobytes()
        loud = (np.sin(np.arange(8000) / 5) * 20000).astype("<i2").tobytes()
        self.assertIsNone(s.feed(quiet, 0))
        self.assertEqual(s.feed(loud, 1)["kind"], "sound")
        self.assertIsNone(s.feed(loud, 2), "then quiet for 10 s")


class SearchTests(Base):
    def ev(self, kind, minutes_ago, **attrs):
        e = Event(camera=self.cam, kind=kind, start=timezone.now() - datetime.timedelta(minutes=minutes_ago), attrs=attrs,
                  score=0.8, label=kind)
        e.index_text()
        e.save()
        return e

    def test_plain_words_become_filters(self):
        from apps.cctv.services.search import parse
        now = timezone.make_aware(datetime.datetime(2026, 12, 11, 10, 0))
        f = parse("person in a red shirt and blue jeans at the gate last night", now=now)
        self.assertEqual(f["objects"], {"person"})
        self.assertEqual(f["upper"], {"red"})
        self.assertEqual(f["lower"], {"blue"})
        self.assertEqual(f["cameras"], [self.cam.pk])
        self.assertEqual((timezone.localtime(f["start"]).day, timezone.localtime(f["start"]).hour), (10, 18))
        self.assertEqual((timezone.localtime(f["end"]).day, timezone.localtime(f["end"]).hour), (11, 6))
        f = parse("white car yesterday after 6pm", now=now)
        self.assertEqual((f["objects"], f["color"]), ({"vehicle"}, {"white"}))
        self.assertEqual(timezone.localtime(f["start"]).hour, 18)
        f = parse("someone loitering between 2pm and 4pm with a backpack", now=now)
        self.assertEqual(f["kinds"], {"loiter"})
        self.assertEqual((timezone.localtime(f["start"]).hour, timezone.localtime(f["end"]).hour), (14, 16))
        self.assertIn("backpack", f["words"])
        self.assertEqual(parse("grey hoodie", now=now)["upper"], {"gray"})

    def test_results_ranked_by_colour(self):
        red = self.ev("person", 5, upper="red", lower="blue", upper_all=[["red", 0.7]])
        partly = self.ev("person", 3, upper="black", lower="gray", upper_all=[["black", 0.5], ["red", 0.3]])
        self.ev("person", 1, upper="green", lower="black")
        self.ev("vehicle", 2, color="red")
        r = self.get("events?q=" + "person in a red shirt")
        ids = [e["id"] for e in r["events"]]
        self.assertEqual(ids, [str(red.pk), str(partly.pk)])
        self.assertIn({"k": "top", "v": "red"}, r["chips"])
        self.assertEqual(self.get("events?q=red car")["events"][0]["kind"], "vehicle")
        self.assertEqual(len(self.get("events?kinds=vehicle")["events"]), 1)


class ArmingAndAlarmTests(Base):
    def test_schedule_over_midnight_and_hand_override(self):
        from apps.cctv.services import alarms
        ArmSchedule.objects.create(name="Nights", mode="away", days=[0, 1, 2, 3, 4], start=datetime.time(19),
                                   end=datetime.time(7))
        tz = timezone.get_current_timezone()
        mon_23 = datetime.datetime(2026, 12, 7, 23, 0, tzinfo=tz)       # a Monday
        tue_06 = datetime.datetime(2026, 12, 8, 6, 0, tzinfo=tz)
        sat_06 = datetime.datetime(2026, 12, 12, 6, 0, tzinfo=tz)       # Friday night's window still runs
        sun_06 = datetime.datetime(2026, 12, 13, 6, 0, tzinfo=tz)
        self.assertEqual(alarms.scheduled_mode(mon_23), "away")
        self.assertEqual(alarms.scheduled_mode(tue_06), "away")
        self.assertEqual(alarms.scheduled_mode(sat_06), "away")
        self.assertIsNone(alarms.scheduled_mode(sun_06))
        r = self.post("arm", {"mode": "home", "minutes": 60})
        self.assertEqual(r["mode"], "home")
        self.assertFalse(self.cam.armed("home"))
        self.assertTrue(self.cam.armed("away"))
        self.post(f"cameras/{self.cam.pk}/action", {"action": "arm", "armed": True})
        self.cam.refresh_from_db()
        self.assertTrue(self.cam.armed("disarmed"), "armed by hand")

    @mock.patch("apps.cctv.services.alarms.requests.post")
    def test_alarm_goes_out_with_its_picture_once_per_cooldown(self, post):
        from apps.cctv.services import alarms
        from apps.monitoring.models import Alert, AlertChannel
        AlertChannel.objects.create(kind="telegram", target="123", token="T", min_level="warning")
        e = Event.objects.create(camera=self.cam, kind="person", label="Person in red top", storage=self.st,
                                 snapshot=storage.snap_rel(self.cam, timezone.now(), "x.jpg"))
        p = self.st.root / e.snapshot
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\xff\xd8jpeg")
        alarms.raise_alarm(str(e.pk))
        e.refresh_from_db()
        self.assertTrue(e.alarm)
        url = post.call_args[0][0]
        self.assertTrue(url.endswith("/sendPhoto"))
        self.assertEqual(post.call_args[1]["files"]["photo"][1], b"\xff\xd8jpeg")
        self.assertEqual(Alert.objects.filter(source="cctv").count(), 1)
        e2 = Event.objects.create(camera=self.cam, kind="person", storage=self.st, snapshot=e.snapshot)
        alarms.raise_alarm(str(e2.pk))
        e2.refresh_from_db()
        self.assertFalse(e2.alarm, "cool-down")
        self.assertEqual(post.call_count, 1)
        inbox = self.get("alarms?since=" + (timezone.now() - datetime.timedelta(minutes=1)).isoformat().replace("+", "%2B"))
        self.assertEqual([x["id"] for x in inbox["new"]], [str(e.pk)])
        self.post("alarms", {"action": "ack_all"})
        self.assertEqual(self.get("alarms")["open"], 0)


class NightVisionTests(Base):
    def test_wanted_mode(self):
        from apps.cctv import control
        tz = timezone.get_current_timezone()
        self.cam.night_mode, self.cam.night_from, self.cam.night_to = "hours", datetime.time(19), datetime.time(6, 30)
        self.assertEqual(control.wanted_night(self.cam, datetime.datetime(2026, 12, 11, 22, tzinfo=tz)), "night")
        self.assertEqual(control.wanted_night(self.cam, datetime.datetime(2026, 12, 11, 12, tzinfo=tz)), "day")
        self.cam.night_mode = "schedule"
        rise, set_ = control.sun_times(datetime.date(2026, 12, 11), 13.45, -16.58)
        self.assertTrue(6 <= rise.hour <= 8 and 18 <= set_.hour <= 19, (rise, set_))
        self.assertEqual(control.wanted_night(self.cam, set_ + datetime.timedelta(minutes=5), sun=(rise, set_)), "night")

    @mock.patch("apps.cctv.control.requests.request")
    def test_brand_commands(self, req):
        from apps.cctv import control
        req.return_value = mock.Mock(status_code=200)
        self.cam.username = "admin"
        control.night(self.cam, "night")
        self.assertEqual(req.call_args[0][0], "PUT")
        self.assertIn("/ISAPI/Image/channels/1/IrcutFilter", req.call_args[0][1])
        self.assertIn("night", req.call_args[1]["data"])
        self.cam.brand = "dahua"
        control.night(self.cam, "day")
        self.assertIn("DayNightColor=0", req.call_args[0][1])


class OnvifAndDiscoveryTests(TestCase):
    PROFILES = """<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>
      <trt:GetProfilesResponse><trt:Profiles token="main"><tt:Name>mainStream</tt:Name>
      <tt:VideoSourceConfiguration><tt:SourceToken>VS1</tt:SourceToken></tt:VideoSourceConfiguration>
      <tt:VideoEncoderConfiguration><tt:Encoding>H265</tt:Encoding><tt:Resolution><tt:Width>2560</tt:Width><tt:Height>1440</tt:Height></tt:Resolution>
      <tt:RateControl><tt:FrameRateLimit>20</tt:FrameRateLimit><tt:BitrateLimit>4096</tt:BitrateLimit></tt:RateControl></tt:VideoEncoderConfiguration>
      <tt:AudioEncoderConfiguration><tt:Encoding>G711</tt:Encoding></tt:AudioEncoderConfiguration><tt:PTZConfiguration token="p"/></trt:Profiles>
      <trt:Profiles token="sub"><tt:Name>sub</tt:Name><tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding>
      <tt:Resolution><tt:Width>640</tt:Width><tt:Height>360</tt:Height></tt:Resolution></tt:VideoEncoderConfiguration></trt:Profiles>
      </trt:GetProfilesResponse></s:Body></s:Envelope>"""

    @mock.patch("requests.Session.post")
    def test_profiles_and_digest(self, post):
        from apps.cctv.onvif import Onvif, with_credentials
        post.return_value = mock.Mock(status_code=200, content=self.PROFILES.encode())
        o = Onvif("10.0.0.5", 80, "admin", "p@ss word")
        p = o.profiles()
        self.assertEqual([x["token"] for x in p], ["main", "sub"])
        self.assertEqual((p[0]["encoding"], p[0]["width"], p[0]["fps"], p[0]["audio"], p[0]["ptz"]), ("H265", 2560, 20.0, "G711", True))
        sent = post.call_args[1]["data"].decode()
        self.assertIn("PasswordDigest", sent)
        self.assertNotIn("p@ss word", sent, "the password itself never travels")
        self.assertEqual(with_credentials("rtsp://10.0.0.5:554/s1", "admin", "p@ss word"), "rtsp://admin:p%40ss%20word@10.0.0.5:554/s1")

    def test_ws_discovery_answer(self):
        from apps.cctv.discovery import parse_match
        m = parse_match(b"""<?xml version="1.0"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
          xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing">
          <e:Body><d:ProbeMatches><d:ProbeMatch><a:EndpointReference><a:Address>urn:uuid:1</a:Address></a:EndpointReference>
          <d:Scopes>onvif://www.onvif.org/name/HIKVISION%20DS-2CD2143G2 onvif://www.onvif.org/hardware/DS-2CD2143G2-I</d:Scopes>
          <d:XAddrs>http://192.168.1.64/onvif/device_service</d:XAddrs></d:ProbeMatch></d:ProbeMatches></e:Body></e:Envelope>""", "192.168.1.64")
        self.assertEqual((m["ip"], m["onvif_port"], m["brand"]), ("192.168.1.64", 80, "hikvision"))

    def test_brand_urls_and_redaction(self):
        from apps.cctv import brands
        cam = Camera(brand="dahua", host="10.1.1.9", username="admin", rtsp_port=554, channel=3)
        main, sub, snap = brands.urls_for(cam, "s3cr:et")
        self.assertEqual(main, "rtsp://admin:s3cr%3Aet@10.1.1.9:554/cam/realmonitor?channel=3&subtype=0")
        self.assertTrue(sub.endswith("subtype=1"))
        self.assertNotIn("s3cr", brands.redact(main))
        self.assertGreaterEqual(len(brands.BRANDS), 25)


class ApiAndPagesTests(Base):
    PAGES = ["/cctv/", "/cctv/playback/", "/cctv/events/", "/cctv/plans/", "/cctv/studio/", "/cctv/alarms/",
             "/cctv/cameras/", "/cctv/storage/", "/cctv/settings/"]

    def test_pages_and_roles(self):
        for url in self.PAGES:
            self.assertContains(self.as_(self.boss).get(url), "cctv/cctv.js")
        guard = U.objects.create_user("guard", password="pass12345")
        UserProfile.objects.update_or_create(user=guard, defaults={"role": "cctv"})
        c = self.as_(guard)
        self.assertEqual(c.get("/cctv/").status_code, 200)
        self.assertEqual(c.get("/cctv/cameras/").status_code, 403)
        self.assertEqual(c.get("/hotspot/vouchers/").status_code, 403)
        self.assertRedirects(c.get("/"), "/cctv/", fetch_redirect_response=False)
        self.assertEqual(self.get("me", u=guard)["role"], "cctv")
        self.post("arm", {"mode": "away"}, u=guard)
        self.post("cameras", {"name": "x"}, status=403, u=guard)
        op = U.objects.create_user("shop", password="pass12345")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.get("cameras", status=403, u=op)
        r = self.as_(self.boss).get("/")
        self.assertContains(r, 'href="/cctv/"')

    def test_module_off(self):
        Module.objects.filter(key="cctv").update(enabled=False)
        invalidate()
        self.assertEqual(self.as_(self.boss).get("/cctv/").status_code, 404)
        self.assertEqual(self.as_(self.boss).get(API + "me").status_code, 404)

    def test_add_camera_with_a_probe_zones_and_edit(self):
        probe = {"ok": True, "main_url": "rtsp://admin:Sup3r-Secret@10.0.0.30:554/Streaming/Channels/101",
                 "sub_url": "rtsp://admin:Sup3r-Secret@10.0.0.30:554/Streaming/Channels/102", "brand": "hikvision",
                 "info": {"codec": "h264", "width": 1920, "height": 1080, "audio": "pcm_mulaw"},
                 "caps": {"ptz": False, "ir": True}}
        r = self.post("cameras", {"name": "Back door", "host": "10.0.0.30", "username": "admin", "password": "Sup3r-Secret",
                                  "probe": probe, "record_mode": "events"})
        cam = Camera.objects.get(pk=r["camera"]["id"])
        self.assertEqual(cam.get_password(), "Sup3r-Secret")
        self.assertNotIn("Sup3r-Secret", cam.password_enc)
        self.assertNotIn("Sup3r-Secret", json.dumps(self.get(f"cameras/{cam.pk}")))
        self.assertTrue(cam.caps["ir"] and cam.caps["light"] and cam.caps["siren"])
        z = self.post(f"cameras/{cam.pk}/zones", {"zones": [
            {"name": "Door line", "kind": "line", "points": [[0.4, 0.2], [0.6, 0.9]], "direction": "ab"},
            {"name": "Window", "kind": "privacy", "points": [[0, 0], [0.2, 0], [0.2, 0.3]]},
            {"name": "bad", "kind": "motion", "points": [[0, 0], [1, 1]]}]})
        self.assertEqual(sorted(x["kind"] for x in z["zones"]), ["line", "privacy"])
        self.assertEqual(self.get(f"cameras/{cam.pk}")["camera"]["privacy"], [[[0, 0], [0.2, 0], [0.2, 0.3]]])
        r = self.post("cameras", {"name": "Yard", "brand": "mjpeg", "onvif_port": "", "rtsp_port": "", "channel": "1",
                                  "probe": {"ok": True, "main_url": "http://10.0.0.40/video.mjpg", "brand": "mjpeg"}})
        self.assertEqual(Camera.objects.get(pk=r["camera"]["id"]).onvif_port, 80, "an empty box keeps the default")
        self.post(f"cameras/{cam.pk}", {"keep_days": "many"}, status=400)
        self.post(f"cameras/{cam.pk}", {"sensitivity": 14, "objects": ["person", "tank"], "arm_modes": ["home", "x"],
                                        "record_hours": [[True] * 24] * 7, "password": "••••••"})
        cam.refresh_from_db()
        self.assertEqual((cam.sensitivity, cam.look_for, cam.arm_modes, cam.get_password()), (10, ["person"], ["home"], "Sup3r-Secret"))

    def test_stream_auth_for_nginx(self):
        from apps.cctv.api import stream_token
        c = self.as_(self.boss)
        h = lambda uri: c.get("/cctv/stream-auth/", HTTP_X_ORIGINAL_URI=uri).status_code  # noqa: E731
        self.assertEqual(h("/cctv/rtc/api/ws?src=cabc"), 204)
        self.assertEqual(h("/cctv/rtc/api/config"), 401, "never the engine's settings")
        self.assertEqual(h("/cctv/rtc/api/streams?src=cabc"), 401, "never the stream addresses (passwords)")
        self.client.logout()
        self.assertEqual(h("/cctv/rtc/api/ws?src=cabc"), 401)
        tok, _ = stream_token(self.boss)
        self.assertEqual(h(f"/cctv/rtc/api/stream.m3u8?src=cabc&t={tok}"), 204)
        self.assertEqual(h(f"/cctv/rtc/api/stream.m3u8?src=cabc&t={tok}x"), 401)
        self.assertEqual(h("/cctv/rtc/api/hls/segment.ts?id=Ab3dEf9h"), 204, "HLS parts carry their random session id")
        self.assertEqual(h("/cctv/rtc/api/hls/segment.m4s?id=Ab3dEf9h&n=12"), 204)
        self.assertEqual(h("/cctv/rtc/api/hls/segment.ts?id=x"), 401)

    def test_snapshots_hide_privacy_areas(self):
        from PIL import Image

        from apps.cctv.nvr.worker import live_dir
        Zone.objects.create(camera=self.cam, name="Window", kind="privacy", points=[[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]])
        b = io.BytesIO()
        Image.new("RGB", (200, 100), "white").save(b, "JPEG")
        (live_dir() / f"{self.cam.slug}.jpg").write_bytes(b.getvalue())
        r = self.as_(self.boss).get(f"{API}cameras/{self.cam.pk}/snapshot.jpg")
        self.assertEqual(r["Content-Type"], "image/jpeg")
        img = Image.open(io.BytesIO(r.content)).convert("L")
        self.assertLess(img.getpixel((20, 20)), 30, "the privacy area is black")
        self.assertGreater(img.getpixel((180, 80)), 220)

    def test_timeline_play_and_video_ranges(self):
        t0 = timezone.now() - datetime.timedelta(minutes=30)
        a = self.rec(t0, body=b"A" * 5000)
        self.rec(t0 + datetime.timedelta(seconds=10), body=b"B" * 5000)
        Event.objects.create(camera=self.cam, kind="person", start=t0 + datetime.timedelta(seconds=3), alarm=True)
        r = self.get(f"timeline?cameras={self.cam.pk}&start={(t0 - datetime.timedelta(minutes=1)).isoformat().replace('+', '%2B')}")
        lane = r["cameras"][str(self.cam.pk)]
        self.assertEqual(len(lane["rec"]), 1, "back-to-back segments are one run")
        self.assertTrue(lane["events"][0]["a"])
        p = self.get(f"play?camera={self.cam.slug}&t={(t0 + datetime.timedelta(seconds=4)).isoformat().replace('+', '%2B')}")
        self.assertEqual((p["recording"]["id"], p["offset"]), (a.id, 4.0))
        resp = self.as_(self.boss).get(f"{API}recordings/{a.id}/video", HTTP_RANGE="bytes=10-19")
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(b"".join(resp.streaming_content), b"A" * 10)

    def test_plans(self):
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (800, 500), "white").save(b, "PNG")
        b.seek(0)
        b.name = "floor.png"
        r = self.j(self.as_(self.boss).post(API + "plans", {"name": "Ground", "image": b}))
        pid = r["plan"]["id"]
        self.assertEqual((r["plan"]["width"], r["plan"]["height"]), (800, 500))
        self.post(f"plans/{pid}", {"cameras": [{"camera": str(self.cam.pk), "x": 0.3, "y": 0.4, "angle": 400, "fov": 70}],
                                   "shapes": [{"type": "label", "x": 0.5, "y": 0.5, "text": "Shop"}]})
        p = FloorPlan.objects.get(pk=pid)
        self.assertEqual((p.cameras.get().angle, p.shapes[0]["text"]), (40, "Shop"))
        self.assertEqual(self.as_(self.boss).get(f"{API}plans/{pid}/image")["Content-Type"], "image/jpeg")
        svg = io.BytesIO(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        svg.name = "x.svg"
        self.j(self.as_(self.boss).post(API + "plans", {"name": "Bad", "image": svg}), 400)

    def test_settings_and_nftables(self):
        from engine import nft
        self.post("settings", {"webrtc": True, "segment_seconds": 3, "detect_width": 500, "pin": "1234"})
        cfg = CctvSettings.get()
        self.assertEqual((cfg.segment_seconds, cfg.detect_width), (10, 496))
        self.assertTrue(cfg.arm_pin_hash)
        guard = U.objects.create_user("g2", password="pass12345")
        UserProfile.objects.update_or_create(user=guard, defaults={"role": "cctv"})
        self.post("arm", {"mode": "disarmed", "pin": "0000"}, status=403, u=guard)
        self.post("arm", {"mode": "disarmed", "pin": "1234"}, u=guard)
        from apps.core.services.config_builder import _cctv_cfg
        self.assertEqual(_cctv_cfg()["enabled"], True)
        from apps.core.services.config_builder import build_cfg
        from apps.network.models import Network
        Network.objects.create(name="office", iface="eth1", cidr="192.168.10.1/24", zone="lan")
        text = nft.render(build_cfg())
        self.assertIn('iifname "eth1" meta l4proto { tcp, udp } th dport 8555', text)
        self.post("settings", {"webrtc": False})
        self.assertNotIn("8555", nft.render(build_cfg()))


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class EvidenceTests(Base):
    def setUp(self):
        super().setUp()
        if not FFMPEG:
            self.skipTest("ffmpeg missing")
        self.t0 = timezone.now().replace(microsecond=0) - datetime.timedelta(hours=2)
        clips = Path(self.tmp) / "src"
        clips.mkdir()
        for i in range(3):
            self.rec(self.t0 + datetime.timedelta(seconds=4 * i), seconds=4, body=make_clip(clips / f"{i}.mp4"))

    def test_exhibit_report_package_and_custody(self):
        c = self.post("cases", {"title": "Break-in at the gate"})["case"]
        case = Case.objects.get(pk=c["id"])
        self.assertTrue(case.number.startswith("CCTV-"))
        edits = {"redact": [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "style": "blur", "from": 0, "to": 5,
                             "keys": [{"t": 0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}, {"t": 4, "x": 0.5, "y": 0.3, "w": 0.2, "h": 0.2}]},
                            {"x": 0.7, "y": 0.7, "w": 0.1, "h": 0.1, "style": "pixelate"}],
                 "enhance": {"brightness": 0.1, "contrast": 1.2, "sharpen": 0.8, "denoise": True},
                 "zoom": {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
                 "notes": [{"text": "Suspect: red top", "x": 0.05, "y": 0.2, "box": {"x": 0.4, "y": 0.4, "w": 0.2, "h": 0.3}, "from": 1}]}
        r = self.post(f"cases/{case.pk}/exhibits", {"camera": str(self.cam.pk), "start": (self.t0 + datetime.timedelta(seconds=2)).isoformat(),
                                                    "end": (self.t0 + datetime.timedelta(seconds=10)).isoformat(), "title": "Gate", "edits": edits})
        ex = Exhibit.objects.get(pk=r["exhibit"]["id"])
        self.assertEqual(ex.status, "ready", ex.error)
        out = storage.default_storage().root / ex.file
        self.assertEqual(integrity.file_sha256(out), ex.sha256)
        self.assertTrue(ex.integrity["ok"])
        self.assertEqual(len(ex.sources), 3)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                                   capture_output=True, text=True).stdout.strip())
        self.assertAlmostEqual(dur, 8, delta=1.2)
        self.assertTrue(Recording.objects.filter(camera=self.cam, protected=True).exists(), "kept for the case")
        snap = self.post(f"cases/{case.pk}/exhibits", {"camera": str(self.cam.pk), "kind": "snapshot",
                                                       "start": (self.t0 + datetime.timedelta(seconds=5)).isoformat()})
        self.assertEqual(Exhibit.objects.get(pk=snap["exhibit"]["id"]).status, "ready")
        pdf = self.as_(self.boss).get(f"{API}cases/{case.pk}/report.pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        resp = self.as_(self.boss).get(f"{API}cases/{case.pk}/package.zip?originals=1")
        z = zipfile.ZipFile(io.BytesIO(b"".join(resp.streaming_content)))
        names = z.namelist()
        for n in ("report.pdf", "manifest.json", "SHA256SUMS.txt", "HOW-TO-VERIFY.txt", "player.html", "exhibits/exhibit-01.mp4"):
            self.assertIn(n, names)
        self.assertEqual(len([n for n in names if n.startswith("originals/")]), 3)
        import hashlib
        for line in z.read("SHA256SUMS.txt").decode().splitlines():
            h, n = line.split("  ", 1)
            self.assertEqual(hashlib.sha256(z.read(n)).hexdigest(), h, n)
        full = self.get(f"cases/{case.pk}")["case"]
        self.assertTrue(full["custody_ok"]["ok"])
        self.assertIn("package downloaded", [x["action"] for x in full["custody"]])
        from apps.cctv.models import Custody
        Custody.objects.filter(case=case, action="report made").update(detail="nothing to see")
        self.assertFalse(self.get(f"cases/{case.pk}?log=0")["case"]["custody_ok"]["ok"], "an edited custody line shows")
        self.post(f"cases/{case.pk}", {"status": "closed"})
        self.assertFalse(Recording.objects.filter(camera=self.cam, protected=True).exists())


class RecorderPipelineTests(TransactionTestCase):
    """The real recorder and analyser (ffmpeg) on a test video standing in for a camera."""

    def setUp(self):
        if not FFMPEG:
            self.skipTest("ffmpeg missing")
        cache.clear()
        Module.objects.update_or_create(key="cctv", defaults={"enabled": True})
        invalidate()
        self.tmp = tempfile.mkdtemp(prefix="ehs-nvr-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        st = Storage.objects.create(name="Box", path=self.tmp, is_default=True, slug="box")
        storage.ensure_dirs(st)
        src = make_clip(Path(self.tmp) / "cam.mp4", seconds=25)
        self.cam = Camera.objects.create(name="Test", main_url=str(src), record_mode="continuous", detect=True)
        cfg = CctvSettings.get()
        cfg.segment_seconds, cfg.engine = 10, "direct"
        cfg.save()

    def test_segments_are_indexed_sealed_and_analysed(self):
        from apps.cctv.nvr.supervisor import Supervisor
        sup = Supervisor()
        with mock.patch("apps.cctv.nvr.engine.binary", return_value=None):
            sup.engine.bin = None
            sup.tick()
            deadline = time.time() + 60
            while time.time() < deadline and Recording.objects.filter(camera=self.cam).count() < 2:
                time.sleep(0.5)
            sup.stop_all()
        recs = list(Recording.objects.filter(camera=self.cam))
        self.assertGreaterEqual(len(recs), 2)
        self.assertTrue(all(r.file().exists() and r.sha256 for r in recs))
        self.assertTrue(integrity.verify(self.cam)["ok"])
        self.assertGreater(Event.objects.filter(camera=self.cam, kind="motion").count(), 0)
        self.cam.refresh_from_db()
        self.assertEqual(self.cam.info.get("codec"), "h264")
        self.assertEqual(self.cam.info.get("audio"), "aac")
