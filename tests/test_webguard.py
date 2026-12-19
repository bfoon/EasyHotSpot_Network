"""The box's own pages always answer: the firewall never shuts the admin page off (the admin lifeline), the web
guardian finds why the pages do not answer and repairs it, a freezing box gets its freeze protections by itself, and
every incident goes to TapTap with the check-in."""
import json
import os
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings

from agent import webguard as W
from agent.core import Agent, RecordingRunner
from engine import nft, power

HOUR = 3600
OK = (200, '{"ok": true, "agent": true}')
DOWN = (0, "ConnectionRefusedError: [Errno 111] Connection refused")
HUNG = (0, "TimeoutError: timed out")
BAD_GW = (502, "<html>502 Bad Gateway</html>")


def cfg(lans=(), wan_access=False, admin_seen=(), hotspot=("eth1",)):
    return {"wans": [{"iface": "eth0", "name": "WAN", "enabled": True}],
            "lans": [dict(n) for n in lans], "hotspot": {"ifaces": list(hotspot)},
            "mgmt": {"zones": ["lan", "mgmt"], "ports": [22, 80, 443], "wan_access": wan_access,
                     "allow_from": [], "admin_seen": list(admin_seen)}}


HOTSPOT = {"iface": "eth1", "cidr": "10.5.50.1/24", "zone": "lan", "name": "Hotspot"}
OFFICE = {"iface": "eth2", "cidr": "192.168.88.1/24", "zone": "lan", "name": "Office"}


class LifelineTests(TestCase):
    """An Apply can never shut the admin page off."""

    def test_a_box_whose_only_network_is_a_hotspot_stays_reachable_from_the_network_above_it(self):
        sources, why = nft.lifeline(cfg([HOTSPOT], admin_seen=["192.168.1.20", "10.5.50.7", "8.8.8.8"]))
        self.assertEqual(sources, list(nft.PRIVATE), "the office upstream (private), and nothing public")
        self.assertIn("the network above the box", " ".join(why))
        text = nft.render(cfg([HOTSPOT]))
        self.assertIn("set admin_lifeline { type ipv4_addr; flags interval; auto-merge; elements = { 10.0.0.0/8, "
                      "172.16.0.0/12, 192.168.0.0/16 }; }", text)
        self.assertIn('ip saddr @admin_lifeline tcp dport { 80, 443 } counter accept comment "admin lifeline"', text)

    def test_with_an_office_network_only_where_admins_signed_in(self):
        sources, _ = nft.lifeline(cfg([HOTSPOT, OFFICE], admin_seen=["192.168.1.20", "10.5.50.7", "8.8.8.8"]))
        self.assertEqual(sources, ["192.168.1.20"], "never a hotspot customer's address, never a public one")
        self.assertEqual(nft.lifeline(cfg([HOTSPOT, OFFICE]))[0], [])
        self.assertIn("set admin_lifeline { type ipv4_addr; flags interval; auto-merge; }", nft.render(cfg([HOTSPOT, OFFICE])))
        self.assertEqual(nft.lifeline(cfg([HOTSPOT], wan_access=True))[0], [], "remote management covers it")

    def test_the_rules_pass_nft(self):
        import shutil
        import subprocess
        if not shutil.which("nft") or not shutil.which("unshare"):
            self.skipTest("nft not here")
        with tempfile.NamedTemporaryFile("w", suffix=".nft", delete=False) as fh:
            fh.write(nft.render(cfg([HOTSPOT], admin_seen=["192.168.1.20"])))
        p = subprocess.run(["unshare", "-rn", "nft", "-c", "-f", fh.name], capture_output=True, text=True)
        os.unlink(fh.name)
        if "Operation not permitted" in p.stderr:
            self.skipTest("no user namespaces here")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_apply_says_where_the_admin_page_opens_and_admins_are_remembered(self):
        from apps.core.models import AdminSeen
        from apps.core.services.config_builder import admin_reach, validate_cfg
        c = cfg([HOTSPOT])
        c["hotspot"]["walled_domains"], c["hotspot"]["walled_nets"], c["rules"], c["forwards"] = [], [], [], []
        reach = admin_reach(c)
        self.assertEqual(reach[0], "Hotspot (10.5.50.1/24, hotspot: by the box's address)")
        self.assertIn("lifeline — the network above the box", reach[-1])
        c["lans"][0]["zone"] = "hotspot"
        self.assertNotIn("you could lock yourself out", " ".join(validate_cfg(c)), "the lifeline keeps a way in")
        AdminSeen.note("192.168.1.20")
        AdminSeen.note("not an address")
        self.assertEqual(AdminSeen.recent(), ["192.168.1.20"])

    def test_signing_in_remembers_where_from(self):
        from apps.core.models import AdminSeen
        get_user_model().objects.create_superuser("admin", "a@b.c", "Pw-123456789")
        self.client.post("/login/", {"username": "admin", "password": "Pw-123456789"},
                         REMOTE_ADDR="192.168.1.33")
        self.assertIn("192.168.1.33", AdminSeen.recent())


