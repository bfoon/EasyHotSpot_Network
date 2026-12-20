"""A MikroTik that already sells vouchers hands them to the box (services/takeover.py), Connect runs behind the page
step by step (services/jobs.py), and reading the router takes one trip (snapshot / session / batch)."""
import contextlib
import re
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from apps.devices.models import Device
from apps.hotspot.models import Plan, Voucher
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import jobs, routeros, rossh, takeover

MIKHMON = (':put (",rem,1000,1d,1500,,Disable,"); {:local date [ /system clock get date ];'
           ':local time [ /system clock get time ]; :local uptime (1d);}')


class Res:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def get(self, **q):
        rows = [dict(r) for r in self.db.setdefault(self.path, [])]
        return [r for r in rows if all(r.get(k) == v for k, v in q.items())]

    def add(self, **kw):
        rows = self.db.setdefault(self.path, [])
        rows.append({"id": f"*{len(rows) + 100:X}", **kw})

    def set(self, id=None, **kw):
        for r in self.db.setdefault(self.path, []):
            if r.get("id") == id:
                r.update(kw)

    def remove(self, id):
        self.db[self.path] = [r for r in self.db[self.path] if r["id"] != id]

    def call(self, cmd, args=None):
        if cmd == "print":                                     # read_menus with only the fields it needs
            keep = set((args or {}).get(".proplist", "").replace(".id", "id").split(","))
            self.db.setdefault("prints", []).append((self.path, args))
            return [{k: v for k, v in r.items() if k in keep} for r in self.get()]
        if self.path == "/system/script" and cmd == "run":       # what batch() sends: run the lines
            src = next(r for r in self.db[self.path] if r["id"] == args["number"])["source"]
            for line in src.split("\n"):
                m = re.match(r'/ip hotspot user set \[find where name="(.*?)"\] comment="(.*?)"', line)
                for u in self.db["/ip/hotspot/user"]:
                    if m and u["name"] == m.group(1):
                        u["comment"] = m.group(2)
        self.db.setdefault("calls", []).append((self.path, cmd, args))


class Conn:
    def __init__(self, db):
        self.db = db
        self.opened = 0

    def get_resource(self, path):
        return Res(self.db, path)


def router():
    db = {
        "/system/identity": [{"name": "TapTap K"}],
        "/system/resource": [{"version": "7.24.5", "board-name": "hAP ax^3", "cpu-load": "3",
                              "free-memory": "1", "total-memory": "2", "uptime": "1d"}],
        "/system/routerboard": [{"serial-number": "HE1234"}],
        "/interface": [{"name": "ether1", "type": "ether", "mac-address": "48:A9:8A:00:00:01"}],
        "/ip/address": [{"address": "192.168.1.124/24", "interface": "ether1"}],
        "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "use-radius": "false", "login-by": "cookie,http-chap"}],
        "/radius/incoming": [{"accept": "false", "port": "3799"}],
        "/ip/hotspot/user/profile": [
            {"id": "*0", "name": "default", "shared-users": "1"},
            {"id": "*2", "name": "1Day", "shared-users": "1", "rate-limit": "1M/4M", "on-login": MIKHMON},
            {"id": "*3", "name": "Hour", "shared-users": "2", "rate-limit": "512k/2M"},
        ],
        "/ip/hotspot/user": [
            {"id": "*A", "name": "default-trial", "profile": "default"},
            {"id": "*B", "name": "AB12CD", "password": "AB12CD", "profile": "1Day", "uptime": "0s",
             "bytes-in": "0", "bytes-out": "0", "comment": "vc-482-12.17.26-", "disabled": "false"},
            {"id": "*C", "name": "used1", "password": "pw9", "profile": "1Day", "uptime": "2h",
             "bytes-in": "1000", "bytes-out": "9000", "comment": "dec/30/2099 08:00:00", "disabled": "false"},
            {"id": "*D", "name": "gone1", "profile": "Hour", "limit-uptime": "1h", "uptime": "1h",
             "bytes-in": "5", "bytes-out": "5", "disabled": "false"},
            {"id": "*E", "name": "48213977", "profile": "Hour", "limit-uptime": "1h", "uptime": "0s"},
        ],
        "/ip/hotspot/active": [{"id": "*a", "user": "used1", "address": "10.5.50.20", "mac-address": "AA:BB:CC:00:00:01"}],
        "/ip/neighbor": [
            {"id": "*n1", "interface": "ether3,bridge", "address4": "192.168.88.20", "mac-address": "D4:01:C3:00:00:02",
             "identity": "Roof cAP", "platform": "MikroTik", "board": "cAP ax", "version": "7.20"},
            {"id": "*n2", "interface": "ether1", "address4": "192.168.1.126", "mac-address": "48:4D:7E:D8:EF:2B",
             "identity": "ehs-box", "platform": "Linux"},
        ],
    }
    conn = Conn(db)

    @contextlib.contextmanager
    def fake(mt, timeout=8):
        conn.opened += 1
        yield conn
    return db, conn, fake


class TakeoverTests(TestCase):
    def setUp(self):
        cache.clear()
        self.mt = MikroTik.objects.create(name="TapTap K", host="192.168.1.124", password="pw",
                                          box_address="192.168.1.126")
        self.mine = Plan.objects.create(name="Box plan", price=5, minutes=60)
        Voucher.objects.create(code="48213977", plan=self.mine)          # the box's own code: never taken over

    def test_mikhmon_and_dates(self):
        self.assertEqual(takeover.mikhmon(MIKHMON), {"price": 1500.0, "validity": 86400, "lock": False, "mode": "rem"})
        self.assertEqual(takeover.mikhmon(""), {})
        self.assertEqual(takeover.router_date("dec/30/2099 08:00:00").year, 2099)
        self.assertEqual(takeover.router_date("2026-12-17 08:00:00").month, 12)
        self.assertIsNone(takeover.router_date("vc-482-12.17.26-"))

    def test_bring_in_hands_the_codes_to_the_box(self):
        db, conn, fake = router()
        from apps.mikrotik.services import vouchers
        with mock.patch.object(routeros, "api", fake), mock.patch.object(vouchers, "api", fake):
            res = takeover.bring_in(self.mt)
        self.assertEqual((res["plans_new"], res["vouchers_new"], res["conflicts"]), (2, 3, ["48213977"]))
        day = Plan.objects.get(name="1Day")
        self.assertEqual((float(day.price), day.plan_type, day.validity_days, day.down_kbps, day.up_kbps),
                         (1500.0, "validity", 1, 4000, 1000))
        self.assertEqual(Plan.objects.get(name="Hour").max_devices, 2)
        new = Voucher.objects.get(code="AB12CD")
        self.assertEqual((new.status, new.password, new.note), ("unused", "", "vc-482-12.17.26-"))
        used = Voucher.objects.get(code="used1")
        self.assertEqual((used.status, used.password, used.used_seconds, used.used_bytes, used.sold),
                         ("active", "pw9", 7200, 10000, True))
        self.assertEqual(used.expires_at.year, 2099)
        self.assertEqual(Voucher.objects.get(code="gone1").status, "exhausted")
        self.assertEqual(Voucher.objects.get(code="48213977").plan, self.mine)
        # handed over: marked as the box's copies, then the sync took them off the router ("the box decides")
        names = {u["name"] for u in db["/ip/hotspot/user"]}
        self.assertEqual(names, {"default-trial", "48213977"})
        self.assertEqual(res["handed"], 3)
        self.assertIn(("/ip/hotspot/user", {".proplist": takeover.FIELDS["/ip/hotspot/user"]}), db["prints"])
        self.assertTrue(res["file"].endswith(".json"))
        # again: nothing doubled
        db["/ip/hotspot/user"].append({"id": "*F", "name": "used1x", "profile": "1Day", "uptime": "1h"})
        with mock.patch.object(routeros, "api", fake), mock.patch.object(vouchers, "api", fake):
            res2 = takeover.bring_in(self.mt)
        self.assertEqual((res2["vouchers_new"], Voucher.objects.filter(code__startswith="used1").count()), (1, 2))

    def test_topology_puts_the_router_and_its_neighbours_on_the_map(self):
        db, conn, fake = router()
        with mock.patch.object(routeros, "api", fake):
            n = takeover.topology(self.mt)
        self.assertEqual(n, 2)
        r = Device.objects.get(kind="router")
        self.assertEqual((r.name, r.model, r.clients_now, r.parent.kind), ("TapTap K", "hAP ax^3", 1, "gateway"))
        ap = Device.objects.get(name="Roof cAP")
        self.assertEqual((ap.kind, ap.parent, ap.uplink_port, ap.ip), ("ap", r, "ether3", "192.168.88.20"))
        self.assertFalse(Device.objects.filter(name="ehs-box").exists())          # this box is not its own child

    def test_connect_job_runs_step_by_step_on_one_login(self):
        db, conn, fake = router()
        with mock.patch.object(jobs, "INLINE", True), mock.patch.object(routeros, "_open", fake), \
                mock.patch.object(routeros, "box_address", return_value="192.168.1.126"):
            self.assertTrue(jobs.start(self.mt, "connect", lambda m, step: takeover.connect_all(m, step)))
        st = jobs.state(self.mt)
        self.assertEqual(st["state"], "done", st)
        names = [s["name"] for s in st["steps"]]
        self.assertEqual(names[0], "Reach the router")
        self.assertIn("This box as the hotspot's RADIUS server", names)
        self.assertTrue(any(n.startswith("Hand 3 voucher") for n in names))
        self.assertTrue(all(s["state"] == "done" for s in st["steps"]))
        self.assertEqual(conn.opened, 1)                                           # one login for all of it
        self.assertIn("Brought in", st["message"])
        self.assertTrue(MikroTik.objects.get(pk=self.mt.pk).connected)

    def test_failed_step_says_which(self):
        def boom(m, step):
            step("Hotspot profiles")
            raise routeros.RouterError("No hotspot server profile found on the router")
        with mock.patch.object(jobs, "INLINE", True):
            jobs.start(self.mt, "connect", boom)
        st = jobs.state(self.mt)
        self.assertEqual((st["state"], st["steps"][-1]["state"]), ("failed", "failed"))
        self.assertIn("No hotspot server profile", st["steps"][-1]["note"])


