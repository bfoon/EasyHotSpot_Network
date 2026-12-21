"""DHCP leases page: how full each network is and its address map, what kind of device each lease is, who is logged in
on it, how long its lease still runs, its traffic today — and the page stays live, with every action where it was."""
import datetime
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.hotspot.models import MacRule, Plan, Session, Voucher
from apps.network import lease_story
from apps.network.models import Network, StaticLease

LIVE_KEY = re.compile(r'data-live="([^"]+)"')


def leases(now):
    at = lambda minutes: now + datetime.timedelta(minutes=minutes)
    return [
        {"expires": at(300), "mac": "d0:3c:1f:2f:a7:ce", "ip": "10.5.0.20", "hostname": "Galaxy-A14"},
        {"expires": at(12), "mac": "3a:11:22:33:44:55", "ip": "10.5.0.21", "hostname": ""},       # private MAC, ending
        {"expires": at(600), "mac": "44:19:b6:00:00:01", "ip": "10.5.0.30", "hostname": "Hikvision-CAM"},
        {"expires": None, "mac": "00:11:22:33:44:66", "ip": "10.5.0.40", "hostname": "reception-pc"},  # reserved
        {"expires": at(500), "mac": "00:11:22:33:44:77", "ip": "10.5.0.41", "hostname": "bad-phone"},
    ]


class KindTests(TestCase):
    def test_what_kind_of_device(self):
        k = lambda vendor="", host="", private=False: lease_story.kind_of(vendor, host, private)[0]
        self.assertEqual(k("Samsung Electronics", "Galaxy-A14"), "phone")
        self.assertEqual(k("Samsung Electronics", "Samsung-TV"), "tv")
        self.assertEqual(k("Hangzhou Hikvision", ""), "camera")
        self.assertEqual(k("Apple", "Awas-MacBook-Air"), "laptop")
        self.assertEqual(k("Apple", "iPad"), "tablet")
        self.assertEqual(k("Routerboard.com", "MikroTik"), "router")
        self.assertEqual(k("Seiko Epson", "EPSON1A2B3C"), "printer")
        self.assertEqual(k("", "", private=True), "phone")
        self.assertEqual(k("", ""), "device")
        self.assertEqual(lease_story._seconds("12h"), 43200)
        self.assertEqual(lease_story._seconds("30m"), 1800)
        self.assertIsNone(lease_story._seconds("infinite"))
        self.assertEqual(lease_story._short(3 * 3600 + 5 * 60), "3 h 05")


