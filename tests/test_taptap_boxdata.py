"""The box tells TapTap its business in numbers and the routers it is the brain for; TapTap's prices fill in the
plans without one, and a different price waits for the owner's click."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.billing.models import Sale
from apps.hotspot.models import Plan
from apps.hotspot.services.vouchers import create_batch
from apps.taptap import boxdata


class BoxDataTests(TestCase):
    def setUp(self):
        self.p1 = Plan.objects.create(name="1Hour", price=0, source="taptap")
        self.p2 = Plan.objects.create(name="1Day", price=25)
        self.p3 = Plan.objects.create(name="Week", price=150)

    def test_numbers_only(self):
        u = get_user_model().objects.create_superuser("b", "b@x.gm", "pw")
        create_batch(plan=self.p2, quantity=4, user=u)
        Sale.objects.create(plan=self.p2, amount=25, channel="cash")
        rep = boxdata.hotspot_report()
        self.assertEqual(rep["vouchers"], {"unused": 4})
        self.assertEqual(rep["sales"]["today"], {"amount": "25.00", "count": 1})
        self.assertEqual(rep["plans_no_price"], 1)
        text = str(rep)
        for v in self.p2.vouchers.all():
            self.assertNotIn(v.code, text)                                      # never a code

    def test_prices(self):
        out = boxdata.absorb_prices([{"profile": "1Hour", "name": "1 Hour", "price": "10.00"},
                                     {"profile": "1Day", "name": "1 Day", "price": "30"},
                                     {"profile": "Week", "name": "Week", "price": "150"},
                                     {"profile": "Free", "price": "0", "free": True}, "junk"])
        self.p1.refresh_from_db(); self.p2.refresh_from_db()                   # noqa: E702
        self.assertEqual(float(self.p1.price), 10.0)                            # no price: TapTap's at once
        self.assertEqual(float(self.p2.price), 25.0)                            # a price set here is kept…
        self.assertTrue(self.p2.ros_extra["taptap_price_differs"])
        self.assertEqual(out["differ"], [("1Day", "25.00", "30")])
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))
        self.assertContains(self.client.get("/hotspot/plans/"), "TapTap says 30")
        self.client.post(f"/hotspot/plans/{self.p2.pk}/taptap-price/")         # …until the owner takes TapTap's
        self.p2.refresh_from_db()
        self.assertEqual(float(self.p2.price), 30.0)
        self.assertNotIn("taptap_price_differs", self.p2.ros_extra)
        self.assertNotContains(self.client.get("/hotspot/plans/"), "TapTap says")

    def test_the_checkin_carries_it_and_takes_the_prices(self):
        from unittest import mock

        from apps.taptap import fleet
        fc = fleet.state()
        body, _ = fleet.payload(fc)
        self.assertIn("data", body)
        self.assertIn("brains", body)

        class R:
            status_code, content = 200, b"{}"

            def json(self):
                return {"ok": True, "next": 600, "plans": [{"profile": "1Hour", "price": "12"}]}
        with mock.patch.object(fleet.requests, "post", return_value=R()), \
                mock.patch.object(fleet, "sign", return_value="x" * 128), \
                mock.patch.object(fleet, "_take_hotfixes"):
            fleet.checkin(force=True)
        self.p1.refresh_from_db()
        self.assertEqual(float(self.p1.price), 12.0)
