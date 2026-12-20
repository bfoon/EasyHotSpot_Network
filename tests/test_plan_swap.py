"""Change plan — a whole batch or one voucher (apps/hotspot/services/plan_swap.py), on the box's pages, in the terminal
and when TapTap moves a code the box made (apps/taptap/ros/menus.py)."""
import datetime
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.hotspot.models import Plan, PlanSwap, Session, Voucher, VoucherEvent
from apps.hotspot.services import plan_swap as PS
from apps.hotspot.services.vouchers import create_batch


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.p_agent = mock.patch("agent.client.call", return_value={})
        self.agent = self.p_agent.start()
        self.p_sync = mock.patch("apps.mikrotik.tasks.sync_vouchers.delay")
        self.sync = self.p_sync.start()
        self.addCleanup(mock.patch.stopall)
        self.now = timezone.now()
        self.hour = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, max_devices=1,
                                        down_kbps=2048, up_kbps=1024, validity_days=30)
        self.day = Plan.objects.create(name="Day Pass", price=25, plan_type="validity", minutes=1440, max_devices=1,
                                       down_kbps=2048, up_kbps=1024, validity_days=30)
        self.week = Plan.objects.create(name="Week", price=120, plan_type="validity", minutes=10080, max_devices=2,
                                        down_kbps=8192, up_kbps=2048, validity_days=30)
        self.batch = create_batch(plan=self.day, quantity=5, name="Shop A")
        vs = list(self.batch.vouchers.order_by("code"))
        self.unsold, self.sold, self.in_use, self.ended, self.off = vs
        Voucher.objects.filter(pk=self.sold.pk).update(sold=True, sold_at=self.now)
        started = self.now - datetime.timedelta(hours=2)
        Voucher.objects.filter(pk=self.in_use.pk).update(status="active", first_used_at=started, sold=True, sold_at=started,
                                                         expires_at=started + datetime.timedelta(days=1), used_seconds=3000)
        v = Voucher.objects.get(pk=self.ended.pk)
        v.first_used_at, v.expires_at, v.status = self.now - datetime.timedelta(days=2), self.now - datetime.timedelta(days=1), "expired"
        v.save()
        Voucher.objects.filter(pk=self.off.pk).update(status="disabled")
        for name in ("unsold", "sold", "in_use", "ended", "off"):
            setattr(self, name, Voucher.objects.get(pk=getattr(self, name).pk))

    def fresh(self, v):
        return Voucher.objects.select_related("plan").get(pk=v.pk)


