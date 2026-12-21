"""Shield › Country blocking: the firewall table (engine/geoblock.py), the agent that loads it (agent/geoblock.py), the
rules, exceptions, schedules, counters and impact (apps/security/services/geoblock.py), the web cache, and the page."""
import datetime
import ipaddress
import json
import os
import random
import shutil
import subprocess
import tempfile
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from agent.core import Agent, RecordingRunner
from apps.analytics import collect, geo
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.security.models import CountryBlock, GeoSettings, SecurityEvent, SecuritySettings
from apps.security.services import geoblock as gb
from engine import geoblock as eng

CAN_NFT = bool(shutil.which("nft")) and hasattr(os, "geteuid") and os.geteuid() == 0


def an_ip(cc, seed=1):
    r = random.Random(seed)
    a, b = r.choice(geo.ranges(cc))
    return str(ipaddress.IPv4Address(r.randint(a, b)))


SPEC = {"on": True, "allow": ["41.223.12.9", "203.0.113.0/24", "not an address", "2001:db8::1"],
        "open": [["udp", 51821], ["tcp", "x"]], "hs_ifaces": ["br-hs"],
        "rules": [{"cc": "CN", "in": True}, {"cc": "RU", "in": True, "out": True, "watch": True, "days": [5, 6],
                   "start": "22:00", "end": "06:00"},
                  {"cc": "US", "out": True, "hs_only": True, "start": "08:00", "end": "17:00"},
                  {"cc": "zz", "in": True}, {"cc": "FR"}],
        "only": {"ccs": ["GM", "SN"], "watch": False}}


class RangesTests(TestCase):
    def test_every_range_is_its_country(self):
        for cc in ("GM", "NG", "CN"):
            rs = geo.ranges(cc)
            self.assertTrue(rs)
            self.assertTrue(all(a <= b for a, b in rs))
            self.assertTrue(all(rs[i][1] + 1 < rs[i + 1][0] for i in range(len(rs) - 1)))   # merged, apart
            for a, b in random.Random(4).sample(rs, min(60, len(rs))):
                for x in (a, b):
                    self.assertEqual(geo.country(str(ipaddress.IPv4Address(x))), cc)
        self.assertEqual(geo.ranges("ZZ"), ())


