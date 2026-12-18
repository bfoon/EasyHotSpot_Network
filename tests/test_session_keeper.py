"""Session keeper (TapTap K, 18 Dec 2026): customers kicked when a session drops came back only after opening the
login page. Now the router logs them back in by itself; a kick from the box still keeps a device out."""
import re
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import brain, keeper, routeros

from .test_mikrotik import _ctx
from .test_mikrotik_shield import Conn


def router_db(radius=True):
    return {"/ip/hotspot": [{"id": "*1", "name": "hs", "interface": "bridge-hotspot", "profile": "hsprof1"}],
            "/ip/hotspot/profile": [{"id": "*p1", "name": "hsprof1", "use-radius": "true" if radius else "false",
                                     "login-by": "cookie,http-chap,http-pap"},
                                    {"id": "*p2", "name": "default", "use-radius": "false", "login-by": "http-chap"}],
            "/ip/hotspot/user/profile": [{"id": "*u1", "name": "default", "add-mac-cookie": "false",
                                          "mac-cookie-timeout": "3h"},
                                         {"id": "*u2", "name": "week", "add-mac-cookie": "true",
                                          "mac-cookie-timeout": "1w"}],
            "/system/script": [{"id": "*s0", "name": "mine", "source": ":log info hi"}],
            "/system/scheduler": [],
            "/ip/hotspot/cookie": [{"id": "*c1", "user": "48213977", "mac-address": "AA:BB:CC:DD:EE:01"},
                                   {"id": "*c2", "user": "11112222", "mac-address": "AA:BB:CC:DD:EE:02"}],
            "/ip/hotspot/host": [{"id": "*h1", "mac-address": "AA:BB:CC:DD:EE:02", "address": "172.16.1.9",
                                  "authorized": "false", "bypassed": "false"}],
            "/ip/hotspot/active": [{"id": "*a1", "user": "48213977", "address": "172.16.1.8",
                                    "mac-address": "AA:BB:CC:DD:EE:01"}]}


