"""Network doctor & tools (TapTap K, 20 Dec 2026): two lines (fibre fast, gamtel slow) shared 1:1 per client, and a
MikroTik hiding 47 customers on 2 Mbps plans behind one address — all of them stuck on the slow line. The doctor
must find that, name the router as the narrowest point, and its fixes must change exactly what they say."""
import contextlib
import io
import json
import socket
import time
import types
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase

from agent import nettools as an
from apps.core.models import UserProfile
from apps.hotspot.models import Plan, Session
from apps.mikrotik.models import MikroTik
from apps.network import jobs, nettools as nt, routertools as rt, slowdoctor, speedpage
from apps.network.models import Network, NetTest, NetworkSettings, WanLink


def fake_agent(cmd, timeout=30, **a):
    """The box of that morning, as the root helper would answer."""
    if cmd == "wan_state":
        return {"fibre": {"up": True}, "gamtel": {"up": True}}
    if cmd == "net_facts":
        nic = lambda sp: {"state": "up", "mtu": 1500, "speed": sp, "duplex": "full", "carrier": True, "wireless": False,  # noqa: E731
                          "virtual": False, "rx_bytes": 9 * 10 ** 10, "tx_bytes": 2 * 10 ** 10, "rx_errors": 0, "tx_errors": 0,
                          "rx_dropped": 0, "tx_dropped": 0, "rx_crc_errors": 0, "collisions": 0}
        return {"ifaces": {"wan1": nic(1000), "wan2": nic(1000), "lan0": nic(1000)},
                "cpu": {"busy": 20.0, "softirq": 4.0, "cores": [{"cpu": "cpu0", "busy": 25.0, "softirq": 6.0}], "count": 1},
                "mem": {"MemTotal": 8 * 10 ** 9, "MemAvailable": 5 * 10 ** 9},
                "routes": [{"gateway": "41.0.0.1", "dev": "wan1", "table": "101"}, {"gateway": "197.0.0.1", "dev": "wan2", "table": "102"}],
                "addrs": {"lan0": ["192.168.88.1"]}, "qdisc": {}, "conntrack": {"count": 5000, "max": 262144}, "ips_inline": False}
    if cmd == "speedtest":
        fast = a["iface"] == "wan1"
        if a["direction"] == "down":
            return {"mbps": 38.4 if fast else 8.9, "bytes": 30 * 10 ** 6, "idle_ms": 18.0 if fast else 31.0, "idle_loss": 0.0,
                    "jitter_ms": 1.0, "loaded_ms": 40.0 if fast else 412.0, "server": "speed.cloudflare.com"}
        return {"mbps": 9.8 if fast else 2.1, "bytes": 5 * 10 ** 6, "loaded_ms": 45.0 if fast else 520.0}
    if cmd == "line_round":
        return {ln["iface"]: {"gw": 1.2, "1.1.1.1": 18.0, "8.8.8.8": 20.0} for ln in a["lines"]}
    if cmd == "wan_share":
        return {"total": 5480, "marks": {"1": {"conns": 820, "sources": 6, "top": [["192.168.88.40", 300]]},
                                         "2": {"conns": 4660, "sources": 1, "top": [["192.168.88.2", 4660]]}}}
    if cmd == "dns_bench":
        return {"rows": [{"server": s, "name": n, "ms": {"127.0.0.1": 3, "1.1.1.1": 20}.get(s, 40), "status": "NOERROR"}
                         for s in a["servers"] for n in a["names"]]}
    if cmd == "mtu_probe":
        return {"mtu": 1500 if a.get("iface") == "wan1" else 1492}
    if cmd == "port_check":
        return {"open": a["port"] != 25, "ms": 20.0 if a["port"] != 25 else None, "error": "" if a["port"] != 25 else "no answer"}
    if cmd == "hs_counters":
        t = int(time.time() * 1000)
        return {"10.5.0.23": {"up": t * 4, "down": t * 400}}
    if cmd == "diag":
        return {"rc": 0, "output": "  1.|-- 41.0.0.1   0.0%    10    1.2   1.4   1.0   2.1   0.3\n"
                                   "  2.|-- 41.0.0.17  20.0%   10    4.9   5.3   4.1   8.2   1.1\n"
                                   "  3.|-- 1.1.1.1    20.0%   10   18.0  18.3  17.8  19.9   0.6\n"}
    if cmd == "capture":
        return {"name": "cap-20261220-051500-a1b2c3.pcap", "bytes": 4000, "packets": 30}
    return {}


