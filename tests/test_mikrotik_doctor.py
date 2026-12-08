"""Box vouchers on the MikroTik portal: RADIUS from any router address, empty-password codes, the checker."""
from unittest import mock

from django.contrib.auth import get_user_model

from apps.hotspot.models import Voucher
from apps.mikrotik.models import RadiusEvent
from apps.mikrotik.services import brain, doctor, radius, routeros
from apps.mikrotik.services import radius_codec as rc
from apps.mikrotik.services import vouchers as vc

from .test_mikrotik import Base, FakeConn, _ctx, access_request
from .test_mikrotik_vouchers import Conn as _Conn
from .test_mikrotik_vouchers import Res as _Res


class Res(_Res):
    def call(self, cmd, args=None):
        self.db.setdefault("calls", []).append((self.path, cmd, args))
        return self.db.get(f"reply:{self.path}:{cmd}", [])


class Conn(_Conn):
    def get_resource(self, path):
        return Res(self.db, path)


class RadiusPathTests(Base):
    def test_radius_from_another_address_of_the_router_is_answered(self):
        data, _ = access_request("48213977", chap="")
        self.assertIsNone(radius.handle(data, "100.64.3.9"))                 # unknown: dropped, as before
        self.mt.setup = {"addresses": ["127.0.0.1", "100.64.3.9", "10.5.50.1"]}
        self.mt.save()
        out = rc.decode(radius.handle(access_request("48213977", chap="")[0], "100.64.3.9"))
        self.assertEqual(out.code, rc.ACCESS_ACCEPT)                         # the PPPoE-side address is the router too
        from apps.core.services.config_builder import build_cfg
        self.assertIn("100.64.3.9", build_cfg()["mikrotik"]["nas"])          # …and the firewall lets it in

    def test_code_with_empty_password_as_the_new_login_page_sends_it(self):
        out = self.answer(access_request("48213977", chap="")[0])
        self.assertEqual(out.code, rc.ACCESS_ACCEPT)
        out = self.answer(access_request("4821 3977".replace(" ", ""), password="")[0])
        self.assertEqual(out.code, rc.ACCESS_ACCEPT)

    def test_connect_pins_the_sending_address_and_learns_the_others(self):
        db = {"/ip/address": [{"address": "127.0.0.1/24"}, {"address": "100.64.3.9/32"}],
              "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1"}]}
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))):
            self.mt.box_address = "127.0.0.5"
            self.mt.save()
            routeros.connect(self.mt)
        self.assertEqual(db["/radius"][0]["src-address"], "127.0.0.1")
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.setup["addresses"], ["100.64.3.9", "127.0.0.1"])

    def test_mac_login_finds_the_bound_voucher(self):
        self.v.status, self.v.bound_macs = "active", ["aa:bb:cc:dd:ee:07"]
        self.v.first_used_at = self.v.created
        self.v.save()
        self.assertEqual(brain.voucher_for_mac("aa:bb:cc:dd:ee:07"), self.v)
        self.assertIsNone(brain.voucher_for_mac("aa:bb:cc:dd:ee:08"))


class DoctorTests(Base):
    def setUp(self):
        super().setUp()
        self.mt.box_address = "127.0.0.5"
        self.mt.setup = {"radius": "127.0.0.5", "addresses": ["127.0.0.1"]}
        self.mt.save()
        self.db = {"/ip/hotspot/user": [], "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "use-radius": "true"}],
                   "/radius": [{"id": "*r", "service": "hotspot", "address": "127.0.0.5", "src-address": "127.0.0.1",
                                "comment": "EasyHotSpot — do not edit"}],
                   "reply:/radius:monitor": [{"accepts": "40", "rejects": "2", "timeouts": "0"}]}
        for m in (doctor, vc):
            p = mock.patch.object(m, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
            p.start()
            self.addCleanup(p.stop)

    def states(self, code="48213977"):
        return {s["title"]: (s["state"], s["fix"]) for s in doctor.check(self.mt, code)}

    def test_healthy_path_and_the_dry_run_changes_nothing(self):
        st = self.states()
        self.assertEqual(st["48213977 is on the box"][0], "ok")
        self.assertEqual(st["The box would let it in"][0], "ok")
        self.assertEqual(st["RADIUS answers as the router counts them"][0], "ok")
        self.assertFalse([t for t, (s, _) in st.items() if s == "fail" and "never heard" not in t])
        self.v.refresh_from_db()
        self.assertEqual((self.v.status, self.v.first_used_at), ("unused", None))   # clock not started

    def test_a_copy_on_the_router_blocks_the_box(self):
        self.db["/ip/hotspot/user"].append({"id": "*u", "name": "48213977", "comment": f"{vc.MARK}{self.v.pk.hex}",
                                            "disabled": "true"})
        self.assertEqual(self.states()["A copy of this code sits on the router"], ("fail", "sync"))
        self.db["/ip/hotspot/user"][0]["comment"] = ""
        self.assertEqual(self.states()["The router has its own user with this name"][0], "fail")

    def test_router_not_asking_the_box_or_getting_no_answer(self):
        self.db["reply:/radius:monitor"] = [{"accepts": "0", "rejects": "0", "timeouts": "17"}]
        self.assertEqual(self.states()["The router gets no answer from the box (17 timeouts)"], ("fail", "connect"))
        RadiusEvent.objects.create(router=None, kind="drop", ip="100.64.3.9", ok=False)
        self.assertEqual(self.states()["RADIUS arrived from addresses the box doesn't know"][1], "connect")
        self.db["/radius"] = []
        self.assertEqual(self.states()["The router isn't set to ask the box"], ("fail", "connect"))
        self.db["/ip/hotspot/profile"][0]["use-radius"] = "false"
        self.db["/radius"] = [{"id": "*r", "service": "hotspot", "address": "127.0.0.5", "src-address": "127.0.0.1",
                               "comment": "EasyHotSpot — do not edit"}]
        self.assertEqual(self.states()["Hotspot profile not using RADIUS: hsprof1"], ("fail", "connect"))

    def test_refusal_and_unknown_code_and_old_login_page(self):
        self.v.status = "disabled"
        self.v.save()
        self.assertEqual(self.states()["The box would refuse it"][0], "fail")
        self.assertEqual(self.states("NOPE")["No such code on the box"][0], "fail")
        self.mt.login_page = True
        self.mt.save()
        self.assertEqual(self.states()["The router shows an older EasyHotSpot login page"], ("warn", "login_page"))

    def test_page(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "doctor", "code": "48213977"}, follow=True)
        self.assertContains(r, "The box would let it in")
        self.assertContains(r, "Test this code")