class Box(RecordingRunner):
    """A box the test sets up: services' states, their logs, what holds port 80, whether nginx's settings pass."""

    def __init__(self):
        super().__init__()
        self.units = {"nginx": "active", "ehs-web": "active"}
        self.logs = {}
        self.port80 = 'LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=812,fd=6))'
        self.nginx_ok = True
        self.found = ""
        self.has_lifeline = False
        self.good_ok = True

    def run(self, cmd, input_text=None, timeout=60, check=False):
        super().run(cmd, input_text, timeout, check)
        if cmd.startswith("systemctl show"):
            unit = cmd.split()[-1].removesuffix(".service")
            return 0, f"ActiveState={self.units.get(unit, 'active')}\nSubState=running\n" \
                      f"ActiveEnterTimestampMonotonic=1\n", ""
        if cmd.startswith("journalctl -u"):
            return 0, self.logs.get(cmd.split()[2].removesuffix(".service"), ""), ""
        if cmd.startswith("ss -ltnpH 'sport = :80'"):
            return 0, self.port80, ""
        if cmd.startswith("ss -ltnpH"):
            return 0, "", ""
        if cmd.startswith("nginx -t"):
            return (0, "syntax is ok", "") if self.nginx_ok else (1, "nginx: [emerg] unknown directive", "")
        if cmd.startswith("cp -a ") and cmd.split()[2].endswith("good/easyhotspot.conf"):
            self.nginx_ok = self.good_ok                   # the good copy is back
        if cmd.startswith("cp -a ") and "broken-easyhotspot" not in cmd and "good/" in cmd.split()[2]:
            return 0, "", ""
        if cmd.startswith("find "):
            return 0, self.found, ""
        if cmd.startswith("nft list set inet ehs admin_lifeline"):
            return (0 if self.has_lifeline else 1), "", ""
        if cmd.startswith("nft -a list chain"):
            return 0, "\t\tct state established,related accept # handle 7\n", ""
        return 0, "", ""

    def did(self, text):
        return [c for c in self.commands if text in c]


