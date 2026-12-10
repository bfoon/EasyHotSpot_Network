"""The box "sometimes sleeps or freezes and the connection drops": the causes found and fixed, and Box health.

* the agent's one lock: slow jobs (IDS rule download, traceroute, service restarts, network probes) no longer
  hold up logins; state is written off the lock
* background jobs: a fast lane for the hotspot's own jobs, no pile-ups of a slow scheduled job, no stale backlog
* MikroTik polling: every router at once, within the minute
* never sleep / steady protections (engine.power) and the health watch (agent.health): sleeps, stalls, sudden
  stops, hung network cards — detected, explained, alerted
"""
import json
import os
import socket
import tempfile
import threading
import time
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from agent import health as H
from agent.core import Agent, RecordingRunner
from engine import power


class SlowRunner(RecordingRunner):
    """Commands containing one of the slow words take `delay` seconds."""

    def __init__(self, slow=(), delay=1.5, answers=None):
        super().__init__()
        self.slow, self.delay, self.answers = slow, delay, answers or {}

    def run(self, cmd, input_text=None, timeout=60, check=False):
        super().run(cmd, input_text, timeout, check)
        if any(w in str(cmd) for w in self.slow):
            time.sleep(self.delay)
        for k, v in self.answers.items():
            if k in str(cmd):
                return 0, v, ""
        return 0, "", ""


def login(a):
    t = time.monotonic()
    r = a.handle({"cmd": "hs_login", "args": {"ip": "10.20.0.7", "iface": "br-hs", "down_kbps": 2000}})
    return r, time.monotonic() - t


class AgentLockTests(TestCase):
    def _while(self, a, cmd, args):
        th = threading.Thread(target=a.handle, args=({"cmd": cmd, "args": args},))
        th.start()
        time.sleep(0.2)
        r, took = login(a)
        th.join()
        return r, took

    def test_a_traceroute_no_longer_holds_up_logins(self):
        a = Agent(runner=SlowRunner(slow=("traceroute",)), state_file="/dev/null")
        r, took = self._while(a, "diag", {"kind": "traceroute", "target": "1.1.1.1"})
        self.assertTrue(r["ok"], r)
        self.assertLess(took, 0.8)

    def test_the_nightly_ids_rule_download_no_longer_holds_up_logins(self):
        a = Agent(runner=SlowRunner(slow=("suricata-update",)), state_file="/dev/null")
        r, took = self._while(a, "ids_update_rules", {})
        self.assertTrue(r["ok"], r)
        self.assertLess(took, 0.8)
        self.assertTrue(any("nice -n 10 ionice -c 3 suricata-update" in c for c in a.runner.commands))

    def test_a_service_restart_and_dhcp_probe_neither(self):
        a = Agent(runner=SlowRunner(slow=("systemctl restart",)), state_file="/dev/null")
        r, took = self._while(a, "service", {"name": "nginx", "action": "restart"})
        self.assertLess(took, 0.8)
        for cmd in ("lease_info", "addr_in_use", "dhcp_servers", "net_status", "health"):
            from agent import core
            self.assertIn(cmd, core.LOCK_FREE)

    def test_a_slow_hold_is_remembered_with_its_holder(self):
        from agent import core
        a = Agent(runner=SlowRunner(slow=("nft -f",), delay=0.4), state_file="/dev/null")
        seen = []
        orig = a.runner.run

        def run(cmd, *x, **k):
            if "nft -f" in str(cmd):
                seen.append(dict(a.holder or {}))
            return orig(cmd, *x, **k)
        a.runner.run = run
        with mock.patch.object(core, "SLOW_HOLD", 0.1):
            with a.held("apply-test"):
                a.runner.run("nft -f -")
        self.assertEqual(seen[0]["cmd"], "apply-test")
        self.assertIsNone(a.holder)
        self.assertEqual(a.slow[-1]["cmd"], "apply-test")
        self.assertGreaterEqual(a.slow[-1]["held"], 0.4)

    def test_wan_state_is_a_copy(self):
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        a.state["wan"] = {"fibre": {"up": True}}
        got = a.handle({"cmd": "wan_state"})["result"]
        got["fibre"]["up"] = False
        self.assertTrue(a.state["wan"]["fibre"]["up"])

    def test_state_is_written_by_the_saver_newest_last(self):
        class Runner:
            def run(self, cmd, input_text=None, timeout=60, check=False):
                return 0, "", ""
        d = tempfile.mkdtemp()
        a = Agent(runner=Runner(), state_file=os.path.join(d, "agent-state.json"))
        a.start_saver()
        for i in range(50):
            a.state["clients"][f"10.0.0.{i}"] = {"x": i}
            a._save()
        a.flush()
        self.assertEqual(len(json.load(open(os.path.join(d, "agent-state.json")))["clients"]), 50)


