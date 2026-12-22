"""Members the routers have (apps/hotspot/services/member_sync.py): a member wins over a code that is only its copy,
codes that are really members become them, the router's members and IP bindings come in, a router copy's other
password works for a day, and TapTap is asked for each member's whole state."""
import hashlib
import time
from unittest import mock

from django.core.cache import cache

from apps.hotspot.models import IpBinding, Member, Plan, Voucher
from apps.hotspot.services import member_sync
from apps.mikrotik.services import doctor
from apps.mikrotik.services import radius_codec as rc
from apps.taptap.link import heartbeat_payload, run_console
from tests.test_members_everywhere import Base
from tests.test_mikrotik import access_request

ROUTER_USERS = [
    {"id": "*1", "name": "njatteh", "password": "Nj@2026", "profile": "taptap-member-plan-3", "disabled": True,
     "comment": "TapTap member njatteh (twin)", "limit-uptime": "29w3d5h39m", "uptime": "0s"},
    {"id": "*2", "name": "ida", "password": "ida-pw", "profile": "taptap-member-plan-3", "disabled": False,
     "comment": "TapTap member ida · IDA BOJAN", "limit-uptime": "28w3d13h47m10s", "uptime": "3h"},
    {"id": "*3", "name": "G6WS9", "password": "", "profile": "24 HOURS", "disabled": False,
     "comment": "TapTap voucher G6WS9", "limit-uptime": "1d"},                       # a code: not a member
]
PROFILES = [{"name": "taptap-member-plan-3", "rate-limit": "2M/2M", "shared-users": "10"},
            {"name": "24 HOURS", "rate-limit": "2M/2M"}]
BINDINGS = [{"id": "*b1", "mac-address": "18:84:C1:AB:C5:44", "type": "bypassed", "comment": "Njatteh"},
            {"id": "*b2", "mac-address": "4C:60:BA:5E:E0:5F", "type": "bypassed", "comment": "Mimi"},
            {"id": "*b3", "mac-address": "4C:60:BA:E5:F8:67", "type": "bypassed", "comment": "Home TV (twin)"}]


class Res:
    def __init__(self, rows):
        self.rows = rows

    def call(self, cmd, args=None):
        keep = set((args or {}).get(".proplist", "").replace(".id", "id").split(",")) - {""}
        return [{k: v for k, v in r.items() if not keep or k in keep} for r in self.rows]

    def get(self, **q):
        return self.call("print")


class Conn:
    def __init__(self, users=None):
        self.menus = {"/ip/hotspot/user": users if users is not None else ROUTER_USERS,
                      "/ip/hotspot/user/profile": PROFILES, "/ip/hotspot/ip-binding": BINDINGS}

    def get_resource(self, path):
        return Res(self.menus.get(path, []))


