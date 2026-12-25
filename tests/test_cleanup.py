"""System › Clean-up (apps/core/cleanup.py, agent/disk.py): stale codes, router leftovers, box leftovers, old files."""
import io
import json
import os
import shutil
import tempfile
import time
from contextlib import redirect_stdout
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from agent import disk
from apps.core import cleanup as C
from apps.core.models import AuditLog, Module, UserProfile
from apps.core.modules import invalidate
from apps.hotspot.models import IpBinding, LoginAttempt, Plan, Session, TrialUsage, Voucher, WalledGarden
from apps.hotspot.services.vouchers import create_batch
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import routeros

from .test_mikrotik import FakeConn, FakeResource, _ctx

DAY = 86400
DATA = tempfile.mkdtemp(prefix="ehs-cleanup-")


def put(path, size=100, age_days=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
    t = time.time() - age_days * DAY
    os.utime(path, (t, t))
    return path


class Res(FakeResource):
    def call(self, cmd, args=None):
        if cmd == "print":                               # read_menus with only some fields
            return self.get()
        return super().call(cmd, args)


class Conn(FakeConn):
    def get_resource(self, path):
        return Res(self.db, path)


class AgentDisk(TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.r = lambda p: self.root + p                 # noqa: E731

    def test_each_one_takes_only_what_it_says(self):
        r = self.r
        jd = r("/var/log/journal/m1")
        keep = [put(f"{jd}/system.journal", 300 * 1024 * 1024), put(r("/var/log/syslog"), 10, 30),
                put(r("/var/log/syslog.1"), 10, 2), put(r("/var/cache/apt/archives/lock"), 0),
                put(r("/var/lib/systemd/coredump/core.new"), 10, 0),
                put(r(disk.UPDATES + "/staging/abc123/app.tar"), 10, 0), put(r(disk.UPDATES + "/logs/new.log"), 10, 3)]
        gone = [put(f"{jd}/system@0001.journal", 100, 40), put(r("/var/log/syslog.3.gz"), 10, 9),
                put(r("/var/log/nginx/access.log.2.gz"), 10, 30), put(r("/var/cache/apt/archives/x_1.deb"), 5000),
                put(r("/var/lib/systemd/coredump/core.old"), 10, 3), put(r("/var/crash/app.crash"), 10, 3),
                put(r(disk.UPDATES + "/staging/dead999/app.tar"), 10, 3), put(r(disk.UPDATES + "/logs/old.log"), 10, 120)]
        os.utime(r(disk.UPDATES + "/staging/dead999"), (time.time() - 3 * DAY,) * 2)
        p = disk.clean("apt-cache", root=self.root)
        self.assertEqual((p["count"], p["dry_run"], p["items"][0]["name"]), (1, True, "/var/cache/apt/archives/x_1.deb"))
        self.assertTrue(os.path.exists(gone[3]))                       # a preview touches nothing
        for what in disk.SAFE:
            disk.clean(what, dry_run=False, root=self.root)
        self.assertTrue(all(os.path.exists(x) for x in keep))
        self.assertFalse(any(os.path.exists(x) for x in gone))

    def test_snapshots_keep_the_newest_and_the_dry_agent_never_looks_at_the_real_disk(self):
        snap = self.r(disk.UPDATES + "/rollback")
        for i, tag in enumerate(("a", "b", "c")):
            put(f"{snap}/{tag}.code.tar.gz", 100, 10 - i)
            put(f"{snap}/{tag}.db", 1000, 10 - i)
        res = disk.clean("update-snapshots", dry_run=False, root=self.root)
        self.assertEqual(sorted(os.listdir(snap)), ["c.code.tar.gz", "c.db"])
        self.assertEqual(res["freed"] > 2000, True)
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        with mock.patch.dict(os.environ, {"EHS_DISK_ROOT": ""}):
            out = a.handle({"cmd": "disk_clean", "args": {"what": "journal", "dry_run": False}})
        self.assertEqual(out["result"]["note"], "dry run: the real disk is not looked at")
        with mock.patch.dict(os.environ, {"EHS_DISK_ROOT": self.root}):
            out = a.handle({"cmd": "disk_clean", "args": {"what": "rm-rf"}})
        self.assertFalse(out["ok"])


@override_settings(DATA_DIR=DATA)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        shutil.rmtree(DATA, ignore_errors=True)
        os.makedirs(DATA, exist_ok=True)
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, max_devices=1)
        self.now = timezone.now()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.1.20", password="pw")
        self.watch = MikroTik.objects.create(name="Watched", host="192.168.1.21", password="pw", mode="monitor")
        self.dbs = {self.mt.pk: {}, self.watch.pk: {}}
        p = mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.dbs[mt.pk])))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch("apps.core.cleanup._sync_routers")
        self.sync = p.start()
        self.addCleanup(p.stop)

    def code(self, status="unused", ended_days=None, source="local", created_days=0, sold=False):
        v = create_batch(plan=self.plan, quantity=1).vouchers.get()
        ended = self.now - timedelta(days=ended_days) if ended_days is not None else None
        Voucher.objects.filter(pk=v.pk).update(status=status, ended_at=ended, source=source, sold=sold,
                                               created=self.now - timedelta(days=created_days))
        return Voucher.objects.get(pk=v.pk)


