"""When the root agent stops answering ("agent unreachable: timed out").

Found in the field: the health watch never ran on a real box (EHS_DRY_RUN=0 read as "yes"), so nothing pinged the
agent's watchdog and systemd restarted it every 5 minutes; the agent restored its configuration before it answered,
so pages timed out; and with the agent hung nobody could restart it — not the web app, not the console menu."""
import os
import socket
import socketserver
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from agent import health as H
from agent import client as agent_client
from agent.core import Agent, RecordingRunner


class DryRunTests(TestCase):
    def test_ehs_dry_run_0_means_a_real_box(self):
        for value, dry in (("0", False), ("", False), ("no", False), ("1", True), ("true", True), (" Yes ", True)):
            with mock.patch.dict(os.environ, {"EHS_DRY_RUN": value}):
                self.assertEqual(H.dry_run(), dry, value)
                self.assertEqual(H.Health(Agent(runner=RecordingRunner(), state_file="/dev/null")).enabled, not dry)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(H.dry_run())


class _Answering(socketserver.StreamRequestHandler):
    def handle(self):
        for raw in self.rfile:
            self.wfile.write(b'{"ok": true, "result": {"pong": true}}\n')
            self.wfile.flush()


class _Silent(socketserver.StreamRequestHandler):
    def handle(self):
        self.rfile.readline()
        time.sleep(1.5)                                   # never answers in time


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class WatchdogAnswersTests(TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for name, val in (("DATA", Path(self.dir)), ("EVENTS", Path(self.dir, "health-events.jsonl")),
                          ("BEAT_FILE", Path(self.dir, "heartbeat.json")),
                          ("STUCK_FILE", Path(self.dir, "agent-stuck.txt"))):
            p = mock.patch.object(H, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.agent = Agent(runner=RecordingRunner(), state_file="/dev/null")
        self.h = H.Health(self.agent)
        self.notify = os.path.join(self.dir, "notify")
        self.sd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sd.bind(self.notify)
        self.sd.settimeout(0.3)
        self.addCleanup(self.sd.close)
        self.h.notify = self.notify
        env = mock.patch.dict(os.environ, {"WATCHDOG_USEC": "300000000"})
        env.start()
        self.addCleanup(env.stop)

    def serve(self, handler):
        path = os.path.join(self.dir, f"agent-{handler.__name__}.sock")
        srv = _Server(path, handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return path

    def pinged(self):
        try:
            return self.sd.recv(64) == b"WATCHDOG=1"
        except socket.timeout:
            return False

    def test_it_asks_the_agent_itself(self):
        self.assertTrue(self.h.answers())                                 # no socket (tests, dry-run): fine
        self.agent.socket_path = self.serve(_Answering)
        self.assertTrue(self.h.answers())
        self.agent.socket_path = self.serve(_Silent)
        t = time.monotonic()
        self.assertFalse(self.h.answers(timeout=0.3))
        self.assertLess(time.monotonic() - t, 1.2)
        self.agent.socket_path = os.path.join(self.dir, "nobody.sock")
        self.assertFalse(self.h.answers())

    def test_no_watchdog_ping_once_it_stops_answering_and_where_it_was_stuck_is_kept(self):
        self.agent.socket_path = self.serve(_Answering)
        self.h.beat(10, 10)
        self.assertTrue(self.pinged())
        self.assertEqual(self.h.events, [])

        self.h.answers = lambda: False                                    # the part that answers is stuck…
        self.h.beat(10, 10)
        self.assertTrue(self.pinged(), "under a minute: still pinged (a slow moment is not a hang)")
        self.h.answered = time.monotonic() - H.DEAF - 1
        self.h.beat(10, 10)
        self.assertFalse(self.pinged(), "…the health thread is alive, but systemd must restart the agent")
        e = self.h.events[-1]
        self.assertEqual((e["kind"], e["severity"]), ("deaf", "critical"))
        self.assertIn("stopped answering", e["title"])
        self.assertIn("systemd restarts the service by itself", e["advice"])
        self.assertIn("--- thread", e["line"])
        self.assertIn("ehs-agent not answering", H.STUCK_FILE.read_text())
        self.h.beat(10, 10)
        self.assertEqual(len([x for x in self.h.events if x["kind"] == "deaf"]), 1, "told once")

        self.h.answers = lambda: True                                     # it answers again
        self.h.beat(10, 10)
        self.assertTrue(self.pinged())
        self.assertFalse(self.h.deaf_reported)

    def test_the_restore_at_start_may_hold_the_lock_longer(self):
        self.agent.holder = {"cmd": "restore at start", "since": time.monotonic() - H.STUCK - 5, "at": time.time(),
                             "tid": threading.get_ident()}
        self.h.beat(10, 10)
        self.assertTrue(self.pinged())
        self.agent.holder["since"] = time.monotonic() - H.RESTORE_STUCK - 5
        self.h.beat(10, 10)
        self.assertFalse(self.pinged())
        e = self.h.events[-1]
        self.assertEqual(e["kind"], "busy")
        self.assertIn("restore at start", e["title"])
        self.assertIn("test_the_restore_at_start_may_hold_the_lock_longer", e["line"])   # the holder's own stack

    def test_self_healing_waits_for_the_restore(self):
        with mock.patch("agent.heal.tick") as tick:
            self.agent.restoring = True
            self.h.heal()
            tick.assert_not_called()
            self.agent.restoring = False
            self.h.heal()
            tick.assert_called_once()


class RestoreTests(TestCase):
    def test_restore_runs_under_the_lock_while_the_agent_answers(self):
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        a.state["last_bundle"] = {"files": {}}
        a.state["clients"] = {"10.0.0.5": {}}
        go, inside = threading.Event(), threading.Event()
        seen = {}

        def apply(bundle):
            seen.update(holder=dict(a.holder), restoring=a.restoring)
            inside.set()
            go.wait(5)
        with mock.patch.object(a, "_apply_bundle", apply):
            t = threading.Thread(target=a.restore, name="restore")
            t.start()
            self.assertTrue(inside.wait(5))
            r = a.handle({"cmd": "ping"})                         # answered at once, during the restore
            self.assertTrue(r["ok"])
            self.assertTrue(r["result"]["restoring"])
            go.set()
            t.join(5)
        self.assertEqual(seen["holder"]["cmd"], "restore at start")
        self.assertTrue(seen["restoring"])
        self.assertFalse(a.restoring)
        self.assertIsNone(a.holder)

    def test_a_failing_restore_never_stops_the_agent(self):
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        self.assertFalse(a.restore())                             # nothing to restore
        a.state["last_bundle"] = {"files": {}}
        with mock.patch.object(a, "_apply_bundle", side_effect=RuntimeError("nft: syntax error")):
            self.assertFalse(a.restore())
        self.assertFalse(a.restoring)
        self.assertIsNone(a.holder)

    def test_logins_wait_for_the_restore_instead_of_finding_nobody(self):
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        a.state["last_bundle"] = {"files": {}}
        go = threading.Event()
        order = []
        with mock.patch.object(a, "_apply_bundle", lambda b: (go.wait(5), order.append("restored"))):
            t = threading.Thread(target=a.restore)
            t.start()
            time.sleep(0.05)

            def login():
                with a.held("hs_login"):
                    order.append("login")
            lt = threading.Thread(target=login)
            lt.start()
            time.sleep(0.1)
            self.assertEqual(order, [], "the login waits for the lock")
            go.set()
            t.join(5)
            lt.join(5)
        self.assertEqual(order, ["restored", "login"])


class RestartFromTheAppTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(DRY_RUN=False)
    def test_exactly_the_two_allowed_commands(self):
        from apps.core import health
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch("apps.core.health.subprocess.run", run):
            ok, msg = health.restart_agent(by="admin")
        self.assertTrue(ok)
        self.assertEqual(calls, [["sudo", "-n", "/usr/bin/systemctl", "reset-failed", "ehs-agent.service"],
                                 ["sudo", "-n", "/usr/bin/systemctl", "--no-block", "restart", "ehs-agent.service"]])
        self.assertIn("stay logged in", msg)
        self.assertEqual(cache.get(health.KICK_KEY)["by"], "admin")

    @override_settings(DRY_RUN=False)
    def test_a_box_without_the_rule_yet_says_what_to_do(self):
        from apps.core import health
        with mock.patch("apps.core.health.subprocess.run",
                        return_value=mock.Mock(returncode=1, stdout="", stderr="sudo: a password is required")):
            ok, msg = health.restart_agent(by="admin")
        self.assertFalse(ok)
        self.assertIn("unplug it for 10 seconds", msg)

    def test_the_sudo_rule_allows_only_that(self):
        from agent.shell import SUDO_RULE
        lines = [x for x in SUDO_RULE.splitlines() if "ehs-agent.service" in x]
        self.assertEqual(len(lines), 2)
        self.assertIn("ehs ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart ehs-agent.service, "
                      "/usr/bin/systemctl reset-failed ehs-agent.service", SUDO_RULE)
        self.assertIn("ehsconsole ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart ehs-agent.service, "
                      "/usr/bin/systemctl reset-failed ehs-agent.service, /usr/bin/systemctl reboot, "
                      "/usr/bin/systemctl poweroff", SUDO_RULE)
        for x in lines:
            self.assertNotIn("*", x)


class HealthPageRestartTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(self.u)

        def call(cmd, **kw):
            raise agent_client.AgentError("agent unreachable: timed out")
        p = mock.patch("agent.client.call", call)
        p.start()
        self.addCleanup(p.stop)

    def test_the_page_offers_the_restart_and_does_it(self):
        r = self.client.get("/system/health/")
        self.assertContains(r, "The hotspot service doesn&#x27;t answer")
        self.assertContains(r, "Restart the hotspot service")
        self.assertContains(r, "agent unreachable: timed out")
        r = self.client.post("/system/health/", {"action": "restart_agent"}, follow=True)
        self.assertContains(r, "would restart now")                   # dry run in tests
        r = self.client.get("/system/health/")
        self.assertContains(r, "It was just restarted and is starting up")
        self.assertContains(r, "last restarted from here by admin")

    def test_operators_may_not(self):
        op = get_user_model().objects.create_user("op", "o@b.c", "pw")
        from apps.core.models import UserProfile
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertEqual(self.client.post("/system/health/", {"action": "restart_agent"}).status_code, 403)


class SelfHealingRestartsTheAgentTests(TestCase):
    def setUp(self):
        cache.clear()
        from apps.healing.models import HealSettings
        self.s = HealSettings.get()
        self.restart = mock.patch("apps.core.health.restart_agent", return_value=(True, "restarting")).start()
        self.notify = mock.patch("apps.monitoring.services.notify").start()
        mock.patch("apps.updates.services.updater_status", return_value={}).start()
        mock.patch("apps.healing.services.push", side_effect=__import__(
            "apps.healing.services", fromlist=["x"]).HealError("agent unreachable: timed out")).start()
        mock.patch("apps.healing.routers.tick", return_value={}).start()
        self.addCleanup(mock.patch.stopall)

    def tick(self, minutes):
        import datetime

        from apps.healing import services
        at = datetime.datetime.fromtimestamp(self.t0 + minutes * 60, tz=datetime.timezone.utc)
        return services.tick(now=at)

    def test_after_five_minutes_without_an_answer_it_is_restarted_once(self):
        from apps.healing.models import HealSettings
        self.t0 = time.time()
        self.assertIsNone(self.tick(0)["restarted"])
        self.assertIsNone(self.tick(4)["restarted"])
        self.assertTrue(self.tick(5)["restarted"])
        self.restart.assert_called_once_with(by="self-healing")
        log = HealSettings.get().router_log
        self.assertEqual(log[-1]["kind"], "agent")
        self.assertIn("didn't answer for 5 min: self-healing restarted it", log[-1]["title"])
        self.notify.assert_called()
        cache.set("ehs:agent:kicked", {"at": self.t0 + 5 * 60, "by": "self-healing", "ok": True})
        self.assertIsNone(self.tick(20)["restarted"], "at most once per half hour")
        self.assertEqual(self.restart.call_count, 1)

    def test_not_when_self_healing_is_off_or_an_update_runs(self):
        self.t0 = time.time()
        self.s.mode = "off"
        self.s.save()
        self.tick(0)
        self.assertIsNone(self.tick(10)["restarted"])
        self.s.mode = "auto"
        self.s.save()
        with mock.patch("apps.updates.services.updater_status", return_value={"state": "running"}):
            self.assertIsNone(self.tick(11)["restarted"])
        self.restart.assert_not_called()

    def test_an_answer_starts_the_count_again(self):
        from apps.healing import services
        self.t0 = time.time()
        self.tick(0)
        with mock.patch("apps.healing.services.push", return_value={"log": []}), \
                mock.patch("apps.healing.services.tell", return_value=0):
            self.tick(3)
        self.assertIsNone(cache.get(services.AGENT_DOWN_KEY))
        self.assertIsNone(self.tick(6)["restarted"], "down again only since minute 6")
        self.restart.assert_not_called()


class ConsoleTests(TestCase):
    def test_reboot_works_without_the_agent(self):
        from apps.core import console
        with mock.patch("agent.client.call", side_effect=agent_client.AgentError("agent unreachable: timed out")), \
                mock.patch("apps.core.console.subprocess.run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch("builtins.print"):
            self.assertTrue(console.power("reboot"))
        self.assertEqual(run.call_args[0][0], ["sudo", "-n", "/usr/bin/systemctl", "reboot"])
        with mock.patch("agent.client.call", return_value={"scheduled": "reboot"}), \
                mock.patch("apps.core.console.subprocess.run") as run:
            self.assertTrue(console.power("reboot"))
        run.assert_not_called()

    def test_the_menu_can_restart_the_service(self):
        from apps.core import console
        self.assertIn("23", [k for k, _, _ in console.OPTIONS])
        with mock.patch("builtins.input", return_value="y"), mock.patch("builtins.print") as out, \
                mock.patch("apps.core.health.restart_agent", return_value=(True, "restarting")) as r:
            console.restart_service()
        r.assert_called_once_with(by="console")
        self.assertIn("restarting", str(out.call_args))
