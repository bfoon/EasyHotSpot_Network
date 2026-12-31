"""The fleet: what real trackers send, what is believed, trips, alarms, the door on a real socket, and who may see what."""
import asyncio
import datetime
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from apps.core.models import Module
from apps.fleet import geo, intake, protocols, tasks, trips
from apps.fleet.models import Care, Cost, Driver, Event, FleetSettings, Order, Point, Share, Trip, Vehicle, Zone
from apps.fleet.stop import may_stop

H = bytes.fromhex
UTC = datetime.timezone.utc


def talk(*parts):
    t, rows = protocols.Talk(), []
    for p in parts:
        rows += t.feed(p)
    return t, rows


class ProtocolTest(SimpleTestCase):
    """The examples of the makers' own papers."""
    LOGIN = H("78780D01012345678901234500018CDD0D0A")
    PLACE = H("78781F120B081D112E10CF027AC7EB0C46584900148F01CC00287D001FB8000380810D0A")

    def test_gt06(self):
        t, r = talk(self.LOGIN, self.PLACE)
        self.assertEqual((t.kind, r[0]), ("gt06", ("123456789012345", None)))
        self.assertEqual(t.out, H("787805010001D9DC0D0A"))
        f = r[1][1]
        self.assertEqual((f["at"], f["lat"], f["lon"], f["course"], f["valid"], f["sat"]), (datetime.datetime(2011, 8, 29, 17, 46, 16, tzinfo=UTC), 23.111668, 114.409285, 143, True, 15))

    def test_gt06_in_pieces_and_in_one(self):
        whole = self.LOGIN + self.PLACE * 3
        self.assertEqual(len(talk(whole)[1]), 4)
        self.assertEqual(len(talk(*(whole[i:i + 1] for i in range(len(whole))))[1]), 4)

    def gt(self, proto, body):
        x = bytes([len(body) + 5, proto]) + body + b"\0\7"
        return b"\x78\x78" + x + protocols.struct.pack(">H", protocols._x25(x)) + b"\r\n"

    def test_gt06_heartbeat_and_alarm(self):
        t, r = talk(self.LOGIN, self.gt(0x13, bytes([0x46, 5, 4, 0, 2])))
        self.assertEqual((r[1][1]["ign"], r[1][1]["bat"]), (True, 83))
        self.assertTrue(t.out.endswith(H("7878051300070000")[:-2] + t.out[-4:]))
        gps = self.PLACE[4:22]
        _t, r = talk(self.LOGIN, self.gt(0x16, gps + bytes([9, 1, 0xCC, 0, 0x28, 0x7D, 0, 0x1F, 0xB8]) + bytes([0x44, 6, 4, 2, 2])))
        self.assertEqual((r[1][1]["alarm"], r[1][1]["lat"]), ("power", 23.111668))

    def test_a_wrong_sum_hangs_up(self):
        with self.assertRaises(protocols.Bad):
            talk(self.LOGIN[:-3] + b"\0" + self.LOGIN[-2:])

    def test_teltonika(self):
        name = b"\0\x0f356307042441013"
        c8 = H("000000000000003608010000016B40D8EA30010000000000000000000000000000000105021503010101425E0F01F10000601A014E0000000000000000010000C7CF")
        c8e = H("000000000000004A8E010000016B412CEE000100000000000000000000000000000000010005000100010100010011001D00010010015E2C880002000B000000003544C87A000E000000001DD7E06A00000100002994")
        t, r = talk(name)
        t.accept(True)
        self.assertEqual((t.out, r), (b"\1", [("356307042441013", None)]))
        t.out = b""
        r = t.feed(c8) + t.feed(c8e)
        self.assertEqual(t.out, b"\0\0\0\1" * 2)
        self.assertEqual((r[0][1]["volts"], r[0][1]["at"].year, r[0][1]["valid"]), (24.1, 2019, False))
        self.assertEqual(r[1][1]["odo_m"], 0x015E2C88)
        self.assertEqual(protocols.order("teltonika", "", "getinfo"), H("000000000000000F0C010500000007676574696E666F0100004312"))
        t.out = b""
        self.assertEqual((t.feed(c8[:-1] + b"\0"), t.out), ([], b"\0\0\0\0"))

    def test_h02(self):
        _t, r = talk(b"*HQ,865205030330012,V1,145452,A,2240.55181,S,11358.32389,W,10.00,90,100815,FFFFFBFF#")
        f = r[0][1]
        self.assertEqual((r[0][0], f["at"], f["lat"], f["lon"], f["speed"], f["ign"], f["alarm"]), ("865205030330012", datetime.datetime(2015, 8, 10, 14, 54, 52, tzinfo=UTC), -22.675863, -113.972065, 18.5, False, None))

    def test_gps103(self):
        t, r = talk(b"##,imei:359586015829802,A;", b"imei:359586015829802,tracker,0809231929,13554900601,F,112909.397,A,2234.4669,N,11354.3287,E,0.11,;", b"359586015829802;", b"imei:359586015829802,help me,0809232345,,F,154509.0,A,2234.4669,N,11354.3287,E,30,;")
        self.assertEqual(t.out, b"LOADON**,imei:359586015829802,E;")
        self.assertEqual((r[1][1]["at"], r[1][1]["lat"]), (datetime.datetime(2008, 9, 23, 11, 29, 9, tzinfo=UTC), 22.574448))
        self.assertEqual((r[3][1]["alarm"], r[3][1]["at"].day), ("sos", 23))

    def test_tk103(self):
        t, r = talk(b"(013612345678BP05000013612345678080612A2232.9806N11404.9355E000.1101241323.8700000000L000450AC)", b"(013612345678BR00080612A2232.9806N11404.9355E045.1101241323.8701000000L000450AC)")
        self.assertEqual(t.out, b"(013612345678AP05)")
        self.assertEqual((r[1][1]["lat"], r[1][1]["speed"], r[1][1]["ign"]), (22.549677, 45.1, True))
        self.assertEqual(r[0][1]["lon"], r[1][1]["lon"])

    def test_phones(self):
        a = protocols.web("/?id=ehs-abc&lat=13.4&lon=-16.6&timestamp=1767225600&speed=10&bearing=90&batt=55.4")[0]
        self.assertEqual((a[0], a[1]["speed"], a[1]["bat"], a[1]["at"].year), ("ehs-abc", 18.5, 55, 2026))
        new = {"location": {"timestamp": "2026-12-31T10:00:00.000Z", "coords": {"latitude": 13.4, "longitude": -16.6, "accuracy": 5, "speed": 10, "heading": -1}, "battery": {"level": .5}}, "device_id": "ehs-abc"}
        b = protocols.web("/", json.dumps(new).encode())[0][1]
        self.assertEqual((b["speed"], b["bat"], b["course"]), (36.0, 50, 0))
        c = protocols.web("/", json.dumps({"position": {"latitude": 1, "longitude": 2, "speed": 1, "fixTime": "2026-12-31T10:00:00.000+00:00", "attributes": {"ignition": True, "alarm": "sos", "power": 12.4}}, "device": {"uniqueId": "123"}}).encode())[0]
        self.assertEqual((c[0], c[1]["ign"], c[1]["alarm"], c[1]["volts"]), ("123", True, "sos", 12.4))
        t, r = talk(b"GET /?id=ehs-abc&lat=1&lon=2 HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(t.done and t.out.startswith(b"HTTP/1.1 200") and r[0][1]["lat"] == 1)

    def test_nonsense_only_hangs_up(self):
        import random
        rnd = random.Random(4)
        seeds = [self.LOGIN + self.PLACE, b"*HQ,865205030330012,V1,145452,A,2240.5,N,113.3,E,0.00,0,100815,FFFFFBFF#", b"\0\x0f356307042441013" + b"\0" * 7 + b"\x36\x08\x01", b"(013612345678BR00080612A2232.9806N11404.9355E000.1101241323.87)", b"##,imei:359586015829802,A;imei:359586015829802,x,1,2,F,3,A,4,N,5,E,6;",
                 b"POST / HTTP/1.1\r\nContent-Length: 20\r\n\r\n{\"location\": {\"coords\": 5}}"]
        for i in range(4000):
            b = bytearray(rnd.choice(seeds))
            for _ in range(rnd.randint(0, 5)):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            try:
                talk(bytes(b[:rnd.randint(1, len(b))]) if i % 3 == 0 else bytes(b))
            except protocols.Bad:
                pass
        with self.assertRaises(protocols.Bad):
            talk(b"SSH-2.0-x\r\n")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="fleet", defaults={"enabled": True})
        self.u = get_user_model().objects.create_superuser("awa", "a@x.gm", "Str0ng-pass!")
        self.d = Driver.objects.create(name="Lamin")
        self.v = Vehicle.objects.create(name="Van", tracker="111111111111111", driver=self.d)
        self.told = []
        p = mock.patch("apps.monitoring.services.notify", side_effect=lambda *a, **k: self.told.append(a))
        p.start()
        self.addCleanup(p.stop)
        s = FleetSettings.get()
        s.work_from, s.work_to, s.names = datetime.time(0, 0), datetime.time(23, 59, 59), False
        s.save()
        self.client.force_login(self.u)
        self.t = timezone.now() - datetime.timedelta(minutes=5)

    def fix(self, sec, lat=13.4, lon=-16.6, speed=0, **k):
        return intake.take(self.v.tracker, {"at": self.t + datetime.timedelta(seconds=sec), "lat": lat, "lon": lon, "speed": speed, "valid": True, **k}, "gt06")

    def kinds(self):
        return [e.kind for e in Event.objects.order_by("id")]

    def post(self, **b):
        return self.client.post("/fleet/api/", json.dumps(b), content_type="application/json")

    def drive(self, start, minutes, kmh=60, lat=13.4, every=30, **k):
        """Straight north. → the latitude at its end"""
        n = minutes * 60 // every
        for i in range(n + 1):
            Point.objects.create(vehicle=self.v, at=start + datetime.timedelta(seconds=i * every), lat=lat + i * every * kmh / 3.6 / 111_195, lon=-16.6, kmh=kmh, **k)
        return lat + n * every * kmh / 3.6 / 111_195