def router_result(mt, speed=True, cap_mb=25, box_ips=()):
    return {"pk": str(mt.pk), "name": mt.name, "host": mt.host, "ok": True, "board": "hAP ac lite", "cpu_idle": 30,
            "cpu_load": 70, "uplink": "ether1", "uplink_rate": "1Gbps", "uplink_errors": 0, "via_box": True, "online": 47,
            "limits": {"2M/2M": 47}, "ping": {"loss": 0.0, "avg": 30.0},
            "from_box": {"mbps": 94.0, "error": ""}, "from_net": {"mbps": 8.6, "error": ""}}


class Box(TestCase):
    def setUp(self):
        cache.clear()
        jobs.INLINE = True
        self.addCleanup(setattr, jobs, "INLINE", False)
        self.admin = get_user_model().objects.create_superuser("boss", "", "pass12345")
        WanLink.objects.create(name="fibre", iface="wan1", weight=1, priority=1, mark=1, sqm=False)
        WanLink.objects.create(name="gamtel", iface="wan2", weight=1, priority=2, mark=2, sqm=False)
        ns = NetworkSettings.get()
        ns.lb_mode = "host"
        ns.save()
        self.mt = MikroTik.objects.create(name="Kololi hAP", host="192.168.88.2", password="x", box_address="192.168.88.1")
        plan = Plan.objects.create(name="Day", price=25, minutes=1440, down_kbps=2048, up_kbps=2048)
        for i in range(47):
            Session.objects.create(ip=f"10.10.0.{10 + i}", nas=self.mt, status="active", down_kbps=plan.down_kbps,
                                   up_kbps=plan.up_kbps, nas_user=f"c{i}")
        for p in (mock.patch("agent.client.call", side_effect=fake_agent), mock.patch.object(rt, "examine", router_result),
                  mock.patch.object(slowdoctor, "PAUSE", 0), mock.patch.object(nt, "WATCH_MIN", 1),
                  mock.patch.object(nt, "ROUND", 0.05)):
            p.start()
            self.addCleanup(p.stop)


