"""The voucher guard: an ended code stays ended — on the box, on every router (a new one, a restored one) and
through TapTap — until an admin adds time, reopens it or gives it again as new."""
import datetime
import importlib
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.hotspot.models import HotspotSettings, Plan, Session, Voucher, VoucherEvent
from apps.hotspot.services import guard
from apps.hotspot.services.auth import LoginError, login_voucher
from apps.hotspot.services.vouchers import create_batch
from apps.mikrotik.models import MikroTik, VoucherCounter
from apps.mikrotik.services import vguard
from apps.mikrotik.services import vouchers as vc

from .test_mikrotik import _ctx
from .test_mikrotik_vouchers import Conn


def kinds(v):
    return list(VoucherEvent.objects.filter(code=v.code).values_list("kind", flat=True))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.hour = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, max_devices=1)
        self.day = Plan.objects.create(name="Day Pass", price=25, plan_type="validity", minutes=1440, max_devices=2)

    def code(self, plan=None, **kw):
        v = create_batch(plan=plan or self.hour, quantity=1).vouchers.get()
        if kw:
            Voucher.objects.filter(pk=v.pk).update(**kw)
            v.refresh_from_db()
        return v

    def ended(self, plan=None):
        v = self.code(plan)
        v.start()
        v.used_seconds = 3600
        v.status = "exhausted"
        v.save()
        return Voucher.objects.get(pk=v.pk)


class RatchetTests(Base):
    def test_usage_never_goes_down_and_ended_stays_ended(self):
        v = self.ended()
        self.assertIsNotNone(v.ended_at)
        self.assertEqual(v.ended_reason, "time used up")
        self.assertIn("ended", kinds(v))
        # an old screen / a sync / TapTap writes "unused, nothing used"
        v.used_seconds, v.status, v.first_used_at, v.expires_at = 0, "unused", None, None
        v.save()
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds), ("exhausted", 3600))
        self.assertIsNotNone(v.first_used_at)
        self.assertIn("blocked", kinds(v))
        # the same through update_fields
        v.status = "active"
        v.save(update_fields=["status", "updated"])
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "exhausted")

    def test_usage_ticks_still_pass(self):
        v = self.code()
        v.start()
        v.save()
        v.used_seconds = 120
        v.save(update_fields=["used_seconds", "updated"])
        self.assertEqual(Voucher.objects.get(pk=v.pk).used_seconds, 120)

    def test_expiry_job_ends_codes_through_the_guard(self):
        from apps.hotspot.services.accounting import expire_vouchers
        v = self.code(self.day)
        v.start(timezone.now() - datetime.timedelta(days=2))
        v.save()
        expire_vouchers()
        v.refresh_from_db()
        self.assertEqual(v.status, "expired")
        self.assertEqual(v.ended_reason, "time ran out on the calendar")
        self.assertIn("ended", kinds(v))

    def test_migration_backfills_codes_that_had_ended(self):
        v = self.code()
        Voucher.objects.filter(pk=v.pk).update(status="exhausted", ended_at=None)
        mig = importlib.import_module("apps.hotspot.migrations.0008_voucher_guard")
        from django.apps import apps
        mig.already_ended(apps, None)
        v.refresh_from_db()
        self.assertIsNotNone(v.ended_at)