class Codes(Base):
    def test_codes_over_leave_the_lists_but_never_come_back_as_new(self):
        old = self.code("exhausted", ended_days=40)
        recent = self.code("expired", ended_days=10)
        theirs = self.code("expired", ended_days=40, source="taptap")
        online = self.code("exhausted", ended_days=40)
        Session.objects.create(voucher=online, ip="10.5.50.9", mac="02:00:00:00:00:09", status="active")
        p = C.plan("ended-codes")
        self.assertEqual([i["name"] for i in p["items"]], [old.code])
        res = C.run("ended-codes", by="boss")
        self.assertEqual(res["count"], 1)
        old.refresh_from_db()
        self.assertIsNotNone(old.removed_at)
        self.assertEqual(old.status, "exhausted")                          # the row and its end stay
        for v in (recent, theirs, online):
            v.refresh_from_db()
            self.assertIsNone(v.removed_at)
        self.sync.assert_called_once()
        self.assertTrue(AuditLog.objects.filter(action="cleanup").exists())
        old.status = "unused"                                              # whoever tries, it stays ended
        old.save()
        old.refresh_from_db()
        self.assertEqual(old.status, "exhausted")

    def test_unsold_codes_are_switched_off_by_batch(self):
        b = create_batch(plan=self.plan, quantity=3, name="March cards")
        Voucher.objects.filter(batch=b).update(created=self.now - timedelta(days=200))
        sold = b.vouchers.first()
        Voucher.objects.filter(pk=sold.pk).update(sold=True)
        fresh = self.code(created_days=5)
        p = C.plan("unsold-codes")
        self.assertEqual([i["name"] for i in p["items"]], ["Batch “March cards”: 2 codes"])
        C.run("unsold-codes")
        left = Voucher.objects.filter(batch=b, sold=False)
        self.assertTrue(all(v.status == "disabled" and v.removed_at and v.ended_reason == "Cleared: never sold" for v in left))
        sold.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual((sold.status, fresh.status), ("unused", "unused"))

    def test_the_voucher_list_hides_cleared_codes_unless_asked(self):
        old = self.code("exhausted", ended_days=40)
        C.run("ended-codes")
        u = get_user_model().objects.create_superuser("boss", "", "pw")
        self.client.force_login(u)
        self.assertNotContains(self.client.get("/hotspot/vouchers/"), old.code)
        self.assertContains(self.client.get("/hotspot/vouchers/?removed=1"), old.code)
        self.assertContains(self.client.get(f"/hotspot/vouchers/?q={old.code}"), old.code)


