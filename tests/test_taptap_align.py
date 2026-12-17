"""TapTap and the box aligned (apps/taptap/align.py): members are members, plans carry TapTap's price, batches are
batches — through the same RouterOS commands TapTap sends."""
from django.test import TransactionTestCase
from django.utils import timezone

from apps.hotspot.models import Member, Plan, Voucher, VoucherBatch
from apps.taptap.link import run_console


class AlignTests(TransactionTestCase):
    def test_member_plan_and_member(self):
        out = run_console("/ip hotspot user profile add name=taptap-member-plan-7 shared-users=2 rate-limit=2M/5M\n"
                          '/ip hotspot user profile set [find name=taptap-member-plan-7] ehs-label="Gold" '
                          "ehs-price=1000 ehs-kind=member")
        self.assertNotIn("failure", out)
        p = Plan.objects.get(name="taptap-member-plan-7")
        self.assertEqual((float(p.price), p.ros_extra.get("label"), p.ros_extra.get("member_plan"), p.sell_online),
                         (1000.0, "Gold", True, False))
        out = run_console('/ip hotspot user add name=anna password=secret profile=taptap-member-plan-7 '
                          'comment="TapTap member anna · Anna Bah" limit-uptime=30d disabled=no')
        self.assertNotIn("failure", out)
        m = Member.objects.get(username="anna")
        self.assertTrue(m.check_password("secret"))
        self.assertEqual((m.full_name, m.plan, m.active), ("Anna Bah", p, True))
        self.assertAlmostEqual((m.expires_at - timezone.now()).days, 29, delta=1)
        self.assertFalse(Voucher.objects.filter(code="anna").exists())
        listed = run_console('/ip hotspot user print where name=anna')
        self.assertIn("name=anna", listed)
        self.assertIn("profile=taptap-member-plan-7", listed)
        run_console("/ip hotspot user set [find name=anna] disabled=yes password=new1")
        m.refresh_from_db()
        self.assertEqual((m.active, m.check_password("new1")), (False, True))
        self.assertIn("failure", run_console('/ip hotspot user add name=anna profile=taptap-member-plan-7 '
                                             'comment="TapTap member anna"'))
        run_console("/ip hotspot user remove [find name=anna]")
        self.assertFalse(Member.objects.filter(username="anna").exists())

    def test_members_that_came_in_as_codes_become_members(self):
        plan = Plan.objects.create(name="taptap-member-plan-3", price=0, minutes=0)
        v = Voucher.objects.create(code="bob", plan=plan, source="taptap", note="TapTap member bob · Bob J",
                                   password="pw7", used_seconds=600, limit_uptime=7200)
        run_console("/ip hotspot user print")
        m = Member.objects.get(username="bob")
        self.assertEqual((m.full_name, m.used_seconds, m.check_password("pw7")), ("Bob J", 600, True))
        v.refresh_from_db()
        self.assertIsNotNone(v.removed_at)                       # the code can never start again as new
        self.assertEqual(run_console("/ip hotspot user print").count("name=bob"), 1)

    def test_taptap_batches_and_prices(self):
        run_console("/ip hotspot user profile add name=1Day shared-users=1\n"
                    "/ip hotspot user profile set [find name=1Day] ehs-price=500 ehs-label=\"1 day\"")
        for code in ("V1", "V2"):
            out = run_console(f'/ip hotspot user add name={code} profile=1Day comment="TapTap voucher {code}" '
                              'ehs-batch=55 ehs-batch-name="Shop A" ehs-batch-size=100 ehs-price=500 limit-uptime=1d')
            self.assertNotIn("failure", out)
        b = VoucherBatch.objects.get()
        self.assertEqual((b.name, b.quantity, float(b.price_each), b.note), ("Shop A", 100, 500.0, "TapTap batch 55"))
        self.assertEqual(set(Voucher.objects.filter(batch=b).values_list("code", flat=True)), {"V1", "V2"})
        self.assertEqual(float(Voucher.objects.get(code="V1").price), 500.0)
        self.assertEqual(float(Plan.objects.get(name="1Day").price), 500.0)
        self.assertNotIn("ehs-batch", run_console("/ip hotspot user print where name=V1"))   # never echoed back

    def test_code_turned_member_by_taptap(self):
        run_console('/ip hotspot user add name=cara profile=default comment="TapTap voucher cara"')
        run_console('/ip hotspot user set [find name=cara] profile=taptap-member-plan-9 password=pw '
                    'comment="TapTap member cara · Cara"')
        self.assertTrue(Member.objects.filter(username="cara", full_name="Cara").exists())
        self.assertIsNotNone(Voucher.objects.get(code="cara").removed_at)