class OneTripTests(TestCase):
    def test_ssh_reads_many_menus_in_one_command(self):
        sent = []
        row = lambda **kv: rossh.ROW + "".join(f"{k}{rossh.KV}{v}{rossh.PAIR}" for k, v in kv.items())  # noqa: E731
        out = "\n".join([f"{rossh.SEC}/system/identity", row(name="TapTap K"),
                         f"{rossh.SEC}/ip/hotspot/active", row(**{".id": "*1", "user": "a"}), row(**{".id": "*2", "user": "b"}),
                         f"{rossh.SEC}!/ip/neighbor"])
        c = rossh.SSHConn.__new__(rossh.SSHConn)
        c.run = lambda cmd, timeout=None: sent.append(cmd) or out
        got = c.rows_many(["/system/identity", "/ip/hotspot/active", "/ip/neighbor"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(got["/system/identity"], [{"name": "TapTap K"}])
        self.assertEqual([r["user"] for r in got["/ip/hotspot/active"]], ["a", "b"])
        self.assertEqual(got["/ip/neighbor"], [])
        self.assertEqual(sent[0].count("{"), sent[0].count("}"))
        self.assertIn('/ip hotspot active print as-value', sent[0])

    def test_snapshot_is_kept_and_pages_do_not_wait(self):
        cache.clear()
        mt = MikroTik.objects.create(name="A", host="10.0.0.2", password="pw")
        db, conn, fake = router()
        with mock.patch.object(routeros, "api", fake):
            routeros.snapshot(mt, routeros.SNAP_PAGE, max_age=30)
            self.assertEqual(conn.opened, 1)
            users = routeros.active_users(mt, max_age=75)               # from the copy: no new login
            self.assertEqual(conn.opened, 1)
            self.assertEqual(users[0]["user"], "used1")
            routeros.active_users(mt)                                    # max_age 0: live
            self.assertEqual(conn.opened, 2)

    def test_session_shares_one_login(self):
        mt = MikroTik.objects.create(name="B", host="10.0.0.3", password="pw")
        db, conn, fake = router()
        with mock.patch.object(routeros, "_open", fake):
            with routeros.session(mt):
                for _ in range(5):
                    with routeros.api(mt) as c:
                        c.get_resource("/system/identity").get()
            self.assertEqual(conn.opened, 1)
            with routeros.api(mt):
                pass
            self.assertEqual(conn.opened, 2)                             # outside: its own login again

    def test_batch_over_ssh_is_one_command_per_chunk(self):
        sent = []

        class S:
            transport = "ssh"

            def run(self, cmd, timeout=None):
                sent.append(cmd)
                return ""
        routeros.batch(S(), [f"/x {i}" for i in range(170)], chunk=80)
        self.assertEqual(len(sent), 3)


class LookupTests(TestCase):
    def test_ssh_looks_up_a_name_on_the_router(self):
        """A router with Mikhmon keeps thousands of scripts: walking them all over SSH took minutes."""
        sent = []
        c = rossh.SSHConn.__new__(rossh.SSHConn)
        c.rows = lambda src, timeout=None: sent.append(src) or [{"name": "ehs-hello", "id": "*9"}]
        rows = c.get_resource("/system/script").get(name="ehs-hello")
        self.assertEqual(sent, ['/system script print as-value where name="ehs-hello"'])
        self.assertEqual(rows, [{"name": "ehs-hello", "id": "*9"}])
        c.get_resource("/ip/dhcp-client").get()
        self.assertEqual(sent[-1], "/ip dhcp-client print as-value")


class SlowRouterTests(TestCase):
    def test_api_gives_up_then_ssh_reads_it(self):
        mt = MikroTik.objects.create(name="Slow", host="10.0.0.7", password="pw")

        @contextlib.contextmanager
        def dead(m, timeout=8):
            raise routeros.RouterError("timed out")
            yield

        class S:
            def rows_many(self, paths, timeout=None):
                return {p: [{"name": "x1", "profile": "default"}] if p.endswith("user") else [] for p in paths}

            def close(self):
                pass
        with mock.patch.object(routeros, "api", dead), mock.patch.object(routeros, "_ssh_conn", return_value=S()):
            got = takeover.read_all(mt)
        self.assertEqual(got["/ip/hotspot/user"][0]["name"], "x1")
        with mock.patch.object(routeros, "api", dead), \
                mock.patch.object(routeros, "_ssh_conn", side_effect=routeros.RouterError("no SSH")), \
                self.assertRaisesRegex(routeros.RouterError, "did not finish listing its hotspot users"):
            takeover.read_all(mt)


class HandOverTests(TestCase):
    def test_marks_by_router_id_without_searching(self):
        """3006 codes: one 'find where name=' per line searched every user each time and timed out."""
        mt = MikroTik.objects.create(name="Big", host="10.0.0.8", password="pw")
        sent = []

        class S:
            transport = "ssh"
            timeout = 12

            def run(self, cmd, timeout=None):
                sent.append(cmd)
                return ""

        @contextlib.contextmanager
        def ssh(m, timeout=8):
            yield S()
        marks = [(f"*{i:X}", f"c{i}", f"EHS:{i:032x}") for i in range(1, 451)]
        with mock.patch.object(routeros, "api", ssh):
            self.assertEqual(takeover.hand_over(mt, marks), 450)
        self.assertEqual(len(sent), 3)                                 # 200 + 200 + 50 lines
        self.assertNotIn("find", "".join(sent))
        self.assertIn('/ip hotspot user set *1 comment="EHS:', sent[0])
        db, conn, fake = router()
        with mock.patch.object(routeros, "api", fake):
            n = takeover.hand_over(mt, [("*B", "AB12CD", "EHS:x"), (None, "used1", "EHS:y")])
        self.assertEqual(n, 2)
        got = {u["name"]: u.get("comment") for u in db["/ip/hotspot/user"]}
        self.assertEqual((got["AB12CD"], got["used1"]), ("EHS:x", "EHS:y"))


class AlreadyGoneTests(TestCase):
    def test_sync_does_not_stop_on_a_user_already_removed(self):
        """3006 codes handed over: Mikhmon's own expiry removed some while the box was removing them —
        'no such item' stopped the whole sync."""
        from apps.mikrotik.services import vouchers
        mt = MikroTik.objects.create(name="Big", host="10.0.0.9", password="pw")
        plan = Plan.objects.create(name="P", minutes=60)
        v1, v2 = (Voucher.objects.create(code=c, plan=plan) for c in ("g1", "g2"))
        db, conn, fake = router()
        db["/ip/hotspot/user"] = [{"id": "*1", "name": "g1", "comment": vouchers.MARK + v1.pk.hex},
                                  {"id": "*2", "name": "g2", "comment": vouchers.MARK + v2.pk.hex}]
        orig = Res.remove

        def flaky(self, id):
            if id == "*1":
                raise Exception('Error "no such item (4)" executing command')
            return orig(self, id)
        with mock.patch.object(routeros, "api", fake), mock.patch.object(vouchers, "api", fake), \
                mock.patch.object(Res, "remove", flaky):
            res = vouchers.sync(mt)
        self.assertEqual(res["removed"], 1)
        self.assertEqual([u["name"] for u in db["/ip/hotspot/user"]], ["g1"])   # only the one that was not there


class RefusedLoginTests(TestCase):
    def test_a_refused_login_is_not_tried_again_for_a_while(self):
        """The router's log filled with 'login failure for user easyhotspot … via api' several times a minute."""
        import routeros_api
        cache.clear()
        mt = MikroTik.objects.create(name="K", host="10.0.0.11", password="old")
        tries = []

        def refuse(self):
            tries.append(1)
            raise Exception("invalid user name or password (6)")
        with mock.patch.object(routeros_api.RouterOsApiPool, "get_api", refuse):
            for _ in range(5):
                with self.assertRaisesRegex(routeros.RouterError, "refused the user name or password"):
                    routeros._api_conn(mt, 5)
            self.assertEqual(len(tries), 1)
            mt.password = "new"                                    # Fix the box's login: tried at once
            with self.assertRaises(routeros.RouterError):
                routeros._api_conn(mt, 5)
            self.assertEqual(len(tries), 2)

    def test_fix_login_keeps_the_new_password_even_if_a_later_line_fails(self):
        from apps.mikrotik.services import adopt
        mt = MikroTik.objects.create(name="K2", host="10.0.0.12", username="easyhotspot", password="old")
        ran = []

        def run(cli, cmd, timeout=30):
            ran.append(cmd)
            if cmd.startswith("/ip service print"):
                raise adopt.AdoptError("The router refused “/ip service print”")
            return ""
        with mock.patch.object(adopt, "_ssh", return_value=(mock.Mock(), "")), \
                mock.patch.object(adopt, "_run", side_effect=run), \
                mock.patch.object(adopt, "box_address_for", return_value=("10.0.0.5", "eth0")), \
                mock.patch.object(adopt, "box_allow_for", return_value=("10.0.0.0/24", None)), \
                self.assertRaises(adopt.AdoptError):
            adopt.repair_access(mt, "admin", "pw")
        mt.refresh_from_db()
        self.assertNotEqual(mt.password, "old")                    # the router has it, so the box has it
        self.assertTrue(any("EasyHotSpot box" in c and "firewall filter" in c for c in ran[:1]))   # way in first


class FollowAndQrTests(TestCase):
    """Customers of the MikroTik saw no portal and printed QR codes said 'could not be found': the box had a new
    address (DHCP), and its name (login.hotspot) meant nothing on the router."""

    def test_router_keeps_finding_the_box(self):
        src = routeros.follow_script("48:4D:7E:D8:EF:2B", "login.hotspot", True)
        self.assertIn('/ip arp find where mac-address="48:4D:7E:D8:EF:2B" and dynamic=yes', src)
        self.assertIn("/ping $x count=1", src)                  # an old address that no longer answers never wins
        self.assertIn('/ip dns static add name="login.hotspot" address=$ip', src)
        self.assertIn("/radius set $r address=$ip", src)
        self.assertIn("/ip hotspot walled-garden ip add action=accept dst-address=$ip", src)
        self.assertEqual(src.count("{"), src.count("}"))
        self.assertNotIn("/radius set", routeros.follow_script("48:4D:7E:D8:EF:2B", "login.hotspot", False))  # a team

    def test_install_and_name_based_portal(self):
        from apps.mikrotik.services import adopt, portal
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        with mock.patch.object(adopt, "box_mac_for", return_value="48:4D:7E:D8:EF:2B"):
            got = routeros.install_follow(conn, mt, "192.168.1.142", ["192.168.1.142"])
        self.assertEqual(got, {"name": "login.hotspot", "mac": "48:4D:7E:D8:EF:2B"})
        self.assertEqual(db["/ip/dns/static"][0]["address"], "192.168.1.142")
        self.assertEqual(db["/system/scheduler"][0]["interval"], "1m")
        mt.setup = {"follow": got}
        self.assertEqual(portal.live_base(mt, "192.168.1.142"), f"http://login.hotspot/portal/r/{mt.pk}")
        mt.setup = {}
        self.assertEqual(portal.live_base(mt, "192.168.1.142"), f"http://192.168.1.142/portal/r/{mt.pk}")
        routeros.install_follow(conn, mt, "192.168.1.150", ["192.168.1.150"])      # again: updated, not doubled
        self.assertEqual([r["address"] for r in db["/ip/dns/static"]], ["192.168.1.150"])

    def test_qr_scanned_on_the_mikrotik_logs_in_there(self):
        from apps.hotspot.portal import _router_login
        MikroTik.objects.create(name="K", host="192.168.1.124", password="pw",
                                setup={"radius": "192.168.1.142", "addresses": ["192.168.1.124", "10.5.50.1"],
                                       "networks": ["10.5.50.0/24"],
                                       "hotspot_login": {"dns": "", "address": "10.5.50.1"}})
        self.assertEqual(_router_login("192.168.1.124", "AB12CD"),
                         "http://10.5.50.1/login?username=AB12CD&password=&dst=")       # through the router's NAT
        self.assertEqual(_router_login("10.5.50.77", "AB12CD"),
                         "http://10.5.50.1/login?username=AB12CD&password=&dst=")       # no NAT
        r = self.client.get("/portal/?code=AB12CD", REMOTE_ADDR="192.168.1.124")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "http://10.5.50.1/login?username=AB12CD&password=&dst=")


class TapTapPageTests(TestCase):
    def test_connect_puts_the_taptap_page_on_the_router(self):
        """The page comes from TapTap to the box; the router kept its own (bare, its TapTap entries gone)."""
        from apps.hotspot import designs
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        page = mock.Mock()
        page.has.return_value = True
        with mock.patch.object(designs, "what_customers_see", return_value=("taptap", page)):
            self.assertTrue(takeover.follow_box_page(mt))
        mt.refresh_from_db()
        self.assertEqual((mt.portal_source, mt.portal_pick, mt.portal_auto), ("copy", "box", True))
        mt2 = MikroTik.objects.create(name="K2", host="192.168.1.125", password="pw", setup={"portal_chosen": "router"})
        with mock.patch.object(designs, "what_customers_see", return_value=("taptap", page)):
            self.assertFalse(takeover.follow_box_page(mt2))                   # the owner chose its own page
        with mock.patch.object(designs, "what_customers_see", return_value=("ehs", None)):
            mt3 = MikroTik.objects.create(name="K3", host="192.168.1.127", password="pw")
            self.assertFalse(takeover.follow_box_page(mt3))


class WifiLoginCheckTests(TestCase):
    """Phones said 'connected, no internet' and no login page opened."""

    def test_finds_and_puts_right_what_it_safely_can(self):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw", box_address="192.168.1.142")
        db, conn, fake = router()
        db.update({
            "/ip/hotspot": [{"id": "*1", "name": "hotspot1", "interface": "bridge", "profile": "hsprof1", "disabled": "false"}],
            "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "html-directory": "flash/hotspot", "use-radius": "true"}],
            "/ip/dns": [{"allow-remote-requests": "false", "servers": "", "dynamic-servers": ""}],
            "/ip/dhcp-server": [{"id": "*1", "name": "dhcp1", "interface": "bridge", "address-pool": "hs-pool", "disabled": "false"}],
            "/interface": [{"name": "bridge", "running": "true"}],
            "/file": [],
            "/radius": [{"id": "*1", "address": "192.168.1.126", "comment": "EasyHotSpot — do not edit"}],
        })
        answers = {"connectivitycheck.gstatic.com": ("142.250.1.1", 1), "1.1.1.1": ("1.1.1.1", 3)}
        with mock.patch.object(routeros, "api", fake), mock.patch.object(routeros, "box_address", return_value="192.168.1.142"), \
                mock.patch.object(portal_doctor, "ping", side_effect=lambda c, a, n=3: answers[a]):
            res = portal_doctor.check(mt)
        by = {r["title"]: r["state"] for r in res}
        self.assertEqual(by["The router's DNS now answers the customers"], "fixed")
        self.assertEqual(db["/ip/dns"][0].get("allow-remote-requests"), "yes")
        self.assertEqual(by["The router had no DNS server"], "fixed")
        self.assertEqual(by["The login page was missing — MikroTik's own put back"], "fixed")
        self.assertIn(("/ip/hotspot", "reset-html", {"numbers": "hotspot1"}), db["calls"])
        self.assertEqual(by["The router resolves names"], "ok")
        self.assertEqual(by["RADIUS pointed at an old address of the box — now the box's"], "fixed")
        self.assertEqual(db["/radius"][0]["address"], "192.168.1.142")

    def test_no_internet_on_the_router_is_said_plainly(self):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db.update({"/ip/hotspot": [{"name": "hs", "interface": "bridge", "profile": "p"}],
                   "/ip/hotspot/profile": [{"name": "p"}], "/ip/dns": [{"allow-remote-requests": "true", "servers": "8.8.8.8"}],
                   "/ip/dhcp-server": [], "/interface": [{"name": "bridge"}],
                   "/file": [{"name": "hotspot/login.html", "size": "4000"}]})
        with mock.patch.object(routeros, "api", fake), mock.patch.object(portal_doctor, "ping", return_value=("", 0)), \
                mock.patch.object(routeros, "box_address", return_value="192.168.1.142"):
            res = portal_doctor.check(mt)
        fails = [r["title"] for r in res if r["state"] == "fail"]
        self.assertIn("The router cannot resolve names", fails)
        self.assertIn("No DHCP server for the hotspot's customers", fails)


class RouterPingTests(TestCase):
    def test_ping_over_the_api_and_ssh(self):
        from apps.mikrotik.services import portal_doctor
        db, conn, fake = router()
        rows = [{"seq": "0", "host": "1.1.1.1", "time": "75ms", "sent": "1", "received": "1"},
                {"seq": "1", "host": "1.1.1.1", "time": "75ms", "sent": "2", "received": "2"},
                {"seq": "2", "host": "1.1.1.1", "time": "75ms", "sent": "3", "received": "3"}]
        with mock.patch.object(Res, "call", lambda self, cmd, args=None: rows if cmd == "ping" else None):
            self.assertEqual(portal_doctor.ping(conn, "1.1.1.1", 3), ("1.1.1.1", 3))

        class S:
            transport = "ssh"

            def run(self, cmd, timeout=None):
                return ("  SEQ HOST                                     SIZE TTL TIME       STATUS\n"
                        "    0 142.251.150.120                          56  52 75ms582us\n"
                        "    sent=1 received=1 packet-loss=0% min-rtt=75ms\n")
        self.assertEqual(portal_doctor.ping(S(), "connectivitycheck.gstatic.com", 1), ("142.251.150.120", 1))


class PopupTests(TestCase):
    def test_login_page_opens_by_itself(self):
        """Connection tests are held back by deny rules at the top — nothing is ever removed (a free website stays
        free, and TapTap's own TapTap-probe rules count)."""
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/ip/hotspot/walled-garden"] = [
            {"id": "*1", "dst-host": "*.google.com", "action": "allow", "comment": "free website"},
            {"id": "*2", "dst-host": "captive.apple.com", "action": "deny", "comment": "TapTap-probe: phone connection test"},
            {"id": "*3", "dst-host": "*.taptapnetwork.com", "action": "allow"}]
        db["/ip/firewall/filter"] = [{"id": "*0", "dynamic": "true", "chain": "forward"},
                                     {"id": "*A", "chain": "forward", "action": "accept"}]
        out = []
        portal_doctor.popup(conn, mt, lambda st, t, d="": out.append((st, t)))
        wg = db["/ip/hotspot/walled-garden"]
        self.assertEqual([w["id"] for w in wg[:3]], ["*1", "*2", "*3"])                  # nothing removed
        added = wg[3:]
        self.assertEqual(len(added), len(portal_doctor.PROBES) - 1)                       # TapTap's apple rule counts
        self.assertTrue(all(w["action"] == "deny" and w["place-before"] == "*1" for w in added))
        self.assertIn({"dst-host": "www.google.com", "path": "*generate_204*"},
                      [{k: w[k] for k in ("dst-host", "path") if k in w} for w in added])
        rules = [r for r in db["/ip/firewall/filter"] if r.get("comment") == portal_doctor.POPUP_TAG]
        self.assertEqual([(r["protocol"], r["dst-port"], r["hotspot"], r["place-before"]) for r in rules],
                         [("tcp", "853", "!auth", "*A"), ("udp", "853", "!auth", "*A")])
        out.clear()
        portal_doctor.popup(conn, mt, lambda st, t, d="": out.append((st, t)))           # again: nothing doubled
        self.assertEqual(len(db["/ip/hotspot/walled-garden"]), 3 + len(portal_doctor.PROBES) - 1)
        self.assertTrue(all(s == "ok" for s, _ in out))


