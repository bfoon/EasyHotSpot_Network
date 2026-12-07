"""EasyHotSpot Lab: the appliance side (API, drill tagging, clean-up, pages) and the simulator's own
pieces that run without root (scenarios, DHCP packets, HTTP client against the lab sink, report)."""
import asyncio
import json
import os
import socket
import struct
import sys
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase
from rest_framework.authtoken.models import Token

from apps.billing.models import Payment, PaymentGateway, Sale
from apps.hotspot.models import HotspotSettings, Plan, Session, Voucher
from apps.lab import services
from apps.lab.models import LAB_OUI, LabRun, LabSettings
from apps.network.models import Network, WanLink
from apps.security.models import BlockedHost, Incident, SecurityEvent
from apps.security.services.ingest import record
from engine import dnsmasq, nft

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "simulator"))
from ehs_sim import dhcp, report, scenario, sink  # noqa: E402
from ehs_sim.net import Browser, csrf_of, error_of  # noqa: E402

LAB_MAC = LAB_OUI + ":00:00:07"


def enable(**kw):
    ls = LabSettings.get()
    ls.enabled = True
    for k, v in kw.items():
        setattr(ls, k, v)
    ls.save()
    return ls


class LabApiTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.hs = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                         dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        WanLink.objects.create(name="wan1", iface="eth0", proto="dhcp", gateway="192.168.1.1")
        self.plan = Plan.objects.create(name="1 hour", price=10, minutes=60, down_kbps=4000, max_devices=1)
        self.admin = get_user_model().objects.create_superuser("owner", "", "Str0ng-pass!")
        _, self.token = services.lab_user()
        self.h = {"HTTP_AUTHORIZATION": f"Token {self.token}"}

    def api(self, method, path, data=None):
        fn = getattr(self.client, method)
        return fn(path, data=json.dumps(data) if data is not None else None, content_type="application/json", **self.h)

    def test_token_only_opens_the_lab_and_only_when_enabled(self):
        self.assertEqual(self.api("get", "/api/v1/lab/hello/").status_code, 403)       # lab is off by default
        enable()
        r = self.api("get", "/api/v1/lab/hello/")
        self.assertEqual(r.status_code, 200)
        js = r.json()
        self.assertEqual(js["hotspot_ifaces"], ["br-hs"])
        self.assertEqual(js["pool_size"], 1009)
        self.assertEqual(js["plans"][0]["down_kbps"], 4000)
        # the lab token is not a general API key
        self.assertEqual(self.api("get", "/api/v1/vouchers/").status_code, 403)
        self.assertEqual(self.api("get", "/api/v1/stats/").status_code, 403)

    def test_run_vouchers_observe_finish(self):
        enable()
        run = self.api("post", "/api/v1/lab/start/", {"scenario": "Market day", "key": "market-day", "devices": 5,
                                                       "mode": "external"}).json()["run"]
        r = self.api("post", "/api/v1/lab/vouchers/", {"quantity": 5})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["codes"]), 5)
        self.assertEqual(r.json()["plan"]["name"], "1 hour")
        self.assertEqual(Voucher.objects.filter(batch__note="ehs-lab").count(), 5)
        # a lab device alert during the run is a drill: logged, own incident, nobody e-mailed
        Session.objects.create(voucher=Voucher.objects.first(), ip="10.20.0.77", mac=LAB_MAC, network=self.hs)
        with mock.patch("apps.monitoring.services.notify") as notify:
            record({"source": "ids", "severity": 2, "signature": "EHS Client spreading over SMB (worm behaviour)",
                    "src_ip": "10.20.0.77", "dst_ip": "198.18.4.4"})
            record({"source": "ids", "severity": 2, "signature": "EHS Client spreading over SMB (worm behaviour)",
                    "src_ip": "10.20.0.99", "dst_ip": "198.18.4.4"})
        ev = SecurityEvent.objects.get(src_ip="10.20.0.77")
        self.assertTrue(ev.drill)
        self.assertTrue(Incident.objects.get(attacker="10.20.0.77").title.startswith("[Lab drill]"))
        self.assertFalse(SecurityEvent.objects.get(src_ip="10.20.0.99").drill)      # a real customer is real
        self.assertEqual(notify.call_count, 1)                                         # only the real one alerted
        obs = self.api("get", "/api/v1/lab/observe/?since=0").json()
        self.assertIn("10.20.0.77", [e["ip"] for e in obs["events"]])
        self.assertIn("sessions_active", obs["vitals"])
        self.assertIn("10.20.0.77", obs["sessions"])
        r = self.api("post", "/api/v1/lab/finish/", {"run": run, "summary": {"grade": {"letter": "B", "score": 84},
                                                                            "kpis": {"success_pct": 99.0}},
                                                      "report": "<html>ok</html>"})
        self.assertEqual(r.status_code, 200)
        lr = LabRun.objects.get(pk=run)
        self.assertEqual((lr.status, lr.grade, lr.score), ("done", "B", 84))

    def test_lab_mac_outside_a_run_is_not_a_drill(self):
        enable()
        Session.objects.create(ip="10.20.0.78", mac=LAB_MAC, network=self.hs)
        record({"source": "ids", "severity": 2, "signature": "EHS Client sending mail directly (spam bot)",
                "src_ip": "10.20.0.78", "dst_ip": "198.18.9.9"})
        self.assertFalse(SecurityEvent.objects.get(src_ip="10.20.0.78").drill)

    def test_cleanup_removes_lab_traces_only(self):
        enable(auto_cleanup=False)
        run = services.start_run({"scenario": "x", "mode": "builtin"})
        services.issue_vouchers(3, run=run)
        real = Voucher.objects.create(code="REAL0001", plan=self.plan)
        real_s = Session.objects.create(voucher=real, ip="10.20.0.20", mac="aa:bb:cc:00:00:01", network=self.hs)
        lab_v = Voucher.objects.filter(batch__note="ehs-lab").first()
        Session.objects.create(voucher=lab_v, ip="10.20.0.21", mac=LAB_MAC, network=self.hs)
        gw = PaymentGateway.objects.create(kind="sandbox", name="Sandbox")
        bought = Voucher.objects.create(code="BOUGHT01", plan=self.plan)
        pay = Payment.objects.create(gateway=gw, plan=self.plan, amount=10, reference="LABPAY1", client_ip="10.20.0.22",
                                     client_mac=LAB_MAC, status="paid", voucher=bought)
        Sale.objects.create(channel="online", plan=self.plan, voucher=bought, amount=10, payment=pay)
        Sale.objects.create(channel="cash", plan=self.plan, amount=10)                  # a real sale
        record({"source": "ids", "severity": 2, "signature": "EHS Client scanning Telnet (IoT botnet behaviour)",
                "src_ip": "10.20.0.21", "dst_ip": "198.18.1.1"})
        BlockedHost.objects.create(ip="10.20.0.21", kind="quarantine", reason="drill", mac=LAB_MAC)
        services.finish_run(run, {}, "", status="done")
        res = services.cleanup()
        self.assertEqual(res["vouchers"], 4)                 # 3 issued + the one a lab phone bought
        self.assertEqual(res["payments"], 1)
        self.assertEqual(Sale.objects.count(), 1)            # revenue reports stay true
        self.assertTrue(Voucher.objects.filter(code="REAL0001").exists())
        self.assertTrue(Session.objects.filter(pk=real_s.pk).exists())
        self.assertFalse(Session.objects.filter(mac=LAB_MAC).exists())
        self.assertFalse(SecurityEvent.objects.filter(drill=True).exists())
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.21", active=True).exists())
        self.assertIsNotNone(LabRun.objects.get(pk=run.pk).cleaned_at)
        # with auto clean-up a finished built-in run tidies itself
        enable(auto_cleanup=True)
        run2 = services.start_run({"scenario": "y", "mode": "builtin"})
        services.issue_vouchers(2, run=run2)
        services.finish_run(run2, {}, "")
        self.assertFalse(Voucher.objects.filter(batch__note="ehs-lab").exists())

    def test_pages(self):
        self.client.force_login(self.admin)
        r = self.client.get("/lab/")
        self.assertContains(r, "Enable the lab")
        self.client.post("/lab/", {"action": "enable"})
        r = self.client.get("/lab/")
        self.assertContains(r, "Smoke test")
        self.assertContains(r, "Red team drill")
        self.assertContains(r, self.token)                  # shown (masked in the page until revealed)
        self.assertContains(self.client.get("/lab/live/"), "EasyHotSpot <span>Lab</span>")
        z = self.client.get("/lab/download/ehs-sim.zip")
        self.assertEqual(z["Content-Type"], "application/zip")
        run = services.start_run({"scenario": "Cafe", "mode": "builtin"})
        services.finish_run(run, {"grade": {"letter": "A", "score": 95}}, "<html><h1>Report</h1></html>")
        self.assertContains(self.client.get(f"/lab/runs/{run.pk}/"), "Download report")
        rep = self.client.get(f"/lab/runs/{run.pk}/report/")
        self.assertIn("default-src 'none'", rep["Content-Security-Policy"])
        # operators and viewers do not get the lab
        u = get_user_model().objects.create_user("op", "", "pw-12345678")
        from apps.core.models import UserProfile
        UserProfile.objects.update_or_create(user=u, defaults={"role": "viewer"})
        self.client.force_login(u)
        self.assertEqual(self.client.get("/lab/").status_code, 403)