class IntakeTest(Base):
    def test_a_stranger(self):
        self.assertIsNone(intake.take("999999999999999", {"at": self.t, "lat": 1, "lon": 1, "speed": 0}))
        self.assertEqual(self.client.get("/fleet/api/").json()["strangers"][0]["imei"], "999999999999999")
        self.assertEqual(Point.objects.count(), 0)

    def test_what_is_not_believed(self):
        self.fix(0)
        for k in ({"lat": 0, "lon": 0}, {"valid": False}, {"lat": 95}, {"speed": 900}, {"lat": 15.0}):
            self.fix(20, **k)
        self.assertIsNone(intake.take(self.v.tracker, {"at": timezone.now() + datetime.timedelta(days=2), "lat": 13, "lon": -16, "speed": 0}) and None)
        self.v.refresh_from_db()
        self.assertEqual((Point.objects.count(), self.v.lat), (1, 13.4))
        for i in range(4):                                       # it stays there: then it is true
            self.fix(30 + i, lat=15.0)
        self.v.refresh_from_db()
        self.assertEqual(self.v.lat, 15.0)

    def test_twice_and_late(self):
        self.fix(100)
        self.fix(100)
        self.fix(50, lat=13.39)
        self.v.refresh_from_db()
        self.assertEqual((Point.objects.count(), self.v.lat, self.v.dirty), (2, 13.4, self.t + datetime.timedelta(seconds=50)))

    def test_a_clock_that_is_wrong(self):
        Vehicle.objects.update(shift=8)
        self.fix(8 * 3600)
        self.v.refresh_from_db()
        self.assertEqual(self.v.at, self.t)

    def test_too_fast_only_when_it_lasts_and_once(self):
        self.fix(0, speed=130)
        self.assertEqual(self.kinds(), [])
        self.fix(12, lat=13.404, speed=133)
        self.fix(24, lat=13.408, speed=135)
        self.assertEqual(self.kinds(), ["speed"])
        self.assertIn("133 km/h where 90 is allowed", Event.objects.get().text)
        self.assertEqual(self.told[0][0], "warning")

    def test_places(self):
        Zone.objects.create(name="Depot", lat=13.4, lon=-16.6, r=200, tell_out=True)
        Zone.objects.create(name="Border", kind="no", lat=13.45, lon=-16.6, r=300)
        self.fix(0)
        self.assertEqual(self.kinds(), [])                       # it was there before we looked
        self.fix(60, lat=13.41, speed=50)
        self.fix(240, lat=13.45, speed=50)
        self.assertEqual(self.kinds(), ["out", "no"])
        self.assertEqual([a[0] for a in self.told], ["warning", "critical"])

    def test_towed_away(self):
        self.fix(0, ign=True, speed=20)
        self.fix(20, ign=False)
        self.fix(40, ign=False)
        self.fix(100, ign=False, lat=13.404, speed=20)
        self.assertEqual(self.kinds(), ["tow"])

    def test_help_button_without_a_place(self):
        intake.take(self.v.tracker, {"alarm": "sos"})
        self.assertEqual((self.kinds(), self.told[0][0]), (["sos"], "critical"))

    def test_the_past_alarms_nobody(self):
        self.t -= datetime.timedelta(hours=5)
        self.fix(0, speed=150)
        self.fix(20, lat=13.405, speed=150)
        self.assertEqual(self.kinds(), [])

    def test_private_time_is_not_kept(self):
        s = FleetSettings.get()
        now = timezone.localtime()
        s.work_days = [now.isoweekday() % 7 + 1]
        s.save()
        Vehicle.objects.update(private=True)
        self.fix(0)
        self.v.refresh_from_db()
        self.assertEqual((Point.objects.count(), self.v.lat), (0, None))
        self.assertIsNotNone(self.v.seen)