class FirewallTests(TestCase):
    def test_hotspot_outside_lan_is_put_in(self):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/interface/list/member"] = [{"list": "LAN", "interface": "bridge"}]
        db["/ip/firewall/filter"] = [
            {"id": "*1", "chain": "input", "action": "accept", "connection-state": "established,related"},
            {"id": "*2", "chain": "input", "action": "drop", "in-interface-list": "!LAN",
             "comment": "defconf: drop all not coming from LAN"},
            {"id": "*3", "chain": "input", "action": "drop", "in-interface": "ether1", "comment": "WAN"}]
        out = []
        portal_doctor.firewall(conn, mt, lambda st, t, d="": out.append((st, t, d)), True, {"bridge1"})
        self.assertIn({"list": "LAN", "interface": "bridge1",
                       "comment": "EasyHotSpot: the hotspot's customers reach the login page"},
                      [{k: v for k, v in m.items() if k != "id"} for m in db["/interface/list/member"]])
        self.assertEqual([s for s, *_ in out], ["fixed"])

    def test_a_catch_all_drop_is_reported(self):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/ip/firewall/filter"] = [{"id": "*9", "chain": "input", "action": "drop", "comment": "TapTap: drop WAN input"}]
        out = []
        portal_doctor.firewall(conn, mt, lambda st, t, d="": out.append((st, t, d)), True, {"bridge1"})
        self.assertEqual(out[0][0], "warn")
        self.assertIn("Firewall rule *9", out[0][1])
        self.assertIn("TapTap: drop WAN input", out[0][2])