class AdminTests(Base):
    def test_add_time_goes_on_top_and_brings_it_back(self):
        v = self.ended()
        guard.add_time(v, 1800, "alice")
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds, v.extra_seconds), ("active", 3600, 1800))
        self.assertIsNone(v.ended_at)
        self.assertEqual(v.seconds_left(), 1800)
        self.assertIn("time_added", kinds(v))

    def test_add_time_to_an_unstarted_calendar_code_is_refused(self):
        with self.assertRaises(ValueError):
            guard.add_time(self.code(self.day), 600, "alice")

    def test_end_now_refuses_logins_with_a_clear_message(self):
        from apps.network.models import Network
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot")
        v = self.code()
        guard.end_now(v, "alice", "refund")
        v.refresh_from_db()
        self.assertTrue(v.is_ended)
        with self.assertRaises(LoginError) as e:
            login_voucher(v.code, "10.20.0.9", "aa:bb:cc:00:00:09")
        self.assertIn("This voucher ended", str(e.exception))
        self.assertIn("Ask the shop to add time", str(e.exception))
        self.assertIn("login_refused", kinds(v))
        # it still had time: the admin can reopen it
        guard.reopen(v, "alice")
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "unused")

    def test_enable_does_not_revive_an_ended_code(self):
        v = self.ended()
        v.status = "disabled"
        v._guard_ok = ("disable", "alice")
        v.save()
        guard.enable(Voucher.objects.get(pk=v.pk), "alice")
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "exhausted")

    def test_renew_counts_from_now_and_marks_router_copies_old(self):
        mt = MikroTik.objects.create(name="Shop", host="192.0.2.1", password="pw", mode="hotspot")
        v = self.ended()
        Session.objects.create(voucher=v, nas=mt, seconds=3600, status="closed", ip="10.5.50.2")
        guard.renew(v, "alice")
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds, v.first_used_at), ("unused", 0, None))
        self.assertIsNotNone(v.counted_from)
        self.assertTrue(VoucherCounter.objects.get(voucher=v, router=mt).stale)
        self.assertEqual(vguard.acct(v, mt), (0, 0))                      # the old session doesn't count

    def test_deleted_used_code_is_never_made_again(self):
        v = self.ended()
        code = v.code
        v.delete()
        self.assertIsNotNone(guard.tombstone(code))
        from apps.hotspot.services.models_tomb import taken
        self.assertIn(code, taken([code]))


class TapTapTests(Base):
    def setUp(self):
        super().setUp()
        from apps.taptap.ros.menus import HotspotUsers
        self.m = HotspotUsers()

    def rid(self, v):
        from apps.taptap.ros.menus import RosIdMap
        return RosIdMap.rid(self.m.kind, v.pk)

    def test_remove_keeps_a_used_code_and_add_brings_it_back_as_it_was(self):
        v = self.ended()
        self.m.remove(None, self.rid(v))
        v.refresh_from_db()
        self.assertIsNotNone(v.removed_at)
        self.assertNotIn(v.code, [r["name"] for r in self.m.rows(None)])
        self.m.add(None, {"name": v.code, "profile": "default", "limit-uptime": "1h"})
        v.refresh_from_db()
        self.assertIsNone(v.removed_at)
        self.assertEqual((v.status, v.used_seconds), ("exhausted", 3600))

    def test_unused_code_is_really_deleted(self):
        v = self.code()
        self.m.remove(None, self.rid(v))
        self.assertFalse(Voucher.objects.filter(pk=v.pk).exists())

    def test_add_of_a_deleted_used_code_is_kept_ended(self):
        v = self.ended()
        code = v.code
        v.delete()
        self.m.add(None, {"name": code, "profile": "default", "limit-uptime": "1h"})
        n = Voucher.objects.get(code=code)
        self.assertEqual((n.status, n.used_seconds), ("exhausted", 3600))

    def test_reset_counters_asks_the_admin(self):
        v = self.ended()
        self.m.verb(None, "reset-counters", {".id": self.rid(v)})
        v.refresh_from_db()
        self.assertEqual(v.status, "exhausted")
        ev = VoucherEvent.objects.get(code=v.code, kind="request", pending=True)
        guard.resolve(ev, True, "alice")
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds), ("unused", 0))

    def test_reset_counters_can_be_refused_outright(self):
        hs = HotspotSettings.get()
        hs.guard_taptap_reset = "refuse"
        hs.save()
        v = self.ended()
        self.m.verb(None, "reset-counters", {".id": self.rid(v)})
        self.assertFalse(VoucherEvent.objects.filter(code=v.code, kind="request").exists())
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "exhausted")

    def test_higher_limit_is_added_time_same_limit_is_not(self):
        v = self.ended()
        Voucher.objects.filter(pk=v.pk).update(limit_uptime=3600)
        self.m.set(None, self.rid(v), {"limit-uptime": "1h"})          # a re-sync of the same limit
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "exhausted")
        self.m.set(None, self.rid(v), {"limit-uptime": "2h"})          # TapTap's admin gives an hour more
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds), ("active", 3600))
        self.assertIn("time_added", kinds(v))


