"""Members log in everywhere (apps/hotspot/services/members.py): over RADIUS with the password hashed (CHAP — every
MikroTik and TapTap login page) or plain, on the box's own pages, after coming in from TapTap as a code, and with
older members' passwords learnt — from the code they came in as, from a plain login, or from TapTap again."""
import hashlib
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Member, Plan, Session, Voucher
from apps.hotspot.services import members
from apps.hotspot.services.auth import LoginError
from apps.mikrotik.models import MikroTik, RadiusEvent
from apps.mikrotik.services import doctor, radius
from apps.mikrotik.services import radius_codec as rc
from apps.network.models import Network
from apps.taptap.link import heartbeat_payload, run_console
from tests.test_mikrotik import SECRET, access_request, acct


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="K", host="127.0.0.1", radius_secret=SECRET, password="pw")
        self.net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                          dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        agent = mock.patch("apps.hotspot.services.auth.agent.call", return_value={})
        agent.start()
        self.addCleanup(agent.stop)
        run_console("/ip hotspot user profile add name=taptap-member-plan-7 shared-users=2 rate-limit=2M/5M")

    def answer(self, data):
        out = radius.handle(data, "127.0.0.1")
        return rc.decode(out) if out else None

    def taptap_member(self, name="anna", pw="secret", extra=""):
        out = run_console(f'/ip hotspot user add name={name} password={pw} profile=taptap-member-plan-7 '
                          f'comment="TapTap member {name} · Anna Bah" limit-uptime=30d disabled=no {extra}')
        self.assertNotIn("failure", out)
        return Member.objects.get(username=name)

    def older(self, m, pw):
        """A member saved before the box kept passwords for routers: the hash only."""
        m.set_password(pw)
        m.password_enc = ""
        m.save()
        return m