class StaleQueueTests(TestCase):
    def test_old_taptap_caps_go_when_taptap_is_gone(self):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/queue/simple"] = [{"id": "*1", "comment": "TapTap fair usage", "target": "172.16.1.66/32"},
                               {"id": "*2", "comment": "Managed by TapTap", "target": "172.16.7.207/32"},
                               {"id": "*3", "comment": "my own queue", "target": "172.16.0.0/16"}]
        out = []
        portal_doctor.stale_queues(conn, mt, lambda st, t, d="": out.append((st, t)), True)
        self.assertEqual([r["id"] for r in db["/queue/simple"]], ["*3"])
        self.assertEqual(out[0][0], "fixed")
        db["/queue/simple"].append({"id": "*4", "comment": "TapTap traffic speed"})
        db["/system/scheduler"] = [{"id": "*s", "name": "taptap-link"}]
        out.clear()
        portal_doctor.stale_queues(conn, mt, lambda st, t, d="": out.append((st, t)), True)
        self.assertEqual(out[0][0], "warn")                     # TapTap still manages it: left alone
        self.assertEqual(len(db["/queue/simple"]), 2)


class RadiusTestTests(TestCase):
    def test_end_to_end_with_a_code(self):
        from apps.mikrotik.models import RadiusEvent
        from apps.mikrotik.services import doctor, locate, portal_doctor
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw", box_address="192.168.1.142",
                                     setup={"radius_servers": ["192.168.1.142"]})
        plan = Plan.objects.create(name="Day", minutes=1440)
        Voucher.objects.create(code="AB12CD", plan=plan)
        RadiusEvent.objects.create(router=mt, kind="auth", user="X1", ok=False, detail="This voucher ended (expired).")
        RadiusEvent.objects.create(router=mt, kind="auth", user="X2", ok=True)
        db, conn, fake = router()
        db["/radius"] = [{"id": "*1", "address": "192.168.1.126", "service": "hotspot", "comment": "EasyHotSpot — box"}]
        db["/ip/hotspot"] = [{"name": "hs", "profile": "hsprof1"}]
        db["/ip/hotspot/profile"] = [{"id": "*1", "name": "hsprof1", "use-radius": "true"}]
        with mock.patch.object(routeros, "api", fake), \
                mock.patch.object(routeros, "box_address", return_value="192.168.1.142"), \
                mock.patch.object(doctor, "radius_service", lambda out: out.append(
                    {"state": "ok", "title": "The box's RADIUS service answers (2 ms)", "detail": ""})), \
                mock.patch.object(doctor, "box_ips", return_value={"192.168.1.142"}), \
                mock.patch.object(locate, "sync_firewall", return_value="ok"), \
                mock.patch.object(portal_doctor, "ping", return_value=("192.168.1.142", 3)):
            res = portal_doctor.radius_test(mt, code="AB12CD")
        titles = {r["title"]: r for r in res}
        self.assertEqual(titles["RADIUS pointed at an old address of the box — now the box's"]["state"], "fixed")
        self.assertEqual(db["/radius"][0]["address"], "192.168.1.142")
        self.assertEqual(titles["The router reaches the box at 192.168.1.142"]["state"], "ok")
        self.assertIn("1 refused", next(t for t in titles if t.startswith("Last 30 minutes")))
        self.assertEqual(titles["The box lets AB12CD in"]["state"], "ok")
        self.assertFalse(Voucher.objects.get(code="AB12CD").first_used_at)          # nothing was started


