"""IP bindings with time limits (TapTap K, 20 Dec 2026): on a MikroTik and on the box's own hotspot — made here, or
found there (by hand, by TapTap) and given an end. Starts later, ends at a date or after a while, daily hours,
reminders, the router's own timer, retries when the router is out of reach."""
import contextlib
import datetime
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import IpBinding, MacRule
from apps.hotspot.services import bindings as B
from apps.mikrotik.models import MikroTik

U = get_user_model()


class Res:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def rows(self):
        return self.db.setdefault(self.path, [])

    def get(self, **q):
        if self.db.get("down"):
            raise OSError("timed out")
        return [dict(r) for r in self.rows() if all(r.get(k) == v for k, v in q.items())]

    def add(self, **kw):
        self.db["n"] = self.db.get("n", 0x10) + 1
        self.rows().append({"id": f"*{self.db['n']:X}", **kw})

    def set(self, id=None, **kw):
        for r in self.rows():
            if r["id"] == id:
                r.update(kw)

    def remove(self, id):
        self.db[self.path] = [r for r in self.rows() if r["id"] != id]


class Conn:
    def __init__(self, db):
        self.db = db

    def get_resource(self, path):
        return Res(self.db, path)


def router_db(version="7.12.1 (stable)"):
    return {"/system/resource": [{"version": version}], "/system/clock": [{"gmt-offset": "+00:00"}],
            "/ip/hotspot/ip-binding": [
                {"id": "*1", "mac-address": "AA:00:00:00:00:01", "type": "bypassed", "comment": "Office printer", "disabled": "false"},
                {"id": "*2", "mac-address": "AA:00:00:00:00:02", "type": "bypassed", "comment": "TapTap", "disabled": "false"},
            ],
            "/ip/hotspot/active": [{"mac-address": "AA:00:00:00:00:09", "address": "10.10.0.9", "user": "code123"}],
            "/ip/dhcp-server/lease": [{"mac-address": "AA:00:00:00:00:07", "address": "10.10.0.7", "host-name": "Awa-iPhone"}]}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="hotspot", defaults={"enabled": True})
        invalidate()
        self.boss = U.objects.create_superuser("boss", "", "pw")
        self.mt = MikroTik.objects.create(name="Kololi hAP", host="192.168.88.2", password="x")
        self.db = router_db()
        self.now = timezone.make_aware(datetime.datetime(2026, 12, 20, 10, 0))

        @contextlib.contextmanager
        def api(mt, timeout=8):
            if self.db.get("down"):
                raise OSError("timed out")
            yield Conn(self.db)
        self.agent = mock.patch("agent.client.call", return_value={}).start()
        self.notify = mock.patch("apps.core.background.notify").start()
        for p in (mock.patch("apps.mikrotik.services.routeros.api", api),):
            p.start()
        self.addCleanup(mock.patch.stopall)

    def binds(self):
        return self.db["/ip/hotspot/ip-binding"]

    def mine(self, b):
        return next((r for r in self.binds() if f"EHS #{b.code}" in r.get("comment", "")), None)

    def scheds(self):
        return self.db.get("/system/scheduler", [])


