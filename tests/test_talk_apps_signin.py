"""EHS Talk: the apps sign in over the call server's WebSocket — "calls are not going through".

Found in the field, reproduced on Asterisk 20.6 (Ubuntu 24.04): the asterisk package loads the old chan_sip driver,
which takes the "sip" WebSocket protocol, so the PJSIP WebSocket transport the apps use declines to load.  Every app
sign-in got 403 Forbidden and every call 488.  The agent now writes its own modules.conf without chan_sip and, when
the apps' WebSocket is not running, restarts the call server as soon as no call is going on."""
import os
import shutil
import tempfile
import threading
import time
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from agent import talk as T
from agent.core import Agent, RecordingRunner
from apps.talk import asterisk
from tests import talk_rig


class _Runner:
    """A runner that is not the dry-run one (so the agent takes the real path), recording what it runs."""

    def __init__(self):
        self.commands, self.files = [], {}

    def run(self, cmd, input_text=None, timeout=60, check=False):
        self.commands.append(cmd)
        return 0, "", ""

    def read(self, path):
        return self.files.get(path)

    def write(self, path, content, mode=0o644):
        self.files[path] = content

    def remove(self, path):
        self.files.pop(path, None)

    def listdir(self, path, prefix=""):
        return []


class AgentTests(SimpleTestCase):
    def setUp(self):
        self.etc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.etc, ignore_errors=True)
        p = mock.patch.object(T, "ETC", self.etc)
        p.start()
        self.addCleanup(p.stop)
        self.ws, self.calls = False, 0

        def cli(cmd, timeout=15):
            if cmd == "core show version":
                return 0, "Asterisk 20.6.0"
            if cmd.startswith("module show like"):
                state = "Running" if self.ws else "Not Running"
                return 0, f"Module Description Use Count Status\n{T.WS_MODULE} PJSIP WebSocket Transport Support 0 {state}"
            if cmd == "core show channels count":
                return 0, f"{self.calls} active channels\n{self.calls} active calls\n7 calls processed\n"
            return 0, ""
        p = mock.patch.object(T, "_cli", side_effect=cli)
        self.cli = p.start()
        self.addCleanup(p.stop)
        self.agent = Agent(runner=_Runner(), state_file="/dev/null")

    def apply(self):
        return self.agent.cmd_talk_apply(files={"pjsip.conf": "[global]\ntype=global\n"})

    def test_modules_conf_never_loads_chan_sip(self):
        self.ws = True
        r = self.apply()
        self.assertTrue(r["modules"])
        text = open(os.path.join(self.etc, "modules.conf")).read()
        self.assertEqual(text, T.MODULES_CONF)
        self.assertIn("\nnoload => chan_sip.so\n", text)
        self.assertIn("autoload=yes", text)
        self.assertFalse(self.apply()["modules"], "written once")
        self.assertEqual(self.agent.runner.commands, [], "the apps' WebSocket runs: nothing restarted")
        self.assertTrue(r["ws"])

    def test_the_call_server_restarts_once_when_the_apps_cannot_sign_in(self):
        r = self.apply()
        self.assertEqual((r["ws"], r["ws_fix"]), (False, "restarted"))
        self.assertIn("systemctl restart asterisk", self.agent.runner.commands[-1])
        self.assertEqual(self.apply()["ws_fix"], "waiting: restarted less than 10 minutes ago")
        self.assertEqual(len(self.agent.runner.commands), 1)
        self.agent.state["talk"]["ws_fix_at"] = time.time() - T.WS_FIX_EVERY - 1
        self.calls = 2
        self.assertEqual(self.apply()["ws_fix"], "waiting for 2 calls to end", "a desk phone call is never cut")
        self.assertEqual(len(self.agent.runner.commands), 1)

    def test_status_says_whether_the_apps_can_sign_in(self):
        self.assertFalse(self.agent.cmd_talk_status()["ws"])
        self.ws = True
        self.assertTrue(self.agent.cmd_talk_status()["ws"])
        self.assertTrue(Agent(runner=RecordingRunner(), state_file="/dev/null").cmd_talk_status()["ws"])

    def test_an_apply_that_writes_the_call_server_files_writes_modules_conf_first(self):
        self.agent._apply_bundle({"files": {"/etc/asterisk/pjsip.conf": "[global]\n"}, "cmds": ["true"]})
        self.assertEqual(open(os.path.join(self.etc, "modules.conf")).read(), T.MODULES_CONF)

    def test_the_web_app_still_may_not_send_modules_conf(self):
        with self.assertRaises(ValueError):
            self.agent.cmd_talk_apply(files={"modules.conf": "[modules]\nload => chan_sip.so\n"})


