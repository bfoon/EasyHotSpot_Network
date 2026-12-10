"""System › Terminal: `ehs` in the browser, and the `ehs shell` prompt behind it."""
import builtins
import time
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.core import ehs_shell, webterm
from apps.core.management.commands.ehs import Command


class ShellTests(TestCase):
    def test_command_tree_and_completion(self):
        t = ehs_shell.tree(Command())
        self.assertIn("fixed", t["ip"]["subs"])
        self.assertIn("--gateway", t["ip"]["subs"]["fixed"]["opts"])
        self.assertIn("on", t["serve"]["subs"]["dhcp"]["choices"])
        self.assertEqual(ehs_shell.complete_words(t, [], "vou"), ["voucher"])
        self.assertIn("fixed", ehs_shell.complete_words(t, ["ip"], "f"))
        self.assertIn("--range", ehs_shell.complete_words(t, ["serve", "dhcp"], "--r"))
        self.assertNotIn("--web-user", ehs_shell.complete_words(t, ["shell"], "--"))    # hidden

    def run_lines(self, lines, web_user="admin"):
        feed = iter(lines)

        def fake_input(prompt=""):
            try:
                return next(feed)
            except StopIteration:
                raise EOFError
        out = StringIO()
        with mock.patch.object(builtins, "input", fake_input), mock.patch("sys.stdout", out), \
                mock.patch("django.core.management.call_command") as cc:
            ehs_shell.run_shell(Command(), web_user=web_user)
        return out.getvalue(), cc

    def test_commands_run_and_the_web_keeps_risky_ones_off(self):
        get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        text, cc = self.run_lines(["ehs status", "plan list", "menu", "apply --no-safe", "ip fixed fibre 192.168.1.9",
                                   "nosuch", "exit"])
        calls = [c.args for c in cc.call_args_list]
        self.assertIn(("ehs", "status"), calls)
        self.assertIn(("ehs", "plan", "list"), calls)
        self.assertIn(("ehs", "apply"), calls)                                  # safe mode on the web
        self.assertIn(("ehs", "ip", "fixed", "fibre", "192.168.1.9", "--no-apply"), calls)
        self.assertNotIn(("ehs", "menu"), calls)
        self.assertIn("raw shell", text)
        self.assertIn("Unknown command", text)
        from apps.core.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="terminal", detail__command="plan list").exists())

    def test_console_shell_runs_everything(self):
        _, cc = self.run_lines(["menu", "exit"], web_user="")
        self.assertIn(("ehs", "menu"), [c.args for c in cc.call_args_list])


class TerminalTests(TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        from pathlib import Path
        self.ov = override_settings(DATA_DIR=Path(self.tmp.name))
        self.ov.enable()
        self.addCleanup(self.ov.disable)
        self.u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")

    def wait_for(self, d, text, timeout=10):
        off, seen = 0, b""
        end = time.time() + timeout
        while time.time() < end:
            data, off, done = webterm.read(d, off, wait=0.3)
            seen += data
            if text.encode() in seen:
                return seen
        self.fail(f"{text!r} never appeared in {seen!r}")

    def test_a_session_runs_in_a_real_terminal(self):
        sid = webterm.start(self.u, 80, 24, cmd=["/bin/cat"])
        d = webterm.own(sid, self.u)
        time.sleep(0.5)
        webterm.write(d, "hello box\r")
        self.wait_for(d, "hello box")
        webterm.resize(d, 120, 40)
        self.assertEqual([s["sid"] for s in webterm.sessions(self.u)], [sid])
        other = get_user_model().objects.create_user("eve", password="pw")
        with self.assertRaises(LookupError):
            webterm.own(sid, other)                                    # not yours
        webterm.stop(d)
        end = time.time() + 5
        while time.time() < end and not (d / "exit").exists():
            time.sleep(0.1)
        self.assertTrue((d / "exit").exists())
        self.assertIn("hello box", webterm.transcript(d))

    def test_page_and_api(self):
        self.client.force_login(self.u)
        r = self.client.get("/system/terminal/")
        self.assertContains(r, "xterm.js")
        self.assertContains(r, "Who hands out addresses?")
        orig = webterm.start
        with mock.patch.object(webterm, "start", side_effect=lambda user, cols, rows: orig(user, cols, rows, cmd=["/bin/cat"])):
            sid = self.client.post("/system/terminal/start/", {"cols": 90, "rows": 25}).json()["sid"]
        time.sleep(0.5)
        r = self.client.post(f"/system/terminal/{sid}/in/", data='{"data": "ping\\r"}', content_type="application/json")
        self.assertTrue(r.json()["ok"])
        got, off = b"", 0
        for _ in range(30):
            j = self.client.get(f"/system/terminal/{sid}/out/?o={off}&w=0.3").json()
            import base64
            got += base64.b64decode(j["data"])
            off = j["o"]
            if b"ping" in got:
                break
        self.assertIn(b"ping", got)
        self.assertEqual(got.count(b"\r\n"), got.count(b"\n"))           # one Enter stays one Enter
        r = self.client.get(f"/system/terminal/{sid}/transcript/")
        self.assertIn("ping", r.content.decode())
        self.client.post(f"/system/terminal/{sid}/stop/")

    def test_only_admins(self):
        from apps.core.models import UserProfile
        op = get_user_model().objects.create_user("op", password="pw")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertIn(self.client.get("/system/terminal/").status_code, (302, 403))
