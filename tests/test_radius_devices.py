"""The box tells the MikroTik how many devices a login may use (Port-Limit), so a member or code made for several
devices is not held to the router's default user profile (shared-users=1) — TapTap K, 23 Dec 2026."""
from apps.hotspot.models import Member, Plan, Voucher
from apps.mikrotik.models import RadiusEvent
from apps.mikrotik.services import radius
from apps.mikrotik.services import radius_codec as rc
from tests.test_mikrotik import Base, access_request, acct


class PortLimitTests(Base):
    def test_a_code_carries_its_plans_devices(self):
        r = self.answer(access_request("48213977", chap="48213977")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertEqual(r.int(rc.PORT_LIMIT), max(1, self.plan.max_devices))
        family = Plan.objects.create(name="Family", price=50, minutes=600, plan_type="uptime", max_devices=4)
        Voucher.objects.create(code="FAM12345", plan=family)
        r = self.answer(access_request("FAM12345", chap="FAM12345", mac="AA:BB:CC:DD:EE:04")[0])
        self.assertEqual(r.int(rc.PORT_LIMIT), 4)
        self.assertIn("4 devices", RadiusEvent.objects.filter(kind="auth", ok=True).first().detail)

    def test_a_member_with_15_devices_gets_15_on_the_router_and_a_second_device_gets_in(self):
        plan = Plan.objects.create(name="Unlimited member", price=0, minutes=0, plan_type="uptime", max_devices=15)
        m = Member(username="bfoon1", plan=plan)
        m.set_password("Secret9")
        m.save()
        phone, pc = "A6:90:44:57:02:A1", "D0:3C:1F:2F:A7:CE"
        r = self.answer(access_request("bfoon1", chap="Secret9", mac=phone, ip="172.16.2.203")[0])
        self.assertEqual((r.code, r.int(rc.PORT_LIMIT)), (rc.ACCESS_ACCEPT, 15))
        self.answer(acct(rc.START, "s-phone", "bfoon1", mac=phone, ip="172.16.2.203"))
        r = self.answer(access_request("bfoon1", chap="Secret9", mac=pc, ip="172.16.4.82")[0])
        self.assertEqual((r.code, r.int(rc.PORT_LIMIT)), (rc.ACCESS_ACCEPT, 15))

    def test_the_box_still_refuses_past_the_plans_devices(self):
        plan = Plan.objects.create(name="One device", price=0, minutes=600, plan_type="uptime", max_devices=1)
        m = Member(username="awa", plan=plan)
        m.set_password("pass1234")
        m.save()
        self.answer(acct(rc.START, "s1", "awa", mac="AA:BB:CC:DD:EE:01"))
        r = self.answer(access_request("awa", chap="pass1234", mac="AA:BB:CC:DD:EE:02")[0])
        self.assertEqual(r.code, rc.ACCESS_REJECT)
        self.assertIn("already online on 1 device", r.str(rc.REPLY_MESSAGE))

    def test_free_mac_access_has_no_limit_to_send(self):
        from apps.hotspot.models import MacRule
        MacRule.objects.create(mac="aa:bb:cc:dd:ee:07", action="bypass")
        r = self.answer(access_request("AA:BB:CC:DD:EE:07", password="", mac="AA:BB:CC:DD:EE:07")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertIsNone(r.get(rc.PORT_LIMIT))

    def test_port_limit_bounds(self):
        self.assertEqual(radius.port_limit({"devices": 1000000}), radius.PORT_LIMIT_MAX)
        self.assertEqual(radius.port_limit({"devices": 3}), 3)
        self.assertIsNone(radius.port_limit({"devices": 0}))
        self.assertIsNone(radius.port_limit({}))
        self.assertIsNone(radius.port_limit({"devices": "x"}))
