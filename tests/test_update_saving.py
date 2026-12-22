"""Saving the GBs phones spend on updates (TapTap K, 21 Dec 2026: 46.8 GB of "Google Play & Android" on two Starlinks,
nothing from the box). What the box can keep, it keeps once (tests/test_proxy.py); what no cache can keep — Play Store and
App Store apps come encrypted — is saved by telling phones the hotspot is metered: DHCP option 43 ANDROID_METERED, from
the box's own DHCP server and from a MikroTik's."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.core.models import ApplianceSettings, Module
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import footprint, router_metered, routeros
from apps.proxy.models import ProxySettings
from engine import dnsmasq

from .test_mikrotik import _ctx
from .test_mikrotik_shield import Conn

LINE = '43,"ANDROID_METERED"'


class BoxDhcpTests(SimpleTestCase):
    def cfg(self, metered):
        return {"lans": [{"iface": "br-hs", "cidr": "10.20.0.1/22", "zone": "hotspot",
                          "dhcp": {"start": "10.20.0.10", "end": "10.20.3.250", "netmask": "255.255.252.0"}},
                         {"iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan",
                          "dhcp": {"start": "10.10.0.10", "end": "10.10.0.200"}}],
                "relayed": [{"iface": "eth1", "tag": "mt-1", "start": "172.16.0.10", "end": "172.16.7.250",
                             "netmask": "255.255.248.0", "router": "172.16.0.1", "dns": "172.16.0.1"}],
                "proxy": {"enabled": True, "metered": metered}}

    def test_hotspot_and_relayed_networks_only(self):
        on = dnsmasq.render(self.cfg(True))
        self.assertIn(f"dhcp-option-force=tag:br-hs,{LINE}", on)          # forced: phones don't ask for 43
        self.assertIn(f"dhcp-option-force=tag:r-mt1,{LINE}", on)          # a MikroTik's customers the box serves
        self.assertNotIn(f"tag:br-lan,{LINE}", on)                         # the office is not told
        self.assertNotIn("ANDROID_METERED", dnsmasq.render(self.cfg(False)))


def router_db():
    return {"/ip/hotspot": [{"id": "*1", "name": "hs", "interface": "bridge-hotspot"}],
            "/ip/address": [{"id": "*a", "address": "172.16.0.1/21", "interface": "bridge-hotspot"},
                            {"id": "*b", "address": "192.168.88.1/24", "interface": "ether5"}],
            "/ip/dhcp-server/network": [{"id": "*d1", "address": "172.16.0.0/21", "gateway": "172.16.0.1",
                                         "dhcp-option": "my-ntp"},
                                        {"id": "*d2", "address": "192.168.88.0/24", "gateway": "192.168.88.1"}],
            "/ip/dhcp-server/option": [{"id": "*o1", "name": "my-ntp", "code": "42", "value": "'10.0.0.5'"}]}


class RouterTests(TestCase):
    def setUp(self):
        for k in ("mikrotik", "proxy"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw", box_address="10.10.10.2")
        self.db = router_db()
        p = mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
        p.start()
        self.addCleanup(p.stop)

    def opt(self):
        return [r for r in self.db["/ip/dhcp-server/option"] if r["name"] == router_metered.OPTION]

    def nets(self):
        return {r["address"]: r.get("dhcp-option", "") for r in self.db["/ip/dhcp-server/network"]}

    def test_on_and_off_keep_the_owners_options(self):
        done = router_metered.enable(self.mt)
        self.assertIn("172.16.0.0/21", done[0])
        o = self.opt()
        self.assertEqual(len(o), 1)
        self.assertEqual((o[0]["code"], o[0]["value"], o[0]["force"]), ("43", "'ANDROID_METERED'", "yes"))
        self.assertEqual(self.nets(), {"172.16.0.0/21": "my-ntp,ehs-metered", "192.168.88.0/24": ""})  # hotspot only
        router_metered.enable(self.mt)                                       # again: still one of each
        self.assertEqual((len(self.opt()), self.nets()["172.16.0.0/21"]), (1, "my-ntp,ehs-metered"))
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.setup["metered"], {"on": True, "nets": ["172.16.0.0/21"], "forced": True})
        st = router_metered.status(self.mt)
        self.assertEqual((st["option"], st["carried"]), (True, 1))
        router_metered.disable(self.mt)
        self.assertEqual(self.opt(), [])
        self.assertEqual(self.nets()["172.16.0.0/21"], "my-ntp")
        self.assertEqual([r["name"] for r in self.db["/ip/dhcp-server/option"]], ["my-ntp"])
        self.mt.refresh_from_db()
        self.assertFalse(router_metered.status(self.mt)["on"])

    def test_routeros_6_has_no_force(self):
        self.db["reject"] = {"force": None}
        done = router_metered.enable(self.mt)
        self.assertNotIn("force", self.opt()[0])
        self.assertIn("RouterOS 7", done[-1])
        self.mt.refresh_from_db()
        self.assertFalse(self.mt.setup["metered"]["forced"])

    def test_no_hotspot_means_every_network_and_none_is_refused(self):
        self.db["/ip/hotspot"] = []
        router_metered.enable(self.mt)
        self.assertTrue(all(router_metered.OPTION in v for v in self.nets().values()))
        self.db["/ip/dhcp-server/network"] = []
        with self.assertRaisesRegex(routeros.RouterError, "hands out no addresses"):
            router_metered.enable(self.mt)
        self.mt.mode = "monitor"
        self.mt.save()
        with self.assertRaisesRegex(routeros.RouterError, "Watch only"):
            router_metered.enable(self.mt)

    def test_what_the_box_put_here_explains_it(self):
        r = {"id": "*o2", "name": "ehs-metered", "code": "43", "value": "'ANDROID_METERED'"}
        self.assertTrue(footprint._ours(r))
        self.assertEqual(footprint._info("/ip/dhcp-server/option", r)["title"], "Phones told the Wi-Fi is metered")
        self.assertIn("/ip/dhcp-server/option", footprint.MENUS)

    def test_page(self):
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))
        r = self.client.get("/proxy/cache/")
        self.assertContains(r, "What no cache can keep")
        self.assertContains(r, "Google Play and the App Store send apps encrypted")
        self.assertContains(r, 'value="router_metered_on"')
        self.assertContains(r, "Samsung, Xiaomi &amp; Huawei phone updates")
        ApplianceSettings.objects.update(config_dirty=False)
        r = self.client.post("/proxy/cache/", {"action": "metered_on"}, follow=True)
        self.assertTrue(ProxySettings.get().metered)
        self.assertTrue(ApplianceSettings.get().config_dirty)                # the box's DHCP: press Apply
        self.assertContains(r, "press Apply")
        from apps.core.services.config_builder import build_cfg
        self.assertTrue(build_cfg()["proxy"]["metered"])
        r = self.client.post("/proxy/cache/", {"action": "router_metered_on", "router": self.mt.pk}, follow=True)
        self.assertContains(r, "told the Wi-Fi is metered when they renew their address")
        self.assertEqual(len(self.opt()), 1)
        self.assertContains(r, 'value="router_metered_off"')
        r = self.client.post("/proxy/cache/", {"action": "router_metered_off", "router": self.mt.pk}, follow=True)
        self.assertEqual(self.opt(), [])
        self.client.post("/proxy/cache/", {"action": "metered_off"})
        self.assertFalse(ProxySettings.get().metered)
