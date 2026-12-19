"""The box tells TapTap its business in numbers and the routers it is the brain for; TapTap's prices fill in the
plans without one, and a different price waits for the owner's click."""
from unittest import mock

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


class FollowPlansTests(TestCase):
    """Switched off, deleted or restored in TapTap → the same on the box (like on a MikroTik); a change made on the
    box stays until TapTap's state changes."""

    def setUp(self):
        self.u = get_user_model().objects.create_superuser("b", "b@x.gm", "pw")
        self.hour = Plan.objects.create(name="1Hour", price=10)
        self.day = Plan.objects.create(name="1Day", price=25)
        self.mine = Plan.objects.create(name="Box only", price=5)

    def tt(self, **over):
        rows = {"h": {"id": "h", "name": "1 Hour", "profile": "1Hour", "price": "10", "active": True, "deleted": False},
                "d": {"id": "d", "name": "1Day", "profile": "1Day", "price": "25", "active": True, "deleted": False}}
        for k, v in over.items():
            if v is None:
                rows.pop(k)
            else:
                rows[k] = {**rows[k], **v}
        return list(rows.values())

    def follow(self, complete=True, business="biz1", **over):
        out = boxdata.follow_plans(self.tt(**over), complete=complete, business=business)
        for p in (self.hour, self.day, self.mine):
            p.refresh_from_db() if Plan.all_objects.filter(pk=p.pk).exists() else None
        return out

    def test_linked_by_name_then_off_and_on_follow_taptap(self):
        out = self.follow()
        self.assertEqual(sorted(out["linked"]), ["1Day", "1Hour"])
        self.assertEqual(self.hour.ros_extra["taptap_id"], "h")
        self.assertNotIn("taptap_id", self.mine.ros_extra or {})
        out = self.follow(h={"active": False})
        self.assertEqual(out["off"], ["1Hour"])
        self.assertFalse(self.hour.active)
        self.follow(h={"active": False})                                    # nothing new: stays as it is
        self.assertFalse(self.hour.active)
        self.follow()
        self.assertTrue(self.hour.active)                                   # on in TapTap: on here
        self.day.active = False                                             # switched off on the box…
        self.day.save()
        self.follow()
        self.day.refresh_from_db()
        self.assertFalse(self.day.active)                                   # …stays off until TapTap changes

    def test_off_in_taptap_when_first_seen(self):
        self.follow(d={"active": False})
        self.assertFalse(self.day.active)

    def test_deleted_in_taptap_deleted_or_binned_here_and_restored(self):
        self.follow()
        create_batch(plan=self.day, quantity=3, user=self.u)
        out = self.follow(h={"deleted": True}, d={"deleted": True})
        self.assertEqual((out["deleted"], out["binned"]), (["1Hour"], ["1Day"]))
        self.assertFalse(Plan.all_objects.filter(pk=self.hour.pk).exists())  # unused: gone
        self.assertIsNotNone(self.day.deleted_at)                           # vouchers: in the bin with them
        self.assertEqual(self.day.deleted_by, "TapTap")
        self.assertTrue(self.day.bin_info["by_taptap"])
        self.assertEqual(self.day.vouchers.count(), 3)
        out = self.follow(h=None)                                           # restored in TapTap
        self.assertEqual(out["restored"], ["1Day"])
        self.assertIsNone(self.day.deleted_at)
        self.assertTrue(self.mine.active)                                   # the box's own plan: never touched

    def test_purged_in_taptap(self):
        self.follow()
        self.follow(h=None, complete=False)                                 # an incomplete list proves nothing
        self.assertTrue(Plan.objects.filter(pk=self.hour.pk).exists())
        self.follow(h=None, business="biz2")                                # another account: deletes nothing
        self.assertTrue(Plan.objects.filter(pk=self.hour.pk).exists())
        boxdata.follow_plans([], complete=True, business="biz1")            # empty: never a reason to delete
        self.assertTrue(Plan.objects.filter(pk=self.hour.pk).exists())
        self.follow(h=None)
        self.assertFalse(Plan.all_objects.filter(pk=self.hour.pk).exists())

    def test_members_hold_a_deletion(self):
        from apps.hotspot.models import Member
        self.follow()
        Member.objects.create(username="ann", plan=self.hour)
        out = self.follow(h={"deleted": True})
        self.assertEqual(out["held"], ["1Hour"])
        self.assertIsNone(self.hour.deleted_at)
        self.assertIn("ann", self.hour.ros_extra["taptap_held"])

    def test_disable_button(self):
        self.client.force_login(self.u)
        r = self.client.post(f"/hotspot/plans/{self.day.pk}/toggle/", follow=True)
        self.assertContains(r, "is off")
        self.day.refresh_from_db()
        self.assertFalse(self.day.active)
        self.assertContains(r, "Enable")
        self.client.post(f"/hotspot/plans/{self.day.pk}/toggle/")
        self.day.refresh_from_db()
        self.assertTrue(self.day.active)


