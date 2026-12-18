"""MikroTik Shield (firewall / DDoS / IDS-IPS on the router), Traffic Flow collector, network monitor."""
import socket
import struct
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import FlowStat, MikroTik
from apps.mikrotik.services import netflow, netmon, protect, routeros
from apps.security.models import BlockedHost, SecurityEvent

from .test_mikrotik import FakeConn, FakeResource, _ctx


class Conn(FakeConn):
    def get_resource(self, path):
        return Res(self.db, path)


class Res(FakeResource):
    def _check(self, cmd):
        if self.path in self.db.get("missing", ()):
            raise Exception(f'(\'Error "no such command prefix" executing command b\\\'{self.path}/{cmd}\\\'\', b\'no such command prefix\')')

    def get(self, **kw):
        self._check("print")
        return super().get(**kw)

    def add(self, **kw):
        self._check("add")
        for k, bad in self.db.get("reject", {}).items():
            if k in kw and (bad is None or bad(kw[k])):
                raise Exception(f'(\'Error "unknown parameter {k}" executing command\', b\'unknown parameter {k}\')')
        return super().add(**kw)

    def call(self, cmd, args=None):
        self._check(cmd)
        self.db.setdefault("calls", []).append((self.path, cmd, args))
        if cmd == "set":
            rows = self.db.setdefault(self.path, [{"id": "*1"}])
            rows[0].update(args or {})
        return self.db.get(f"reply:{self.path}:{cmd}", [])


def router_db():
    return {
        "/ip/route": [{"id": "*r1", "dst-address": "0.0.0.0/0", "gateway": "192.168.1.1", "immediate-gw": "192.168.1.1%ether1",
                       "active": "true", "static": "true", "distance": "1"},
                      {"id": "*r2", "dst-address": "10.5.50.0/24", "gateway": "bridge-hs", "active": "true",
                       "dynamic": "true", "connect": "true"}],
        "/ip/firewall/filter": [{"id": "*u1", "chain": "input", "action": "accept", "comment": "my own rule"},
                                {"id": "*u2", "chain": "forward", "action": "fasttrack-connection", "comment": "fasttrack"}],
        "/ip/firewall/raw": [],
        "/ip/firewall/address-list": [{"id": "*a1", "list": "ehs-scanners", "address": "45.9.20.7"},
                                      {"id": "*a2", "list": "my-list", "address": "1.1.1.1"}],
        "/ip/address": [{"id": "*i1", "address": "192.168.1.20/24", "interface": "ether1"},
                        {"id": "*i2", "address": "10.5.50.1/24", "interface": "bridge-hs"}],
        "/ip/traffic-flow": [{"id": "*1", "enabled": "false", "interfaces": "all", "cache-entries": "4k"}],
        "/ip/traffic-flow/target": [],
        "/interface": [{"name": "ether1", "type": "ether", "running": "true", "rx-byte": "1000", "tx-byte": "500"},
                       {"name": "bridge-hs", "type": "bridge", "running": "true"}],
        "reply:/interface:monitor-traffic": [{"name": "ether1", "rx-bits-per-second": "8000000", "tx-bits-per-second": "1000000"}],
        "/ip/arp": [{"address": "10.5.50.20", "mac-address": "AA:BB:CC:DD:EE:01", "interface": "bridge-hs"}],
        "/ip/dhcp-server/lease": [{"address": "10.5.50.20", "host-name": "Galaxy-A14", "status": "bound", "dynamic": "true"}],
        "/ip/neighbor": [{"identity": "Switch", "address": "192.168.1.2", "interface": "ether1", "platform": "MikroTik"}],
    }


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.1.20", password="pw", box_address="192.168.1.5",
                                          version="7.16.1")
        self.db = router_db()
        p = lambda mt, timeout=8: _ctx(Conn(self.db))                      # noqa: E731
        self.patches = [mock.patch.object(m, "api", p) for m in (protect, netmon, routeros)]
        for x in self.patches:
            x.start()
            self.addCleanup(x.stop)