class Radius(Base):
    def test_taptap_member_logs_in_through_a_router_with_chap_and_pap(self):
        m = self.taptap_member()
        self.assertTrue(m.chap_ready)
        self.assertEqual(m.clear_password(), "secret")
        r = self.answer(access_request("anna", chap="secret")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT, r.str(rc.REPLY_MESSAGE))
        self.assertIsNotNone(r.get(rc.SESSION_TIMEOUT))
        self.assertEqual(self.answer(access_request("anna", password="secret", mac="AA:BB:CC:DD:EE:02")[0]).code,
                         rc.ACCESS_ACCEPT)
        r = self.answer(access_request("anna", chap="wrong", mac="AA:BB:CC:DD:EE:03")[0])
        self.assertEqual((r.code, r.str(rc.REPLY_MESSAGE)), (rc.ACCESS_REJECT, "Wrong username or password."))
        # TapTap changes the password: the router's next hashed login takes the new one only
        run_console("/ip hotspot user set [find name=anna] password=new1")
        self.assertEqual(self.answer(access_request("anna", chap="secret", mac="AA:BB:CC:DD:EE:04")[0]).code,
                         rc.ACCESS_REJECT)
        self.assertEqual(self.answer(access_request("anna", chap="new1", mac="AA:BB:CC:DD:EE:04")[0]).code,
                         rc.ACCESS_ACCEPT)

    def test_member_that_came_in_as_a_code_is_not_an_ended_voucher(self):
        plan = Plan.objects.get(name="taptap-member-plan-7")
        Voucher.objects.create(code="BOB7", plan=plan, source="taptap", note="TapTap member BOB7 · Bob J",
                               password="pw7", used_seconds=600, limit_uptime=7200)
        run_console("/ip hotspot user print")                      # members that came in as codes become members
        m = Member.objects.get(username="BOB7")
        self.older(m, "pw7")                                       # as an older box made it: no copy for routers
        r = self.answer(access_request("BOB7", chap="pw7")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT, r.str(rc.REPLY_MESSAGE))     # was "This voucher ended (expired)"
        m.refresh_from_db()
        self.assertEqual(m.clear_password(), "pw7")                # learnt from the code it came in as
        # usage reaches the member, not the hidden code
        self.answer(acct(rc.START, "s9", "BOB7"))
        self.assertEqual(Session.objects.get(nas_session_id="s9").member, m)

    def test_older_member_waits_for_taptap_then_works_everywhere(self):
        m = self.older(self.taptap_member("cara", "zz9"), "zz9")
        m.note = "TapTap member cara"
        m.save()
        r = self.answer(access_request("cara", chap="zz9")[0])
        self.assertEqual(r.code, rc.ACCESS_REJECT)
        ev = RadiusEvent.objects.filter(kind="auth", ok=False).latest("created")
        self.assertIn("only as a hash", ev.detail)
        self.assertLessEqual(len(ev.detail), 200)
        self.assertIn("cara", heartbeat_payload().get("mpw", "").split(","))   # TapTap is asked for it
        # TapTap's member_passwords command (TapTap core/ehs_members.py): only the password changes
        before = (m.plan_id, m.expires_at, m.active)
        out = run_console(':do { /ip hotspot user set [find name="cara"] password="zz9" } on-error={}')
        self.assertNotIn("failure", out)
        m.refresh_from_db()
        self.assertEqual(((m.plan_id, m.expires_at, m.active)), before)
        self.assertTrue(m.chap_ready)
        self.assertEqual(self.answer(access_request("cara", chap="zz9")[0]).code, rc.ACCESS_ACCEPT)
        self.assertNotIn("mpw", heartbeat_payload())

    def test_a_plain_login_teaches_the_password(self):
        m = self.older(self.taptap_member("dodo", "abc"), "abc")
        self.assertEqual(self.answer(access_request("dodo", password="abc")[0]).code, rc.ACCESS_ACCEPT)
        m.refresh_from_db()
        self.assertEqual(m.clear_password(), "abc")
        self.assertEqual(self.answer(access_request("dodo", chap="abc", mac="AA:BB:CC:DD:EE:09")[0]).code,
                         rc.ACCESS_ACCEPT)

    def test_box_members_not_from_taptap_are_never_listed_for_taptap(self):
        p = Plan.objects.create(name="Monthly", price=300, minutes=0)
        self.older(Member(username="local1", plan=p), "x1")
        self.assertNotIn("local1", heartbeat_payload().get("mpw", ""))
        self.assertEqual(members.summary()["waiting"], 1)

    def test_names_taptap_does_not_send_rest_so_others_get_their_turn(self):
        p = Plan.objects.get(name="taptap-member-plan-7")
        for i in range(members.HEARTBEAT_MAX + 5):
            self.older(Member(username=f"m{i:03d}", plan=p, note="TapTap member"), "x")
        first = members.wanted()
        self.assertEqual(len(first), members.HEARTBEAT_MAX)
        self.assertEqual(members.wanted(), first)                  # the same names until TapTap answers
        with mock.patch("time.time", return_value=__import__("time").time() + 1000):
            later = members.wanted()
        self.assertTrue(set(later).isdisjoint(first))              # a quarter of an hour unanswered: the others


class BoxPages(Base):
    def login(self, user, pw, mac="aa:bb:cc:00:00:01"):
        from apps.hotspot.portal import mikrotik_login
        return mikrotik_login(user, pw, "10.20.0.50", mac)

    def test_member_on_the_box_page_plain_and_hashed(self):
        self.taptap_member("eve", "pw5")
        self.assertIsNotNone(self.login("eve", "pw5"))
        Session.objects.all().update(status="ended")
        self.assertIsNotNone(self.login("eve", hashlib.md5(b"pw5").hexdigest()))   # pages that always hash
        with self.assertRaises(LoginError):
            self.login("eve", "nope", mac="aa:bb:cc:00:00:02")

    def test_member_that_came_in_as_a_code_on_the_box_page(self):
        plan = Plan.objects.get(name="taptap-member-plan-7")
        Voucher.objects.create(code="FIFI", plan=plan, source="taptap", note="TapTap member FIFI", password="pw8")
        run_console("/ip hotspot user print")
        self.older(Member.objects.get(username="FIFI"), "pw8")
        self.assertIsNotNone(self.login("FIFI", hashlib.md5(b"pw8").hexdigest()))
        self.assertTrue(Member.objects.get(username="FIFI").chap_ready)

    def test_older_member_plain_login_on_the_box_page_teaches_it(self):
        m = self.older(self.taptap_member("gus", "pw9"), "pw9")
        self.assertIsNotNone(self.login("gus", "pw9"))
        m.refresh_from_db()
        self.assertEqual(m.clear_password(), "pw9")