class KeeperTests(TestCase):
    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        cache.clear()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw", box_address="10.10.10.2")
        self.db = router_db()
        p = mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
        p.start()
        self.addCleanup(p.stop)

    def prof(self, path, name):
        return next(p for p in self.db[path] if p["name"] == name)

    def test_on_puts_three_layers_and_off_puts_everything_back(self):
        done = keeper.enable(self.mt)
        self.assertTrue(done)
        hp = self.prof("/ip/hotspot/profile", "hsprof1")
        self.assertEqual(hp["login-by"], "cookie,http-chap,http-pap,mac-cookie,mac")     # asks the box: MAC too
        self.assertEqual(self.prof("/ip/hotspot/profile", "default")["login-by"], "http-chap,cookie,mac-cookie")
        u = self.prof("/ip/hotspot/user/profile", "default")
        self.assertEqual((u["add-mac-cookie"], u["mac-cookie-timeout"]), ("yes", "3d"))
        w = self.prof("/ip/hotspot/user/profile", "week")
        self.assertEqual(w["mac-cookie-timeout"], "1w")                                   # longer already: left alone
        sc = next(r for r in self.db["/system/script"] if r["name"] == keeper.NAME)
        self.assertIn(":local radius true", sc["source"])
        self.assertIn("/ip hotspot active login", sc["source"])
        sch = self.db["/system/scheduler"][0]
        self.assertEqual((sch["interval"], sch["on-event"], sch["comment"]), ("15s", f"/system script run {keeper.NAME}",
                                                                             keeper.TAG))
        self.mt.refresh_from_db()
        self.assertTrue(self.mt.setup["keeper"]["on"])
        self.assertEqual(keeper.enable(self.mt), [])                                      # again: nothing to do
        self.assertEqual(sum(1 for r in self.db["/system/script"] if r["name"] == keeper.NAME), 1)
        self.assertEqual(len(self.db["/system/scheduler"]), 1)
        keeper.disable(self.mt)
        self.assertEqual([r["name"] for r in self.db["/system/script"]], ["mine"])         # the owner's stays
        self.assertEqual(self.db["/system/scheduler"], [])
        self.assertEqual(self.prof("/ip/hotspot/profile", "hsprof1")["login-by"], "cookie,http-chap,http-pap")
        self.assertEqual(self.prof("/ip/hotspot/profile", "default")["login-by"], "http-chap")
        self.assertEqual(self.prof("/ip/hotspot/user/profile", "default")["mac-cookie-timeout"], "3h")
        self.mt.refresh_from_db()
        self.assertTrue(self.mt.setup["keeper"]["off_by_hand"])

    def test_without_radius_no_mac_login(self):
        self.db = router_db(radius=False)
        keeper.enable(self.mt)
        self.assertNotIn("mac,", self.prof("/ip/hotspot/profile", "hsprof1")["login-by"] + ",")
        self.assertIn(":local radius false", self.db["/system/script"][-1]["source"])

    def test_ensure_switches_on_repairs_and_respects_off(self):
        self.assertTrue(keeper.ensure(self.mt))
        self.mt.refresh_from_db()
        self.assertEqual(keeper.ensure(self.mt), "")                                      # in place: nothing
        self.db["/system/scheduler"] = []                                                 # someone removed it
        self.assertIn("runs every 15s", keeper.ensure(self.mt))
        self.mt.refresh_from_db()
        keeper.disable(self.mt)
        self.mt.refresh_from_db()
        self.assertEqual(keeper.ensure(self.mt), "")                                      # off by hand stays off
        self.assertEqual(self.db["/system/scheduler"], [])
        self.mt.mode = "monitor"
        self.mt.setup = {}
        self.assertEqual(keeper.ensure(self.mt), "")                                      # watch only: never

    def test_status_counts_who_waits(self):
        keeper.enable(self.mt)
        self.mt.refresh_from_db()
        st = keeper.status(self.mt)
        self.assertEqual((st["online"], st["cookies"], st["waiting"], st["error"]), (1, 2, 1, ""))

    def test_a_kick_from_the_box_keeps_the_device_out(self):
        self.assertTrue(routeros.kick(self.mt, ip="172.16.1.8"))
        self.assertEqual(self.db["/ip/hotspot/active"], [])
        self.assertEqual([c["id"] for c in self.db["/ip/hotspot/cookie"]], ["*c2"])     # its cookie went
        self.assertTrue(keeper.held("aa:bb:cc:dd:ee:01"))
        with self.assertRaises(brain.Refuse):                                             # no MAC login meanwhile
            brain.authorize(self.mt, "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:01", "172.16.1.8", lambda c: None)
        self.assertFalse(keeper.held("aa:bb:cc:dd:ee:02"))

    def test_the_script_is_well_formed(self):
        for radius in (True, False):
            src = keeper.script(radius)
            self.assertEqual(src.count("{"), src.count("}"))
            self.assertEqual(src.count("["), src.count("]"))
            self.assertEqual(src.count("("), src.count(")"))
            self.assertNotIn("{{", src)
            self.assertFalse(re.search(r"\$\w+\s*=\s*\$", src))                           # no assignments by '='


class ReviveTests(TestCase):
    def test_a_session_closed_while_the_box_was_away_comes_back(self):
        from apps.hotspot.models import Session
        mt = MikroTik.objects.create(name="R", host="10.0.0.1", password="pw")
        s, _ = brain.account(mt, "start", "sid1", "someone", "aa:bb:cc:dd:ee:09", "10.5.0.9", 0, 0, 0)
        Session.objects.filter(pk=s.pk).update(status="ended", end_reason="router silent")
        s2, _ = brain.account(mt, "interim", "sid1", "someone", "aa:bb:cc:dd:ee:09", "10.5.0.9", 100, 200, 60)
        s2.refresh_from_db()
        self.assertEqual((s2.status, s2.end_reason, s2.ended_at), ("active", "", None))
        Session.objects.filter(pk=s.pk).update(status="ended", end_reason="time finished")
        s3, _ = brain.account(mt, "interim", "sid1", "someone", "aa:bb:cc:dd:ee:09", "10.5.0.9", 100, 200, 60)
        s3.refresh_from_db()
        self.assertEqual(s3.status, "ended")                                              # ended on purpose: stays


class KeeperPageTests(KeeperTests):
    def test_page_and_buttons(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))
        r = self.client.get(f"/mikrotik/{self.mt.pk}/keeper/")
        self.assertContains(r, "Session keeper")
        self.assertContains(r, "Switch on")
        r = self.client.post(f"/mikrotik/{self.mt.pk}/keeper/", {"action": "on"}, follow=True)
        self.assertContains(r, "Session keeper on")
        self.assertContains(r, "waiting to get back in")
        r = self.client.post(f"/mikrotik/{self.mt.pk}/keeper/", {"action": "off"}, follow=True)
        self.assertContains(r, "stays off until")
        self.assertEqual(self.db["/system/scheduler"], [])
