"""Traffic analytics: the offline country table, the agent's flow meter, collecting and rolling up, the numbers
behind the pages, the threat map, the pages themselves, and switching the whole feature on and off."""
import csv
import datetime
import io
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from agent.core import RecordingRunner
from agent.flows import FlowMeter, is_local, parse
from apps.analytics import collect, geo, queries, threats
from apps.analytics.models import AnalyticsSettings, TrafficStat
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate


def module(on=True):
    Module.objects.update_or_create(key="analytics", defaults={"enabled": on})
    invalidate()


def line(src, dst, sport, dport, ob, rb, cid, proto="tcp", ev=""):
    head = f"[{ev}] " if ev else ""
    pnum = {"tcp": 6, "udp": 17}[proto]
    return (f"{head}ipv4     2 {proto}      {pnum} 431999 ESTABLISHED src={src} dst={dst} sport={sport} dport={dport} "
            f"packets={max(1, ob // 500)} bytes={ob} src={dst} dst={src} sport={dport} dport={sport} "
            f"packets={max(1, rb // 500)} bytes={rb} [ASSURED] mark=0 use=1 id={cid}")


class Runner(RecordingRunner):
    """conntrack -L answers whatever the test puts in `table`; the box's own addresses come from `ip addr`."""

    def __init__(self):
        super().__init__()
        self.table = []

    def run(self, cmd, input_text=None, timeout=60, check=False):
        super().run(cmd, input_text, timeout, check)
        if cmd.startswith("conntrack -L"):
            return 0, "\n".join(self.table), ""
        if cmd.startswith("ip -o addr"):
            return 0, "2: eth0    inet 41.223.12.9/24 brd 41.223.12.255 scope global eth0\n", ""
        return 0, "", ""


class GeoTests(TestCase):
    def test_countries_offline(self):
        self.assertEqual(geo.country("8.8.8.8"), "US")
        self.assertEqual(geo.country("81.2.69.142"), "GB")
        self.assertEqual(geo.country("41.223.215.1"), "GM")
        self.assertEqual(geo.country("10.5.50.20"), geo.LOCAL)
        self.assertEqual(geo.country("100.64.1.1"), geo.LOCAL)
        self.assertEqual(geo.country("not an address"), "")
        self.assertEqual(geo.flag("GM"), "\U0001F1EC\U0001F1F2")
        self.assertIn("Gambia", geo.name("GM"))
        info = geo.info()
        self.assertGreater(info["ranges"], 100000)
        self.assertGreater(info["countries"], 200)

    def test_map_points_and_home(self):
        x, y = geo.point("US")
        self.assertTrue(0 < x < 960 and 0 < y < 470)
        (lat, lon), cc = geo.home_from_timezone("Africa/Banjul")
        self.assertEqual(cc, "GM")
        px, py = geo.project(lat, lon)
        gx, gy = geo.point("GM")
        self.assertLess(abs(px - gx) + abs(py - gy), 15)          # the capital sits inside its small country