class AgentParserTests(TestCase):
    def test_parsers_read_real_output(self):
        p = an.parse_ping("5 packets transmitted, 4 received, 20% packet loss, time 804ms\n"
                          "rtt min/avg/max/mdev = 11.204/12.877/15.311/1.427 ms")
        self.assertEqual((p["sent"], p["got"], p["loss"], p["avg"]), (5, 4, 20.0, 12.877))
        self.assertEqual(an.parse_ping("")["loss"], 100.0)
        self.assertEqual(an.parse_curl("38124544 0 0.214 8.002 200")["down"], 38124544)
        self.assertEqual(an.parse_curl("garbage")["code"], "000")
        ct = an.parse_conntrack("ipv4 2 tcp 6 9 ESTABLISHED src=10.5.0.2 dst=1.1.1.1 sport=1 dport=443 src=1.1.1.1 dst=41.1.1.2 mark=257 use=1\n"
                                "ipv4 2 udp 17 29 src=10.5.0.2 dst=8.8.8.8 sport=5 dport=53 mark=1 use=1\n"
                                "ipv4 2 tcp 6 30 src=10.5.0.9 dst=1.1.1.1 sport=1 dport=80 use=1\n")
        self.assertEqual(ct["total"], 3)
        self.assertEqual(ct["marks"]["1"], {"conns": 2, "sources": 1, "top": [["10.5.0.2", 2]]})   # 257 & 0xff = 1
        self.assertEqual(ct["marks"]["0"]["sources"], 1)
        cpu = an.parse_cpu("cpu  100 0 50 800 10 0 20 0\ncpu0 100 0 50 800 10 0 20 0\n",
                           "cpu  200 0 100 900 10 0 70 0\ncpu0 200 0 100 900 10 0 70 0\n")
        self.assertEqual((cpu["cores"][0]["busy"], cpu["softirq"]), (66.7, 16.7))
        q = an.parse_qdisc("qdisc cake 8001: dev wan1 root refcnt 2 bandwidth 9Mbit diffserv3\n"
                           " Sent 1 bytes 1 pkt (dropped 12, overlimits 340 requeues 0)\n backlog 0b 0p requeues 0\n")
        self.assertEqual(q["wan1"], {"kind": "cake", "bandwidth": "9Mbit", "dropped": 12, "overlimits": 340, "backlog": "0b"})
        self.assertEqual(an.parse_dig(";; ->>HEADER<<- status: NOERROR\n;; Query time: 23 msec"), (23, "NOERROR"))

    def test_mtu_finds_the_biggest_whole_packet(self):
        class A:
            runner = object()
        limit = 1464                                    # a PPPoE line with a VLAN on top: 1492 MTU

        def run(cmd, timeout=30):
            size = int(cmd[cmd.index("-s") + 1]) if "-s" in cmd else 56
            return (0 if size <= limit else 1), "", ""
        with mock.patch.object(an, "_run", run), mock.patch.object(an, "_dry", lambda self: False):
            self.assertEqual(an.cmd_mtu_probe(A(), "1.1.1.1", "wan2"), {"mtu": 1492, "tested": 1464})
        with mock.patch.object(an, "_run", lambda cmd, timeout=30: (1, "", "")), mock.patch.object(an, "_dry", lambda s: False):
            self.assertIsNone(an.cmd_mtu_probe(A(), "1.1.1.1")["mtu"])

    def test_port_check_and_bad_input(self):
        class A:
            runner = object()
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        with mock.patch.object(an, "_dry", lambda s: False):
            self.assertTrue(an.cmd_port_check(A(), "127.0.0.1", port)["open"])
            srv.close()
            r = an.cmd_port_check(A(), "127.0.0.1", port)
            self.assertFalse(r["open"])
            self.assertIn("refused", r["error"])
            with self.assertRaises(ValueError):
                an.cmd_port_check(A(), "1.1.1.1; rm -rf /", 80)
            with self.assertRaises(ValueError):
                an.cmd_capture(A(), "any", "host 1.1.1.1 ; reboot")
            with self.assertRaises(ValueError):
                an.cmd_speedtest(A(), "wan1", url="file:///etc/shadow")

    def test_the_agent_has_the_commands(self):
        from agent.core import LOCK_FREE, Agent
        for c in ("net_facts", "speedtest", "line_round", "wan_share", "dns_bench", "mtu_probe", "port_check", "capture"):
            self.assertTrue(hasattr(Agent, "cmd_" + c), c)
            self.assertIn(c, LOCK_FREE)


