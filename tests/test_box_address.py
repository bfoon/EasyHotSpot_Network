"""The box's own fixed address (recommended), the box as the main network's DHCP server and DNS forwarder, and
the raw-Ethernet probes behind "is this address free?" and "who hands out addresses here?"."""
import ipaddress
import socket
import struct
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from apps.core.services.config_builder import build_cfg, validate_cfg
from apps.network import address as A
from apps.network.models import Network, NetworkSettings, StaticLease, WanLink, suggest_pool
from engine import dnsmasq, l2probe, nft


def agent_fake(**answers):
    """agent.call stand-in: answers by command name (callables get the kwargs)."""
    def call(cmd, **kw):
        kw.pop("timeout", None)
        a = answers.get(cmd)
        return a(**kw) if callable(a) else a
    return call


LEASE = {"iface": "eth0", "address": "192.168.1.23", "netmask": "255.255.255.0", "router": "192.168.1.1",
         "dns": "192.168.1.1", "server_address": "192.168.1.1", "lifetime": "86400",
         "addresses": ["192.168.1.23/24"], "dynamic": True}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.w = WanLink.objects.create(name="fibre", iface="eth0", proto="dhcp")
        for name, iface, cidr, zone in (("Hotspot", "br-hs", "10.20.0.1/22", "hotspot"),
                                        ("Office LAN", "br-lan", "10.10.0.1/24", "lan")):
            n = Network(name=name, iface=iface, cidr=cidr, zone=zone)
            n.full_clean()
            n.save()
        p = mock.patch.object(A, "_apply_later", lambda seconds: None)       # no background apply in tests
        p.start()
        self.addCleanup(p.stop)

    def fixed(self, **kw):
        w = self.w
        w.proto, w.address, w.gateway = "static", "192.168.1.250/24", "192.168.1.1"
        for k, v in kw.items():
            setattr(w, k, v)
        w.full_clean()
        w.save()
        return w


class ModelTests(Base):
    def test_pool_suggestion_skips_the_box_and_the_router(self):
        net = ipaddress.IPv4Network("192.168.1.0/24")
        self.assertEqual(suggest_pool(net), ("192.168.1.100", "192.168.1.199"))
        self.assertEqual(suggest_pool(net, ["192.168.1.100"]), ("192.168.1.101", "192.168.1.199"))
        lo, hi = suggest_pool(net, ["192.168.1.150"])
        self.assertFalse(ipaddress.IPv4Address(lo) <= ipaddress.IPv4Address("192.168.1.150") <= ipaddress.IPv4Address(hi))

    def test_serving_needs_a_fixed_private_address(self):
        self.w.serve_dhcp = True
        with self.assertRaises(ValidationError) as e:
            self.w.full_clean()
        self.assertIn("fixed address first", str(e.exception))
        w = self.w
        w.proto, w.address, w.gateway = "static", "41.223.1.10/29", "41.223.1.9"
        with self.assertRaises(ValidationError) as e:
            w.full_clean()
        self.assertIn("public address", str(e.exception))

    def test_range_is_filled_checked_and_dns_follows(self):
        w = self.fixed(serve_dhcp=True)
        self.assertEqual((w.dhcp_start, w.dhcp_end), ("192.168.1.100", "192.168.1.199"))
        self.assertTrue(w.serve_dns)                          # handing itself out as DNS: it must answer
        w.dhcp_start, w.dhcp_end = "192.168.1.200", "192.168.1.254"
        with self.assertRaises(ValidationError) as e:
            w.full_clean()
        self.assertIn("box's own address", str(e.exception))

    def test_gateway_must_be_on_the_network(self):
        w = self.w
        w.proto, w.address, w.gateway = "static", "192.168.1.250/24", "10.0.0.1"
        with self.assertRaises(ValidationError):
            w.full_clean()


