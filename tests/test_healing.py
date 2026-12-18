"""Self-healing: stopped services come back (the call server included), the box restarts itself only when it is
really in trouble — at most once every 5 hours, at a quiet moment, after a warning — and the owner decides."""
import json
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings

from agent import heal as H
from agent.core import Agent, RecordingRunner

HOUR = 3600


class Box(RecordingRunner):
    """A box whose services are in the states the test sets; it records what the guard asks systemd to do."""

    def __init__(self):
        super().__init__()
        self.units = {u: ("active", "enabled") for u in H.CRITICAL}

    def run(self, cmd, input_text=None, timeout=60, check=False):
        super().run(cmd, input_text, timeout, check)
        if cmd.startswith("systemctl show"):
            names = [w.removesuffix(".service") for w in cmd.split() if w.endswith(".service")]
            return 0, "\n\n".join(f"Id={u}.service\nActiveState={self.units[u][0]}\nUnitFileState={self.units[u][1]}\n"
                                  "LoadState=loaded" if u in self.units else
                                  f"Id={u}.service\nActiveState=inactive\nUnitFileState=\nLoadState=not-found"
                                  for u in names), ""
        if cmd.startswith("journalctl -u asterisk"):
            return 0, "ERROR[123]: chan_pjsip: Unable to bind transport 0.0.0.0:5060\n", ""
        return 0, "", ""

    def started(self, unit):
        return sum(1 for c in self.commands if f"systemctl start --no-block {unit}.service" in c)

    @property
    def rebooted(self):
        return any("systemctl reboot" in c for c in self.commands)


def history(now, minutes=30, **values):
    """Health samples every 10 s for the last `minutes`, with these values."""
    return [{"t": now - i * 10, **values} for i in range(minutes * 6)]


class GuardTestCase(TestCase):
    def setUp(self):
        self.box = Box()
        self.agent = Agent(runner=self.box, state_file="/dev/null")
        self.g = H._guard(self.agent)
        self.up = 10 * HOUR
        tmp = tempfile.mkdtemp()
        self.p = [mock.patch.object(H.Guard, "uptime", lambda g: self.up),
                  mock.patch.object(H.Guard, "boot_id", lambda g: "boot-1"),
                  mock.patch.object(H, "UPD_STATUS", Path(tmp, "status.json"))]
        for p in self.p:
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.now = time.time()
        self.policy(mode="auto")

    def policy(self, **kw):
        self.agent.cmd_heal_policy(dict({"mode": "auto", "gap_h": 5, "countdown_min": 5, "max_wait_h": 6,
                                         "units": ["asterisk"], "quiet": False, "calls": 0, "app_ok": True}, **kw))

    def tick(self, at=0, **sample):
        t = self.now + at
        return self.g.tick(now=t, history=history(t, **sample) if sample else [], events=[])

    def kinds(self):
        return [e["kind"] for e in self.g.st["log"]]


