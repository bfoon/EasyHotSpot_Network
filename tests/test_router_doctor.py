"""Router Doctor (apps/mikrotik/services/router_doctor.py): TapTap K as it was on 18 Dec 2026, broken in every way
that day found, examined — found, fixed where safe, lifeboats, watch-only left alone."""
import copy
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import router_doctor as rd


class Res:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def rows(self):
        return self.db.setdefault(self.path, [])

    def get(self, **q):
        return [dict(r) for r in self.rows() if all(r.get(k) == v for k, v in q.items())]

    def add(self, **kw):
        rows = self.rows()
        rid = f"*{len(rows) + 0x100:X}"
        row = {"id": rid, **kw}
        before = kw.get("place-before")
        if before:
            row.pop("place-before")
            i = next((n for n, r in enumerate(rows) if r.get("id") == before), len(rows))
            rows.insert(i, row)
        else:
            rows.append(row)
        return rid

    def set(self, id=None, **kw):
        for r in self.rows():
            if id is None or r.get("id") == id:
                r.update(kw)

    def remove(self, id):
        self.db[self.path] = [r for r in self.rows() if r.get("id") != id]

    def call(self, cmd, args=None):
        self.db.setdefault("calls", []).append((self.path, cmd, args))
        if cmd == "monitor":
            return [{"rate": "1Gbps"}]
        return []


class Conn:
    def __init__(self, db):
        self.db = db

    def get_resource(self, path):
        return Res(self.db, path)


def broken():
    """TapTap K that morning."""
    return {
        "/ip/hotspot": [{"id": "*1", "name": "hotspot1", "interface": "bridge-hotspot", "profile": "hs-profile",
                         "disabled": "false"}],
        "/ip/hotspot/profile": [{"id": "*2", "name": "hs-profile", "dns-name": "login.wifi", "use-radius": "true"}],
        "/ip/address": [{"id": "*3", "address": "172.16.0.1/16", "interface": "bridge-hotspot"},
                        {"id": "*4", "address": "10.10.10.1/29", "interface": "ether5"}],
        "/ip/service": [{"id": "*5", "name": "www", "port": "80", "available-from": "192.168.88.0/24",
                         "disabled": "false"}],
        "/ip/dns": [{"allow-remote-requests": "false", "servers": "", "dynamic-servers": "192.168.1.1"}],
        "/ip/dns/static": [{"id": "*6", "name": "login.wifi", "address": "10.10.10.2"}],
        "/ip/dhcp-server": [{"id": "*7", "name": "hs-dhcp", "interface": "bridge-hotspot", "address-pool": "hs-pool",
                             "disabled": "true"}],
        "/ip/dhcp-relay": [{"id": "*8", "name": "ehs-relay", "interface": "bridge-hotspot", "dhcp-server": "10.10.10.2",
                            "disabled": "false"}],
        "/ip/firewall/mangle": [
            {"id": "*9", "chain": "prerouting", "in-interface": "bridge-hotspot", "action": "mark-connection",
             "per-connection-classifier": "both-addresses:2/0", "new-connection-mark": "isp1-conn",
             "comment": "EHS-LB customers half 1"},
            {"id": "*A", "chain": "prerouting", "in-interface-list": "!EHS-WAN", "action": "mark-routing",
             "new-routing-mark": "to-isp1", "comment": "EHS-LB out ISP1"}],
        "/ip/firewall/nat": [{"id": "*B", "chain": "srcnat", "out-interface": "ether1", "action": "masquerade"}],
        "/ip/firewall/filter": [{"id": "*C", "chain": "forward", "action": "fasttrack-connection"}],
        "/ip/route": [
            {"id": "*D", "dst-address": "0.0.0.0/0", "gateway": "192.168.1.1", "distance": "1",
             "immediate-gw": "192.168.1.1%ether1", "routing-table": "main"},
            {"id": "*E", "dst-address": "0.0.0.0/0", "gateway": "192.168.0.1", "distance": "1",
             "immediate-gw": "192.168.0.1%ether3", "routing-table": "main"}],
        "/interface": [], "/interface/list/member": [], "/interface/bridge/port": [
            {"id": "*F", "interface": "ether2", "bridge": "bridge-hotspot"}],
        "/interface/wifi": [{"id": "*10", "name": "wifi1", "default-name": "wifi1", "disabled": "false"},
                            {"id": "*11", "name": "wifi2", "default-name": "wifi2", "disabled": "false"}],
        "/ip/hotspot/walled-garden": [], "/system/script": [],
    }


