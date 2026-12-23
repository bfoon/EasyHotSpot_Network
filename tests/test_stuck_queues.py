"""Speed queues the router left behind (TapTap K, 23 Dec 2026): 9 customers online, 82 queues, 176 devices waiting —
every login refused by the router with "failed to add queue: already have such name" after the box said yes."""
import time

from django.core.cache import cache

from apps.mikrotik.models import RadiusEvent
from apps.mikrotik.services import radius_codec as rc
from apps.mikrotik.services import router_doctor, stuck_queues
from tests.test_mikrotik import Base, access_request, acct

MAC = "AA:BB:CC:DD:EE:01"


def rate_of(r):
    return next((v.decode() for vendor, t, v in r.vsa if vendor == rc.MIKROTIK and t == rc.MT_RATE_LIMIT), None)


class LoginsTheRouterDidNotStart(Base):
    def login(self, mac=MAC):
        return self.answer(access_request("48213977", chap="48213977", mac=mac)[0])

    def age_the_yes(self, mac=MAC, seconds=15):
        key = stuck_queues.EXPECT_KEY.format(self.mt.pk, mac, "48213977")
        cache.set(key, time.time() - seconds, 300)

    def test_a_login_asking_again_after_a_yes_the_router_never_started_gets_in_without_a_speed_limit(self):
        r = self.login()
        self.assertEqual((r.code, rate_of(r)), (rc.ACCESS_ACCEPT, "1024k/4096k"))
        self.age_the_yes()                                  # the session keeper tries again 15 s later
        r = self.login()
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertIsNone(rate_of(r))                       # no speed limit: no queue for the router to add
        self.assertIsNotNone(r.int(rc.SESSION_TIMEOUT))     # the rest of the plan stays
        detail = RadiusEvent.objects.filter(kind="auth", ok=True).order_by("-id").first().detail
        self.assertIn("no speed limit — the router did not start its last session", detail)
        self.assertIn("48213977", stuck_queues.recent_misses(self.mt))

    def test_a_session_the_router_started_keeps_its_speed(self):
        self.login()
        self.answer(acct(rc.START, "s1", "48213977", mac=MAC))
        self.assertIsNone(cache.get(stuck_queues.EXPECT_KEY.format(self.mt.pk, MAC, "48213977")))
        self.answer(acct(rc.STOP, "s1", "48213977", mac=MAC, secs=60))     # logged out, back later
        self.assertEqual(rate_of(self.login()), "1024k/4096k")
        self.assertEqual(stuck_queues.recent_misses(self.mt), {})

    def test_the_routers_own_retry_is_not_a_miss(self):
        self.login()
        self.assertEqual(rate_of(self.login()), "1024k/4096k")   # within its 3 s RADIUS timeout

    def test_another_device_of_the_same_code_is_not_a_miss(self):
        self.login()
        self.age_the_yes()
        self.assertEqual(rate_of(self.login(mac="AA:BB:CC:DD:EE:02")), "1024k/4096k")

    def test_a_name_with_a_stuck_queue_goes_in_without_a_speed_limit_at_once(self):
        cache.set(stuck_queues.STUCK_KEY.format(self.mt.pk), {"names": ["48213977"], "at": int(time.time())}, 600)
        r = self.login()
        self.assertIsNone(rate_of(r))
        self.assertIn("its speed queue is stuck on the router",
                      RadiusEvent.objects.filter(kind="auth", ok=True).first().detail)

    def test_a_restarted_router_forgets_them(self):
        cache.set(stuck_queues.STUCK_KEY.format(self.mt.pk), {"names": ["48213977"]}, 600)
        self.answer(acct(7, "on", ""))                       # Accounting-On: the router restarted
        self.assertEqual(rate_of(self.login()), "1024k/4096k")


class ReadingTheQueues(Base):
    QUEUES = [
        {"name": "<hotspot-AHH6M>", "target": "172.16.2.113/32", "dynamic": "true"},     # stuck: no session there
        {"name": "<hotspot-bfoon1>", "target": "172.16.2.203/32", "dynamic": "true"},    # bfoon1's phone, online
        {"name": "<hotspot-bfoon1-2>", "target": "172.16.2.50/32", "dynamic": "true"},   # stuck: a later session
        {"name": "hs-<hs-server>", "target": "bridge-hotspot", "dynamic": "true"},
        {"name": "Shop limit", "target": "172.16.0.0/16", "dynamic": "false"},
    ]
    ACTIVE = [{"user": "bfoon1", "address": "172.16.2.203"}]

    def test_stuck_ones_are_the_hotspot_queues_without_a_session(self):
        got = stuck_queues.from_rows(self.QUEUES, self.ACTIVE)
        self.assertEqual([g["name"] for g in got], ["ahh6m", "bfoon1-2"])
        cache.set(stuck_queues.STUCK_KEY.format(self.mt.pk), {"names": [g["name"] for g in got]}, 600)
        self.assertTrue(stuck_queues.is_stuck(self.mt, "AHH6M"))
        self.assertTrue(stuck_queues.is_stuck(self.mt, "bfoon1"))          # its second session's queue
        self.assertFalse(stuck_queues.is_stuck(self.mt, "bfoon"))

    def test_router_doctor_says_so_and_offers_the_restart(self):
        rows = {"/queue/simple": self.QUEUES * 3, "/ip/hotspot/active": self.ACTIVE}

        class Conn:
            def rows_many(self, paths):
                return {p: list(rows.get(p, [])) for p in paths}

        class X:
            mt, c = self.mt, Conn()
            findings = []

            def found(self, key, area, level, title, detail="", fix=None, safe=True, howto=""):
                self.findings.append({"key": key, "level": level, "title": title, "detail": detail,
                                      "fix": fix, "safe": safe, "howto": howto})

        self.mt.mode = "hotspot"
        x = X()
        router_doctor.check_queues(x)
        f = x.findings[0]
        self.assertEqual((f["key"], f["level"]), ("queues", "warn"))
        self.assertIn("2 customer(s) can't get on", f["title"])
        self.assertIn("stuck: ahh6m, bfoon1-2", f["detail"])
        self.assertIn("failed to add queue", f["detail"])
        self.assertFalse(f["safe"])                          # a restart only when the shop asks for it
        self.assertIn("/system reboot", f["howto"])
        self.assertTrue(stuck_queues.is_stuck(self.mt, "AHH6M"))           # the RADIUS side knows them now

        rows["/queue/simple"] = self.QUEUES[1:2]
        x2 = X()
        x2.findings = []
        router_doctor.check_queues(x2)
        self.assertEqual(x2.findings[0]["level"], "ok")