class GuardianTests(TestCase):
    def setUp(self):
        self.box = Box()
        self.agent = Agent(runner=self.box, state_file="/dev/null")
        self.g = W.Guardian(self.agent)
        self.g.owners_at = time.time()                     # the ownership round is tested on its own
        tmp = Path(tempfile.mkdtemp())
        self.site = tmp / "site.conf"
        self.site.write_text("server { listen 80; }\n")
        self.answers = {"app": OK, "front": OK}
        self.p = [mock.patch.object(W, "RESCUE_DIR", tmp / "rescue"), mock.patch.object(W, "GOOD_DIR", tmp / "good"),
                  mock.patch.object(W, "NGINX_SITE", self.site), mock.patch.object(W, "DATA", tmp),
                  mock.patch.object(W, "probe", lambda addr, *a, **k: self.answers["app" if addr == W.APP else "front"]),
                  mock.patch.object(W.Guardian, "updating", lambda g: False)]
        for p in self.p:
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.tmp = tmp

    def rounds(self, n=1, start=None):
        t = start or time.time()
        for i in range(n):
            st = self.g.tick(now=t + i * 30)
        return st

    def incident(self):
        return self.g.st["incidents"][-1]

    def test_all_well_nothing_done_and_the_good_settings_kept(self):
        st = self.rounds(2)
        self.assertEqual((st["status"], st["incidents"]), ("ok", []))
        self.assertEqual((self.tmp / "good" / "easyhotspot.conf").read_text(), self.site.read_text())
        self.assertFalse(self.box.did("systemctl restart"))
        self.assertIn("reloads by itself", (self.tmp / "rescue" / "ehs-rescue.html").read_text())

    def test_one_bad_look_is_no_trouble_two_are(self):
        self.answers = {"app": DOWN, "front": BAD_GW}
        self.box.units["ehs-web"] = "failed"
        self.rounds(1)
        self.assertFalse(self.box.did("systemctl restart"))
        self.rounds(1, start=time.time() + 30)
        self.assertEqual(len(self.box.did("systemctl restart ehs-web.service")), 1)
        self.assertEqual(self.g.st["status"], "repairing")

    def test_files_it_may_not_write_are_given_back_then_it_restarts_and_the_incident_ends(self):
        self.answers = {"app": DOWN, "front": BAD_GW}
        self.box.units["ehs-web"] = "failed"
        self.box.logs["ehs-web"] = "PermissionError: [Errno 13] Permission denied: '/var/lib/easyhotspot/forge/x'\n"
        self.box.found = f"{self.tmp}/forge/repos/box-config.git/objects/ab\n{self.tmp}/backups/b.tar\n"
        (self.tmp / "forge" / "repos").mkdir(parents=True)
        self.rounds(2)
        inc = self.incident()
        self.assertEqual(inc["cause"], "Files the web pages may not write (made by another user of the box)")
        self.assertTrue(self.box.did("chown -h ehs:ehs"))
        self.assertTrue(self.box.did("chmod -R g+rwX"), "the git repositories shared by the group")
        self.assertEqual([s["what"] for s in inc["steps"]],
                         ["Files given back to the web pages (2 changed)", "The web app started again"])
        page = (self.tmp / "rescue" / "ehs-rescue.html").read_text()
        self.assertIn("Files the web pages may not write", page)
        self.answers = {"app": OK, "front": OK}
        self.box.units["ehs-web"] = "active"
        st = self.rounds(1, start=time.time() + 90)
        self.assertEqual((st["status"], self.incident()["state"]), ("ok", "fixed"))
        self.assertEqual(self.incident()["steps"][-1]["what"], "The pages answer again")
        self.assertFalse(self.incident()["reported"], "TapTap hears it with the next check-in")

    def test_broken_nginx_settings_the_last_good_ones_come_back(self):
        self.rounds(1)                                     # all well: the good copy is kept
        self.site.write_text("server { lisen 80 }\n")
        self.answers = {"app": OK, "front": DOWN}
        self.box.units["nginx"] = "failed"
        self.box.nginx_ok = False
        self.rounds(2, start=time.time() + 30)
        inc = self.incident()
        self.assertEqual(inc["title"], "The web server (nginx) does not show the pages")
        self.assertEqual(inc["cause"], "The web server's settings are broken")
        self.assertTrue(self.box.did(f"cp -a {self.tmp}/good/easyhotspot.conf {self.site}"))
        self.assertTrue(self.box.did(f"cp -a {self.site} {self.tmp}/good/broken-easyhotspot.conf"), "kept aside")
        self.assertEqual([x["what"] for x in inc["steps"]],
                         ["The web server's settings were broken: its last good settings put back (the broken ones "
                          "kept aside)", "nginx started again"])

    def test_settings_a_running_nginx_never_tested_are_never_kept_as_good(self):
        self.box.nginx_ok = False                          # nginx serves its old settings from memory
        self.rounds(1)
        self.assertFalse((self.tmp / "good" / "easyhotspot.conf").exists())

    def test_no_good_copy_either_the_settings_this_version_ships_with(self):
        packaged = self.tmp / "packaged.conf"
        packaged.write_text("server { listen 80; return 302 http://__PORTAL_HOST__/portal/; }\n")
        self.site.write_text("server { lisen 80; return 302 http://wifi.kunda.gm/portal/; }\n")
        self.answers = {"app": OK, "front": DOWN}
        self.box.nginx_ok = False

        def run(cmd, *a, **k):
            out = Box.run(self.box, cmd, *a, **k)
            if cmd.startswith("nginx -t") and "listen 80;" in self.site.read_text():
                return 0, "ok", ""
            return out
        with mock.patch.object(W, "NGINX_PACKAGED", packaged), mock.patch.object(self.box, "run", side_effect=run):
            self.rounds(2)
        self.assertIn("http://wifi.kunda.gm/portal/", self.site.read_text(), "the box's own portal name kept")
        self.assertIn("the settings this version ships with put back", self.incident()["steps"][0]["what"])

    def test_another_web_server_on_port_80_is_stopped(self):
        self.answers = {"app": OK, "front": (403, "Apache")}
        self.box.port80 = 'LISTEN 0 511 *:80 *:* users:(("apache2",pid=901,fd=4))'
        self.rounds(2)
        self.assertEqual(self.incident()["cause"], "Another program (apache2) took port 80")
        self.assertTrue(self.box.did("systemctl disable --now apache2.service"))
        self.assertTrue(self.box.did("systemctl restart nginx.service"))

    def test_the_database_or_redis_down_is_started_again(self):
        self.answers = {"app": (500, "Server Error"), "front": (500, "Server Error")}
        self.box.logs["ehs-web"] = 'django.db.utils.OperationalError: connection to server at "127.0.0.1", port 5432 ' \
                                   'failed: Connection refused\n'
        self.rounds(2)
        self.assertTrue(self.box.did("systemctl restart postgresql.service"))
        self.box.logs["ehs-web"] = "redis.exceptions.ConnectionError: Error 111 connecting to 127.0.0.1:6379.\n"
        self.g.st["incidents"][-1]["state"] = "fixed"
        self.rounds(2, start=time.time() + 300)
        self.assertTrue(self.box.did("systemctl restart redis-server.service"))

    def test_hung_restarted_at_most_three_times_an_hour_then_taptap_is_told(self):
        self.answers = {"app": HUNG, "front": (504, "Gateway Time-out")}
        self.rounds(12)
        self.assertEqual(len(self.box.did("systemctl restart ehs-web.service")), 3)
        inc = self.incident()
        self.assertEqual(inc["cause"], "The web app does not answer (stuck)")
        self.assertEqual(self.g.st["status"], "down")
        self.assertTrue(inc["stuck"])
        self.assertIn("could not repair it by itself", (self.tmp / "rescue" / "ehs-rescue.html").read_text())

    def test_right_after_a_freeze_one_bad_look_is_enough(self):
        self.agent._web_kick = (time.time(), "The box stood still for 50 s")
        self.answers = {"app": DOWN, "front": BAD_GW}
        self.box.units["ehs-web"] = "failed"
        self.rounds(1)
        self.assertEqual(len(self.box.did("systemctl restart ehs-web.service")), 1)
        self.assertEqual(self.incident()["after"], "The box stood still for 50 s")

    def test_nothing_while_an_update_installs(self):
        self.answers = {"app": DOWN, "front": BAD_GW}
        with mock.patch.object(W.Guardian, "updating", lambda g: True):
            self.rounds(4)
        self.assertFalse(self.box.did("systemctl restart"))

    def test_rules_from_before_the_lifeline_get_it_at_once(self):
        old = ('table inet ehs {\n  chain input {\n    iifname "eth1" tcp dport { 22, 80, 443 } accept\n'
               '    iifname "eth1" tcp dport 80 counter redirect to :8880\n'
               '    iifname "eth0" udp dport { 51820 } accept comment "wireguard remote access"\n  }\n}\n')
        self.agent.state["last_bundle"] = {"nft": old}
        self.g.st["admins"] = ["192.168.1.20"]
        self.rounds(1)
        sent = [c for c in self.box.commands if c.startswith("nft -f -")]
        self.assertEqual(len(sent), 1, "added once")
        inc = self.incident()
        self.assertEqual(inc["title"], "The firewall could shut the admin page off")
        self.assertIn("10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16", inc["steps"][0]["what"])
        self.rounds(2, start=time.time() + 30)
        self.assertEqual(len([c for c in self.box.commands if c.startswith("nft -f -")]), 1, "not again")
        self.assertEqual(W.runtime_lifeline(old.replace('"eth1" tcp dport { 22', '"eth2" tcp dport { 22'), []), [],
                         "an office network reaches it: nothing to add")
        self.assertEqual(W.runtime_lifeline(old + ' comment "remote management"', ["192.168.1.20"]), ["192.168.1.20"])
        self.assertEqual(W.runtime_lifeline(old + ' comment "remote management"',
                                            ["10.0.0.1; flush ruleset", "8.8.8.8", "192.168.1.20 }"]), [],
                         "nothing that is not a private address ever reaches nft")

    def test_files_the_console_made_go_back_to_the_web_pages(self):
        self.box.found = f"{self.tmp}/x.json\n/etc/passwd\n"
        self.assertEqual(self.g.fix_owners(), 1, "only inside the box's data folder")
        self.assertTrue(any(f"'{self.tmp}/x.json'" in c for c in self.box.did("chown -h ehs:ehs")))

    def test_the_commands_the_app_uses(self):
        self.agent.state["web"] = {"incidents": [{"id": "web-1", "state": "fixed", "steps": [], "reported": False}]}
        self.agent.cmd_web_reported(ids=["web-1"])
        self.assertTrue(self.agent.state["web"]["incidents"][0]["reported"])
        self.agent.cmd_web_admins(ips=["192.168.1.20"])
        self.assertEqual(self.g.st.get("admins") or self.agent._webguard.st["admins"], ["192.168.1.20"])
        st = self.agent.cmd_web_status()
        self.assertIn("incidents", st)

    def test_the_rescue_page_escapes_what_it_shows(self):
        page = W.render_rescue({"cause": "<script>x</script>", "steps": [{"at": 0, "what": "a & b", "ok": True}]},
                               "repairing")
        self.assertNotIn("<script>x", page)
        self.assertIn("a &amp; b", page)


