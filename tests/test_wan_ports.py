"""The WAN link form offers the box's ports as a list: free ports to pick, the LAN's ports greyed out with why,
another WAN's port not offered at all — and the server refuses a port two links would share."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.network.models import Bridge, Interface, Network, Vlan, WanLink

LIVE = [{"name": "enp0s3", "mac": "08:00:27:aa:bb:01", "up": True, "speed": 1000, "ipv4": ["192.168.1.132"],
         "driver": "e1000", "wireless": False},
        {"name": "enp0s8", "mac": "08:00:27:aa:bb:02", "up": False, "speed": 0, "ipv4": [], "driver": "e1000",
         "wireless": False},
        {"name": "eth2", "mac": "08:00:27:aa:bb:03", "up": True, "speed": 100, "ipv4": [], "driver": "r8169",
         "wireless": False},
        {"name": "wlan0", "mac": "08:00:27:aa:bb:04", "up": True, "speed": 0, "ipv4": [], "driver": "",
         "wireless": True}]


@mock.patch("apps.network.services.detect_interfaces", lambda sync=True: LIVE)
class WanPortTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        self.wan1 = WanLink.objects.create(name="wan1", iface="enp0s3", proto="static", address="192.168.1.132/24",
                                           gateway="192.168.1.1")
        Bridge.objects.create(name="br-hs", ports="eth2")
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.5.50.1/24", zone="hotspot", dhcp_enabled=False)
        Vlan.objects.create(name="vlan30", parent="enp0s8", vid=30)
        Interface.objects.create(name="usb0", present=False)

    def options(self, html):
        import re
        sel = html.split('name="iface"')[1].split("</select>")[0]
        return {v: ("disabled" in attrs) for v, attrs in re.findall(r'<option value="([^"]*)"([^>]*)>', sel)}

    def test_new_wan_offers_free_ports_only(self):
        html = self.client.get("/network/wans/add/").content.decode()
        opts = self.options(html)
        self.assertNotIn("enp0s3", opts)                      # wan1 has it
        self.assertFalse(opts["enp0s8"])                      # free: can be picked
        self.assertTrue(opts["eth2"])                         # the hotspot bridge's port: shown, not pickable
        self.assertIn("used by the bridge br-hs", html)
        self.assertIn("enp0s8 — no cable / link down", html)
        self.assertFalse(opts["vlan30"])
        self.assertFalse(opts["ppp0"])                        # a new PPPoE link
        self.assertIn("__type__", opts)                       # "Type a name…" for a port the box can't see
        self.assertNotIn("usb0", opts)                        # unplugged and not in use

    def test_editing_keeps_its_own_port_and_refuses_a_taken_one(self):
        html = self.client.get(f"/network/wans/{self.wan1.pk}/").content.decode()
        self.assertIn('<option value="enp0s3"  selected>', html.replace("disabled ", ""))
        self.assertIn("enp0s3 — link up · 1000 Mb/s · 192.168.1.132 · 08:00:27:aa:bb:01", html)
        base = {"name": "wan2", "proto": "dhcp", "mode": "balance", "weight": 1, "priority": 2, "down_kbps": 0,
                "up_kbps": 0, "health_targets": "1.1.1.1", "max_loss": 50, "max_rtt": 800, "mtu": 1500,
                "enabled": "on", "address": "", "gateway": "", "pppoe_parent": "", "pppoe_user": "",
                "pppoe_password": "", "mac_clone": "", "snat_ip": ""}
        r = self.client.post("/network/wans/add/", {**base, "iface": "enp0s3"})
        self.assertContains(r, "already the interface of another WAN link", status_code=400)
        r = self.client.post("/network/wans/add/", {**base, "iface": "eth2"})
        self.assertContains(r, "a port is either WAN or LAN", status_code=400)
        r = self.client.post("/network/wans/add/", {**base, "iface": "ppp0", "proto": "pppoe"})
        self.assertContains(r, "Choose the port the PPPoE modem is plugged into", status_code=400)
        r = self.client.post("/network/wans/add/", {**base, "iface": "enp0s8"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(WanLink.objects.get(name="wan2").iface, "enp0s8")
        html = self.client.get("/network/wans/add/").content.decode()
        self.assertNotIn('value="enp0s8"', html.split('name="iface"')[1].split("</select>")[0])