class FakeSys:
    """A little /sys, /proc and /etc tree for engine.power."""

    def __init__(self, cpu="Intel(R) Celeron(R) CPU J1900 @ 1.99GHz", driver="r8169", blank="600", usb="2"):
        self.root = tempfile.mkdtemp()
        w = self.write
        w("proc/cpuinfo", f"processor\t: 0\nmodel name\t: {cpu}\n")
        w("proc/meminfo", "MemTotal:        1940000 kB\nSwapTotal:             0 kB\n")
        w("proc/cmdline", "BOOT_IMAGE=/vmlinuz root=/dev/sda1 quiet")
        w("proc/sys/kernel/panic", "0")
        w("sys/module/kernel/parameters/consoleblank", blank)
        w("sys/module/usbcore/parameters/autosuspend", usb)
        dev = Path(self.root, "sys/devices/pci0000:00/0000:02:00.0")
        w(str(dev.relative_to(self.root) / "power/control"), "auto")
        w(str(dev.relative_to(self.root) / "link/l1_aspm"), "1")
        drv = Path(self.root, "sys/bus/pci/drivers", driver)
        drv.mkdir(parents=True)
        os.symlink(drv, dev / "driver")
        net = Path(self.root, "sys/class/net/enp2s0")
        net.mkdir(parents=True)
        os.symlink(dev, net / "device")
        Path(self.root, "sys/class/net/lo").mkdir()
        Path(self.root, "usr/sbin").mkdir(parents=True)
        w("usr/sbin/update-grub", "#!/bin/sh\n")

    def write(self, rel, text):
        p = Path(self.root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


class PowerTests(TestCase):
    def runner(self, eee="enabled"):
        return SlowRunner(answers={"--show-eee": f"EEE Settings for enp2s0:\n\tEEE status: {eee} - active\n",
                                   "detect-virt": "none\n"})

    def test_a_fresh_box_shows_what_is_off_and_why(self):
        fs = FakeSys()
        f = power.facts(self.runner(), fs.root)
        rows = {r["key"]: r for r in power.status(f)}
        for k in ("sleep", "screen", "usb", "nic", "services", "panic", "journal", "watchdog", "cstate", "aspm"):
            self.assertIs(rows[k]["ok"], False, k)
        self.assertIn("energy-saving Ethernet (EEE) is on", rows["nic"]["detail"])
        self.assertIn("PCIe link power saving (ASPM) is on", rows["nic"]["detail"])
        self.assertIn("J1900", rows["cstate"]["detail"])
        self.assertIn("enp2s0 (r8169)", rows["aspm"]["detail"])
        self.assertIn("10 minute", rows["screen"]["detail"])
        self.assertTrue(rows["cstate"]["reboot"])
        self.assertEqual(f["ram_mb"], 1894)

    def test_the_plan_switches_each_one_on(self):
        fs = FakeSys()
        f = power.facts(self.runner(), fs.root)
        files, cmds = power.plan(list(power.KEYS), f)
        self.assertIn("HandleLidSwitch=ignore", files[power.LOGIND])
        self.assertIn("AllowSuspend=no", files[power.SLEEPCONF])
        self.assertTrue(any(c.startswith("systemctl mask sleep.target suspend.target") for c in cmds))
        self.assertIn("ethtool --set-eee enp2s0 eee off 2>/dev/null || true", cmds)
        self.assertIn("echo on > /sys/class/net/enp2s0/device/power/control 2>/dev/null || true", cmds)
        self.assertIn("echo 0 > /sys/class/net/enp2s0/device/link/l1_aspm 2>/dev/null || true", cmds)
        self.assertIn("kernel.panic = 10", files[power.SYSCTL])
        self.assertIn("Storage=persistent", files[power.JOURNALD])
        self.assertIn("RuntimeWatchdogSec=60s", files[power.WATCHDOG])
        self.assertIn("softdog", files[power.SOFTDOG])                    # no hardware watchdog here
        self.assertIn("intel_idle.max_cstate=1", files[power.GRUB])
        self.assertIn("pcie_aspm=off", files[power.GRUB])
        self.assertIn("update-grub >/dev/null 2>&1 || true", cmds)
        agent_unit = files[f"/etc/systemd/system/ehs-agent.service.d/{power.DROPIN_NAME}"]
        self.assertIn("WatchdogSec=300", agent_unit)
        self.assertIn("OOMScoreAdjust=-900", agent_unit)
        ids = files[f"/etc/systemd/system/ehs-suricata.service.d/{power.DROPIN_NAME}"]
        self.assertIn("MemoryMax=55%", ids)
        self.assertIn("OOMScoreAdjust=600", ids)
        self.assertIn("Restart=on-failure", files[f"/etc/systemd/system/dnsmasq.service.d/{power.DROPIN_NAME}"])
        self.assertIn("systemctl daemon-reload", cmds)
        self.assertIn("systemctl daemon-reexec", cmds)

    def test_once_on_everything_reads_on_and_the_plan_is_empty(self):
        fs = FakeSys(cpu="Intel(R) Core(TM) i5-8250U", driver="e1000e", blank="0", usb="-1")
        f = power.facts(self.runner(), fs.root)
        files, _ = power.plan(list(power.AUTO), f)
        for path, text in files.items():
            fs.write(path.lstrip("/"), text)
        for u in power.SLEEP_UNITS:
            os.symlink("/dev/null", Path(fs.root, "etc/systemd/system", u))
        fs.write("proc/sys/kernel/panic", "10")
        Path(fs.root, "var/log/journal").mkdir(parents=True)
        fs.write("sys/devices/pci0000:00/0000:02:00.0/power/control", "on")
        fs.write("sys/devices/pci0000:00/0000:02:00.0/link/l1_aspm", "0")
        f = power.facts(self.runner(eee="disabled"), fs.root)
        rows = {r["key"]: r for r in power.status(f)}
        for k in power.AUTO:
            self.assertIs(rows[k]["ok"], True, (k, rows[k]["detail"]))
        self.assertIsNone(rows["cstate"]["ok"])           # an i5: not a family that freezes
        self.assertIsNone(rows["aspm"]["ok"])             # e1000e: not on the flaky list
        files, cmds = power.plan([r["key"] for r in rows.values() if r["ok"] is False], f)
        self.assertEqual((files, [c for c in cmds if "daemon" in c]), ({}, []))

    def test_cstate_undo_keeps_the_other_kernel_option(self):
        fs = FakeSys()
        fs.write(power.GRUB.lstrip("/"), power._grub_text(["intel_idle.max_cstate=1", "pcie_aspm=off"]))
        f = power.facts(self.runner(), fs.root)
        files, remove, cmds = power.undo("cstate", f)
        self.assertNotIn("intel_idle", files[power.GRUB])
        self.assertIn("pcie_aspm=off", files[power.GRUB])
        self.assertEqual(power.undo("services", f), ({}, [], []))
        self.assertIsNone(power.cpu_note("AMD Ryzen 5 5600G"))
        self.assertIn("N3160", power.cpu_note("Intel(R) Celeron(R) CPU  N3160  @ 1.60GHz"))


class HealthWatchTests(TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for name, val in (("DATA", Path(self.dir)), ("EVENTS", Path(self.dir, "health-events.jsonl")),
                          ("BEAT_FILE", Path(self.dir, "heartbeat.json"))):
            p = mock.patch.object(H, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.agent = Agent(runner=SlowRunner(), state_file="/dev/null")
        self.h = H.Health(self.agent)

    def test_a_sleep_is_seen_by_the_two_clocks(self):
        self.h.beat(d_mono=10.2, d_boot=10.2 + 3600)
        e = self.h.events[-1]
        self.assertEqual((e["kind"], e["seconds"]), ("sleep", 3600))
        self.assertIn("asleep for 60 min", e["title"])
        self.assertTrue(H.EVENTS.read_text().strip())

    def test_a_stall_says_whether_memory_was_the_cause(self):
        with mock.patch.object(H, "sample", lambda: {"t": time.time(), "memory_full60": 38.0, "mem_avail_pct": 3.1}):
            self.h.beat(d_mono=95, d_boot=95)
        e = self.h.events[-1]
        self.assertEqual(e["kind"], "stall")
        self.assertIn("stood still for 85 s", e["title"])
        self.assertIn("Memory was nearly full", e["advice"])
        self.assertEqual(e["pressure"]["mem_avail_pct"], 3.1)
        self.h.beat(d_mono=10.5, d_boot=10.5)                    # an ordinary beat: nothing new
        self.assertEqual(len(self.h.events), 1)

    def test_watchdog_pings_only_while_logins_can_be_served(self):
        path = os.path.join(self.dir, "notify")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        srv.bind(path)
        srv.settimeout(0.5)
        self.addCleanup(srv.close)
        self.h.notify = path
        with mock.patch.dict(os.environ, {"WATCHDOG_USEC": "300000000"}):
            self.h.beat(10, 10)
            self.assertEqual(srv.recv(64), b"WATCHDOG=1")
            self.agent.holder = {"cmd": "apply", "since": time.monotonic() - H.STUCK - 5, "at": time.time()}
            self.h.beat(10, 10)
            with self.assertRaises(socket.timeout):
                srv.recv(64)
        self.assertEqual(self.h.events[-1]["kind"], "busy")
        self.assertIn("apply", self.h.events[-1]["title"])

    def test_a_hung_network_card_gets_its_offloads_switched_off_once(self):
        ifs = {"eno1", "lo"}
        line = "2026-12-10T10:00:01+0000 box kernel: e1000e 0000:00:1f.6 eno1: Detected Hardware Unit Hang:"
        self.h.consider(line, ifs)
        self.h.consider(line, ifs)
        e = [x for x in self.h.events if x["kind"] == "nic"]
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["title"], "Network card eno1 hung and was reset")
        self.assertIn("ethtool -K eno1 tso off gso off 2>/dev/null || true", self.agent.runner.commands)
        self.assertEqual(self.agent.state["power"]["offload_off"], ["eno1"])

    def test_a_flapping_link_and_memory_running_out(self):
        ifs = {"enp2s0"}
        for _ in range(4):
            self.h.consider("kernel: r8169 0000:02:00.0 enp2s0: Link is Down", ifs)
        self.assertIn("dropped 4 times in 10 minutes", self.h.events[-1]["title"])
        self.h.consider("kernel: Out of memory: Killed process 4242 (Suricata-Main) total-vm:2048000kB", ifs)
        self.assertEqual(self.h.events[-1]["title"], "Memory ran out: Linux stopped Suricata-Main")

    def test_a_service_in_a_crash_loop_is_reported_with_its_error(self):
        shows = iter([0, 2, 5, 9])

        def show(n):
            return (f"Id=ehs-worker-fast.service\nNRestarts={n}\nActiveState=activating\nLoadState=loaded\n\n"
                    "Id=dnsmasq.service\nNRestarts=0\nActiveState=active\nLoadState=loaded\n\n"
                    "Id=ehs-radius.service\nNRestarts=0\nActiveState=inactive\nLoadState=not-found\n")
        orig = self.agent.runner.run

        def run(cmd, *a, **k):
            orig(cmd, *a, **k)
            if cmd.startswith("systemctl show"):
                return 0, show(next(shows)), ""
            if cmd.startswith("journalctl -u ehs-worker-fast"):
                return 0, "ModuleNotFoundError: No module named 'packaging.version'\n", ""
            return 0, "", ""
        self.agent.runner.run = run
        self.h.watch_services()
        self.h.watch_services()
        self.assertEqual(self.h.events, [])                      # 2 restarts: not yet a loop
        self.h.watch_services()
        e = self.h.events[-1]
        self.assertEqual(e["kind"], "service")
        self.assertIn("ehs-worker-fast restarted 5 times", e["title"])
        self.assertIn("Usage counting, time limits", e["advice"])
        self.assertIn("packaging.version", e["line"])
        self.h.watch_services()
        self.assertEqual(len(self.h.events), 1)                  # once an hour per service

    def test_how_the_previous_run_ended(self):
        boot = "b-now"
        clean = ["2026-12-09T22:00:00+0000 box systemd[1]: Reached target System Shutdown.",
                 "2026-12-09T22:00:01+0000 box systemd-journald[300]: Journal stopped"]
        self.assertEqual(H.judge_previous(clean, [], None, boot)["cause"], "clean")
        oom = ["2026-12-09T21:59:00+0000 box kernel: Out of memory: Killed process 77 (python3)"]
        v = H.judge_previous(["2026-12-09T22:00:00+0000 box kernel: eth0: link up"], oom, None, boot)
        self.assertEqual((v["cause"], v["severity"]), ("oom", "critical"))
        self.assertIn("memory ran out", v["title"])
        slept = ["2026-12-09T22:10:00+0000 box systemd-logind[1]: Lid closed.",
                 "2026-12-09T22:10:01+0000 box kernel: PM: suspend entry (deep)"]
        self.assertEqual(H.judge_previous(slept, slept[:1], None, boot)["cause"], "slept")
        self.assertEqual(H.judge_previous([], [], {"boot_id": "b-old", "t": 1.0}, boot)["cause"], "abrupt")
        self.assertEqual(H.judge_previous([], [], {"boot_id": "b-old", "t": 1.0, "stopped": True}, boot)["cause"],
                         "clean")
        self.assertIsNone(H.judge_previous([], [], {"boot_id": boot, "t": 1.0}, boot))   # only the agent restarted
        self.assertIsNone(H.judge_previous([], [], None, boot))

    def test_previous_run_reads_the_journal_and_records_downtime(self):
        last = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.h.boot["at"] - 7200))
        self.agent.runner.answers = {
            "--list-boots": "2\n",
            "-b -1 -n 200": f"{last}+0000 box kernel: ata1.00: exception Emask 0x0 SAct 0x0\n",
            "-p warning": f"{last}+0000 box kernel: blk_update_request: I/O error, dev sda, sector 123\n",
        }
        self.h.previous_run()
        e = self.h.events[-1]
        self.assertEqual((e["kind"], e["cause"]), ("boot", "disk"))
        self.assertIn("off for about 2 h", e["title"])
        self.assertTrue(json.loads(H.BEAT_FILE.read_text())["boot_id"])

    def test_keep_switches_on_only_what_is_off_and_respects_off(self):
        fs = FakeSys()
        orig = power.facts
        with mock.patch.object(power, "facts", lambda runner, root="/": orig(runner, fs.root)):
            self.agent.runner.answers = {"detect-virt": "none\n"}
            res = self.h.keep()
            self.assertIn("watchdog", res["on"])
            self.assertNotIn("cstate", res["on"])               # needs a restart: only when asked
            self.assertIn(power.LOGIND, self.agent.runner.files)
            self.agent.state["power"] = {"off": ["watchdog"]}
            self.assertNotIn("watchdog", self.h.keep()["on"])
            self.assertEqual(self.agent.handle({"cmd": "power_harden", "args": {"keys": ["cstate"]}})["result"]["on"],
                             ["cstate"])
            self.assertEqual(self.agent.handle({"cmd": "power_undo", "args": {"key": "services"}})["ok"], False)
            self.agent.runner.answers = {"detect-virt": "lxc\n"}
            self.assertIn("container", self.h.keep()["skipped"])

    def test_report(self):
        self.h.add("stall", "warning", "The box stood still for 30 s", "x")
        r = self.agent.handle({"cmd": "health"})["result"]
        self.assertEqual(r["events"][-1]["title"], "The box stood still for 30 s")
        self.assertIn("mem_avail_pct", r["now"])
        self.assertEqual([c["key"] for c in r["checks"]], list(power.KEYS))