class ShieldTests(Base):
    def test_pack_goes_on_top_never_locks_out_the_box_and_comes_off_exactly(self):
        n, skipped = protect.apply(self.mt)
        self.assertEqual(skipped, [])
        self.mt.refresh_from_db()
        self.assertTrue(self.mt.shield_on)
        self.assertEqual(self.mt.wan_interface, "ether1")                  # found from the default route
        filt = self.db["/ip/firewall/filter"]
        ours = [r for r in filt if r.get("comment", "").startswith("EHS Shield")]
        self.assertEqual(ours[0]["src-address"], "192.168.1.5")           # the box first
        self.assertTrue(all(r.get("place-before") in ("*u1", "*u2", None) for r in ours))
        self.assertTrue(any(r.get("place-before") == "*u1" for r in ours if r["chain"] == "input"))
        self.assertTrue(any(r.get("psd") for r in ours))
        self.assertTrue(any("8291" in r.get("dst-port", "") and r.get("in-interface") == "ether1" for r in ours))
        raw = self.db["/ip/firewall/raw"]
        self.assertEqual((raw[0]["src-address"], raw[0]["action"]), ("192.168.1.5", "accept"))   # the box: never dropped
        self.assertEqual(raw[1]["src-address-list"], "ehs-blocked")
        guess = next(x for x in self.db["/ip/firewall/filter"] if "1st try" in (x.get("comment") or ""))
        self.assertEqual(guess["src-address"], "!192.168.1.5")                                 # never counted
        protect.apply(self.mt)                                             # again: replaced, not doubled
        self.assertEqual(len([r for r in self.db["/ip/firewall/filter"] if r.get("comment", "").startswith("EHS")]),
                         len(ours))
        self.assertEqual(n, len(ours) + len(raw))
        protect.remove(self.mt)
        self.assertEqual([r["id"] for r in self.db["/ip/firewall/filter"]], ["*u1", "*u2"])
        self.assertEqual(self.db["/ip/firewall/raw"], [])
        self.assertEqual([r["list"] for r in self.db["/ip/firewall/address-list"]], ["my-list"])

    def test_routeros_without_psd_or_old_limit_syntax_gets_working_variants(self):
        # exactly the router in the field: "unknown parameter psd"; and one that wants limit=N/1s
        self.db["reject"] = {"psd": None, "limit": lambda v: "/" not in v, "connection-limit": None}
        n, skipped = protect.apply(self.mt)
        ours = [r for r in self.db["/ip/firewall/filter"] if r.get("comment", "").startswith("EHS Shield")]
        trap = [r for r in ours if "trap ports" in r["comment"]]
        self.assertEqual(len(trap), 1)
        self.assertIn("3389", trap[0]["dst-port"])
        self.assertNotIn("psd", trap[0])
        self.assertTrue(all("/1s" in r["limit"] for r in ours if "limit" in r))
        self.assertEqual(skipped, ["max 300 connections per device"])   # no variant: skipped, reported
        self.mt.refresh_from_db()
        self.assertTrue(self.mt.shield_on)
        self.assertEqual(self.mt.setup["shield_skipped"], skipped)

    def test_a_real_router_error_still_stops_the_apply(self):
        self.db["reject"] = {}
        with mock.patch.object(Res, "add", side_effect=Exception("not enough permissions (9)")):
            with self.assertRaises(Exception):
                protect.apply(self.mt)

    def test_options_shape_the_pack(self):
        o = {**protect.DEFAULTS, "scan": False, "brute": False, "conn_limit": 0, "threats": True}
        rules = protect.build(o, "ether1", "192.168.1.5")
        comments = " ".join(a["comment"] for _, a in rules)
        self.assertNotIn("port scan", comments)
        self.assertNotIn("password guessing", comments)
        self.assertNotIn("connections per device", comments)
        self.assertIn("known attacker networks", comments)

    def test_blocklist_sync_sends_only_differences_and_never_the_router_itself(self):
        al = self.db["/ip/firewall/address-list"]
        al.append({"id": "*a3", "list": "ehs-blocked", "address": "203.0.113.9"})
        a, r = protect.sync_lists(self.mt, {"ehs-blocked": {"198.51.100.4", "192.168.1.20"}})
        self.assertEqual((a, r), (1, 1))
        lst = sorted(x["address"] for x in self.db["/ip/firewall/address-list"] if x["list"] == "ehs-blocked")
        self.assertEqual(lst, ["198.51.100.4"])

    def test_attackers_the_router_caught_become_shield_events_once(self):
        self.db["/ip/firewall/filter"].append({"id": "*s1", "chain": "input", "comment": "EHS Shield: SYN flood: over limit → drop",
                                               "packets": "5120", "bytes": "300000"})
        self.assertEqual(protect.harvest(self.mt), 1)
        self.assertEqual(protect.harvest(self.mt), 0)
        ev = SecurityEvent.objects.get(source="mikrotik")
        self.assertEqual(ev.src_ip, "45.9.20.7")
        self.assertIn("Port scan against Shop", ev.signature)
        self.assertEqual(protect.summary(self.mt)[0]["packets"], 5120)

    def test_a_block_on_the_box_reaches_every_protected_router(self):
        self.mt.shield_on = True
        self.mt.save()
        with mock.patch("apps.mikrotik.tasks.push_blocks.apply_async") as push:
            BlockedHost.objects.create(ip="198.51.100.4", kind="ip", reason="test", until=timezone.now())
            BlockedHost.objects.create(ip="198.51.100.5", kind="ip", reason="test", until=timezone.now())
        self.assertEqual(push.call_count, 1)                               # debounced
        from apps.mikrotik.tasks import push_blocks
        push_blocks()
        self.assertIn("198.51.100.5", [x["address"] for x in self.db["/ip/firewall/address-list"]])

    def test_pages(self):
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        r = self.client.post(f"/mikrotik/{self.mt.pk}/protect/", {"action": "apply", "services": "on", "syn": "on",
                                                                   "syn_rate": "500", "scan": "on", "conn_limit": "200"})
        self.assertEqual(r.status_code, 302)
        self.mt.refresh_from_db()
        self.assertEqual((self.mt.shield["syn_rate"], self.mt.shield["brute"]), (500, False))
        self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/protect/"), "Update protection")
        self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/network/"), "Galaxy-A14")
        self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/network/"), "0.0.0.0/0")
        live = self.client.get(f"/mikrotik/{self.mt.pk}/network/?live=1").json()
        self.assertEqual(live["interfaces"][0]["rx_bps"], 8000000)
        self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/traffic/"), "Turn on Traffic Flow")