class RouterDoctorTests(TestCase):
    def setUp(self):
        from apps.core.models import Module
        from apps.core.modules import invalidate
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw", box_address="10.10.10.2")
        self.db = broken()
        self.conn = Conn(self.db)
        p = [mock.patch("apps.mikrotik.services.portal_doctor.ping", return_value=("1.1.1.1", 3)),
             mock.patch("apps.mikrotik.services.portal_doctor.evaluate", return_value="142.250.1.1"),
             mock.patch("apps.mikrotik.services.dhcp_watch.scan", return_value={"rogues": [], "guarded": []}),
             mock.patch("apps.mikrotik.services.box_dhcp.disable")]
        self.mocks = [x.start() for x in p]
        for x in p:
            self.addCleanup(x.stop)

    def run_(self, policy, box=None, symptoms=None):
        return rd.examine(self.mt, symptoms=symptoms, policy=policy, conn=self.conn,
                          box_state=box or {"dhcp": False, "radius": False})

    def keys(self, rep, level):
        return {f["key"] for f in rep["findings"] if f["level"] == level}

    def test_looking_finds_every_problem_of_that_day_and_changes_nothing(self):
        before = copy.deepcopy({k: v for k, v in self.db.items() if k.startswith("/")})
        rep = self.run_("none")
        after = {k: self.db[k] for k in before}
        fails = self.keys(rep, "fail")
        for k in ("www", "mangle", "loginname", "dns-remote", "dhcp-relay", "nat:ether3", "radius"):
            self.assertIn(k, fails, rep["findings"])
        self.assertIn("guard:192.168.0.1", self.keys(rep, "warn"))            # lines used even when they stop answering
        self.assertIn("fasttrack", self.keys(rep, "warn"))
        self.assertIn("wifi", self.keys(rep, "info"))
        self.assertEqual(after, before)
        self.assertEqual(rep["fixed"], 0)
        self.assertIn("problem", rep["verdict"])

    def test_safe_fixes_cure_the_captive_page_and_the_lines(self):
        rep = self.run_("safe")
        db = self.db
        self.assertIn("172.16.0.0/16", db["/ip/service"][0]["available-from"])
        shield = db["/ip/firewall/mangle"][0]
        self.assertEqual((shield["hotspot"], shield["action"], shield["in-interface"]), ("!auth", "accept", "bridge-hotspot"))
        self.assertEqual(db["/ip/dns/static"], [])
        self.assertEqual(db["/ip/dns"][0]["allow-remote-requests"], "yes")
        self.assertTrue(all(r.get("check-gateway") == "ping" for r in db["/ip/route"]))
        self.assertTrue(any(r.get("out-interface") == "ether3" and r["action"] == "masquerade" for r in db["/ip/firewall/nat"]))
        self.mocks[3].assert_called_once()                                      # DHCP lifeboat: the router again
        self.assertNotIn("disabled", db["/ip/firewall/filter"][0])              # fasttrack: not a safe fix
        self.assertEqual(db["/ip/hotspot/profile"][0]["use-radius"], "true")    # RADIUS: not after one look
        self.assertGreaterEqual(rep["fixed"], 7)
        again = self.run_("safe")
        self.assertNotIn("mangle", self.keys(again, "fail"))                    # the shield is seen, not added twice
        self.assertEqual(sum(1 for r in db["/ip/firewall/mangle"] if r.get("comment") == rd.SHIELD), 1)
        self.mt.refresh_from_db()
        self.assertTrue(self.mt.setup["doctor"]["log"])

    def test_radius_lifeboat_and_back(self):
        self.run_("safe", symptoms=["login"])
        self.assertEqual(self.db["/ip/hotspot/profile"][0]["use-radius"], "true")
        self.mt.refresh_from_db()
        st = self.mt.setup["doctor"]
        st["radius_down_since"] = time.time() - 900
        MikroTik.objects.filter(pk=self.mt.pk).update(setup={**self.mt.setup, "doctor": st})
        self.mt.refresh_from_db()
        rep = self.run_("safe", symptoms=["login"])
        self.assertEqual(self.db["/ip/hotspot/profile"][0]["use-radius"], "no")
        self.assertTrue(any(f.get("fixed") for f in rep["findings"]))
        self.mt.refresh_from_db()
        rep = self.run_("safe", box={"dhcp": True, "radius": True}, symptoms=["login"])
        self.assertEqual(self.db["/ip/hotspot/profile"][0]["use-radius"], "yes")
        self.mt.refresh_from_db()
        self.assertNotIn("radius_lifeboat", self.mt.setup["doctor"])

    def test_watch_only_routers_are_never_changed(self):
        self.mt.mode = "monitor"
        self.mt.save()
        before = copy.deepcopy({k: v for k, v in self.db.items() if k.startswith("/")})
        rep = self.run_("all")
        self.assertEqual(rep["fixed"], 0)
        self.assertTrue(rep["watch_only"])
        self.assertEqual({k: self.db[k] for k in before}, before)

    def test_a_dead_line_and_a_line_without_internet(self):
        def ping(c, host, count=3):
            return (host, 0 if host == "192.168.0.1" else 3)
        self.db["/ip/route"].append({"id": "*20", "dst-address": "0.0.0.0/0", "gateway": "192.168.1.1", "distance": "1",
                                     "routing-table": "to-isp1"})
        with mock.patch("apps.mikrotik.services.portal_doctor.ping", side_effect=ping), \
                mock.patch("apps.mikrotik.services.portal_doctor.evaluate", return_value="0"):
            rep = self.run_("none", symptoms=["internet"])
        titles = {f["key"]: f["title"] for f in rep["findings"] if f["level"] == "fail"}
        self.assertIn("doesn't answer", titles["line:192.168.0.1"])
        self.assertIn("no internet behind it", titles["line:192.168.1.1"])
        self.assertIn("resolve", titles)                                       # evaluate "0" is no name either

    def test_sweep_respects_self_healing_and_tells_the_timeline(self):
        from apps.healing.models import HealSettings
        from apps.healing.routers import heal_for
        rh = heal_for(self.mt)
        rh.mode = "off"
        rh.save()
        seen = {}
        real = rd.examine

        def fake(mt, symptoms=None, policy="safe", conn=None, box_state=None):
            seen["policy"] = policy
            return real(mt, policy=policy, conn=self.conn, box_state={"dhcp": False, "radius": False})
        with mock.patch.object(rd, "examine", side_effect=fake), mock.patch.object(rd, "box_health", return_value={}):
            out = rd.sweep()
        self.assertEqual(seen["policy"], "none")
        self.assertIn("TapTap K", out)
        log = HealSettings.get().router_log
        self.assertTrue(any(e["kind"] == "doctor" for e in log))

    def test_page_and_cli(self):
        u = get_user_model().objects.create_superuser("admin", "", "pw-123456")
        self.client.force_login(u)
        self.run_("none")
        r = self.client.get(f"/mikrotik/{self.mt.pk}/doctor/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Router Doctor")
        self.assertContains(r, "Troubleshooting guide")
        call_command("ehs", "router-doctor", "--guide")