class Background(Base):
    def test_old_code_passwords_are_learnt_in_the_background(self):
        from apps.hotspot.tasks import members_passwords
        plan = Plan.objects.get(name="taptap-member-plan-7")
        Voucher.objects.create(code="HAL", plan=plan, source="taptap", note="TapTap member HAL", password="pw1")
        run_console("/ip hotspot user print")
        self.older(Member.objects.get(username="HAL"), "pw1")
        self.assertEqual(members_passwords(), 1)
        self.assertTrue(Member.objects.get(username="HAL").chap_ready)
        self.assertEqual(members_passwords(), 0)

    def test_router_test_explains_members(self):
        m = self.taptap_member("ivy", "pw2")
        out = []
        self.assertTrue(doctor.member_check(out, self.mt, "IVY"))
        titles = [s["title"] for s in out]
        self.assertIn("ivy is a member on the box", titles)
        self.assertIn("The box checks this member's password however the router sends it", titles)
        self.assertIn("The box would let this member in", titles)
        self.older(m, "pw2")
        out = []
        doctor.member_check(out, self.mt, "ivy")
        self.assertEqual([s["state"] for s in out if "only as a hash" in s["title"]], ["warn"])
        self.assertFalse(doctor.member_check([], self.mt, "nobody"))

    def test_team_partners_carry_the_password(self):
        from apps.team import sync
        m = self.taptap_member("jay", "pw3")
        row = {"clear": "pw3"}
        copy = Member(username="jay2", plan=m.plan, password=m.password)
        sync._member_clear(copy, row, True)
        self.assertEqual(copy.clear_password(), "pw3")
        copy.password = "changed-hash"
        sync._member_clear(copy, {}, True, old_hash=m.password)       # a new hash without its password: dropped
        self.assertIsNone(copy.clear_password())


