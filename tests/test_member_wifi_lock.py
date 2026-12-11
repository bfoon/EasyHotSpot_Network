"""Wi-Fi router lock: a member's login works only through their own Wi-Fi router (apps/hotspot/services/wifilock.py)."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Member, Plan, Session
from apps.hotspot.services import wifilock
from apps.hotspot.services.auth import LoginError, login_member
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import radius
from apps.mikrotik.services import radius_codec as rc
from apps.network.models import Network
from tests.test_mikrotik import SECRET, access_request

HOME = "1c:3b:f3:12:ab:7e"       # the member's home router (NAT: every phone behind it shows this MAC to the box)
FRIEND = "6a:11:22:33:44:55"


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                          dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        self.plan = Plan.objects.create(name="Monthly", price=300, plan_type="validity", minutes=43200, validity_days=30,
                                        max_devices=3)
        self.m = Member(username="awa", plan=self.plan)
        self.m.set_password("pass1234")
        self.m.save()
        agent = mock.patch("apps.hotspot.services.auth.agent.call", return_value={})
        self.agent = agent.start()
        self.addCleanup(agent.stop)

    def lock(self, mode, routers="", learn=False):
        self.m.lock_mode, self.m.lock_routers, self.m.lock_learn = mode, routers, learn
        self.m.full_clean()
        self.m.save()

    def login(self, mac, ip="10.20.0.50"):
        return login_member("awa", "pass1234", ip, mac)


class Rules(Base):
    def test_lines_are_checked_and_tidied(self):
        self.lock("mac", "1c-3b-f3-12-ab-7e  # Home\n\n6A11.2233.4455")
        self.assertEqual(self.m.lock_routers, "1C:3B:F3:12:AB:7E  # Home\n6A:11:22:33:44:55")
        self.lock("mac_ip", "1C:3B:F3:12:AB:7E 10.20.0.50 # Home")
        self.lock("ip", "10.20.1.9/24 # Shop VLAN\n10.20.0.60-10.20.0.50")
        self.assertEqual(self.m.lock_routers, "10.20.1.0/24  # Shop VLAN\n10.20.0.50-10.20.0.60")
        for mode, text in (("mac", "10.20.0.50"), ("mac_ip", HOME), ("ip", "nonsense"), ("mac", "")):
            with self.assertRaises(ValidationError, msg=(mode, text)):
                self.lock(mode, text)
        self.lock("mac", "", learn=True)          # no router yet, but learning: fine

    def test_matching(self):
        self.m.lock_mode, self.m.lock_routers = "mac_ip", "1C:3B:F3:12:AB:7E 10.20.0.50"
        self.assertEqual(wifilock.state(self.m, HOME, "10.20.0.50"), "ok")
        self.assertEqual(wifilock.state(self.m, HOME, "10.20.0.51"), "refused")
        self.assertEqual(wifilock.state(self.m, FRIEND, "10.20.0.50"), "refused")
        self.m.lock_mode = ""
        self.assertEqual(wifilock.state(self.m, FRIEND, "10.20.0.99"), "off")


class PortalLogin(Base):
    def test_shared_login_elsewhere_is_refused_home_works(self):
        self.lock("mac", "1C:3B:F3:12:AB:7E # Awa's house")
        with self.assertRaises(LoginError) as e:
            self.login(FRIEND, "10.20.0.99")
        self.assertIn("Awa's house", str(e.exception))
        self.m.refresh_from_db()
        self.assertEqual(self.m.lock_refused, 1)
        self.assertIn(FRIEND.upper(), self.m.lock_last_refused)
        s = self.login(HOME)
        self.assertEqual((s.member, s.mac), (self.m, HOME))

    def test_learns_the_next_login_then_refuses_others(self):
        self.lock("mac", "", learn=True)
        self.login(HOME)
        self.m.refresh_from_db()
        self.assertTrue(self.m.lock_routers.startswith("1C:3B:F3:12:AB:7E"))
        self.assertFalse(self.m.lock_learn)
        with self.assertRaises(LoginError):
            self.login(FRIEND, "10.20.0.99")

    def test_no_lock_logs_in_anywhere(self):
        self.login(FRIEND, "10.20.0.99")
        self.login(HOME, "10.20.0.50")
        self.assertEqual(Session.objects.filter(member=self.m, status="active").count(), 2)

    def test_saving_a_lock_ends_sessions_somewhere_else(self):
        home, away = self.login(HOME, "10.20.0.50"), self.login(FRIEND, "10.20.0.99")
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        r = self.client.post(f"/hotspot/members/{self.m.pk}/", {
            "username": "awa", "password": "", "full_name": "Awa", "phone": "", "email": "", "note": "", "expires_at": "",
            "plan": self.plan.pk, "active": "on",
            "lock_mode": "mac", "lock_routers": "1C:3B:F3:12:AB:7E # Home", "lock_learn": ""}, follow=True)
        self.assertEqual(r.status_code, 200)
        home.refresh_from_db()
        away.refresh_from_db()
        self.assertEqual((home.status, away.status, away.end_reason), ("active", "ended", "not on its Wi-Fi router"))
        self.assertContains(r, "on another Wi-Fi ended")
        r = self.client.get(f"/hotspot/members/{self.m.pk}/")
        self.assertContains(r, "Wi-Fi router lock")
        r = self.client.post(f"/hotspot/members/{self.m.pk}/", {
            "username": "awa", "password": "", "full_name": "Awa", "phone": "", "email": "", "note": "", "expires_at": "",
            "plan": self.plan.pk, "active": "on",
            "lock_mode": "mac", "lock_routers": "not-a-mac", "lock_learn": ""})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "is not a MAC address", status_code=400)


class RadiusLogin(Base):
    """Members on a MikroTik this box controls: the router asks the box, the box refuses other places."""

    def setUp(self):
        super().setUp()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="127.0.0.1", radius_secret=SECRET, password="pw")

    def answer(self, mac):
        out = radius.handle(access_request("awa", password="pass1234", mac=mac.upper())[0], "127.0.0.1")
        return rc.decode(out)

    def test_router_login_is_refused_elsewhere(self):
        self.lock("mac", "1C:3B:F3:12:AB:7E # Home")
        r = self.answer(FRIEND)
        self.assertEqual(r.code, rc.ACCESS_REJECT)
        self.assertIn("only through Home", r.str(rc.REPLY_MESSAGE))
        self.assertEqual(self.answer(HOME).code, rc.ACCESS_ACCEPT)