class EngineTests(Base):
    def test_dnsmasq_and_firewall_for_the_main_network(self):
        self.fixed(serve_dhcp=True, dhcp_lease="8h")
        StaticLease.objects.create(wan=self.w, mac="dc:2c:6e:11:22:33", ip="192.168.1.17", name="ShopRouter")
        cfg = build_cfg()
        self.assertEqual(validate_cfg(cfg), [])
        conf = dnsmasq.render(cfg)
        self.assertIn("interface=eth0", conf)
        self.assertIn("dhcp-range=set:main-eth0,192.168.1.100,192.168.1.199,255.255.255.0,8h", conf)
        self.assertIn("dhcp-option=tag:main-eth0,option:router,192.168.1.1", conf)   # your router stays the gateway
        self.assertIn("dhcp-option=tag:main-eth0,option:dns-server,192.168.1.250", conf)
        self.assertIn("dhcp-host=dc:2c:6e:11:22:33,192.168.1.17,ShopRouter", conf)
        rules = nft.render(cfg)
        self.assertIn('iifname "eth0" udp sport 68 udp dport 67 counter accept', rules)
        self.assertIn('iifname "eth0" ip saddr 192.168.1.0/24 meta l4proto { tcp, udp } th dport 53', rules)

    def test_dns_only(self):
        self.fixed(serve_dns=True)
        conf = dnsmasq.render(build_cfg())
        self.assertIn("interface=eth0\nno-dhcp-interface=eth0", conf)
        self.assertNotIn("udp dport 67 counter accept comment \"DHCP server for the main", nft.render(build_cfg()))

    def test_nothing_served_on_a_dhcp_line(self):
        conf = dnsmasq.render(build_cfg())
        self.assertNotIn("interface=eth0", conf)

    def test_overlap_with_a_box_network_is_refused(self):
        self.fixed(serve_dhcp=True)
        Network.objects.create(name="Shop LAN", iface="br-shop", cidr="192.168.1.1/24", zone="lan", dhcp_enabled=False)
        self.assertTrue(any("overlaps Shop LAN" in p for p in validate_cfg(build_cfg())))


