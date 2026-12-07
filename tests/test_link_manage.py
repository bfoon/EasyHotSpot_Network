"""Phone app 1.3: manage the hotspot from the phone (clients, devices, vouchers, plans, portal, tools)."""
import datetime

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import MacRule, Plan, PortalTheme, Session, Voucher
from apps.link.models import LinkDevice
from apps.link.services import tunnel


class PhoneManageTests(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)
        self.plan = Plan.objects.create(name="1 hour", price=10, minutes=60, plan_type="uptime")
        self.day = Plan.objects.create(name="1 day", price=25, minutes=1440, plan_type="validity")

    def phone(self, role="admin"):
        self.client.post("/link/", {"action": "pair", "name": "Galaxy", "role": role})
        d = LinkDevice.objects.latest("created")
        tok = tunnel.secret(d)["token"]
        self.client.logout()
        return {"HTTP_AUTHORIZATION": f"Link {tok}", "REMOTE_ADDR": d.ip}

    def post(self, path, data, h):
        return self.client.post("/api/v1/m/" + path, data, content_type="application/json", **h)

    def session(self, plan=None, **kw):
        v = Voucher.objects.create(code=kw.pop("code", "123456"), plan=plan or self.plan)
        v.start()
        v.save()
        return Session.objects.create(voucher=v, ip="10.5.0.23", mac="aa:bb:cc:dd:ee:01", **kw)

    def test_client_detail_block_vip_speed_and_time(self):
        h = self.phone()
        s = self.session()
        d = self.client.get(f"/api/v1/m/clients/{s.pk}", **h).json()
        self.assertEqual((d["plan"], d["voucher"], d["rule"]), ("1 hour", "123456", ""))
        self.assertEqual(d["left"], 3600)
        r = self.post(f"clients/{s.pk}/addtime", {"minutes": 30}, h)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Voucher.objects.get(code="123456").seconds_left(), 5400)
        from agent import client as agent
        agent.call("hs_login", ip=s.ip, iface="br-hotspot", mac_addr=s.mac)   # as the portal does at login
        r = self.post(f"clients/{s.pk}/speed", {"down_kbps": 2048, "up_kbps": 512}, h)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Session.objects.get(pk=s.pk).down_kbps, 2048)
        self.assertTrue(self.post(f"clients/{s.pk}/vip", {}, h).json()["needs_apply"])
        self.assertEqual(MacRule.objects.get().action, "bypass")
        self.post(f"clients/{s.pk}/block", {}, h)
        self.assertEqual(MacRule.objects.get().action, "block")
        self.assertEqual(Session.objects.get(pk=s.pk).status, "ended")

    def test_device_rules(self):
        h = self.phone()
        self.assertEqual(self.post("devices", {"mac": "nope", "action": "block"}, h).status_code, 400)
        self.post("devices", {"mac": "AA-BB-CC-DD-EE-02", "action": "block", "comment": "thief"}, h)
        rules = self.client.get("/api/v1/m/devices", **h).json()["rules"]
        self.assertEqual((rules[0]["mac"], rules[0]["action"]), ("aa:bb:cc:dd:ee:02", "block"))
        self.post("devices", {"mac": "aa:bb:cc:dd:ee:02", "action": "remove"}, h)
        self.assertFalse(MacRule.objects.exists())

    def test_voucher_disable_enable_and_time(self):
        h = self.phone()
        s = self.session(code="777888")
        self.post("vouchers/777888/disable", {}, h)
        self.assertEqual(Voucher.objects.get(code="777888").status, "disabled")
        self.assertEqual(Session.objects.get(pk=s.pk).status, "ended")
        self.post("vouchers/777888/enable", {}, h)
        self.assertEqual(Voucher.objects.get(code="777888").status, "active")
        # calendar plan, not started yet: refused with a reason
        Voucher.objects.create(code="555", plan=self.day)
        r = self.post("vouchers/555/addtime", {"minutes": 60}, h)
        self.assertEqual(r.status_code, 400)
        self.assertIn("first login", r.json()["error"])
        # calendar plan in use and expired: extended and usable again
        v = Voucher.objects.create(code="556", plan=self.day, first_used_at=timezone.now() - datetime.timedelta(days=2),
                                   expires_at=timezone.now() - datetime.timedelta(hours=1), status="expired")
        self.assertEqual(self.post("vouchers/556/addtime", {"minutes": 120}, h).status_code, 200)
        v.refresh_from_db()
        self.assertEqual(v.status, "active")
        self.assertGreater(v.seconds_left(), 7000)

    def test_plans_and_portal(self):
        h = self.phone()
        plans = self.client.get("/api/v1/m/plans/all", **h).json()["plans"]
        self.assertEqual([p["name"] for p in plans], ["1 hour", "1 day"])
        self.post(f"plans/{self.plan.pk}", {"price": "12.50", "active": False}, h)
        self.plan.refresh_from_db()
        self.assertEqual((str(self.plan.price), self.plan.active), ("12.50", False))
        self.assertEqual(self.post(f"plans/{self.plan.pk}", {"price": "-1"}, h).status_code, 400)
        PortalTheme.objects.create(name="Main", active=True)
        self.post("portal", {"announcement": "Weekend promo: 2 hours for 15!", "trial_enabled": True, "trial_minutes": 15}, h)
        d = self.client.get("/api/v1/m/portal", **h).json()
        self.assertEqual((d["announcement"], d["trial_enabled"], d["trial_minutes"]), ("Weekend promo: 2 hours for 15!", True, 15))

    def test_view_only_phone_can_look_but_not_change(self):
        h = self.phone(role="viewer")
        s = self.session()
        self.assertEqual(self.client.get(f"/api/v1/m/clients/{s.pk}", **h).status_code, 200)
        for path, body in ((f"clients/{s.pk}/block", {}), ("devices", {"mac": "aa:bb:cc:dd:ee:03", "action": "block"}),
                           ("vouchers/123456/disable", {}), (f"plans/{self.plan.pk}", {"price": 1}),
                           ("portal", {"announcement": "x"}), ("diag", {"kind": "ping", "target": "1.1.1.1"})):
            self.assertEqual(self.post(path, body, h).status_code, 403, path)

    def test_network_tools(self):
        h = self.phone()
        self.assertEqual(self.post("diag", {"kind": "rm", "target": "x"}, h).status_code, 400)
        r = self.post("diag", {"kind": "ping", "target": "1.1.1.1"}, h)
        self.assertIn(r.status_code, (200, 400))      # the dry-run agent may not simulate ping
        self.assertIn("output" if r.status_code == 200 else "error", r.json())
