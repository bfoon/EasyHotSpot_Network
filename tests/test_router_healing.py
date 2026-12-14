"""Self-healing for the MikroTik routers (apps/healing/routers.py): who is unwell, restarting a router only when a restart
helps and its rules allow, and the box and a router in sequence — one break instead of two."""
import datetime
import time
from unittest import mock

from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.healing import routers as R
from apps.healing import services as S
from apps.healing.models import HealSettings, RouterHeal
from apps.mikrotik.models import ConfigJob, MikroTik
from apps.monitoring.models import MetricSample


def box(**kw):
    """The agent's status of the box, as apps/healing/services.status() gives it."""
    b = {"need": None, "pending": None, "uptime": 3 * 86400, "units": {"ehs-radius": {"state": "active"}},
         "policy": {"mode": "auto"}, "earliest": time.time() - 60, "holds": [], "last_restart": None}
    b.update(kw)
    return b


@override_settings(DRY_RUN=True)
class RouterHealingTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.now = time.time()
        self.mt = MikroTik.objects.create(name="Kunda tower", host="192.168.88.1", password="x", status="online",
                                          last_seen=timezone.now(), uptime="2d3h", cpu=20, mem=40, hotspot_users=12,
                                          last_radius=timezone.now(), setup={"radius": True})
        self.s = HealSettings.get()
        self.s.countdown_minutes = 5
        self.s.save()
        self.api = mock.patch("apps.mikrotik.services.routeros.reboot").start()
        self.ssh = mock.patch("apps.mikrotik.services.routeros.reboot_ssh").start()
        mock.patch("apps.mikrotik.services.routeros.can_reboot", return_value=True).start()
        self.ping = mock.patch.object(R, "ping", return_value={"sent": 3, "got": 3, "loss": 0}).start()
        self.notify = mock.patch("apps.monitoring.services.notify").start()
        self.escalate = mock.patch.object(S, "escalate").start()
        self.box_action = mock.patch.object(S, "action").start()

    def tearDown(self):
        mock.patch.stopall()

    def series(self, key, values, every=60, end=None):
        end = end or self.now
        n = len(values)
        MetricSample.objects.bulk_create(MetricSample(
            key=f"mt:{self.mt.pk.hex[:8]}:{key}", value=v,
            ts=datetime.datetime.fromtimestamp(end - (n - 1 - i) * every, tz=datetime.timezone.utc))
            for i, v in enumerate(values))

    def rh(self):
        return RouterHeal.objects.get(router=self.mt)

    def tick(self, b=None, at=None):
        self.mt.refresh_from_db()
        with mock.patch.object(R, "_now", return_value=at or self.now):
            return R.tick(b or box(), at or self.now)

    def kinds(self):
        return [e["kind"] for e in HealSettings.get().router_log]

    # ---------------------------------------------------------------- the doctor
    def test_what_needs_a_restart_and_what_does_not(self):
        ctx = {"pings": {}}
        rh = R.heal_for(self.mt)
        self.assertEqual(R.doctor(self.mt, rh, ctx, self.now), [])
        self.series("mem", [96] * 6)
        self.assertEqual([(r["key"], r["level"]) for r in R.doctor(self.mt, rh, ctx, self.now)], [("mem_full", "now")])
        MetricSample.objects.all().delete()
        self.series("mem", [91] * 21)
        self.series("cpu", [97] * 21)
        self.assertEqual({r["key"]: r["level"] for r in R.doctor(self.mt, rh, ctx, self.now)},
                         {"mem_low": "soon", "cpu": "soon"})
        MetricSample.objects.all().delete()
        self.series("mem", [96, 40, 96, 96, 96, 96])                    # one good minute: not sustained
        self.assertEqual(R.doctor(self.mt, rh, ctx, self.now), [])

    def test_customers_who_cannot_log_in(self):
        self.series("hotspot_users", [12] * 22)
        self.mt.last_radius = timezone.now() - datetime.timedelta(minutes=25)
        rs = R.doctor(self.mt, R.heal_for(self.mt), {"pings": {}, "radius_ok": True}, self.now)
        self.assertEqual([(r["key"], r["level"]) for r in rs], [("radius_silent", "now")])
        self.assertIn("12 on", rs[0]["title"])
        # the box's own RADIUS is down: not the router's fault
        self.assertEqual(R.doctor(self.mt, R.heal_for(self.mt), {"pings": {}, "radius_ok": False}, self.now), [])

    def test_a_leak_seen_coming(self):
        self.series("mem", [48 + i * 2.0 / 60 for i in range(20 * 60)])     # +2 % an hour for 20 h, now 88 %
        rs = R.doctor(self.mt, R.heal_for(self.mt), {"pings": {}}, self.now)
        self.assertEqual(rs[0]["key"], "mem_leak")
        self.assertIn("full in about", rs[0]["title"])

    def test_api_hung_unreachable_hot_lossy(self):
        self.mt.status, self.mt.last_seen = "offline", timezone.now() - datetime.timedelta(minutes=12)
        rs = R.doctor(self.mt, R.heal_for(self.mt), {"pings": {}}, self.now)
        self.assertEqual([(r["key"], r["level"]) for r in rs], [("api_hung", "soon")])
        self.ping.return_value = {"sent": 3, "got": 0, "loss": 100}
        rs = R.doctor(self.mt, R.heal_for(self.mt), {"pings": {}}, self.now)
        self.assertEqual([(r["key"], r["level"]) for r in rs], [("unreachable", "alert")])
        self.mt.status, self.mt.last_seen, self.mt.temperature = "online", timezone.now(), 84
        rs = R.doctor(self.mt, R.heal_for(self.mt), {"pings": {self.mt.pk: {"sent": 3, "got": 2, "loss": 33}}}, self.now)
        self.assertEqual({r["key"] for r in rs}, {"hot", "loss"})
        self.assertTrue(all(r["level"] == "alert" for r in rs))

    # ---------------------------------------------------------------- the guard
    def test_restart_after_a_warning_then_back(self):
        self.series("mem", [96] * 6)
        self.tick()
        p = self.rh().state["pending"]
        self.assertEqual((p["kind"], round((p["at"] - self.now) / 60)), ("auto", 5))
        self.assertEqual(self.kinds(), ["need", "announce"])
        self.series("mem", [96] * 6, end=self.now + 301)
        self.tick(at=self.now + 301)
        self.api.assert_called_once()
        self.assertEqual(self.rh().state["rebooting"]["via"], "API")
        # a minute later the poll sees it again, freshly started
        MikroTik.objects.filter(pk=self.mt.pk).update(uptime="40s", last_seen=timezone.now() + datetime.timedelta(seconds=400),
                                                      mem=30, last_radius=timezone.now() + datetime.timedelta(seconds=420))
        MetricSample.objects.all().delete()
        self.tick(at=self.now + 420)
        st = self.rh().state
        self.assertIsNone(st["rebooting"])
        self.assertLess(st["last"]["down"], 200)
        self.tick(at=self.now + 480)
        self.assertEqual(self.kinds()[-2:], ["back", "healed"])

    def test_never_within_the_gap_after_the_router_started(self):
        self.series("mem", [96] * 6)
        MikroTik.objects.filter(pk=self.mt.pk).update(uptime="1h10m")      # a power cut an hour ago counts
        self.tick()
        self.assertIsNone(self.rh().state.get("pending"))
        self.assertEqual(self.kinds(), ["need"])

    def test_api_hung_restarts_over_ssh(self):
        MikroTik.objects.filter(pk=self.mt.pk).update(status="offline",
                                                      last_seen=timezone.now() - datetime.timedelta(minutes=12))
        self.s.quiet_customers = 100
        self.s.save()
        self.tick()
        self.tick(at=self.now + 301)
        self.api.assert_not_called()
        self.ssh.assert_called_once()
        self.assertEqual(self.rh().state["rebooting"]["via"], "SSH")

    def test_waits_for_the_box_updates_and_config_changes(self):
        self.series("mem", [96] * 6)
        self.tick()
        b = box(pending={"at": self.now + 400, "kind": "auto"})
        self.series("mem", [96] * 6, end=self.now + 301)
        self.tick(b, at=self.now + 301)
        self.api.assert_not_called()
        self.assertIn("the box restarts first", HealSettings.get().router_log[-1]["title"])
        ConfigJob.objects.create(router=self.mt, repo="r", sha="a" * 40, state="running")
        self.series("mem", [96] * 6, end=self.now + 2000)
        self.tick(box(), at=self.now + 2000)
        self.api.assert_not_called()
        ConfigJob.objects.update(state="done")
        self.series("mem", [96] * 6, end=self.now + 2060)
        self.tick(box(), at=self.now + 2060)
        self.api.assert_called_once()

    def test_ask_off_and_the_owner(self):
        rh = R.heal_for(self.mt)
        rh.mode = "ask"
        rh.save()
        self.series("mem", [96] * 6)
        self.tick()
        self.assertIsNone(self.rh().state.get("pending"))
        R.action(self.mt, "approve")
        self.assertEqual(self.rh().state["pending"]["kind"], "approved")
        R.action(self.mt, "postpone", minutes=60)
        R.action(self.mt, "cancel")
        self.assertIsNone(self.rh().state.get("pending"))
        R.action(self.mt, "now")
        self.api.assert_called_once()
        self.assertEqual(self.rh().state["rebooting"]["kind"], "owner")

    def test_two_restarts_a_day_for_the_same_trouble_is_enough(self):
        self.series("mem", [96] * 6)
        s = HealSettings.get()
        s.router_log = [{"at": self.now - h * 3600, "kind": "reboot", "router": "Kunda tower", "by": "auto",
                         "keys": ["mem_full"], "id": f"x{h}", "title": ""} for h in (2, 9)]
        s.save()
        self.tick()
        self.assertIsNone(self.rh().state.get("pending"))
        self.assertEqual(self.kinds()[-1], "stopped")
        self.escalate.assert_called_once()

    def test_not_back_is_told(self):
        rh = R.heal_for(self.mt)
        rh.state = {"rebooting": {"at": self.now - 700, "kind": "auto", "via": "API"}}
        rh.save()
        MikroTik.objects.filter(pk=self.mt.pk).update(status="offline",
                                                      last_seen=timezone.now() - datetime.timedelta(seconds=720))
        self.ping.return_value = {"sent": 3, "got": 0, "loss": 100}
        self.tick()
        self.assertIn("not_back", self.kinds())
        self.escalate.assert_called()

    # ---------------------------------------------------------------- the box and the router together
    def test_both_need_it_box_first_then_the_router_at_once(self):
        self.series("mem", [91] * 21)                                        # the router: soon
        bneed = {"level": "soon", "reasons": [{"key": "mem_low", "title": "Little memory"}], "since": self.now}
        self.tick(box(need=bneed))
        plan = HealSettings.get().plan
        self.assertEqual(plan["order"], "box_first")
        self.assertEqual(S.policy(HealSettings.get())["hold"], [])          # the box is not held
        self.series("mem", [91] * 21, end=self.now + 600)
        self.tick(box(need=bneed), at=self.now + 600)
        self.assertIsNone(self.rh().state.get("pending"))                    # the router waits for the box
        # the box restarted and is back, answering logins
        back = box(uptime=200, last_restart={"at": self.now + 900, "down": 90})
        self.series("mem", [91] * 21, end=self.now + 1100)
        self.tick(back, at=self.now + 1100)
        p = self.rh().state["pending"]
        self.assertEqual((p["kind"], round((p["at"] - self.now - 1100) / 60)), ("sequence", 1))
        self.series("mem", [91] * 2, end=self.now + 1161)
        self.tick(back, at=self.now + 1161)
        self.api.assert_called_once()

    def test_the_more_urgent_goes_first(self):
        self.series("hotspot_users", [12] * 22)
        MikroTik.objects.filter(pk=self.mt.pk).update(last_radius=timezone.now() - datetime.timedelta(minutes=25))
        bneed = {"level": "soon", "reasons": [{"key": "cpu", "title": "Busy"}], "since": self.now}
        self.tick(box(need=bneed))
        s = HealSettings.get()
        self.assertEqual(s.plan["order"], "router_first")
        self.assertEqual(S.policy(s)["hold"], ["the router restarts first"])   # the box's own restart waits
        self.series("hotspot_users", [12] * 22, end=self.now + 301)
        self.tick(box(need=bneed), at=self.now + 301)
        self.api.assert_called_once()
        MikroTik.objects.filter(pk=self.mt.pk).update(uptime="50s", last_seen=timezone.now() + datetime.timedelta(seconds=400),
                                                      last_radius=timezone.now() + datetime.timedelta(seconds=410))
        self.tick(box(need=bneed), at=self.now + 420)                      # back: the box follows at once
        self.box_action.assert_called_once()
        self.assertEqual(self.box_action.call_args.kwargs["minutes"], 1)
        self.assertEqual(S.policy(HealSettings.get())["hold"], [])

    def test_the_owner_restarts_both_in_either_order(self):
        R.sequence("router_first", [self.mt], minutes=2)
        self.assertEqual(self.rh().state["pending"]["kind"], "owner")
        self.tick(at=self.now + 121)
        self.api.assert_called_once()
        MikroTik.objects.filter(pk=self.mt.pk).update(uptime="45s", last_seen=timezone.now() + datetime.timedelta(seconds=240))
        self.tick(at=self.now + 240)
        self.box_action.assert_called_once()
        self.assertIn("in sequence", self.box_action.call_args.kwargs["by"])
        with self.assertRaisesMessage(ValueError, "going on already"):
            R.sequence("box_first", [self.mt])
        R.cancel_plan()
        self.box_action.reset_mock()
        R.sequence("box_first", [self.mt], minutes=3)
        self.assertEqual(self.box_action.call_args.args[0], "restart_at")
        self.assertEqual(self.rh().state["pending"]["kind"], "sequence")

    def test_verdict_says_who(self):
        self.assertEqual(R.overview(box())["verdict"]["who"], "none")
        self.series("mem", [96] * 6)
        self.tick()
        v = R.overview(box())["verdict"]
        self.assertEqual(v["who"], "router")
        self.assertIn("the box itself is fine", v["text"])