class AddressTests(Base):
    def test_status_and_recommendation(self):
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE)):
            st = A.status(self.w)
            self.assertEqual((st["address"], st["gateway"], st["server"]), ("192.168.1.23/24", "192.168.1.1", "192.168.1.1"))
            self.assertTrue(st["recommend"])
            self.assertEqual(A.recommendation()["ip"], "192.168.1.23")

    def test_suggestions_keep_current_or_free_ones(self):
        used = lambda iface, ips=None, ip=None: {"used": {"192.168.1.254": "aa:bb:cc:00:00:01"}}   # noqa: E731
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, neighbors=[], addr_in_use=used)):
            s = A.suggestions(self.w)
        self.assertEqual(s[0], {"address": "192.168.1.23/24", "why": "the address it has now", "free": True, "current": True})
        self.assertEqual([x["address"] for x in s[1:]], ["192.168.1.253/24", "192.168.1.252/24", "192.168.1.251/24"])

    def test_make_fixed_refuses_an_address_in_use_and_saves_dns(self):
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, addr_in_use={"in_use": True, "mac": "aa:aa"})):
            with self.assertRaises(ValueError) as e:
                A.make_fixed(self.w, "192.168.1.40", "192.168.1.1")
        self.assertIn("already used by another device (aa:aa)", str(e.exception))
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, addr_in_use={"in_use": False, "mac": ""})):
            plan = A.make_fixed(WanLink.objects.get(pk=self.w.pk), "192.168.1.250", "", "192.168.1.1, 1.1.1.1")
        self.assertEqual((plan["old"], plan["new"], plan["address"]), ("192.168.1.23", "192.168.1.250", "192.168.1.250/24"))
        w = WanLink.objects.get(pk=self.w.pk)
        self.assertEqual((w.proto, w.address, w.gateway), ("static", "192.168.1.250/24", "192.168.1.1"))
        self.assertEqual(NetworkSettings.get().dns_upstream, "192.168.1.1,1.1.1.1")

    def test_change_follows_the_browser_to_the_new_address(self):
        plan = {"wan": str(self.w.pk), "old": "192.168.1.23", "new": "192.168.1.250"}
        res = A.begin_change(plan, "192.168.1.23")
        self.assertFalse(res["same_page"])
        self.assertTrue(res["keep_url"].startswith("http://192.168.1.250/keep/"))
        self.assertEqual(A.pending(res["token"])["new"], "192.168.1.250")
        res2 = A.begin_change(plan, "10.10.0.1:8443")          # came in through the office LAN: stays put
        self.assertTrue(res2["same_page"])
        self.assertTrue(res2["keep_url"].startswith("http://10.10.0.1:8443/keep/"))

    def test_keep_points_the_mikrotiks_at_the_new_address(self):
        from apps.core.models import Module
        from apps.core.modules import invalidate
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import routeros
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        mt = MikroTik.objects.create(name="Shop", host="192.168.1.17", password="pw", mode="hotspot",
                                     box_address="192.168.1.23", setup={"radius": "192.168.1.23"})
        res = A.begin_change({"wan": str(self.w.pk), "old": "192.168.1.23", "new": "192.168.1.250"}, "192.168.1.23")
        with mock.patch.object(routeros, "box_address", return_value="192.168.1.250"), \
                mock.patch.object(routeros, "connect") as connect, \
                mock.patch("threading.Thread", lambda target, args, daemon: mock.Mock(start=lambda: target(*args))):
            A.keep(res["token"])
        connect.assert_called_once()
        self.assertEqual(connect.call_args[0][0], mt)
        self.assertIsNone(A.pending(res["token"]))
        with self.assertRaises(ValueError):
            A.keep(res["token"])

    def test_keep_page_needs_no_login_but_the_one_time_link(self):
        res = A.begin_change({"wan": str(self.w.pk), "old": "192.168.1.23", "new": "192.168.1.250"}, "192.168.1.23")
        self.assertEqual(self.client.get("/keep/not-a-token/").status_code, 404)
        r = self.client.get(f"/keep/{res['token']}/", HTTP_HOST="192.168.1.250")
        self.assertContains(r, "Keep this address")
        with mock.patch("threading.Thread"):
            r = self.client.post(f"/keep/{res['token']}/", HTTP_HOST="192.168.1.250")
        self.assertContains(r, "Kept")


class DhcpServerTests(Base):
    def test_take_over_keeps_known_devices_on_their_address(self):
        from apps.devices.models import Device
        from apps.mikrotik.models import MikroTik
        MikroTik.objects.create(name="Shop", host="192.168.1.17", password="pw", identity="ShopRouter",
                                setup={"fp": {"macs": ["dc:2c:6e:11:22:33"]}})
        Device.objects.create(name="Office printer", ip="192.168.1.40", mac="3C:2A:F4:10:20:30", kind="printer")
        w = self.fixed()
        with mock.patch("agent.client.call", agent_fake(neighbors=[{"ip": "192.168.1.17", "mac": "dc:2c:6e:11:22:33"}])):
            w, made = A.serve_dhcp(w, reserve=True)
        self.assertEqual(sorted(d["ip"] for d in made), ["192.168.1.17", "192.168.1.40"])
        self.assertEqual(StaticLease.objects.get(wan=w, ip="192.168.1.17").mac, "dc:2c:6e:11:22:33")
        self.assertEqual(StaticLease.objects.get(wan=w, ip="192.168.1.40").mac, "3c:2a:f4:10:20:30")

    def test_other_servers_are_found_and_the_box_is_told_apart(self):
        w = self.fixed()
        offers = {"servers": [{"server": "192.168.1.1", "from": "192.168.1.1", "mac": "aa", "offered": "192.168.1.77",
                               "router": "192.168.1.1", "dns": []},
                              {"server": "192.168.1.250", "from": "192.168.1.250", "mac": "bb", "offered": "x",
                               "router": "", "dns": []}]}
        with mock.patch("agent.client.call", agent_fake(dhcp_servers=offers, lease_info={})):
            res = A.other_dhcp(w)
        self.assertEqual([s["box"] for s in res["servers"]], [False, True])

    def test_rogue_watch_alerts(self):
        from apps.monitoring.models import Alert
        offers = {"servers": [{"server": "10.20.0.66", "from": "10.20.0.66", "mac": "ee:ee", "offered": "10.20.0.80",
                               "router": "10.20.0.66", "dns": []}]}
        with mock.patch("agent.client.call", agent_fake(dhcp_servers=offers)):
            seen = A.watch_rogues()
        self.assertIn("Hotspot", seen)
        self.assertTrue(Alert.objects.filter(title__contains="Another DHCP server on Hotspot").exists())

    def test_dns_off_refused_while_dhcp_hands_out_the_box(self):
        w = self.fixed(serve_dhcp=True)
        with self.assertRaises(ValueError):
            A.serve_dns(w, False)


