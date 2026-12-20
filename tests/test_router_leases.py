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