class WebAppTests(TestCase):
    def setUp(self):
        cache.clear()
        from apps.core.models import Module
        Module.objects.update_or_create(key="talk", defaults={"enabled": True})
        from apps.core.modules import invalidate
        invalidate()

    def test_the_files_go_again_until_the_apps_can_sign_in(self):
        from apps.talk import core
        sent = []

        def call(cmd, **kw):
            sent.append(cmd)
            return {"written": [], "ws": self.ws, "ws_fix": "waiting for 1 call to end"}
        self.ws = False
        with mock.patch("agent.client.call", side_effect=call):
            core.apply()
            core.apply()
            self.assertEqual(sent, ["talk_apply", "talk_apply"], "not remembered while the apps can't sign in")
            self.ws = True
            core.apply()
            core.apply()
        self.assertEqual(sent, ["talk_apply"] * 3)

    def test_the_calls_page_says_so(self):
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(u)
        live = {"running": True, "ws": False, "contacts": {}, "calls": []}
        with mock.patch("apps.talk.core.status", return_value=live):
            r = self.client.get("/talk/")
        self.assertContains(r, "Call server running · the apps can't sign in yet")
        self.assertContains(r, "Desk phones are not affected")


class AppSignInTests(SimpleTestCase):
    """A real Asterisk with the box's files: apps sign in over the WebSocket and call each other."""

    def setUp(self):
        if not talk_rig.asterisk_available():
            self.skipTest("Asterisk is not installed here")
        self.boxes = []

    def tearDown(self):
        for b in self.boxes:
            b.stop()

    def state(self, n):
        users = [("1001", "Awa", "secretAwa_1", "onnet"), ("1002", "Musa", "secretMusa_2", "onnet"),
                 ("1003", "Support desk", "secretStaff_3", "onnet")]
        return {"qualify": 0, "site": "21", "bind": f"127.0.0.{n}", "sip_port": 25000 + n, "ws_port": 18900 + n,
                "rtp": (21000 + 100 * n, 21099 + 100 * n), "echo": "600",
                "support": {"number": "100", "ring": 8, "members": ["1003"]},
                "users": [{"number": u, "name": nm, "secret": s, "access": a, "webrtc": True} for u, nm, s, a in users],
                "partners": []}

    def start(self, n, **kw):
        b = talk_rig.Box(f"apps{n}", f"127.0.0.{n}").start(asterisk.render(self.state(n)), **kw)
        self.boxes.append(b)
        return b

    def phones(self, n, *users):
        from tests.talk_ws import Phone
        secrets = {"1001": "secretAwa_1", "1002": "secretMusa_2", "1003": "secretStaff_3"}
        out = []
        for u in users:
            p = Phone(18900 + n, u, secrets[u]).open()
            self.addCleanup(p.close)
            out.append(p)
        return out

    def test_apps_sign_in_and_call_each_other(self):
        box = self.start(16)
        self.assertIn(" Running", box.cli(f"module show like {T.WS_MODULE}"))
        self.assertNotIn("chan_sip.so", box.cli("module show like chan_sip"))
        a, b, s = self.phones(16, "1001", "1002", "1003")
        for p in (a, b, s):
            self.assertEqual(p.register(), "SIP/2.0 200 OK", p.user)

        def answering(phone):
            got = []
            t = threading.Thread(target=lambda: got.append(phone.answer_next()))
            t.start()
            return t, got
        t, rang = answering(b)
        self.assertEqual(a.call("1002"), "SIP/2.0 200 OK")
        t.join(10)
        self.assertTrue(rang and rang[0].startswith("INVITE sip:1002@"), rang)
        self.assertEqual(a.hangup(), "SIP/2.0 200 OK")

        t, rang = answering(b)
        self.assertEqual(a.call("211002"), "SIP/2.0 200 OK", "the site code in front")
        t.join(10)
        a.hangup()
        self.assertEqual(a.call("600"), "SIP/2.0 200 OK", "the echo test")
        a.hangup()
        t, rang = answering(s)
        self.assertEqual(a.call("100"), "SIP/2.0 200 OK", "the support line rings the support desk")
        t.join(10)
        a.hangup()
        self.assertEqual(a.call("1009"), "SIP/2.0 480 Temporarily Unavailable", "nobody has that number")

    def test_with_the_package_modules_the_apps_could_not_sign_in(self):
        """The field's state: Ubuntu's modules.conf (chan_sip loads) — what the agent's own modules.conf prevents."""
        box = self.start(17, modules=talk_rig.package_modules(),
                         extra={"sip.conf": "[general]\nudpbindaddr=127.0.0.17:25117\ntcpenable=no\n"})
        if "chan_sip.so" not in box.cli("module show like chan_sip"):
            self.skipTest("this Asterisk has no chan_sip (22 and later): the trouble can't happen there")
        self.assertIn("Not Running", box.cli(f"module show like {T.WS_MODULE}"))
        a, = self.phones(17, "1001")
        self.assertEqual(a.register(), "SIP/2.0 403 Forbidden")
