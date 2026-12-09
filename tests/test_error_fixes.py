"""The errors from a box's error log stay fixed:

E-8752B2  NotSupportedError: FOR UPDATE cannot be applied to the nullable side of an outer join  (Vouchers tab)
E-E07DE1  ValueError: '<pppoe-client2>' does not appear to be an IPv4 or IPv6 address            (Traffic tab)
E-DEDE36  RouterOsApiCommunicationError: unknown parameter psd                                   (phone app: protect)

…and the error log tells errors from older code apart, folds repeats and can be cleared.
Run this file with EHS_DATABASE_URL pointing at PostgreSQL too: SQLite ignores FOR UPDATE.
"""
import contextlib
import io
import json
import re
import tempfile
from pathlib import Path
from unittest import mock

from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core import errors as errlog
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Plan, Voucher
from apps.hotspot.services.vouchers import create_batch
from apps.mikrotik.models import FlowStat, MikroTik
from apps.mikrotik.services import brain, doctor, protect, routeros

from .test_mikrotik_shield import Conn, _ctx, router_db

ROOT = Path(settings.BASE_DIR)


class ForUpdateTests(TestCase):
    """PostgreSQL refuses FOR UPDATE through an optional (nullable) join. Lock the row alone."""

    def test_no_lock_reaches_through_an_optional_join(self):
        # every `X.objects.select_for_update(…).select_related(…)` in the code: each related field must be NOT NULL
        pat = re.compile(r"(\w+)\.objects\.select_for_update\(([^)]*)\)((?:\.\w+\([^)]*\))*?)\.select_related\(([^)]*)\)")
        self.assertTrue(pat.search('Voucher.objects.select_for_update().select_related("plan", "batch")'))
        models = {m.__name__: m for m in django_apps.get_models()}
        bad = []
        for f in (ROOT / "apps").rglob("*.py"):
            for m in pat.finditer(f.read_text()):
                name, args, _, rel = m.groups()
                if "of=" in args or name not in models:
                    continue
                for path in re.findall(r"['\"]([\w_]+)['\"]", rel):
                    model = models[name]
                    for part in path.split("__"):
                        field = model._meta.get_field(part)
                        if field.null:
                            bad.append(f"{f.relative_to(ROOT)}: {name}…select_related({path!r}) — {part} can be empty")
                            break
                        model = field.related_model
        self.assertEqual(bad, [], "use select_for_update(of=('self',)) or drop the optional join")

    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw")
        self.plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7,
                                        max_devices=2)
        self.boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")

    def test_logins_for_codes_with_and_without_a_router(self):
        here = create_batch(plan=self.plan, quantity=1, user=self.boss, name="Only here", router=self.mt).vouchers.first()
        anywhere = create_batch(plan=self.plan, quantity=1, user=self.boss, name="Anywhere").vouchers.first()
        loose = Voucher.objects.create(code="55667788", plan=self.plan)           # no batch at all
        for v in (here, anywhere, loose):
            d = brain.authorize(self.mt, v.code, "aa:bb:cc:dd:ee:01", "10.5.50.20", lambda c: True)
            self.assertEqual(d["kind"], "voucher")
            ok, d = doctor._dry_run(self.mt, v.code)
            self.assertTrue(ok, d)
        s, _ = brain.account(self.mt, "start", "s1", here.code, "aa:bb:cc:dd:ee:02", "10.5.50.21", 0, 0, 0)
        s, _ = brain.account(self.mt, "interim", "s1", here.code, "aa:bb:cc:dd:ee:02", "10.5.50.21", 1000, 5000, 60)
        self.assertEqual(s.seconds, 60)

    def test_vouchers_tab(self):
        self.client.force_login(self.boss)
        v = create_batch(plan=self.plan, quantity=1, user=self.boss, router=self.mt).vouchers.first()
        with mock.patch.object(doctor, "api", side_effect=routeros.RouterError("router away")):
            r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "doctor", "code": v.code})
        self.assertEqual(r.status_code, 302)
        r = self.client.get(f"/mikrotik/{self.mt.pk}/vouchers/")
        self.assertContains(r, "The box would let it in")
        r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "generate", "plan": self.plan.pk,
                                                                   "quantity": "3", "only_here": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Voucher.objects.filter(batch__router=self.mt).count(), 4)