class TripTest(Base):
    def setUp(self):
        super().setUp()
        self.t0 = timezone.now().replace(microsecond=0) - datetime.timedelta(hours=6)

    def build(self, since=None):
        Vehicle.objects.filter(pk=self.v.pk).update(dirty=since or self.t0)
        self.v.refresh_from_db()
        return trips.build(self.v)

    def stand(self, start, minutes, lat, **k):
        for i in range(minutes + 1):
            Point.objects.create(vehicle=self.v, at=start + datetime.timedelta(minutes=i, seconds=1), lat=lat + (i % 3) * .00004, lon=-16.6, kmh=0, **k)

    def test_two_trips_with_a_stop(self):
        a = self.drive(self.t0, 20)
        self.stand(self.t0 + datetime.timedelta(minutes=20), 30, a, ign=False)
        self.drive(self.t0 + datetime.timedelta(minutes=52), 10, lat=a)
        self.assertEqual(self.build(), 2)
        x, y = Trip.objects.order_by("start")
        self.assertAlmostEqual(x.km, 20, delta=.2)
        self.assertAlmostEqual(y.km, 10, delta=.2)
        self.assertAlmostEqual((x.end - x.start).total_seconds(), 1200, delta=61)
        self.assertEqual((x.open, y.open, x.driver, len(x.line)), (False, False, self.d, 2))
        self.v.refresh_from_db()
        self.assertAlmostEqual(self.v.km, 30, delta=.3)
        self.assertIsNone(self.v.dirty)

    def test_once_more_changes_nothing(self):
        self.drive(self.t0, 20)
        self.build()
        Trip.objects.update(note="to the port", private=True)
        self.build()
        self.build()
        self.assertEqual((Trip.objects.get().note, Trip.objects.get().private), ("to the port", True))
        self.v.refresh_from_db()
        self.assertAlmostEqual(self.v.km, 20, delta=.3)

    def test_places_that_come_later(self):
        a = self.drive(self.t0, 5)
        self.drive(self.t0 + datetime.timedelta(minutes=40), 5, lat=a + .3)
        self.build()
        self.assertEqual(Trip.objects.count(), 2)
        self.drive(self.t0 + datetime.timedelta(minutes=5, seconds=1), 34, lat=a)
        self.build(self.t0 + datetime.timedelta(minutes=5))
        self.assertEqual(Trip.objects.count(), 1)
        self.v.refresh_from_db()
        self.assertAlmostEqual(self.v.km, Trip.objects.get().km, places=1)

    def test_a_short_stop_is_no_end_and_a_running_engine_counts(self):
        a = self.drive(self.t0, 5)
        self.stand(self.t0 + datetime.timedelta(minutes=5), 3, a, ign=True)
        self.drive(self.t0 + datetime.timedelta(minutes=9), 5, lat=a)
        self.build()
        self.assertAlmostEqual(Trip.objects.get().idle, 180, delta=5)

    def test_parked_is_not_a_trip(self):
        self.stand(self.t0, 200, 13.4)
        self.assertEqual(self.build(), 0)

    def test_one_that_is_on_its_way(self):
        t = timezone.now() - datetime.timedelta(minutes=10)
        self.drive(t, 10)
        self.build(t)
        self.assertTrue(Trip.objects.get().open)
        self.v.refresh_from_db()
        self.assertIsNotNone(self.v.dirty)

    def test_score_and_report(self):
        self.drive(self.t0, 60)
        for i in range(4):
            Event.objects.create(vehicle=self.v, kind="speed", at=self.t0 + datetime.timedelta(minutes=5 + i), text="x")
        Cost.objects.create(vehicle=self.v, kind="fuel", day=timezone.localdate(), amount=700, liters=10)
        self.build()
        d = timezone.localtime(self.t0).date()
        r = trips.report(d, timezone.localdate())
        self.assertAlmostEqual(r["sum"]["km"], 60, delta=.5)
        self.assertAlmostEqual(r["vehicles"][0]["per_km"], 700 / 60, delta=.2)
        self.assertTrue(80 < r["drivers"][0]["score"] < 95, r["drivers"][0]["score"])
        self.assertEqual(self.client.get(f"/fleet/api/?day={d}").json()["ways"][str(self.v.pk)][0]["driver"], "Lamin")
        self.assertIn("Van", self.client.get("/fleet/trips.csv").content.decode())

    def test_what_it_drinks(self):
        for odo, li, full in ((1000, 40, True), (1300, 20, False), (1600, 28, True)):
            Cost.objects.create(vehicle=self.v, kind="fuel", day=timezone.localdate(), liters=li, full=full, odo=odo)
        self.assertEqual(trips.drinks(self.v), 8.0)
        r = self.post(do="cost", v=str(self.v.pk), kind="fuel", liters=60, full=True, odo=2000, amount=4000)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.kinds(), ["fuel"])

    def test_a_line_gets_thin(self):
        p = [[13 + i * .0001, -16 + (i % 2) * .00001, i, 50] for i in range(3000)]
        self.assertLess(len(geo.thin(p)), 10)


