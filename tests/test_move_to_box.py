"""Sessions the router let in by itself on a switched-off copy go back to the box (TapTap K, 23 Dec 2026: "router"
under "Checked by" for hours after TapTap K's copies had been on for a minute)."""
from apps.hotspot.models import Session
from apps.hotspot.services.vouchers import create_batch
from apps.mikrotik.models import RadiusEvent
from apps.mikrotik.services import vouchers as vc

from .test_mikrotik_vouchers import Base

MAC = "AA:BB:CC:00:00:09"


class MovedToTheBox(Base):
    def setUp(self):
        super().setUp()
        self.mt.mode = "hotspot"
        self.mt.setup = {**self.mt.setup, "keeper": {"on": True, "radius": True}}
        self.mt.save()
        self.v = create_batch(plan=self.day, quantity=1).vouchers.get()

    def session(self, user=None, radius="false", mac=MAC, rid="*c1"):
        self.db.setdefault("/ip/hotspot/active", []).append(
            {"id": rid, "user": user or self.v.code, "mac-address": mac, "address": "172.16.2.3", "uptime": "5h15m",
             "bytes-in": "1000", "bytes-out": "2000", "radius": radius})

    def copy(self, comment=None, disabled="true", name=None):
        self.db["/ip/hotspot/user"].append({"id": "*u9", "name": name or self.v.code, "password": "pw9",
                                           "profile": "taptap-1-device", "disabled": disabled,
                                           "comment": comment or "TapTap voucher (twin)"})

    def logins(self):
        return [a for (path, cmd, a) in self.db.get("calls", []) if path == "/ip/hotspot/active" and cmd == "login"]

    def test_a_session_on_a_switched_off_twin_copy_is_logged_in_again_through_the_box(self):
        self.copy()
        self.session()
        self.assertEqual(vc.read_active(self.mt)["moved"], 1)
        self.assertEqual(self.db["/ip/hotspot/active"], [])
        self.assertEqual(self.logins(), [{"user": self.v.code, "password": "pw9", "mac-address": MAC, "ip": "172.16.2.3"}])
        e = RadiusEvent.objects.get(kind="dm")
        self.assertIn("moved to the box", e.detail)
        self.assertTrue(Session.objects.filter(nas=self.mt, voucher=self.v).exists())     # its time was still recorded
        self.session()                                                                    # the same phone again soon
        self.assertEqual(vc.read_active(self.mt)["moved"], 0)

    def test_the_boxs_own_backup_copies_too(self):
        self.copy(comment=f"EHS:{self.v.pk}")
        self.session()
        self.assertEqual(vc.read_active(self.mt)["moved"], 1)

    def test_left_alone(self):
        cases = {
            "the copy is on (the router carries the customers)": dict(copy={"disabled": "false"}),
            "a user made on the router": dict(copy={"comment": "Mikhmon"}),
            "no user on the router": dict(copy=None),
            "the router asked the box": dict(copy={}, radius="true"),
            "a code the box doesn't know": dict(copy={"name": "ZZZZ9"}, user="ZZZZ9"),
        }
        for why, c in cases.items():
            with self.subTest(why):
                self.db["/ip/hotspot/user"] = [u for u in self.db["/ip/hotspot/user"] if u["id"] != "*u9"]
                self.db["/ip/hotspot/active"], self.db["calls"] = [], []
                if c["copy"] is not None:
                    self.copy(**c["copy"])
                self.session(user=c.get("user"), radius=c.get("radius", "false"))
                self.assertEqual(vc.read_active(self.mt).get("moved", 0), 0)
                self.assertEqual(len(self.db["/ip/hotspot/active"]), 1)
                self.assertEqual(self.logins(), [])

    def test_used_up_codes_are_not_logged_in_again(self):
        self.v.status = "expired"
        self.v.save()
        self.copy()
        self.session()
        self.assertEqual(vc.read_active(self.mt)["moved"], 0)
        self.assertEqual(self.logins(), [])

    def test_only_where_the_router_asks_the_box_and_the_keeper_logs_people_in(self):
        for setup in ({"keeper": {"on": False, "radius": True}}, {"keeper": {"on": True, "radius": False}}, {}):
            with self.subTest(setup):
                self.mt.setup = {"radius": "192.168.1.5", **setup}
                self.mt.save()
                self.db["/ip/hotspot/user"] = [u for u in self.db["/ip/hotspot/user"] if u["id"] != "*u9"]
                self.db["/ip/hotspot/active"] = []
                self.copy()
                self.session()
                self.assertEqual(vc.read_active(self.mt)["moved"], 0)