class RouterTests(Base):
    def test_free_access_for_two_hours(self):
        b = B.create({"place": str(self.mt.pk), "mac": "aa-00-00-00-00-07", "name": "Awa's phone", "duration": "2h"},
                     by=self.boss, now=self.now)
        self.assertEqual((b.state, b.mac, b.source), ("on", "AA:00:00:00:00:07", "ehs"))
        row = self.mine(b)
        self.assertEqual((row["type"], row["mac-address"], row["disabled"]), ("bypassed", "AA:00:00:00:00:07", "no"))
        self.assertIn("Awa's phone", row["comment"])
        self.assertIn("until 20 Dec 2026 12:00", row["comment"])       # Winbox and TapTap see when it ends
        s = self.scheds()[0]
        self.assertEqual((s["name"], s["start-date"], s["start-time"], s["interval"]), (f"ehs-bind-{b.code}", "2026-12-20", "12:00:00", "0s"))
        self.assertIn(f'remove [find comment~"EHS #{b.code}"]', s["on-event"])
        self.assertTrue(b.router_timer)
        # its end
        self.assertEqual(B.tick(self.now + datetime.timedelta(hours=1, minutes=5))["reminded"], 1)
        self.assertEqual(self.notify.call_args.args[0], self.boss.pk)
        r = B.tick(self.now + datetime.timedelta(hours=2, seconds=1))
        self.assertEqual(r["ended"], 1)
        b.refresh_from_db()
        self.assertEqual((b.state, b.ended_reason), ("ended", "Its time ended"))
        self.assertIsNone(self.mine(b))
        self.assertEqual(self.scheds(), [])                             # its timer goes with it
        self.assertEqual(len(self.binds()), 2)                          # the others are untouched

    def test_old_routeros_dates_and_switch_off_at_the_end(self):
        self.db.update(router_db("6.49.10 (long-term)"))
        self.db["/system/clock"] = [{"gmt-offset": "+01:00"}]
        b = B.create({"place": str(self.mt.pk), "address": "10.10.0.50", "kind": "regular", "at_end": "disable",
                      "ends_at": "2026-12-24T18:00"}, now=self.now)
        s = self.scheds()[0]
        self.assertEqual((s["start-date"], s["start-time"]), ("dec/24/2026", "19:00:00"))   # the router's own clock
        self.assertIn("disabled=yes", s["on-event"])
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 24, 18, 0, 1)))
        self.assertEqual(self.mine(b)["disabled"], "yes")                # kept, switched off

    def test_what_is_there_and_who_made_it(self):
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:07", "kind": "blocked"}, now=self.now)
        info = B.read(str(self.mt.pk))
        self.assertTrue(info["ok"])
        made = {r["mac"]: r["origin"] for r in info["rows"]}
        self.assertEqual(made, {"AA:00:00:00:00:01": "router", "AA:00:00:00:00:02": "taptap", "AA:00:00:00:00:07": "ehs"})
        self.assertEqual(next(r for r in info["rows"] if r["origin"] == "ehs")["record"], b)
        with self.assertRaises(B.BindingError) as e:                     # one binding per device
            B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:01"}, now=self.now)
        self.assertIn("made on the router", str(e.exception))
        devs = {d["mac"]: d for d in B.devices(str(self.mt.pk))}
        self.assertEqual(devs["AA:00:00:00:00:07"]["name"], "Awa-iPhone")
        self.assertEqual(devs["AA:00:00:00:00:09"]["where"], "logged in as code123")

    def test_an_end_for_a_tapTap_binding(self):
        b = B.adopt(str(self.mt.pk), "*2", duration="3h", now=self.now)
        self.assertEqual((b.source, b.ros_id, b.state), ("taptap", "*2", "on"))
        self.assertEqual(self.binds()[1]["comment"], "TapTap")          # TapTap's own comment is left alone
        B.tick(self.now + datetime.timedelta(hours=3, minutes=1))
        b.refresh_from_db()
        self.assertEqual(b.state, "ended")
        self.assertEqual([r["id"] for r in self.binds()], ["*1"])
        with self.assertRaises(B.BindingError):
            B.adopt(str(self.mt.pk), "*1", now=self.now)               # neither an end nor hours

    def test_an_end_for_a_router_binding_with_an_address_range(self):
        self.binds().append({"id": "*3", "address": "10.5.50.100-10.5.50.120", "to-address": "", "type": "bypassed",
                             "comment": "Shop tablets", "disabled": "false", "server": "hs-server"})
        b = B.adopt(str(self.mt.pk), "*3", duration="1d", now=self.now)
        b.refresh_from_db()
        self.assertEqual(b.address, "10.5.50.100-10.5.50.120")
        b.clean_fields(exclude=["by", "router"])

    def test_starts_later_and_daily_hours(self):
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:30", "name": "Staff tablet",
                      "starts_at": "2026-12-21T00:00", "time_from": "08:00", "time_to": "17:00", "days": [0, 1, 2, 3, 4]},
                     now=self.now)
        self.assertEqual(b.state, "scheduled")
        self.assertIsNone(self.mine(b))
        mon_9 = timezone.make_aware(datetime.datetime(2026, 12, 21, 9, 0))
        B.tick(mon_9)
        b.refresh_from_db()
        self.assertEqual(b.state, "on")
        self.assertIn("08:00–17:00 Mon–Fri", self.mine(b)["comment"])
        B.tick(mon_9 + datetime.timedelta(hours=9))                     # 18:00
        b.refresh_from_db()
        self.assertEqual((b.state, self.mine(b)["disabled"]), ("off", "yes"))
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 26, 9, 0)))   # Saturday
        b.refresh_from_db()
        self.assertEqual(b.state, "off")
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 28, 8, 30)))  # Monday again
        self.assertEqual(self.mine(b)["disabled"], "no")
        night = IpBinding(time_from=datetime.time(22, 0), time_to=datetime.time(6, 0), days=[4])     # Friday nights
        self.assertTrue(B.in_hours(night, timezone.make_aware(datetime.datetime(2026, 12, 26, 3, 0))))   # Sat 03:00
        self.assertFalse(B.in_hours(night, timezone.make_aware(datetime.datetime(2026, 12, 27, 3, 0))))  # Sun 03:00

    def test_made_outside_its_hours_it_waits_on_the_router_switched_off(self):
        sun_18 = timezone.make_aware(datetime.datetime(2026, 12, 20, 18, 0))
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:31", "name": "Awa (staff)", "time_from": "08:00",
                      "time_to": "17:00", "days": [0, 1, 2, 3, 4], "duration": "30d", "at_end": "disable"}, now=sun_18)
        self.assertEqual(b.state, "off")
        row = self.mine(b)                                              # Winbox and TapTap see it, with its hours
        self.assertEqual(row["disabled"], "yes")
        self.assertIn("08:00–17:00 Mon–Fri", row["comment"])
        self.assertEqual(len(self.scheds()), 1)                          # and the router's own end is set
        self.assertIn("disabled=yes", self.scheds()[0]["on-event"])
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 21, 8, 1)))
        b.refresh_from_db()
        self.assertEqual((b.state, self.mine(b)["disabled"]), ("on", "no"))
        self.assertEqual(len(self.binds()), 3)                           # the same row, not a second one

    def test_again_for_an_hour_after_the_end(self):
        row = next(r for r in B.read(str(self.mt.pk))["rows"] if r["origin"] == "taptap")
        b = B.adopt(str(self.mt.pk), row["id"], duration="1h", now=self.now)
        B.tick(self.now + datetime.timedelta(hours=1, seconds=1))
        b.refresh_from_db()
        self.assertEqual((b.state, len(self.binds())), ("ended", 1))     # TapTap's binding came off at its end
        B.extend(b, "1h")                                               # "Again for 1 hour" in the history
        b.refresh_from_db()
        self.assertEqual((b.state, b.source), ("on", "ehs"))
        self.assertEqual(self.mine(b)["mac-address"], "AA:00:00:00:00:02")

    def test_out_of_reach_then_it_ends_anyway(self):
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:40", "duration": "30m"}, now=self.now)
        self.db["down"] = True
        r = B.tick(self.now + datetime.timedelta(minutes=31))
        b.refresh_from_db()
        self.assertEqual((r["errors"], b.state), (1, "on"))
        self.assertIn("trying every minute (its own timer ends it too)", b.error)
        self.db["down"] = False
        B.tick(self.now + datetime.timedelta(minutes=32))
        b.refresh_from_db()
        self.assertEqual(b.state, "ended")

    def test_removed_on_the_router_then_put_back(self):
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:50", "name": "Guest"}, now=self.now)
        self.db["/ip/hotspot/ip-binding"] = [r for r in self.binds() if "EHS" not in r["comment"]]
        B.read(str(self.mt.pk))
        b.refresh_from_db()
        self.assertEqual(b.state, "gone")
        B.put_back(b)
        self.assertEqual(b.state, "on")
        self.assertIsNotNone(self.mine(b))

    def test_pause_resume_extend_end_forget(self):
        b = B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:60", "duration": "1h"}, now=self.now)
        B.pause(b)
        self.assertEqual((b.state, self.mine(b)["disabled"]), ("paused", "yes"))
        B.resume(b, now=self.now)
        self.assertEqual((b.state, self.mine(b)["disabled"]), ("on", "no"))
        end = b.ends_at
        B.extend(b, "1d", now=self.now)
        self.assertEqual(b.ends_at, end + datetime.timedelta(days=1))
        self.assertIn("until 21 Dec 2026 11:00", self.mine(b)["comment"])
        self.assertEqual(self.scheds()[0]["start-date"], "2026-12-21")
        B.end_now(b)
        self.assertEqual(b.state, "ended")
        B.extend(b, "2h", now=self.now)                                   # an ended one comes back
        self.assertEqual(b.state, "on")
        B.forget(b)
        self.assertFalse(IpBinding.objects.filter(pk=b.pk).exists())
        self.assertIsNone(self.mine(b))

    def test_refusals(self):
        self.mt.mode = "monitor"
        self.mt.save()
        with self.assertRaises(B.BindingError):
            B.create({"place": str(self.mt.pk), "mac": "AA:00:00:00:00:70"}, now=self.now)
        self.mt.mode = "hotspot"
        self.mt.save()
        for bad, word in (({"mac": "nope"}, "not a MAC"), ({}, "MAC address or its IP"), ({"mac": "AA:00:00:00:00:71", "duration": "soon"}, "length of time"),
                          ({"mac": "AA:00:00:00:00:71", "starts_at": "2026-12-25T10:00", "ends_at": "2026-12-24T10:00"}, "before it starts")):
            with self.assertRaises(B.BindingError) as e:
                B.create({"place": str(self.mt.pk), **bad}, now=self.now)
            self.assertIn(word, str(e.exception))
        self.assertEqual(IpBinding.objects.count(), 0)


    def test_the_terminal(self):
        from io import StringIO

        from django.core.management import CommandError, call_command
        out = StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "binding", "add", "kololi", "AA:00:00:00:00:40", "--for", "3h", "--name", "Lamin")
            call_command("ehs", "binding", "add", "Kololi hAP", "AA:00:00:00:00:41", "--type", "block",
                         "--until", "2030-01-01 12:00", "--then", "off")
            call_command("ehs", "binding", "add", "box", "BB:00:00:00:00:41", "--hours", "08:00-17:00", "--days", "mon-fri")
            call_command("ehs", "binding", "adopt", "kololi", "aa:00:00:00:00:01", "--for", "1d")
            call_command("ehs", "binding", "list")
        text = out.getvalue()
        lamin = IpBinding.objects.get(name="Lamin")
        self.assertIn(lamin.code, text)
        self.assertEqual(IpBinding.objects.get(mac="AA:00:00:00:00:41").at_end, "disable")
        staff = IpBinding.objects.get(router=None)
        self.assertEqual((staff.days, str(staff.time_from)), ([0, 1, 2, 3, 4], "08:00:00"))
        self.assertEqual(IpBinding.objects.get(mac="AA:00:00:00:00:01").source, "router")      # the office printer
        self.assertIn("Office printer", text)
        self.assertIn("TapTap", text)
        with mock.patch("sys.stdout", StringIO()):
            call_command("ehs", "binding", "extend", lamin.code, "1d")
            call_command("ehs", "binding", "end", lamin.code.lower())
        lamin.refresh_from_db()
        self.assertEqual(lamin.state, "ended")
        self.assertIsNone(self.mine(lamin))
        with self.assertRaisesRegex(CommandError, "No place called"):
            call_command("ehs", "binding", "add", "nowhere", "AA:00:00:00:00:42")
        with self.assertRaisesRegex(CommandError, "already has a binding"):
            call_command("ehs", "binding", "add", "kololi", "AA:00:00:00:00:02")