class FlowMeterTests(TestCase):
    def test_parse(self):
        c = parse(line("10.5.50.20", "142.250.1.1", 51514, 443, 1500, 9000, "77"))
        self.assertEqual((c["src"], c["dst"], c["dport"], c["ob"], c["rb"], c["id"]), ("10.5.50.20", "142.250.1.1", 443, 1500, 9000, "77"))
        self.assertEqual(parse(line("10.5.50.20", "1.1.1.1", 5, 53, 80, 120, "9", proto="udp", ev="DESTROY"))["event"], "DESTROY")
        self.assertIsNone(parse("garbage"))
        self.assertTrue(is_local("192.168.1.5"))
        self.assertFalse(is_local("8.8.8.8"))
        self.assertTrue(is_local("41.223.12.9", {"41.223.12.9"}))

    def test_counts_deltas_events_and_directions(self):
        r = Runner()
        m = FlowMeter(r)
        r.table = [line("10.5.50.20", "142.250.1.1", 51514, 443, 1000, 8000, "1"),        # out: a phone browsing
                   line("10.5.50.20", "10.5.50.1", 40000, 53, 100, 100, "2"),            # to the box: local, skipped
                   line("45.9.1.2", "41.223.12.9", 5555, 22, 300, 0, "3")]               # in: someone knocks on SSH
        first = m.take()
        flows = {(f[0], f[1], f[2], f[4]): f for f in first["flows"]}
        self.assertEqual(set(flows), {("out", "10.5.50.20", "142.250.1.1", 443), ("in", "41.223.12.9", "45.9.1.2", 22)})
        out = flows[("out", "10.5.50.20", "142.250.1.1", 443)]
        self.assertEqual((out[5], out[6], out[8]), (1000, 8000, 1))                          # up, down, new connection
        self.assertEqual(flows[("in", "41.223.12.9", "45.9.1.2", 22)][6], 300)
        # a minute later the same download grew: only the difference counts, and it is not a new connection
        r.table = [line("10.5.50.20", "142.250.1.1", 51514, 443, 1500, 20000, "1")]
        second = {(f[0], f[2]): f for f in m.take()["flows"]}
        self.assertEqual((second[("out", "142.250.1.1")][5], second[("out", "142.250.1.1")][6], second[("out", "142.250.1.1")][8]),
                         (500, 12000, 0))
        # it ends: the DESTROY event brings its last bytes, and it is forgotten
        r.table = []
        m.feed_event(line("10.5.50.20", "142.250.1.1", 51514, 443, 1600, 26000, "1", ev="DESTROY"))
        third = m.take()
        self.assertEqual([(f[5], f[6]) for f in third["flows"]], [(100, 6000)])
        self.assertEqual(third["connections"], 0)
        self.assertEqual(m.take()["flows"], [])

    def test_agent_command(self):
        import tempfile
        from agent.core import Agent
        a = Agent(Runner(), state_file=tempfile.mktemp())
        self.assertIn("flows_take", __import__("agent.core", fromlist=["LOCK_FREE"]).LOCK_FREE)
        self.assertEqual(a.cmd_flows_take()["flows"], [])


def flows_minute():
    agg = collect.Aggregate()
    agg.flow("out", "10.5.50.20", "8.8.8.8", "tcp", 443, 1000, 9000, packets=20, flows=1)
    agg.flow("out", "10.5.50.21", "81.2.69.142", "udp", 3478, 500, 500, packets=4, flows=2)
    agg.flow("in", "41.223.12.9", "45.9.1.2", "tcp", 22, 0, 300, packets=3, flows=1)
    return agg