class BoxFirewallTests(TestCase):
    def test_router_customers_reach_the_portal(self):
        """Box and MikroTik both on the Starlink router's network: the router's customers arrive at the box's
        internet side as the router's address — RADIUS was let in, the portal was not."""
        import shutil
        import subprocess

        from apps.core.services.config_builder import build_cfg
        from engine import nft
        MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        cfg = {**build_cfg(), "wans": [{"name": "w", "iface": "eth0", "mark": 1}],
               "lans": [{"name": "l", "iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan"}],
               "mikrotik": {"enabled": True, "nas": ["192.168.1.124"], "flows": []}}
        text = nft.render(cfg)
        self.assertIn('ip saddr @mt_nas tcp dport { 80, 443 } counter accept', text)
        self.assertIn('ip saddr @mt_nas udp dport { 1812, 1813 } counter accept', text)
        if shutil.which("nft") and shutil.which("unshare"):
            r = subprocess.run(["unshare", "-rn", "nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if r.returncode != 0 and "Operation not permitted" not in r.stderr:
                self.fail(r.stderr[-1500:])


@mock.patch("apps.mikrotik.services.routeros.box_address", return_value="192.168.1.142")
class LoginNameTests(TestCase):
    """login.wifi → ‘IP address could not be found’: every login name answers on the router with the box's
    address, the box is reachable before login, and the box sends the phone where the name leads."""

    def _router(self):
        db, conn, fake = router()
        db["/ip/address"] = [{"id": "*2", "address": "172.16.0.1/21", "interface": "bridge1"}]
        db["/ip/dns/static"] = [{"id": "*5", "name": "login.hotspot", "address": "192.168.1.142",
                                 "comment": "EasyHotSpot"},
                                {"id": "*6", "name": "login.wifi", "address": "172.16.0.1",
                                 "comment": "TapTap login address"}]
        db["/ip/hotspot/walled-garden/ip"] = []
        db["/ip/hotspot/walled-garden"] = []
        return db, conn

    def test_taptap_names_point_at_the_box(self, _box):
        from apps.mikrotik.models import LoginRoute
        from apps.mikrotik.services import portal_doctor
        from apps.taptap.models import RosObject
        RosObject.objects.create(path="/ip/dns/static", data={
            "name": "buy.wifi", "address": "10.5.50.1", "comment": "TapTap login address",
            "ehs-go": "https://taptapnetwork.com/p/a/k1/"})
        LoginRoute.objects.create(name="login.wifi")
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn = self._router()
        out = []
        portal_doctor.login_names(conn, mt, lambda st, t, d="": out.append(st), True, {"bridge1"})
        rows = sorted((r["name"], r["address"]) for r in db["/ip/dns/static"] if r.get("comment") == "TapTap login address")
        self.assertEqual(rows, [("buy.wifi", "192.168.1.142"), ("login.wifi", "192.168.1.142")])
        self.assertEqual(out, ["fixed"])
        self.assertEqual([r["dst-address"] for r in db["/ip/hotspot/walled-garden/ip"]], ["192.168.1.142"])
        self.assertEqual([r["dst-host"] for r in db["/ip/hotspot/walled-garden"]], ["taptapnetwork.com"])
        self.assertEqual(LoginRoute.objects.get(name="buy.wifi").go, "url")
        out.clear()
        portal_doctor.login_names(conn, mt, lambda st, t, d="": out.append(st), True, {"bridge1"})
        self.assertEqual(out, ["ok"])
        self.assertEqual(len(db["/ip/hotspot/walled-garden/ip"]), 1)

    def test_the_box_sends_the_phone_on(self, _box):
        from apps.mikrotik.models import LoginRoute
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw",
                                     setup={"hotspot_view": {"profiles": [{"hotspot-address": "172.16.0.1"}]}})
        LoginRoute.objects.create(name="login.wifi")
        LoginRoute.objects.create(name="buy.wifi", go="url", url="https://taptapnetwork.com/p/a/k1/")
        r = self.client.get("/", HTTP_HOST="login.wifi", REMOTE_ADDR="192.168.1.124")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(f"/portal/r/{mt.pk}/?link-login-only=http%3A%2F%2F172.16.0.1%2Flogin"))
        page = self.client.get(r["Location"], HTTP_HOST="login.wifi", REMOTE_ADDR="192.168.1.124")
        self.assertEqual(page.status_code, 200)                                          # the box's captive page
        r = self.client.get("/", HTTP_HOST="buy.wifi", REMOTE_ADDR="192.168.1.124")
        self.assertTrue(r["Location"].startswith("https://taptapnetwork.com/p/a/k1/?link-login-only="))
        r = self.client.get("/", HTTP_HOST="login.wifi", REMOTE_ADDR="10.9.0.5")         # the box's own customer
        self.assertEqual(r["Location"], "/portal/")
        self.assertEqual(LoginRoute.objects.get(name="login.wifi").opens, 2)
        self.assertNotEqual(self.client.get("/portal/", HTTP_HOST="login.wifi").status_code, 302)  # pages pass


class TapTapSeesRouterTests(TestCase):
    """TapTap's online page and QR codes must send phones to the MikroTik's login address — the router does the
    routing — so the box shows TapTap that router's hotspot, and keeps TapTap's friendly name (login.wifi) on it."""

    def test_taptap_reads_the_routers_hotspot_through_the_box(self):
        from apps.mikrotik.services import portal_doctor
        from apps.taptap.ros import menus
        mt = MikroTik.objects.create(name="TapTap K", host="192.168.1.124", password="pw", mode="hotspot")
        portal_doctor.remember_hotspot(
            mt, [{"name": "hs-server", "interface": "bridge1", "profile": "hs-profile", "disabled": "false"}],
            [{"name": "hs-profile", "dns-name": "taptap.to", "hotspot-address": "172.16.0.1"}],
            [{"address": "192.168.1.124/24", "interface": "ether1"},
             {"address": "172.16.0.1/21", "interface": "bridge1"}])
        srv = [r for r in menus.HotspotServers().rows(None) if r["name"].startswith("mt")]
        prof = [r for r in menus.HotspotProfiles().rows(None) if r["name"].startswith("mt")]
        adr = [r for r in menus.Addresses().rows(None) if r["interface"].startswith("mt")]
        self.assertEqual([(r["name"], r["interface"], r["profile"]) for r in srv],
                         [("mt1-hs-server", "mt1-bridge1", "mt1-hs-profile")])
        self.assertEqual(prof[0]["hotspot-address"], "172.16.0.1")
        self.assertEqual([r["address"] for r in adr], ["172.16.0.1/21"])                 # the WAN stays out
        menus.HotspotProfiles().set(None, prof[0][".id"], {"dns-name": "x.wifi"})        # TapTap never changes it
        from apps.hotspot.models import HotspotSettings
        self.assertNotEqual(HotspotSettings.get().portal_host, "x.wifi")

    @mock.patch("apps.mikrotik.services.routeros.box_address", return_value="192.168.1.142")
    def test_login_wifi_goes_on_the_router_while_linked_to_taptap(self, _box):
        from apps.mikrotik.services import portal_doctor
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        link.enabled, link.mode = True, "link"
        link.save()
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/ip/address"] = [{"id": "*2", "address": "172.16.0.1/21", "interface": "bridge1"}]
        db["/ip/dns/static"] = []
        db["/ip/hotspot/walled-garden/ip"] = []
        portal_doctor.login_names(conn, mt, lambda *a: None, True, {"bridge1"})
        self.assertIn(("login.wifi", "192.168.1.142"), [(r["name"], r["address"]) for r in db["/ip/dns/static"]])


class RadiusShowTests(TestCase):
    """sudo ehs radius --live: the whole RADIUS setup, mismatches with the router marked."""

    @mock.patch("apps.mikrotik.services.routeros.box_address", return_value="192.168.1.132")
    def test_it_shows_box_and_router_and_flags_the_old_address(self, _box):
        import io

        from django.core.management import call_command

        from apps.mikrotik.models import LoginRoute
        MikroTik.objects.create(name="Lab", host="192.168.1.120", password="pw", box_address="192.168.1.131")
        LoginRoute.objects.create(name="login.wifi")
        db, conn, fake = router()
        db["/radius"] = [{"id": "*1", "address": "192.168.1.132", "service": "hotspot", "timeout": "3s",
                          "comment": "EasyHotSpot — do not edit"}]
        db["/radius/incoming"] = [{"accept": "true"}]
        db["/ip/hotspot"] = [{"id": "*1", "name": "hotspot1", "interface": "bridge-hotspot", "profile": "hsprof1"}]
        db["/ip/hotspot/profile"] = [{"id": "*2", "name": "hsprof1", "use-radius": "true", "dns-name": "login.wifi",
                                      "hotspot-address": "10.5.50.1", "login-by": "cookie,http-pap"}]
        db["/ip/hotspot/walled-garden/ip"] = [{"id": "*3", "dst-address": "192.168.1.131", "comment": "EasyHotSpot box"}]
        db["/ip/dns/static"] = []
        db["/user"] = [{"id": "*4", "name": "easyhotspot", "address": "192.168.1.131/32"}]
        out = io.StringIO()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            call_command("ehs_radius_show", live=True, stdout=out)
        text = out.getvalue()
        self.assertIn("/radius 192.168.1.132", text)
        self.assertIn("old box address 192.168.1.131", text)
        self.assertIn("allowed from 192.168.1.131/32", text)
        self.assertIn("login.wifi", text)
        self.assertNotIn("pw", text.split("secret")[1][:20])                               # secret hidden