class FreezeProtectionTests(TestCase):
    """A box that freezes gets the deep-sleep limit whatever its processor's name — by itself."""

    def events(self, *evs):
        d = Path(tempfile.mkdtemp())
        path = d / "health-events.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in evs))
        return path

    def facts(self, path, virt="none", cpu="Intel(R) Celeron(R) N5105", nics=()):
        with mock.patch.object(power, "EVENTS", str(path)):
            ev = power.evidence("/")
        return {"evidence": ev, "virt": virt, "cpu": cpu, "cpu_note": power.cpu_note(cpu), "nics": list(nics),
                "grub": "", "cmdline": "", "has_grub": True, "dropins": {}, "panic": "10", "journal_persistent": True,
                "watchdog_conf": True, "watchdog_live": True, "watchdog_dev": True, "watchdog_name": "",
                "logind": True, "sleep_masked": True, "sleepconf": True, "consoleblank": "0", "usb_autosuspend": "-1",
                "usb_rules": True, "ram_mb": 4000, "swap_mb": 0}

    def test_the_idle_lockup_from_the_owners_box(self):
        now = time.time()
        path = self.events(
            {"at": now - 300, "kind": "lockup", "severity": "critical", "title": "The processor locked up",
             "line": "2026-12-15T10:51:25+00:00 easyhotspot kernel: watchdog: BUG: soft lockup - CPU#1 stuck for 54s! "
                     "[swapper/1:0]"},
            {"at": now - 300, "kind": "stall", "severity": "warning", "title": "The box stood still for 50 s"},
            {"at": now - 60, "kind": "boot", "severity": "critical", "cause": "abrupt",
             "title": "The box stopped suddenly (off for about 2 min)"},
            {"at": now - 40 * 86400, "kind": "lockup", "severity": "critical"})
        f = self.facts(path)
        ev = f["evidence"]
        self.assertEqual((ev["lockups"], ev["idle_lockups"], ev["sudden"]), (1, 1, 1), "older than 30 days: left out")
        rows = {r["key"]: r for r in power.status(f)}
        self.assertIs(rows["cstate"]["ok"], False, "needed now — not 'not needed' for an unknown processor")
        self.assertIn("stuck while idle, the deep-sleep freeze itself", rows["cstate"]["detail"])
        self.assertIs(rows["aspm"]["ok"], False, "it froze and stopped suddenly")
        files, cmds = power.plan(["cstate", "aspm"], f)
        grub = next(iter(v for k, v in files.items() if "grub" in k))
        self.assertIn("intel_idle.max_cstate=1 processor.max_cstate=1 pcie_aspm=off", grub)
        self.assertIn("update-grub >/dev/null 2>&1 || true", cmds)

    def test_a_box_that_never_froze_and_a_virtual_machine_need_nothing(self):
        rows = {r["key"]: r for r in power.status(self.facts(self.events()))}
        self.assertIsNone(rows["cstate"]["ok"])
        path = self.events({"at": time.time(), "kind": "lockup", "severity": "critical",
                            "line": "soft lockup - CPU#0 stuck for 30s! [swapper/0:0]"})
        rows = {r["key"]: r for r in power.status(self.facts(path, virt="kvm"))}
        self.assertIsNone(rows["cstate"]["ok"])
        self.assertIn("Not for a virtual machine", rows["cstate"]["detail"])

    def test_the_box_switches_them_on_by_itself_and_restarts_at_a_quiet_moment(self):
        from agent import heal as H
        from agent.health import Health as HealthWatch
        now = time.time()
        path = self.events({"at": now - 300, "kind": "lockup", "severity": "critical",
                            "line": "watchdog: BUG: soft lockup - CPU#1 stuck for 54s! [swapper/1:0]"},
                           {"at": now - 60, "kind": "boot", "severity": "critical", "cause": "abrupt"})
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        hw = HealthWatch.__new__(HealthWatch)
        hw.agent, hw.events, hw.lock, hw.facts = a, [], __import__("threading").RLock(), None
        f = self.facts(path)
        with mock.patch.object(HealthWatch, "current_facts", lambda self, fresh=False: f), \
                mock.patch("agent.health.EVENTS", Path(tempfile.mkdtemp()) / "e.jsonl"):
            out = hw.keep()
        self.assertIn("cstate", out["on"])
        self.assertIn("aspm", out["on"])
        self.assertEqual(a.state["power"]["restart_for"]["keys"], ["cstate", "aspm"])
        self.assertEqual(hw.events[-1]["kind"], "protect")
        g = H._guard(a)
        with mock.patch("agent.heal.Path.read_text", return_value="BOOT_IMAGE=/vmlinuz ro quiet"):
            rs = g.protections_waiting(now)
        self.assertEqual(rs[0]["level"], "soon", "at a quiet moment, by the owner's rules")
        with mock.patch("agent.heal.Path.read_text", return_value="ro intel_idle.max_cstate=1 processor.max_cstate=1 "
                                                                  "pcie_aspm=off"):
            self.assertEqual(g.protections_waiting(now), [])
        self.assertIsNone(a.state["power"]["restart_for"])
        a.state["power"] = {"off": ["cstate", "aspm"]}                 # its owner switched them off: never again
        hw.events = []
        with mock.patch.object(HealthWatch, "current_facts", lambda self, fresh=False: f), \
                mock.patch("agent.health.EVENTS", Path(tempfile.mkdtemp()) / "e.jsonl"):
            self.assertNotIn("cstate", hw.keep()["on"])


