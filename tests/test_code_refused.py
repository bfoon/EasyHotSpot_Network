"""A TapTap code refused with “invalid username or password” (TapTap K, 19 Dec 2026).

TapTap keeps its codes on the MikroTik as the router's own users, with the code as the password. The router checks
its own users first and never asks the box about them. EasyHotSpot's login page 2 sent a code with an empty password,
so the router refused TapTap's codes by itself. Page 3 sends the code as the password and, when the router refuses it
on its own, tries once more without; the box's copies follow the page; "Why can't a code log in?" says who keeps the
code on the router and why it refuses it.
"""
import datetime
from unittest import mock

from django.core.cache import cache
from django.utils import timezone

from apps.hotspot import mtpages
from apps.hotspot.models import Voucher
from apps.mikrotik.models import RadiusEvent
from apps.mikrotik.services import brain, doctor, portal, radius, vguard
from apps.mikrotik.services import radius_codec as rc
from apps.mikrotik.services import vouchers as vc

from .test_mikrotik import Base, _ctx, access_request
from .test_mikrotik_doctor import Conn


class LoginPageTests(Base):
    def page(self, mt=None, **v):
        raw = portal.ehs_pages(mt or self.mt)["login.html"].decode()
        return raw, mtpages.render(raw, {"link-login-only": "http://10.5.50.1/login", "error": "", **v})

    def test_the_code_goes_as_its_own_password_then_empty(self):
        raw, html = self.page()
        self.assertIn("p=u;mem({u:u,step:1", raw)                        # first: the code as the password
        self.assertIn("put(m.u,'')", raw)                                 # then: empty, once
        self.assertIn("/invalid username or password/i", raw)             # only when the router refused it itself
        self.assertNotIn("$(error)", html)

    def test_keyboard_capitals_only_while_every_code_is_in_capitals(self):
        cache.clear()
        self.assertIn('autocapitalize="characters"', self.page()[0])
        Voucher.objects.create(code="kq7m2x", plan=self.plan)            # TapTap's code format allows small letters
        cache.clear()
        self.assertIn('autocapitalize="none"', self.page()[0])
        Voucher.objects.filter(code="kq7m2x").delete()
        cache.clear()
        self.mt.setup = {"voucher_guard": {"small_letters": 3}}           # the router keeps such codes itself
        self.assertIn('autocapitalize="none"', self.page()[0])

    def test_copies_follow_the_page_the_router_has(self):
        self.mt.login_page = True
        for v, want in ((1, "same"), (2, "blank"), (3, "same")):
            self.mt.setup = {"login_page_v": v}
            self.assertEqual(vc.password_style(self.mt), want, v)
        self.mt.login_page = False
        self.mt.setup = {}
        self.assertEqual(vc.password_style(self.mt), "blank")            # MikroTik's own page: the code alone

    def test_the_box_lets_a_code_in_with_itself_as_the_password(self):
        for pw in ("48213977", ""):
            out = self.answer(access_request("48213977", password=pw)[0])
            self.assertEqual(out.code, rc.ACCESS_ACCEPT, pw)
        out = self.answer(access_request("48213977", chap="48213977")[0])
        self.assertEqual(out.code, rc.ACCESS_ACCEPT)


class SmallLettersTests(Base):
    def test_one_code_matches_in_any_case_two_never(self):
        v = Voucher.objects.create(code="kq7m2x", plan=self.plan)
        self.assertEqual(brain._find_voucher("KQ7M2X"), v)
        self.assertEqual(brain._find_voucher("kq7m2x"), v)
        Voucher.objects.create(code="KQ7M2X", plan=self.plan)
        self.assertEqual(brain._find_voucher("KQ7M2X").code, "KQ7M2X")    # exact first
        self.assertEqual(brain._find_voucher("kq7m2x").code, "kq7m2x")
        Voucher.objects.create(code="Ab12cd", plan=self.plan)
        Voucher.objects.create(code="aB12CD", plan=self.plan)
        self.assertIsNone(brain._find_voucher("ab12cd"))                  # two fit: neither is guessed

    def test_the_sweep_notes_small_letters_on_the_router(self):
        self.assertTrue(vguard._small("kq7m2x"))
        self.assertFalse(vguard._small("KQ7M2X"))
        self.assertFalse(vguard._small("T-aa:bb:cc:dd:ee:ff"))
        self.assertFalse(vguard._small("aa:bb:cc:dd:ee:ff"))