class DoctorTests(Box):
    def test_it_finds_the_router_stuck_on_the_slow_line(self):
        steps = []
        rep = slowdoctor.run(step=lambda k, t, s="run", d=None: steps.append((k, s)), by=self.admin)
        keys = {f["key"]: f for f in rep["findings"]}
        self.assertEqual(keys["stuck:Kololi hAP"]["level"], "fail")
        self.assertEqual(keys["stuck:Kololi hAP"]["fix"], "lb_connection")
        self.assertEqual(keys["weights"]["data"]["weights"], {"fibre": 4, "gamtel": 1})
        self.assertEqual(keys["bloat:gamtel"]["fix"], "sqm:gamtel")
        self.assertNotIn("bloat:fibre", keys)
        self.assertIn("2 Mbps", keys["plan-cap"]["title"])
        narrow = [c for c in rep["chain"] if c.get("narrowest")]
        self.assertEqual([c["label"] for c in narrow], ["Kololi hAP"])
        self.assertEqual(rep["capacity"], 47.3)
        self.assertIn("One phone gets at most 2 Mbps", rep["answer"][0])
        self.assertIn("gamtel only", rep["answer"][1])
        self.assertIn("Share the lines per connection", rep["answer"][2])
        self.assertEqual(rep["findings"][0]["level"], "fail")             # the worst first
        self.assertEqual(steps[-1], ("done", "ok"))
        t = NetTest.objects.get(kind="doctor")
        self.assertEqual(t.summary["capacity"], 47.3)
        self.assertEqual(str(t.pk), rep["id"])

    def test_the_fixes_change_what_they_say(self):
        rep = slowdoctor.run()
        t = NetTest.objects.get(pk=rep["id"])
        self.assertIn("Apply", slowdoctor.apply_fix(t, "lb_connection"))
        self.assertEqual(NetworkSettings.get().lb_mode, "connection")
        slowdoctor.apply_fix(t, "weights")
        self.assertEqual(dict(WanLink.objects.values_list("name", "weight")), {"fibre": 4, "gamtel": 1})
        slowdoctor.apply_fix(t, "sqm:gamtel")
        g = WanLink.objects.get(name="gamtel")
        self.assertEqual((g.down_kbps, g.up_kbps, g.sqm), (8900, 1890, True))
        with self.assertRaises(ValueError):
            slowdoctor.apply_fix(t, "dns")                               # not in this report: names are fast
        with self.assertRaises(ValueError):
            slowdoctor.apply_fix(t, "rm -rf")

    def test_a_well_set_box_has_nothing_to_fix(self):
        ns = NetworkSettings.get()
        ns.lb_mode = "connection"
        ns.save()
        WanLink.objects.filter(name="fibre").update(weight=4, down_kbps=38000, up_kbps=9000, sqm=True)
        WanLink.objects.filter(name="gamtel").update(weight=1, down_kbps=9000, up_kbps=2000, sqm=True)

        def calm(cmd, timeout=30, **a):
            r = fake_agent(cmd, timeout, **a)
            if cmd == "speedtest":
                r["loaded_ms"] = (r.get("idle_ms") or 20) + 20
            return r
        good = dict(router_result(self.mt), from_net={"mbps": 46.0, "error": ""}, cpu_load=40)
        with mock.patch("agent.client.call", side_effect=calm), mock.patch.object(rt, "examine", lambda *a, **k: good):
            rep = slowdoctor.run(quick=True)
        bad = [f["key"] for f in rep["findings"] if f["level"] in ("warn", "fail")]
        self.assertEqual(bad, [])
        self.assertEqual([c["key"] for c in rep["chain"] if c.get("narrowest")], ["mt:Kololi hAP"])
        self.assertEqual(rep["chain"][0]["value"], "47.3 Mbps")

    def test_a_hotspot_network_held_at_the_typed_speeds(self):
        WanLink.objects.filter(name="fibre").update(down_kbps=10000)
        WanLink.objects.filter(name="gamtel").update(down_kbps=5000)
        n = Network.objects.create(name="hotspot", iface="lan1", cidr="10.5.0.1/24", zone="hotspot")
        rep = slowdoctor.run(quick=True)
        f = next(x for x in rep["findings"] if x["key"] == "lan:hotspot")
        self.assertEqual((f["level"], f["fix"]), ("fail", "speeds_all"))
        self.assertIn("15 Mbps", f["title"])
        slowdoctor.apply_fix(NetTest.objects.get(pk=rep["id"]), "speeds_all")
        self.assertEqual(WanLink.objects.get(name="fibre").down_kbps, 38400)
        n.total_kbps = 2000
        n.save()
        rep = slowdoctor.run(quick=True)
        self.assertEqual(next(x for x in rep["findings"] if x["key"] == "lan:hotspot")["fix"], f"lan_total:{n.pk}")

    def test_lines_that_drop(self):
        def flaky(cmd, timeout=30, **a):
            if cmd == "line_round":
                return {"wan1": {"gw": None, "1.1.1.1": None, "8.8.8.8": None}, "wan2": {"gw": 2.0, "1.1.1.1": None, "8.8.8.8": None}}
            return fake_agent(cmd, timeout, **a)
        with mock.patch("agent.client.call", side_effect=flaky):
            rep = slowdoctor.run(quick=True, routers=["nobody"])
        keys = {f["key"]: f for f in rep["findings"]}
        self.assertIn("modem", keys["loss:fibre"]["title"])               # even the modem: the cable or the modem
        self.assertIn("behind its modem", keys["loss:gamtel"]["title"])   # the modem answers: the ISP
        found = nt.lines(nt.facts())
        rounds = [{"lines": {"fibre": {"gw": None, "1.1.1.1": None}, "gamtel": {"gw": 2.0, "1.1.1.1": None}}}] * 10
        verdict = nt.judge_watch(found, rounds)
        self.assertEqual({x["line"]: x["verdict"] for x in verdict["lines"]}, {"fibre": "local", "gamtel": "isp"})