class ApplianceFixesTests(TransactionTestCase):
    def test_session_binding_rule(self):
        cfg = {"wans": [{"name": "wan1", "iface": "eth0", "mark": 1}],
               "lans": [{"name": "hs", "iface": "br-hs", "cidr": "10.20.0.1/22", "zone": "hotspot"}],
               "hotspot": {"ifaces": ["br-hs"], "bind_mac": True}}
        out = nft.render(cfg)
        self.assertIn("set hs_bind { type ipv4_addr . ether_addr; flags timeout; }", out)
        self.assertIn('ip saddr @hs_bind_ip ip saddr . ether saddr != @hs_bind counter drop', out)
        self.assertLess(out.index("!= @hs_bind"), out.index('iifname "br-hs" ip saddr @hs_auth accept'))
        cfg["hotspot"]["bind_mac"] = False
        self.assertNotIn("!= @hs_bind", nft.render(cfg))

    def test_ips_inspects_customers_talking_to_the_box(self):
        cfg = {"wans": [{"name": "wan1", "iface": "eth0", "mark": 1}],
               "lans": [{"name": "hs", "iface": "br-hs", "cidr": "10.20.0.1/22", "zone": "hotspot"}],
               "hotspot": {"ifaces": ["br-hs"]}, "ids": {"mode": "ips"}}
        out = nft.render(cfg)
        self.assertIn("chain ips_lan_input {\n    type filter hook input priority -5;", out)
        self.assertIn('iifname { "br-hs" } counter queue flags bypass', out.split("chain ips_lan_input")[1])

    def test_agent_binds_and_unbinds(self):
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        a.cmd_hs_login(ip="10.20.0.5", iface="br-hs", mac_addr="02:1A:B0:00:00:05", timeout=600)
        cmds = "\n".join(a.runner.commands)
        self.assertIn("hs_bind { 10.20.0.5 . 02:1a:b0:00:00:05 timeout 600s }", cmds)
        a.runner.commands.clear()
        a.cmd_hs_logout(ip="10.20.0.5")
        self.assertIn("nft delete element inet ehs hs_bind { 10.20.0.5 . 02:1a:b0:00:00:05 }", "\n".join(a.runner.commands))
        self.assertEqual(a.handle({"cmd": "neighbor", "args": {"ip": "10.20.0.5"}}), {"ok": True, "result": {"ip": "10.20.0.5", "mac": None}})

    def test_agent_state_saves_survive_threads(self):
        import tempfile
        import threading
        from agent.core import Agent
        d = tempfile.mkdtemp()

        class Runner:
            def run(self, cmd, check=False):
                return 0, "", ""
        a = Agent(runner=Runner(), state_file=os.path.join(d, "agent-state.json"))
        errors = []

        def hammer(n):
            for i in range(60):
                try:
                    a.state.setdefault("clients", {})[f"10.0.{n}.{i}"] = {"x": i}
                    a._save()
                except Exception as e:      # noqa: BLE001
                    errors.append(e)
        ts = [threading.Thread(target=hammer, args=(n,)) for n in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertEqual(len(json.load(open(os.path.join(d, "agent-state.json")))["clients"]), 360)

    def test_dnsmasq_fast_and_big(self):
        cfg = {"lans": [{"name": "hs", "iface": "br-hs", "cidr": "10.20.0.1/21", "zone": "hotspot",
                         "dhcp": {"start": "10.20.0.10", "end": "10.20.7.250"}}], "hotspot": {}}
        out = dnsmasq.render(cfg)
        self.assertIn("no-ping", out.splitlines())
        self.assertIn("dhcp-lease-max=2097", out.splitlines())
        cfg["dns"] = {"dhcp_ping": True}
        self.assertNotIn("no-ping", dnsmasq.render(cfg).splitlines())

    def test_suricata_engine_anomalies_never_score(self):
        from apps.security.services.ingest import ingest_eve_line
        cache.clear()
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot")
        line = json.dumps({"timestamp": "2026-12-06T03:10:00.000000+0000", "event_type": "alert", "src_ip": "10.20.0.30",
                           "src_port": 51000, "dest_ip": "198.18.3.3", "dest_port": 80, "proto": "TCP",
                           "alert": {"action": "allowed", "signature_id": 2210044, "severity": 3,
                                     "signature": "SURICATA STREAM Packet with invalid timestamp", "category": ""}})
        for _ in range(60):
            ingest_eve_line(line)
        self.assertEqual(SecurityEvent.objects.get(src_ip="10.20.0.30").severity, 5)
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.30").exists())     # a busy customer is not quarantined

    def test_reused_ip_is_not_theft(self):
        from apps.security import tasks
        cache.clear()
        hs = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot")
        rows = [{"ip": "10.20.0.40", "mac": "02:1a:b0:00:00:01"}]
        with mock.patch("agent.client.call", return_value=rows):
            tasks.sentinel()
        rows[0]["mac"] = "02:1a:b0:00:00:02"           # first phone left, DHCP gave the address to the next one
        with mock.patch("agent.client.call", return_value=rows):
            self.assertEqual(tasks.sentinel(), 0)
        Session.objects.create(ip="10.20.0.40", mac="02:1a:b0:00:00:02", network=hs)
        rows[0]["mac"] = "02:1a:b0:00:00:03"           # someone else now uses the paying customer's IP
        with mock.patch("agent.client.call", return_value=rows):
            self.assertEqual(tasks.sentinel(), 1)
        ev = SecurityEvent.objects.get(source="sentinel")
        self.assertEqual(ev.mac, "02:1a:b0:00:00:03")
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.40").exists())     # the owner keeps the IP

    def test_hotspot_setting_reaches_config(self):
        from apps.core.services.config_builder import build_cfg
        self.assertTrue(build_cfg()["hotspot"]["bind_mac"])
        HotspotSettings.objects.update(bind_mac=False)
        self.assertFalse(build_cfg()["hotspot"]["bind_mac"])


class _LoopNS:
    """Stands in for a device namespace: plain sockets in the test's own network."""
    name = "test"

    async def tcp(self, ip, port, timeout=10, ssl=None, server_hostname=None, limit=1 << 20):
        return await asyncio.wait_for(asyncio.open_connection(ip, port, limit=limit), timeout)


class SimulatorPartsTests(TransactionTestCase):
    def test_scenarios(self):
        cat = scenario.catalogue()
        self.assertEqual(cat[0]["key"], "smoke-test")
        keys = {c["key"] for c in cat}
        self.assertTrue({"red-team", "stadium-rush", "outbreak", "city-scale"} <= keys)
        from ehs_sim.personas import PERSONAS
        for c in cat:                                             # every persona named in a file exists
            self.assertTrue(set(c["mix"]) <= set(PERSONAS), c["key"])
        self.assertEqual(sum(scenario.allocate({"a": 50, "b": 30, "c": 20}, 7).values()), 7)
        self.assertEqual(scenario.allocate({"a": 99, "b": 1}, 10)["b"], 1)       # asked for → at least one
        self.assertEqual(scenario.seconds("1m30s"), 90)
        self.assertEqual(scenario.span("2m-4m"), (120, 240))

    def test_dhcp_packets(self):
        pkt = dhcp.build(dhcp.DISCOVER, 0x1234, "02:1a:b0:aa:bb:cc", hostname="Awa-Galaxy")
        p = dhcp.parse(pkt)
        self.assertEqual((p["xid"], p["type"], p["chaddr"]), (0x1234, dhcp.DISCOVER, "02:1a:b0:aa:bb:cc"))
        ack = bytearray(dhcp.build(dhcp.REQUEST, 7, "02:1a:b0:00:00:01"))
        ack[16:20] = socket.inet_aton("10.20.0.55")
        ack = bytes(ack[:-1]) + bytes([1, 4]) + socket.inet_aton("255.255.252.0") + bytes([3, 4]) + \
            socket.inet_aton("10.20.0.1") + bytes([114, 9]) + b"http://x/" + b"\xff"
        lease = dhcp.Lease(dhcp.parse(ack), 0)
        self.assertEqual((lease.ip, lease.prefix, lease.router, lease.captive_url), ("10.20.0.55", 22, "10.20.0.1", "http://x/"))

    def test_windows_backend_pieces(self):
        from ehs_sim import userstack
        from ehs_sim.engine import Engine
        hdr = bytes.fromhex("450000730000400040110000c0a80001c0a800c7")      # textbook IPv4 header
        self.assertEqual(userstack.csum(hdr), struct.pack("H", 0xB861 if sys.byteorder == "big" else 0x61B8))
        self.assertEqual(Engine(iface="x").backend, "netns" if sys.platform.startswith("linux") else "pcap")
        self.assertEqual(Engine(iface="x", backend="pcap").backend, "pcap")
        self.assertTrue(userstack.seq_lt(0xFFFFFFF0, 5))              # sequence numbers wrap
        # a virtual NIC routes like a phone: on-link direct, the rest via the gateway, broadcast to all
        sent = []

        class FakeStack:
            by_ip, nics = {}, {}

            def send(self, f):
                sent.append(f)
        async def go():
            n = userstack.VNic(FakeStack(), "02:1a:b0:00:00:01")
            await n.configure("10.20.0.50", 22, "10.20.0.1")
            n.arp["10.20.0.1"] = b"\xaa" * 6
            sent.clear()
            n.send_ip("8.8.8.8", 17, b"x" * 8)
            n.send_ip("255.255.255.255", 17, b"y" * 8)
            return n
        n = asyncio.run(go())
        self.assertEqual(sent[0][:6], b"\xaa" * 6)                    # off-link: to the gateway's MAC
        self.assertEqual(sent[1][:6], b"\xff" * 6)
        self.assertEqual(n.bcast, "10.20.3.255")

    def test_dhcp_answer_read_from_raw_frames(self):
        payload = dhcp.build(dhcp.OFFER, 42, "02:1a:b0:00:00:09")
        udp = struct.pack("!HHHH", 67, 68, 8 + len(payload), 0) + payload
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, socket.inet_aton("10.20.0.1"),
                         socket.inet_aton("10.20.3.7")) + udp            # unicast to an address the device lacks
        self.assertEqual(dhcp.parse(dhcp._udp68(ip))["xid"], 42)
        self.assertIsNone(dhcp._udp68(ip[:9] + bytes([6]) + ip[10:]))   # TCP: ignored

    def test_browser_against_the_lab_sink(self):
        async def go():
            srv, stats = await sink.start(None, http_ports=(0,), tcp_ports=())
            port = srv[0].sockets[0].getsockname()[1]
            b = Browser(_LoopNS(), "test-agent")
            r = await b.get(f"http://127.0.0.1:{port}/bytes?n=250000")
            r204 = await b.get(f"http://127.0.0.1:{port}/generate_204", headers={"Host": "connectivitycheck.gstatic.com"})
            ios = await b.get(f"http://127.0.0.1:{port}/hotspot-detect.html")
            for s in srv:
                s.close()
            return r, r204, ios, stats
        r, r204, ios, stats = asyncio.run(go())
        self.assertEqual((r.status, r.bytes), (200, 250000))
        self.assertEqual(r204.status, 204)
        self.assertIn("Success", ios.text)
        self.assertEqual(stats.snapshot()["bytes"], 250000 + len(ios.body))

    def test_portal_parsing_and_report(self):
        html = ('<div class="err">Too many wrong codes. Please wait 10 minutes and try again.</div>'
                '<input type="hidden" name="csrfmiddlewaretoken" value="abc123">')
        self.assertEqual(csrf_of(html), "abc123")
        self.assertTrue(error_of(html).startswith("Too many wrong codes"))
        st = {"scenario": {"name": "Red team drill", "icon": "🛡️", "description": "d", "arrival": "ramp", "ramp": "90s"},
              "totals": {"devices": 3}, "kpis": {"success_pct": 100.0, "internet_ms": {"n": 2, "p50": 900, "p95": 1500,
                                                                                     "p99": 1500, "max": 1500, "mean": 1}},
              "grade": {"letter": "A", "score": 96}, "elapsed": 61, "iface": "br-hs", "internet": "builtin",
              "findings": [{"level": "good", "title": "Speed limits hold", "detail": "Median 97%"}],
              "series": {"t": [0, 1, 2], "online": [0, 1, 2], "joining": [1, 1, 0], "failed": [0, 0, 0],
                         "blocked": [0, 0, 1], "mbps": [0, 3, 5]},
              "threats": [{"device": "Lamin's iPhone 12", "icon": "🦠", "ip": "10.20.0.9", "attack": "Worm", "at": 12,
                           "detected_s": 4.2, "blocked_s": 6.0, "outcome": "blocked", "signature": "EHS SMB", "note": ""}],
              "personas": [], "funnel": [["Arrived", 3], ["Online", 3]], "counters": {}, "events": []}
        out = report.render(st)
        self.assertIn("Shield scorecard", out)
        self.assertIn("<b>A</b>", out)
        self.assertNotIn("http://", out.split("<footer>")[0].replace('xmlns="http://www.w3.org/2000/svg"', ""))