def health_report(events, checks_ok=True):
    checks = [{"key": k, "title": k, "ok": checks_ok, "detail": "d", "auto": True, "reboot": False,
               "can_undo": k in power.UNDO} for k in power.KEYS]
    return {"events": events, "checks": checks, "now": {"t": time.time(), "mem_avail_pct": 50.0},
            "history": [], "boot": {"previous": None}, "uptime": 3600, "holder": None, "slow": [], "off": [],
            "offload_off": [], "machine": {"cpu": "x", "ram_mb": 1900}, "nics": []}


class HealthPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(self.u)
        now = time.time()
        self.events = [
            {"id": "e1", "at": now - 3 * 86400, "kind": "boot", "cause": "abrupt", "severity": "critical",
             "title": "The box stopped suddenly (off for about 40 min)", "advice": "No shutdown was recorded"},
            {"id": "e2", "at": now - 600, "kind": "sleep", "severity": "critical", "title": "The box was asleep for 2 h",
             "advice": "Customers were cut off while it slept."}]
        self.calls = []

        def call(cmd, **kw):
            kw.pop("timeout", None)
            self.calls.append((cmd, kw))
            if cmd == "health":
                return health_report(self.events, checks_ok=False)
            if cmd == "power_harden":
                return {"on": kw.get("keys") or ["sleep", "watchdog"]}
            return {}
        p = mock.patch("agent.client.call", call)
        p.start()
        self.addCleanup(p.stop)

    def test_page_tells_what_happened_and_offers_the_fixes(self):
        r = self.client.get("/system/health/")
        self.assertContains(r, "This week the box slept 1×, stopped suddenly 1×")
        self.assertContains(r, "The box was asleep for 2 h")
        self.assertContains(r, "Switch on everything recommended")
        self.assertContains(r, 'href="/system/health/"')                  # in the menu
        r = self.client.post("/system/health/", {"action": "fix"}, follow=True)
        self.assertEqual(self.calls[-2], ("power_harden", {"keys": None, "force": False}))
        self.assertContains(r, "Switched on: never sleeps, restarts itself if it freezes.")
        self.client.post("/system/health/", {"action": "fix", "key": "cstate"})
        self.assertIn(("power_harden", {"keys": ["cstate"], "force": True}), self.calls)
        self.client.post("/system/health/", {"action": "undo", "key": "watchdog"})
        self.assertIn(("power_undo", {"key": "watchdog"}), self.calls)
        self.assertEqual(self.client.get("/system/health/live/").json()["now"]["mem_avail_pct"], 50.0)

    def test_dashboard_warns_after_a_sleep_today(self):
        r = self.client.get("/")
        self.assertContains(r, "The box was asleep for 2 h")
        self.assertContains(r, "See why")

    def test_operators_may_look_but_not_change(self):
        from apps.core.models import UserProfile
        op = get_user_model().objects.create_user("op", "o@b.c", "pw")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertEqual(self.client.post("/system/health/", {"action": "fix"}).status_code, 403)

    def test_new_events_become_alerts_once(self):
        from apps.core.health import alert_new
        from apps.monitoring.models import Alert
        self.assertEqual(alert_new()["alerted"], 1)            # the 3-day-old one predates alerts: not sent
        self.assertEqual(alert_new()["alerted"], 0)
        self.assertEqual(Alert.objects.get().title, "The box was asleep for 2 h")
        self.events.append({"id": "e3", "at": time.time(), "kind": "nic", "severity": "critical",
                            "title": "Network card eno1 hung and was reset", "advice": "x"})
        self.assertEqual(alert_new()["alerted"], 1)

    def test_ehs_health_and_the_console_menu(self):
        with mock.patch("sys.stdout", new_callable=StringIO) as so:
            call_command("ehs", "health")
            text = so.getvalue()
        self.assertIn("The box was asleep for 2 h", text)
        self.assertIn("ehs health fix", text)
        with mock.patch("sys.stdout", new_callable=StringIO) as so:
            call_command("ehs", "health", "fix", "sleep")
        self.assertIn("Switched on: never sleeps", so.getvalue())
        from apps.core.console import OPTIONS
        self.assertIn("22", [m[0] for m in OPTIONS])

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_the_app_notices_when_hotspot_jobs_stop(self):
        from apps.core import health
        with mock.patch.object(health, "queue_depth", lambda: {"celery": 140, "fast": 0}):
            rows = {c["key"]: c for c in health.app_checks()}
            self.assertFalse(rows["jobs"]["ok"])
            self.assertFalse(rows["queue"]["ok"])
            cache.set(health.TICK_KEY, time.time() - 20)
            self.assertTrue({c["key"]: c for c in health.app_checks()}["jobs"]["ok"])

    def test_the_ids_profile_must_fit_the_memory(self):
        from apps.core import health
        from apps.core.models import Module
        from apps.security.models import SecuritySettings
        Module.objects.update_or_create(key="security", defaults={"enabled": True})
        s = SecuritySettings.get()
        s.mode, s.performance = "ips", "high"
        s.save()
        row = {c["key"]: c for c in health.app_checks(ram=1900)}["ids"]
        self.assertFalse(row["ok"])
        self.assertIn("Choose 'low' in Shield", row["detail"])