class TrafficTabTests(TestCase):
    """Counters mode names devices by interface (<pppoe-client2>) when a queue has no address."""

    def test_interface_names_among_the_top_devices(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", flows_on=True)
        now = timezone.now().replace(second=0, microsecond=0)
        for key in ("<pppoe-client2>", "pppoe-client2", "10.5.50.20", "2001:db8::1", "bridge-hs/x"):
            FlowStat.objects.create(router=mt, minute=now, kind="client", key=key, bytes=1000)
        FlowStat.objects.create(router=mt, minute=now, kind="total", key="all", bytes=5000)
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        r = self.client.get(f"/mikrotik/{mt.pk}/traffic/")
        self.assertContains(r, "pppoe-client2")
        self.assertContains(r, "10.5.50.20")
        self.assertEqual(self.client.get(f"/mikrotik/{mt.pk}/traffic/?h=48&json=1").status_code, 200)


    def test_queue_keys(self):
        from apps.mikrotik.services.netflow import _queue_key
        self.assertEqual(_queue_key({"target": "<pppoe-client2>"}), "pppoe-client2")
        self.assertEqual(_queue_key({"target": "10.5.50.20/32"}), "10.5.50.20")
        self.assertEqual(_queue_key({"target": "10.5.50.20"}), "10.5.50.20")
        self.assertIsNone(_queue_key({"target": "192.168.88.0/24", "name": "LAN-total"}))   # the whole LAN: not a device


class PhoneAppProtectTests(TestCase):
    """Turning protection on from the phone: RouterOS without `psd` works, any router error is an answer, not a 500."""

    def setUp(self):
        from apps.link.models import LinkDevice
        from apps.link.services import tunnel
        for k in ("mikrotik", "link"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.1.20", password="pw", box_address="192.168.1.5",
                                          version="7.16.1")
        boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        self.client.post("/link/", {"action": "pair", "name": "Galaxy", "role": "admin"})
        d = LinkDevice.objects.latest("created")
        self.h = {"HTTP_AUTHORIZATION": f"Link {tunnel.secret(d)['token']}", "REMOTE_ADDR": d.ip}
        self.client.logout()
        self.db = router_db()
        p = lambda mt, timeout=8: _ctx(Conn(self.db))                      # noqa: E731
        for m in (protect, routeros):
            x = mock.patch.object(m, "api", p)
            x.start()
            self.addCleanup(x.stop)

    def post(self, action):
        return self.client.post(f"/api/v1/m/mikrotik/{self.mt.pk}/{action}", {}, content_type="application/json", **self.h)

    def test_router_without_psd(self):
        self.db["reject"] = {"psd": None}                 # 'Error "unknown parameter psd" executing command …'
        r = self.post("shield_on")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("is protected", r.json()["message"])
        trap = [x for x in self.db["/ip/firewall/filter"] if "trap ports" in x.get("comment", "")]
        self.assertEqual(len(trap), 1)

    def test_any_router_error_is_an_answer(self):
        err = Exception("('Error \"not enough permissions (9)\" executing command b\\'/ip/firewall/filter/add\\'', "
                        "b'not enough permissions (9)')")
        with mock.patch("tests.test_mikrotik_shield.Res.add", side_effect=err):
            r = self.post("shield_on")
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json()["error"], "Shop answered with an error: not enough permissions (9)")
        self.assertEqual(routeros.router_message(err), "not enough permissions (9)")


class ErrorLogTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        o = override_settings(DATA_DIR=self.data, BASE_DIR=self.data)
        o.enable()
        self.addCleanup(o.disable)
        self.boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")

    def write(self, entries):
        (self.data / "errors.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))

    def test_older_code_repeats_and_clearing(self):
        (self.data / "RELEASE.json").write_text(json.dumps({"sha": "a30475b0" * 5, "installed_at": "2026-12-09T15:43:10+00:00"}))
        mt = "/mikrotik/0e8b2467-d412-42b6-8333-6eec6cf1244a"
        self.write([
            {"ref": "E-301F29", "at": "2026-12-07T19:55:02+00:00", "method": "POST", "path": f"/api/v1/m{mt}/shield_on",
             "error": "RouterOsApiCommunicationError: unknown parameter psd", "traceback": "…"},
            {"ref": "E-DEDE36", "at": "2026-12-07T19:55:09+00:00", "method": "POST", "path": f"/api/v1/m{mt}/shield_on",
             "error": "RouterOsApiCommunicationError: unknown parameter psd", "traceback": "…"},
            {"ref": "E-8752B2", "at": "2026-12-07T22:09:44+00:00", "method": "POST", "path": f"{mt}/vouchers/",
             "error": "NotSupportedError: FOR UPDATE …", "traceback": "…"},
            {"ref": "E-0A0B0C", "at": "2026-12-09T19:00:00+00:00", "method": "GET", "path": "/x/", "sha": "a30475b0a304",
             "error": "KeyError: 'new one'", "traceback": "…"}])
        groups, code = errlog.grouped()
        self.assertEqual([g["ref"] for g in groups], ["E-0A0B0C", "E-8752B2", "E-DEDE36"])
        self.assertEqual([g["older"] for g in groups], [False, True, True])
        self.assertEqual(groups[2]["count"], 2)
        self.client.force_login(self.boss)
        r = self.client.get("/system/errors/")
        self.assertContains(r, "2 of these were recorded on older code")
        self.assertContains(r, "×2")
        self.client.post("/system/errors/", {"action": "older"})
        self.assertEqual([e["ref"] for e in errlog.recent()], ["E-0A0B0C"])
        self.client.post("/system/errors/", {"ref": "e-0a0b0c"})
        self.assertEqual(errlog.recent(), [])

    def test_new_errors_carry_the_code_they_ran(self):
        (self.data / "RELEASE.json").write_text(json.dumps({"sha": "cd35d50" + "0" * 33}))
        ref = errlog.record(mock.Mock(path="/x/", method="GET", user=self.boss), ValueError("boom"))
        e = errlog.recent()[0]
        self.assertEqual((e["ref"], e["sha"]), (ref, "cd35d5000000"))
        self.assertFalse(errlog.grouped()[0][0]["older"])

    def test_terminal(self):
        self.write([{"ref": "E-111111", "at": "2026-12-07T10:00:00+00:00", "method": "GET", "path": "/", "error": "X: y",
                     "traceback": ""}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            call_command("ehs", "errors")
            call_command("ehs", "errors", "clear", "all")
        self.assertIn("E-111111", out.getvalue())
        self.assertIn("1 error cleared", out.getvalue())
        self.assertEqual(errlog.recent(), [])