class CollectTests(TestCase):
    def setUp(self):
        cache.clear()
        module(True)

    def test_aggregate_and_store(self):
        now = timezone.now()
        self.assertGreater(collect.store("box", flows_minute(), now), 10)
        get = lambda kind, key: TrafficStat.objects.get(kind=kind, key=key)
        self.assertEqual(get("total", "all").bytes, 11000)
        self.assertEqual((get("total", "all").down, get("total", "all").up), (9500, 1500))
        self.assertEqual(get("service", "Web (secure)").bytes, 10000)
        self.assertEqual(get("service", "Calls (STUN)").flows, 2)
        self.assertEqual(get("country", "US").bytes, 10000)
        self.assertEqual(get("dev_svc", "10.5.50.20|Web (secure)").bytes, 10000)
        self.assertEqual(get("svc_cc", "Calls (STUN)|GB").bytes, 1000)
        self.assertEqual(get("in_port", "TCP 22").bytes, 300)
        self.assertEqual(get("in_total", "all").flows, 1)
        self.assertEqual(TrafficStat.objects.filter(at__second=0).count(), TrafficStat.objects.count())

    def test_top_n_but_every_country(self):
        agg = collect.Aggregate()
        for i in range(60):
            agg.flow("out", f"10.5.50.{i + 2}", "8.8.8.8", "tcp", 443, 10 * i, 0)
        rows = agg.rows("box", timezone.now())
        self.assertEqual(len([r for r in rows if r.kind == "device"]), collect.TOP)
        self.assertEqual(max(r.bytes for r in rows if r.kind == "device"), 590)

    def test_collect_box_from_agent(self):
        took = {"flows": [["out", "10.5.50.20", "8.8.8.8", "tcp", 443, 100, 900, 5, 1], ["bad"]], "events": True,
                "connections": 3}
        with mock.patch("agent.client.call", return_value=took) as call:
            self.assertGreater(collect.collect_box(), 0)
        call.assert_called_once()
        self.assertEqual(TrafficStat.objects.get(kind="total").bytes, 1000)
        self.assertEqual(cache.get("analytics:meter")["connections"], 3)
        s = AnalyticsSettings.get()
        s.box_flows = False
        s.save()
        with mock.patch("agent.client.call") as call:
            self.assertEqual(collect.collect_box(), 0)
        call.assert_not_called()

    def test_tasks_follow_the_module(self):
        from apps.analytics import tasks
        with mock.patch("apps.analytics.collect.collect_box", return_value=7) as cb:
            self.assertEqual(tasks.collect.apply().get(), 7)
            module(False)
            self.assertEqual(tasks.collect.apply().get(), {"skipped": "module analytics is off"})
        self.assertEqual(cb.call_count, 1)
        from easyhotspot.celery import app
        self.assertEqual(app.conf.beat_schedule["analytics-collect"]["task"], "apps.analytics.tasks.collect")

    def test_rollup_and_prune(self):
        now = timezone.now().replace(minute=30, second=0, microsecond=0)
        h = now.replace(minute=0) - datetime.timedelta(hours=2)
        for m in range(0, 60, 10):
            collect.store("box", flows_minute(), h + datetime.timedelta(minutes=m))
        collect.store("box", flows_minute(), now)                                  # the current hour stays minutes
        made = collect.rollup(now, force=True)
        self.assertGreater(made, 0)
        hourly = TrafficStat.objects.get(period="h", kind="total", at=h)
        self.assertEqual(hourly.bytes, 6 * 11000)
        self.assertFalse(TrafficStat.objects.filter(period="h", at=now.replace(minute=0)).exists())
        self.assertEqual(collect.rollup(now, force=True), 0)                       # idempotent
        # later: detail minutes go after 6 hours, totals after 48, hours after keep_days
        TrafficStat.objects.create(source="box", period="h", kind="total", key="all", bytes=5,
                                   at=now - datetime.timedelta(days=200))
        collect.prune(now + datetime.timedelta(hours=7))
        self.assertFalse(TrafficStat.objects.filter(period="m", kind="device", at__lt=now).exists())
        self.assertTrue(TrafficStat.objects.filter(period="m", kind="total", at=h).exists())
        self.assertTrue(TrafficStat.objects.filter(period="h", at=h).exists())
        self.assertFalse(TrafficStat.objects.filter(at__lt=now - datetime.timedelta(days=100)).exists())

    def test_router_minutes(self):
        from apps.mikrotik.services.netflow import Minute
        m = Minute()
        m.total = [5000, 10, 3]
        m.client.update({"192.168.88.20": 4000})
        m.remote.update({"8.8.8.8": 4000, "10.1.1.1": 1000})
        m.app.update({"Web (secure)": 5000})
        self.assertGreater(collect.from_router_minute(9, m, timezone.now()), 0)
        self.assertEqual(TrafficStat.objects.get(source="mt:9", kind="country", key="US").bytes, 4000)
        self.assertEqual(TrafficStat.objects.get(source="mt:9", kind="total").down, 0)    # routers don't say which way
        s = AnalyticsSettings.get()
        s.routers = False
        s.save()
        self.assertEqual(collect.from_router_minute(9, m, timezone.now()), 0)

    def test_netflow_collector_hands_its_minutes_over(self):
        import inspect
        from apps.mikrotik.services import netflow
        src = inspect.getsource(netflow.Collector.flush)
        self.assertIn("from_router_minute", src)
        self.assertIn("if enabled()", src)


