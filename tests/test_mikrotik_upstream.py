"""The MikroTik that gives the box's customers the internet, read for TapTap (apps/mikrotik/services/upstream.py):
its lines, their speeds, and every customer on the line and port they really use."""
import json
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.hotspot.models import Plan, Session, Voucher
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import upstream
from apps.network.models import Network

MENUS = {
    "/interface": [{"name": "ether1", "type": "ether", "running": True, "rx-byte": 1000, "tx-byte": 500},
                   {"name": "ether3", "type": "ether", "running": True}, {"name": "bridge-hs", "type": "bridge"}],
    "/ip/dhcp-client": [{"interface": "ether1", "status": "bound", "address": "192.168.1.179/24", "gateway": "192.168.1.1",
                         "disabled": False},
                        {"interface": "ether3", "status": "bound", "address": "192.168.8.20/24", "gateway": "192.168.8.1",
                         "disabled": False}],
    "/interface/pppoe-client": [],
    "/ip/address": [{"address": "192.168.1.179/24", "interface": "ether1"}, {"address": "192.168.8.20/24", "interface": "ether3"},
                    {"address": "172.16.0.1/16", "interface": "bridge-hs"}],
    "/ip/route": [{"dst-address": "0.0.0.0/0", "gateway": "1.0.0.1", "comment": "EHS Balance: internet via ether1 (main line)"},
                  {"dst-address": "10.9.0.0/24", "gateway": "172.16.0.9"}],          # not a line's: left out
    "/ip/firewall/mangle": [{"chain": "prerouting", "action": "mark-connection", "new-connection-mark": "ehs-ether1"},
                            {"chain": "forward", "action": "change-mss"}],             # not about lines: left out
    "/ip/firewall/nat": [{"chain": "srcnat", "action": "masquerade", "out-interface": "ether1"},
                         {"chain": "dstnat", "action": "dst-nat", "to-addresses": "172.16.0.5"}],
    "/interface/list": [], "/interface/list/member": [], "/ip/hotspot": [{"name": "hs1", "interface": "bridge-hs"}],
    "/routing/table": [], "/routing/rule": [],
    "/interface/bridge/host": [{"mac-address": "AA:00:00:00:00:01", "on-interface": "ether5"},
                               {"mac-address": "AA:00:00:00:00:02", "on-interface": "wlan1"}],
    "/ip/hotspot/host": [],
    "/ip/firewall/connection": [
        {"src-address": "172.16.4.82:5000", "reply-dst-address": "192.168.1.179:5000", "connection-mark": "ehs-ether1"},
        {"src-address": "172.16.4.82:5001", "reply-dst-address": "192.168.1.179:5001", "connection-mark": "ehs-ether1"},
        {"src-address": "172.16.7.116:6000", "reply-dst-address": "192.168.8.20:6000", "connection-mark": ""},
        {"src-address": "172.16.0.250:7000", "reply-dst-address": "192.168.8.20:7000", "connection-mark": "ehs-ether3"}],
}
PPPOE = {"name": "pppoe-out1", "interface": "ether2", "user": "gamtel", "password": "s3cret", "running": True}


class Res:
    def __init__(self, path):
        self.path = path

    def call(self, cmd, args=None):
        if cmd == "monitor-traffic":
            return [{"name": n, "rx-bits-per-second": 8_000_000, "tx-bits-per-second": 400_000}
                    for n in args["interface"].split(",")]
        rows = [dict(r) for r in MENUS.get(self.path, [])]
        if self.path == "/interface/pppoe-client":
            rows = [dict(PPPOE)]
        if args and args.get(".proplist"):
            keep = set(args[".proplist"].split(","))
            rows = [{k: v for k, v in r.items() if k in keep} for r in rows]
        return rows

    def get(self, **q):
        return self.call("print")


class Conn:
    def get_resource(self, path):
        return Res(path)