@mock.patch("apps.mikrotik.services.routeros.box_address", return_value="192.168.1.132")
class LabFixTests(TestCase):
    def test_the_router_follows_the_boxs_new_address(self, _box):
        from apps.mikrotik.services import portal_doctor
        mt = MikroTik.objects.create(name="Lab", host="192.168.1.120", password="pw")
        db, conn, fake = router()
        db["/ip/hotspot/walled-garden/ip"] = [{"id": "*3", "dst-address": "192.168.1.131", "comment": "EasyHotSpot box"}]
        db["/ip/firewall/filter"] = [{"id": "*5", "chain": "input", "src-address": "192.168.1.131",
                                      "comment": "EHS Shield: this box manages the router"}]
        db["/user"] = [{"id": "*4", "name": "easyhotspot", "address": "192.168.1.131/32"}]
        out = []
        portal_doctor.box_refs(conn, mt, lambda st, t, d="": out.append(st), True)
        self.assertEqual(out, ["fixed"])
        self.assertEqual(db["/ip/hotspot/walled-garden/ip"][0]["dst-address"], "192.168.1.132")
        self.assertEqual(db["/ip/firewall/filter"][0]["src-address"], "192.168.1.132")
        self.assertEqual(db["/user"][0]["address"], "192.168.1.131/32,192.168.1.132/32")

    def test_the_hotspots_own_name_never_goes_to_the_box(self, _box):
        """dns-name=login.wifi: the router's login form lives at http://login.wifi/login — a loop if it pointed at
        the box. The router answers it; its page hands off to the box."""
        from apps.mikrotik.models import LoginRoute
        from apps.mikrotik.services import portal_doctor
        LoginRoute.objects.create(name="login.wifi")
        mt = MikroTik.objects.create(name="Lab", host="192.168.1.120", password="pw")
        db, conn, fake = router()
        db["/ip/hotspot/profile"] = [{"id": "*2", "name": "hsprof1", "dns-name": "login.wifi"}]
        db["/ip/dns/static"] = [{"id": "*6", "name": "login.wifi", "address": "192.168.1.132",
                                 "comment": "TapTap login address"}]
        db["/ip/hotspot/walled-garden/ip"] = []
        out = []
        portal_doctor.login_names(conn, mt, lambda st, t, d="": out.append(st), True, {"bridge1"})
        self.assertEqual(db["/ip/dns/static"], [])
        self.assertEqual(out, ["ok"])


@mock.patch("apps.mikrotik.services.box_dhcp._apply_box", return_value=True)
@mock.patch("apps.mikrotik.services.box_dhcp._box_iface", return_value="enp1s0")
@mock.patch("apps.mikrotik.services.routeros.box_address", return_value="192.168.1.142")
class BoxDhcpTests(TestCase):
    """The router relays DHCP; the box hands out the hotspot's addresses; Undo puts the router's server back."""

    def _router(self):
        db, conn, fake = router()
        db["/ip/hotspot"] = [{"id": "*1", "name": "hs-server", "interface": "bridge1", "profile": "hs-profile",
                              "address-pool": "dhcp", "disabled": "false"}]
        db["/ip/address"] = [{"id": "*2", "address": "172.16.0.1/21", "interface": "bridge1"},
                             {"id": "*3", "address": "192.168.1.124/24", "interface": "ether1"}]
        db["/ip/dhcp-server"] = [{"id": "*4", "name": "dhcp1", "interface": "bridge1", "address-pool": "dhcp",
                                  "disabled": "false"}]
        db["/ip/pool"] = [{"id": "*5", "name": "dhcp", "ranges": "172.16.1.1-172.16.7.254"}]
        db["/ip/dhcp-relay"] = []
        db["/ip/firewall/filter"] = [{"id": "*6", "chain": "input", "action": "accept"}]
        db["/interface/bridge"] = [{"id": "*7", "name": "bridge1", "arp": "reply-only"}]
        return db, fake

    def test_on_and_off(self, *_):
        from apps.mikrotik.services import box_dhcp
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, fake = self._router()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            msg, p = box_dhcp.enable(mt)
        self.assertEqual((p["start"], p["end"], p["gw"], p["cidr"]), ("172.16.4.128", "172.16.7.254", "172.16.0.1",
                                                                       "172.16.0.0/21"))
        rel = db["/ip/dhcp-relay"][0]
        self.assertEqual((rel["name"], rel["interface"], rel["dhcp-server"], rel["local-address"]),
                         ("ehs-relay", "bridge1", "192.168.1.142", "172.16.0.1"))
        self.assertEqual(db["/ip/dhcp-server"][0]["disabled"], "yes")
        self.assertEqual(db["/ip/hotspot"][0]["address-pool"], "none")
        self.assertEqual(db["/interface/bridge"][0]["arp"], "enabled")
        fw = db["/ip/firewall/filter"][-1]
        self.assertEqual((fw["src-address"], fw["dst-port"], fw["place-before"]), ("192.168.1.142", "67", "*6"))

        from apps.core.services.config_builder import build_cfg
        from engine import dnsmasq
        cfg = build_cfg()
        conf = dnsmasq.render(cfg)
        self.assertIn("interface=enp1s0", conf)
        self.assertIn("172.16.4.128,172.16.7.254,255.255.248.0,1h", conf)
        self.assertIn("option:router,172.16.0.1", conf)
        self.assertIn("option:dns-server,192.168.1.142", conf)                          # the box answers DNS
        self.assertIn({"dst": "172.16.0.0/21", "gateway": "192.168.1.124", "iface": "", "metric": None},
                      cfg["static_routes"])

        mt.refresh_from_db()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            box_dhcp.disable(mt)
        self.assertEqual(db["/ip/dhcp-relay"], [])
        self.assertEqual(db["/ip/dhcp-server"][0]["disabled"], "no")
        self.assertEqual(db["/ip/hotspot"][0]["address-pool"], "dhcp")
        self.assertEqual(db["/interface/bridge"][0]["arp"], "reply-only")
        self.assertFalse([r for r in db["/ip/firewall/filter"] if r.get("comment") == box_dhcp.FW])
        mt.refresh_from_db()
        self.assertNotIn("box_dhcp", mt.setup)


class GatewayModeTests(TestCase):
    """The router only connects people: its scripts that change customers are switched off (and back on)."""

    def test_on_and_off(self):
        from apps.mikrotik.services import gateway
        mt = MikroTik.objects.create(name="K", host="192.168.1.124", password="pw")
        db, conn, fake = router()
        db["/ip/hotspot/user/profile"] = [{"id": "*2", "name": "1Day", "on-login": MIKHMON, "on-logout": ""}]
        db["/system/scheduler"] = [
            {"id": "*s1", "name": "taptap-link", "on-event": "/tool fetch …", "disabled": "false"},
            {"id": "*s2", "name": "AB12CD", "comment": "Mikhmon", "disabled": "false"},
            {"id": "*s3", "name": "ehs-follow-box", "on-event": "taptap", "disabled": "false"},
            {"id": "*s4", "name": "backup", "on-event": "/system backup save", "disabled": "false"}]
        db["/ip/hotspot/user"] = [{"id": "*u", "name": "staff1", "profile": "default"}]
        db["/system/backup"], db["/"] = [], []
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake), \
                mock.patch("apps.mikrotik.services.routeros.connect", return_value=1), \
                mock.patch("apps.mikrotik.services.takeover.bring_in", return_value={"vouchers_new": 3}), \
                mock.patch("apps.mikrotik.services.vouchers.sync"), \
                mock.patch("apps.mikrotik.services.box_dhcp.enable") as dh, \
                mock.patch("apps.mikrotik.services.portal_doctor.check", return_value=[]):
            msg, _ = gateway.on(mt)
        dh.assert_called_once()
        self.assertEqual(db["/ip/hotspot/user/profile"][0]["on-login"], "")
        self.assertEqual({s["name"]: s["disabled"] for s in db["/system/scheduler"]},
                         {"taptap-link": "yes", "AB12CD": "yes", "ehs-follow-box": "false", "backup": "false"})
        mt.refresh_from_db()
        self.assertTrue(mt.setup["gateway"]["on"])
        self.assertEqual(mt.vouchers["validate"], "box")
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            gateway.off(mt)
        self.assertEqual(db["/ip/hotspot/user/profile"][0]["on-login"], MIKHMON)
        self.assertEqual(db["/system/scheduler"][0]["disabled"], "no")
        mt.refresh_from_db()
        self.assertNotIn("gateway", mt.setup)