class QueryTests(TestCase):
    def setUp(self):
        cache.clear()
        module(True)
        self.now = timezone.now()
        for m in range(1, 31):
            collect.store("box", flows_minute(), self.now - datetime.timedelta(minutes=m))

    def test_top_totals_timeline(self):
        top = queries.top("country", "1h", "all", 10, self.now)
        self.assertEqual([t["key"] for t in top], ["US", "GB"])
        self.assertAlmostEqual(sum(t["share"] for t in top), 100, delta=0.5)
        t = queries.totals("1h", "all", self.now)
        self.assertEqual((t["bytes"], t["devices"], t["countries"], t["knocks"]), (30 * 11000, 2, 2, 30))
        self.assertEqual(t["peak_bps"], 11000 * 8 // 60)
        tl = queries.timeline("1h", "all", self.now)
        self.assertEqual(tl["step"], 60)
        self.assertEqual(sum(p[3] for p in tl["points"]), 30 * 11000)
        self.assertEqual(queries.top("country", "1h", "mt:1", 10, self.now), [])         # another source: nothing

    def test_flow_diagram_heatmap_insights(self):
        flow = queries.flow_diagram("1h", "all", 6, self.now)
        self.assertIn({"from": "d:10.5.50.20", "to": "s:Web (secure)", "bytes": 300000}, flow["links"])
        self.assertIn({"from": "s:Web (secure)", "to": "c:US", "bytes": 300000}, flow["links"])
        grid = queries.heatmap("all", 4, self.now)
        self.assertEqual((len(grid), len(grid[0])), (7, 24))
        texts = " ".join(i["text"] for i in queries.insights("1h", "all", self.now))
        self.assertIn("Web (secure)", texts)
        self.assertIn("United States", texts)

    def test_device_names_and_privacy(self):
        from apps.network.models import Network, StaticLease
        net = Network.objects.create(name="hs", iface="eth1", cidr="10.5.50.1/24")
        StaticLease.objects.create(network=net, mac="02:00:00:00:00:14", ip="10.5.50.20", name="Ama-iPhone")
        names = queries.device_names(["10.5.50.20", "10.5.50.21"])
        self.assertEqual(names["10.5.50.20"]["label"], "Ama-iPhone")
        self.assertEqual(names["10.5.50.21"]["label"], "")
        hidden = queries.device_names(["10.5.50.20", "10.5.50.21"], privacy=True)
        self.assertEqual({v["label"] for v in hidden.values()}, {"Device 1", "Device 2"})
        self.assertTrue(all(v["addr"].endswith(".x") for v in hidden.values()))


class ThreatTests(TestCase):
    def setUp(self):
        from apps.security.models import BlockedHost, SecurityEvent
        now = timezone.now()
        mk = lambda ip, sev, **kw: SecurityEvent.objects.create(ts=now - datetime.timedelta(minutes=5), severity=sev,
                                                                signature="x", src_ip=ip, **kw)
        mk("45.9.1.2", 1, category="Exploit attempt", dst_port=8291, count=4)
        mk("81.2.69.142", 3, category="Port scan", dst_port=22, count=10)
        mk("10.5.50.44", 2, category="Malware", dst_port=443)
        mk("127.0.0.1", 5, category="Admin login")                      # an admin signing in: not an attack
        mk("8.8.8.8", 1, category="Lab", drill=True)                    # a Lab drill: not an attack either
        BlockedHost.objects.create(ip="45.9.1.2", reason="IDS")

    def test_summary(self):
        s = threats.summary(24)
        self.assertEqual(s["total"], 15)
        self.assertEqual(s["attacker_count"], 2)
        self.assertEqual({c["cc"] for c in s["countries"]}, {geo.country("45.9.1.2"), "GB"})
        self.assertEqual([d["ip"] for d in s["inside"]], ["10.5.50.44"])
        self.assertEqual(s["blocked"], 1)
        self.assertTrue(next(a for a in s["attackers"] if a["ip"] == "45.9.1.2")["blocked"])
        self.assertEqual(s["attackers"][0]["severity"] if s["attackers"][0]["ip"] == "45.9.1.2" else "critical", "critical")
        self.assertIn({"key": 22, "n": 10}, s["ports"])
        self.assertEqual(sum(sum(v.values()) for _, v in s["timeline"]), 15)

    def test_feed(self):
        evs = threats.feed()
        self.assertEqual(len(evs), 3)
        self.assertNotIn("127.0.0.1", [e["ip"] for e in evs])
        gb = next(e for e in evs if e["ip"] == "81.2.69.142")
        self.assertEqual((gb["cc"], gb["severity"]), ("GB", "medium"))
        self.assertIsNotNone(gb["x"])
        self.assertTrue(next(e for e in evs if e["ip"] == "10.5.50.44")["inside"])
        self.assertEqual(threats.feed(timezone.now()), [])


class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_superuser("admin", "a@b.c", "pass12345")
        self.client.force_login(self.admin)

    def test_off_until_turned_on(self):
        self.assertNotIn("analytics", __import__("apps.core.modules", fromlist=["enabled_keys"]).enabled_keys())
        r = self.client.get("/analytics/")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "Traffic analytics", status_code=404)
        self.assertEqual(self.client.get("/analytics/api/overview", HTTP_ACCEPT="application/json").status_code, 404)
        self.assertNotContains(self.client.get("/"), 'href="/analytics/map/"')

    def test_pages_and_data(self):
        module(True)
        now = timezone.now()
        for m in range(1, 6):
            collect.store("box", flows_minute(), now - datetime.timedelta(minutes=m))
        self.assertContains(self.client.get("/"), 'href="/analytics/map/"')
        for url in ("/analytics/", "/analytics/map/", "/analytics/threats/", "/analytics/explore/", "/analytics/settings/",
                    "/analytics/explore/?dim=country&range=7d", "/analytics/explore/?dim=in_port"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        d = self.client.get("/analytics/api/overview?range=1h").json()
        self.assertEqual(d["totals"]["bytes"], 55000)
        self.assertEqual(d["countries"][0]["name"], "United States")
        self.assertTrue(any(l.get("from_label") for l in d["flow"]["links"]))
        m = self.client.get("/analytics/api/map?range=1h").json()
        self.assertEqual(m["countries"][0]["key"], "US")
        self.assertIsNotNone(m["countries"][0]["x"])
        self.assertIn("x", m["home"])
        self.assertIn("countries", self.client.get("/analytics/api/threats?hours=6").json())
        self.assertIn("events", self.client.get("/analytics/api/feed?since=" + timezone.now().isoformat().replace("+", "%2B")).json())
        s = self.client.get("/analytics/api/series?kind=device&key=10.5.50.20&range=1h").json()
        self.assertEqual(sum(p[1] for p in s["points"]), 50000)
        self.assertEqual(s["drill"], [{"key": "Web (secure)", "bytes": 50000}])
        self.assertEqual(self.client.get("/analytics/api/series?kind=device&key=x&range=24h").json()["step"], 3600)
        rows = list(csv.reader(io.StringIO(self.client.get("/analytics/explore/?dim=country&range=1h&format=csv").content.decode())))
        self.assertEqual(rows[1][:3], ["US", "United States", "50000"])

    def test_settings_and_switching_off(self):
        module(True)
        r = self.client.post("/analytics/settings/", {"box_flows": "on", "privacy": "on", "home_lat": "13.45",
                                                      "home_lon": "-16.58", "keep_days": "30"})
        self.assertEqual(r.status_code, 302)
        s = AnalyticsSettings.get()
        self.assertEqual((s.box_flows, s.routers, s.privacy, s.home_lat, s.keep_days), (True, False, True, 13.45, 30))
        self.assertAlmostEqual(threats.home()["lon"], -16.58)
        viewer = get_user_model().objects.create_user("look", password="pass12345")
        UserProfile.objects.update_or_create(user=viewer, defaults={"role": "viewer"})
        self.client.force_login(viewer)
        self.assertEqual(self.client.get("/analytics/").status_code, 200)
        self.assertEqual(self.client.post("/analytics/settings/", {"action": "off"}).status_code, 403)
        self.client.force_login(self.admin)
        TrafficStat.objects.create(source="box", period="m", at=timezone.now(), kind="total", key="all", bytes=1)
        self.client.post("/analytics/settings/", {"action": "clear"})
        self.assertFalse(TrafficStat.objects.exists())
        r = self.client.post("/analytics/settings/", {"action": "off"})
        self.assertRedirects(r, "/system/modules/", fetch_redirect_response=False)
        self.assertFalse(Module.objects.get(key="analytics").enabled)
        self.assertEqual(self.client.get("/analytics/").status_code, 404)

    def test_operator_cannot_see_it(self):
        module(True)
        op = get_user_model().objects.create_user("shop", password="pass12345")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertNotEqual(self.client.get("/analytics/").status_code, 200)
        self.assertNotEqual(self.client.get("/analytics/api/overview").status_code, 200)

    def test_static_files_ship(self):
        from django.conf import settings
        from pathlib import Path
        root = Path(settings.BASE_DIR)
        w = json.loads((root / "static/analytics/world.json").read_text())
        self.assertGreater(len(w["countries"]), 150)
        self.assertEqual((w["w"], w["h"]), (960, 470))
        js = (root / "static/js/ehs-analytics.js").read_text()
        for fn in ("EHSA.overview", "A.map", "A.threats", "A.explore", "prefers-reduced-motion"):
            self.assertIn(fn.split(".")[-1] if fn.startswith("EHSA") else fn, js)
        self.assertNotIn("http://", js.replace('"http://www.w3.org/2000/svg"', ""))   # nothing loaded from the internet
