"""Console Guard: the box's own screen and keyboard are locked (PIN, recovery key, admin login), slow down guessing,
lock themselves, report everything, and can lock down the boot menu."""
import datetime
import os
import re
import signal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from agent.core import GRUB_LINE_RE, Agent, RecordingRunner
from apps.core import console
from apps.core.models import ConsoleGuard, UserProfile
from apps.core.services import console_guard as cg
from apps.monitoring.models import Alert
from apps.security.models import SecurityEvent


class GuardTests(TestCase):
    def setUp(self):
        cache.clear()                    # alerts are de-duplicated through the cache
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!")

    def test_easy_pins_are_refused(self):
        for pin in ("12345", "123456", "111111", "987654", "123123", "4545454545", "12ab56"):
            with self.assertRaises(cg.GuardError, msg=pin):
                cg.set_pin(pin)
        cg.set_pin("390471")
        self.assertTrue(ConsoleGuard.get().pin_hash.startswith("pbkdf2_"))

    def test_pin_unlocks_and_wrong_tries_cost_more_and_more_time(self):
        cg.set_pin("390471")
        self.assertEqual(cg.try_unlock(secret="390471")[:2], (True, "PIN"))
        for n in (1, 2):
            ok, _, msg = cg.try_unlock(secret="000000")
            self.assertFalse(ok)
            self.assertEqual(cg.wait_seconds(), 0)                     # two slips are free
        ok, _, msg = cg.try_unlock(secret="000001")
        self.assertIn("Wait 30 s", msg)
        ok, _, msg = cg.try_unlock(secret="390471")                    # even the right PIN waits
        self.assertFalse(ok)
        self.assertIn("Too many wrong tries", msg)
        g = ConsoleGuard.get()
        self.assertEqual(g.failures, 3)                               # in the database: a restart does not reset it
        ConsoleGuard.objects.update(locked_until=timezone.now() - datetime.timedelta(seconds=1))
        cg.try_unlock(secret="000002")
        self.assertGreaterEqual(cg.wait_seconds(), 59)                # the 4th: a minute
        self.assertEqual([cg._delay_for(n) for n in (5, 6, 7, 8, 20)], [120, 300, 900, 3600, 3600])
        ConsoleGuard.objects.update(locked_until=None)
        self.assertTrue(cg.try_unlock(secret="390471")[0])
        self.assertEqual(ConsoleGuard.get().failures, 0)

    def test_everything_is_reported(self):
        cg.set_pin("390471")
        cg.try_unlock(secret="390471")
        for i in range(3):
            ConsoleGuard.objects.update(locked_until=None)
            cg.try_unlock(secret="000000")
        cats = list(SecurityEvent.objects.values_list("category", flat=True))
        self.assertIn("Console unlock", cats)
        self.assertEqual(cats.count("Console login failure"), 3)
        titles = list(Alert.objects.values_list("title", flat=True))
        self.assertTrue(any("console was unlocked" in t for t in titles))
        self.assertTrue(any("3 wrong tries" in t for t in titles))

    def test_recovery_key_and_admin_login(self):
        cg.set_pin("390471")
        key = cg.new_recovery_key()
        self.assertRegex(key, r"^\d{4}(-\d{4}){5}$")
        self.assertEqual(cg.try_unlock(secret=key)[:2], (True, "recovery key"))
        self.assertTrue(cg.try_unlock(secret=key.replace("-", " "))[0])
        old, key = key, cg.new_recovery_key()
        self.assertFalse(cg.try_unlock(secret=old)[0])               # a new key replaces the old one
        ConsoleGuard.objects.update(locked_until=None, failures=0)
        self.assertEqual(cg.try_unlock(username="boss", password="Str0ng-pass!")[:2], (True, "admin login boss"))
        shop = get_user_model().objects.create_user("shop", password="Shop-pass-1")
        UserProfile.objects.filter(user=shop).update(role="operator")
        self.assertFalse(cg.try_unlock(username="shop", password="Shop-pass-1")[0])    # staff are not admins

    def test_remote_lock(self):
        since = timezone.now()
        self.assertFalse(cg.lock_requested(since))
        cg.request_lock(by="boss")
        self.assertTrue(cg.lock_requested(since))
        self.assertFalse(cg.lock_requested(timezone.now()))          # a later unlock is not locked again