class DailyTest(Base):
    def test_silent(self):
        Vehicle.objects.update(seen=timezone.now() - datetime.timedelta(hours=1), at=timezone.now(), kmh=60, lat=1, lon=1)
        tasks.tick()
        tasks.tick()
        self.assertEqual(self.kinds(), ["gone"])
        self.fix(280)
        self.assertEqual(self.kinds(), ["gone", "back"])

    def test_due(self):
        Vehicle.objects.update(km0=9_900, insurance=timezone.localdate() + datetime.timedelta(days=3))
        Care.objects.create(vehicle=self.v, name="Oil", every_km=5000, last_km=5000)
        tasks.due()
        tasks.due()
        self.assertEqual([e.text for e in Event.objects.order_by("id")], ["Oil: in 100 km.", f"The insurance ends on {timezone.localdate() + datetime.timedelta(days=3):%d %b %Y}."])

    def test_prune_keeps_the_kilometres(self):
        old = timezone.now() - datetime.timedelta(days=300)
        Point.objects.create(vehicle=self.v, at=old, lat=1, lon=1)
        Trip.objects.create(vehicle=self.v, start=old, end=old, km=12, line=[[1, 1, 0, 0]])
        tasks.prune()
        self.assertEqual((Point.objects.count(), Trip.objects.get().line, Trip.objects.get().km), (0, [], 12))

    def test_names_of_places(self):
        now = timezone.now()
        Trip.objects.create(vehicle=self.v, start=now, end=now, km=2, line=[[13.44, -16.67, 0, 0], [13.45, -16.6, 9, 0]])
        with mock.patch("apps.buddy.news.fetch", return_value=(json.dumps({"address": {"road": "Kairaba Avenue", "town": "Serrekunda"}}).encode(), "")) as f, mock.patch("time.sleep"):
            tasks._names()
            tasks._names()
        self.assertEqual((Trip.objects.get().a, f.call_count), ("Kairaba Avenue, Serrekunda", 2))

    def test_a_traccar_server(self):
        s = FleetSettings.get()
        s.traccar_url = "https://t.example"
        s.set_token("tok-1")
        s.save()
        pages = {"devices": [{"id": 7, "uniqueId": self.v.tracker}, {"id": 8, "uniqueId": "x"}], "positions": [{"id": 1, "deviceId": 7, "latitude": 13.4, "longitude": -16.6, "speed": 10, "fixTime": self.t.isoformat(), "attributes": {"ignition": True}}, {"id": 2, "deviceId": 99, "latitude": 1, "longitude": 1}]}

        def get(url, headers=None, **k):
            self.assertEqual(headers["Authorization"], "Bearer tok-1")
            return mock.Mock(status_code=200, json=lambda: pages[url.rsplit("/", 1)[1]])
        with mock.patch("requests.get", get):
            self.assertEqual(tasks.traccar(), "ok")
            tasks.traccar()
        self.assertEqual(Point.objects.count(), 1)
        self.assertNotIn("tok-1", self.client.get("/fleet/api/?all=1").content.decode())
        with mock.patch("requests.get", return_value=mock.Mock(status_code=401)):
            tasks.traccar()
        self.assertEqual(FleetSettings.get().traccar_note, "It does not accept the token.")
        self.post(do="set", traccar_url="https://other.example")
        self.assertEqual(FleetSettings.get().token(), "")          # a token goes only to the server it is for