class Routers(Base):
    def test_the_boxs_stale_copies_bindings_and_timers(self):
        live = self.code("unused")
        over = self.code("exhausted", ended_days=1)
        online = self.code("exhausted", ended_days=1)
        b_ok = IpBinding.objects.create(router=self.mt, code="AAAA2222", mac="02:00:00:00:00:01", state="on")
        b_end = IpBinding.objects.create(router=self.mt, code="BBBB3333", mac="02:00:00:00:00:02", state="ended")
        self.dbs[self.mt.pk].update({
            "/ip/hotspot/user": [
                {"id": "*1", "name": live.code, "comment": f"EHS:{live.pk.hex} 1 Hour"},
                {"id": "*2", "name": over.code, "comment": f"EHS:{over.pk.hex} 1 Hour"},
                {"id": "*3", "name": online.code, "comment": f"EHS:{online.pk.hex} 1 Hour"},
                {"id": "*4", "name": "GONE01", "comment": f"EHS:{'f' * 32} 1 Hour"},
                {"id": "*5", "name": "handmade", "comment": ""}],
            "/ip/hotspot/active": [{"id": "*a", "user": online.code}],
            "/ip/hotspot/ip-binding": [
                {"id": "*b1", "mac-address": "02:00:00:00:00:01", "comment": f"EHS #{b_ok.code} · Awa"},
                {"id": "*b2", "mac-address": "02:00:00:00:00:02", "comment": f"EHS #{b_end.code}"},
                {"id": "*b3", "mac-address": "02:00:00:00:00:03", "comment": "EHS #CCCC4444 · gone"},
                {"id": "*b4", "mac-address": "02:00:00:00:00:04", "comment": "printer"}],
            "/system/scheduler": [{"id": "*s1", "name": f"ehs-bind-{b_end.code}"}, {"id": "*s2", "name": f"ehs-bind-{b_ok.code}"}]})
        self.dbs[self.watch.pk].update({"/ip/hotspot/user": [{"id": "*1", "name": "X", "comment": f"EHS:{'e' * 32}"}]})
        p = C.plan("router-copies")
        self.assertEqual(sorted(i["name"] for i in p["items"]),
                         sorted([over.code, "GONE01", "IP binding #BBBB3333", "IP binding #CCCC4444", f"ehs-bind-{b_end.code}"]))
        self.assertIn("Watched: Watch only — never changed from here", p["errors"])
        C.run("router-copies")
        db = self.dbs[self.mt.pk]
        self.assertEqual({u["name"] for u in db["/ip/hotspot/user"]}, {live.code, online.code, "handmade"})
        self.assertEqual({b["id"] for b in db["/ip/hotspot/ip-binding"]}, {"*b1", "*b4"})
        self.assertEqual([s["name"] for s in db["/system/scheduler"]], [f"ehs-bind-{b_ok.code}"])
        self.assertEqual(len(self.dbs[self.watch.pk]["/ip/hotspot/user"]), 1)          # never touched

    def test_unmarked_and_used_up_users_careful_ones(self):
        over = self.code("expired", ended_days=3)
        self.dbs[self.mt.pk].update({"/ip/hotspot/user": [
            {"id": "*1", "name": over.code, "comment": ""},
            {"id": "*2", "name": "taptap-member", "comment": "TapTap member"},
            {"id": "*3", "name": "old1", "disabled": "true"},
            {"id": "*4", "name": "old2", "limit-uptime": "1h", "uptime": "1h0m5s"},
            {"id": "*5", "name": "old3", "limit-bytes-total": "1000", "bytes-in": "600", "bytes-out": "500"},
            {"id": "*6", "name": "nolimit", "uptime": "300d"},
            {"id": "*7", "name": "half", "limit-uptime": "2h", "uptime": "1h"},
            {"id": "*8", "name": "admin", "disabled": "true"}]})
        self.assertEqual([i["name"] for i in C.plan("router-ended")["items"]], [over.code])
        self.assertEqual(sorted(i["name"] for i in C.plan("router-spent")["items"]), ["old1", "old2", "old3"])
        C.run("router-ended")
        C.run("router-spent")
        self.assertEqual({u["name"] for u in self.dbs[self.mt.pk]["/ip/hotspot/user"]}, {"taptap-member", "nolimit", "half", "admin"})

    def test_invalid_duplicate_and_tplink_leftovers(self):
        from apps.devices.models import TPLinkRouter
        TPLinkRouter.objects.create(mac="50:c7:bf:11:22:33", router=self.mt, reach="relay", relay_port=47001, ip="172.16.2.3")
        self.dbs[self.mt.pk].update({"/ip/firewall/filter": [
            {"id": "*f1", "chain": "forward", "action": "accept", "comment": "EHS doctor: customers keep DNS", "in-interface": "ether9",
             "invalid": "true"},
            {"id": "*f2", "chain": "input", "action": "accept", "comment": "EHS Shield: winbox from the box", "src-address": "10.0.0.2"},
            {"id": "*f3", "chain": "input", "action": "accept", "comment": "EHS Shield: winbox from the box", "src-address": "10.0.0.2"},
            {"id": "*f4", "chain": "forward", "action": "drop", "comment": "my own rule", "invalid": "true"}],
            "/ip/firewall/nat": [
                {"id": "*n1", "chain": "dstnat", "comment": "EHS TP-Link 50:c7:bf:11:22:33 web", "to-addresses": "172.16.2.3"},
                {"id": "*n2", "chain": "dstnat", "comment": "EHS TP-Link b0:95:8e:00:00:01 web", "to-addresses": "192.168.0.1"}]})
        self.assertEqual([i["ref"] for i in C.plan("router-invalid")["items"]], ["/ip/firewall/filter:*f1"])
        self.assertEqual([i["ref"] for i in C.plan("router-duplicates")["items"]], ["/ip/firewall/filter:*f3"])
        self.assertEqual([i["ref"] for i in C.plan("router-tplink")["items"]], ["/ip/firewall/nat:*n2"])
        for sid in ("router-invalid", "router-duplicates", "router-tplink"):
            C.run(sid)
        db = self.dbs[self.mt.pk]
        self.assertEqual([r["id"] for r in db["/ip/firewall/filter"]], ["*f2", "*f4"])     # never someone else's
        self.assertEqual([r["id"] for r in db["/ip/firewall/nat"]], ["*n1"])

    def test_a_router_that_does_not_answer_does_not_stop_the_others(self):
        mt2 = MikroTik.objects.create(name="Far", host="192.168.1.30", password="pw")
        over = self.code("exhausted", ended_days=1)
        self.dbs[self.mt.pk]["/ip/hotspot/user"] = [{"id": "*1", "name": over.code, "comment": f"EHS:{over.pk.hex}"}]

        def api(mt, timeout=8):
            if mt.pk == mt2.pk:
                raise routeros.RouterError("timed out")
            return _ctx(Conn(self.dbs[mt.pk]))
        with mock.patch.object(routeros, "api", api):
            res = C.run("router-copies")
        self.assertEqual(res["count"], 1)
        self.assertTrue(any(e.startswith("Far: ") for e in res["errors"]))