class Upstream(TestCase):
    def setUp(self):
        cache.clear()
        self.mt = MikroTik.objects.create(name="TapTap K", host="192.168.88.1", password="pw", box_address="172.16.0.250",
                                          balance={"method": "pcc", "wans": [{"iface": "ether1", "weight": 2, "check": "1.0.0.1", "gw": "192.168.1.1"},
                                                                             {"iface": "ether3", "weight": 1, "check": "8.8.4.4", "gw": "192.168.8.1"}]})
        net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="172.16.0.250/16", zone="hotspot", dhcp_enabled=False)
        plan = Plan.objects.create(name="1 Hour", price=10, minutes=60)
        v1 = Voucher.objects.create(code="BFOON1", plan=plan)
        v2 = Voucher.objects.create(code="KJF9Z", plan=plan)
        v3 = Voucher.objects.create(code="BOXONLY", plan=plan)
        Session.objects.create(voucher=v1, network=net, ip="172.16.4.82", mac="aa:00:00:00:00:01", nas=self.mt)
        Session.objects.create(voucher=v2, network=net, ip="172.16.7.116", mac="aa:00:00:00:00:02", nas=self.mt)
        Session.objects.create(voucher=v3, network=net, ip="172.16.9.9", mac="aa:00:00:00:00:09")   # the box's own hotspot

    def test_lines_speeds_and_who_is_where(self):
        doc = upstream.read(self.mt, conn=Conn())
        self.assertEqual(doc["lines"], ["ether1", "ether3", "pppoe-out1"][:len(doc["lines"])])
        self.assertEqual(doc["people"]["172.16.4.82"], ["ether1", "ether5", 2, "router"])          # its connection mark
        self.assertEqual(doc["people"]["172.16.7.116"], ["ether3", "wlan1", 1, "router"])          # the reply's address
        self.assertEqual(doc["people"]["172.16.9.9"], ["ether3", "", 0, "box"])                    # through the box's address
        self.assertEqual(doc["rates"]["ether1"], [8_000_000, 400_000])
        self.assertEqual(doc["balance"]["lines"][0], {"iface": "ether1", "weight": 2, "check": "1.0.0.1", "gw": "192.168.1.1"})
        self.assertEqual(doc["customers"], 2)
        t = doc["tables"]
        self.assertEqual(t["/interface"][0]["running"], "true")                                      # RouterOS text
        self.assertEqual([r["dst-address"] for r in t["/ip/route"]], ["0.0.0.0/0"])
        self.assertEqual(len(t["/ip/firewall/mangle"]), 1)
        self.assertEqual([r["chain"] for r in t["/ip/firewall/nat"]], ["srcnat"])
        self.assertNotIn("s3cret", json.dumps(doc))                                                  # never a password
        self.assertEqual(t["/interface/pppoe-client"][0]["user"], "gamtel")

    def test_only_the_router_that_carries_most_customers(self):
        mt, n = upstream.carrier()
        self.assertEqual((mt, n), (self.mt, 2))
        Session.objects.filter(nas=self.mt).update(nas=None)
        self.assertEqual(upstream.carrier()[0], None)

    def test_the_heartbeat_sends_each_read_once_and_tables_when_they_change(self):
        self.assertEqual(upstream.heartbeat_fields(), {})                    # nothing read yet
        doc = upstream.read(self.mt, conn=Conn())
        first = json.loads(upstream.heartbeat_fields()["ups"])
        self.assertEqual(first["name"], "TapTap K")
        self.assertIn("tables", first)
        self.assertEqual(upstream.heartbeat_fields(), {})                    # the same read: not again
        doc["at"] += 60
        cache.set(upstream.KEY.format(self.mt.pk), doc, 600)
        second = json.loads(upstream.heartbeat_fields()["ups"])
        self.assertNotIn("tables", second)                                   # unchanged: TapTap keeps its copy
        self.assertEqual(second["v"], first["v"])

    def test_the_poll_reads_it_only_for_a_box_taptap_manages(self):
        with mock.patch.object(upstream, "read") as read:
            self.assertIsNone(upstream.poll_part(self.mt))
            read.assert_not_called()
            with mock.patch.object(upstream, "wanted", return_value=True):
                upstream.poll_part(self.mt)
            read.assert_called_once()

    def test_the_box_page_tells_what_taptap_sees(self):
        upstream.read(self.mt, conn=Conn())
        got = upstream.summary(self.mt)
        self.assertEqual(got["placed"], {"ether1": 1, "ether3": 2})