class RouterToolTests(TestCase):
    def test_durations_rates_and_the_uplink(self):
        self.assertEqual(rt.seconds_of("00:00:04.5"), 4.5)
        self.assertEqual(rt.seconds_of("4s700ms"), 4.7)
        self.assertAlmostEqual(rt.seconds_of("12ms345us"), 0.012345)
        self.assertEqual(rt.seconds_of("1m2s"), 62)
        self.assertIsNone(rt.seconds_of("soon"))
        self.assertEqual(rt.rate_mbps("100Mbps"), 100)
        self.assertEqual(rt.rate_mbps("1Gbps"), 1000)
        routes = [{"dst-address": "0.0.0.0/0", "gateway": "192.168.88.1", "immediate-gw": "192.168.88.1%ether1", "active": "true"}]
        self.assertEqual(rt.uplink(routes), ("ether1", "192.168.88.1"))
        v6 = [{"dst-address": "0.0.0.0/0", "gateway": "10.0.0.1", "gateway-status": "10.0.0.1 reachable via  ether2", "active": "true"}]
        self.assertEqual(rt.uplink(v6), ("ether2", "10.0.0.1"))

    def test_fetch_reads_the_router_answer(self):
        class Tool:
            def __init__(self, rows, refuse=False):
                self.rows, self.refuse, self.args = rows, refuse, []

            def call(self, cmd, args):
                self.args.append(args)
                if self.refuse and "output" in args:
                    raise Exception('unknown parameter output')
                return self.rows

        class C:
            def __init__(self, tool):
                self.tool = tool

            def get_resource(self, path):
                return self.tool
        rows = [{"status": "connecting"}, {"status": "finished", "downloaded": "24414", "duration": "00:00:02"}]
        with mock.patch.object(rt.routeros, "patient", lambda c, s: contextlib.nullcontext()):
            r = rt.fetch(C(Tool(rows)), "http://box/speed/blob/?bytes=25000000")
            self.assertAlmostEqual(r["mbps"], 100.0, delta=0.1)
            t = Tool(rows, refuse=True)                                  # RouterOS 6: keep-result=no
            self.assertTrue(rt.fetch(C(t), "http://x/")["mbps"])
            self.assertEqual(t.args[-1].get("keep-result"), "no")
            bad = rt.fetch(C(Tool([{"status": "failed"}])), "http://x/")
            self.assertIsNone(bad["mbps"])
            self.assertIn("stopped", bad["error"])


