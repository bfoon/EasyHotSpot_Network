import datetime
import json
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.models import PaymentGateway, Reseller, Sale
from apps.billing.services.sales import complete_payment, reseller_buy_batch, start_payment
from apps.hotspot.models import HotspotSettings, Plan, Session, Voucher
from apps.hotspot.services import accounting
from apps.hotspot.services.auth import LoginError, login_trial, login_voucher
from apps.hotspot.services.vouchers import create_batch
from apps.network.models import Network, WanLink


class Base(TestCase):
    def setUp(self):
        self.net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                          dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        self.plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7,
                                        down_kbps=2048, up_kbps=1024, max_devices=1)
        self.day = Plan.objects.create(name="Day", price=25, plan_type="validity", minutes=1440, validity_days=1,
                                       data_mb=100, fup_mb=50, fup_down_kbps=256, fup_up_kbps=128, max_devices=2)


class VoucherTests(Base):
    def test_batch_codes_unique_and_unambiguous(self):
        b = create_batch(plan=self.plan, quantity=500)
        codes = list(b.vouchers.values_list("code", flat=True))
        self.assertEqual(len(codes), len(set(codes)))
        self.assertTrue(all(not set(c) & set("01OIL") for c in codes))

    def test_login_starts_clock_and_limits_devices(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        s = login_voucher(v.code, "10.20.0.50", "aa:aa:aa:aa:aa:01")
        v.refresh_from_db()
        self.assertEqual(v.status, "active")
        self.assertTrue(v.sold)
        self.assertEqual(s.down_kbps, 2048)
        with self.assertRaises(LoginError):
            login_voucher(v.code, "10.20.0.51", "aa:aa:aa:aa:aa:02")  # second device on a 1-device plan
        # same phone after DHCP renew gets back in (roaming), old session closed
        s2 = login_voucher(v.code.lower(), "10.20.0.77", "aa:aa:aa:aa:aa:01")
        self.assertEqual(Session.objects.filter(voucher=v, status="active").count(), 1)
        self.assertEqual(s2.ip, "10.20.0.77")

    def test_wrong_code_rate_limited(self):
        for _ in range(HotspotSettings.get().max_failed_attempts):
            with self.assertRaises(LoginError):
                login_voucher("99999999", "10.20.0.60")
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        with self.assertRaisesMessage(LoginError, "Too many"):
            login_voucher(v.code, "10.20.0.60")

    def test_not_on_hotspot_network(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        with self.assertRaises(LoginError):
            login_voucher(v.code, "192.168.99.5")

    def test_night_plan_schedule(self):
        night = Plan.objects.create(name="Night", price=15, minutes=480, hour_start=datetime.time(22), hour_end=datetime.time(6))
        noon = timezone.make_aware(datetime.datetime.combine(timezone.localdate(), datetime.time(12)))
        midnight = noon.replace(hour=23)
        self.assertFalse(night.in_schedule(noon))
        self.assertTrue(night.in_schedule(midnight))


class AccountingTests(Base):
    def _counters(self, mapping):
        return mock.patch("apps.hotspot.services.accounting.agent.call",
                          side_effect=lambda cmd, **kw: mapping if cmd == "hs_counters" else {})

    def test_uptime_plan_charges_only_active_time_and_expires(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        s = login_voucher(v.code, "10.20.0.50", "aa:aa:aa:aa:aa:01")
        t0 = timezone.now()
        Session.objects.filter(pk=s.pk).update(last_tick=t0)
        with self._counters({"10.20.0.50": {"up": 1_000_000, "down": 9_000_000}}):
            accounting.tick(t0 + datetime.timedelta(seconds=20))
        v.refresh_from_db()
        self.assertEqual(v.used_seconds, 20)
        self.assertEqual(v.used_bytes, 10_000_000)
        with self._counters({"10.20.0.50": {"up": 1_000_000, "down": 9_000_000}}):  # idle: no traffic
            accounting.tick(t0 + datetime.timedelta(seconds=40))
        v.refresh_from_db()
        self.assertEqual(v.used_seconds, 20, "idle time must not be charged on online-time plans")
        Voucher.objects.filter(pk=v.pk).update(used_seconds=3599)
        with self._counters({"10.20.0.50": {"up": 3_000_000, "down": 19_000_000}}):
            accounting.tick(t0 + datetime.timedelta(seconds=60))
        s.refresh_from_db()
        v.refresh_from_db()
        self.assertEqual(s.status, "ended")
        self.assertEqual(s.end_reason, "time finished")
        self.assertEqual(v.status, "exhausted")

    def test_fair_use_throttles_instead_of_cutting(self):
        v = create_batch(plan=self.day, quantity=1).vouchers.first()
        s = login_voucher(v.code, "10.20.0.52", "aa:aa:aa:aa:aa:03")
        calls = []
        def fake(cmd, **kw):
            calls.append(cmd)
            return {"10.20.0.52": {"up": 0, "down": 60 * 1024 * 1024}} if cmd == "hs_counters" else {}
        with mock.patch("apps.hotspot.services.accounting.agent.call", side_effect=fake):
            accounting.tick()
        s.refresh_from_db()
        self.assertTrue(s.throttled)
        self.assertEqual(s.down_kbps, 256)
        self.assertEqual(s.status, "active")
        self.assertIn("hs_set_rate", calls)

    def test_counter_reset_is_not_negative(self):
        v = create_batch(plan=self.day, quantity=1).vouchers.first()
        s = login_voucher(v.code, "10.20.0.53", "aa:aa:aa:aa:aa:04")
        Session.objects.filter(pk=s.pk).update(raw_down=5_000_000)
        with self._counters({"10.20.0.53": {"up": 0, "down": 1000}}):
            accounting.tick()
        s.refresh_from_db()
        self.assertEqual(s.bytes_down, 1000)

    def test_trial_once_per_day(self):
        hs = HotspotSettings.get()
        hs.trial_enabled = True
        hs.save()
        login_trial("10.20.0.70", "aa:aa:aa:aa:aa:70")
        with self.assertRaises(LoginError):
            login_trial("10.20.0.71", "aa:aa:aa:aa:aa:70")


class MoneyTests(Base):
    def test_reseller_wallet(self):
        r = Reseller.objects.create(name="Shop A", discount_pct=Decimal("10"))
        r.charge(Decimal("100"), "topup")
        b = reseller_buy_batch(r, self.plan, 5)  # 5 × 10 less 10% = 45
        r.refresh_from_db()
        self.assertEqual(r.balance, Decimal("55.00"))
        self.assertEqual(b.vouchers.count(), 5)
        self.assertEqual(Sale.objects.get(batch=b).amount, Decimal("45.00"))
        with self.assertRaises(ValueError):
            reseller_buy_batch(r, self.plan, 10)  # 90 > 55 and no credit
        self.assertEqual(Voucher.objects.filter(reseller=r).count(), 5, "failed purchase must not create codes")

    def test_sandbox_payment_issues_voucher_once(self):
        gw = PaymentGateway.objects.create(kind="sandbox", name="Test")
        p, res = start_payment(gw, self.plan, phone="7000000", ip="10.20.0.80", mac="aa:aa:aa:aa:aa:80")
        complete_payment(p)
        complete_payment(p)  # webhook + poll race
        p.refresh_from_db()
        self.assertEqual(p.status, "paid")
        self.assertIsNotNone(p.voucher)
        self.assertEqual(Sale.objects.filter(payment=p).count(), 1)
        self.assertTrue(Session.objects.filter(ip="10.20.0.80", status="active").exists(), "buyer is logged in automatically")

    def test_wave_webhook_signature(self):
        import hashlib
        import hmac
        import time
        from django.test import RequestFactory
        from apps.billing.services.gateways import WaveGateway
        gw = PaymentGateway(kind="wave", webhook_secret="s3cret")
        body = json.dumps({"data": {"client_reference": "EHSABC", "payment_status": "succeeded"}}).encode()
        ts = str(int(time.time()))
        sig = hmac.new(b"s3cret", ts.encode() + body, hashlib.sha256).hexdigest()
        req = RequestFactory().post("/x", data=body, content_type="application/json", HTTP_WAVE_SIGNATURE=f"t={ts},v1={sig}")
        self.assertEqual(WaveGateway(gw).verify_webhook(req), ("EHSABC", "paid"))
        bad = RequestFactory().post("/x", data=body, content_type="application/json", HTTP_WAVE_SIGNATURE=f"t={ts},v1=deadbeef")
        self.assertIsNone(WaveGateway(gw).verify_webhook(bad))


class PortalTests(Base):
    def test_portal_login_and_captive_api(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        c = self.client
        env = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_REAL_IP": "10.20.0.90"}
        r = c.get("/portal/api/captive", **env)
        self.assertEqual(r["Content-Type"], "application/captive+json")
        self.assertTrue(json.loads(r.content)["captive"])
        r = c.get("/portal/", **env)
        self.assertContains(r, "Connect")
        r = c.post("/portal/", {"mode": "voucher", "code": v.code}, **env)
        self.assertEqual(r.status_code, 302)
        body = json.loads(c.get("/portal/api/captive", **env).content)
        self.assertFalse(body["captive"])
        self.assertGreater(body["seconds-remaining"], 3000)
        self.assertContains(c.get("/portal/status/", **env), v.code)
        r = c.post("/portal/", {"mode": "voucher", "code": "WRONG"}, REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.20.0.91")
        self.assertContains(r, "not valid", status_code=400)

    def test_x_real_ip_only_trusted_from_loopback(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.first()
        r = self.client.post("/portal/", {"mode": "voucher", "code": v.code}, REMOTE_ADDR="8.8.8.8", HTTP_X_REAL_IP="10.20.0.99")
        self.assertContains(r, "not on a hotspot network", status_code=400)