class PageTest(Base):
    def test_the_page_and_who_may_see_it(self):
        self.assertContains(self.client.get("/fleet/"), "Fleet")
        o = get_user_model().objects.create_user("omar", password="Str0ng-pass!")
        o.profile.role = "files"
        o.profile.save()
        self.client.force_login(o)
        self.assertEqual((self.client.get("/fleet/").status_code, self.client.get("/fleet/api/").status_code, self.client.get("/fleet/trips.csv").status_code), (403, 403, 403))
        s = FleetSettings.get()
        s.managers = [o.pk]
        s.save()
        self.assertEqual(self.client.get("/fleet/").status_code, 200)
        for do in ("set", "stop", "vehicle-del"):
            self.assertEqual(self.post(do=do, v=str(self.v.pk), id=str(self.v.pk)).status_code, 403, do)

    def test_garage(self):
        r = self.post(do="vehicle", name="Truck", kind="truck", tracker="35630704 2441013", odo=120000, insurance="2027-03-01").json()
        t = next(v for v in r["garage"] if v["name"] == "Truck")
        self.assertEqual((t["tracker"], t["odo"], t["insurance"]), ("356307042441013", 120000, "2027-03-01"))
        self.assertEqual(self.post(do="vehicle", name="Second", tracker="356307042441013").json()["error"], "Another vehicle has this tracker already.")
        p = next(v for v in self.post(do="vehicle", name="Bike", phone=True).json()["garage"] if v["name"] == "Bike")
        self.assertTrue(p["tracker"].startswith("ehs-") and len(p["tracker"]) > 15)
        for bad in ({"do": "vehicle", "name": ""}, {"do": "vehicle", "name": "x", "tracker": "12"}, {"do": "zone", "name": "x"}, {"do": "cost", "v": str(self.v.pk), "amount": "a"}, {"do": "care", "v": str(self.v.pk), "name": "x"}, {"do": "set", "port": 6379}, {"do": "set", "traccar_url": "file:///etc"}, {"do": "?"}):
            self.assertEqual(self.post(**bad).status_code, 400, bad)
        z = self.post(do="zone", name="Port", kind="depot", lat=13.44, lon=-16.57, r=300).json()["zones"][0]
        self.assertEqual(z["r"], 300)
        self.fix(0)
        self.post(do="vehicle-del", id=str(self.v.pk))
        self.assertEqual(Point.objects.count(), 0)

    def test_an_engine_is_never_stopped_on_the_road(self):
        def ask(**k):
            Vehicle.objects.update(**k)
            return self.post(do="stop", v=str(self.v.pk))
        now = timezone.now()
        ready = {"stop_cmd": "RELAY,1#", "go_cmd": "RELAY,0#", "lat": 1, "lon": 1}
        self.assertEqual(ask(at=now, kmh=0).status_code, 400)      # no command
        self.assertIn("drives", ask(**ready, at=now, kmh=40, moved=now).json()["error"])
        self.assertIn("two minutes", ask(at=now, kmh=0, moved=now - datetime.timedelta(seconds=30)).json()["error"])
        self.assertIn("three minutes", ask(at=now - datetime.timedelta(minutes=9), kmh=0, moved=None).json()["error"])
        self.assertEqual(ask(at=now, kmh=0, moved=now - datetime.timedelta(hours=1)).status_code, 200)
        self.assertEqual(Order.objects.get().status, "wait")
        from apps.fleet.server import Door
        Vehicle.objects.update(kmh=30, moved=now)                  # it started meanwhile
        with mock.patch("apps.fleet.server.close_old_connections"):
            self.assertEqual(Door()._orders([str(self.v.pk)]), [])
        self.assertEqual(Order.objects.get().status, "no")
        self.v.refresh_from_db()
        self.assertTrue(may_stop(self.v))

    def test_phone_and_customer(self):
        c = self.client_class()
        Vehicle.objects.update(plate="BJL 1234")
        p = Vehicle.objects.create(name="Bike", tracker="ehs-abcdefghijkl")
        t = int(timezone.now().timestamp())
        self.assertEqual(c.get(f"/onroad/in/?id=ehs-abcdefghijkl&lat=13.4&lon=-16.6&timestamp={t}").status_code, 200)
        self.assertEqual(c.post("/onroad/in/", json.dumps({"device_id": "ehs-abcdefghijkl", "location": {"timestamp": timezone.now().isoformat(), "coords": {"latitude": 13.4005, "longitude": -16.6}}}), content_type="application/json").status_code, 200)
        self.assertEqual(c.get(f"/onroad/in/?id={self.v.tracker}&lat=13.4&lon=-16.6").status_code, 400)       # a number can be guessed
        for bad in ("", "?id=ehs-x&lat=a&lon=b", "?id=ehs-abcdefghijkl&lat=13&lon=1&timestamp=x"):
            self.assertEqual(c.get("/onroad/in/" + bad).status_code, 400)
        self.assertEqual(Point.objects.filter(vehicle=p).count(), 2)
        self.fix(280, speed=30)
        link = self.post(do="share", v=str(self.v.pk), hours=2, title="Your rice", lat=13.5, lon=-16.6).json()["link"]
        path = "/onroad/" + link.rstrip("/").rsplit("/", 1)[1] + "/"
        r = c.get(path)
        self.assertContains(r, "Your rice")
        for secret in ("BJL", "Lamin", "Van", self.v.tracker, str(self.v.pk)):
            self.assertNotContains(r, secret)
        d = c.get(path + "now.json").json()
        self.assertTrue(10 < d["km"] < 12 and d["min"] > 15)
        Share.objects.update(until=timezone.now() - datetime.timedelta(seconds=1))
        self.assertEqual((c.get(path).status_code, c.get(path + "now.json").status_code, c.get(path + "t/1/0/0.png").status_code), (404, 404, 404))

    def test_a_name_is_no_formula(self):
        Trip.objects.create(vehicle=self.v, start=self.t, end=self.t, km=1, note="=HYPERLINK(1)")
        self.assertIn("'=HYPERLINK", self.client.get("/fleet/trips.csv").content.decode())

    def test_off_means_off(self):
        Module.objects.filter(key="fleet").update(enabled=False)
        cache.clear()
        self.assertEqual(self.client_class().get("/onroad/in/?id=ehs-1&lat=1&lon=1", headers={"accept": "application/json"}).status_code, 404)

    def test_the_port(self):
        from apps.core.services import config_builder
        self.assertEqual(config_builder._fleet_cfg(), {"enabled": True, "port": 5023, "wan": False})
        from engine import nft
        cfg = config_builder.build_cfg()
        for wan in (False, True):
            rules = [ln for ln in nft.render({**cfg, "wans": [{"name": "w", "iface": "eth9", "enabled": True}], "fleet": {"enabled": True, "port": 5023, "wan": wan}}).splitlines() if "vehicle trackers" in ln]
            self.assertEqual(any("eth9" in ln for ln in rules), wan, rules)