class RenderTests(TestCase):
    def test_the_table(self):
        s = eng.render(SPEC)
        self.assertTrue(s.startswith("table inet ehs_geo\ndelete table inet ehs_geo\ntable inet ehs_geo {"))
        lines = [ln.strip() for ln in s.splitlines() if not ln.strip().startswith("set c_") and not ln.strip().startswith("set only")]
        body = "\n".join(lines)
        self.assertIn("ct state != new return", body)                       # answers to what the box opened pass
        self.assertIn('ip saddr @c_cn counter drop comment "geo:CN:in"', body)
        self.assertIn('ip saddr @c_ru meta day { "Saturday", "Sunday" } meta hour != "06:00"-"22:00" counter comment "geo:RU:in"', body)
        self.assertIn('ip daddr @c_ru meta day { "Saturday", "Sunday" } meta hour != "06:00"-"22:00" counter comment "geo:RU:out"', body)
        self.assertIn('iifname { "br-hs" } ip daddr @c_us meta hour "08:00"-"17:00" counter reject with icmpx admin-prohibited comment "geo:US:out"', body)
        self.assertIn('ip saddr != @only counter drop comment "geo:*:only"', body)
        self.assertIn('udp dport { 51821 } return comment "geo: open to every country"', body)
        self.assertNotIn("tcp dport", body)
        self.assertNotIn("c_zz", s)
        self.assertNotIn("c_fr", s)                                          # nothing ticked: no rule
        allow = next(ln for ln in lines if ln.startswith("set allow"))
        for a in ("10.0.0.0/8", "192.168.0.0/16", "100.64.0.0/10", "41.223.12.9", "203.0.113.0/24"):
            self.assertIn(a, allow)
        self.assertNotIn("2001:db8", allow)
        self.assertIn("type filter hook prerouting priority -170", s)
        self.assertIn("type filter hook forward priority -5", s)
        # hotspot customers only, and no hotspot: no rule rather than every customer
        s2 = eng.render({"on": True, "rules": [{"cc": "US", "out": True, "hs_only": True}]})
        self.assertNotIn("geo:US:out", s2)
        # off, or nothing to block: the table is taken away
        self.assertEqual(eng.render({**SPEC, "on": False}), "table inet ehs_geo\ndelete table inet ehs_geo\n")
        self.assertEqual(eng.render({"on": True, "rules": []}), "table inet ehs_geo\ndelete table inet ehs_geo\n")

    @skipUnless(CAN_NFT, "needs nft and root")
    def test_nft_takes_it(self):
        with tempfile.NamedTemporaryFile("w", suffix=".nft", delete=False) as f:
            f.write(eng.render(SPEC))
        try:
            r = subprocess.run(["nft", "-c", "-f", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        self.assertEqual(r.returncode, 0, r.stderr[:500])

    def test_counters(self):
        doc = json.dumps({"nftables": [{"metainfo": {}}, {"chain": {"name": "knock"}},
                                       {"rule": {"comment": "geo:CN:in", "expr": [{"match": {}}, {"counter": {"packets": 41, "bytes": 2400}}, {"drop": None}]}},
                                       {"rule": {"comment": "geo:*:only", "expr": [{"counter": {"packets": 3, "bytes": 1}}]}},
                                       {"rule": {"expr": [{"return": None}]}}]})
        self.assertEqual(eng.counters([doc, "not json"]), {"CN:in": 41, "*:only": 3})


class AgentTests(TestCase):
    def setUp(self):
        self.agent = Agent(runner=RecordingRunner(), state_file="/dev/null")

    def test_loads_once_then_only_the_allow_list(self):
        r = self.agent.cmd_geo_apply(SPEC)
        self.assertTrue(r["changed"])
        self.assertTrue(any(c.startswith("nft -f -") for c in self.agent.runner.commands))
        n = len(self.agent.runner.commands)
        self.assertFalse(self.agent.cmd_geo_apply(SPEC)["changed"])           # the same: nothing reloaded
        self.assertFalse(any(c.startswith("nft -f -") for c in self.agent.runner.commands[n:]))
        with mock.patch.object(self.agent.runner, "run", wraps=self.agent.runner.run) as run:
            self.agent.cmd_geo_apply({**SPEC, "allow": ["198.51.100.7"]})
            scripts = [c.kwargs.get("input_text") for c in run.call_args_list if c.kwargs.get("input_text")]
        self.assertEqual(len(scripts), 1)
        self.assertTrue(scripts[0].startswith("flush set inet ehs_geo allow"))   # never the big country sets again
        self.assertIn("198.51.100.7", scripts[0])
        self.assertEqual(self.agent.state["geo"]["spec"]["allow"], ["198.51.100.7"])
        with mock.patch.object(self.agent.runner, "run", wraps=self.agent.runner.run) as run:
            self.agent._restore_geo()                                        # at start: everything again
            scripts = [c.kwargs.get("input_text") for c in run.call_args_list if c.kwargs.get("input_text")]
        self.assertTrue(scripts and scripts[0].startswith("table inet ehs_geo"))
        self.assertIn("set c_cn", scripts[0])
        self.assertEqual(self.agent.cmd_geo_status()["counters"], {})

    def test_a_refused_table_says_why(self):
        with mock.patch.object(self.agent.runner, "run", side_effect=lambda cmd, **k: (1, "", "Error: syntax") if cmd == "nft -f -" else (0, "", "")):
            with self.assertRaisesRegex(RuntimeError, "country blocks not loaded: Error: syntax"):
                self.agent.cmd_geo_apply(SPEC, force=True)


class Fixture(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("security", "analytics"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.now = timezone.now()
        self.calls = []

        def agent(cmd, timeout=30, **kw):
            self.calls.append((cmd, kw))
            if cmd == "geo_status":
                return self.status
            return {"changed": True}
        self.status = {"loaded": True, "counters": {}, "at": 1}
        p = mock.patch("agent.client.call", side_effect=agent)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch("apps.security.services.response.taptap_ips", return_value=["185.167.96.175"])
        p2.start()
        self.addCleanup(p2.stop)
        p3 = mock.patch("apps.security.services.geoblock.home_cc", return_value="GM")
        p3.start()
        self.addCleanup(p3.stop)

    def spec_sent(self):
        return [kw["spec"] for cmd, kw in self.calls if cmd == "geo_apply"][-1]

    def traffic(self):
        """7 days: China knocks a lot and no customer goes there; the US is where customers go; Gambia both."""
        agg = collect.Aggregate()
        for i in range(30):
            agg.flow("in", "41.223.12.9", an_ip("CN", i), "tcp", 22, 0, 120, 2, 1)
        for i in range(5):
            agg.flow("in", "41.223.12.9", an_ip("US", i), "tcp", 3389, 0, 120, 2, 1)
        agg.flow("out", "10.5.0.20", an_ip("US"), "tcp", 443, 1000, 900_000, who="K7Q2")
        agg.flow("out", "10.5.0.21", an_ip("GM"), "tcp", 443, 100, 99_000, who="-")
        collect.store("box", agg, self.now - datetime.timedelta(minutes=3))
        for i in range(4):
            SecurityEvent.objects.create(source="ids", severity=2, signature="SSH brute force", src_ip=an_ip("CN", 50 + i))


class ServiceTests(Fixture):
    def test_what_is_never_blocked(self):
        from apps.mikrotik.models import MikroTik
        from apps.network.models import WanLink
        from apps.security.services.response import note_admin_ip
        note_admin_ip("196.46.1.10")
        note_admin_ip("192.168.1.20")                                       # private: always allowed anyway
        ss = SecuritySettings.get()
        ss.whitelist = "102.0.0.0/16"
        ss.save()
        g = GeoSettings.get()
        g.allow = "102.89.1.7  # my office\n\n154.0.0.0/16\nnonsense\n10.9.9.9"
        g.save()
        MikroTik.objects.create(name="Shop", host="154.16.2.9", radius_secret="s")
        WanLink.objects.create(name="fibre", iface="eth0", gateway="41.223.12.1", address="41.223.12.9/24")
        ex = {e["addr"]: e["why"] for e in gb.exceptions(you="197.0.0.1")}
        self.assertEqual(ex["197.0.0.1"], "you, signed in now")
        self.assertEqual(ex["196.46.1.10"], "an administrator signed in from here lately")
        self.assertEqual(ex["102.89.1.7"], "you added it")
        self.assertEqual(ex["154.0.0.0/16"], "you added it")
        self.assertNotIn("10.9.9.9", ex)                                     # private: always in anyway
        self.assertEqual(ex["102.0.0.0/16"], "in the Shield whitelist")
        self.assertEqual(ex["185.167.96.175"], "TapTap (updates, Link, check-ins)")
        self.assertEqual(ex["154.16.2.9"], "the MikroTik Shop")
        self.assertEqual(ex["41.223.12.1"], "the gateway of the line fibre")
        self.assertNotIn("192.168.1.20", ex)

    def test_spec_follows_the_blocks(self):
        from apps.network.models import Network
        Network.objects.create(name="Market", iface="br-hs", cidr="10.5.0.1/24", zone="hotspot")
        CountryBlock.objects.create(cc="CN")
        CountryBlock.objects.create(cc="US", knocks=False, going=True, who="hotspot", days=[0, 1], start="08:00", end="17:00")
        CountryBlock.objects.create(cc="RU", mode="watch", until=self.now - datetime.timedelta(minutes=1))   # over
        g = GeoSettings.get()
        g.only_on, g.only, g.only_mode = True, ["GM", "SN"], "block"
        g.save()
        sp = gb.spec(now=self.now)
        self.assertTrue(sp["on"])
        self.assertEqual([r["cc"] for r in sp["rules"]], ["CN", "US"])
        self.assertEqual(sp["rules"][1], {"cc": "US", "in": False, "out": True, "watch": False, "hs_only": True,
                                          "days": [0, 1], "start": "08:00", "end": "17:00"})
        self.assertEqual(sp["only"], {"ccs": ["GM", "SN"], "watch": False})
        self.assertEqual(sp["hs_ifaces"], ["br-hs"])
        g.paused = True
        g.save()
        self.assertFalse(gb.spec()["on"])
        g.paused = False
        g.save()
        Module.objects.filter(key="security").update(enabled=False)
        invalidate()
        self.assertFalse(gb.spec()["on"])                                    # Shield off: nothing blocked

    def test_tick_ends_timed_blocks_and_counts(self):
        CountryBlock.objects.create(cc="CN")
        CountryBlock.objects.create(cc="RU", until=self.now - datetime.timedelta(seconds=5))
        g = GeoSettings.get()
        g.only_on, g.only = True, ["GM"]
        g.save()
        self.status = {"loaded": True, "counters": {"CN:in": 40, "*:only": 7}, "at": 1}
        r = gb.tick(self.now)
        self.assertEqual(r["ended"], ["RU"])
        self.assertFalse(CountryBlock.objects.filter(cc="RU").exists())
        self.assertEqual(CountryBlock.objects.get(cc="CN").stopped_in, 40)
        self.status = {"loaded": True, "counters": {"CN:in": 55, "*:only": 7}, "at": 1}
        gb.tick(self.now)
        self.assertEqual(CountryBlock.objects.get(cc="CN").stopped_in, 55)        # only what is new
        self.status = {"loaded": True, "counters": {"CN:in": 4}, "at": 2}          # reloaded: counting from 0
        gb.tick(self.now)
        self.assertEqual(CountryBlock.objects.get(cc="CN").stopped_in, 59)
        self.assertEqual(GeoSettings.get().stopped_only, 7)
        self.assertEqual([r["cc"] for r in self.spec_sent()["rules"]], ["CN"])

    def test_impact_and_suggestions(self):
        self.traffic()
        cn = gb.impact("CN", now=self.now)
        self.assertEqual((cn["knocks"], cn["attacks"], cn["bytes"]), (30, 4, 0))
        self.assertEqual(cn["knock_share"], round(100 * 30 / 35, 1))
        self.assertEqual(cn["tone"], "good")
        us = gb.impact("US", now=self.now)
        self.assertEqual(us["bytes"], 901_000)
        self.assertEqual(us["vouchers"], 1)
        self.assertEqual(us["devices"], 1)
        self.assertEqual(us["services"][0]["name"], "Web (secure)")
        self.assertEqual(us["tone"], "bad")
        self.assertIn("Careful: 90% of your customers' traffic goes there — mostly Web (secure), for 1 voucher", us["verdict"])
        gm = gb.impact("GM", now=self.now)
        self.assertTrue(gm["home"])
        self.assertIn("the box's own country", gm["verdict"])
        cache.clear()
        self.assertEqual([s["cc"] for s in gb.suggestions(now=self.now)], ["CN"])      # not the US: customers go there
        CountryBlock.objects.create(cc="CN")
        self.assertEqual(gb.suggestions(now=self.now), [])

    def test_schedules_and_the_web_cache(self):
        b = CountryBlock(cc="CN", going=True, start="22:00", end="06:00", days=[5])
        sat_night = timezone.make_aware(datetime.datetime(2026, 12, 26, 23, 30))       # a Saturday
        self.assertTrue(gb.active(b, sat_night))
        self.assertTrue(gb.active(b, sat_night.replace(hour=5, minute=59)))
        self.assertFalse(gb.active(b, sat_night.replace(hour=12)))
        self.assertFalse(gb.active(b, sat_night + datetime.timedelta(days=1)))         # Sunday
        CountryBlock.objects.create(cc="CN", knocks=False, going=True)
        CountryBlock.objects.create(cc="RU", going=True, mode="watch")
        CountryBlock.objects.create(cc="US", going=False)
        CountryBlock.objects.create(cc="FR", going=True, who="hotspot")
        self.assertEqual(gb.proxy_rules(), {"CN": {"hs_only": False}, "FR": {"hs_only": True}})
        from apps.proxy.engine.server import Engine
        e = Engine()
        e.geo, e.geo_hs = gb.proxy_rules(), [ipaddress.ip_network("10.5.0.0/24")]
        self.assertEqual(e.geo_refused("192.168.1.5", an_ip("CN")), "CN")
        self.assertEqual(e.geo_refused("192.168.1.5", an_ip("FR")), "")              # not a hotspot customer
        self.assertEqual(e.geo_refused("10.5.0.20", an_ip("FR")), "FR")
        self.assertEqual(e.geo_refused("10.5.0.20", an_ip("RU")), "")                # watched: never refused
        self.assertIn("Sites in China are blocked", e._country_page("example.cn", "CN"))


class PageTests(Fixture):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)

    def post(self, **data):
        return self.client.post("/security/countries/", data, follow=True, REMOTE_ADDR="196.46.1.11")

    def test_the_page(self):
        self.traffic()
        r = self.client.get("/security/countries/?cc=CN")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Country blocking")
        self.assertContains(r, 'id="gb-data"')
        self.assertContains(r, "ehs-geoblock.js")
        self.assertContains(r, "Safe to block")                              # the panel for China, with its verdict
        self.assertContains(r, "Countries that only knock")
        self.assertContains(r, 'name="cc" value="CN" checked')
        self.assertContains(r, 'data-live="geo-blocks"')
        r = self.client.get("/security/countries/panel/?cc=US")
        self.assertContains(r, "Careful")
        self.assertContains(r, "Block United States")
        self.assertEqual(self.client.get("/security/countries/impact.json?cc=CN").json()["knocks"], 30)
        self.assertEqual(self.client.get("/security/countries/impact.json?cc=XX").status_code, 400)
        self.assertContains(self.client.get("/security/countries/panel/"), "Pick a country")

    def test_blocking_changing_and_lifting(self):
        r = self.post(action="save", cc="CN", knocks="on", when="always", duration="forever", mode="block", note="ssh")
        self.assertContains(r, "China: its knocks — stopped from now on.")
        b = CountryBlock.objects.get(cc="CN")
        self.assertEqual((b.knocks, b.going, b.mode, b.until, b.note, b.by), (True, False, "block", None, "ssh", "boss"))
        sp = self.spec_sent()
        self.assertEqual(sp["rules"][0]["cc"], "CN")
        self.assertIn("196.46.1.11", sp["allow"])                            # the person changing it stays in
        r = self.post(action="save", cc="CN", knocks="on", going="on", who="hotspot", when="hours", start="22:00",
                      end="06:00", days=["5", "6"], duration="24h", mode="watch")
        self.assertContains(r, "watching — nothing is blocked")
        b.refresh_from_db()
        self.assertEqual((b.going, b.who, b.mode, b.days, b.start, b.end), (True, "hotspot", "watch", [5, 6], "22:00", "06:00"))
        self.assertAlmostEqual((b.until - timezone.now()).total_seconds(), 86400, delta=60)
        self.post(action="save", cc="CN", knocks="on", when="always", duration="keep", mode="block")
        b.refresh_from_db()
        self.assertIsNotNone(b.until)                                        # "as now": the end stays
        self.assertEqual(b.days, [])
        self.assertContains(self.post(action="lift", cc="CN"), "China is open again.")
        self.assertFalse(CountryBlock.objects.exists())
        self.assertEqual(self.spec_sent()["rules"], [])

    def test_what_is_refused(self):
        self.assertContains(self.post(action="save", cc="XX", knocks="on"), "Pick a country first.")
        self.assertContains(self.post(action="save", cc="CN", when="always"), "tick its knocks, customers going there, or both")
        self.assertContains(self.post(action="save", cc="CN", knocks="on", when="hours"), "Pick the hours")
        self.assertContains(self.post(action="save", cc="GM", knocks="on", when="always"), "the country this box is in: tick")
        self.assertFalse(CountryBlock.objects.exists())
        self.post(action="save", cc="GM", knocks="on", when="always", home_ok="on")
        self.assertTrue(CountryBlock.objects.filter(cc="GM").exists())
        with mock.patch("agent.client.call", side_effect=__import__("agent.client", fromlist=["x"]).AgentError("agent unreachable")):
            r = self.post(action="save", cc="CN", knocks="on", when="always")
        self.assertContains(r, "Saved, but the firewall did not take it yet: agent unreachable")
        self.assertEqual(GeoSettings.get().error, "agent unreachable")

    def test_suggested_only_allow_pause(self):
        self.traffic()
        r = self.post(action="suggested", cc=["CN", "GM", "QQ"])
        self.assertContains(r, "Knocks stopped from 1 country: China.")      # never the box's own country this way
        self.assertEqual(list(CountryBlock.objects.values_list("cc", "note")), [("CN", "only knocked")])
        r = self.post(action="only", only=["GM", "SN", "bad"], only_on="on", only_mode="watch")
        self.assertContains(r, "Watching: the counts show the knocks from every other country")
        self.assertEqual(self.spec_sent()["only"], {"ccs": ["GM", "SN"], "watch": True})
        self.post(action="only", only=["GM"], only_on="on", only_mode="block")
        self.assertEqual(self.spec_sent()["only"], {"ccs": ["GM"], "watch": False})
        self.post(action="only", only_mode="block")                          # nothing left: off
        self.assertIsNone(self.spec_sent()["only"])
        self.assertContains(self.post(action="allow", allow="102.89.1.9 # me"), "never blocked")
        self.assertIn("102.89.1.9", self.spec_sent()["allow"])
        self.assertContains(self.post(action="pause"), "paused: nothing is blocked")
        self.assertFalse(self.spec_sent()["on"])
        self.assertContains(self.client.get("/security/countries/"), "Paused — nothing is blocked")
        self.post(action="resume")
        self.assertTrue(self.spec_sent()["on"])

    def test_a_viewer_looks_but_does_not_touch(self):
        viewer = get_user_model().objects.create_user("look", password="pw-look-123")
        UserProfile.objects.update_or_create(user=viewer, defaults={"role": "viewer"})
        self.client.force_login(viewer)
        self.assertEqual(self.client.get("/security/countries/").status_code, 200)
        self.assertEqual(self.client.post("/security/countries/", {"action": "save", "cc": "CN", "knocks": "on"}).status_code, 403)
        self.assertFalse(CountryBlock.objects.exists())

    def test_the_explorer_links_here(self):
        self.traffic()
        d = self.client.get("/analytics/api/drill?range=1h&path=country:US").json()
        self.assertTrue(d["can_block"])
        self.assertIn("/security/countries/?cc=", (__import__("pathlib").Path(__file__).resolve().parent.parent
                                                   / "static/js/ehs-drill.js").read_text())