class LockScreenTests(TestCase):
    def setUp(self):
        get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!")

    def tearDown(self):
        for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGUSR1):
            signal.signal(sig, signal.SIG_DFL if sig != signal.SIGINT else signal.default_int_handler)

    def screen(self, secrets, lines=None, plain=()):
        secrets, plain = list(secrets), list(plain)
        lines = list(lines) if lines is not None else [""] * 10

        def read_line(prompt):
            if not lines:
                raise AssertionError("the lock screen asked for more than the test typed")
            v = lines.pop(0)
            if v == "EOF":
                raise EOFError
            return v

        # close_old_connections() would end the test's transaction on PostgreSQL (SQLite's in-memory test
        # database never closes), and the screen would wait for a database that never comes back
        with mock.patch("time.sleep"), mock.patch("django.db.close_old_connections"):
            return console.lock_screen("", read_line=read_line, read_secret=lambda p: secrets.pop(0),
                                       read_plain=lambda p: plain.pop(0), clear=False)

    def test_wrong_then_right_pin(self):
        cg.set_pin("390471")
        self.assertEqual(self.screen(["111222", "390471"]), "PIN")
        self.assertEqual(signal.getsignal(signal.SIGINT), signal.SIG_IGN)   # no Ctrl+C way out while locked

    def test_ctrl_d_and_an_idle_screen_stay_locked(self):
        cg.set_pin("390471")
        self.assertEqual(self.screen(["390471"], lines=[None, "EOF", ""]), "PIN")

    def test_without_a_pin_an_admin_signs_in(self):
        self.assertEqual(self.screen(["Str0ng-pass!"], plain=["boss"]), "admin login boss")

    def test_admin_at_the_pin_prompt(self):
        cg.set_pin("390471")
        self.assertEqual(self.screen(["admin", "Str0ng-pass!"], plain=["boss"]), "admin login boss")

    def test_the_lock_signal_drops_whatever_runs(self):
        signal.signal(signal.SIGUSR1, console._on_lock)
        console._state["reason"] = "no key pressed for 3 min"
        with self.assertRaises(console.Locked) as cm:
            try:
                os.kill(os.getpid(), signal.SIGUSR1)
                import time
                time.sleep(1)
            except Exception:              # what the menu does with errors: the lock must get through anyway
                self.fail("Locked was caught as an ordinary error")
        self.assertIn("3 min", str(cm.exception))


class LockdownTests(TestCase):
    def test_grub_password_line_is_what_grub_expects(self):
        line = f"password_pbkdf2 ehs {cg.grub_hash('123456789012345678901234')}"
        self.assertRegex(line, GRUB_LINE_RE)
        self.assertRegex(line, r"grub\.pbkdf2\.sha512\.10000\.[0-9A-F]{128}\.[0-9A-F]{128}$")

    def test_agent_locks_and_unlocks_the_hardware(self):
        a = Agent(runner=RecordingRunner())
        line = f"password_pbkdf2 ehs {cg.grub_hash('123456789012345678901234')}"
        res = a.cmd_console_lockdown(on=True, grub_line=line)
        files = a.runner.files
        self.assertEqual(files["/etc/easyhotspot/grub-password"].strip(), line)
        self.assertIn("--unrestricted", files["/etc/grub.d/09_easyhotspot"])
        self.assertIn("GRUB_DISABLE_RECOVERY=true", files["/etc/default/grub.d/60-easyhotspot.cfg"])
        self.assertIn("kernel.sysrq = 0", files["/etc/sysctl.d/60-easyhotspot-console.conf"])
        self.assertIn("CtrlAltDelBurstAction=none", files["/etc/systemd/system.conf.d/60-easyhotspot-console.conf"])
        self.assertIn("NAutoVTs=0", files["/etc/systemd/logind.conf.d/60-easyhotspot-console.conf"])
        self.assertIn("logger -t ehs-usb", files["/etc/udev/rules.d/99-easyhotspot-usb.rules"])
        cmds = " | ".join(a.runner.commands)
        for c in ("update-grub", "systemctl mask ctrl-alt-del.target", "sysctl -q -w kernel.sysrq=0"):
            self.assertIn(c, cmds)
        self.assertTrue(res["on"])
        with self.assertRaises(ValueError):                         # never a free-form line into a root script
            a.cmd_console_lockdown(on=True, grub_line='password_pbkdf2 ehs x"; rm -rf / #')
        a.cmd_console_lockdown(on=False)
        self.assertNotIn("/etc/easyhotspot/grub-password", a.runner.files)
        self.assertIn("systemctl unmask ctrl-alt-del.target", " | ".join(a.runner.commands))

    def test_the_recovery_key_is_needed_and_becomes_the_boot_password(self):
        cg.set_pin("390471")
        key = cg.new_recovery_key()
        with mock.patch("agent.client.call", return_value={"on": True, "notes": ["Boot menu: …"]}) as call:
            with self.assertRaises(cg.GuardError):
                cg.lockdown(True, key="0000-0000-0000-0000-0000-0000")
            cg.lockdown(True, key=key)
            line = call.call_args.kwargs["grub_line"]
            parts = line.split()[2].split(".")
            import hashlib
            digits = re.sub(r"\D", "", key)
            self.assertEqual(hashlib.pbkdf2_hmac("sha512", digits.encode(), bytes.fromhex(parts[4]), 10000, 64).hex().upper(),
                             parts[5])
            self.assertTrue(ConsoleGuard.get().hardware_locked)
            cg.new_recovery_key()                                      # a new key re-protects the boot menu with it
            self.assertEqual(call.call_count, 2)


class PageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!")
        self.client.force_login(self.admin)

    def test_set_pin_shows_the_recovery_key_once(self):
        r = self.client.post("/system/console/", {"action": "pin", "pin": "390471", "pin2": "390471"})
        self.assertContains(r, "Recovery key — shown only now")
        key = re.search(r"\d{4}(?:-\d{4}){5}", r.content.decode()).group(0)
        self.assertTrue(cg.try_unlock(secret=key)[0])
        self.assertNotContains(self.client.get("/system/console/"), key)
        # changing it later needs the admin's own password
        r = self.client.post("/system/console/", {"action": "pin", "pin": "580261", "pin2": "580261"}, follow=True)
        self.assertContains(r, "Type your own password")
        self.client.post("/system/console/", {"action": "pin", "pin": "580261", "pin2": "580261", "password": "Str0ng-pass!"})
        self.assertTrue(cg.try_unlock(secret="580261")[0])

    def test_lock_now_settings_and_staff(self):
        since = timezone.now()
        self.client.post("/system/console/", {"action": "lock"})
        self.assertTrue(cg.lock_requested(since))
        self.client.post("/system/console/", {"action": "settings", "idle_minutes": "99", "alert_unlock": ""})
        g = ConsoleGuard.get()
        self.assertEqual((g.idle_minutes, g.alert_unlock), (30, False))
        shop = get_user_model().objects.create_user("shop", password="Shop-pass-1")
        UserProfile.objects.filter(user=shop).update(role="operator")
        self.client.force_login(shop)
        self.assertEqual(self.client.post("/system/console/", {"action": "lock"}).status_code, 403)

    def test_page_and_posture(self):
        self.assertContains(self.client.get("/system/console/"), "Lock down the hardware")
        from apps.security.services.posture import checks
        found = {f["key"]: f["ok"] for f in checks(facts={})}
        self.assertEqual((found["console_no_pin"], found["boot_menu_open"]), (False, False))
        cg.set_pin("390471")
        self.assertTrue({f["key"]: f["ok"] for f in checks(facts={})}["console_no_pin"])


class UsbTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_usb_devices_plugged_in_are_reported(self):
        from apps.security.services.ingest import from_journal, handle_journal
        kb = {"SYSLOG_IDENTIFIER": "ehs-usb",
              "MESSAGE": "usb-add vendor=046d product=c31c interfaces=:030101:030000: name=Logitech/USB_Keyboard"}
        ev = from_journal(kb)
        self.assertEqual((ev["severity"], ev["category"]), (3, "Console USB"))
        self.assertIn("keyboard", ev["signature"])
        handle_journal(kb)
        self.assertTrue(Alert.objects.filter(title__contains="keyboard").exists())
        drive = from_journal({"SYSLOG_IDENTIFIER": "ehs-usb", "MESSAGE": "usb-add vendor=0781 product=5583 interfaces=:080650: name=SanDisk/Ultra"})
        self.assertIn("USB drive", drive["signature"])
        modem = from_journal({"SYSLOG_IDENTIFIER": "ehs-usb", "MESSAGE": "usb-add vendor=12d1 product=1506 interfaces=:ffff00:020600:0a0000: name=Huawei/Modem"})
        self.assertEqual(modem["severity"], 4)
        self.assertIsNotNone(from_journal({"SYSLOG_IDENTIFIER": "sshd", "MESSAGE": "Accepted publickey for root from 10.0.0.5 port 22 ssh2"}))