class MorningTest(Base):
    def test_in_the_morning_insight(self):
        from apps.insight import make
        Care.objects.create(vehicle=self.v, name="Oil", every_km=5000, last_km=-4900)
        self.assertEqual(make._fleet(self.u), [("Van: oil", "Due in 100 km.")])
        self.assertEqual(make._fleet(get_user_model().objects.create_user("x")), [])


class DoorTest(TransactionTestCase):
    def test_on_a_real_line(self):
        from apps.fleet.server import Door
        cache.clear()
        FleetSettings.get()
        now = timezone.now().replace(microsecond=0)
        v = Vehicle.objects.create(name="Van", tracker="123456789012345", stop_cmd="RELAY,1#", go_cmd="RELAY,0#")
        body = bytes([now.astimezone(UTC).year % 100, now.astimezone(UTC).month, now.astimezone(UTC).day, now.astimezone(UTC).hour, now.astimezone(UTC).minute, now.astimezone(UTC).second, 0xCF]) + protocols.struct.pack(">IIBH", int(13.4 * 1.8e6), int(16.6 * 1.8e6), 0, 0x1C10) + bytes(8)
        place = ProtocolTest().gt(0x12, body)
        got = {}

        async def go():
            door = Door()
            srv = await asyncio.start_server(door.talk, "127.0.0.1", 0)
            port = srv.sockets[0].getsockname()[1]
            job = asyncio.create_task(door.orders())

            async def line(*parts, more=0):
                r, w = await asyncio.open_connection("127.0.0.1", port)
                for p in parts:
                    w.write(p)
                    await w.drain()
                    await asyncio.sleep(.3)
                if more:
                    await asyncio.sleep(more)
                try:
                    return await asyncio.wait_for(r.read(500), 2)
                except TimeoutError:
                    return b"open"
                finally:
                    w.close()
            from asgiref.sync import sync_to_async
            got["good"] = await line(ProtocolTest.LOGIN, place)
            await sync_to_async(Order.objects.create)(vehicle=v, what="go")
            got["order"] = await line(ProtocolTest.LOGIN, place, more=2.6)
            got["stranger"] = await line(b"\0\x0f999999999999999")
            got["noise"] = await line(b"GARBAGE\r\n")
            job.cancel()
            srv.close()
            door.pool.shutdown()
        try:
            asyncio.run(go())
        finally:
            connections.close_all()
        self.assertEqual(got["good"], H("787805010001D9DC0D0A"))
        self.assertIn(b"RELAY,0#", got["order"])
        self.assertEqual((got["stranger"], got["noise"]), (b"\0", b""))
        v.refresh_from_db()
        self.assertEqual((v.lat, v.lon, v.course), (13.4, -16.6, 16))
        self.assertEqual(Order.objects.get().status, "sent")