class TapTapClock(Base):
    """TapTap is in charge of the time (apps/taptap/clock.py); the box when TapTap is out of reach."""

    def link(self, ok=True):
        from django.utils import timezone

        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        link.enabled, link.mode, link.last_poll_ok, link.last_poll_at = True, "link", ok, timezone.now()
        link.save()

    def test_a_stale_counter_never_ends_a_member_early(self):
        import time

        from django.utils import timezone
        m = self.taptap_member()
        Member.objects.filter(pk=m.pk).update(used_seconds=10 * 86400)    # the box counted more than TapTap saw
        run_console("/ip hotspot user set [find name=anna] limit-uptime=30d")
        m.refresh_from_db()
        self.assertAlmostEqual((m.expires_at - timezone.now()).days, 19, delta=1)   # the old sum: 11 days short
        end = int(time.time()) + 30 * 86400
        run_console(f"/ip hotspot user set [find name=anna] limit-uptime=30d ehs-ends={end}")
        m.refresh_from_db()
        self.assertEqual(int(m.expires_at.timestamp()), end)                    # TapTap's end, exactly
        run_console("/ip hotspot user set [find name=anna] limit-uptime=1d")    # a bare limit: TapTap's end holds
        m.refresh_from_db()
        self.assertEqual(int(m.expires_at.timestamp()), end)
        row = run_console("/ip hotspot user print where name=anna")
        self.assertIn(f"ehs-ends={end}", row)
        self.assertIn("limit-uptime=", row)                                     # reads like TapTap's own write
        run_console(f"/ip hotspot user set [find name=anna] limit-uptime=2d ehs-ends={int(time.time())}")   # ended
        m.refresh_from_db()
        self.assertFalse(m.is_usable())

    def test_member_row_limit_reads_like_taptap_wrote_it(self):
        import time

        from apps.taptap.align import member_row_limit
        m = self.taptap_member()
        run_console(f"/ip hotspot user set [find name=anna] ehs-ends={int(time.time()) + 3600}")
        m.refresh_from_db()
        self.assertEqual(m.plan.max_devices, 2)
        self.assertAlmostEqual(member_row_limit(m), (m.used_seconds or 0) + 2 * 3600, delta=5)   # left × slots

    def test_an_ended_code_comes_back_when_taptap_says_time_is_left(self):
        import time
        run_console('/ip hotspot user add name=T100 profile=default comment="TapTap voucher T100" limit-uptime=1h')
        v = Voucher.objects.get(code="T100")
        Voucher.objects.filter(pk=v.pk).update(status="exhausted", used_seconds=3600, first_used_at=v.created)
        run_console(f"/ip hotspot user set [find name=T100] ehs-ends={int(time.time()) + 7200}")
        v.refresh_from_db()
        self.assertEqual(v.status, "active")
        self.assertAlmostEqual(v.seconds_left(), 7200, delta=5)                 # TapTap's end, not the counter
        run_console("/ip hotspot user set [find name=T100] ehs-ends=0")
        v.refresh_from_db()
        self.assertIsNone(v.seconds_left())                                     # no end

    def test_a_code_first_used_on_the_box_starts_taptaps_time_there(self):
        run_console('/ip hotspot user add name=T200 profile=default comment="TapTap voucher T200" limit-uptime=3h')
        run_console("/ip hotspot user set [find name=T200] ehs-time=3600")
        r = self.answer(access_request("T200", chap="T200")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertAlmostEqual(r.int(rc.SESSION_TIMEOUT), 3600, delta=5)        # not the router-style 3 h
        v = Voucher.objects.get(code="T200")
        self.assertEqual(v.ros_extra.get("tt_by"), "box")
        self.answer(acct(rc.START, "s20", "T200"))
        tme = heartbeat_payload()["tme"]
        self.assertIn(f"T200={v.ros_extra['tt_ends']}", tme)                    # TapTap checks it

    def test_member_time_starts_at_the_first_login(self):
        m = self.taptap_member("kim", "pw4")
        run_console("/ip hotspot user set [find name=kim] ehs-time=7200")
        m.refresh_from_db()
        self.assertIsNone(m.expires_at)
        self.assertEqual(self.answer(access_request("kim", chap="pw4")[0]).code, rc.ACCESS_ACCEPT)
        m.refresh_from_db()
        self.assertEqual(m.ros_extra.get("tt_by"), "box")
        self.assertAlmostEqual(m.seconds_left(), 7200, delta=5)

    def test_refused_for_time_is_told_to_taptap(self):
        import time
        m = self.taptap_member("lee", "pw6")
        run_console(f"/ip hotspot user set [find name=lee] ehs-ends={int(time.time()) - 60}")
        r = self.answer(access_request("lee", chap="pw6")[0])
        self.assertIn("expired", r.str(rc.REPLY_MESSAGE))
        m.refresh_from_db()
        self.assertIn(f"lee={m.ros_extra['tt_ends']}", heartbeat_payload()["tme"])

    def test_the_first_check_in_asks_taptap_to_read_the_table_once(self):
        from apps.taptap import clock, outbox
        before = outbox.version()
        self.assertTrue(clock.announce_once())
        self.assertGreater(outbox.version(), before)
        self.assertFalse(clock.announce_once())

    def test_box_time_edits_wait_for_taptap_while_it_answers(self):
        import time

        from apps.hotspot.services import guard
        run_console('/ip hotspot user add name=T300 profile=default comment="TapTap voucher T300" limit-uptime=1h')
        end = int(time.time()) + 600
        run_console(f"/ip hotspot user set [find name=T300] ehs-ends={end}")
        v = Voucher.objects.get(code="T300")
        self.link(ok=True)
        with self.assertRaisesMessage(ValueError, "TapTap keeps this code's time"):
            guard.add_time(v, 3600, "admin")
        self.link(ok=False)                                                     # TapTap out of reach: the box
        guard.add_time(v, 3600, "admin")
        v.refresh_from_db()
        self.assertEqual(v.ros_extra["tt_ends"], end + 3600)
        self.assertEqual(v.ros_extra["tt_by"], "box")