@override_settings(DRY_RUN=True)
class ReportingTests(TransactionTestCase):
    """Incidents and freezes go to TapTap with the check-in; when the box gives up, its owner and TapTap hear it."""

    def setUp(self):
        from agent.client import dry_agent
        cache.clear()
        self.agent = dry_agent()
        now = time.time()
        self.agent.state["web"] = {"incidents": [
            {"id": "web-1", "started": now - 600, "ended": now - 300, "state": "fixed", "reported": False,
             "title": "The admin pages do not answer", "cause": "The disk is full",
             "steps": [{"at": now - 590, "what": "Space made", "ok": True}]},
            {"id": "web-0", "started": now - 30 * 86400, "state": "fixed", "reported": False, "steps": []}],
            "tries": {}}
        self.health = {"events": [
            {"id": "e1", "at": now - 200, "kind": "lockup", "severity": "critical", "title": "The processor locked up",
             "advice": "The kernel itself got stuck.", "line": "soft lockup - CPU#1 stuck for 54s! [swapper/1:0]"},
            {"id": "e2", "at": now - 100, "kind": "stall", "severity": "warning", "title": "The box stood still for 5 s"},
            {"id": "e3", "at": now - 50, "kind": "service", "severity": "critical", "title": "nginx stopped"}]}
        self.addCleanup(self.agent.state.pop, "web", None)

    def test_the_checkin_carries_them_and_marks_them_sent(self):
        from apps.taptap import fleet
        from apps.taptap.models import FleetCheckin
        from tests.test_fleet import AID, FakeTapTap
        tt = FakeTapTap()
        orig = self.agent.handle
        self.agent.handle = lambda req: {"ok": True, "result": self.health} if req.get("cmd") == "health" else orig(req)
        self.addCleanup(setattr, self.agent, "handle", orig)
        with mock.patch.object(fleet, "appliance_id", return_value=AID), \
                mock.patch.object(fleet.requests, "post", side_effect=tt.post), \
                mock.patch.object(fleet, "NET_EVENTS", "/nonexistent/netguard-events.jsonl"), \
                mock.patch("apps.updates.services.installed", return_value={"sha": "a" * 40}):
            fc = FleetCheckin.get()                  # (the machine's own Net Guard log is not this test's business)
            fc.enabled = True
            fc.save()
            self.assertTrue(fleet.unreported_incidents())
            fleet.checkin(force=True)
            body = tt.calls[-1]["body"]
            got = {i["id"]: i for i in body["incidents"]}
            self.assertEqual(sorted(got), ["hw-e1", "web-1"], "older than 14 days and small stalls left out")
            self.assertEqual(got["web-1"]["steps"][0]["what"], "Space made")
            self.assertEqual((got["hw-e1"]["kind"], got["hw-e1"]["hw"]), ("hardware", "lockup"))
            self.assertTrue(self.agent.state["web"]["incidents"][0]["reported"])
            fleet.checkin(force=True)
            self.assertEqual(tt.calls[-1]["body"]["incidents"], [], "each sent once")

    def test_when_the_box_gives_up_the_owner_and_taptap_support_hear_it_once(self):
        from apps.healing import services as S
        from apps.healing.models import HealSettings
        self.agent.state["web"]["status"] = "down"
        self.agent.state["web"]["incidents"].append(
            {"id": "web-2", "started": time.time(), "state": "open", "stuck": time.time(), "reported": False,
             "title": "The admin pages do not answer", "cause": "The web app does not answer (stuck)",
             "steps": [{"at": time.time(), "what": "The web app started again", "ok": True}]})
        s = HealSettings.get()
        with mock.patch("apps.monitoring.services.notify") as notify, \
                mock.patch.object(S, "escalate") as esc:
            self.assertEqual(S.web_tick(s), "down")
            S.web_tick(s)
        self.assertEqual(notify.call_count, 1)
        self.assertEqual(esc.call_count, 1)
        self.assertIn("could not repair them", esc.call_args[0][1])
        self.assertTrue(esc.call_args[1]["urgent"])

    def test_the_self_healing_page_shows_them_and_repairs_on_demand(self):
        self.client.force_login(get_user_model().objects.create_superuser("admin", "a@b.c", "pw"))
        r = self.client.get("/system/healing/")
        self.assertContains(r, "The admin pages")
        self.assertContains(r, "Why: The disk is full")
        r = self.client.post("/system/healing/", {"action": "web_repair"}, follow=True)
        self.assertEqual(r.status_code, 200)