class RouterBase(Base):
    def setUp(self):
        super().setUp()
        self.mt = MikroTik.objects.create(name="EdgeShop", host="192.0.2.10", password="pw", mode="hotspot",
                                          status="online", box_address="192.0.2.5", setup={"radius": "192.0.2.5"})
        self.db = {"/ip/hotspot/user": [{"id": "*1", "name": "admin-guest", "profile": "default", "comment": ""}],
                   "/ip/hotspot/user/profile": [{"id": "*p0", "name": "default"}], "/ip/hotspot/active": []}
        fake = lambda mt, timeout=8: _ctx(Conn(self.db))  # noqa: E731
        for mod in (vc, vguard):
            p = mock.patch.object(mod, "api", fake)
            p.start()
            self.addCleanup(p.stop)

    def mode(self, **o):
        self.mt.vouchers = {**vc.DEFAULTS, **o}
        self.mt.save()

    def copy(self, v, uptime="0s", limit=None, marked=True, name=None):
        row = {"id": f"*u{len(self.db['/ip/hotspot/user'])}", "name": name or v.code, "profile": "default",
               "uptime": uptime, "bytes-in": "0", "bytes-out": "0", "limit-uptime": limit or "3600s",
               "comment": f"EHS:{v.pk.hex} 1 Hour" if marked else ""}
        self.db["/ip/hotspot/user"].append(row)
        return row

    def names(self):
        return {r["name"] for r in self.db["/ip/hotspot/user"]}


class NewRouterTests(RouterBase):
    def test_new_router_restored_from_a_backup_cant_bring_ended_codes_back(self):
        """The case from the field: codes ended, a new router arrived with an old configuration on it."""
        self.mode(validate="router")
        old = self.ended()
        valid = self.code()
        self.copy(old, uptime="0s")                    # fresh counters, an old limit: it would work for an hour
        self.copy(valid, uptime="0s")
        self.db["/ip/hotspot/active"] = [{"id": "*a1", "user": old.code, "mac-address": "AA:BB:CC:00:00:01"}]
        rep = vguard.sweep(self.mt)
        self.assertTrue(rep["first"])
        self.assertNotIn(old.code, self.names())
        self.assertIn(valid.code, self.names())
        self.assertEqual(self.db["/ip/hotspot/active"], [])
        self.assertEqual(rep["first_look"]["ended_removed"], 1)
        self.assertIn("removed_copy", kinds(old))
        self.assertEqual(Voucher.objects.get(pk=old.pk).status, "exhausted")
        self.mt.refresh_from_db()
        self.assertFalse(vguard.sweep(self.mt)["first"])                 # the first look happens once

    def test_use_the_box_never_heard_about_is_charged(self):
        """Router mode, no accounting: the router's own limit shows the code was used up there."""
        self.mode(validate="router")
        v = self.code()
        self.copy(v, uptime="1h", limit="3600s")      # synced as unused (limit 1 h) and used for an hour
        vguard.sweep(self.mt)
        v.refresh_from_db()
        self.assertEqual(v.status, "exhausted")
        self.assertEqual(v.used_seconds, 3600)
        self.assertIn("usage_found", kinds(v))
        self.assertNotIn(v.code, self.names())

    def test_box_mode_takes_valid_copies_off_but_keeps_them_usable(self):
        v = self.code()
        self.copy(v)
        vguard.sweep(self.mt)
        self.assertNotIn(v.code, self.names())
        self.assertTrue(Voucher.objects.get(pk=v.pk).is_usable())

    def test_unmarked_copy_is_adopted_with_what_is_left(self):
        self.mode(validate="router")
        v = self.code()
        v.start()
        v.used_seconds = 1200
        v.save()
        self.copy(v, uptime="0s", limit="1h", marked=False)
        rep = vguard.sweep(self.mt)
        row = next(r for r in self.db["/ip/hotspot/user"] if r["name"] == v.code)
        self.assertEqual(rep["adopted"], 1)
        self.assertTrue(row["comment"].startswith(f"EHS:{v.pk.hex}"))
        self.assertEqual(vc.secs(row["limit-uptime"]), 2400)

    def test_deleted_code_found_on_a_router_is_removed(self):
        v = self.ended()
        code = v.code
        row = self.copy(v, marked=False)
        v.delete()
        row["comment"] = ""
        vguard.sweep(self.mt)
        self.assertNotIn(code, self.names())

    def test_the_operators_own_users_are_left_alone(self):
        vguard.sweep(self.mt)
        self.assertIn("admin-guest", self.names())

    def test_users_taptap_keeps_are_never_taken_off_or_adopted(self):
        """TapTap K, 18 Dec 2026: members the box once took over (as ended codes) were taken off every 5 minutes
        as TapTap Link put them back — everyone logged out ("admin reset"). TapTap's users are TapTap's."""
        self.mode(validate="router")
        self.db["/system/scheduler"] = [{"id": "*s1", "name": "taptap-link", "interval": "20s", "disabled": "false"}]
        member = self.ended()
        valid = self.code()
        self.copy(member, marked=False)                               # TapTap's user with a name the box knows
        self.copy(valid, marked=False)
        mine = self.ended()
        self.copy(mine)                                               # the box's own marked copy: still looked after
        self.db["/ip/hotspot/active"] = [{"id": "*a1", "user": member.code, "mac-address": "AA:BB:CC:00:00:02"}]
        rep = vguard.sweep(self.mt)
        self.assertEqual(rep["other_manager"], "TapTap Link")
        self.assertIn(member.code, self.names())
        self.assertEqual(len(self.db["/ip/hotspot/active"]), 1)       # nobody logged out
        row = next(r for r in self.db["/ip/hotspot/user"] if r["name"] == valid.code)
        self.assertEqual(row["comment"], "")                          # not adopted either
        self.assertNotIn(mine.code, self.names())