class OnTheBox(Base):
    def test_box_side_leftovers(self):
        IpBinding.objects.create(code="DDDD5555", mac="02:00:00:00:00:05", state="ended")
        IpBinding.objects.create(code="EEEE6666", mac="02:00:00:00:00:06", state="on")
        IpBinding.objects.filter(code="DDDD5555").update(updated=self.now - timedelta(days=40))
        WalledGarden.objects.create(entry="wave.com")
        WalledGarden.objects.create(entry="Wave.com.")
        WalledGarden.objects.create(entry="modempay.com")
        LoginAttempt.objects.create(ip="10.5.50.2", code="x")
        LoginAttempt.objects.filter().update(created=self.now - timedelta(days=40))
        LoginAttempt.objects.create(ip="10.5.50.3", code="y")
        TrialUsage.objects.create(mac="02:00:00:00:00:07", day=(self.now - timedelta(days=40)).date())
        s = Session.objects.create(ip="10.5.50.4", mac="02:00:00:00:00:08", status="ended", ended_at=self.now - timedelta(days=200))
        keep = Session.objects.create(ip="10.5.50.5", mac="02:00:00:00:00:09", status="ended", ended_at=self.now - timedelta(days=5))
        for sid in ("ended-bindings", "garden-duplicates", "old-attempts", "old-sessions"):
            C.run(sid)
        self.assertEqual(list(IpBinding.objects.values_list("code", flat=True)), ["EEEE6666"])
        self.assertEqual(sorted(WalledGarden.objects.values_list("entry", flat=True)), ["modempay.com", "wave.com"])
        self.assertEqual(list(LoginAttempt.objects.values_list("code", flat=True)), ["y"])
        self.assertFalse(TrialUsage.objects.exists())
        self.assertFalse(Session.objects.filter(pk=s.pk).exists())
        self.assertTrue(Session.objects.filter(pk=keep.pk).exists())

    def test_old_app_files_and_an_oversized_error_log(self):
        old = put(os.path.join(DATA, "mikrotik-imports", "k.rsc"), 100, 40)
        new = put(os.path.join(DATA, "mikrotik-imports", "new.rsc"), 100, 1)
        up = put(os.path.join(DATA, "docker", "uploads", "app.zip"), 100, 9)
        err = os.path.join(DATA, "errors.jsonl")
        with open(err, "wb") as fh:
            for i in range(140_000):
                fh.write(json.dumps({"n": i, "e": "x" * 60}).encode() + b"\n")
        res = C.run("app-files")
        self.assertFalse(os.path.exists(old) or os.path.exists(up))
        self.assertTrue(os.path.exists(new))
        self.assertLessEqual(os.path.getsize(err), 2 * 1024 * 1024)
        with open(err) as fh:
            lines = fh.read().splitlines()
        self.assertEqual(json.loads(lines[-1])["n"], 139_999)                   # the newest stay, whole lines
        json.loads(lines[0])
        self.assertGreater(res["freed"], 5 * 1024 * 1024)

    def test_root_ones_go_through_the_agent(self):
        calls = []

        def fake(cmd, timeout=30, **kw):
            calls.append((cmd, kw))
            return {"items": [{"name": "/var/cache/apt/archives/x.deb", "size": 5000, "note": ""}], "count": 1,
                    "size": 5000, "freed": 5000 if not kw.get("dry_run") else 0, "errors": []}
        with mock.patch("agent.client.call", fake):
            self.assertEqual(C.plan("apt-cache")["size"], 5000)
            res = C.run("apt-cache")
        self.assertEqual(res["freed"], 5000)
        self.assertEqual(calls, [("disk_clean", {"what": "apt-cache", "dry_run": True}),
                                 ("disk_clean", {"what": "apt-cache", "dry_run": False})])