class ForgeAndConsoleTests(TestCase):
    def test_repositories_are_shared_by_the_group_and_a_permission_error_says_what_happens(self):
        from apps.forge.services import git as G
        calls = []

        def run(args, **kw):
            calls.append(args)
            return mock.Mock(returncode=128, stdout="", stderr="error: insufficient permission for adding an object "
                                                                  "to repository database ./objects")
        with mock.patch("apps.forge.services.git.subprocess.run", side_effect=run), \
                mock.patch("agent.client.call") as agent_call:
            with self.assertRaises(G.GitError) as e:
                G.git("box-config", "hash-object", "-w", "--stdin")
        self.assertEqual(calls[0][:3], ["git", "-c", "core.sharedRepository=group"])
        self.assertIn("puts that right by itself", str(e.exception))
        agent_call.assert_called_with("web_fix_owners", timeout=60)

    def test_an_apply_with_a_history_problem_is_one_calm_line(self):
        from apps.forge.services import boxconfig
        rec = mock.Mock(pk=7, user_id=None, summary={"rules": 2}, ruleset="")
        with mock.patch("apps.core.modules.is_enabled", return_value=True), \
                mock.patch.object(boxconfig, "ForgeSettings") as fs, \
                mock.patch.object(boxconfig, "snapshot", side_effect=boxconfig.G.GitError("files belong to another")), \
                self.assertLogs("forge", "WARNING") as logs:
            fs.get.return_value.config_history = True
            self.assertIsNone(boxconfig.on_apply(rec))
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(logs.records[0].exc_info, "no traceback on the console")

    @override_settings(DRY_RUN=True)
    def test_console_option_24_repairs_and_says_where_the_page_opens(self):
        from apps.core import console
        from apps.core.models import ApplyRecord
        ApplyRecord.objects.create(status="confirmed", summary={"rules": 3, "admin page": "lifeline — the network "
                                                                                          "above the box"})
        self.assertIn(("24", "The admin page: check it, repair it, where it opens from"),
                      [(k, v) for k, v, _ in console.OPTIONS])
        with mock.patch("agent.client.call", return_value={"status": "ok", "last": {"app": 200, "front": 200},
                                                           "incidents": []}), \
                mock.patch("builtins.print") as out:
            console.web_page()
        text = " ".join(str(c.args[0]) for c in out.call_args_list)
        self.assertIn("answering", text)
        self.assertIn("lifeline — the network above the box", text)
