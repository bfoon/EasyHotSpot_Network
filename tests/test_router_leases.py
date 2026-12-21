"""DHCP leases page: the MikroTik's own leases (its customers get addresses from the router, TapTap K), live."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import routeros, versions

from .test_mikrotik import _ctx
from .test_mikrotik_shield import Conn


class RouterLeasesTests(TestCase):
    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        cache.clear()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw")
        self.db = {"/ip/dhcp-server/lease": [
            {"id": "*1", "address": "172.16.1.148", "mac-address": "D0:3C:1F:2F:A7:CE", "host-name": "office-pc",
             "status": "bound", "expires-after": "52m", "dynamic": "true", "server": "hs-dhcp"},
            {"id": "*2", "address": "172.16.1.20", "mac-address": "AA:BB:CC:00:00:02", "status": "waiting",
             "dynamic": "true", "last-seen": "3h"}]}
        self.calls = 0

        def api(mt, timeout=8):
            self.calls += 1
            return _ctx(Conn(self.db))
        p = mock.patch.object(routeros, "api", api)
        p.start()
        self.addCleanup(p.stop)
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))

    def test_the_routers_leases_show_and_are_read_once(self):
        r = self.client.get("/network/leases/")
        self.assertContains(r, "Given by the router")
        self.assertContains(r, "172.16.1.148")
        self.assertContains(r, "office-pc")
        self.assertContains(r, "1 connected, 2 leases")
        self.assertContains(r, 'data-live="mt-leases-')
        self.client.get("/network/leases/")
        self.assertEqual(self.calls, 1)                                         # cached: one read per 10 s

    def test_keep_makes_it_static_on_the_router(self):
        made = []
        orig = Conn.get_resource

        def gr(conn, path):
            res = orig(conn, path)
            res.call = lambda cmd, args=None: made.append((cmd, args))
            return res
        with mock.patch.object(Conn, "get_resource", gr):
            r = self.client.post("/network/leases/", {"action": "mt_static", "router": self.mt.pk,
                                                      "ip": "172.16.1.148", "name": "office-pc"}, follow=True)
            self.assertEqual(made, [])                                   # the device must be named (its MAC)
            self.assertContains(r, "Refresh the page to confirm the device")
            r = self.client.post("/network/leases/", {"action": "mt_static", "router": self.mt.pk, "ip": "172.16.1.148",
                                                      "mac": "d0:3c:1f:2f:a7:ce", "name": "office-pc"}, follow=True)
        self.assertEqual(made, [("make-static", {"numbers": "*1"})])
        self.assertContains(r, "Lease updated for 172.16.1.148")

    def test_router_customers_get_the_whole_story(self):
        """Who is on each address (the box is the router's RADIUS: its sessions name the voucher), its traffic, how
        long its lease still runs (the pool's lease time) and an address map of the router's own pool."""
        from apps.analytics import collect
        from apps.hotspot.models import Plan, Session, Voucher
        from apps.network.lease_story import ros_seconds
        from django.utils import timezone
        Module.objects.update_or_create(key="analytics", defaults={"enabled": True})
        invalidate()
        self.db["/ip/dhcp-server"] = [{"name": "hs-dhcp", "address-pool": "hs-pool", "lease-time": "1h", "interface": "bridge"}]
        self.db["/ip/pool"] = [{"name": "hs-pool", "ranges": "172.16.1.10-172.16.1.254"}]
        v = Voucher.objects.create(code="K7Q2", plan=Plan.objects.create(name="1 Day", price=10, plan_type="uptime",
                                                                         minutes=1440, validity_days=2))
        Session.objects.create(nas=self.mt, voucher=v, ip="172.16.1.148", mac="d0:3c:1f:2f:a7:ce", status="active")
        agg = collect.Aggregate()
        agg.add("device", "172.16.1.148", 7_000_000)
        collect.store(f"mt:{self.mt.pk}", agg, timezone.now())
        r = self.client.get("/network/leases/")
        rows = {x["ip"]: x for x in r.context["routers"][0]["rows"]}
        pc, away = rows["172.16.1.148"], rows["172.16.1.20"]
        self.assertEqual((pc["who"]["label"], pc["who"]["href"]), ("K7Q2", f"/hotspot/vouchers/{v.pk}/"))
        self.assertEqual(pc["bytes"], 7_000_000)
        self.assertIn(f"source=mt:{self.mt.pk}&path=device:172.16.1.148", pc["drill"])
        self.assertEqual((pc["left"], pc["left_pct"], pc["soon"], pc["connected"]), (3120, 87, False, True))
        self.assertEqual(pc["kind"], "laptop")                                  # "office-pc"
        self.assertFalse(away["connected"])
        pool = next(p for p in r.context["pools"] if p["zone"] == "router")
        self.assertEqual((pool["name"], pool["first"], pool["last"], pool["size"], pool["lease"]),
                         ("TapTap K · hs-pool", "172.16.1.10", "172.16.1.254", 245, "1 h"))
        states = {c["ip"]: c["st"] for c in pool["cells"]}
        self.assertEqual((states["172.16.1.148"], states["172.16.1.20"], states["172.16.1.11"]), ("online", "idle", "free"))
        self.assertEqual((r.context["kpis"]["devices"], r.context["kpis"]["connected"], r.context["kpis"]["online"]), (2, 1, 1))
        html = r.content.decode()
        self.assertIn('data-f="off"', html)                                     # "Not connected", for routers
        self.assertIn("data-off", html)
        self.assertIn('class="ld-chip" href="/hotspot/vouchers/', html)
        self.assertIn("lease 1 h", html)
        self.client.get("/network/leases/")
        self.assertEqual(self.calls, 1)                                         # pools read with the leases, once
        self.assertEqual([ros_seconds(x) for x in ("44m7s", "1d2h", "00:10:00", "1w2d03:04:05", "never", "")],
                         [2647, 93600, 600, 788645, None, None])

    def test_offline_router_says_so(self):
        def down(mt, timeout=8):
            raise OSError("timed out")
        with mock.patch.object(routeros, "api", down):
            r = self.client.get("/network/leases/")
        self.assertContains(r, "t read it: timed out")


class SameVersionTests(TestCase):
    def test_stable_suffix_is_not_an_upgrade(self):
        self.assertEqual(versions.same_version("7.24.5 (stable)"), versions.same_version("7.24.5"))
        self.assertNotEqual(versions.same_version("7.24.5"), versions.same_version("7.25"))
