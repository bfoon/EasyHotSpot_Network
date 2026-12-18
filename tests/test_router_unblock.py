"""Addresses blocked on a router: listed and unblocked (also on Watch only); a router's own customers are never
blocked by a guess; DHCP watch counts every network the router serves as its own (TapTap K, 18 Dec 2026)."""
import io
from contextlib import redirect_stdout
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone

from apps.mikrotik.services import protect
from apps.security.models import BlockedHost
from apps.security.services import response

from .test_mikrotik_shield import Base


class RouterUnblockTests(Base):
    def setUp(self):
        super().setUp()
        self.mt.setup = {"customer_nets": ["172.16.0.0/21"]}
        self.mt.save()
        self.db["/ip/firewall/address-list"] += [
            {"id": "*b1", "list": "ehs-blocked", "address": "172.16.2.29", "comment": "EHS Shield"},
            {"id": "*b2", "list": "ehs-blocked", "address": "198.51.100.4", "comment": "EHS Shield"},
            {"id": "*b3", "list": "ehs-threats", "address": "5.5.0.0/16"}]
        self.db["/interface/bridge/filter"] = [
            {"id": "*f1", "src-mac-address": "98:DE:D0:11:22:33/FF:FF:FF:FF:FF:FF",
             "comment": "EasyHotSpot: DHCP watch - another DHCP server TP-Link on ether2"}]

    def _lists(self):
        return sorted((x["list"], x["address"]) for x in self.db["/ip/firewall/address-list"])

    def test_everything_blocked_is_listed_customers_first(self):
        rows = protect.blocked_on(self.mt)
        self.assertEqual(rows[0]["address"], "172.16.2.29")
        self.assertTrue(rows[0]["customer"])
        addrs = {r["address"] for r in rows}
        self.assertIn("98:DE:D0:11:22:33", addrs)
        self.assertIn("45.9.20.7", addrs)                                    # caught by the router itself
        self.assertNotIn("5.5.0.0/16", addrs)                                # attacker networks are not listed
        self.assertNotIn("1.1.1.1", addrs)                                   # the owner's own list

    def test_one_address_comes_off_the_router_and_the_box(self):
        with mock.patch("apps.mikrotik.tasks.push_blocks.apply_async"):
            BlockedHost.objects.create(ip="198.51.100.4", kind="ip", reason="x", until=timezone.now())
            self.assertEqual(protect.unblock_on(self.mt, "198.51.100.4"), ["198.51.100.4"])
        self.assertNotIn(("ehs-blocked", "198.51.100.4"), self._lists())
        self.assertFalse(BlockedHost.objects.filter(ip="198.51.100.4", active=True).exists())

    def test_all_on_a_watch_only_router_takes_away_only_what_the_box_put_there(self):
        self.mt.mode = "monitor"
        self.mt.save()
        gone = protect.unblock_on(self.mt, "all")
        self.assertIn("98:DE:D0:11:22:33", gone)
        self.assertEqual(self.db["/interface/bridge/filter"], [])
        self.assertEqual(self._lists(), [("ehs-threats", "5.5.0.0/16"), ("my-list", "1.1.1.1")])

    def test_a_watch_only_router_gets_no_new_blocks(self):
        self.mt.mode = "monitor"
        self.mt.save()
        a, r = protect.sync_lists(self.mt, {"ehs-blocked": {"203.0.113.9", "198.51.100.4"}})
        self.assertEqual((a, r), (0, 1))                                     # 172.16.2.29 removed, nothing added
        self.assertNotIn(("ehs-blocked", "203.0.113.9"), self._lists())

    def test_the_box_never_blocks_a_routers_customer_by_itself(self):
        with self.assertRaisesRegex(response.BlockRefused, "customer of the router Shop"):
            response.block("172.16.2.29", "scan", by="auto")
        with mock.patch.object(response.agent, "call"), mock.patch("apps.mikrotik.tasks.push_blocks.apply_async"):
            bh = response.block("172.16.2.29", "by hand", by="manual")       # by hand still works
        self.assertEqual(bh.kind, "ip")

    def test_old_automatic_blocks_on_customers_are_lifted_at_the_next_sync(self):
        with mock.patch("apps.mikrotik.tasks.push_blocks.apply_async"), mock.patch.object(response.agent, "call"):
            BlockedHost.objects.create(ip="172.16.2.29", kind="ip", reason="flow", by="auto", until=timezone.now())
            BlockedHost.objects.create(ip="198.51.100.4", kind="ip", reason="ids", by="auto", until=timezone.now())
            protect.sync_lists(self.mt)
        self.assertFalse(BlockedHost.objects.filter(ip="172.16.2.29", active=True).exists())
        self.assertTrue(BlockedHost.objects.filter(ip="198.51.100.4", active=True).exists())
        self.assertNotIn(("ehs-blocked", "172.16.2.29"), self._lists())

    def test_page_and_terminal(self):
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        page = self.client.get(f"/mikrotik/{self.mt.pk}/protect/")
        self.assertContains(page, "Unblock the router's customers (1)")
        self.assertContains(page, "172.16.2.29")
        r = self.client.post(f"/mikrotik/{self.mt.pk}/protect/", {"action": "unblock_customers"})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn(("ehs-blocked", "172.16.2.29"), self._lists())
        out = io.StringIO()
        with redirect_stdout(out):
            call_command("ehs", "router-unblock", "Shop", "--list")
        self.assertIn("98:DE:D0:11:22:33", out.getvalue())
        with redirect_stdout(out):
            call_command("ehs", "router-unblock", "Shop", "45.9.20.7")
        self.assertIn("unblocked: 45.9.20.7", out.getvalue())