class LedgerTests(RouterBase):
    def setUp(self):
        super().setUp()
        self.mode(validate="router")
        self.v = self.code()
        self.v.start()
        self.v.save()
        self.row = self.copy(self.v, uptime="0s", limit="3600s")
        vguard.sweep(self.mt)                                             # first look: the baseline

    def test_short_login_the_box_missed_is_charged_once(self):
        self.row["uptime"] = "10m"
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 600)
        vguard.sweep(self.mt)                                             # nothing new: nothing more
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 600)

    def test_use_the_box_recorded_is_not_counted_twice(self):
        Session.objects.create(voucher=self.v, nas=self.mt, seconds=600, status="closed", ip="10.5.50.2")
        Voucher.objects.filter(pk=self.v.pk).update(used_seconds=600)
        self.row["uptime"] = "10m"
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 600)

    def test_a_copy_that_starts_from_zero_again_adds_never_subtracts(self):
        self.row["uptime"] = "10m"
        vguard.sweep(self.mt)
        self.row["uptime"] = "5m"                                         # re-created (a new router, a reset)
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 900)

    def test_while_online_it_waits_for_the_box_records(self):
        self.row["uptime"] = "10m"
        self.db["/ip/hotspot/active"] = [{"id": "*a", "user": self.v.code}]
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 0)
        self.db["/ip/hotspot/active"] = []                                # logged off, the box never heard
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 600)


    def test_note_from_a_box_outage_is_read_and_cleared(self):
        self.db["/ip/hotspot/user"].remove(self.row)                      # Netwatch's up-script removed it
        self.db["/system/script"] = [{"id": "*s", "name": "ehs-usage",
                                      "source": f"EHS:{self.v.pk.hex};25m;1048576;2097152\n"}]
        rep = vguard.sweep(self.mt)
        self.assertEqual(rep["noted"], 1)
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 1500)
        self.assertEqual(self.db["/system/script"][0]["source"], "")

    def test_sync_keeps_the_last_count_of_a_copy_it_removes(self):
        self.row["uptime"] = "59m"
        Voucher.objects.filter(pk=self.v.pk).update(status="disabled")
        vc.sync(self.mt)
        self.assertNotIn(self.v.code, self.names())
        self.assertEqual(Voucher.objects.get(pk=self.v.pk).used_seconds, 3540)

    def test_given_again_as_new_the_old_copy_goes_and_doesnt_count(self):
        self.row["uptime"] = "50m"
        vguard.sweep(self.mt)
        guard.renew(Voucher.objects.get(pk=self.v.pk), "alice")
        vguard.sweep(self.mt)
        self.assertNotIn(self.v.code, self.names())
        v = Voucher.objects.get(pk=self.v.pk)
        self.assertEqual((v.status, v.used_seconds), ("unused", 0))
        c = VoucherCounter.objects.get(voucher=v, router=self.mt)
        self.assertFalse(c.stale)
        self.assertEqual((c.counted_uptime, c.raised_uptime), (0, 0))
        self.copy(v, uptime="5m")                                         # the fresh copy, used 5 minutes
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=v.pk).used_seconds, 300)