class ServiceHealingTests(GuardTestCase):
    def test_the_call_server_is_started_again(self):
        self.box.units["asterisk"] = ("failed", "enabled")
        self.tick()
        self.assertEqual(self.box.started("asterisk"), 0)              # seen down once: look again a minute later
        self.tick(60)
        self.assertEqual(self.box.started("asterisk"), 1)
        self.assertIn("Call server (EHS Talk) had stopped", self.g.st["log"][-1]["title"])
        self.tick(90)
        self.assertEqual(self.box.started("asterisk"), 1)              # 1 minute before the second try
        self.box.units["asterisk"] = ("active", "enabled")
        self.tick(180)
        self.assertEqual(self.g.st["log"][-1]["title"], "Call server (EHS Talk) runs again")
        self.assertEqual(self.agent.cmd_heal_status()["units"]["asterisk"]["healed"], 1)
        self.assertFalse(self.box.rebooted)                           # a service is never a reason to restart the box…

    def test_gives_up_after_three_tries_and_says_why(self):
        self.box.units["asterisk"] = ("failed", "enabled")
        for t in (0, 60, 120, 400, 800, 860):                         # seen, then tries at 1 and 5 min
            self.tick(t)
        self.assertEqual(self.box.started("asterisk"), 3)
        gave = [e for e in self.g.st["log"] if e["kind"] == "gave_up"]
        self.assertEqual(len(gave), 1)
        self.assertIn("Unable to bind transport", gave[0]["detail"])
        self.tick(1200)
        self.assertEqual(self.box.started("asterisk"), 3)              # resting for 30 minutes
        need = self.agent.cmd_heal_status()["need"]
        self.assertEqual(need["level"], "soon")                       # …unless it won't start: then a restart, when quiet
        self.assertIn("will not start again", need["reasons"][0]["title"])

    def test_switched_off_services_and_updates_are_left_alone(self):
        self.box.units["asterisk"] = ("inactive", "disabled")         # the Talk module is off
        self.tick()
        self.tick(60)
        self.assertEqual(self.box.started("asterisk"), 0)
        self.box.units["nginx"] = ("failed", "enabled")
        H.UPD_STATUS.write_text(json.dumps({"state": "running"}))      # an update stops services itself
        self.tick(120)
        self.tick(180)
        self.assertEqual(self.box.started("nginx"), 0)
        H.UPD_STATUS.unlink()
        self.tick(240)
        self.tick(300)
        self.assertEqual(self.box.started("nginx"), 1)

    def test_stuck_starting_is_freed_and_dnsmasq_climbs_a_step_first(self):
        """TapTap K, 18 Dec 2026: “DHCP & DNS (dnsmasq) — activating” for hours; "activating" counted as fine."""
        self.box.units["dnsmasq"] = ("activating", "enabled")
        self.tick()
        self.tick(60)
        self.assertFalse(any("restart --no-block dnsmasq" in c for c in self.box.commands))   # starting is allowed
        self.tick(130)
        self.assertTrue(any("dnsmasq-guard.sh --repair" in c for c in self.box.commands))
        self.assertTrue(any("systemctl restart --no-block dnsmasq.service" in c for c in self.box.commands))
        self.assertIn("is stuck starting", " ".join(e["title"] for e in self.g.st["log"]))
        self.assertEqual(self.agent.cmd_heal_status()["units"]["dnsmasq"]["state"], "activating")
        self.box.units["dnsmasq"] = ("active", "enabled")
        self.tick(200)
        self.assertFalse(any("--healthy" in c for c in self.box.commands))
        self.tick(330)                                                   # two minutes running: remembered as good
        self.assertTrue(any("dnsmasq-guard.sh --healthy" in c for c in self.box.commands))
        self.assertIn("DHCP & DNS (dnsmasq) runs again", self.g.st["log"][-1]["title"])

    def test_mode_off_does_nothing(self):
        self.policy(mode="off")
        self.box.units["dnsmasq"] = ("failed", "enabled")
        for t in (0, 60, 120):
            self.tick(t)
        self.assertEqual(self.box.started("dnsmasq"), 0)


