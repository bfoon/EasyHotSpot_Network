"""Explorer drill-down: traffic recorded per voucher, device, country and service together, read back one level at a
time (country → vouchers → devices → services → internet addresses), the who × where grid, CSV, the router side."""
import csv
import datetime
import io
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.analytics import collect, queries
from apps.analytics.models import AnalyticsSettings, TrafficStat
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Member, Plan, Session, Voucher


def module(on=True):
    Module.objects.update_or_create(key="analytics", defaults={"enabled": on})
    invalidate()


FLOWS = [   # direction, device, remote, proto, port, up, down, packets, flows
    ["out", "10.5.50.20", "8.8.8.8", "tcp", 443, 1000, 9000, 20, 1],         # K7Q2's phone → US web
    ["out", "10.5.50.20", "81.2.69.142", "udp", 3478, 500, 1500, 4, 1],      # K7Q2's phone → GB call
    ["out", "10.5.50.23", "8.8.4.4", "tcp", 443, 200, 1800, 4, 1],           # K7Q2's laptop → US web
    ["out", "10.5.50.21", "8.8.8.8", "tcp", 443, 300, 2700, 9, 2],           # member ama → US web
    ["out", "10.5.50.22", "41.223.215.1", "tcp", 80, 100, 900, 3, 1],        # nobody logged in → GM web
    ["in", "41.223.12.9", "45.9.1.2", "tcp", 22, 0, 300, 3, 1],              # a knock: not in the cube
]


class Fixture(TestCase):
    def setUp(self):
        cache.clear()
        module(True)
        self.plan = Plan.objects.create(name="1 Day", price=10, plan_type="uptime", minutes=1440, validity_days=7)
        self.v = Voucher.objects.create(code="K7Q2", plan=self.plan)
        self.m = Member.objects.create(username="ama", full_name="Ama Jallow", plan=self.plan)
        for ip, mac in (("10.5.50.20", "02:00:00:00:00:20"), ("10.5.50.23", "02:00:00:00:00:23")):
            Session.objects.create(voucher=self.v, ip=ip, mac=mac, status="active")
        Session.objects.create(member=self.m, ip="10.5.50.21", mac="02:00:00:00:00:21", status="active")
        Session.objects.create(voucher=self.v, ip="10.5.50.22", mac="02:00:00:00:00:22", status="ended")
        self.now = timezone.now()
        for minute in range(1, 4):
            with mock.patch("agent.client.call", return_value={"flows": FLOWS}):
                collect.collect_box(self.now - datetime.timedelta(minutes=minute))


class CollectTests(Fixture):
    def test_who_comes_from_the_live_sessions(self):
        self.assertEqual(collect.who_map(), {"10.5.50.20": "K7Q2", "10.5.50.23": "K7Q2", "10.5.50.21": "@ama"})
        row = lambda key: TrafficStat.objects.filter(kind="cube", key=key).count()
        self.assertEqual(row("K7Q2|10.5.50.20|US|Web (secure)"), 3)
        self.assertEqual(row("@ama|10.5.50.21|US|Web (secure)"), 3)
        self.assertEqual(row("-|10.5.50.22|GM|Web"), 3)                       # an ended session is nobody now
        self.assertTrue(TrafficStat.objects.filter(kind="dev_rem", key="10.5.50.20|81.2.69.142").exists())
        cube = sum(TrafficStat.objects.filter(kind="cube").values_list("bytes", flat=True))
        total = sum(TrafficStat.objects.filter(kind="total").values_list("bytes", flat=True))
        self.assertEqual(cube, total)                                         # nothing lost, knocks kept apart

    def test_the_tail_is_summed_not_dropped(self):
        agg = collect.Aggregate()
        for i in range(collect.WIDE["cube"][0] + 40):
            agg.flow("out", f"10.9.{i // 250}.{i % 250}", "8.8.8.8", "tcp", 443, 10, 100 + i)
        rows = [r for r in agg.rows("box", timezone.now()) if r.kind == "cube"]
        self.assertEqual(len(rows), collect.WIDE["cube"][0] + 1)
        tail = next(r for r in rows if r.key == "*|*|*|*")
        self.assertEqual(tail.bytes, sum(110 + i for i in range(40)))
        self.assertEqual(sum(r.bytes for r in rows), sum(110 + i for i in range(collect.WIDE["cube"][0] + 40)))
        # the hour keeps more, and folds the minutes' tails into its own
        kept = collect.fold("cube", [("a|b|US|x", [5, 0, 0, 0, 0]), ("*|*|*|*", [7, 0, 0, 0, 0]),
                                     ("c|d|GB|y", [3, 0, 0, 0, 0])], 1)
        self.assertEqual(kept, [("a|b|US|x", [5, 0, 0, 0, 0]), ("*|*|*|*", [10, 0, 0, 0, 0])])

    def test_hourly_rollup_keeps_the_cube(self):
        h = self.now.replace(minute=0, second=0, microsecond=0) - datetime.timedelta(hours=2)
        for minute in (0, 10):
            with mock.patch("agent.client.call", return_value={"flows": FLOWS}):
                collect.collect_box(h + datetime.timedelta(minutes=minute))
        collect.rollup(self.now, force=True)
        hour = TrafficStat.objects.get(period="h", kind="cube", key="K7Q2|10.5.50.20|US|Web (secure)", at=h)
        self.assertEqual(hour.bytes, 2 * 10000)

    def test_a_router_records_its_customers(self):
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services.netflow import Minute
        mt = MikroTik.objects.create(name="Shop", host="127.0.0.1", radius_secret="s")
        Session.objects.create(nas=mt, voucher=self.v, ip="192.168.88.20", mac="aa:bb:cc:dd:ee:20", status="active")
        m = Minute()
        m.total = [5000, 10, 3]
        m.client.update({"192.168.88.20": 4000, "192.168.88.30": 1000})
        m.remote.update({"8.8.8.8": 4000, "81.2.69.142": 1000})
        m.combo.update({("192.168.88.20", "8.8.8.8", "Web (secure)"): 4000,
                        ("192.168.88.30", "81.2.69.142", "Web"): 1000})
        collect.from_router_minute(mt.pk, m, self.now)
        src = f"mt:{mt.pk}"
        self.assertTrue(TrafficStat.objects.filter(source=src, kind="cube", key="K7Q2|192.168.88.20|US|Web (secure)").exists())
        self.assertTrue(TrafficStat.objects.filter(source=src, kind="cube", key="-|192.168.88.30|GB|Web").exists())
        lvl = queries.drill("1h", src, [("country", "US")], "voucher", self.now)
        self.assertEqual([i["key"] for i in lvl["items"]], ["K7Q2"])
        self.assertEqual(queries.drill("1h", "box", [("country", "US")], "voucher", self.now)["items"][0]["bytes"], 3 * 12000)

    def test_netflow_minutes_count_the_combination(self):
        from apps.mikrotik.services import netflow

        class Site:
            local = staticmethod(lambda ip: ip.startswith("192.168."))
        m = netflow.Minute()
        f = {"src": "192.168.88.20", "dst": "8.8.8.8", "bytes": 700, "pkts": 3, "proto": 6, "sport": 50000,
             "dport": 443, "flags": 0x18}
        m.add(Site, f)
        m.add(Site, dict(f, src="8.8.8.8", dst="192.168.88.20", sport=443, dport=50000))
        self.assertEqual(m.combo[("192.168.88.20", "8.8.8.8", netflow.service(6, 443))], 1400)