class NetworkTests(Base):
    def test_routes_the_box_adds_and_only_those_it_removes(self):
        netmon.add_route(self.mt, "10.20.0.0/16", "192.168.1.2", 2, "branch")
        mine = [r for r in netmon.routes(Conn(self.db)) if r["ours"]]
        self.assertEqual((mine[0]["dst"], mine[0]["distance"]), ("10.20.0.0/16", "2"))
        with self.assertRaises(routeros.RouterError):
            netmon.remove_route(self.mt, "*r1")
        self.assertTrue(netmon.remove_route(self.mt, mine[0]["id"]))
        with self.assertRaises(routeros.RouterError):
            netmon.add_route(self.mt, "not a net", "x")
        with self.assertRaises(routeros.RouterError):
            netmon.ping(self.mt, "8.8.8.8; /system reset")

    def test_ping_summary(self):
        self.db["reply:/:ping"] = [{"seq": "0", "host": "8.8.8.8", "time": "21ms", "sent": "1", "received": "1"},
                                   {"seq": "1", "host": "8.8.8.8", "time": "23ms400us", "sent": "2", "received": "2",
                                    "packet-loss": "0"}]
        p = netmon.ping(self.mt, "8.8.8.8", 2)
        self.assertEqual((p["received"], p["min"], p["max"]), (2, 21, 23.4))