class ProbeTests(TestCase):
    """The raw packets: built and read back without touching the network."""
    def test_discover_frame(self):
        f = l2probe.discover(bytes.fromhex("020000000001"), 0x11223344)
        self.assertEqual(f[:6], b"\xff" * 6)
        self.assertEqual(f[12:14], b"\x08\x00")
        self.assertEqual(struct.unpack("!HH", f[34:38]), (68, 67))
        self.assertEqual(l2probe._csum(f[14:34]), 0)                 # a valid IP header checksum

    def test_offer_is_read(self):
        xid = 0x11223344
        opts = (bytes([53, 1, 2, 54, 4]) + socket.inet_aton("192.168.1.1") + bytes([1, 4]) + socket.inet_aton("255.255.255.0")
                + bytes([3, 4]) + socket.inet_aton("192.168.1.1") + bytes([6, 8]) + socket.inet_aton("1.1.1.1")
                + socket.inet_aton("8.8.8.8") + bytes([51, 4]) + struct.pack("!I", 3600) + b"\xff")
        bootp = struct.pack("!BBBBIHH4s4s4s4s16s64s128s", 2, 1, 6, 0, xid, 0, 0x8000, b"\0" * 4,
                            socket.inet_aton("192.168.1.137"), b"\0" * 4, b"\0" * 4, b"\0" * 16, b"\0" * 64, b"\0" * 128)
        payload = bootp + b"\x63\x82\x53\x63" + opts
        udp = struct.pack("!HHHH", 67, 68, 8 + len(payload), 0) + payload
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0, 64, 17, 0, socket.inet_aton("192.168.1.1"),
                         b"\xff" * 4)
        frame = b"\xff" * 6 + bytes.fromhex("aabbccddeeff") + b"\x08\x00" + ip + udp
        o = l2probe.parse_offer(frame, xid)
        self.assertEqual((o["server"], o["offered"], o["router"], o["dns"], o["lease"], o["mac"]),
                         ("192.168.1.1", "192.168.1.137", "192.168.1.1", ["1.1.1.1", "8.8.8.8"], 3600, "aa:bb:cc:dd:ee:ff"))
        self.assertIsNone(l2probe.parse_offer(frame, xid + 1))

    def test_arp(self):
        me = bytes.fromhex("020000000001")
        req = l2probe.arp_request(me, "192.168.1.9")
        self.assertEqual(req[28:32], b"\0\0\0\0")                       # asked from 0.0.0.0: nobody learns anything
        reply = b"\x02\0\0\0\0\x01" + bytes.fromhex("aabbccddeeff") + b"\x08\x06" + struct.pack(
            "!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 2, bytes.fromhex("aabbccddeeff"), socket.inet_aton("192.168.1.9"),
            me, b"\0\0\0\0")
        self.assertEqual(l2probe.arp_reply_from(reply, "192.168.1.9"), "aa:bb:cc:dd:ee:ff")
        self.assertIsNone(l2probe.arp_reply_from(reply, "192.168.1.10"))

    def test_agent_lease_info(self):
        from agent.core import Agent, RecordingRunner
        r = RecordingRunner()
        r.files["/sys/class/net/eth0/ifindex"] = "2\n"
        r.files["/run/systemd/netif/leases/2"] = "ADDRESS=192.168.1.23\nNETMASK=255.255.255.0\nROUTER=192.168.1.1\nDNS=192.168.1.1\nSERVER_ADDRESS=192.168.1.1\nLIFETIME=86400\n"
        res = Agent(runner=r, state_file="/dev/null").handle({"cmd": "lease_info", "args": {"iface": "eth0"}})
        self.assertEqual((res["result"]["address"], res["result"]["router"], res["result"]["server_address"]),
                         ("192.168.1.23", "192.168.1.1", "192.168.1.1"))