class RefusedLoginsKeptTests(Base):
    def test_refused_logins_stay_a_week_the_rest_is_trimmed(self):
        old = timezone.now() - datetime.timedelta(days=2)
        RadiusEvent.objects.create(router=self.mt, kind="auth", user="kq7m2x", ok=False, detail="refused", created=old)
        RadiusEvent.objects.create(router=self.mt, kind="auth", user="gone", ok=False, created=old - datetime.timedelta(days=8))
        RadiusEvent.objects.create(router=self.mt, kind="acct", user="x", created=old)
        RadiusEvent.objects.bulk_create([RadiusEvent(router=self.mt, kind="acct", user=f"u{i}") for i in range(radius.KEEP_EVENTS + 5)])
        radius.trim_events()
        self.assertTrue(RadiusEvent.objects.filter(user="kq7m2x").exists())
        self.assertFalse(RadiusEvent.objects.filter(user="gone").exists())
        self.assertFalse(RadiusEvent.objects.filter(user="x").exists())
        self.assertEqual(RadiusEvent.objects.filter(kind="acct").count(), radius.KEEP_EVENTS)


class DoctorTapTapCodeTests(Base):
    def setUp(self):
        super().setUp()
        self.mt.box_address = "127.0.0.5"
        self.mt.login_page = True
        self.mt.setup = {"radius": "127.0.0.5", "addresses": ["127.0.0.1"], "login_page_v": 2}
        self.mt.save()
        self.db = {"/ip/hotspot/user": [{"id": "*t", "name": "kq7m2x", "profile": "taptap-1h", "comment": "TapTap voucher kq7m2x",
                                         "limit-uptime": "1h", "uptime": "10m"}],
                   "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "use-radius": "true"}],
                   "/radius": [{"id": "*r", "service": "hotspot", "address": "127.0.0.5", "src-address": "127.0.0.1",
                                "comment": "EasyHotSpot — do not edit"}],
                   "reply:/radius:monitor": [{"requests": "4", "accepts": "4", "rejects": "0", "timeouts": "0"}],
                   "/ip/hotspot": [{"id": "*h", "name": "hotspot1", "profile": "hsprof1"}]}
        for m in (doctor, vc):
            p = mock.patch.object(m, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
            p.start()
            self.addCleanup(p.stop)
        for target, value in (("apps.mikrotik.services.doctor.box_ips", lambda: {"127.0.0.1", "127.0.0.5"}),
                              ("apps.mikrotik.services.routeros.box_address", lambda mt: "127.0.0.5"),
                              ("apps.mikrotik.services.radius.selftest",
                               lambda *a, **k: {"ok": True, "ms": 2, "stale": False, "routers": 1})):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def steps(self, code="kq7m2x"):
        return {s["title"]: (s["state"], s["fix"], s["detail"]) for s in doctor.check(self.mt, code)}

    def test_a_taptap_code_on_an_old_page_is_named_and_fixed(self):
        st = self.steps()
        self.assertEqual(st["No such code on the box"][0], "fail")
        self.assertIn("The router keeps its own user kq7m2x, made by TapTap", st)
        title = "The login page sends no password with a code — this user needs the code as its password"
        self.assertEqual(st[title][:2], ("fail", "login_page"))
        self.assertIn("TapTap keeps this code on the router", st)
        self.assertNotIn("The router has its own user with this name", st)     # TapTap's code is not a box clash
        self.mt.setup = {**self.mt.setup, "login_page_v": 3}
        st = self.steps()
        self.assertEqual(st["The login page sends the code as the password, then without"][0], "ok")

    def test_switched_off_used_up_locked_and_capitals(self):
        u = self.db["/ip/hotspot/user"][0]
        u.update({"disabled": "true", "uptime": "1h", "mac-address": "AA:BB:CC:DD:EE:01"})
        st = self.steps()
        self.assertEqual(st["That user is switched off on the router"][0], "fail")
        self.assertEqual(st["Its time on the router is used up"][0], "fail")
        self.assertEqual(st["That user only logs in from the device AA:BB:CC:DD:EE:01"][0], "warn")
        st = self.steps("KQ7M2X")                                           # the keyboard typed capitals
        self.assertEqual(st["The router has “kq7m2x” — capitals and small letters differ"][0], "fail")

    def test_owners(self):
        self.assertEqual(doctor.owner_of({"comment": "TapTap voucher X"}), "taptap")
        self.assertEqual(doctor.owner_of({"comment": "vc-123-12.19.26-1h"}), "mikhmon")
        self.assertEqual(doctor.owner_of({"comment": f"{vc.MARK}abc"}), "box")
        self.assertEqual(doctor.owner_of({"comment": ""}), "router")