class LanPortPickTests(TestCase):
    """LAN networks: the port is a drop-down of the box's ports; picking the internet port makes it LAN."""

    def test_the_choices_and_the_switch(self):
        from django.contrib.auth import get_user_model
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        from apps.network import views as nv
        from apps.network.models import Network, WanLink
        WanLink.objects.create(name="uplink", iface="eth0", proto="dhcp")
        Network.objects.create(name="hs", iface="eth1", cidr="10.5.50.1/24", zone="hotspot")
        live = [{"name": "eth0", "up": True, "speed": 1000, "ipv4": ["10.10.10.2/29"], "mac": "48:4d:7e:d8:ef:2b"},
                {"name": "eth1", "up": False}]
        with mock.patch("apps.network.services.detect_interfaces", return_value=live):
            ch = {c["value"]: c for c in nv.lan_ports(None)}
        self.assertIn("becomes LAN", ch["eth0"]["label"])
        self.assertFalse(ch["eth0"]["disabled"])
        self.assertTrue(ch["eth1"]["disabled"])                                     # another network has it
        req = RequestFactory().post("/")
        req.user = get_user_model().objects.create_superuser("a", "a@x.gm", "pw")
        req.session = {}
        req._messages = FallbackStorage(req)
        nv.NetworkCrud.before_save(req, Network(name="box-link", iface="eth0", cidr="10.10.10.2/29"), True)
        self.assertFalse(WanLink.objects.get(name="uplink").enabled)


class DhcpWatchTests(TestCase):
    """Another DHCP server on the customers' network: named (MAC, maker, port, address), its devices listed, owners
    told — blocked only when the owner chose that for the router. The box and its own routers are never strangers."""

    def setUp(self):
        from apps.mikrotik.services import dhcp_watch
        p = mock.patch.object(dhcp_watch, "_box_ids", return_value=({}, {}))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(dhcp_watch, "_box_leases", return_value={})
        p.start()
        self.addCleanup(p.stop)
        from django.contrib.auth import get_user_model
        get_user_model().objects.create_superuser("owner", "o@x.gm", "pw")      # the admin who is told

    def _router(self):
        db, conn, fake = router()
        db["/ip/hotspot"] = [{"id": "*1", "name": "hs-server", "interface": "bridge-hotspot", "profile": "hs-profile"}]
        db["/ip/address"] = [{"id": "*2", "address": "172.16.0.1/16", "interface": "bridge-hotspot"}]
        db["/interface"] = [{"id": "*i1", "name": "bridge-hotspot", "mac-address": "F4:1E:57:A5:DE:40"}]
        db["/interface/bridge"] = [{"id": "*b1", "name": "bridge-hotspot", "dhcp-snooping": "false"}]
        db["/interface/bridge/port"] = [{"id": "*p1", "bridge": "bridge-hotspot", "interface": "ether2", "trusted": "yes"},
                                        {"id": "*p2", "bridge": "bridge-hotspot", "interface": "wifi1", "trusted": "no"}]
        db["/interface/bridge/filter"] = []
        db["/interface/bridge/host"] = [{"mac-address": "98:DE:D0:11:22:33", "on-interface": "ether2"}]
        db["/ip/dhcp-server/alert"] = []
        db["/ip/hotspot/host"] = [{"server": "hs-server", "address": "192.168.0.134", "mac-address": "AA:00:00:00:00:01"},
                                  {"server": "hs-server", "address": "172.16.255.248", "mac-address": "AA:00:00:00:00:02"}]
        db["/ip/arp"] = [{"interface": "bridge-hotspot", "address": "192.168.0.1", "mac-address": "98:DE:D0:11:22:33"}]
        return db, fake

    def _heard(self, db, mac="98:DE:D0:11:22:33"):
        db["/ip/dhcp-server/alert"] = [{"id": "*al", "interface": "bridge-hotspot", "unknown-server": mac}]

    def test_found_named_devices_listed_told_and_nothing_blocked(self):
        from apps.core import background
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._router()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake), \
                mock.patch.object(background, "_admins", return_value=[1]), \
                mock.patch.object(background, "notify") as told, \
                mock.patch.object(dhcp_watch, "_vendor", return_value="TP-Link"):
            r = dhcp_watch.scan(mt)
            dhcp_watch.scan(mt)                                                    # told once, not twice
        g = r["rogues"][0]
        self.assertEqual({k: g[k] for k in ("mac", "vendor", "port", "ip", "phones", "iface", "blocked", "ours")},
                         {"mac": "98:DE:D0:11:22:33", "vendor": "TP-Link", "port": "ether2", "ip": "192.168.0.1",
                          "phones": 1, "iface": "bridge-hotspot", "blocked": False, "ours": ""})
        self.assertEqual([(d["mac"], d["ip"]) for d in g["devices"]], [("AA:00:00:00:00:01", "192.168.0.134")])
        self.assertEqual(r["sources"], {"other": 1, "static": 1})
        self.assertEqual(db["/interface/bridge/filter"], [])                     # tells only, by default
        self.assertEqual(db["/interface/bridge"][0]["dhcp-snooping"], "false")
        self.assertEqual(db["/interface/bridge/port"][0]["trusted"], "yes")
        self.assertEqual(db["/ip/dhcp-server/alert"][0]["interface"], "bridge-hotspot")   # only listens
        told.assert_called_once()
        self.assertIn("ether2", told.call_args.kwargs["text"])
        self.assertIn("192.168.0.134", told.call_args.kwargs["text"])
        self.assertIn("No automatic action", told.call_args.kwargs["text"])

    def test_blocked_at_once_when_the_owner_chose_it(self):
        from apps.core import background
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._router()
        dhcp_watch.set_auto(mt, True)
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake), \
                mock.patch.object(background, "notify") as told:
            r = dhcp_watch.scan(mt)                                                # address pattern only: not blocked
            self.assertEqual(db["/interface/bridge/filter"], [])
            self.assertFalse(r["rogues"][0]["blocked"])
            self._heard(db)
            r = dhcp_watch.scan(mt)                                                # the router's alert heard it
            dhcp_watch.scan(mt)
        self.assertTrue(r["rogues"][0]["blocked"] and r["rogues"][0]["auto"])
        self.assertEqual(len(db["/interface/bridge/filter"]), 1)
        self.assertEqual(db["/interface/bridge/filter"][0]["src-mac-address"], "98:DE:D0:11:22:33/FF:FF:FF:FF:FF:FF")
        self.assertEqual(db["/interface/bridge/filter"][0]["src-port"], "67")
        self.assertIn("blocked", told.call_args.kwargs["text"])
        self.assertEqual(told.call_count, 2)                                     # found, then blocked — not again
        mt.refresh_from_db()
        self.assertTrue(mt.setup["dhcp_watch"]["auto_block"])
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            dhcp_watch.set_block(mt, "98:DE:D0:11:22:33", block=False)            # lifted by hand
        self.assertEqual(db["/interface/bridge/filter"], [])
        dhcp_watch.set_auto(mt, False)
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake), mock.patch.object(background, "notify"):
            dhcp_watch.scan(mt)
        self.assertEqual(db["/interface/bridge/filter"], [])

    def test_the_box_and_its_routers_are_ours_never_strangers(self):
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        MikroTik.objects.create(name="Gate", host="192.168.0.1", password="pw")       # the box's other MikroTik
        db, fake = self._router()
        self._heard(db, "98:DE:D0:11:22:33,0C:9D:92:00:00:01")
        db["/ip/arp"].append({"interface": "bridge-hotspot", "address": "172.31.9.9", "mac-address": "0C:9D:92:00:00:01"})
        dhcp_watch.set_auto(mt, True)
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake), \
                mock.patch.object(dhcp_watch, "_box_ids", return_value=({}, {"0C:9D:92:00:00:01": "the box (eth1)"})):
            r = dhcp_watch.scan(mt)
        self.assertEqual(r["rogues"], [])
        self.assertEqual(sorted(x["ours"] for x in r["known"]), ["the box (eth1)", "the box's router Gate"])
        self.assertEqual(db["/interface/bridge/filter"], [])                     # never blocked
        gate = next(x for x in r["known"] if x["ours"] == "the box's router Gate")
        self.assertEqual(gate["phones"], 1)                                      # 192.168.0.134 came from it

    def test_where_each_device_got_its_address(self):
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw",
                                     setup={"box_dhcp": {"on": True, "cidr": "172.16.0.0/16"}})
        MikroTik.objects.create(name="Other site", host="10.20.0.1", password="pw",
                                setup={"dhcp_watch": {"nets": ["172.16.0.0/16", "10.9.0.0/24"]}})
        db, fake = self._router()
        db["/ip/hotspot/host"] = [
            {"server": "hs-server", "address": "172.16.0.50", "mac-address": "AA:00:00:00:00:03"},   # the box (relay)
            {"server": "hs-server", "address": "169.254.3.3", "mac-address": "AA:00:00:00:00:04"},   # nobody answered
            {"server": "hs-server", "address": "10.9.0.7", "mac-address": "AA:00:00:00:00:05"},      # the other site
            {"server": "other", "address": "192.168.9.9", "mac-address": "AA:00:00:00:00:06"}]       # another hotspot
        db["/ip/hotspot"].append({"id": "*9", "name": "other", "interface": "wlan9", "disabled": "true"})
        db["/ip/arp"] = []
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
        self.assertEqual(r["sources"], {"box": 1, "none": 1, "friend": 1})
        mt.box_dhcp = None
        mt.setup = {}
        mt.save()
        db["/ip/dhcp-server/lease"] = [{"mac-address": "AA:00:00:00:00:03", "address": "172.16.0.50", "server": "dhcp1"}]
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
        self.assertEqual(r["sources"]["router"], 1)              # its own lease, before any other router's networks

    def test_devices_without_an_address_are_not_dhcp_servers(self):
        """TapTap K, 18 Dec 2026: phones that got no answer gave themselves 169.254.x.x — each was reported as
        "another DHCP server" and blocked. A 169.254 address is the opposite: nobody answered."""
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._router()
        db["/ip/hotspot/host"] = [{"server": "hs-server", "address": "169.254.243.20", "mac-address": "AA:00:00:00:00:09"}]
        db["/ip/arp"] = [{"interface": "bridge-hotspot", "address": "169.254.243.97", "mac-address": "10:5A:95:ED:B2:B4"}]
        db["/interface/bridge/host"] = [{"mac-address": "10:5A:95:ED:B2:B4", "on-interface": "ether2"}]
        db["/interface/bridge/filter"] = [{"id": "*f1", "src-mac-address": "10:5A:95:ED:B2:B4/FF:FF:FF:FF:FF:FF",
                                           "comment": dhcp_watch.FILTER + " on ether2"}]
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
        self.assertEqual(r["rogues"], [])
        self.assertEqual(r["filters"], ["10:5A:95:ED:B2:B4"])                     # an old block is listed to lift

    def test_a_clean_network(self):
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._router()
        db["/ip/hotspot/host"], db["/ip/arp"], db["/interface/bridge/host"] = [], [], []
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
            self.assertEqual((r["rogues"], r["guarded"]), ([], []))
            db["/interface/bridge"][0]["dhcp-snooping"] = "yes"
            self.assertEqual(dhcp_watch.scan(mt)["guarded"], ["bridge-hotspot"])