# ------------------------------------------------------------------ Traffic Flow
def v5(flows):
    hdr = struct.pack("!HHIIIIBBH", 5, len(flows), 0, 0, 0, 0, 0, 0, 0)
    body = b""
    for f in flows:
        body += struct.pack("!4s4s4sHHIIIIHHBBBBHHBBH", socket.inet_aton(f["src"]), socket.inet_aton(f["dst"]),
                            b"\0" * 4, 0, 0, f.get("pkts", 1), f["bytes"], 0, 0, f["sport"], f["dport"], 0,
                            f.get("flags", 0), f["proto"], 0, 0, 0, 0, 0, 0)
    return hdr + body


FIELDS = [(8, 4), (12, 4), (7, 2), (11, 2), (4, 1), (6, 1), (1, 4), (2, 4), (226, 4)]


def rec(f):
    return (socket.inet_aton(f["src"]) + socket.inet_aton(f["dst"]) + struct.pack("!HHBBII", f["sport"], f["dport"],
            f["proto"], f.get("flags", 0), f["bytes"], f.get("pkts", 1)) + socket.inet_aton(f.get("nat_dst", "0.0.0.0")))


def v9(flows, template=True):
    sets = b""
    if template:
        t = struct.pack("!HH", 256, len(FIELDS)) + b"".join(struct.pack("!HH", a, b) for a, b in FIELDS)
        sets += struct.pack("!HH", 0, 4 + len(t)) + t
    data = b"".join(rec(f) for f in flows)
    sets += struct.pack("!HH", 256, 4 + len(data)) + data
    return struct.pack("!HHIIII", 9, 2, 0, 0, 1, 7) + sets


def ipfix(flows):
    t = struct.pack("!HH", 256, len(FIELDS)) + b"".join(struct.pack("!HH", a, b) for a, b in FIELDS)
    data = b"".join(rec(f) for f in flows)
    sets = struct.pack("!HH", 2, 4 + len(t)) + t + struct.pack("!HH", 256, 4 + len(data)) + data
    return struct.pack("!HHIII", 10, 16 + len(sets), 0, 1, 3) + sets


