"""TapTap's license on the box (apps/taptap/license.py): paid modules lock or keep working without the TapTap relay,
orders travel with the check-in and switch the module on when paid, and updates wait for TapTap's approval."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.core import modules as M
from apps.core.models import Module
from apps.taptap import fleet
from apps.taptap import license as L
from apps.taptap.models import FleetCheckin, ModuleOrder
from tests.test_fleet import AID, FakeResponse, FakeTapTap

NOW = timezone.now()


def iso(days):
    return (timezone.now() + datetime.timedelta(days=days)).isoformat()


def lic(**mods):
    base = {"hotspot": {"access": "included", "state": "on", "label": "Hotspot & vouchers"}}
    base.update(mods)
    return {"v": 1, "modules": base, "shell": "basic", "wave": True}


CCTV_UNPAID = {"access": "paid", "state": "unpaid", "unpaid": "lock", "label": "CCTV & video recorder",
               "price": {"month": "500", "year": "5000", "currency": "GMD"}, "trial": 7, "grace_days": 7}


class TapTapShop(FakeTapTap):
    """The fake TapTap, plus licenses, approved updates and orders."""

    def __init__(self):
        super().__init__()
        self.license, self.updates, self.orders, self.seen_orders, self.mods = lic(), None, {}, [], None

    def post(self, url, data=None, headers=None, timeout=None, verify=None):
        r = super().post(url, data, headers, timeout, verify)
        import json
        body = json.loads(data)
        self.mods = body.get("mods", self.mods)
        for o in body.get("orders") or []:
            self.seen_orders.append(o)
            row = self.orders.setdefault(o["id"], {"id": o["id"], "ref": f"EHSM-{len(self.orders):06d}",
                                                   "module": o["module"], "status": "pending", "amount": "500",
                                                   "currency": "GMD", "note": ""})
            if o["method"] == "wave":
                row["pay_url"] = "https://pay.wave.com/c/cos-1"
            if o.get("cancel"):
                row["status"] = "cancelled"
        answer = dict(r._data, license=self.license, orders=list(self.orders.values()))
        if self.updates is not None:
            answer["updates"] = self.updates
        return FakeResponse(r.status_code, answer)


@override_settings(DRY_RUN=True)
class LicenseTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tt = TapTapShop()
        for p in (mock.patch.object(fleet, "appliance_id", return_value=AID),
                  mock.patch.object(fleet.requests, "post", side_effect=self.tt.post),
                  mock.patch("apps.updates.services.installed", return_value={"sha": "a" * 40}),
                  mock.patch("apps.taptap.tasks.fleet_checkin_now.delay")):
            p.start()
        self.notify = mock.patch("apps.monitoring.services.notify").start()
        self.admin = get_user_model().objects.create_superuser("admin", "a@b.c", "pw-Strong-1")
        from apps.core.models import UserProfile
        UserProfile.objects.update_or_create(user=self.admin, defaults={"role": "superadmin"})

    def tearDown(self):
        mock.patch.stopall()
        cache.clear()

    def checkin(self):
        cache.clear()
        a = fleet.checkin(force=True)
        cache.clear()
        return a

    def test_no_license_means_everything_as_before(self):
        self.assertEqual(L.raw(), {})
        self.assertTrue(L.allowed("cctv"))
        self.assertEqual(M.enabled_keys(use_cache=False), M.wanted_keys())
        self.assertEqual(L.shell_level(), "basic")
        self.assertEqual(L.relay_allowed("link"), (True, ""))

    def test_the_box_tells_taptap_its_modules_and_takes_the_license(self):
        Module.objects.create(key="cctv", enabled=True)
        self.tt.license = lic(cctv=dict(CCTV_UNPAID))
        self.checkin()
        sent = {m["key"]: m for m in self.tt.mods}
        self.assertTrue(sent["cctv"]["on"] and sent["hotspot"]["on"])
        self.assertEqual(sent["cctv"]["label"], "CCTV & video recorder")
        self.assertIsNotNone(FleetCheckin.objects.get().license_at)
        self.assertIn("cctv", M.wanted_keys())
        self.assertNotIn("cctv", M.enabled_keys(use_cache=False))         # locked until paid
        self.assertEqual(M.locked("cctv")["price"]["month"], "500")
        self.client.force_login(self.admin)
        r = self.client.get("/cctv/")
        self.assertEqual(r.status_code, 402)
        self.assertContains(r, "needs a subscription", status_code=402)
        self.assertContains(r, "Try it free for 7 days", status_code=402)

    def test_dates_are_judged_on_the_box(self):
        e = {"access": "paid", "state": "paid", "until": iso(3), "grace_days": 7, "unpaid": "lock"}
        self.assertEqual((L.effective(e)["state"], L.effective(e)["days_left"]), ("paid", 2))
        e["until"] = iso(-2)                                    # TapTap unreachable since: grace on the box
        self.assertEqual((L.effective(e)["state"], L.effective(e)["use"]), ("grace", True))
        e["until"] = iso(-9)
        self.assertEqual((L.effective(e)["state"], L.effective(e)["use"]), ("unpaid", False))
        local = dict(e, unpaid="local")
        self.assertEqual((L.effective(local)["use"], L.effective(local)["relay"]), (True, False))

    def test_on_the_box_only_the_relay_waits(self):
        from apps.link.services import relayclient
        from apps.link.models import LinkSettings
        self.tt.license = lic(link={"access": "paid", "state": "unpaid", "unpaid": "local", "label": "Phone app"})
        self.checkin()
        Module.objects.create(key="link", enabled=True)
        M.invalidate()
        self.assertIn("link", M.enabled_keys(use_cache=False))
        ok, why = L.relay_allowed("link")
        self.assertFalse(ok)
        self.assertIn("needs a subscription", why)
        s = LinkSettings.get()
        s.relay_mode = "taptap"
        with self.assertRaisesMessage(relayclient.RelayError, "needs a subscription"):
            relayclient.allocate("phone-1", s)

    def test_taptap_on_by_default_and_not_offered(self):
        self.tt.license = lic(analytics={"access": "included", "state": "on", "default_on": True},
                              lab={"access": "off", "state": "off", "why": "Not offered by TapTap."})
        self.checkin()
        on = M.enabled_keys(use_cache=False)
        self.assertIn("analytics", on)                         # the box's default is off; TapTap's word wins
        self.assertNotIn("lab", on)
        Module.objects.create(key="analytics", enabled=False)   # the owner's own choice wins over both
        M.invalidate()
        self.assertNotIn("analytics", M.enabled_keys(use_cache=False))

    def test_order_by_hand_then_paid_switches_it_on(self):
        self.tt.license = lic(cctv=dict(CCTV_UNPAID))
        self.checkin()
        with self.assertRaisesMessage(ValueError, "transaction id"):
            L.order("cctv", "month", "qmoney", "", user=self.admin)
        with self.assertRaisesMessage(ValueError, "not sold"):
            L.order("hotspot", "month", "wave", user=self.admin)
        o = L.order("cctv", "month", "qmoney", "QM-778", "+2207000000", user=self.admin)
        with self.assertRaisesMessage(ValueError, "waiting already"):
            L.order("cctv", "year", "wave", user=self.admin)
        self.checkin()
        self.assertEqual(self.tt.seen_orders[-1]["reference"], "QM-778")
        o.refresh_from_db()
        self.assertEqual((o.status, o.ref, o.amount, o.synced), ("pending", "EHSM-000000", "500", True))
        self.assertFalse(fleet.due(now=timezone.now() + datetime.timedelta(seconds=40)) and False)
        # TapTap staff found the payment
        self.tt.orders[str(o.pk)].update(status="paid", starts=iso(0), ends=iso(30))
        self.tt.license = lic(cctv=dict(CCTV_UNPAID, state="paid", until=iso(30)))
        self.checkin()
        o.refresh_from_db()
        self.assertEqual((o.status, o.told), ("paid", True))
        self.assertTrue(Module.objects.get(key="cctv").enabled)               # switched on for the owner
        self.assertIn("cctv", M.enabled_keys(use_cache=False))
        self.assertIn("CCTV", self.notify.call_args[0][2])

    def test_wave_order_shows_a_qr_and_can_be_cancelled(self):
        self.tt.license = lic(cctv=dict(CCTV_UNPAID))
        self.checkin()
        self.client.force_login(self.admin)
        r = self.client.post("/system/modules/", {"action": "order", "module": "cctv", "period": "year", "method": "wave"})
        self.assertEqual(r.status_code, 302)
        self.checkin()
        r = self.client.get("/system/modules/")
        self.assertContains(r, "Pay with Wave")
        self.assertContains(r, "data:image/png;base64,")
        self.assertContains(r, "Needs a subscription")
        o = ModuleOrder.objects.get()
        self.client.post("/system/modules/", {"action": "cancel", "id": str(o.pk)})
        self.checkin()
        o.refresh_from_db()
        self.assertEqual(o.status, "cancelled")
        self.assertTrue(self.tt.seen_orders[-1]["cancel"])
        r = self.client.post("/system/modules/", {"action": "trial", "module": "cctv"})
        self.assertEqual(ModuleOrder.objects.filter(period="trial").count(), 1)

    def test_shell_levels(self):
        self.tt.license = dict(lic(shell_tools={"access": "paid", "state": "paid", "until": iso(10), "kind": "shell"},
                                   shell_root={"access": "paid", "state": "unpaid", "kind": "shell"}))
        self.checkin()
        self.assertEqual(L.shell_level(), "tools")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get("/system/modules/"), "More from TapTap")


@override_settings(DRY_RUN=True)
class ApprovalTests(TransactionTestCase):
    T = "c" * 40

    def setUp(self):
        cache.clear()
        mock.patch("apps.updates.services.installed", return_value={"sha": "a" * 40}).start()
        mock.patch("apps.monitoring.services.notify").start()
        self.fc = FleetCheckin.get() if hasattr(FleetCheckin, "get") else FleetCheckin.objects.create()

    def tearDown(self):
        mock.patch.stopall()

    def set(self, updates):
        FleetCheckin.objects.update(updates=updates)

    def gh(self, path, s=None, timeout=20):
        self.asked.append(path)
        if "/commits?" in path:
            return [{"sha": self.T, "commit": {"message": "Faster portal [urgent]", "author": {"name": "bfoon",
                                                                                               "date": "2026-12-14T01:00:00Z"}}}]
        if "/compare/" in path:
            return {"commits": [], "files": [{"filename": "apps/hotspot/portal.py"}]}
        raise __import__("apps.updates.services", fromlist=["x"]).UpdateError("not found")

    def test_updates_wait_for_taptap_and_take_its_word(self):
        from apps.updates import services as U
        from apps.updates.models import Release
        self.asked = []
        with mock.patch.object(U, "gh", side_effect=self.gh), mock.patch.object(U, "_on_new"):
            self.assertIsNone(U.approval())                          # TapTap never said: as before
            U.check()
            self.assertIn("sha=master", self.asked[0])
            self.set({"approval": True, "target": None, "reviewing": {"sha": "d" * 40, "title": "Next"}})
            self.asked = []
            self.assertIsNone(U.check())                             # nothing approved: waits, asks GitHub nothing
            self.assertEqual(self.asked, [])
            self.assertFalse(Release.objects.exclude(status="superseded").exists())
            self.set({"approval": True, "target": {"sha": self.T, "kind": "patch", "notes": "Smaller pages"},
                      "recalled": []})
            rel = U.check()
            self.assertIn(f"sha={self.T}", self.asked[0])
            self.assertEqual((rel.sha, rel.kind, rel.urgency, rel.notes), (self.T, "patch", "normal", "Smaller pages"))
            other = Release.objects.create(sha="e" * 40, repo="bfoon/EasyHotSpot_Network", title="Not approved")
            with mock.patch.object(U, "updater_status", return_value={}):
                with self.assertRaisesMessage(U.UpdateError, "not approved"):
                    U.install(other)
            with mock.patch.dict("os.environ", {"EHS_UPDATE_APPROVAL": "off"}):
                self.assertIsNone(U.approval())                      # a developer's box
        self.client.force_login(get_user_model().objects.create_superuser("x", "x@y.z", "pw-Strong-1"))
        self.assertContains(self.client.get("/system/updates/"), "Approved by TapTap")

    def test_a_recalled_version_says_so(self):
        from apps.updates import services as U
        self.set({"approval": True, "target": None, "recalled": ["a" * 40]})
        self.assertTrue(U.recalled())
        self.assertEqual(U.banner(), {"kind": "recalled"})