class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("hotspot", "analytics"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.now = timezone.now()
        self.net = Network.objects.create(name="Market", iface="br-mk", cidr="10.5.0.1/24", zone="hotspot",
                                          dhcp_start="10.5.0.10", dhcp_end="10.5.0.73", lease_time="12h")
        StaticLease.objects.create(network=self.net, mac="00:11:22:33:44:66", ip="10.5.0.40", name="reception-pc")
        plan = Plan.objects.create(name="1 Day", price=10, plan_type="uptime", minutes=1440, validity_days=2)
        self.v = Voucher.objects.create(code="K7Q2", plan=plan)
        Session.objects.create(voucher=self.v, ip="10.5.0.20", mac="d0:3c:1f:2f:a7:ce", status="active")
        MacRule.objects.create(mac="00:11:22:33:44:77", action="block", comment="test")
        from apps.analytics import collect
        agg = collect.Aggregate()
        agg.flow("out", "10.5.0.20", "8.8.8.8", "tcp", 443, 1000, 4_000_000)
        collect.store("box", agg, self.now - datetime.timedelta(minutes=2))
        p = mock.patch("apps.network.views.read_leases", side_effect=lambda: leases(self.now))
        p.start()
        self.addCleanup(p.stop)
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)

    def test_the_story_of_each_address(self):
        r = self.client.get("/network/leases/")
        self.assertEqual(r.status_code, 200)
        rows = {l["ip"]: l for l in r.context["leases"]}
        self.assertEqual(rows["10.5.0.20"]["who"]["label"], "K7Q2")
        self.assertEqual(rows["10.5.0.20"]["who"]["href"], f"/hotspot/vouchers/{self.v.pk}/")
        self.assertEqual(rows["10.5.0.20"]["bytes"], 4_001_000)
        self.assertIn("path=device:10.5.0.20", rows["10.5.0.20"]["drill"])
        self.assertTrue(rows["10.5.0.21"]["private"] and rows["10.5.0.21"]["soon"])
        self.assertEqual(rows["10.5.0.30"]["kind"], "camera")
        self.assertEqual(rows["10.5.0.40"]["name"], "reception-pc")
        self.assertEqual(rows["10.5.0.20"]["left_pct"], 42)                     # 5 of 12 hours left
        self.assertEqual(r.context["kpis"]["online"], 1)
        self.assertEqual(r.context["kpis"]["soon"], 1)
        self.assertEqual(r.context["kpis"]["blocked"], 1)
        pool = r.context["pools"][0]
        self.assertEqual((pool["name"], pool["size"], pool["leased"], pool["reserved"], pool["online"]), ("Market", 64, 5, 1, 1))
        self.assertEqual(pool["free"], 59)
        states = {c["ip"]: c["st"] for c in pool["cells"]}
        self.assertEqual(len(pool["cells"]), 64)
        self.assertEqual((states["10.5.0.20"], states["10.5.0.21"], states["10.5.0.40"], states["10.5.0.41"], states["10.5.0.11"]),
                         ("online", "soon", "reserved", "blocked", "free"))
        html = r.content.decode()
        self.assertIn('data-in data-ip="10.5.0.20"', html.replace('data-net="market" ', ""))
        self.assertIn("K7Q2", html)
        self.assertIn('class="c st-online" data-ip="10.5.0.20"', html)
        self.assertIn("ehs-leases.js", html)
        for action in ("disconnect", "block", "unblock", "release"):
            self.assertIn(f'value="{action}"', html)
        self.assertIn("Reserve", html)
        r = self.client.get("/network/leases/?sort=traffic")
        self.assertEqual(r.context["leases"][0]["ip"], "10.5.0.20")
        r = self.client.get("/network/leases/?sort=left")
        self.assertEqual(r.context["leases"][0]["ip"], "10.5.0.21")

    def test_big_pools_fold_into_squares(self):
        self.net.dhcp_start, self.net.dhcp_end, self.net.cidr = "10.5.0.10", "10.5.7.250", "10.5.0.1/21"
        self.net.save()
        pool = self.client.get("/network/leases/").context["pools"][0]
        self.assertLessEqual(len(pool["cells"]), lease_story.MAP_CELLS)
        self.assertGreater(pool["step"], 1)
        self.assertEqual(pool["step"], 4)
        self.assertEqual(pool["cells"][2]["st"], "online")          # 10.5.0.18–21: the logged-in phone beats the rest

    def test_live_regions_and_a_viewer(self):
        html = self.client.get("/network/leases/").content.decode()
        keys = LIVE_KEY.findall(html)
        self.assertEqual(len(keys), len(set(keys)))
        for k in ("lease-kpis", "lease-pools", "leases"):
            self.assertIn(k, keys)
        live = self.client.get("/network/leases/", HTTP_X_EHS_LIVE=",".join(keys))
        self.assertEqual(sorted(set(LIVE_KEY.findall(live.content.decode()))), sorted(keys))
        viewer = get_user_model().objects.create_user("look", password="pw-look-123")
        UserProfile.objects.update_or_create(user=viewer, defaults={"role": "viewer"})
        self.client.force_login(viewer)
        r = self.client.get("/network/leases/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('value="disconnect"', r.content.decode())
        self.assertNotIn("Check DHCP servers", r.content.decode())
        self.assertContains(r, "no-act")