class BackgroundJobTests(TestCase):
    def test_hotspot_jobs_have_their_own_lane(self):
        from django.conf import settings
        for t in ("apps.hotspot.tasks.accounting_tick", "apps.billing.tasks.poll_pending_payments"):
            self.assertEqual(settings.CELERY_TASK_ROUTES[t], {"queue": "fast"})
        self.assertEqual(settings.CELERY_WORKER_PREFETCH_MULTIPLIER, 1)
        self.assertLessEqual(settings.CELERY_TASK_TIME_LIMIT, 1800)
        units = Path(settings.BASE_DIR, "packaging/systemd")
        self.assertIn("-Q fast", (units / "ehs-worker-fast.service").read_text())
        self.assertIn("-Q celery,fast", (units / "ehs-worker.service").read_text())
        upd = Path(settings.BASE_DIR, "packaging/ehs-updater.py").read_text()
        self.assertIn('"ehs-worker-fast"', upd)
        out = StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertIn("ehs-worker-fast", out.getvalue().split())

    def test_stale_turns_expire_and_a_running_job_is_not_started_twice(self):
        from apps.mikrotik import tasks as mt_tasks
        from apps.core.models import Module
        from easyhotspot import celery as C
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        cache.clear()
        entry = C.app.conf.beat_schedule["mikrotik-poll"]
        self.assertEqual(entry["options"]["expires"], 60)
        self.assertEqual(C.SCHEDULED["apps.mikrotik.tasks.poll"], 180)
        mt_tasks.poll.push_request(called_directly=False)          # as a worker runs it
        try:
            cache.set("celery:running:apps.mikrotik.tasks.poll", 1, 60)
            self.assertEqual(mt_tasks.poll(), {"skipped": "still running"})
            C._fresh_start()                                        # a worker (re)starts: stale turns are free
            self.assertNotEqual(mt_tasks.poll(), {"skipped": "still running"})
            self.assertIsNone(cache.get("celery:running:apps.mikrotik.tasks.poll"))     # freed after the run
        finally:
            mt_tasks.poll.pop_request()
        cache.set("celery:running:apps.mikrotik.tasks.poll", 1, 60)
        self.assertNotEqual(mt_tasks.poll(), {"skipped": "still running"})   # `ehs` calling it directly: runs

    def test_routers_are_polled_at_once_within_the_minute(self):
        from apps.mikrotik import tasks as mt_tasks

        def slow(x):
            time.sleep(x)
            if x == 0.05:
                raise RuntimeError("router said no")
            return {f"r{x}": "online"}
        t = time.monotonic()
        got = mt_tasks._parallel([0.3, 0.3, 0.3, 0.05, 3], slow, budget=0.8)
        self.assertLess(time.monotonic() - t, 1.5)
        self.assertEqual(len(got), 4)                                # the 3 s one is left for the next minute
        self.assertEqual(len([d for d in got if d]), 3)              # one router's error didn't stop the rest

    def test_one_search_per_router_at_a_time(self):
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import locate
        mt = MikroTik.objects.create(name="r1", host="192.168.88.1", password="b", identity="r1")
        started = threading.Event()
        calls = []

        def find(m, deep=True):
            calls.append(deep)
            started.set()
            time.sleep(0.4)
        with mock.patch.object(locate, "find", find):
            th = threading.Thread(target=locate.search, args=(mt,))
            th.start()
            started.wait(2)
            self.assertIsNone(locate.search(mt))          # the second poll's look waits its turn
            th.join()
            locate.search(mt)                              # and the next one runs again
        self.assertEqual(len(calls), 2)