class Sync(Base):
    def chap(self, user, pw, mac="AA:BB:CC:DD:EE:01"):
        return self.answer(access_request(user, chap=pw, mac=mac)[0])

    def test_a_member_wins_over_its_switched_off_copy(self):
        m = self.taptap_member("njatteh", "Nj@2026")
        plan = Plan.objects.get(name="taptap-member-plan-7")
        Voucher.objects.create(code="njatteh", plan=plan, password="Nj@2026", status="disabled",   # Bring in, earlier
                               note="TapTap member njatteh (twin)", ros_extra={"from_router": str(self.mt.pk)})
        r = self.chap("njatteh", "Nj@2026")
        self.assertEqual(r.code, rc.ACCESS_ACCEPT, r.str(rc.REPLY_MESSAGE))
        self.assertIsNotNone(Voucher.objects.get(code="njatteh").removed_at)          # its copy: the member's now
        self.assertTrue(Member.objects.get(pk=m.pk).active)

    def test_a_code_that_is_really_a_member_becomes_the_member(self):
        plan = Plan.objects.get(name="taptap-member-plan-7")
        Voucher.objects.create(code="jallow", plan=plan, password="JALLOW@124", status="disabled",
                               note="TapTap member jallow (twin)", limit_uptime=3600)
        r = self.chap("jallow", "JALLOW@124")
        self.assertEqual(r.code, rc.ACCESS_ACCEPT, r.str(rc.REPLY_MESSAGE))
        m = Member.objects.get(username="jallow")
        self.assertTrue(m.active)                                                      # off only as a standby copy
        self.assertEqual(m.clear_password(), "JALLOW@124")
        self.assertIn("jallow", heartbeat_payload().get("mfx", "").split(","))        # TapTap sends its truth

    def test_the_routers_members_and_bindings_come_in(self):
        got = member_sync.pull(self.mt, conn=Conn(), force=True)
        self.assertEqual((got["members"], got["members_new"]), (2, 2))
        nj, ida = Member.objects.get(username="njatteh"), Member.objects.get(username="ida")
        self.assertTrue(nj.active)                                                     # the twin is off: standby
        self.assertTrue(ida.active)
        self.assertEqual(nj.clear_password(), "Nj@2026")
        self.assertEqual(ida.full_name, "IDA BOJAN")
        self.assertEqual(nj.plan.max_devices, 10)
        self.assertFalse(Member.objects.filter(username="G6WS9").exists())
        self.assertEqual(self.chap("njatteh", "Nj@2026").code, rc.ACCESS_ACCEPT)
        self.assertEqual(IpBinding.objects.filter(router=self.mt).count(), 3)
        b = IpBinding.objects.get(mac="18:84:C1:AB:C5:44")
        self.assertEqual((b.kind, b.state, b.note, b.ends_at), ("bypassed", "on", "member:njatteh", None))
        self.assertEqual(got["bindings_members"], 1)
        again = member_sync.pull(self.mt, conn=Conn(), force=True)                    # nothing twice
        self.assertEqual((again["members_new"], again["bindings_new"]), (0, 0))
        self.assertIsNone(member_sync.pull(self.mt, conn=Conn()))                     # ten minutes between looks

    def test_a_router_copy_with_another_password_works_for_a_day_until_taptap_says(self):
        m = self.taptap_member("njatteh", "new-pw")
        got = member_sync.pull(self.mt, conn=Conn(), force=True)
        self.assertEqual(got["two_passwords"], 1)
        self.assertEqual(self.chap("njatteh", "Nj@2026").code, rc.ACCESS_ACCEPT)       # the router copy's
        self.assertEqual(self.chap("njatteh", "new-pw", mac="AA:BB:CC:DD:EE:02").code, rc.ACCESS_ACCEPT)
        self.assertIn("njatteh", heartbeat_payload().get("mfx", ""))
        from apps.hotspot.portal import mikrotik_login
        self.assertIsNotNone(mikrotik_login("njatteh", hashlib.md5(b"Nj@2026").hexdigest(), "10.20.0.50",
                                            "aa:bb:cc:00:00:07"))
        run_console('/ip hotspot user set [find name=njatteh] password="new-pw"')    # TapTap's word
        m.refresh_from_db()
        self.assertIsNone(member_sync.alt_password(m))
        self.assertEqual(self.chap("njatteh", "Nj@2026", mac="AA:BB:CC:DD:EE:03").code, rc.ACCESS_REJECT)
        with mock.patch("time.time", return_value=time.time() + 2 * 86400):
            self.assertIsNone(member_sync.alt_password(m))

    def test_members_an_older_version_switched_off_are_switched_on(self):
        m = self.taptap_member("lamin", "pw")
        Member.objects.filter(pk=m.pk).update(active=False, note="TapTap member lamin (twin)")
        member_sync.adopt()
        self.assertTrue(Member.objects.get(pk=m.pk).active)
        Member.objects.filter(pk=m.pk).update(active=False, note="TapTap member lamin · Lamin")   # TapTap's own word
        member_sync.adopt()
        self.assertFalse(Member.objects.get(pk=m.pk).active)
        r = self.chap("lamin", "pw")
        self.assertEqual(r.str(rc.REPLY_MESSAGE), "This account is switched off. Ask the shop.")

    def test_a_real_code_of_the_same_name_still_works(self):
        self.taptap_member("shop1", "pw")
        plan = Plan.objects.create(name="1 Hour", price=10, minutes=60)
        Voucher.objects.create(code="SHOP1", plan=plan)
        r = self.chap("SHOP1", "SHOP1")
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertEqual(r.str(rc.REPLY_MESSAGE) or "", "")

    def test_bring_in_takes_members_as_members(self):
        from apps.mikrotik.services import takeover
        menus = {"/ip/hotspot/user/profile": PROFILES, "/ip/hotspot/user": ROUTER_USERS}
        with mock.patch.object(takeover, "read_all", return_value=menus), \
                mock.patch.object(takeover, "hand_over", return_value=1) as handed, \
                mock.patch("apps.mikrotik.services.vouchers.sync", return_value={}), \
                mock.patch.object(member_sync, "pull", return_value={"members": 2, "members_new": 2}) as pulled:
            res = takeover.bring_in(self.mt)
        self.assertEqual(res["vouchers_new"], 1)                                       # G6WS9 only
        self.assertFalse(Voucher.objects.filter(code__in=["njatteh", "ida"]).exists())
        self.assertEqual([n for n, _r, _m in [(x[1], x[0], x[2]) for x in handed.call_args[0][1]]], ["G6WS9"])
        pulled.assert_called_once_with(self.mt, force=True)
        self.assertEqual(res["members_new"], 2)

    def test_router_test_shows_every_copy_and_device(self):
        member_sync.pull(self.mt, conn=Conn(), force=True)
        plan = Plan.objects.get(name="taptap-member-plan-3")
        Voucher.objects.create(code="njatteh2", plan=plan)
        out = []
        doctor.member_check(out, self.mt, "njatteh")
        titles = " | ".join(s["title"] for s in out)
        self.assertIn("Brought in from the router", titles)
        self.assertIn("Free access (no login) device: 18:84:C1:AB:C5:44", titles)
        cache.delete(member_sync.REFRESH)
        self.assertNotIn("mfx", heartbeat_payload())
