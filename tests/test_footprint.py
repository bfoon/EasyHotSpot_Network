"""What the box put on a router: found, explained, switched off / tried without / removed (TapTap K, 18 Dec 2026)."""
import io
import time
from contextlib import redirect_stdout
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command

from apps.mikrotik.services import footprint as fp

from .test_mikrotik_shield import Base, Conn


def db():
    return {
        "/ip/firewall/raw": [
            {"id": "*r1", "chain": "prerouting", "src-address": "10.10.10.2", "action": "accept",
             "comment": "EHS Shield: this box is never dropped", "packets": "10", "bytes": "900"},
            {"id": "*r2", "chain": "prerouting", "src-address-list": "ehs-blocked", "action": "drop",
             "comment": "EHS Shield: drop blocked attackers", "packets": "500", "bytes": "30000"}],
        "/ip/firewall/filter": [{"id": "*f1", "chain": "forward", "action": "drop", "comment": "my own rule"}],
        "/ip/firewall/mangle": [
            {"id": "*m1", "chain": "prerouting", "hotspot": "!auth", "action": "accept",
             "comment": "EHS doctor: customers before login stay with the hotspot", "packets": "3"},
            {"id": "*m2", "chain": "prerouting", "action": "mark-connection", "comment": "EHS-LB customers half 1",
             "packets": "4000"}],
        "/ip/firewall/address-list": [
            {"id": "*a1", "list": "ehs-blocked", "address": "172.16.2.29"},
            {"id": "*a2", "list": "ehs-blocked", "address": "185.167.96.175"},
            {"id": "*a3", "list": "my-list", "address": "1.1.1.1"}],
        "/ip/dns/static": [{"id": "*d1", "name": "login.wifi", "address": "10.10.10.2", "comment": "EasyHotSpot box"}],
        "/radius": [{"id": "*x1", "address": "10.10.10.2", "secret": "s3cret",
                     "comment": "EasyHotSpot — do not edit, managed by the box"}],
        "/system/scheduler": [{"id": "*s1", "name": "taptap-link", "interval": "1m"},
                              {"id": "*s2", "name": "ehs-follow-box", "comment": "EasyHotSpot — finds the box when its address changes"}],
        "/user": [{"id": "*u1", "name": "easyhotspot", "group": "full"}, {"id": "*u2", "name": "bfoon", "group": "full"}],
        "/ip/hotspot/user": [{"id": f"*h{i}", "name": f"4821{i}", "comment": f"EHS:{i:032x} 1 day"} for i in range(3)],
        "/ip/hotspot/profile": [{"id": "*p1", "name": "hsprof1", "use-radius": "true"}],
    }