class DeletionsToTapTapTests(TestCase):
    """Box → TapTap: what the owner deletes here is sent with the check-in; what TapTap deleted is never sent back."""

    def setUp(self):
        from apps.taptap.models import TapTapDeletion
        self.D = TapTapDeletion
        self.u = get_user_model().objects.create_superuser("b", "b@x.gm", "pw")

    def test_plans_vouchers_members_are_noted_and_answered(self):
        from apps.hotspot.models import Member
        from apps.hotspot.services import plan_bin
        from apps.taptap import deletions
        day = Plan.objects.create(name="1Day", price=25, ros_extra={"taptap_id": "77"})
        b = create_batch(plan=day, quantity=2, user=self.u)
        v = b.vouchers.first()
        v.delete()
        Member.objects.create(username="ann", plan=day).delete()
        self.assertEqual(plan_bin.delete(day, self.u), "binned")
        rows = deletions.report()
        self.assertEqual([(r["kind"], r["key"]) for r in rows], [("voucher", v.code), ("member", "ann"), ("plan", "77")])
        self.assertFalse(rows[-1]["purge"])
        plan_bin.purge(Plan.all_objects.get(pk=day.pk), self.u)           # for good: its last code and the plan again
        rows = deletions.report()
        self.assertEqual(rows[-1]["kind"], "plan")
        self.assertTrue(rows[-1]["purge"])
        self.assertEqual(len([r for r in rows if r["kind"] == "voucher"]), 2)
        deletions.absorb({rows[0]["id"]: {"status": "done", "text": "In TapTap's bin."}, "x": "junk"})
        self.assertEqual(self.D.objects.get(pk=rows[0]["id"]).status, "done")

    def test_what_taptap_deleted_is_not_sent_back(self):
        from apps.hotspot.services import guard, plan_bin
        from apps.taptap import deletions
        from apps.taptap.outbox import from_taptap
        p = Plan.objects.create(name="1Hour", price=10)
        b = create_batch(plan=p, quantity=3, user=self.u)
        with from_taptap():
            b.vouchers.first().delete()
        with guard.acting("TapTap"):
            b.vouchers.first().delete()
        with deletions.quiet():
            b.vouchers.first().delete()
        q = Plan.objects.create(name="Other", price=1)
        plan_bin.delete(q, user="TapTap")
        self.assertEqual(deletions.report(), [])

    def test_the_checkin_carries_them_and_takes_the_answers(self):
        from apps.taptap import deletions, fleet
        from apps.taptap.models import FleetCheckin
        from tests.test_fleet import AID, FakeTapTap
        p = Plan.objects.create(name="1Hour", price=10)
        create_batch(plan=p, quantity=1, user=self.u).vouchers.get().delete()
        row = deletions.report()[0]
        tt = FakeTapTap()
        orig = tt.post

        def post(url, data=None, **kw):
            r = orig(url, data=data, **kw)
            body = r.json()
            body.setdefault("acked", {})["deletes"] = {row["id"]: {"status": "kept", "text": "Used — switched off."}}
            r.json = lambda: body
            return r
        with mock.patch.object(fleet, "appliance_id", return_value=AID), \
                mock.patch.object(fleet.requests, "post", side_effect=post), \
                mock.patch("apps.updates.services.installed", return_value={"sha": "a" * 40}):
            fc = FleetCheckin.get()
            fc.enabled = True
            fc.save()
            fleet.checkin(force=True)
        self.assertEqual(tt.calls[-1]["body"]["deletes"][0]["key"], row["key"])
        d = self.D.objects.get(pk=row["id"])
        self.assertEqual((d.status, d.answer), ("kept", "Used — switched off."))
        self.client.force_login(self.u)
        self.assertContains(self.client.get("/taptap/"), "Used — switched off.")