class TorchWithoutSniff(TestCase):
    """RouterOS answers "not enough permissions (9)" to Torch when the box's group has no sniff right."""

    def router(self, denied=True, active=None, queues=None):
        test = self
        active = active if active is not None else [
            [{".id": "*1", "address": "10.5.50.7", "user": "A9RPY", "bytes-out": "1000000", "bytes-in": "100000"},
             {".id": "*2", "address": "10.5.50.8", "user": "W6UAM", "bytes-out": "500", "bytes-in": "500"}],
            [{".id": "*1", "address": "10.5.50.7", "user": "A9RPY", "bytes-out": "4750000", "bytes-in": "475000"},
             {".id": "*2", "address": "10.5.50.8", "user": "W6UAM", "bytes-out": "500", "bytes-in": "500"}]]
        reads = {"n": 0}

        class Res:
            def __init__(self, path):
                self.path = path

            def call(self, cmd, args=None):
                test.assertEqual((self.path, cmd), ("/tool", "torch"))
                if denied:
                    raise Exception("not enough permissions (9)")
                return [{"src-address": "10.5.50.7", "tx": "8000000", "rx": "1000000"}]

            def get(self, **q):
                if self.path == "/ip/hotspot":
                    return [{"name": "hs1", "interface": "bridge-hs", "disabled": "false"}]
                if self.path == "/ip/hotspot/active":
                    i = min(reads["n"], len(active) - 1) if active else 0
                    reads["n"] += 1
                    return active[i] if active else []
                if self.path == "/queue/simple":
                    return queues or []
                if self.path == "/user":
                    return [{"name": "easyhotspot", "group": "easyhotspot"}]
                if self.path == "/user/group":
                    return [{"name": "easyhotspot", "policy": "read,write,api,test,ftp,reboot,sensitive,ssh,!sniff,!local"}]
                return []

        class C:
            def get_resource(self, path):
                return Res(path)
        return C()

    def run_torch(self, c):
        mt = types.SimpleNamespace(username="easyhotspot", name="TapTap K")
        with mock.patch.object(rt.routeros, "api", lambda mt, timeout=20: contextlib.nullcontext(c)), \
                mock.patch.object(rt.routeros, "patient", lambda c, s: contextlib.nullcontext()), \
                mock.patch.object(rt.time, "sleep", lambda s: None), \
                mock.patch.object(rt.time, "monotonic", side_effect=[0.0, 3.0]):
            return rt.torch(mt)

    def test_the_hotspot_counters_answer_and_the_page_says_how_to_grant_it(self):
        r = self.run_torch(self.router())
        self.assertEqual((r["how"], r["iface"]), ("hotspot", "bridge-hs"))
        self.assertEqual(r["rows"], [{"ip": "10.5.50.7", "who": "A9RPY", "down_mbps": 10.0, "up_mbps": 1.0}])
        self.assertIn("sniff", r["note"])
        self.assertEqual(r["grant"]["line"], '/user group set [find name="easyhotspot"] '
                                             'policy=api,ftp,read,reboot,sensitive,sniff,ssh,test,write')

    def test_without_a_hotspot_the_queues_answer(self):
        r = self.run_torch(self.router(active=[], queues=[{"name": "Shop", "target": "10.1.1.0/24", "rate": "2000000/9000000"}]))
        self.assertEqual(r["how"], "queues")
        self.assertEqual(r["rows"], [{"ip": "10.1.1.0/24", "who": "Shop", "down_mbps": 9.0, "up_mbps": 2.0}])

    def test_with_the_right_torch_answers_and_new_routers_get_it(self):
        r = self.run_torch(self.router(denied=False))
        self.assertEqual(r["how"], "torch")
        self.assertNotIn("note", r)
        from apps.mikrotik.services.adopt import POLICY
        self.assertIn("sniff", POLICY.split(","))

    def test_other_errors_still_say_what_they_are(self):
        c = self.router()

        class Boom(Exception):
            pass
        res = c.get_resource("/tool")
        with mock.patch.object(type(res), "call", side_effect=Boom("no such item")):
            with self.assertRaises(Boom):
                self.run_torch(c)