class RestartTheBoxTests(GuardTestCase):
    def test_one_bad_minute_is_not_enough(self):
        t = self.now
        hist = history(t, mem_avail_pct=40) + [{"t": t, "mem_avail_pct": 1}]
        self.g.tick(now=t, history=hist, events=[])
        self.assertIsNone(self.g.st.get("need"))

    def test_memory_nearly_gone_restarts_after_the_warning(self):
        self.tick(mem_avail_pct=2, memory_full60=40)
        st = self.agent.cmd_heal_status()
        self.assertEqual(st["need"]["level"], "now")
        p = st["pending"]
        self.assertEqual((p["kind"], round(p["at"] - self.now)), ("auto", 300))      # 5-minute warning
        self.assertIn("Memory nearly gone", p["why"])
        self.tick(200, mem_avail_pct=2)
        self.assertFalse(self.box.rebooted)
        self.tick(301, mem_avail_pct=2)
        self.assertTrue(self.box.rebooted)
        self.assertEqual(self.g.st["rebooting"]["kind"], "auto")
        # after the restart (a new boot): back, and the reason is remembered
        with mock.patch.object(H.Guard, "boot_id", lambda g: "boot-2"):
            self.up = 120
            self.tick(600)
        self.assertEqual(self.g.st["log"][-1]["kind"], "back")
        self.assertIn("Memory nearly gone", self.agent.cmd_heal_status()["last_restart"]["why"])

    def test_never_within_five_hours_of_the_last_start(self):
        self.up = 2 * HOUR
        self.tick(mem_avail_pct=2)
        st = self.agent.cmd_heal_status()
        self.assertEqual(st["need"]["level"], "now")
        self.assertIsNone(st["pending"])
        self.assertAlmostEqual(st["earliest"], self.now - 2 * HOUR + 5 * HOUR, delta=5)
        self.up = 5 * HOUR + 60
        self.tick(60, mem_avail_pct=2)
        self.assertIsNotNone(self.agent.cmd_heal_status()["pending"])

    def test_a_restart_that_can_wait_waits_for_a_quiet_moment(self):
        self.tick(cpu_some60=97)
        st = self.agent.cmd_heal_status()
        self.assertEqual(st["need"]["level"], "soon")
        self.assertIsNone(st["pending"])                              # 40 customers online: not now
        self.policy(quiet=True)                                       # the app: few customers now
        self.tick(60, cpu_some60=97)
        self.assertEqual(self.agent.cmd_heal_status()["pending"]["kind"], "auto")

    def test_but_not_for_ever(self):
        self.tick(cpu_some60=97)
        self.tick(6 * HOUR + 60, cpu_some60=97)
        self.assertIsNotNone(self.agent.cmd_heal_status()["pending"])

    def test_calls_hold_a_restart(self):
        self.policy(calls=2)
        self.tick(mem_avail_pct=2)
        self.tick(301, mem_avail_pct=2)
        self.assertFalse(self.box.rebooted)
        self.assertIn("2 calls going on", self.g.st["log"][-1]["title"])
        self.tick(301 + H.NOW_CALL_WAIT + 1, mem_avail_pct=2)          # "now" trouble does not wait for ever
        self.assertTrue(self.box.rebooted)

    def test_it_goes_away_by_itself(self):
        self.tick(mem_avail_pct=2)
        self.assertIsNotNone(self.agent.cmd_heal_status()["pending"])
        self.tick(120, mem_avail_pct=50)
        self.assertIsNone(self.agent.cmd_heal_status()["pending"])
        self.assertEqual(self.g.st["log"][-1]["title"], "No restart needed any more")

    def test_never_twice_a_day_for_the_same_trouble(self):
        for i in range(2):
            self.g.st.setdefault("log", []).append({"id": f"r{i}", "at": self.now - (i + 1) * 6 * HOUR, "kind": "reboot",
                                     "by": "auto", "keys": ["memory"], "title": "Restarting the box"})
        self.tick(mem_avail_pct=2)
        st = self.agent.cmd_heal_status()
        self.assertIsNone(st["pending"])
        self.assertEqual(self.g.st["log"][-1]["kind"], "stopped")
        self.assertIn("stops trying", self.g.st["log"][-1]["title"])

    def test_ask_mode_waits_for_the_owner(self):
        self.policy(mode="ask")
        self.tick(mem_avail_pct=2)
        st = self.agent.cmd_heal_status()
        self.assertEqual(st["need"]["level"], "now")
        self.assertIsNone(st["pending"])
        self.agent.cmd_heal_action("approve_quiet", by="Awa")
        self.tick(60, mem_avail_pct=2)
        self.assertIsNone(self.agent.cmd_heal_status()["pending"])     # not quiet yet
        self.policy(mode="ask", quiet=True)
        self.assertEqual(self.agent.cmd_heal_status()["pending"]["kind"], "approved")

    def test_owner_postpones_cancels_and_restarts(self):
        self.tick(mem_avail_pct=2)
        at = self.agent.cmd_heal_status()["pending"]["at"]
        self.agent.cmd_heal_action("postpone", minutes=60, by="Awa")
        self.assertAlmostEqual(self.agent.cmd_heal_status()["pending"]["at"], at + 3600, delta=1)
        self.agent.cmd_heal_action("cancel", by="Awa")
        self.tick(60, mem_avail_pct=2)
        st = self.agent.cmd_heal_status()
        self.assertIsNone(st["pending"])
        self.assertGreater(st["cancel_until"], self.now + 5 * HOUR)
        self.up = 1 * HOUR                                            # the owner is never held by the 5 hours
        self.agent.cmd_heal_action("restart_now", by="Awa")
        self.assertTrue(self.box.rebooted)
        self.assertIn("asked by Awa", self.g.st["rebooting"]["why"])

    def test_services_only_mode_never_restarts_the_box(self):
        self.policy(mode="services")
        self.tick(mem_avail_pct=2)
        self.tick(400, mem_avail_pct=2)
        self.assertFalse(self.box.rebooted)
        self.assertEqual(self.agent.cmd_heal_status()["need"]["level"], "now")

    def test_planned_restarts(self):
        lt = time.localtime(self.now)
        at = f"{lt.tm_hour:02d}:{lt.tm_min:02d}"
        self.policy(schedules=[{"days": list(range(7)), "at": at}], countdown_min=5)
        self.up = 2 * HOUR                                             # restarted 2 h ago anyway: skipped
        self.tick()
        self.assertIn("skipped", self.g.st["log"][-1]["title"])
        self.g.st["sched_done"] = {}
        self.up = 30 * HOUR
        self.tick(1)
        p = self.agent.cmd_heal_status()["pending"]
        self.assertEqual(p["kind"], "schedule")
        self.assertLessEqual(p["at"] - self.now, 121)                 # planned: a short warning
        self.tick(200)
        self.assertTrue(self.box.rebooted)

    def test_policy_is_checked(self):
        pol = H.clean_policy({"mode": "reboot-all", "gap_h": 0, "units": ["asterisk", "sshd", "rm -rf"],
                              "schedules": [{"days": [9, 1], "at": "25:00"}, {"days": [6], "at": "04:30"}]})
        self.assertEqual((pol["mode"], pol["gap_h"], pol["units"]), ("auto", 2, ["asterisk"]))
        self.assertEqual(pol["schedules"], [{"days": [6], "at": "04:30"}])
        with self.assertRaises(ValueError):
            self.agent.cmd_heal_service("sshd")