class AgentHoldTests(TransactionTestCase):
    def test_the_box_waits_while_a_router_goes_first(self):
        from agent.heal import Guard, clean_policy

        class A:
            state = {}
            runner = None
            pending_confirm = None

            def save_state(self):
                pass
        g = Guard(A())
        g.st["policy"] = clean_policy({"hold": ["the router restarts first"]})
        with mock.patch.object(Guard, "updating", return_value=False):
            self.assertEqual(g.holds(time.time(), g.policy), ["the router restarts first"])
            self.assertEqual(g.holds(time.time(), g.policy, "owner"), [])          # the owner's restart goes
            g.st["policy"]["at"] = time.time() - 600                               # the app went quiet: no hold
            self.assertEqual(g.holds(time.time(), g.policy), [])
        self.assertEqual(clean_policy({"mode": "auto"})["hold"], [])


@override_settings(DRY_RUN=True)
class RouterHealingPageTests(TransactionTestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        from apps.core.models import UserProfile
        cache.clear()
        u = get_user_model().objects.create_user("boss", "b@x.y", "Strong-pass-1")
        UserProfile.objects.update_or_create(user=u, defaults={"role": "superadmin"})
        self.client.force_login(u)
        self.mt = MikroTik.objects.create(name="Kunda tower", host="192.168.88.1", password="x", status="online",
                                          last_seen=timezone.now(), uptime="9d4h", cpu=30, mem=96, hotspot_users=17,
                                          temperature=83, setup={"radius": True})
        self.api = mock.patch("apps.mikrotik.services.routeros.reboot").start()
        mock.patch("apps.mikrotik.services.routeros.can_reboot", return_value=False).start()
        mock.patch("apps.monitoring.services.notify").start()
        self.box_action = mock.patch.object(S, "action").start()

    def tearDown(self):
        mock.patch.stopall()

    def test_the_page_and_its_buttons(self):
        with mock.patch.object(R, "ping", return_value=None):
            R.tick(box(), time.time())
        r = self.client.get("/system/healing/")
        self.assertContains(r, "Kunda tower")
        self.assertContains(r, "It is hot: 83 °C")
        self.assertContains(r, "Both — the router first")
        self.assertContains(r, "the <b>reboot</b> right")                     # the router user lacks it
        self.client.post("/system/healing/", {"action": "router_settings", "router": self.mt.pk, "mode": "ask",
                                              "gap_hours": "8", f"r{self.mt.pk.hex[:8]}_0_at": "04:30",
                                              f"r{self.mt.pk.hex[:8]}_0_days": ["6"]})
        rh = RouterHeal.objects.get(router=self.mt)
        self.assertEqual((rh.mode, rh.gap_hours, rh.schedules), ("ask", 8, [{"days": [6], "at": "04:30"}]))
        self.client.post("/system/healing/", {"action": "restart_who", "who": "router", "router": self.mt.pk,
                                              "minutes": "0"})
        self.api.assert_called_once()
        self.client.post("/system/healing/", {"action": "restart_who", "who": "box_first", "router": self.mt.pk,
                                              "minutes": "5"})
        self.assertEqual(HealSettings.get().plan["order"], "box_first")
        self.assertEqual(self.box_action.call_args.args[0], "restart_at")
        self.assertContains(self.client.get("/system/healing/"), "Cancel the sequence")
        self.client.post("/system/healing/", {"action": "cancel_plan"})
        self.assertEqual(HealSettings.get().plan, {})
        self.client.post("/system/healing/", {"action": "restart_who", "who": "box", "minutes": "0"})
        self.assertEqual(self.box_action.call_args.args[0], "restart_now")