class PageTests(Box):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.admin)

    def run_tool(self, **d):
        return self.c.post("/network/diag/run/", json.dumps(d), content_type="application/json", HTTP_ACCEPT="application/json",
                           HTTP_X_REQUESTED_WITH="fetch")

    def test_the_page_and_the_old_form(self):
        r = self.c.get("/network/diag/")
        self.assertContains(r, "Why is the internet slow?")
        self.assertContains(r, "<svg", msg_prefix="the QR code for phones")
        self.assertContains(r, "Kololi hAP")
        r = self.c.post("/network/diag/", {"kind": "ping", "target": "1.1.1.1", "count": "2"})
        self.assertContains(r, "41.0.0.1")

    def test_the_doctor_from_the_page_and_a_fix(self):
        r = self.run_tool(tool="doctor", quick=True).json()
        rec = self.c.get(f"/network/diag/job/{r['job']}/").json()
        self.assertEqual(rec["state"], "done")
        rep = rec["result"]
        self.assertTrue(any(s["key"].startswith("speed:") for s in rec["steps"]))
        r = self.c.post("/network/diag/fix/", json.dumps({"test": rep["id"], "key": "lb_connection"}), content_type="application/json")
        self.assertTrue(r.json()["ok"])
        self.assertEqual(NetworkSettings.get().lb_mode, "connection")
        self.assertEqual(NetTest.objects.get(pk=rep["id"]).result["fixed"], ["lb_connection"])
        page = self.c.get("/network/diag/")
        self.assertContains(page, "Last check")
        self.assertEqual(self.c.get(f"/network/diag/test/{rep['id']}/").json()["kind"], "doctor")
        bad = self.c.post("/network/diag/fix/", json.dumps({"test": "nope", "key": "x"}), content_type="application/json")
        self.assertEqual(bad.status_code, 404)

    def test_each_tool(self):
        self.assertIn("41.0.0.1", self.run_tool(tool="ping", target="1.1.1.1").json()["output"])
        p = self.run_tool(tool="path", target="1.1.1.1").json()
        self.assertEqual((len(p["hops"]), p["loss_from"]), (3, "hop 2 (41.0.0.17)"))
        d = self.run_tool(tool="dnsbench").json()
        self.assertEqual(d["fastest"][0], "1.1.1.1")
        self.assertEqual(self.run_tool(tool="mtu").json()["rows"][1]["mtu"], 1492)
        ports = self.run_tool(tool="port", host="mail.example.com", port=25).json()["rows"]
        self.assertFalse(any(x["open"] for x in ports))
        share = self.run_tool(tool="share").json()
        self.assertEqual(share["lines"]["gamtel"]["top"], [["192.168.88.2", 4660]])
        top = self.run_tool(tool="top", seconds=1).json()
        self.assertEqual(top["online"], 47)
        s = self.run_tool(tool="speed", lines=["fibre"], up=False).json()
        res = self.c.get(f"/network/diag/job/{s['job']}/").json()["result"]
        self.assertEqual([x["line"] for x in res["lines"]], ["fibre"])
        self.assertIsNone(res["lines"][0]["up"])
        w = self.run_tool(tool="watch", seconds=1).json()
        res = self.c.get(f"/network/diag/job/{w['job']}/").json()["result"]
        self.assertEqual({x["verdict"] for x in res["lines"]}, {"steady"})
        cap = self.run_tool(tool="capture", iface="any", filter="port 53", seconds=3).json()
        self.assertEqual(self.c.get(f"/network/diag/job/{cap['job']}/").json()["result"]["packets"], 30)
        self.assertEqual(self.c.get("/network/diag/capture/../../etc/passwd").status_code, 404)
        self.assertEqual(self.c.get("/network/diag/capture/cap-20261220-051500-a1b2c3.pcap").status_code, 404)
        rs = self.run_tool(tool="router_speed", router=str(self.mt.pk)).json()
        self.assertEqual(self.c.get(f"/network/diag/job/{rs['job']}/").json()["result"]["from_net"]["mbps"], 8.6)
        self.assertEqual(self.run_tool(tool="router_speed", router="nope").status_code, 400)
        self.assertEqual(self.run_tool(tool="nonsense").status_code, 400)
        kinds = set(NetTest.objects.values_list("kind", flat=True))
        self.assertTrue({"path", "dns", "mtu", "port", "speed", "watch", "capture", "router"} <= kinds)

    def test_settings_and_who_may(self):
        r = self.c.post("/network/diag/settings/", json.dumps({"speedtest_every": 6, "speedtest_mb": 50, "speedtest_url": ""}),
                        content_type="application/json")
        self.assertTrue(r.json()["ok"])
        self.assertEqual((NetworkSettings.get().speedtest_every, NetworkSettings.get().speedtest_mb), (6, 50))
        bad = self.c.post("/network/diag/settings/", json.dumps({"speedtest_url": "javascript:alert(1)"}), content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        viewer = get_user_model().objects.create_user("look", password="pass12345")
        UserProfile.objects.update_or_create(user=viewer, defaults={"role": "viewer"})
        v = Client()
        v.force_login(viewer)
        self.assertEqual(v.get("/network/diag/").status_code, 200)
        self.assertNotEqual(v.post("/network/diag/run/", json.dumps({"tool": "doctor"}), content_type="application/json").status_code, 200)

    def test_the_menu_and_the_console(self):
        from apps.core.console import OPTIONS
        from apps.core.menu import MENU
        urls = [i[2] for _t, _m, items in MENU for i in items]
        self.assertIn("/network/diag/", urls)
        self.assertIn("Network doctor", next(o[1] for o in OPTIONS if o[0] == "7"))


class DeviceTestPageTests(Box):
    def test_phones_on_the_network_can_test(self):
        c = Client(REMOTE_ADDR="10.10.0.12")
        self.assertContains(c.get("/speed/"), "Is it the Wi-Fi, or the internet?")
        b = c.get("/speed/blob/?bytes=200000")
        body = b"".join(b.streaming_content)
        self.assertEqual((len(body), b["Cache-Control"]), (200000, "no-store, no-transform"))
        self.assertEqual(c.post("/speed/up/", b"x" * 70000, content_type="application/octet-stream").json()["bytes"], 70000)
        self.assertEqual(c.get("/speed/ping/").status_code, 200)
        r = c.post("/speed/result/", json.dumps({"lan_down": 2.1, "lan_up": 1.5, "lan_ms": 9, "net_down": 1.9}),
                   content_type="application/json").json()
        self.assertEqual(r["verdict"], "wifi")
        t = NetTest.objects.get(kind="device")
        self.assertEqual((t.result["ip"], t.result["router"], t.result["plan_mbps"]), ("10.10.0.12", "Kololi hAP", 2.0))
        again = c.post("/speed/result/", json.dumps({"lan_down": 80}), content_type="application/json").json()
        self.assertFalse(again["kept"])                                   # one result per device every 30 s
        self.assertEqual(speedpage.device_verdict({"lan_down": 80, "lan_ms": 5, "net_down": 1.95, "plan_mbps": 2}), "plan")
        self.assertEqual(speedpage.device_verdict({"lan_down": 80, "lan_ms": 5, "net_down": None}), "untested")
        self.assertEqual(speedpage.device_verdict({"lan_down": 80, "lan_ms": 5, "net_down": 20, "plan_mbps": 50}), "internet")
        self.assertContains(Client().get("/network/diag/", follow=True), "login", status_code=200)

    def test_not_from_the_internet(self):
        c = Client(REMOTE_ADDR="8.8.8.8")
        for url in ("/speed/", "/speed/blob/", "/speed/ping/"):
            self.assertEqual(c.get(url).status_code, 403, url)
        self.assertEqual(c.post("/speed/result/", "{}", content_type="application/json").status_code, 403)


class CommandTests(Box):
    def out(self, *args):
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            call_command("ehs", *args)
        return buf.getvalue()

    def test_terminal(self):
        text = self.out("doctor", "--quick")
        self.assertIn("narrowest point", text)
        self.assertIn("ehs doctor --fix lb_connection", text)
        self.assertIn("run `ehs apply`", self.out("doctor", "--fix", "lb_connection"))
        self.assertEqual(NetworkSettings.get().lb_mode, "connection")
        self.assertIn("Report of", self.out("doctor", "--last"))
        sp = self.out("speedtest", "fibre", "--no-up")
        self.assertIn("38.4 Mbps", sp)
        self.assertIn("grade", sp)
        self.assertIn("Fastest from here: 1.1.1.1", self.out("net", "dns"))
        self.assertIn("1492", self.out("net", "mtu"))
        self.assertIn("Loss starts at hop 2", self.out("net", "path", "1.1.1.1"))
        self.assertIn("192.168.88.2 4660", self.out("net", "share"))
        self.assertIn("processor", self.out("net", "facts"))
        self.assertIn("internet       8.6 Mbps", self.out("net", "router", "Kololi hAP"))
        w = self.out("net", "watch", "--seconds", "1")
        self.assertIn("steady", w)


class ScheduleTests(Box):
    def test_the_lines_test_themselves_only_when_asked(self):
        from apps.network.tasks import scheduled_speedtest
        self.assertEqual(scheduled_speedtest(), "off")
        ns = NetworkSettings.get()
        ns.speedtest_every = 6
        ns.save()
        self.assertEqual(scheduled_speedtest(), "47.3 Mbps")
        t = NetTest.objects.get(kind="speed")
        self.assertEqual((t.source, t.summary["total"]), ("task", 47.3))
        self.assertEqual(scheduled_speedtest(), "not yet")
        NetTest.objects.filter(pk=t.pk).update(created=t.created - __import__("datetime").timedelta(hours=7))
        self.assertEqual(scheduled_speedtest(), "47.3 Mbps")