class DrillTests(Fixture):
    def test_country_then_voucher_then_device_then_service(self):
        lvl = queries.drill("1h", "all", [], "country", self.now)
        self.assertEqual([i["key"] for i in lvl["items"]], ["US", "GB", "GM"])
        self.assertEqual(lvl["items"][0]["bytes"], 3 * 15000)
        self.assertEqual(lvl["mix_dim"], "voucher")
        us_mix = {m["key"]: m["share"] for m in lvl["items"][0]["mix"]}
        self.assertEqual(us_mix, {"K7Q2": 80.0, "@ama": 20.0})
        self.assertEqual(lvl["items"][0]["label"], "United States")
        lvl = queries.drill("1h", "all", [("country", "US")], "voucher", self.now)
        self.assertEqual([(i["key"], i["bytes"], i["share"]) for i in lvl["items"]],
                         [("K7Q2", 36000, 80.0), ("@ama", 9000, 20.0)])
        self.assertEqual(lvl["items"][0]["sub"], "1 Day · " + self.v.get_status_display().lower())
        self.assertEqual(lvl["items"][0]["href"], f"/hotspot/vouchers/{self.v.pk}/")
        self.assertEqual(lvl["items"][1]["label"], "Ama Jallow")
        lvl = queries.drill("1h", "all", [("country", "US"), ("voucher", "K7Q2")], "device", self.now)
        self.assertEqual([(i["key"], i["bytes"]) for i in lvl["items"]], [("10.5.50.20", 30000), ("10.5.50.23", 6000)])
        lvl = queries.drill("1h", "all", [("voucher", "K7Q2"), ("device", "10.5.50.20")], "service", self.now)
        self.assertEqual([i["key"] for i in lvl["items"]], ["Web (secure)", queries.collect.service("udp", 3478)])
        self.assertEqual({m["key"] for m in lvl["items"][0]["mix"]}, {"US"})

    def test_down_to_the_internet_addresses(self):
        self.assertEqual(queries.next_dims([("voucher", "K7Q2"), ("service", "Web")]), ["device", "country"])
        lvl = queries.drill("1h", "all", [("voucher", "K7Q2"), ("country", "US")], "address", self.now)
        self.assertEqual([i["key"] for i in lvl["items"]], ["8.8.8.8", "8.8.4.4"])
        self.assertEqual(lvl["items"][0]["href"], "/security/events/?ip=8.8.8.8&hours=168")
        lvl = queries.drill("1h", "all", [("device", "10.5.50.20")], "address", self.now)
        self.assertEqual([i["key"] for i in lvl["items"]], ["8.8.8.8", "81.2.69.142"])
        self.assertEqual(queries.next_dims([("device", "10.5.50.20"), ("address", "8.8.8.8")]), [])

    def test_who_where_grid_focus_and_series(self):
        m = queries.matrix("1h", "all", [], "voucher", "country", self.now)
        self.assertEqual([r["key"] for r in m["rows"]], ["K7Q2", "@ama", "-"])
        self.assertEqual([c["key"] for c in m["cols"]], ["US", "GB", "GM"])
        self.assertEqual(m["cells"][0], [36000, 6000, 0, 0])
        self.assertEqual(m["rows"][2]["label"], "Not logged in")
        f = queries.focus("1h", "all", [("voucher", "K7Q2")], self.now)
        self.assertEqual(f["total"]["bytes"], 42000)
        self.assertEqual(f["parts"]["device"]["count"], 2)
        self.assertEqual(f["sentence"], "Voucher K7Q2 used 42.0 KB in the last hour, 86% of it with United States, "
                                        "mostly Web (secure) — across 2 devices.")
        s = queries.path_series("1h", "all", [("voucher", "K7Q2"), ("country", "US")], self.now)
        self.assertEqual(sum(p[1] for p in s["points"]), 36000)
        s = queries.path_series("1h", "all", [("device", "10.5.50.20"), ("address", "81.2.69.142")], self.now)
        self.assertEqual(sum(p[1] for p in s["points"]), 6000)

    def test_privacy_hides_codes_and_names(self):
        s = AnalyticsSettings.get()
        s.privacy = True
        s.save()
        lvl = queries.drill("1h", "all", [], "voucher", self.now)
        labels = [i["label"] for i in lvl["items"]]
        self.assertNotIn("K7Q2", " ".join(labels))
        self.assertNotIn("Ama", " ".join(labels))
        self.assertIn("Voucher 1", labels)

    def test_paths_are_checked(self):
        self.assertEqual(queries.parse_path("country:US;voucher:K7Q2;bogus:x;country:GB"),
                         [("country", "US"), ("voucher", "K7Q2")])
        self.assertEqual(queries.parse_path("address:8.8.8.8;device:10.5.50.20"), [("address", "8.8.8.8")])
        # what someone types into the URL is matched as text, never as a pattern
        self.assertEqual(queries.drill("1h", "all", [("voucher", ".*")], "device", self.now)["items"], [])