class TapTapNeverBlockedTests(Base):
    """TapTap K, 18 Dec 2026: the Shield put TapTap's server (185.167.96.175) in the box's own block set — Link,
    platform check-ins and updates all timed out while every other site worked."""

    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.set("security:taptap-ips", ["185.167.96.175"], 60)

    def test_the_taptap_server_can_not_be_blocked(self):
        with self.assertRaisesRegex(response.BlockRefused, "TapTap server"):
            response.block("185.167.96.175", "scan", by="auto")

    def test_an_old_block_on_it_is_lifted_within_a_minute(self):
        with mock.patch("apps.mikrotik.tasks.push_blocks.apply_async"), mock.patch.object(response.agent, "call") as ag:
            BlockedHost.objects.create(ip="185.167.96.175", kind="ip", reason="flow", by="auto",
                                       until=timezone.now() + timezone.timedelta(hours=1))
            BlockedHost.objects.create(ip="198.51.100.4", kind="ip", reason="ids", by="auto",
                                       until=timezone.now() + timezone.timedelta(hours=1))
            response.expire()
        self.assertFalse(BlockedHost.objects.filter(ip="185.167.96.175", active=True).exists())
        self.assertTrue(BlockedHost.objects.filter(ip="198.51.100.4", active=True).exists())
        ag.assert_any_call("ids_unblock", ip="185.167.96.175")

    def test_the_address_is_looked_up_by_name(self):
        from django.core.cache import cache
        cache.delete("security:taptap-ips")
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("185.167.96.175", 443))]):
            self.assertEqual(response.taptap_ips(), ["185.167.96.175"])


class DoctorBlockedTests(RouterUnblockTests):
    """Router Doctor › "Some customers or websites are blocked; the box can't reach TapTap"."""

    def _examine(self, policy="safe"):
        from apps.mikrotik.services import router_doctor as rd

        from .test_mikrotik_shield import Conn
        return rd.examine(self.mt, symptoms=["blocked"], policy=policy, conn=Conn(self.db), box_state={})

    def test_customers_on_the_shield_list_are_found_and_freed(self):
        rep = self._examine()
        f = next(f for f in rep["findings"] if f["key"] == "blocked-customers")
        self.assertTrue(f["fixed"], f)
        self.assertNotIn(("ehs-blocked", "172.16.2.29"), self._lists())

    def test_watch_only_only_tells(self):
        self.mt.mode = "monitor"
        self.mt.save()
        rep = self._examine()
        f = next(f for f in rep["findings"] if f["key"] == "blocked-customers")
        self.assertEqual((f["level"], f["fixed"]), ("fail", False))
        self.assertIn(("ehs-blocked", "172.16.2.29"), self._lists())

    def test_taptap_blocked_on_the_box_and_many_scans(self):
        from django.core.cache import cache
        cache.set("security:taptap-ips", ["185.167.96.175"], 60)
        with mock.patch("apps.mikrotik.tasks.push_blocks.apply_async"), mock.patch.object(response.agent, "call"):
            BlockedHost.objects.create(ip="185.167.96.175", kind="ip", reason="threat score 100 — last: Port scan",
                                       by="auto", until=timezone.now() + timezone.timedelta(hours=1))
            for i in range(5):
                BlockedHost.objects.create(ip=f"17.248.215.{i}", kind="ip", reason="threat score 100 — last: Port scan",
                                           by="auto", until=timezone.now() + timezone.timedelta(hours=1))
            rep = self._examine()
        keys = {f["key"]: f for f in rep["findings"]}
        self.assertTrue(keys["blocked-taptap"]["fixed"])
        self.assertEqual(keys["blocked-scans"]["level"], "warn")              # not a safe fix: only with --all
        self.assertFalse(BlockedHost.objects.filter(ip="185.167.96.175", active=True).exists())
