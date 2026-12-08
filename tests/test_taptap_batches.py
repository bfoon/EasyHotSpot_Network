"""Vouchers the box makes itself reach TapTap: the heartbeat's `uv`, and the batch/price fields on its users."""
import threading

import routeros_api
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase

from apps.hotspot.models import Plan, Voucher
from apps.hotspot.services.vouchers import create_batch, single_voucher
from apps.taptap import link as tt
from apps.taptap import outbox
from apps.taptap.models import RosApiUser
from apps.taptap.ros.menus import HotspotUserProfiles, HotspotUsers
from apps.taptap.ros.server import serve
from tests.test_taptap import free_port


class Base:
    def setUp(self):
        cache.delete(outbox.VERSION_KEY)
        self.plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7)


class VersionTests(Base, TestCase):
    def test_a_batch_made_on_the_box_moves_the_version(self):
        self.assertEqual(outbox.version(), 0)
        create_batch(plan=self.plan, quantity=3, name="Test shop")
        first = outbox.version()
        self.assertGreater(first, 0)
        single_voucher(self.plan)                                 # the shop counter
        self.assertGreater(outbox.version(), first)
        self.assertEqual(tt.heartbeat_payload()["uv"], str(outbox.version()))

    def test_usage_counters_do_not(self):
        v = create_batch(plan=self.plan, quantity=1).vouchers.get()
        before = outbox.version()
        v.used_seconds, v.used_bytes = 120, 5_000_000
        v.save(update_fields=["used_seconds", "used_bytes", "updated"])    # what accounting does every 20 s
        v.status = "active"
        v.save()                                                  # first login: nothing TapTap lists changed
        self.assertEqual(outbox.version(), before)

    def test_switching_off_deleting_and_repricing_do(self):
        v = create_batch(plan=self.plan, quantity=2).vouchers.first()
        for change in (lambda: setattr(v, "status", "disabled"), lambda: setattr(v, "price", 25),
                       lambda: setattr(v, "limit_uptime", 7200)):          # time added on the box
            before = outbox.version()
            change()
            v.save()
            self.assertGreater(outbox.version(), before)
        before = outbox.version()
        v.delete()
        self.assertGreater(outbox.version(), before)

    def test_what_taptap_does_itself_is_not_reported_back(self):
        with outbox.from_taptap():
            create_batch(plan=self.plan, quantity=2)
            Voucher.objects.create(code="TT123456", plan=self.plan, price=0, source="taptap")
        self.assertEqual(outbox.version(), 0)
        it, err = tt.run_link_script('/ip hotspot user add name="LINK0001" password="LINK0001" profile="1 Hour"',
                                     fetch=None)
        self.assertEqual(err, "")
        self.assertTrue(Voucher.objects.filter(code="LINK0001").exists())
        self.assertEqual(outbox.version(), 0)                      # TapTap sent it: no echo
        tt.run_console('/ip hotspot user add name="DESK0001" profile="1 Hour"')
        self.assertGreater(outbox.version(), 0)                    # an admin on the box's terminal: TapTap must hear


class RowTests(Base, TestCase):
    def test_box_vouchers_carry_their_batch_and_price(self):
        b = create_batch(plan=self.plan, quantity=2, name="Test shop")
        Voucher.objects.create(code="TT000001", plan=self.plan, price=0, source="taptap")
        rows = {r["name"]: r for r in HotspotUsers().rows(None)}
        v = b.vouchers.first()
        self.assertEqual(rows[v.code]["ehs-batch"], b.pk.hex)
        self.assertEqual((rows[v.code]["ehs-batch-name"], rows[v.code]["ehs-batch-size"], rows[v.code]["ehs-price"]),
                         ("Test shop", "2", "10.00"))
        self.assertNotIn("ehs-price", rows["TT000001"])            # TapTap's own voucher: TapTap knows it already
        self.assertEqual(rows[v.code]["limit-uptime"], "1h")

    def test_profiles_tell_any_taptap_their_price_and_length(self):
        Plan.objects.create(name="Day", price=25, plan_type="validity", minutes=1440, validity_days=1)
        Plan.objects.create(name="tt-plan", price=0, plan_type="uptime", minutes=0, validity_days=0, source="taptap")
        rows = {r["name"]: r for r in HotspotUserProfiles().rows(None)}
        self.assertIn("price 10.00", rows["1 Hour"]["comment"])
        self.assertIn("validity: 1d", rows["Day"]["comment"])
        self.assertNotIn("comment", rows["tt-plan"])


class OverTheApiTests(Base, TransactionTestCase):
    """The same rows through the RouterOS API, read with routeros_api — the library TapTap uses."""

    def setUp(self):
        super().setUp()
        u = RosApiUser(name="taptap-tunnel", group="full", comment="TapTap tunnel API")
        u.set_password("s3cret-pass")
        u.save()
        self.port = free_port()
        self.srv = serve("127.0.0.1", self.port)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_taptap_reads_batches_and_its_own_writes_stay_quiet(self):
        b = create_batch(plan=self.plan, quantity=3, name="Market stall")
        cache.delete(outbox.VERSION_KEY)
        pool = routeros_api.RouterOsApiPool("127.0.0.1", username="taptap-tunnel", password="s3cret-pass", port=self.port,
                                            plaintext_login=True)
        api = pool.get_api()
        rows = api.get_resource("/ip/hotspot/user").get()
        mine = [r for r in rows if r.get("ehs-batch") == b.pk.hex]
        self.assertEqual(len(mine), 3)
        self.assertEqual({r["ehs-batch-name"] for r in mine}, {"Market stall"})
        api.get_resource("/ip/hotspot/user").add(name="TTAPI001", password="TTAPI001", profile="1 Hour")
        api.get_resource("/ip/hotspot/user").set(id=mine[0]["id"], disabled="yes")
        pool.disconnect()
        self.assertTrue(Voucher.objects.filter(code="TTAPI001").exists())
        self.assertEqual(Voucher.objects.get(code=mine[0]["name"]).status, "disabled")
        self.assertEqual(outbox.version(), 0)                      # all of it was TapTap's doing