class TwoManagersTests(RouterDoctorTests):
    def test_taptap_and_an_old_voucher_guard_fighting_is_found(self):
        self.db["/system/scheduler"] = [{"id": "*s", "name": "taptap-link", "disabled": "false"}]
        MikroTik.objects.filter(pk=self.mt.pk).update(setup={"voucher_guard": {"at": "x", "removed": 5}})
        self.mt.refresh_from_db()
        rep = self.run_("none", symptoms=["login"])
        self.assertIn("two-managers", self.keys(rep, "fail"))
        MikroTik.objects.filter(pk=self.mt.pk).update(setup={"voucher_guard": {"other_manager": "TapTap Link"}})
        self.mt.refresh_from_db()
        rep = self.run_("none", symptoms=["login"])
        self.assertIn("two-managers", self.keys(rep, "ok"))


class DoctorPageTests(TestCase):
    """The page: a picture of every place, what needs the owner first, a fix straight from a finding."""

    def setUp(self):
        RouterDoctorTests.setUp(self)
        u = get_user_model().objects.create_superuser("admin", "", "pw-123456")
        self.client.force_login(u)
        self.url = f"/mikrotik/{self.mt.pk}/doctor/"

    def run_(self, policy, symptoms=None):
        return RouterDoctorTests.run_(self, policy, symptoms=symptoms)

    def post(self, **data):
        seen = {}
        real = rd.examine

        def fake(mt, symptoms=None, policy="safe", conn=None, box_state=None):
            seen.update(symptoms=symptoms, policy=policy)
            return real(mt, symptoms=symptoms, policy=policy, conn=self.conn, box_state={"dhcp": True, "radius": True})
        with mock.patch.object(rd, "examine", side_effect=fake):
            r = self.client.post(self.url, data)
        self.assertEqual(r.status_code, 302)
        return seen

    def test_a_place_keeps_its_results_when_another_is_tested(self):
        self.run_("none")
        self.mt.refresh_from_db()
        places = self.mt.setup["doctor"]["areas"]
        self.assertEqual(set(places), set(rd.AREAS))
        before = places["internet"]["findings"]
        self.run_("none", symptoms=["captive"])
        self.mt.refresh_from_db()
        places = self.mt.setup["doctor"]["areas"]
        self.assertEqual(places["internet"]["findings"], before)          # not tested again, still in view
        self.assertEqual(self.mt.setup["doctor"]["last"]["symptoms"], ["captive"])

    def test_the_page_puts_what_needs_the_owner_first(self):
        self.run_("none")
        r = self.client.get(self.url)
        self.assertContains(r, "problems stop customers")
        self.assertContains(r, "What needs you")
        self.assertContains(r, 'class="rd-place t-fail"')
        self.assertContains(r, 'name="run" value="fix:captive"')         # a safe fix, from its finding
        self.assertContains(r, 'name="run" value="all:internet"')        # fasttrack: asks first
        self.assertContains(r, "This fix changes how TapTap K works")
        pic = r.context["pic"]
        levels = [f["level"] for f in pic["needs"]]
        self.assertEqual(levels, sorted(levels, key=["fail", "warn", "info"].index))
        self.assertEqual(pic["counts"]["fail"], sum(1 for f in pic["needs"] if f["level"] == "fail"))

    def test_a_fix_from_a_finding_tests_only_that_place(self):
        self.run_("none")
        self.mt.refresh_from_db()
        st = self.mt.setup["doctor"]
        for p in st["areas"].values():
            p["at"] -= 3600                                                # the full examination was an hour ago
        MikroTik.objects.filter(pk=self.mt.pk).update(setup={**self.mt.setup, "doctor": st})
        seen = self.post(run="fix:captive", symptom=["internet"])
        self.assertEqual(seen, {"symptoms": ["captive"], "policy": "safe"})
        r = self.client.get(self.url)
        self.assertContains(r, "Put right")
        self.assertContains(r, "www also allowed from 172.16.0.0/16")
        self.assertEqual(r.context["pic"]["areas"][2]["key"], "internet")
        self.assertTrue(r.context["pic"]["areas"][2]["stale"])            # from the earlier, full examination
        self.assertEqual(self.post(run="look:wifi"), {"symptoms": ["wifi"], "policy": "none"})
        self.assertEqual(self.post(policy="all", symptom=["login", "nope"]), {"symptoms": ["login"], "policy": "all"})

    def test_watch_only_offers_testing_only(self):
        MikroTik.objects.filter(pk=self.mt.pk).update(mode="monitor")
        self.mt.refresh_from_db()
        self.run_("none")
        r = self.client.get(self.url)
        self.assertContains(r, "Watch only")
        self.assertNotContains(r, 'value="fix:')
        self.assertNotContains(r, 'value="all:')
        self.assertNotContains(r, "Test and fix everything")
        self.assertContains(r, 'name="run" value="look:captive"')

    def test_before_any_examination(self):
        r = self.client.get(self.url)
        self.assertContains(r, "Not examined yet")
        self.assertContains(r, "not tested yet")
        self.assertNotContains(r, "What needs you")

    def test_an_examination_from_before_the_places(self):
        rep = self.run_("none")
        MikroTik.objects.filter(pk=self.mt.pk).update(setup={"doctor": {"last": rep}})
        r = self.client.get(self.url)
        self.assertContains(r, "What needs you")
        self.assertEqual(r.context["pic"]["tested"], len(rd.AREAS))
