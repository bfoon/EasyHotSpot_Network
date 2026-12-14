"""The terminal's Linux tools and root shell (agent/shell.py, apps/core/rootshell.py): what the box's TapTap subscription
allows, tools that only look, a root shell only with the password again and a one-time ticket, every session recorded."""
import io
import json
import os
import tempfile
from contextlib import redirect_stdout
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TransactionTestCase, override_settings

from agent import shell as SH
from apps.core.models import UserProfile
from apps.taptap.models import FleetCheckin


def license_with(level):
    mods = {"shell_tools": {"access": "paid", "state": "unpaid", "kind": "shell"},
            "shell_root": {"access": "paid", "state": "unpaid", "kind": "shell"}}
    if level in ("tools", "root"):
        mods["shell_tools"]["state"] = "paid"
    if level == "root":
        mods["shell_root"]["state"] = "on"
    FleetCheckin.objects.update_or_create(defaults={"license": {"v": 1, "modules": mods}})
    cache.clear()


class ToolRuleTests(TransactionTestCase):
    def test_tools_look_and_never_change(self):
        self.assertEqual(SH.check("ping", ["8.8.8.8"]), ["ping", "-w", "40", "-c", "4", "8.8.8.8"])
        self.assertEqual(SH.check("ip", ["-br", "addr"]), ["ip", "-br", "addr"])
        self.assertEqual(SH.check("tcpdump", ["-i", "eth1", "port", "53"])[:4], ["tcpdump", "-c", "100", "-l"])
        self.assertEqual(SH.check("systemctl", ["ehs-web"]), ["systemctl", "status", "--no-pager", "ehs-web"])
        for tool, args in (("ip", ["link", "set", "eth0", "down"]), ("ip", ["route", "flush", "all"]),
                           ("tcpdump", ["-w", "/tmp/x"]), ("systemctl", ["stop", "ehs-web"]), ("nft", ["flush", "ruleset"]),
                           ("curl", ["-o", "/etc/passwd", "https://x.y"]), ("curl", ["file:///etc/shadow"]),
                           ("ping", ["1.1.1.1;reboot"]), ("journalctl", ["-f"]), ("dig", ["-f", "x"]),
                           ("conntrack", ["-F"]), ("bash", ["-c", "id"]), ("ss", ["-K"]), ("ping", ["-c", "99", "x.y"])):
            with self.assertRaises(SH.ToolError, msg=f"{tool} {args}"):
                SH.check(tool, args)

    def test_tickets_and_recordings(self):
        tmp = tempfile.mkdtemp()
        from agent.core import Agent, ShellRunner
        a = Agent(runner=ShellRunner(), state_file=os.path.join(tmp, "state.json"))
        with mock.patch.object(SH, "TICKETS", os.path.join(tmp, "t")), mock.patch.object(SH, "LOGS", os.path.join(tmp, "l")), \
                mock.patch.object(SH, "ROOTSHELL", __file__), mock.patch.object(SH, "SUDOERS", __file__):
            r = a.handle({"cmd": "shell_ticket", "args": {"user": "boss", "via": "web"}})["result"]
            p = os.path.join(tmp, "t", r["ticket"] + ".json")
            self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")
            self.assertEqual(json.load(open(p))["user"], "boss")
            self.assertFalse(a.handle({"cmd": "shell_ticket", "args": {"user": "bo ss; id", "via": "web"}})["ok"])
            os.makedirs(os.path.join(tmp, "l"))
            with open(os.path.join(tmp, "l", "20261214-170814-web-boss.log"), "w") as f:
                f.write("Script started\n\x1b[?2004hroot@box:~# uptime -p\r\nup 2 hours\r\nroot@box:~# exit\n")
            ss = a.handle({"cmd": "shell_sessions", "args": {}})["result"]["sessions"]
            self.assertEqual([(x["user"], x["via"]) for x in ss], [("boss", "web")])
            text = a.handle({"cmd": "shell_session", "args": {"name": ss[0]["name"]}})["result"]["text"]
            self.assertIn("root@box:~# uptime -p\nup 2 hours", text)
            self.assertNotIn("\x1b", text)
            self.assertFalse(a.handle({"cmd": "shell_session", "args": {"name": "../../etc/shadow"}})["ok"])


@override_settings(DRY_RUN=True)
class TerminalLevelTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_user("boss", "b@x.y", "Strong-pass-1")
        UserProfile.objects.update_or_create(user=self.admin, defaults={"role": "superadmin"})

    def tearDown(self):
        cache.clear()

    def ehs(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            call_command("ehs", *args)
        return out.getvalue()

    def test_linux_tools_need_the_subscription(self):
        with self.assertRaisesMessage(CommandError, "TapTap subscription"):
            self.ehs("linux", "ping", "8.8.8.8")
        self.assertIn("need a TapTap subscription", self.ehs("linux"))
        license_with("tools")
        self.ehs("linux", "ping", "-c", "2", "8.8.8.8")              # the dry-run agent records it
        with self.assertRaisesMessage(CommandError, "shows only"):
            self.ehs("linux", "ip", "link", "set", "eth0", "down")
        with self.assertRaisesMessage(CommandError, "root shell"):
            self.ehs("root", "--web-user", "boss")

    def test_root_asks_the_password_again(self):
        license_with("root")
        from apps.core import rootshell as RS
        with mock.patch("getpass.getpass", return_value="wrong"), mock.patch.object(RS, "open_root") as op:
            with self.assertRaisesMessage(CommandError, "Wrong password"):
                self.ehs("root", "--web-user", "boss")
            op.assert_not_called()
        with mock.patch("getpass.getpass", return_value="Strong-pass-1"), mock.patch.object(RS, "open_root") as op:
            self.assertIn("Root shell closed", self.ehs("root", "--web-user", "boss"))
        op.assert_called_once_with("boss", "web")
        from apps.core.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="terminal.root").exists())

    def test_the_console_shell_is_the_root_shell_when_it_may(self):
        from apps.core import console
        from apps.core import rootshell as RS
        with mock.patch.object(RS, "open_root") as op:
            self.assertFalse(console._root_shell("admin login boss"))
            license_with("root")
            with mock.patch.object(console, "_take_terminal"):
                self.assertTrue(console._root_shell("admin login boss"))
        op.assert_called_once_with("boss", "console")

    def test_terminal_page_shows_the_level_and_recordings(self):
        self.client.force_login(self.admin)
        r = self.client.get("/system/terminal/")
        self.assertContains(r, "Linux tools and a root shell come with a TapTap subscription")
        self.assertNotContains(r, "Linux, as root")
        license_with("root")
        from apps.core import rootshell as RS
        with mock.patch.object(RS, "sessions", return_value=[{"name": "20261214-170814-web-boss.log", "user": "boss",
                                                              "via": "web", "at": "20261214-170814"}]):
            r = self.client.get("/system/terminal/")
        self.assertContains(r, "Linux, as root")
        self.assertContains(r, 'data-line="root"')
        self.assertContains(r, "Root shell sessions")
        with mock.patch.object(RS, "session", return_value={"name": "x.log", "text": "root@box:~# id", "cut": False}):
            self.assertContains(self.client.get("/system/terminal/recordings/20261214-170814-web-boss.log/"), "root@box:~# id")
