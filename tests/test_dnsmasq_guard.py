"""dnsmasq guard: a line dnsmasq refuses no longer stops DHCP/DNS for the whole box, and never reboots it."""
import os
import shutil
import subprocess
import tempfile
import unittest

from django.test import SimpleTestCase

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "dnsmasq-guard.sh")


@unittest.skipUnless(shutil.which("dnsmasq"), "dnsmasq not installed")
class GuardTests(SimpleTestCase):
    def test_refused_lines_are_turned_off_and_the_rest_kept(self):
        d = tempfile.mkdtemp()
        conf, main = os.path.join(d, "ehs.conf"), os.path.join(d, "main.conf")
        with open(conf, "w") as f:
            f.write("port=0\nno-resolv\nserver=1.1.1.1\nbogus-option=1\nconf-file=/nope/filter.conf\n")
        with open(main, "w") as f:
            f.write(f"conf-file={conf}\n")
        env = dict(os.environ, EHS_DNSMASQ_CONF=conf, EHS_DNSMASQ_MAIN=main, EHS_DNSMASQ_GUARD_LOG=os.path.join(d, "log"),
                   EHS_DNSMASQ_STATE=os.path.join(d, "state"), EHS_DNSMASQ_TEST="1")
        r = subprocess.run(["bash", GUARD, "--show"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("configuration accepted", r.stdout)
        text = open(conf).read()
        self.assertIn("# EHS guard: refused by dnsmasq — bogus-option=1", text)
        self.assertIn("server=1.1.1.1", text.splitlines())
        self.assertEqual(subprocess.run(["dnsmasq", "--test", "-C", main], capture_output=True).returncode, 0)


class StepTests(SimpleTestCase):
    """TapTap K, 18 Dec 2026: dnsmasq sat "activating" for hours. Each failed start climbs a step; a good run of two
    minutes brings it back to zero; the full configuration gets another chance later."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.conf, self.main = os.path.join(self.d, "ehs.conf"), os.path.join(self.d, "main.conf")
        self.state = os.path.join(self.d, "state")
        self.full = "port=0\nserver=9.9.9.9\ndhcp-range=10.0.0.10,10.0.0.200,12h\nconf-file=%s\n" % os.path.join(self.d, "block.conf")
        with open(os.path.join(self.d, "block.conf"), "w") as f:
            f.write("address=/ads.example/\n")
        with open(self.conf, "w") as f:
            f.write(self.full)
        with open(self.main, "w") as f:
            f.write(f"conf-file={self.conf}\n")
        self.env = dict(os.environ, EHS_DNSMASQ_CONF=self.conf, EHS_DNSMASQ_MAIN=self.main, EHS_DNSMASQ_TEST="1",
                        EHS_DNSMASQ_GUARD_LOG=os.path.join(self.d, "log"), EHS_DNSMASQ_STATE=self.state,
                        PATH=os.environ.get("PATH", "") + ":/tmp/dm/x/usr/sbin")

    def run_guard(self, *args):
        return subprocess.run(["bash", GUARD, *args], env=self.env, capture_output=True, text=True, timeout=120)

    def text(self):
        return open(self.conf).read()

    def status(self):
        import json
        return json.load(open(os.path.join(self.state, "status.json")))

    def test_the_steps(self):
        self.run_guard("--healthy")                                         # it ran well once: remembered
        self.assertTrue(os.path.exists(os.path.join(self.state, "good.conf")))
        with open(self.conf, "w") as f:                                     # then an Apply wrote a new file
            f.write(self.full + "dhcp-option=3,10.0.0.1\n")
        for _ in range(2):
            self.run_guard()
        self.assertIn("\nconf-file=", self.text())                         # starts 1-2: nothing left out
        self.run_guard()
        self.assertIn("# EHS guard: blocklist left out", self.text())       # start 3: without the blocklist
        self.assertEqual(self.status()["step"], 2)
        self.assertIn("dhcp-option=3,10.0.0.1", open(self.conf + ".refused").read())
        self.run_guard(); self.run_guard()                                 # noqa: E702 — start 5: the last good file
        self.assertIn("# EHS guard: fallback", self.text())
        self.assertNotIn("dhcp-option=3", self.text())
        self.run_guard(); self.run_guard()                                 # noqa: E702 — start 7: safe mode
        t = self.text()
        self.assertIn("# EHS guard: safe mode", t)
        self.assertIn("server=9.9.9.9", t)
        self.assertNotIn("dhcp-range", t)
        self.assertEqual(self.status()["state"], "safe")
        self.assertEqual(subprocess.run(["dnsmasq", "--test", "-C", self.main], capture_output=True,
                                        env=self.env).returncode, 0) if shutil.which("dnsmasq", path=self.env["PATH"]) else None
        self.run_guard("--healthy")                                         # safe mode runs: the count is back to zero
        self.assertEqual(open(os.path.join(self.state, "fails")).read().strip(), "0")
        self.assertIn("safe mode", self.text())                             # …and safe mode isn't taken as "good"
        self.assertNotIn("safe mode", open(os.path.join(self.state, "good.conf")).read())
        # an hour later the full configuration gets another chance
        with open(os.path.join(self.state, "fallback_at"), "w") as f:
            f.write("1")
        self.run_guard("--healthy")
        self.assertIn("dhcp-option=3,10.0.0.1", self.text())
        self.assertNotIn("# EHS guard", self.text())

    def test_repair_does_not_climb(self):
        for _ in range(5):
            self.run_guard("--repair")
        self.assertNotIn("# EHS guard", self.text())

    def test_the_unit_runs_dnsmasq_in_the_foreground(self):
        unit = open(os.path.join(os.path.dirname(GUARD), "systemd", "dnsmasq-easyhotspot.conf")).read()
        for line in ("Type=simple", "PIDFile=\n", "ExecStartPost=\n", "Restart=always", "StartLimitIntervalSec=0",
                     "ExecStartPre=-/bin/bash /opt/easyhotspot/packaging/dnsmasq-guard.sh"):
            self.assertIn(line, unit)
        run = open(os.path.join(os.path.dirname(GUARD), "dnsmasq-run.sh")).read()
        self.assertIn("dnsmasq -k", run)


class NoRebootTests(SimpleTestCase):
    def test_dnsmasq_that_will_not_start_does_not_restart_the_box(self):
        from agent import heal
        units = {"dnsmasq": {"gave_up": 1, "down_since": 1}, "nginx": {"gave_up": 1, "down_since": 1}}
        keys = [r["key"] for r in heal.reasons([], [], units, {"app_ok": True}, 1000)]
        self.assertNotIn("svc:dnsmasq", keys)
        self.assertIn("svc:nginx", keys)

    def test_updates_install_the_guard_before_dnsmasq(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ehs_updater", os.path.join(os.path.dirname(GUARD), "ehs-updater.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertIn("ExecStartPre=-/bin/bash /opt/easyhotspot/packaging/dnsmasq-guard.sh", m.GUARD_TEXT)
        self.assertTrue(m.GUARD_DROPIN.endswith("95-easyhotspot.conf"))