class EngineTests(Base):
    def test_preview_says_what_would_move_and_changes_nothing(self):
        d = PS.preview(self.batch.vouchers.all(), self.week)
        self.assertEqual((d["moved"], d["unused"], d["in_use"], d["repriced"]), (3, 3, 0, 2))
        self.assertEqual(d["skipped"], {"in_use_stays": 1, "ended": 1})
        self.assertEqual((d["value_before"], d["value_after"]), (50.0, 240.0))        # two unsold codes, 25 → 120
        self.assertEqual(d["from"]["name"], "Day Pass")
        self.assertEqual(self.fresh(self.unsold).plan, self.day)
        d = PS.preview(self.batch.vouchers.all(), self.week, in_use="keep")
        self.assertEqual((d["moved"], d["in_use"]), (4, 1))
        self.assertEqual(d["samples"][0]["code"], self.in_use.code)

    def test_a_batch_moves_its_stock_and_leaves_the_rest_as_sold(self):
        sw = PS.apply(self.batch.vouchers.all(), self.week, by="boss", batch=self.batch)
        self.assertEqual((self.fresh(self.unsold).plan, self.fresh(self.unsold).price), (self.week, 120))
        self.assertEqual((self.fresh(self.sold).plan, self.fresh(self.sold).price), (self.week, 25))   # sold: its price
        self.assertEqual(self.fresh(self.off).plan, self.week)                                         # off, never used
        self.assertEqual(self.fresh(self.off).status, "disabled")
        self.assertEqual(self.fresh(self.in_use).plan, self.day)                                       # in use: stays
        self.assertEqual(self.fresh(self.ended).plan, self.day)                                        # ended: never
        self.batch.refresh_from_db()
        self.assertEqual((self.batch.plan, self.batch.price_each), (self.week, 120))
        self.assertEqual((sw.moved, sw.counts["repriced"], sw.from_name), (3, 2, "Day Pass"))
        self.assertIn("plan_moved", self.fresh(self.unsold).ros_extra)                                 # for TapTap
        self.assertTrue(VoucherEvent.objects.filter(voucher=self.unsold, kind="plan").exists())
        self.sync.assert_not_called()                     # on commit (the test never commits)…
        with self.captureOnCommitCallbacks(execute=True):
            PS.apply([self.fresh(self.unsold)], self.day, by="boss")
        self.sync.assert_called_once()                    # …routers keeping copies get the new profile at once

    def test_keep_prices_leaves_every_price(self):
        PS.apply(self.batch.vouchers.all(), self.week, by="boss", batch=self.batch, reprice=False)
        self.assertEqual(self.fresh(self.unsold).price, 25)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.price_each, 25)

    def test_in_use_keep_their_time_left_or_get_the_new_plans_time(self):
        left = self.in_use.seconds_left(self.now)
        PS.apply([self.in_use], self.week, by="boss", in_use="keep", now=self.now)
        v = self.fresh(self.in_use)
        self.assertEqual(v.plan, self.week)
        self.assertLess(abs(v.seconds_left(self.now) - left), 61)
        self.assertEqual(v.price, self.in_use.price)                                       # sold when it started

        PS.apply([v], self.day, by="boss", in_use="fresh", now=self.now)                   # back, then fresh to week
        PS.apply([self.fresh(v)], self.week, by="boss", in_use="fresh", now=self.now)
        v = self.fresh(v)
        self.assertEqual(v.expires_at, v.first_used_at + datetime.timedelta(days=7))

    def test_online_time_left_is_kept_across_plan_types(self):
        b = create_batch(plan=self.hour, quantity=1)
        v = b.vouchers.get()
        Voucher.objects.filter(pk=v.pk).update(status="active", first_used_at=self.now - datetime.timedelta(minutes=30),
                                               used_seconds=1200, sold=True,
                                               expires_at=self.now + datetime.timedelta(days=29))
        v = self.fresh(v)
        self.assertEqual(v.seconds_left(self.now), 2400)
        PS.apply([v], self.day, by="boss", in_use="keep", now=self.now)          # online time → calendar plan
        self.assertLess(abs(self.fresh(v).seconds_left(self.now) - 2400), 61)
        PS.apply([self.fresh(v)], self.hour, by="boss", in_use="keep", now=self.now)   # and back
        self.assertLess(abs(self.fresh(v).seconds_left(self.now) - 2400), 61)

    def test_nobody_is_cut_off_by_a_plan_change(self):
        b = create_batch(plan=self.day, quantity=1)
        v = b.vouchers.get()
        Voucher.objects.filter(pk=v.pk).update(status="active", first_used_at=self.now - datetime.timedelta(hours=3),
                                               used_seconds=7200, sold=True, expires_at=self.now + datetime.timedelta(hours=21))
        with self.assertRaisesMessage(PS.SwapError, "the new plan would leave them nothing"):
            PS.apply([self.fresh(v)], self.hour, by="boss", in_use="fresh")
        self.assertEqual(self.fresh(v).plan, self.day)

    def test_online_customers_get_the_new_speed_at_once(self):
        Session.objects.create(voucher=self.in_use, ip="10.10.0.9", mac="aa:bb:cc:00:00:09", status="active")
        PS.apply([self.in_use], self.week, by="boss", in_use="keep")
        self.agent.assert_any_call("hs_set_rate", ip="10.10.0.9", down_kbps=8192, up_kbps=2048)
        self.assertEqual(Session.objects.get(ip="10.10.0.9").down_kbps, 8192)

    def test_taptap_codes_are_taptaps(self):
        v = Voucher.objects.create(code="TT0001", plan=self.day, source="taptap", price=25)
        with self.assertRaisesMessage(PS.SwapError, "made on TapTap"):
            PS.apply([v], self.week, by="boss")

    def test_undo_puts_back_what_nothing_changed_since(self):
        sw = PS.apply(self.batch.vouchers.all(), self.week, by="boss", batch=self.batch)
        Voucher.objects.filter(pk=self.off.pk).update(plan=self.hour)             # moved again by hand since
        Voucher.objects.filter(pk=self.unsold.pk).update(sold=True, sold_at=self.now)   # and sold at 120 since
        self.assertEqual(PS.undo(sw, by="boss"), 2)
        self.assertEqual((self.fresh(self.unsold).plan, self.fresh(self.unsold).price), (self.day, 120))   # sold: keeps
        self.assertEqual(self.fresh(self.sold).plan, self.day)
        self.assertEqual(self.fresh(self.off).plan, self.hour)
        self.batch.refresh_from_db()
        self.assertEqual((self.batch.plan, self.batch.price_each), (self.day, 25))
        with self.assertRaisesMessage(PS.SwapError, "already undone"):
            PS.undo(sw, by="boss")

    def test_only_the_last_change_of_a_batch_can_be_undone(self):
        first = PS.apply(self.batch.vouchers.all(), self.week, by="boss", batch=self.batch)
        PS.apply(self.batch.vouchers.all(), self.hour, by="boss", batch=self.batch)
        self.assertEqual(PS.can_undo(first)[0], False)
        self.assertIn("undo that first", PS.can_undo(first)[1])


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.boss = get_user_model().objects.create_superuser("boss", "", "pw")
        self.client.force_login(self.boss)

    def test_batch_page_window_preview_change_and_undo(self):
        r = self.client.get(f"/hotspot/batches/{self.batch.pk}/")
        html = r.content.decode()
        self.assertContains(r, 'id="psModal"')
        self.assertIn(f'value="{self.week.pk}"', html)
        self.assertIn("plan-swap.js", html)
        r = self.client.get("/hotspot/plan-swap/preview/", {"batch": self.batch.pk, "to": self.week.pk, "in_use": "keep"})
        self.assertEqual((r.json()["moved"], r.json()["in_use"]), (4, 1))
        r = self.client.post("/hotspot/plan-swap/", {"batch": self.batch.pk, "to": self.week.pk, "in_use": "stay",
                                                     "reprice": "1"}, follow=True)
        self.assertContains(r, "3 vouchers now on Week")
        self.assertContains(r, "Plan changes")
        sw = PlanSwap.objects.get()
        self.assertContains(r, f"/hotspot/plan-swap/{sw.pk}/undo/")
        r = self.client.post(f"/hotspot/plan-swap/{sw.pk}/undo/", follow=True)
        self.assertContains(r, "Undone: 3 vouchers back on Day Pass")
        self.assertEqual(self.fresh(self.unsold).plan, self.day)

    def test_voucher_page(self):
        r = self.client.get(f"/hotspot/vouchers/{self.unsold.pk}/")
        self.assertContains(r, 'data-bs-target="#psModal"')
        self.assertNotContains(r, 'name="in_use" value="keep"')           # not in use: no question about it
        r = self.client.post("/hotspot/plan-swap/", {"voucher": self.unsold.pk, "to": self.week.pk, "reprice": "1"}, follow=True)
        self.assertContains(r, "1 voucher now on Week")
        self.assertContains(r, "Undo")                                       # its own change, on its page
        r = self.client.get(f"/hotspot/vouchers/{self.in_use.pk}/")
        self.assertContains(r, 'name="in_use" value="keep"')
        tt = Voucher.objects.create(code="TT0002", plan=self.day, source="taptap", price=25)
        self.assertContains(self.client.get(f"/hotspot/vouchers/{tt.pk}/"), "change it on TapTap")
        self.assertNotContains(self.client.get(f"/hotspot/vouchers/{self.ended.pk}/"), 'id="psModal"')

    def test_errors_say_why(self):
        r = self.client.post("/hotspot/plan-swap/", {"voucher": self.ended.pk, "to": self.week.pk}, follow=True)
        self.assertContains(r, "Nothing to move: 1 ended")
        r = self.client.get("/hotspot/plan-swap/preview/", {"batch": self.batch.pk})
        self.assertEqual(r.status_code, 400)


