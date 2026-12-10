"""Box vouchers on the MikroTik portal: RADIUS from any router address, empty-password codes, the checker."""
import socket
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik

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
        data, _ = access_request("48213977", chap="", sign=False)
        self.assertIsNone(radius.handle(data, "100.64.3.9"))                 # unknown and unsigned: dropped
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
                   "reply:/radius:monitor": [{"requests": "42", "accepts": "40", "rejects": "2", "timeouts": "0"}],
                   "/ip/hotspot": [{"id": "*h", "name": "hotspot1", "profile": "hsprof1"}]}
        for m in (doctor, vc):
            p = mock.patch.object(m, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
            p.start()
            self.addCleanup(p.stop)
        for target, value in (("apps.mikrotik.services.doctor.box_ips", lambda: {"127.0.0.1", "127.0.0.5"}),
                              ("apps.mikrotik.services.routeros.box_address", lambda mt: "127.0.0.5")):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.service = {"ok": True, "ms": 3.0, "build": "x", "stale": False, "routers": 1}
        p = mock.patch("apps.mikrotik.services.radius.selftest", lambda *a, **k: self.service)
        p.start()
        self.addCleanup(p.stop)

    def states(self, code="48213977"):
        return {s["title"]: (s["state"], s["fix"]) for s in doctor.check(self.mt, code)}

    def test_healthy_path_and_the_dry_run_changes_nothing(self):
        st = self.states()
        self.assertEqual(st["48213977 is on the box"][0], "ok")
        self.assertEqual(st["The box would let it in"][0], "ok")
        self.assertEqual(st["RADIUS as the router counts it"][0], "ok")
        self.assertEqual(st["The router sends RADIUS to 127.0.0.5"][0], "ok")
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
        self.db["reply:/radius:monitor"] = [{"requests": "17", "accepts": "0", "rejects": "0", "timeouts": "17"}]
        self.assertEqual(self.states()["The router asks, but no answer comes back"], ("fail", "connect"))
        self.db["reply:/radius:monitor"] = [{"requests": "5", "bad-replies": "5", "timeouts": "0"}]
        self.assertEqual(self.states()["The router rejects the box's answers (bad replies)"], ("fail", "connect"))
        self.db["reply:/radius:monitor"] = [{"requests": "0"}]
        self.assertEqual(self.states()["The router has not asked the box anything yet (its counters are all 0)"][0], "warn")
        self.db["/radius"][0]["address"] = "192.168.1.77"                       # the box's old DHCP address
        self.assertEqual(self.states()["The router sends RADIUS to 192.168.1.77 — the box doesn't have that address"],
                         ("fail", "connect"))
        self.db["/radius"][0]["address"] = "127.0.0.5"
        from apps.security.models import BlockedHost
        BlockedHost.objects.create(ip="127.0.0.1", kind="ip", reason="test", active=True)
        self.assertEqual(self.states()["The box's Shield is blocking the router (127.0.0.1)"][0], "fail")
        BlockedHost.objects.all().delete()
        RadiusEvent.objects.create(router=None, kind="drop", ip="100.64.3.9", ok=False)
        self.assertEqual(self.states()["RADIUS arrived from addresses the box doesn't know"][1], "connect")
        self.db["/radius"] = []
        self.assertEqual(self.states()["The router isn't set to ask the box"], ("fail", "connect"))
        self.db["/ip/hotspot/profile"][0]["use-radius"] = "false"
        self.db["/radius"] = [{"id": "*r", "service": "hotspot", "address": "127.0.0.5", "src-address": "127.0.0.1",
                               "comment": "EasyHotSpot — do not edit"}]
        self.assertEqual(self.states()["Hotspot not asking RADIUS: hotspot1 → hsprof1"], ("fail", "connect"))

    def test_refusal_and_unknown_code_and_old_login_page(self):
        self.v.status = "disabled"
        self.v.save()
        self.assertEqual(self.states()["The box would refuse it"][0], "fail")
        self.assertEqual(self.states("NOPE")["No such code on the box"][0], "fail")
        self.mt.login_page = True
        self.mt.save()
        self.assertEqual(self.states()["The router shows an older EasyHotSpot login page"], ("warn", "login_page"))

    def test_radius_service_down_or_running_old_code(self):
        self.service = {"ok": False, "error": "no answer"}
        self.assertEqual(self.states()["The box's RADIUS service isn't answering"], ("fail", "apply_radius"))
        self.service = {"ok": True, "ms": 2, "build": "old", "stale": True, "routers": 1}
        self.assertEqual(self.states()["The RADIUS service is still running code from before your last update"],
                         ("warn", "restart_radius"))

    def test_page(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        r = self.client.post(f"/mikrotik/{self.mt.pk}/vouchers/", {"action": "doctor", "code": "48213977"}, follow=True)
        self.assertContains(r, "The box would let it in")
        self.assertContains(r, "Test this code")


class ServiceTests(TransactionTestCase):
    """The real service over UDP: replies an independent client accepts, and the box's self-check."""
    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        MikroTik.objects.create(name="Shop", host="127.0.0.1", radius_secret="s3cret-for-tests")

    def test_self_check_answers_only_the_box_and_spots_old_code(self):
        servers = radius.serve("127.0.0.1", 0, 0)
        try:
            port = servers[0].server_address[1]
            st = radius.selftest(port=port)
            self.assertEqual((st["ok"], st["stale"], st["routers"]), (True, False, 1))
            with mock.patch.object(radius, "build_id", return_value="changed"):
                self.assertTrue(radius.selftest(port=port)["stale"])
            forged, _ = rc.request(rc.STATUS_SERVER, b"a guessed secret")          # nobody else gets an answer
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.5)
                s.sendto(forged, ("127.0.0.1", port))
                with self.assertRaises(socket.timeout):
                    s.recvfrom(4096)
        finally:
            for s in servers:
                s.shutdown()
                s.server_close()
        self.assertEqual(radius.selftest(port=port, timeout=0.5), {"ok": False, "error": "no answer"})

    def test_replies_are_signed_the_way_routeros_7_15_expects(self):
        data, p = access_request("x", password="y")
        MikroTik.objects.update(radius_secret="s3cret-for-tests")
        out = radius.handle(data, "127.0.0.1")
        self.assertEqual((out[20], out[21]), (rc.MESSAGE_AUTH, 18))                 # Message-Authenticator first
        self.assertTrue(rc.verify_message_authenticator(rc.decode(out), b"s3cret-for-tests", p.authenticator))
        acct = radius.handle(__import__("tests.test_mikrotik", fromlist=["acct"]).acct(rc.START, "a1", "x"), "127.0.0.1")
        self.assertEqual(len(acct), 20)                                              # no Message-Authenticator here
        self.assertIsNone(rc.verify_message_authenticator(rc.decode(acct), b"s3cret-for-tests"))


class ApplyTests(TransactionTestCase):
    def test_apply_installs_the_radius_service_when_missing(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        MikroTik.objects.create(name="Shop", host="192.168.1.20")
        from apps.core.services.config_builder import build_bundle
        cmds = " ".join(build_bundle()["cmds"])
        self.assertIn("install -m 0644", cmds)
        self.assertIn("/etc/systemd/system/ehs-radius.service", cmds)
        self.assertIn("systemctl enable --now ehs-radius", cmds)
        from agent.core import ALLOWED_SERVICES
        self.assertIn("ehs-radius", ALLOWED_SERVICES)