class CallServerStartTests(TestCase):
    def test_apply_starts_a_call_server_that_stopped_even_when_nothing_changed(self):
        from agent import talk
        box = Box()
        a = Agent(runner=box, state_file="/dev/null")
        with mock.patch.object(talk, "_is_dry", return_value=False), \
                mock.patch.object(talk, "_cli", return_value=(1, "Unable to connect to remote asterisk")), \
                mock.patch("builtins.open", mock.mock_open(read_data="same")), \
                mock.patch.object(talk.os, "makedirs"):
            r = talk.cmd_talk_apply(a, {"pjsip.conf": "same"})
        self.assertEqual(r["written"], [])
        self.assertTrue(r["started"])
        self.assertTrue(any("systemctl enable --now asterisk" in c for c in box.commands))

    def test_the_call_server_restarts_after_a_crash(self):
        from engine import power
        self.assertIn("Restart=on-failure", power.DROPINS["asterisk.service"])


@override_settings(DRY_RUN=True)
class HealingAppTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        from agent import client
        client._dry_agent = None if hasattr(client, "_dry_agent") else None
        self.admin = get_user_model().objects.create_superuser("owner", "owner@kunda.gm", "Str0ng-pass!")
        self.client.force_login(self.admin)
        self.notify = mock.patch("apps.monitoring.services.notify").start()
        self.addCleanup(mock.patch.stopall)

    def test_policy_names_the_call_server_when_talk_is_on(self):
        from apps.core.models import Module
        from apps.healing import services as S
        Module.objects.update_or_create(key="talk", defaults={"enabled": True})
        cache.clear()
        pol = S.policy()
        self.assertIn("asterisk", pol["units"])
        self.assertEqual((pol["mode"], pol["gap_h"]), ("auto", 5))

    def test_the_box_learns_its_quiet_hour(self):
        import datetime

        from django.utils import timezone

        from apps.healing import services as S
        from apps.healing.models import HealSettings
        s = HealSettings.get()
        base = timezone.localtime().replace(minute=0, second=0, microsecond=0)
        for day in range(2):
            for h in range(24):
                t = base.replace(hour=h) - datetime.timedelta(days=day)
                for _ in range(15):
                    S.learn(s, 2 if h == 4 else 40, t)
        self.assertEqual(S.quietest_hour(s), 4)
        self.assertTrue(S.is_quiet(s, 25, base.replace(hour=4)))
        self.assertFalse(S.is_quiet(s, 25, base.replace(hour=20)))
        self.assertTrue(S.is_quiet(s, 2, base.replace(hour=20)))      # few customers: quiet at any hour

    def test_the_owner_hears_what_happened_and_taptap_when_it_is_stuck(self):
        from apps.healing import services as S
        from apps.healing.models import HealSettings
        now = time.time()
        st = {"log": [{"id": "a", "at": now, "kind": "heal", "title": "Call server (EHS Talk) had stopped — starting it again"},
                      {"id": "b", "at": now, "kind": "stopped", "title": "Restarting did not fix it — the box stops trying",
                       "detail": "Memory nearly gone"}], "pending": None}
        with mock.patch("apps.taptap.fleet.ask") as ask, mock.patch("apps.taptap.fleet.checkin"):
            S.tell(st, HealSettings.get())
            S.tell(st, HealSettings.get())                             # each entry once
        titles = [c.args[2] for c in self.notify.call_args_list]
        self.assertEqual(titles, ["Call server (EHS Talk) had stopped — starting it again",
                                  "Restarting did not fix it — the box stops trying"])
        ask.assert_called_once()
        self.assertIn("[Self-healing]", ask.call_args.args[0])
        self.assertIsNotNone(HealSettings.get().last_taptap_at)

    def test_page_settings_and_actions(self):
        from apps.healing.models import HealSettings
        r = self.client.get("/system/healing/")
        self.assertContains(r, "Self-healing")
        self.assertContains(r, "Services the box keeps running")
        self.client.post("/system/healing/", {"action": "settings", "mode": "ask", "gap_hours": "8",
                                              "countdown_minutes": "10", "quiet_customers": "5", "max_wait_hours": "4"})
        s = HealSettings.get()
        self.assertEqual((s.mode, s.gap_hours, s.countdown_minutes, s.tell_taptap), ("ask", 8, 10, False))
        self.client.post("/system/healing/", {"action": "schedules", "s0_days": ["6"], "s0_at": "04:30",
                                              "s1_days": ["0", "1"], "s1_at": "99:00"})
        self.assertEqual(HealSettings.get().schedules, [{"days": [6], "at": "04:30"}])
        from agent import client
        pol = client.dry_agent().state["heal"]["policy"]
        self.assertEqual((pol["mode"], pol["gap_h"], pol["schedules"]), ("ask", 8, [{"days": [6], "at": "04:30"}]))
        self.client.post("/system/healing/", {"action": "restart_in", "minutes": "30"})
        self.assertContains(self.client.get("/system/updates/"), "Box restarts at")   # the top bar says so
        self.client.post("/system/healing/", {"action": "cancel"})
        self.assertIsNone(client.dry_agent().state["heal"].get("pending"))

    def test_others_may_not(self):
        user = get_user_model().objects.create_user("op", "", "Str0ng-pass!")
        self.client.force_login(user)
        self.assertEqual(self.client.get("/system/healing/").status_code, 403)