class FlowTests(Base):
    def setUp(self):
        super().setUp()
        self.mt.flows_on = True
        self.mt.setup = {"lan_nets": ["10.5.50.0/24"], "flow_from": ["192.168.1.20"]}
        self.mt.save()
        self.c = netflow.Collector()

    def test_decoders(self):
        f = {"src": "10.5.50.20", "dst": "142.250.1.1", "sport": 50000, "dport": 443, "proto": 6, "bytes": 1500}
        self.assertEqual(netflow.decode(v5([f]), "x", netflow.Templates())[0]["dport"], 443)
        t = netflow.Templates()
        self.assertEqual(netflow.decode(v9([f], template=False), "x", t), [])      # data before template: skipped
        got = netflow.decode(v9([f]), "x", t)[0]
        self.assertEqual((got["src"], got["bytes"]), ("10.5.50.20", 1500))
        self.assertEqual(netflow.decode(v9([f], template=False), "x", t)[0]["dst"], "142.250.1.1")
        self.assertEqual(netflow.decode(ipfix([f]), "y", netflow.Templates())[0]["proto"], 6)

    def test_minute_numbers_count_each_direction_once_through_nat(self):
        up = {"src": "10.5.50.20", "dst": "142.250.1.1", "sport": 50000, "dport": 443, "proto": 6, "bytes": 2000}
        down = {"src": "142.250.1.1", "dst": "192.168.1.20", "nat_dst": "10.5.50.20", "sport": 443, "dport": 50000,
                "proto": 6, "bytes": 90000}
        self.assertEqual(self.c.feed(v9([up, down]), "192.168.1.20"), 2)
        self.assertEqual(self.c.feed(v9([up]), "203.0.113.50"), 0)                    # not one of our routers
        self.c.flush()
        tot = FlowStat.objects.get(kind="total")
        self.assertEqual((tot.bytes, tot.flows), (92000, 2))
        self.assertEqual(FlowStat.objects.get(kind="client").key, "10.5.50.20")
        self.assertEqual(FlowStat.objects.get(kind="app").key, "Web (secure)")
        self.mt.refresh_from_db()
        self.assertIsNotNone(self.mt.last_flow)
        rep = netflow.report(self.mt, 1)
        self.assertEqual(rep["clients"][0]["b"], 92000)
        self.assertEqual(len(rep["timeline"]), 1)

    def test_attacks_in_the_traffic_raise_shield_events(self):
        scan = [{"src": "45.9.20.7", "dst": "192.168.1.20", "sport": 40000, "dport": p, "proto": 6, "bytes": 44, "flags": 2}
                for p in range(1, 80)]
        flood = [{"src": f"198.51.{i // 250}.{i % 250 + 1}", "dst": "10.5.50.20", "sport": 1000 + i, "dport": 80,
                  "proto": 6, "bytes": 60, "flags": 2} for i in range(3100)]
        spam = [{"src": "10.5.50.33", "dst": f"203.0.113.{i}", "sport": 30000 + i, "dport": 25, "proto": 6, "bytes": 900}
                for i in range(40)]
        for chunk in (scan, spam, *[flood[i:i + 25] for i in range(0, len(flood), 25)]):
            self.c.feed(v9(chunk), "192.168.1.20")
        self.c.flush()
        cats = set(SecurityEvent.objects.filter(source="mikrotik").values_list("category", flat=True))
        self.assertTrue({"Port scan", "DDoS", "Infected device"} <= cats, cats)
        self.assertTrue(SecurityEvent.objects.filter(signature__contains="Distributed SYN flood").exists())
        self.assertTrue(SecurityEvent.objects.filter(signature__contains="spam bot", src_ip="10.5.50.33").exists())

    def test_servers_answering_customers_are_not_port_scanners(self):
        """TapTap K, 18 Dec 2026: Google, Apple, Quad9 and TapTap's own server were blocked as "port scanners" —
        their replies to hundreds of customers' ports were counted as probes."""
        replies = [{"src": "185.167.96.175", "dst": f"10.5.50.{i % 200 + 2}", "sport": 443, "dport": 40000 + i,
                    "proto": 6, "bytes": 9000, "flags": 0x1a} for i in range(150)]
        quic = [{"src": "172.217.112.4", "dst": f"10.5.50.{i % 200 + 2}", "sport": 443, "dport": 50000 + i,
                 "proto": 17, "bytes": 1200} for i in range(150)]
        for chunk in (replies[:75], replies[75:], quic[:75], quic[75:]):
            self.c.feed(v9(chunk), "192.168.1.20")
        self.c.flush()
        self.assertFalse(SecurityEvent.objects.filter(category="Port scan").exists())

    def test_switching_traffic_flow_on_and_back(self):
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db))):
            self.mt.flows_on = False
            self.mt.save()
            netflow.enable(self.mt)
            self.mt.refresh_from_db()
            tgt = self.db["/ip/traffic-flow/target"][0]
            self.assertEqual((tgt["dst-address"], tgt["port"], tgt["version"]), ("192.168.1.5", "2055", "ipfix"))
            self.assertEqual(self.db["/ip/traffic-flow"][0]["enabled"], "yes")
            self.assertIn("10.5.50.0/24", self.mt.setup["lan_nets"])
            self.assertTrue(self.mt.flows_on)
            from apps.core.services.config_builder import build_cfg
            from engine import nft
            self.assertIn("udp dport 2055 counter accept", nft.render(build_cfg()))
            netflow.disable(self.mt)
        self.assertEqual(self.db["/ip/traffic-flow/target"], [])
        self.assertEqual(self.db["/ip/traffic-flow"][0]["enabled"], "no")

    def test_traffic_flow_target_without_comment(self):
        # the router in the field: 'unknown parameter comment' on /ip/traffic-flow/target add
        self.db["reject"] = {"comment": None}
        self.db["/ip/traffic-flow/target"] = [{"id": "*t9", "dst-address": "192.168.1.200", "port": "2055",
                                               "version": "9"}]                     # somebody else's collector
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db))):
            self.mt.flows_on = False
            self.mt.save()
            self.assertEqual(netflow.enable(self.mt), "flow")
            netflow.enable(self.mt)                                                 # again: still one target
            self.mt.refresh_from_db()
            mine = [t for t in self.db["/ip/traffic-flow/target"] if t["dst-address"] == "192.168.1.5"]
            self.assertEqual(len(mine), 1)
            self.assertNotIn("comment", mine[0])
            self.assertEqual(self.mt.setup["flow_target"], {"dst": "192.168.1.5", "port": 2055})
            netflow.disable(self.mt)
        self.assertEqual([t["id"] for t in self.db["/ip/traffic-flow/target"]], ["*t9"])  # theirs left alone

    def test_router_without_traffic_flow_targets_falls_back_to_counters(self):
        # the router in the field: /ip/traffic-flow exists, /ip/traffic-flow/target doesn't — and an earlier
        # box version had already switched Traffic Flow on before failing
        self.db["missing"] = {"/ip/traffic-flow/target"}
        self.db["/ip/traffic-flow"][0].update({"enabled": "true", "active-flow-timeout": "1m",
                                               "inactive-flow-timeout": "15s"})
        self.db["/ip/hotspot/active"] = [{"address": "10.5.50.20", "bytes-in": "1000", "bytes-out": "9000"}]
        self.db["/queue/simple"] = [{"name": "<pppoe-client2>", "target": "<pppoe-client2>", "bytes": "100/200"},
                                    {"name": "q1", "target": "10.5.50.40/32", "bytes": "10/20"}]
        self.mt.flows_on = False
        self.mt.mode = "hotspot"
        self.mt.save()
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db))):
            self.assertEqual(netflow.enable(self.mt), "counters")
            self.mt.refresh_from_db()
            self.assertEqual(self.db["/ip/traffic-flow"][0]["enabled"], "no")      # the earlier half-step undone
            self.assertEqual((self.mt.wan_interface, self.mt.setup["flow_mode"]), ("ether1", "counters"))
            from apps.core.services.config_builder import build_cfg
            from engine import nft
            self.assertIn("set mt_flows { type ipv4_addr; flags interval; auto-merge; }",  # nobody may send flows
                          nft.render(build_cfg()))
            t = timezone.now()
            self.assertEqual(netflow.poll_counters(self.mt, t), 0)                 # first read: baseline
            self.db["/interface"][0].update({"rx-byte": "5001000", "tx-byte": "1000500"})
            self.db["/ip/hotspot/active"][0].update({"bytes-in": "201000", "bytes-out": "4009000"})
            FlowStat.objects.all().delete()
            netflow.poll_counters(self.mt, t + timezone.timedelta(minutes=1))
            self.assertEqual(FlowStat.objects.get(kind="total").bytes, 6000000)
            self.db["/queue/simple"][0]["bytes"] = "500100/700200"
            self.db["/queue/simple"][1]["bytes"] = "1010/2020"
            netflow.poll_counters(self.mt, t + timezone.timedelta(minutes=1))
            got = dict(FlowStat.objects.filter(kind="client").values_list("key", "bytes"))
            self.assertEqual(got["10.5.50.20"], 4200000)
            self.assertEqual(got["pppoe-client2"], 1200000)                 # interface queue: named, not an IP
            self.assertEqual(got["10.5.50.40"], 3000)
            r = self.client.get(f"/mikrotik/{self.mt.pk}/traffic/")          # the page that crashed
            self.assertIn(r.status_code, (200, 302))
            self.assertEqual(netflow.report(self.mt, 1)["clients"][0]["key"], "10.5.50.20")
            netflow.disable(self.mt)                                               # nothing to undo on the router
        self.mt.refresh_from_db()
        self.assertFalse(self.mt.flows_on)