class CatchUpTests(RouterBase):
    def test_a_first_look_catch_up_does_not_hide_later_misses(self):
        self.mode(validate="router")
        v = self.code()
        v.start()
        v.save()
        row = self.copy(v, uptime="20m", limit="3600s")   # synced at 60 min left, 20 min used there unheard
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=v.pk).used_seconds, 1200)
        row["uptime"] = "30m"                             # 10 more minutes, again unheard
        vguard.sweep(self.mt)
        self.assertEqual(Voucher.objects.get(pk=v.pk).used_seconds, 1800)
        c = VoucherCounter.objects.get(voucher=v, router=self.mt)
        self.assertEqual((c.counted_uptime, c.raised_uptime), (1800, 1800))

    def test_admin_added_time_is_not_mistaken_for_use(self):
        self.mode(validate="router")
        v = self.ended()
        guard.add_time(v, 1800, "alice")
        vc.sync(self.mt)                                  # the copy goes out with the new limit
        row = next(r for r in self.db["/ip/hotspot/user"] if r["name"] == v.code)
        row["uptime"] = "0s"
        vguard.sweep(self.mt)
        v.refresh_from_db()
        self.assertEqual((v.status, v.used_seconds), ("active", 3600))


class EvictTests(RouterBase):
    def test_an_ended_code_leaves_every_router_and_its_users_are_logged_off(self):
        self.mode(validate="router")
        v = self.code()
        self.copy(v, uptime="30m")
        self.db["/ip/hotspot/active"] = [{"id": "*a", "user": v.code}]
        Voucher.objects.filter(pk=v.pk).update(status="exhausted")
        out = vguard.evict([v.code])
        self.assertEqual(out["EdgeShop"], {"removed": 1, "kicked": 1})
        self.assertNotIn(v.code, self.names())

    def test_a_valid_code_stays_on_a_router_that_keeps_copies(self):
        self.mode(validate="router")
        v = self.code()
        self.copy(v)
        vguard.evict([v.code])
        self.assertIn(v.code, self.names())

    def test_candidates_skip_codes_taptap_removed(self):
        self.mode(validate="router")
        v = self.code(removed_at=timezone.now())
        self.assertNotIn(v, vc.candidates(self.mt))


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(self.u)

    def test_voucher_page_actions(self):
        v = self.ended()
        r = self.client.get(f"/hotspot/vouchers/{v.pk}/")
        self.assertContains(r, "It stays ended")
        self.client.post(f"/hotspot/vouchers/{v.pk}/", {"action": "add_time", "minutes": "30"})
        v.refresh_from_db()
        self.assertEqual((v.status, v.extra_seconds), ("active", 1800))
        self.client.post(f"/hotspot/vouchers/{v.pk}/", {"action": "end_now"})
        self.assertTrue(Voucher.objects.get(pk=v.pk).is_ended)
        r = self.client.post(f"/hotspot/vouchers/{v.pk}/", {"action": "renew", "confirm": "nope"}, follow=True)
        self.assertContains(r, "Type the code")
        self.client.post(f"/hotspot/vouchers/{v.pk}/", {"action": "renew", "confirm": v.code})
        self.assertEqual(Voucher.objects.get(pk=v.pk).status, "unused")
        # the old "enable" on a disabled ended code no longer revives it
        w = self.ended()
        Voucher.objects.filter(pk=w.pk).update(status="disabled")
        self.client.post(f"/hotspot/vouchers/{w.pk}/", {"action": "enable"})
        self.assertEqual(Voucher.objects.get(pk=w.pk).status, "exhausted")

    def test_guard_page(self):
        v = self.ended()
        code = v.code
        v.delete()
        r = self.client.get("/hotspot/guard/")
        self.assertContains(r, "An ended voucher stays ended")
        r = self.client.get(f"/hotspot/guard/?q={code}")
        self.assertContains(r, "can't be made or added again")
        w = self.ended()
        guard.request(w, "reset", "TapTap", "reset its counters")
        ev = VoucherEvent.objects.get(code=w.code, pending=True)
        self.client.post("/hotspot/guard/", {"action": "refuse", "event": ev.pk})
        self.assertFalse(VoucherEvent.objects.get(pk=ev.pk).pending)
        self.assertEqual(Voucher.objects.get(pk=w.pk).status, "exhausted")
        self.client.post("/hotspot/guard/", {"action": "setting", "guard_taptap_reset": "refuse"})
        self.assertEqual(HotspotSettings.get().guard_taptap_reset, "refuse")