class SurfaceTests(Base):
    def setUp(self):
        super().setUp()
        self.u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(self.u)

    def test_page_and_fixed_address_flow(self):
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, neighbors=[], addr_in_use={"used": {}})):
            r = self.client.get("/network/address/")
            self.assertContains(r, "Give the box a fixed address")
            self.assertContains(r, "192.168.1.23/24")
            r = self.client.post("/network/address/", {"wan": self.w.pk, "action": "fixed", "address": "192.168.1.250/24",
                                                       "gateway": "192.168.1.1", "dns": ""}, HTTP_HOST="192.168.1.23")
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertFalse(d["same_page"])
        self.assertTrue(d["keep_url"].startswith("http://192.168.1.250/keep/"))

    def test_serve_actions(self):
        self.fixed()
        with mock.patch("agent.client.call", agent_fake(neighbors=[], lease_info={})):
            self.client.post("/network/address/", {"wan": self.w.pk, "action": "serve_dhcp", "start": "", "end": "",
                                                   "lease": "6h", "dns": "router"})
        w = WanLink.objects.get(pk=self.w.pk)
        self.assertTrue(w.serve_dhcp)
        self.assertEqual((w.dhcp_lease, w.dns_handed()), ("6h", ["192.168.1.1"]))
        self.client.post("/network/address/", {"wan": self.w.pk, "action": "dns_on"})
        self.assertTrue(WanLink.objects.get(pk=self.w.pk).serve_dns)

    def test_dashboard_recommends_a_fixed_address(self):
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE)):
            r = self.client.get("/")
        self.assertContains(r, "Give the box a fixed address")

    def test_wizard_with_a_fixed_address_follows_the_box(self):
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, neighbors=[])), \
                mock.patch("apps.network.services.detect_interfaces", return_value=[]):
            r = self.client.post("/setup/", {"business": "Shop", "wan": ["eth0"], "hotspot": ["eth1"],
                                             "hotspot_cidr": "10.20.0.1/22", "lan_cidr": "10.10.0.1/24",
                                             "addressing": "fixed", "fixed_iface": "eth0",
                                             "fixed_address": "192.168.1.250/24", "fixed_gateway": "192.168.1.1",
                                             "fixed_dns": "1.1.1.1", "serve_dns": "on"}, HTTP_HOST="192.168.1.23")
        self.assertContains(r, "moves to its fixed address")
        w = WanLink.objects.get(iface="eth0")
        self.assertEqual((w.proto, w.address, w.serve_dns), ("static", "192.168.1.250/24", True))

    def test_console_commands(self):
        out = StringIO()
        with mock.patch("agent.client.call", agent_fake(lease_info=LEASE, neighbors=[], addr_in_use={"in_use": False})), \
                mock.patch("sys.stdout", out):
            call_command("ehs", "ip", "show")
            call_command("ehs", "ip", "fixed", "fibre", "192.168.1.250", "--gateway", "192.168.1.1", "--no-apply")
            call_command("ehs", "serve", "dhcp", "on", "fibre", "--range", "192.168.1.120-192.168.1.180", "--dns", "router")
            call_command("ehs", "serve", "dns", "on", "fibre")
        text = out.getvalue()
        self.assertIn("Recommended", text)
        w = WanLink.objects.get(pk=self.w.pk)
        self.assertEqual((w.address, w.dhcp_start, w.dhcp_end, w.serve_dns), ("192.168.1.250/24", "192.168.1.120",
                                                                              "192.168.1.180", True))