class FootprintTests(Base):
    def setUp(self):
        super().setUp()
        self.db.clear()
        self.db.update(db())
        self.mt.username = "easyhotspot"
        self.mt.save()

    def rep(self):
        return fp.scan(self.mt, conn=Conn(self.db))

    def test_everything_of_the_box_is_found_and_explained(self):
        rep = self.rep()
        t = {i["title"]: i for i in rep["items"]}
        self.assertIn("Drop everything from the shared blocklist", t)
        self.assertIn("TapTap K", t["Drop everything from the shared blocklist"]["risk"])
        self.assertTrue(t["The box is never dropped"]["keep"])
        self.assertIn("Customers before login stay with the hotspot", t)
        self.assertIn("Line sharing (from the guide's script)", t)
        self.assertIn("The login name points to the box", t)
        self.assertIn("The box answers logins (RADIUS)", t)
        self.assertIn("3 voucher copies", t)
        self.assertEqual(t["The shared blocklist (ehs-blocked)"]["count"], 2)
        self.assertIn("The box's login on the router (easyhotspot)", t)
        self.assertIn("Hotspot profile hsprof1 asks the box (use-radius)", t)
        taptap = [i for i in rep["items"] if i["who"] == "taptap"]
        self.assertEqual(len(taptap), 1)
        self.assertFalse(taptap[0]["can_remove"])
        self.assertNotIn("my own rule", str(rep["items"]))                   # the owner's things are not listed
        self.assertNotIn("bfoon", [i["comment"] for i in rep["items"]])
        cmd = t["Drop everything from the shared blocklist"]["cmd_disable"]
        self.assertEqual(cmd, '/ip firewall raw disable [find comment="EHS Shield: drop blocked attackers"]')

    def test_counters_say_what_dropped_since_last_look_and_rank_the_suspects(self):
        self.rep()
        self.db["/ip/firewall/raw"][1]["packets"] = "2800"
        rep = self.rep()
        drop = next(i for i in rep["items"] if i["title"].startswith("Drop everything"))
        self.assertEqual((drop["delta"], drop["hot"]), (2300, True))
        sus = fp.suspects(rep, "blocked")
        self.assertEqual(sus[0]["key"], drop["key"])                         # the busiest drop rule first
        self.assertIn("The shared blocklist (ehs-blocked)", [i["title"] for i in sus])

    def test_try_without_it_switches_off_and_back_on(self):
        key = "/ip/firewall/mangle:*m2"
        done = fp.act(self.mt, "try", [key], minutes=10, conn=Conn(self.db))
        self.assertIn("off for 10 minutes", done[0])
        self.assertEqual(self.db["/ip/firewall/mangle"][1]["disabled"], "yes")
        job = [c for c in self.db["calls"] if c[1] == "execute"][0]
        self.assertIn(":delay 10m", job[2]["script"])                       # the router puts it back itself
        self.assertIn('/ip firewall mangle enable [find comment="EHS-LB customers half 1"]', job[2]["script"])
        self.mt.refresh_from_db()
        self.assertEqual(fp.restore_due(self.mt, conn=Conn(self.db)), 0)     # not yet
        self.assertEqual(fp.restore_due(self.mt, conn=Conn(self.db), now=time.time() + 601), 1)
        self.assertEqual(self.db["/ip/firewall/mangle"][1]["disabled"], "no")
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.setup["footprint"]["trials"], [])

    def test_remove_a_list_and_never_taptaps(self):
        fp.act(self.mt, "remove", ["group:list:ehs-blocked"], conn=Conn(self.db))
        self.assertEqual([a["list"] for a in self.db["/ip/firewall/address-list"]], ["my-list"])
        with self.assertRaises(ValueError):
            fp.act(self.mt, "remove", ["/system/scheduler:*s1"], conn=Conn(self.db))
        self.assertEqual(len(self.db["/system/scheduler"]), 2)

    def test_big_tables_read_with_few_fields_keep_their_ids(self):
        """TapTap K, 18 Dec 2026: "Couldn't read the router: sequence item 0: expected str instance, NoneType found" —
        the API leaves .id out of a print with .proplist unless it is asked for."""
        db_ = self.db

        class ApiRes(Conn(db_).get_resource("/").__class__):
            def call(self, cmd, args=None):
                if cmd == "print" and args and ".proplist" in args:
                    want = args[".proplist"].split(",")
                    return [{k: v for k, v in {".id": r.get("id"), **r}.items() if k in want}
                            for r in self.db.get(self.path, [])]
                return super().call(cmd, args)

        class ApiConn(Conn):
            def get_resource(self, path):
                return ApiRes(self.db, path)

        rep = fp.scan(self.mt, conn=ApiConn(self.db))
        lst = next(i for i in rep["items"] if i["key"] == "group:list:ehs-blocked")
        self.assertEqual(lst["ids"], ["*a1", "*a2"])
        self.assertIn("3 voucher copies", [i["title"] for i in rep["items"]])
        fp.act(self.mt, "remove", ["group:list:ehs-blocked"], conn=ApiConn(self.db))
        self.assertEqual([a["list"] for a in self.db["/ip/firewall/address-list"]], ["my-list"])

    def test_page_terminal_and_cli(self):
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        with mock.patch.object(fp.routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db))):
            r = self.client.get(f"/mikrotik/{self.mt.pk}/footprint/?symptom=blocked")
            self.assertContains(r, "Likely causes")
            self.assertContains(r, "Drop everything from the shared blocklist")
            self.assertContains(r, "terminal/?script=")
            r = self.client.post(f"/mikrotik/{self.mt.pk}/footprint/", {"action": "disable",
                                                                        "key": "/ip/firewall/mangle:*m2"}, follow=True)
            self.assertContains(r, "switched off: Line sharing")
            self.assertEqual(self.db["/ip/firewall/mangle"][1]["disabled"], "yes")
            self.assertContains(self.client.get(f"/mikrotik/{self.mt.pk}/terminal/"), "script")
            out = io.StringIO()
            with redirect_stdout(out):
                call_command("ehs", "router-footprint", "Shop", "--symptom", "captive")
            self.assertIn("Customers before login stay with the hotspot", out.getvalue())


from .test_mikrotik import _ctx  # noqa: E402