class BoxTests(Base):
    def test_on_the_box_hotspot(self):
        b = B.create({"place": "box", "mac": "BB:00:00:00:00:01", "name": "Manager's laptop", "duration": "1d"}, now=self.now)
        r = MacRule.objects.get(mac="bb:00:00:00:00:01")
        self.assertEqual(r.action, "bypass")
        self.assertIn(f"EHS #{b.code}", r.comment)
        self.agent.assert_called_with("mac_bypass", mac_addr="BB:00:00:00:00:01", bypass=True, timeout=10)
        rows = B.read("box")["rows"]
        self.assertEqual((rows[0]["origin"], rows[0]["record"]), ("ehs", b))
        B.tick(self.now + datetime.timedelta(days=1, seconds=1))
        self.assertFalse(MacRule.objects.exists())
        self.agent.assert_called_with("mac_bypass", mac_addr="BB:00:00:00:00:01", bypass=False, timeout=10)
        with self.assertRaises(B.BindingError):
            B.create({"place": "box", "address": "10.5.0.9"}, now=self.now)          # the box binds by MAC
        with self.assertRaises(B.BindingError):
            B.create({"place": "box", "mac": "BB:00:00:00:00:02", "kind": "regular"}, now=self.now)

    def test_a_taptap_rule_on_the_box_gets_an_end(self):
        MacRule.objects.create(mac="bb:00:00:00:00:03", action="block", comment="TapTap")
        row = B.read("box")["rows"][0]
        self.assertEqual(row["origin"], "taptap")
        b = B.adopt("box", row["id"], ends_at="2026-12-20T15:00", now=self.now)
        self.assertEqual((b.kind, b.source), ("blocked", "taptap"))
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 20, 15, 0, 1)))
        self.assertFalse(MacRule.objects.exists())
        self.agent.assert_called_with("mac_block", mac_addr="BB:00:00:00:00:03", block=False, timeout=10)


    def test_an_end_for_a_rule_on_the_box_fits_its_record(self):
        # "Give it an end" on a This box row failed on PostgreSQL: the MAC rule's id (a UUID, 36 characters) did not
        # fit ros_id (20) — "value too long for type character varying(20)". SQLite never checks, so check here.
        rule = MacRule.objects.create(mac="bb:00:00:00:00:06", action="bypass", comment="Faa Camara")
        row = next(r for r in B.read("box")["rows"] if r["mac"] == "BB:00:00:00:00:06")
        b = B.adopt("box", row["id"], duration="1w", at_end="disable", now=self.now)
        self.assertEqual(b.ros_id, str(rule.pk))
        b.refresh_from_db()
        b.clean_fields(exclude=["by", "router"])                     # every value fits its column
        self.assertEqual((b.kind, b.at_end, b.ends_at), ("bypassed", "disable", self.now + datetime.timedelta(weeks=1)))

    def test_a_rule_already_there_is_said_at_once_and_left_alone(self):
        MacRule.objects.create(mac="bb:00:00:00:00:04", action="bypass", comment="TapTap")
        sun_18 = timezone.make_aware(datetime.datetime(2026, 12, 20, 18, 0))
        with self.assertRaisesRegex(B.BindingError, "made on TapTap"):     # at 18:00, not at 08:00 when it would go on
            B.create({"place": "box", "mac": "BB:00:00:00:00:04", "time_from": "08:00", "time_to": "17:00"}, now=sun_18)
        b = B.create({"place": "box", "mac": "BB:00:00:00:00:05", "time_from": "08:00", "time_to": "17:00"}, now=sun_18)
        self.assertEqual(b.state, "off")
        self.assertFalse(MacRule.objects.filter(mac="bb:00:00:00:00:05").exists())   # the box keeps an off one off its list
        MacRule.objects.create(mac="bb:00:00:00:00:05", action="block", comment="TapTap")  # TapTap blocks it meanwhile
        B.tick(timezone.make_aware(datetime.datetime(2026, 12, 21, 9, 0)))
        b.refresh_from_db()
        self.assertEqual(MacRule.objects.get(mac="bb:00:00:00:00:05").action, "block")  # TapTap's rule stays
        self.assertIn("already has a rule", b.error)
        B.end_now(b)
        self.assertTrue(MacRule.objects.filter(mac="bb:00:00:00:00:05").exists())


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.boss)

    def post(self, url, d):
        return self.c.post(url, json.dumps(d), content_type="application/json", HTTP_ACCEPT="application/json")

    def test_the_page_and_its_calls(self):
        self.assertContains(self.c.get("/hotspot/bindings/"), "IP bindings")
        data = self.c.get(f"/hotspot/bindings/place/{self.mt.pk}/").json()
        self.assertEqual(sorted(r["origin"] for r in data["rows"]), ["router", "taptap"])
        r = self.post("/hotspot/bindings/new/", {"place": str(self.mt.pk), "mac": "AA:00:00:00:00:07", "name": "Awa",
                                                "duration": "3h"})
        self.assertTrue(r.json()["ok"], r.json())
        bid = r.json()["binding"]["id"]
        self.assertEqual(r.json()["binding"]["left"] // 60, 179)
        self.assertEqual(self.post(f"/hotspot/bindings/{bid}/do/", {"action": "extend", "duration": "1d"}).json()["binding"]["state"], "on")
        self.assertEqual(self.post(f"/hotspot/bindings/{bid}/do/", {"action": "pause"}).json()["binding"]["state"], "paused")
        self.assertEqual(self.post(f"/hotspot/bindings/{bid}/do/", {"action": "nonsense"}).status_code, 400)
        r = self.post(f"/hotspot/bindings/place/{self.mt.pk}/adopt/", {"row": "*2", "duration": "2h"})
        self.assertEqual(r.json()["binding"]["source"], "taptap")
        devs = self.c.get(f"/hotspot/bindings/place/{self.mt.pk}/devices/").json()["devices"]
        self.assertIn("AA:00:00:00:00:07", [d["mac"] for d in devs])
        bad = self.post("/hotspot/bindings/new/", {"place": str(self.mt.pk), "mac": "AA:00:00:00:00:01"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("give that one an end", bad.json()["error"])
        self.assertEqual(self.post(f"/hotspot/bindings/{bid}/do/", {"action": "forget"}).json()["ok"], True)
        self.assertFalse(IpBinding.objects.filter(pk=bid).exists())

    def test_the_menu(self):
        from apps.core.menu import MENU
        self.assertIn("/hotspot/bindings/", [i[2] for _t, _m, items in MENU for i in items])
