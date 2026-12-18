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
        env = dict(os.environ, EHS_DNSMASQ_CONF=conf, EHS_DNSMASQ_MAIN=main, EHS_DNSMASQ_GUARD_LOG=os.path.join(d, "log"))
        r = subprocess.run(["bash", GUARD, "--show"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("configuration accepted", r.stdout)
        text = open(conf).read()
        self.assertIn("# EHS guard: refused by dnsmasq — bogus-option=1", text)
        self.assertIn("server=1.1.1.1", text.splitlines())
        self.assertEqual(subprocess.run(["dnsmasq", "--test", "-C", main], capture_output=True).returncode, 0)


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
