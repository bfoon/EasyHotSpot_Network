"""Per-router choice: the box decides, the router decides (box records), or the router on its own."""
import itertools
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Plan, Session, Voucher
from apps.hotspot.services.vouchers import create_batch
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import brain, routeros
from apps.mikrotik.services import vouchers as vc

from .test_mikrotik import FakeConn, FakeResource, _ctx

_ids = itertools.count(100)


class Res(FakeResource):
    def _no_comment(self, kw):
        if self.path == "/ip/hotspot/user/profile" and "comment" in kw:     # as RouterOS: no comments here
            raise Exception("('Error \"unknown parameter comment\" executing command', b'unknown parameter comment')")

    def set(self, id=None, **kw):
        self._no_comment(kw)
        return super().set(id=id, **kw)

    def add(self, **kw):
        self._no_comment(kw)
        self.db.setdefault(self.path, []).append({"id": f"*{next(_ids)}", **kw})

    def remove(self, id):
        self.db[self.path] = [r for r in self.db.get(self.path, []) if r["id"] != id]


class Conn(FakeConn):
    def get_resource(self, path):
        return Res(self.db, path)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.1.20", password="pw", box_address="192.168.1.5",
                                          setup={"radius": "192.168.1.5"})
        self.other = MikroTik.objects.create(name="Market", host="192.168.1.21", password="pw")
        self.hour = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, down_kbps=4096,
                                        up_kbps=1024, max_devices=1)
        self.day = Plan.objects.create(name="Day Pass", price=25, plan_type="validity", minutes=1440, data_mb=2048,
                                       max_devices=2)
        self.db = {"/ip/hotspot/user": [{"id": "*1", "name": "admin-guest", "profile": "default", "comment": ""}],
                   "/ip/hotspot/user/profile": [{"id": "*p0", "name": "default"}, {"id": "*p1", "name": "ehs-vip"}]}
        p = mock.patch.object(vc, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
        p.start()
        self.addCleanup(p.stop)

    def users(self):
        return {u["name"]: u for u in self.db["/ip/hotspot/user"] if (u.get("comment") or "").startswith("EHS:")}

    def mode(self, **o):
        self.mt.vouchers = {**vc.DEFAULTS, **o}
        self.mt.save()


class CopyTests(Base):
    def test_router_mode_copies_codes_with_limits_and_sends_only_differences(self):
        b = create_batch(plan=self.hour, quantity=3)
        d = create_batch(plan=self.day, quantity=1).vouchers.get()
        self.mode(validate="router")
        r = vc.sync(self.mt)
        self.assertEqual((r["added"], r["copies"]), (4, 4))
        u = self.users()[d.code]
        self.assertEqual(u["password"], "")                                     # both login pages send no password
        self.assertEqual((u["limit-uptime"], u["limit-bytes-total"]), ("86400s", str(2048 * 1048576)))
        self.assertEqual(u["disabled"], "no")
        prof = {p["name"]: p for p in self.db["/ip/hotspot/user/profile"]}
        self.assertNotIn("comment", prof[vc.profile_name(self.hour)])
        self.assertEqual(prof[vc.profile_name(self.hour)]["rate-limit"], "1024k/4096k")
        self.assertEqual(prof[vc.profile_name(self.day)]["shared-users"], "2")
        self.assertIn("admin-guest", [x["name"] for x in self.db["/ip/hotspot/user"]])   # yours: untouched
        r = vc.sync(self.mt)
        self.assertEqual((r["added"], r["updated"], r["removed"]), (0, 0, 0))   # nothing changed: nothing sent
        # a code disabled on the box: taken off the router and its customer logged out
        v = b.vouchers.first()
        self.db["/ip/hotspot/active"] = [{"id": "*a1", "user": v.code, "address": "10.5.50.9"}]
        v.status = "disabled"
        v.save()
        r = vc.sync(self.mt)
        self.assertEqual((r["removed"], r["kicked"]), (1, 1))
        self.assertNotIn(v.code, self.users())

    def test_limits_sit_on_top_of_what_the_router_counted(self):
        v = create_batch(plan=self.hour, quantity=1).vouchers.get()
        self.mode(validate="router")
        vc.sync(self.mt)
        row = self.users()[v.code]
        row.update({"uptime": "10m", "bytes-in": "1000", "bytes-out": "5000"})
        v.status, v.used_seconds = "active", 600
        v.save()
        vc.sync(self.mt)
        self.assertEqual(vc.secs(self.users()[v.code]["limit-uptime"]), 3600)    # 600 counted + 3000 left

    def test_plans_filter_scope_password_and_cap(self):
        create_batch(plan=self.hour, quantity=5)
        create_batch(plan=self.day, quantity=2)
        mine = create_batch(plan=self.day, quantity=1, router=self.mt).vouchers.get()
        theirs = create_batch(plan=self.day, quantity=1, router=self.other).vouchers.get()
        self.mode(validate="router", plans=[str(self.day.pk)], password="blank")
        vc.sync(self.mt)
        got = self.users()
        self.assertEqual(len(got), 3)
        self.assertNotIn(theirs.code, got)                                       # another router's codes never come here
        self.assertEqual(got[mine.code]["password"], "")
        self.mode(validate="router", scope="own")
        vc.sync(self.mt)
        self.assertEqual(list(self.users()), [mine.code])
        self.mode(validate="router", max=2)
        create_batch(plan=self.hour, quantity=4)
        self.assertEqual(vc.sync(self.mt)["copies"], 2)

    def test_name_clash_with_your_own_user_is_left_alone(self):
        v = create_batch(plan=self.hour, quantity=1).vouchers.get()
        self.db["/ip/hotspot/user"].append({"id": "*9", "name": v.code, "profile": "default"})
        self.mode(validate="router")
        self.assertEqual(vc.sync(self.mt)["conflicts"], [v.code])

    def test_backup_codes_never_sit_in_the_users_list_while_the_box_answers(self):
        # a user that exists on the router (even disabled) is checked there and RADIUS is never asked
        b = create_batch(plan=self.hour, quantity=130)
        self.mode(validate="router")
        vc.sync(self.mt)                                                     # copies from an earlier mode…
        self.mode(validate="box", backup=True)
        r = vc.sync(self.mt)
        self.assertEqual((self.users(), r["removed"], r["kicked"]), ({}, 130, 0))   # …gone, nobody thrown off
        scripts = self.db["/system/script"]
        self.assertEqual([x["name"] for x in scripts], ["ehs-backup-001", "ehs-backup-002", "ehs-backup-003"])
        code = b.vouchers.first().code
        self.assertIn(f'name="{code}"', "\n".join(x["source"] for x in scripts))
        self.assertTrue(scripts[0]["source"].startswith(":do { /ip hotspot user add "))
        nw = self.db["/tool/netwatch"]
        self.assertEqual((len(nw), nw[0]["host"]), (1, "192.168.1.5"))
        self.assertIn("/system script run", nw[0]["down-script"])
        self.assertIn('/ip hotspot user remove [find where comment~"^EHS:"]', nw[0]["up-script"])
        vc.sync(self.mt)                                                     # unchanged: scripts not rewritten
        self.assertEqual([x["id"] for x in self.db["/system/script"]], [x["id"] for x in scripts])
        r = vc.remove_all(self.mt)
        self.assertEqual((self.db["/system/script"], self.db["/tool/netwatch"]), ([], []))
        # our plan profiles gone too; yours stay, even one whose name starts with "ehs-"
        self.assertEqual([p["name"] for p in self.db["/ip/hotspot/user/profile"]], ["default", "ehs-vip"])

    def test_two_saves_at_once_never_clash_on_the_backup_scripts(self):
        """TapTap K, 19 Dec 2026: "item with such name already exists" (ehs-backup-016) and "no such item" on remove:
        a save and the 2-minute check wrote the backup scripts together."""
        create_batch(plan=self.hour, quantity=130)
        self.mode(validate="box", backup=True)
        vc.sync(self.mt)
        names = [x["name"] for x in self.db["/system/script"]]
        create_batch(plan=self.hour, quantity=5)                             # the codes changed: rewrite them

        orig_remove, orig_add = Res.remove, Res.add

        def remove(res, id):                                                 # the other run removed it first
            if res.path == "/system/script":
                orig_remove(res, id)
                raise Exception("('Error \"no such item (4)\" executing command', b'no such item (4)')")
            return orig_remove(res, id)

        def add(res, **kw):                                                  # …and added one of the same name
            if res.path == "/system/script" and any(r.get("name") == kw.get("name") for r in res.db.get(res.path, [])):
                raise Exception("('Error \"failure: item with such name already exists\"', b'failure')")
            if res.path == "/system/script" and kw.get("name") == "ehs-backup-002" and not getattr(add, "done", 0):
                add.done = 1                                                 # the other run got there first
                orig_add(res, name=kw["name"], source="old")
                raise Exception("('Error \"failure: item with such name already exists\"', b'failure')")
            return orig_add(res, **kw)
        with mock.patch.object(Res, "remove", remove), mock.patch.object(Res, "add", add):
            vc.sync(self.mt)
        scripts = self.db["/system/script"]
        self.assertEqual(sorted(x["name"] for x in scripts), names)          # one of each, ours
        self.assertNotIn("old", [x["source"] for x in scripts])

    def test_a_second_save_waits_its_turn(self):
        cache.set(f"ehs:mt:vsync:{self.mt.pk}", 1, 300)                      # one is running
        with self.assertRaises(vc.SyncBusy):
            vc.sync(self.mt, wait=0)
        cache.delete(f"ehs:mt:vsync:{self.mt.pk}")
        vc.sync(self.mt, wait=0)
        self.assertIsNone(cache.get(f"ehs:mt:vsync:{self.mt.pk}"))           # free again after

    def test_password_follows_the_login_page_the_router_really_shows(self):
        v = create_batch(plan=self.hour, quantity=1).vouchers.get()
        self.mode(validate="router", password="code")                        # saved by the first version
        self.mt.login_page = True
        self.mt.setup = {**self.mt.setup, "login_page_v": 1}                 # old EasyHotSpot page: sends the code
        self.mt.save()
        vc.sync(self.mt)
        self.assertEqual(self.users()[v.code]["password"], v.code)
        self.users()[v.code].pop("password")                                 # RouterOS 7 hides passwords…
        self.mt.setup = {**self.mt.setup, "login_page_v": 2}                 # …page reinstalled: sends nothing
        self.mt.save()
        self.assertEqual(vc.sync(self.mt)["updated"], 1)                     # …so the change is pushed anyway
        self.assertEqual(self.users()[v.code]["password"], "")

    def test_codes_made_for_one_router_work_only_there(self):
        v = create_batch(plan=self.hour, quantity=1, router=self.mt).vouchers.get()
        with self.assertRaisesMessage(brain.Refuse, "for the Shop Wi-Fi"):
            brain.authorize(self.other, v.code, "aa:bb:cc:00:00:01", "10.0.0.5", lambda c: True)
        self.assertEqual(brain.authorize(self.mt, v.code, "aa:bb:cc:00:00:01", "10.0.0.5", lambda c: True)["kind"], "voucher")
        from apps.hotspot.services.auth import LoginError, login_voucher
        with mock.patch("apps.hotspot.services.auth.network_for_ip", return_value=mock.Mock(pk=1)):
            with self.assertRaisesMessage(LoginError, "for the Shop Wi-Fi"):
                login_voucher(v.code, "10.9.0.5")

    def test_new_batch_reaches_the_router_by_itself(self):
        self.mode(validate="router")
        with mock.patch("apps.mikrotik.tasks.sync_vouchers.apply_async") as go:
            with self.captureOnCommitCallbacks(execute=True):
                create_batch(plan=self.hour, quantity=20)
            v = Voucher.objects.first()
            v.used_bytes = 5
            v.save(update_fields=["used_bytes", "updated"])                     # usage ticks don't trigger
        self.assertEqual(go.call_count, 1)


class UsageTests(Base):
    def test_router_decided_login_starts_the_voucher_when_usage_arrives(self):
        v = create_batch(plan=self.day, quantity=1).vouchers.get()
        brain.account(self.mt, "start", "81a0", v.code, "AA:BB:CC:00:00:02", "10.5.50.3", 0, 0, 0)
        v.refresh_from_db()
        self.assertEqual(v.status, "active")
        self.assertIsNotNone(v.expires_at)
        self.assertIn("aa:bb:cc:00:00:02", v.bound_macs)

    def test_router_on_its_own_box_reads_who_is_online(self):
        v = create_batch(plan=self.hour, quantity=1).vouchers.get()
        self.mode(validate="router_only")
        row = {"id": "*a7", "user": v.code, "mac-address": "AA:BB:CC:00:00:03", "address": "10.5.50.4",
               "uptime": "5m", "bytes-in": "1000", "bytes-out": "200000"}
        self.db["/ip/hotspot/active"] = [row]
        self.assertEqual(vc.read_active(self.mt)["online"], 1)
        row.update({"uptime": "8m", "bytes-out": "500000"})
        vc.read_active(self.mt)
        s = Session.objects.get(nas=self.mt)
        self.assertEqual((s.status, s.seconds, s.bytes_down), ("active", 480, 500000))
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds), ("active", 480))
        row.update({"uptime": "61m"})                                            # time finished → logged out
        self.assertEqual(vc.read_active(self.mt)["kicked"], 1)
        self.db["/ip/hotspot/active"] = []
        self.assertEqual(vc.read_active(self.mt)["ended"], 1)
        s.refresh_from_db()
        self.assertEqual(s.status, "ended")

    def test_every_hotspot_router_shows_logins_it_approved_itself(self):
        from apps.hotspot.models import Member
        Member.objects.create(username="ali", password="x", plan=self.hour)
        self.mode(validate="box")                                               # the default — no copies at all
        self.db["/ip/hotspot/active"] = [
            {"id": "*b1", "user": "ali", "mac-address": "AA:BB:CC:00:00:04", "address": "10.5.50.7",
             "uptime": "2m", "bytes-in": "500", "bytes-out": "9000", "radius": "false"},     # made on the router
            {"id": "*b2", "user": "X7K9", "mac-address": "AA:BB:CC:00:00:05", "address": "10.5.50.8",
             "uptime": "1m", "bytes-in": "1", "bytes-out": "2", "radius": "true"}]          # RADIUS: accounting has it
        self.assertEqual(vc.read_active(self.mt)["online"], 1)
        s = Session.objects.get(nas=self.mt)
        self.assertEqual((s.label, s.member, s.voucher, s.bytes_down), ("ali", None, None, 9000))   # not the member
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        row = self.client.get("/hotspot/sessions/?format=json").json()["sessions"][0]
        self.assertEqual((row["label"], row["plan"], row["network"]), ("ali", "Router user", "MikroTik Shop"))
        with mock.patch.object(routeros, "kick") as kick, mock.patch("threading.Thread") as t:
            t.side_effect = lambda target, daemon: mock.Mock(start=target)
            self.client.post("/hotspot/sessions/", {"session": str(s.pk), "action": "kick"})
        kick.assert_called_once_with(self.mt, "10.5.50.7", "aa:bb:cc:00:00:04")       # over the API, not RADIUS

    def test_durations(self):
        for v, n in [("1w2d3h4m5s", 788645), ("1d02:03:04", 93784), ("00:05:00", 300), ("3600", 3600), ("90s", 90), ("", 0)]:
            self.assertEqual(vc.secs(v), n)