class TerminalTests(Base):
    def run_cmd(self, *a):
        out = StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", *a)
        return out.getvalue()

    def test_batch_and_voucher_in_the_terminal(self):
        text = self.run_cmd("batch", "plan", "Shop A", "week", "--dry-run")
        self.assertIn("3 voucher", text)
        self.assertEqual(self.fresh(self.unsold).plan, self.day)
        text = self.run_cmd("batch", "plan", "Shop A", "week", "--in-use", "keep")
        self.assertEqual((self.fresh(self.unsold).plan, self.fresh(self.in_use).plan), (self.week, self.week))
        self.run_cmd("voucher", "plan", self.unsold.code, "1 hour", "--keep-price")
        self.assertEqual((self.fresh(self.unsold).plan, self.fresh(self.unsold).price), (self.hour, 120))
        text = self.run_cmd("batch", "plans", "Shop A")
        self.assertIn("Day Pass", text)
        self.assertIn("Week", text)


class TapTapTests(Base):
    def setUp(self):
        super().setUp()
        from apps.taptap.ros.menus import HotspotUsers, RosIdMap
        self.m, self.ids = HotspotUsers(), RosIdMap

    def rid(self, v):
        return self.ids.rid(self.m.kind, v.pk)

    def test_taptap_moving_the_box_codes_follows_the_box_rules(self):
        rows = {r["name"]: r for r in self.m.rows(None)}
        self.assertEqual(rows[self.unsold.code]["ehs-batch-plan"], "Day Pass")
        self.assertNotIn("ehs-plan-moved", rows[self.unsold.code])
        for v in (self.unsold, self.sold, self.off):
            self.m.set(None, self.rid(v), {"profile": "Week"})
        self.m.set(None, self.rid(self.in_use), {"profile": "Week", "ehs-price": "99.00"})
        self.assertEqual((self.fresh(self.unsold).plan, self.fresh(self.unsold).price), (self.week, 120))
        self.assertEqual(self.fresh(self.sold).price, 25)
        v = self.fresh(self.in_use)
        self.assertEqual(v.plan, self.week)
        self.assertLess(abs(v.seconds_left() - self.in_use.seconds_left()), 61)          # in use: time left kept
        self.assertTrue(VoucherEvent.objects.filter(voucher=self.unsold, kind="plan", by="TapTap").exists())
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.plan, self.week)          # every live code is on Week now: the batch is too
        self.assertEqual(self.m.rows(None)[0]["ehs-batch-plan"], "Week")

    def test_taptap_price_is_used_and_the_box_change_is_marked_for_taptap(self):
        self.m.set(None, self.rid(self.unsold), {"profile": "Week", "ehs-price": "99.00"})
        self.assertEqual(self.fresh(self.unsold).price, 99)
        PS.apply([self.fresh(self.unsold)], self.day, by="boss")
        row = next(r for r in self.m.rows(None) if r["name"] == self.unsold.code)
        self.assertIn("ehs-plan-moved", row)
        self.assertEqual((row["profile"], row["ehs-price"]), ("Day Pass", "25.00"))


