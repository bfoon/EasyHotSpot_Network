"""Plans can be deleted: at once when nothing uses them, else into the bin with their vouchers; restored; or deleted
permanently with their vouchers and batches — the books keep every sale and payment, with the plan's name."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.billing.models import Payment, PaymentGateway, Sale
from apps.hotspot.models import Member, Plan, Voucher
from apps.hotspot.services import plan_bin
from apps.hotspot.services.vouchers import create_batch
from apps.taptap.link import run_console


class PlanBinTests(TestCase):
    def setUp(self):
        self.plan = Plan.objects.create(name="1 Day", price=25, minutes=1440)
        self.u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.u)

    def test_an_unused_plan_is_deleted_at_once(self):
        r = self.client.post(f"/hotspot/plans/{self.plan.pk}/delete/")
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Plan.all_objects.filter(pk=self.plan.pk).exists())

    def test_a_plan_with_vouchers_goes_to_the_bin_restores_and_is_purged_keeping_the_books(self):
        b = create_batch(plan=self.plan, quantity=3, user=self.u)
        v = b.vouchers.first()
        Sale.objects.create(plan=self.plan, voucher=v, amount=25, channel="cash")
        gw = PaymentGateway.objects.create(kind="sandbox")
        Payment.objects.create(gateway=gw, plan=self.plan, amount=25, reference="R1", status="paid")
        page = self.client.get(f"/hotspot/plans/{self.plan.pk}/delete/")
        self.assertContains(page, "Move to the bin")
        self.client.post(f"/hotspot/plans/{self.plan.pk}/delete/")
        self.assertFalse(Plan.objects.filter(pk=self.plan.pk).exists())          # gone from every list…
        p = Plan.all_objects.get(pk=self.plan.pk)
        self.assertTrue(p.deleted_at)
        self.assertEqual(Voucher.objects.filter(plan=p).count(), 3)              # …its vouchers wait with it
        v.refresh_from_db()
        self.assertEqual(v.plan.name, "1 Day")                                   # a held code still finds its plan
        self.assertContains(self.client.get("/hotspot/plans/"), "Delete permanently")
        self.assertNotContains(self.client.get("/hotspot/vouchers/"), v.code)    # the bin's vouchers stay there
        self.assertContains(self.client.get(f"/hotspot/vouchers/?plan={p.pk}"), v.code)
        self.client.post(f"/hotspot/plans/bin/{p.pk}/", {"action": "restore"})
        p.refresh_from_db()
        self.assertIsNone(p.deleted_at)
        self.assertTrue(p.active and p.sell_online)
        plan_bin.to_bin(p, self.u)
        r = self.client.post(f"/hotspot/plans/bin/{p.pk}/", {"action": "purge", "confirm": "wrong"})
        self.assertTrue(Plan.all_objects.filter(pk=p.pk).exists())               # the name must be typed
        self.client.post(f"/hotspot/plans/bin/{p.pk}/", {"action": "purge", "confirm": "1 Day"})
        self.assertFalse(Plan.all_objects.filter(pk=p.pk).exists())
        self.assertEqual(Voucher.objects.count(), 0)
        s = Sale.objects.get()
        self.assertEqual((s.plan, s.plan_name, float(s.amount)), (None, "1 Day", 25.0))
        self.assertEqual(Payment.objects.get().plan_name, "1 Day")
        self.assertContains(self.client.get("/billing/sales/"), "1 Day")

    def test_members_keep_their_plan(self):
        Member.objects.create(username="ann", plan=self.plan)
        self.client.post(f"/hotspot/plans/{self.plan.pk}/delete/")
        self.assertTrue(Plan.objects.filter(pk=self.plan.pk).exists())
        with self.assertRaises(plan_bin.PlanInUse):
            plan_bin.delete(self.plan)

    def test_taptap_still_sees_a_binned_profile_while_its_codes_exist(self):
        create_batch(plan=self.plan, quantity=1, user=self.u)
        plan_bin.to_bin(self.plan, self.u)
        self.assertIn("name=1 Day", run_console("/ip hotspot user profile print"))
        out = run_console("/ip hotspot user profile add name=\"1 Day\" rate-limit=1M/2M")     # TapTap makes it again
        self.assertNotIn("failure", out)
        self.assertTrue(Plan.objects.filter(name="1 Day").exists())
        self.assertTrue(Plan.all_objects.filter(name="1 Day (in the bin)").exists())


class RouterPriceTests(TestCase):
    def test_prices_the_profile_carries(self):
        from apps.taptap.align import fill_missing_prices, router_price
        self.assertEqual(router_price({"on-login": ':put (",rem,1000,1d,1500,,Disable,"); {:local x}'})[0], 1500)
        self.assertEqual(router_price({"on-login": ':put (",ntf,25,1h,,,Disable,");'})[0], 25)
        self.assertEqual(router_price({"comment": "price 50 GMD"})[0], 50)
        self.assertEqual(router_price({"comment": "EasyHotSpot plan · price 9 GMD"}), (None, ""))
        self.assertEqual(router_price({}), (None, ""))
        out = run_console('/ip hotspot user profile add name=hour on-login=":put (\\",rem,30,1h,,,Disable,\\");"')
        self.assertNotIn("failure", out)
        self.assertEqual(float(Plan.objects.get(name="hour").price), 30.0)
        Plan.objects.create(name="old", price=0, source="taptap", ros_extra={"comment": "tarif: 75"})
        self.assertEqual([x[:2] for x in fill_missing_prices()], [("old", 75)])
