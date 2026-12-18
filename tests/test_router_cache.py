"""A MikroTik's customers get their updates from the box's cache (TapTap K, 18 Dec 2026: customers behind the router
never passed the box, so Cache & saving kept nothing)."""
import shutil
import subprocess
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import router_cache, routeros

from .test_mikrotik import _ctx
from .test_mikrotik_shield import Conn


def router_db():
    return {"/ip/hotspot": [{"id": "*1", "name": "hs", "interface": "bridge-hotspot"}],
            "/ip/address": [{"id": "*a", "address": "172.16.0.1/21", "interface": "bridge-hotspot"},
                            {"id": "*b", "address": "10.10.10.1/29", "interface": "ether5"}],
            "/ip/firewall/nat": [{"id": "*n1", "chain": "srcnat", "action": "masquerade", "comment": "mine"}],
            "/ip/firewall/address-list": [], "/tool/netwatch": []}


class RouterCacheTests(TestCase):
    def setUp(self):
        for k in ("mikrotik", "proxy"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw", box_address="10.10.10.2")
        self.db = router_db()
        p = mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
        p.start()
        self.addCleanup(p.stop)

    def test_on_and_off(self):
        done = router_cache.enable(self.mt)
        self.assertIn("the box's cache 10.10.10.2:3129", done[0])
        rule = next(r for r in self.db["/ip/firewall/nat"] if r.get("comment") == router_cache.NAT)
        self.assertEqual((rule["chain"], rule["dst-port"], rule["hotspot"], rule["to-addresses"], rule["to-ports"],
                          rule["dst-address-list"]), ("dstnat", "80", "auth", "10.10.10.2", "3129", "!ehs-no-cache"))
        lst = {r["address"] for r in self.db["/ip/firewall/address-list"] if r["list"] == "ehs-no-cache"}
        self.assertTrue({"10.0.0.0/8", "172.16.0.0/12", "10.10.10.2"} <= lst)
        w = self.db["/tool/netwatch"][0]
        self.assertEqual((w["host"], w["type"], w["port"]), ("10.10.10.2", "tcp-conn", "3129"))
        self.assertIn("/ip firewall nat disable", w["down-script"])
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.setup["cache"]["nets"], ["172.16.0.0/21"])
        from apps.mikrotik.services.locate import cache_nets
        self.assertEqual(cache_nets(), ["172.16.0.0/21"])
        router_cache.enable(self.mt)                                        # again: still one of each
        self.assertEqual(sum(1 for r in self.db["/ip/firewall/nat"] if r.get("comment") == router_cache.NAT), 1)
        self.assertEqual(len(self.db["/tool/netwatch"]), 1)
        router_cache.disable(self.mt)
        self.assertEqual([r.get("comment") for r in self.db["/ip/firewall/nat"]], ["mine"])   # the owner's stays
        self.assertEqual(self.db["/tool/netwatch"], [])
        self.assertEqual(self.db["/ip/firewall/address-list"], [])
        self.assertEqual(cache_nets(), [])

    def test_watch_only_and_no_proxy_refuse(self):
        self.mt.mode = "monitor"
        self.mt.save()
        with self.assertRaisesRegex(routeros.RouterError, "Watch only"):
            router_cache.enable(self.mt)
        self.mt.mode = "hotspot"
        self.mt.save()
        Module.objects.filter(key="proxy").update(enabled=False)
        invalidate()
        self.assertIn("Cache & saving", router_cache.can(self.mt))

    def test_the_box_lets_them_in(self):
        from apps.core.services.config_builder import build_cfg
        from engine import nft
        router_cache.enable(self.mt)
        cfg = build_cfg()
        self.assertEqual(cfg["mikrotik"]["cache"], ["172.16.0.0/21"])
        text = nft.render({**cfg, "wans": [{"name": "w", "iface": "eth0", "mark": 1}],
                           "lans": [{"name": "l", "iface": "br-lan", "cidr": "10.20.0.1/24", "zone": "lan"}]})
        self.assertIn("set mt_cache { type ipv4_addr; flags interval; auto-merge; elements = { 172.16.0.0/21 }; }", text)
        self.assertIn("ip saddr @mt_cache tcp dport 3129 counter accept", text)
        self.assertIn("ip saddr @mt_nas tcp dport 3129 counter accept", text)
        if shutil.which("nft") and shutil.which("unshare"):
            r = subprocess.run(["unshare", "-rn", "nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if r.returncode != 0 and "Operation not permitted" not in r.stderr:
                self.fail(r.stderr[-1500:])

    def test_page(self):
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))
        r = self.client.get("/proxy/cache/")
        self.assertContains(r, "Customers of your MikroTiks")
        self.assertContains(r, "Send its updates through the cache")
        r = self.client.post("/proxy/cache/", {"action": "router_cache_on", "router": self.mt.pk}, follow=True)
        self.assertContains(r, "the box&#x27;s cache")
        self.assertContains(r, "on</span>")

    def test_the_agent_refreshes_the_set_live(self):
        from agent.core import Agent, RecordingRunner

        class Run(RecordingRunner):
            def run(self, cmd, input_text=None, timeout=60, check=False):
                self.last = input_text
                return super().run(cmd, input_text, timeout, check)
        run = Run()
        Agent(runner=run, state_file="/dev/null").cmd_mt_sets(nas=["10.10.10.1"], flows=[], cache=["172.16.0.0/21"])
        self.assertIn("flush set inet ehs mt_cache", run.last)
        self.assertIn("add element inet ehs mt_cache { 172.16.0.0/21 }", run.last)