class PageTests(Base):
    def test_only_the_saved_mode_shows_chosen_and_choosing_the_box_makes_it_the_brain(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss2", "c@x.gm", "pw"))
        self.mode(validate="router", backup=True)                     # the state in the field
        html = self.client.get(f"/mikrotik/{self.mt.pk}/vouchers/").content.decode()
        self.assertEqual(html.count('name="validate" value='), 3)
        self.assertEqual(html.count("checked data-title"), 1)          # one card chosen: the router
        self.assertIn('value="router" checked', html)
        box_card = html[html.index('value="box"'):html.index('value="router"')]
        self.assertNotIn('name="backup"', box_card)                    # the switch no longer sits inside a card
        self.assertIn('id="backup-row"', html)
        create_batch(plan=self.hour, quantity=3)
        vc.sync(self.mt)
        self.assertEqual(len(self.users()), 3)
        with mock.patch.object(routeros, "connect", return_value=1) as connect:
            self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "save", "validate": "box"})
        connect.assert_called_once()                                   # the router's hotspot asks the box again
        self.mt.refresh_from_db()
        self.assertEqual((self.mt.vouchers["validate"], self.mt.vouchers["backup"]), ("box", False))
        self.assertEqual(self.users(), {})                             # no copies left for the router to check


    def test_choose_mode_and_make_codes_for_the_router(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/vouchers/"), "Who checks the code")
        r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "save", "validate": "router",
                                                                     "plans": [str(self.hour.pk)], "max": "500"})
        self.assertEqual(r.status_code, 302)
        self.mt.refresh_from_db()
        self.assertEqual((self.mt.vouchers["validate"], self.mt.vouchers["max"]), ("router", 500))
        r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "generate", "plan": str(self.hour.pk),
                                                                     "quantity": "10", "only_here": "on"})
        self.assertTrue(r["Location"].startswith("/hotspot/batches/"))
        self.assertEqual(len(self.users()), 10)
        self.assertEqual(self.mt.batches.get().quantity, 10)