class ByItself(Base):
    def test_daily_tidy_once_and_files_only_when_the_disk_is_full(self):
        old = self.code("exhausted", ended_days=40)
        ran = []
        real = C.run
        with mock.patch.object(C, "run", side_effect=lambda sid, **kw: ran.append(sid) or real(sid, **kw)), \
                mock.patch("agent.client.call", return_value={"items": [], "freed": 0, "errors": []}):
            at4 = timezone.localtime(self.now).replace(hour=4)
            C.tick(now=at4)
            self.assertIn("ended-codes", ran)
            self.assertNotIn("journal", ran)                                   # the disk is not full
            self.assertNotIn("unsold-codes", ran)                              # careful: only by hand
            n = len(ran)
            C.tick(now=at4 + timedelta(minutes=15))
            self.assertEqual(len(ran), n)                                      # once a day
            full = mock.Mock(total=100, used=90, free=10)
            with mock.patch("apps.core.cleanup.shutil.disk_usage", return_value=full):
                C.tick(now=at4 + timedelta(minutes=30))
            self.assertIn("journal", ran)
        old.refresh_from_db()
        self.assertIsNotNone(old.removed_at)
        self.assertTrue(all(h["auto"] for h in C.history()))

    def test_off_means_nothing(self):
        self.code("exhausted", ended_days=40)
        C.save_settings({"enabled": False})
        self.assertIsNone(C.tick(now=timezone.localtime(self.now).replace(hour=5)))


class PageAndTerminal(Base):
    def setUp(self):
        super().setUp()
        self.boss = get_user_model().objects.create_superuser("boss", "", "pw")
        self.client.force_login(self.boss)

    def test_the_page_a_list_and_a_run(self):
        old = self.code("exhausted", ended_days=40)
        with mock.patch("agent.client.call", return_value={"items": [], "freed": 0, "errors": []}):
            r = self.client.get("/system/cleanup/")
            self.assertContains(r, "Codes that are over")
            self.assertContains(r, "Look at the routers now")
            r = self.client.get("/system/cleanup/ended-codes/")
            self.assertContains(r, old.code)
            r = self.client.post("/system/cleanup/ended-codes/", follow=True)
        self.assertContains(r, "1 item cleared")
        old.refresh_from_db()
        self.assertIsNotNone(old.removed_at)
        self.assertEqual(self.client.get("/system/cleanup/nope/").status_code, 404)

    def test_only_admins_clear_and_settings_keep_careful_ones_out(self):
        old = self.code("exhausted", ended_days=40)
        op = get_user_model().objects.create_user("op", "", "pw")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "viewer"})
        self.client.force_login(op)
        self.client.post("/system/cleanup/ended-codes/")
        old.refresh_from_db()
        self.assertIsNone(old.removed_at)
        self.client.force_login(self.boss)
        self.client.post("/system/cleanup/", {"do": "settings", "at": "90", "codes_days": "60", "unsold_days": "365",
                                              "sessions_days": "365", "sweeps": ["ended-codes", "unsold-codes"]})
        s = C.get_settings()
        self.assertEqual((s["enabled"], s["at"], s["codes_days"], s["sweeps"]), (False, 90, 60, ["ended-codes"]))

    def test_the_terminal(self):
        old = self.code("exhausted", ended_days=40)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("agent.client.call", return_value={"items": [], "freed": 0, "errors": []}):
            call_command("ehs", "cleanup")
            call_command("ehs", "cleanup", "show", "ended-codes")
            with self.assertRaisesMessage(Exception, "--yes"):
                call_command("ehs", "cleanup", "run", "ended-codes")
            call_command("ehs", "cleanup", "run", "ended-codes", "--yes")
            call_command("ehs", "cleanup", "history")
        text = out.getvalue()
        self.assertIn("ended-codes", text)
        self.assertIn(old.code, text)
        self.assertIn("Codes that are over: 1 cleared", text)
        old.refresh_from_db()
        self.assertIsNotNone(old.removed_at)