class TapTapLinkScriptTests(Base):
    """TapTap's own ``hotspot_users_plan`` script (built by bfoon/taptap core/agent.py wrap + command_body, in
    fixtures/taptap_link_scripts.json "users_plan") run by the box's script engine over TapTap Link."""

    def test_taptaps_plan_command_moves_the_box_codes_with_the_box_rules(self):
        from apps.network.models import Network
        from apps.taptap import link as tt
        from apps.taptap.models import TapTapLink

        from .test_taptap_script import FIX, URL, FakeTapTap
        Network.objects.get_or_create(name="Hotspot", defaults=dict(iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                                                    dhcp_start="10.20.0.10", dhcp_end="10.20.3.250"))
        link = TapTapLink.get()
        link.base_url = URL
        link.save()
        tt_week = Plan.objects.create(name="TT Week", price=150, plan_type="validity", minutes=10080, max_devices=1)
        b = create_batch(plan=self.day, quantity=3, name="Plan cross-check")
        p1, p2, p3 = list(b.vouchers.order_by("code"))
        for v, code in ((p1, "PLAN01"), (p2, "PLAN02"), (p3, "PLAN03")):
            Voucher.objects.filter(pk=v.pk).update(code=code)
        started = self.now - datetime.timedelta(hours=2)
        for code in ("PLAN02", "PLAN03"):
            Voucher.objects.filter(code=code).update(status="active", first_used_at=started, sold=True, sold_at=started,
                                                     expires_at=started + datetime.timedelta(days=1), used_seconds=600)
        case = FIX["cases"]["users_plan"]
        tap = FakeTapTap()
        with mock.patch("apps.taptap.link._after"):
            self.assertEqual(tt.handle_commands(tap, link, case["script"]), 1)
        self.assertIn("ok", [s for s, _ in tap.acks()[str(case["ids"][0])]], link._script_error)
        week = Plan.objects.get(name="TT Week")
        self.assertEqual(week.pk, tt_week.pk)            # the profile was there: TapTap only makes a missing one
        one, two, three = (Voucher.objects.get(code=c) for c in ("PLAN01", "PLAN02", "PLAN03"))
        self.assertEqual((one.plan, one.price), (week, 120))                       # not sold: TapTap's price
        self.assertEqual(two.plan, week)
        self.assertLess(abs((two.expires_at - started).total_seconds() - 86400), 61)   # keep: its end stays
        self.assertEqual(three.expires_at, started + datetime.timedelta(days=7))        # fresh: the plan from first login
        self.assertEqual(Plan.objects.get(pk=b.plan_id).name, "Day Pass")
        b.refresh_from_db()
        self.assertEqual(b.plan, week)                                              # all three moved: so did the batch