class DhcpWatchOwnNetworksTests(DhcpWatchTests):
    def test_phones_the_routers_own_dhcp_served_are_not_another_server(self):
        """TapTap K: the hotspot bridge had 10.5.50.1/24 first and the router's DHCP handed out 172.16.x.x — every
        phone counted as another server's customer."""
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._router()
        db["/ip/address"] = [{"id": "*1", "address": "10.5.50.1/24", "interface": "bridge-hotspot"}]
        db["/ip/dhcp-server"] = [{"id": "*d", "name": "dhcp1", "interface": "bridge-hotspot", "address-pool": "pool1"}]
        db["/ip/pool"] = [{"id": "*p", "name": "pool1", "ranges": "172.16.0.10-172.16.7.250"}]
        db["/ip/dhcp-server/network"] = [{"id": "*n", "address": "172.16.0.0/21", "gateway": "172.16.0.1"}]
        db["/ip/dhcp-server/lease"] = [{"mac-address": "AA:00:00:00:00:02", "address": "172.16.2.29", "server": "dhcp1"}]
        db["/ip/hotspot/host"] = [{"server": "hs-server", "address": "172.16.2.29", "mac-address": "AA:00:00:00:00:02"}]
        db["/ip/arp"] = [{"interface": "bridge-hotspot", "address": "172.16.2.29", "mac-address": "AA:00:00:00:00:02"}]
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
        self.assertEqual(r["rogues"], [])
        self.assertEqual(r["sources"], {"router": 1})
        mt.refresh_from_db()
        self.assertIn("172.16.0.0/21", mt.setup["dhcp_watch"]["nets"])


class DhcpWatchProofTests(DhcpWatchTests):
    def _pc(self):
        db, fake = self._router()
        db["/ip/address"] = [{"id": "*2", "address": "172.16.0.1/16", "interface": "bridge-hotspot"}]
        db["/ip/hotspot/host"] = []
        db["/ip/dhcp-server/alert"] = [{"id": "*al", "interface": "bridge-hotspot", "unknown-server": "D0:3C:1F:2F:A7:CE"}]
        db["/ip/arp"] = [{"interface": "bridge-hotspot", "address": "172.16.1.148", "mac-address": "D0:3C:1F:2F:A7:CE"}]
        db["/interface/bridge/host"] = [{"mac-address": "D0:3C:1F:2F:A7:CE", "on-interface": "ether2"}]
        db["/interface/bridge/filter"] = []
        return db, fake

    def test_a_pc_with_the_routers_own_address_is_reported_not_blocked(self):
        """TapTap K, 18 Dec 2026: an Intel PC at 172.16.1.148, no phone with its addresses, was blocked."""
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        db, fake = self._pc()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = dhcp_watch.scan(mt)
        self.assertEqual(len(r["rogues"]), 1)
        self.assertFalse(r["rogues"][0]["blocked"])
        self.assertEqual(db["/interface/bridge/filter"], [])

    def test_not_a_dhcp_server_is_never_reported_again(self):
        from apps.mikrotik.services import dhcp_watch
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw", mode="monitor")
        db, fake = self._pc()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            dhcp_watch.trust(mt, "d0:3c:1f:2f:a7:ce")
            self.assertEqual(db["/interface/bridge/filter"], [])            # also on Watch only
            mt.refresh_from_db()
            r = dhcp_watch.scan(mt, fix=False)
        self.assertEqual(r["rogues"], [])
        mt.refresh_from_db()
        self.assertEqual(mt.setup["dhcp_watch"]["trusted"], ["D0:3C:1F:2F:A7:CE"])

    def test_the_page_marks_it_and_keeps_the_owners_choice(self):
        from apps.core.models import Module
        from apps.core.modules import invalidate
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw",
                                     setup={"dhcp_watch": {"at": "2026-12-18T17:16", "filters": [], "rogues": [
                                         {"mac": "D0:3C:1F:2F:A7:CE", "vendor": "Intel Corporate", "port": "ether2",
                                          "ip": "172.16.1.148", "phones": 2, "iface": "bridge-hotspot", "heard": True,
                                          "devices": [{"mac": "AA:00:00:00:00:07", "ip": "192.168.1.20", "name": "Awa-phone",
                                                       "vendor": "", "logged_in": False}]}],
                                         "sources": {"other": 2, "router": 9}}})
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.get(username="owner"))
        page = self.client.get("/mikrotik/dhcp-watch/")
        self.assertContains(page, "Not a DHCP server")
        self.assertContains(page, "Awa-phone")                                    # the devices it gave addresses to
        self.assertContains(page, "another DHCP server · 2")
        self.assertContains(page, "Tells only")
        r = self.client.post("/mikrotik/dhcp-watch/", {"pk": mt.pk, "action": "auto_on"}, follow=True)
        self.assertContains(r, "Blocks automatically")
        mt.refresh_from_db()
        self.assertTrue(mt.setup["dhcp_watch"]["auto_block"])
        self.client.post("/mikrotik/dhcp-watch/", {"pk": "all", "action": "auto_off"})
        mt.refresh_from_db()
        self.assertFalse(mt.setup["dhcp_watch"]["auto_block"])
        db, fake = self._pc()
        with mock.patch("apps.mikrotik.services.routeros.api", side_effect=fake):
            r = self.client.post("/mikrotik/dhcp-watch/", {"pk": mt.pk, "mac": "D0:3C:1F:2F:A7:CE", "action": "trust"},
                                 follow=True)
        self.assertContains(r, "marked not a DHCP server")                       # no error (audit() clash)
        self.assertNotContains(r, "multiple values")
        self.assertContains(self.client.get(f"/mikrotik/{mt.pk}/protect/"), f"/mikrotik/dhcp-watch/#dw-{mt.pk}")
        mt.refresh_from_db()
        self.assertEqual(mt.setup["dhcp_watch"]["rogues"], [])
        self.assertContains(self.client.get("/mikrotik/dhcp-watch/"), "Watch again")