class ApiTests(Fixture):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("admin", "a@b.c", "pass12345")
        self.client.force_login(self.admin)

    def test_every_column_in_one_answer(self):
        d = self.client.get("/analytics/api/drill?range=1h&path=country:US;voucher:K7Q2&matrix=device,country").json()
        self.assertEqual([c["by"] for c in d["columns"]], ["country", "voucher", "device"])
        self.assertEqual(d["columns"][0]["pick"], "US")
        self.assertEqual(d["columns"][1]["pick"], "K7Q2")
        self.assertEqual(d["columns"][2]["items"][0]["key"], "10.5.50.20")
        self.assertEqual([x["key"] for x in d["columns"][2]["dims"]], ["device", "service", "address"])
        self.assertEqual([c["label"] for c in d["crumbs"]], ["United States", "K7Q2"])
        self.assertEqual(d["focus"]["total"]["bytes"], 36000)
        self.assertEqual(d["matrix"]["rows"][0]["key"], "10.5.50.20")
        d = self.client.get("/analytics/api/drill?range=1h&path=voucher:K7Q2&by=service").json()
        self.assertEqual(d["columns"][-1]["by"], "service")
        d = self.client.get("/analytics/api/drill?range=1h").json()
        self.assertEqual(d["columns"][0]["by"], "country")
        self.assertTrue(d["focus"]["sentence"].startswith("Everyone used 54.0 KB in the last hour"))
        d = self.client.get("/analytics/api/drill?range=1h&path=country:US;voucher:@ama").json()
        self.assertTrue(d["focus"]["sentence"].startswith("Ama Jallow used 9.0 KB with United States in the last hour"))

    def test_pages_and_csv(self):
        r = self.client.get("/analytics/explore/?view=drill&range=1h&path=country:US")
        self.assertContains(r, 'data-drill')
        self.assertContains(r, "ehs-drill.js")
        self.assertContains(self.client.get("/analytics/explore/?dim=voucher&range=1h"), "K7Q2")
        rows = list(csv.reader(io.StringIO(self.client.get(
            "/analytics/explore/?range=1h&path=country:US&by=voucher&format=csv").content.decode())))
        self.assertEqual(rows[0][:3], ["inside", "Vouchers", "name"])
        self.assertEqual(rows[1][:5], ["country=US", "K7Q2", "K7Q2", "1 Day · " + self.v.get_status_display().lower(), "36000"])
        self.assertIn("filename=\"traffic-voucher-in-US-1h.csv\"", self.client.get(
            "/analytics/explore/?range=1h&path=country:US&by=voucher&format=csv")["Content-Disposition"])

    def test_closed_when_the_module_is_off(self):
        module(False)
        self.assertEqual(self.client.get("/analytics/api/drill?range=1h").status_code, 404)
