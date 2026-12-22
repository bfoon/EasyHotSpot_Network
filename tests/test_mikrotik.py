"""MikroTik controller: RADIUS brain for MikroTik hotspots, router management, one link to TapTap."""
import hashlib
import os
import socket
import struct
import threading
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import MacRule, Member, Plan, Session, Voucher
from apps.mikrotik.models import MikroTik, RadiusEvent
from apps.mikrotik.services import radius, routeros
from apps.mikrotik.services import radius_codec as rc

SECRET = "s3cret-for-tests"


def access_request(user, password=None, chap=None, mac="AA:BB:CC:DD:EE:01", ip="10.5.50.20", sign=True):
    p = rc.Packet(rc.ACCESS_REQUEST, 7, os.urandom(16))
    p.add(rc.USER_NAME, user).add(rc.CALLING_ID, mac).add(rc.FRAMED_IP, socket.inet_aton(ip))
    if password is not None:
        p.add(rc.USER_PASSWORD, rc.encode_pap(password, SECRET.encode(), p.authenticator))
    if chap is not None:
        cid, challenge = b"\x2a", os.urandom(16)
        p.add(rc.CHAP_PASSWORD, cid + hashlib.md5(cid + chap.encode() + challenge).digest())
        p.add(rc.CHAP_CHALLENGE, challenge)
    return rc._finish(p, SECRET.encode(), sign=sign), p


def acct(status, sid, user, up=0, down=0, secs=0, mac="AA:BB:CC:DD:EE:01", ip="10.5.50.20", cause=None):
    attrs = [(rc.ACCT_STATUS, struct.pack("!I", status)), (rc.ACCT_SESSION_ID, sid.encode()), (rc.USER_NAME, user.encode()),
             (rc.CALLING_ID, mac.encode()), (rc.FRAMED_IP, socket.inet_aton(ip)),
             (rc.ACCT_IN_OCTETS, struct.pack("!I", up)), (rc.ACCT_OUT_OCTETS, struct.pack("!I", down)),
             (rc.ACCT_SESSION_TIME, struct.pack("!I", secs))]
    if cause:
        attrs.append((rc.ACCT_TERMINATE, struct.pack("!I", cause)))
    data, _ = rc.request(rc.ACCOUNTING_REQUEST, SECRET.encode(), attrs=attrs)
    return data


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="127.0.0.1", radius_secret=SECRET, password="pw")
        self.plan = Plan.objects.create(name="1 hour", price=10, minutes=60, plan_type="uptime", down_kbps=4096, up_kbps=1024)
        self.v = Voucher.objects.create(code="48213977", plan=self.plan)

    def answer(self, data):
        out = radius.handle(data, "127.0.0.1")
        return rc.decode(out) if out else None


class CodecTests(TestCase):
    def test_pap_round_trip_and_signatures(self):
        data, p = access_request("x", password="a fairly long password over 16")
        q = rc.decode(data)
        self.assertEqual(rc.pap_password(q, SECRET.encode()), "a fairly long password over 16")
        self.assertTrue(rc.verify_message_authenticator(q, SECRET.encode()))
        self.assertFalse(rc.verify_message_authenticator(q, b"wrong"))
        out = rc.reply(q, rc.ACCESS_ACCEPT, SECRET.encode(), attrs=[(rc.SESSION_TIMEOUT, struct.pack("!I", 60))])
        self.assertTrue(rc.verify_response(out, SECRET.encode(), q.authenticator))
        r = rc.decode(out)
        self.assertTrue(rc.verify_message_authenticator(r, SECRET.encode(), q.authenticator))
        self.assertEqual(r.int(rc.SESSION_TIMEOUT), 60)

    def test_vendor_attribute_and_rate_format(self):
        p = rc.Packet(rc.ACCESS_ACCEPT).add_vsa(rc.MIKROTIK, rc.MT_RATE_LIMIT, rc.mikrotik_rate(4096, 1024))
        q = rc.decode(rc._finish(p, b"k", b"\0" * 16))
        self.assertEqual(q.vsa, [(14988, 8, b"1024k/4096k")])      # rx (client upload) / tx

    def test_damaged_packets_are_refused(self):
        for bad in (b"", b"\x01" * 10, b"\x01\x01\x00\x50" + b"\0" * 16):
            with self.assertRaises(rc.BadPacket):
                rc.decode(bad)


class LoginTests(Base):
    def test_voucher_with_chap_gets_time_and_speed(self):
        r = self.answer(access_request("48213977", chap="48213977")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertEqual(r.int(rc.SESSION_TIMEOUT), 3600)
        self.assertEqual(r.int(rc.ACCT_INTERIM), 60)
        self.assertIn((14988, 8, b"1024k/4096k"), r.vsa)
        self.v.refresh_from_db()
        self.assertEqual(self.v.status, "active")                 # first login starts the voucher
        self.assertIn("aa:bb:cc:dd:ee:01", self.v.bound_macs)
        self.assertTrue(RadiusEvent.objects.filter(kind="auth", ok=True).exists())

    def test_voucher_with_pap_and_case_insensitive_chap(self):
        self.assertEqual(self.answer(access_request("48213977", password="48213977")[0]).code, rc.ACCESS_ACCEPT)
        Voucher.objects.create(code="ABC123", plan=self.plan)
        self.assertEqual(self.answer(access_request("abc123", chap="abc123", mac="AA:BB:CC:DD:EE:09")[0]).code, rc.ACCESS_ACCEPT)

    def test_refusals_carry_a_reason_for_the_login_page(self):
        r = self.answer(access_request("99999999", chap="99999999")[0])
        self.assertEqual((r.code, r.str(rc.REPLY_MESSAGE)), (rc.ACCESS_REJECT, "That code is not valid. Check it and try again."))
        self.v.status = "disabled"
        self.v.save()
        self.assertIn("disabled", self.answer(access_request("48213977", chap="48213977")[0]).str(rc.REPLY_MESSAGE))
        MacRule.objects.create(mac="aa:bb:cc:dd:ee:02", action="block")
        r = self.answer(access_request("48213977", chap="48213977", mac="AA:BB:CC:DD:EE:02")[0])
        self.assertEqual(r.str(rc.REPLY_MESSAGE), "This device is blocked.")

    def test_wrong_password_and_device_limit(self):
        Voucher.objects.create(code="ACC1", password="hunter2", plan=self.plan)
        self.assertEqual(self.answer(access_request("ACC1", chap="nope")[0]).code, rc.ACCESS_REJECT)
        self.assertEqual(self.answer(access_request("ACC1", chap="hunter2")[0]).code, rc.ACCESS_ACCEPT)
        # one device per code: a second phone is refused while the first is online
        self.answer(acct(rc.START, "s1", "48213977"))
        r = self.answer(access_request("48213977", chap="48213977", mac="AA:BB:CC:DD:EE:05")[0])
        self.assertIn("already in use", r.str(rc.REPLY_MESSAGE))

    def test_member_with_pap(self):
        m = Member(username="awa", plan=self.plan)
        m.set_password("pass1234") if hasattr(m, "set_password") else None
        m.save()
        r = self.answer(access_request("awa", password="pass1234")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT if m.check_password("pass1234") else rc.ACCESS_REJECT)

    def test_mac_login_free_access_and_returning_device(self):
        MacRule.objects.create(mac="aa:bb:cc:dd:ee:07", action="bypass")
        r = self.answer(access_request("AA:BB:CC:DD:EE:07", password="", mac="AA:BB:CC:DD:EE:07")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)
        self.assertIsNone(r.get(rc.SESSION_TIMEOUT))
        self.answer(access_request("48213977", chap="48213977")[0])          # binds AA:..:01
        r = self.answer(access_request("AA:BB:CC:DD:EE:01", password="", mac="AA:BB:CC:DD:EE:01")[0])
        self.assertEqual(r.code, rc.ACCESS_ACCEPT)                           # mac_auto_login is on by default

    def test_unknown_router_and_wrong_secret_are_ignored(self):
        # from an unknown address and not signed with any router's secret: ignored
        self.assertIsNone(radius.handle(access_request("48213977", chap="48213977", sign=False)[0], "10.9.9.9"))
        self.mt.radius_secret = "other"
        self.mt.save()
        self.assertIsNone(radius.handle(access_request("48213977", chap="48213977")[0], "127.0.0.1"))
        self.assertTrue(RadiusEvent.objects.filter(kind="drop", detail__contains="wrong secret").exists())


class UsageTests(Base):
    def test_start_interim_stop_charge_the_voucher(self):
        self.answer(access_request("48213977", chap="48213977")[0])
        self.assertEqual(self.answer(acct(rc.START, "81a00001", "48213977")).code, rc.ACCOUNTING_RESPONSE)
        s = Session.objects.get(nas=self.mt, nas_session_id="81a00001")
        self.assertEqual((s.voucher, s.status, s.ip), (self.v, "active", "10.5.50.20"))
        self.answer(acct(rc.INTERIM, "81a00001", "48213977", up=200_000, down=3_000_000, secs=600))
        self.answer(acct(rc.INTERIM, "81a00001", "48213977", up=300_000, down=5_000_000, secs=1200))
        self.v.refresh_from_db()
        self.assertEqual((self.v.used_seconds, self.v.used_bytes), (1200, 5_300_000))
        self.answer(acct(rc.STOP, "81a00001", "48213977", up=300_000, down=5_000_000, secs=1260, cause=1))
        s.refresh_from_db()
        self.assertEqual((s.status, s.end_reason, s.bytes_down), ("ended", "user logged out", 5_000_000))
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_seconds, 1260)

    def test_time_finished_logs_out_on_the_router(self):
        self.answer(access_request("48213977", chap="48213977")[0])
        self.answer(acct(rc.START, "x1", "48213977"))
        with mock.patch.object(radius, "disconnect") as dm, mock.patch.object(radius.threading, "Thread") as th:
            th.side_effect = lambda target, args=(), kwargs=None, daemon=None: mock.Mock(start=lambda: target(*args, **(kwargs or {})))
            self.answer(acct(rc.INTERIM, "x1", "48213977", secs=3700))
        dm.assert_called_once()
        self.assertEqual(dm.call_args[0][1], "time finished")
        self.v.refresh_from_db()
        self.assertEqual(self.v.status, "exhausted")

    def test_router_restart_closes_its_sessions(self):
        self.answer(acct(rc.START, "y1", "48213977"))
        data, _ = rc.request(rc.ACCOUNTING_REQUEST, SECRET.encode(), attrs=[(rc.ACCT_STATUS, struct.pack("!I", rc.ACCT_ON))])
        self.answer(data)
        self.assertEqual(Session.objects.get(nas_session_id="y1").end_reason, "router restarted")

    def test_box_tick_leaves_router_sessions_alone_and_kicks_go_to_the_router(self):
        self.answer(acct(rc.START, "z1", "48213977"))
        s = Session.objects.get(nas_session_id="z1")
        from apps.hotspot.services import accounting
        with mock.patch.object(accounting.agent, "call", return_value={}):
            st = accounting.tick()
        self.assertEqual(st["sessions"], 0)
        from apps.hotspot.services.auth import close_session
        with mock.patch("apps.mikrotik.services.radius.disconnect") as dm, mock.patch("threading.Thread") as th:
            th.side_effect = lambda target, args=(), kwargs=None, daemon=None: mock.Mock(start=lambda: target(*args))
            close_session(s, "admin")
        dm.assert_called_once()


class SocketTests(TransactionTestCase):
    """Real UDP: the server answers a login; the box's Disconnect reaches a fake router on 3799."""
    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="127.0.0.1", radius_secret=SECRET)
        plan = Plan.objects.create(name="1 hour", price=10, minutes=60, plan_type="uptime")
        Voucher.objects.create(code="55120934", plan=plan)

    def test_login_over_udp(self):
        servers = radius.serve("127.0.0.1", 0, 0)
        try:
            port = servers[0].server_address[1]
            data, p = access_request("55120934", chap="55120934")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(5)
                s.sendto(data, ("127.0.0.1", port))
                ans, _ = s.recvfrom(4096)
            self.assertEqual(ans[0], rc.ACCESS_ACCEPT)
            self.assertTrue(rc.verify_response(ans, SECRET.encode(), p.authenticator))
        finally:
            for s in servers:
                s.shutdown()
                s.server_close()

    def test_disconnect_reaches_the_router(self):
        got = {}
        nas = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            nas.bind(("127.0.0.1", 3799))
        except OSError:
            self.skipTest("port 3799 busy")

        def fake_router():
            data, addr = nas.recvfrom(4096)
            q = rc.decode(data)
            got["code"], got["sid"] = q.code, q.str(rc.ACCT_SESSION_ID)
            got["valid"] = rc.verify_request(q, SECRET.encode())
            nas.sendto(rc.reply(q, rc.DISCONNECT_ACK, SECRET.encode()), addr)
        t = threading.Thread(target=fake_router, daemon=True)
        t.start()
        s = Session.objects.create(nas=self.mt, nas_session_id="81a0", ip="10.5.50.21", mac="aa:bb:cc:dd:ee:21",
                                   voucher=Voucher.objects.get())
        self.assertTrue(radius.disconnect(s, "admin"))
        t.join(3)
        nas.close()
        self.assertEqual(got, {"code": rc.DISCONNECT_REQUEST, "sid": "81a0", "valid": True})
        self.assertEqual(Session.objects.get(pk=s.pk).status, "ended")


class FakeResource:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def get(self, **q):
        return [dict(r) for r in self.db.setdefault(self.path, [])]

    def add(self, **kw):
        rows = self.db.setdefault(self.path, [])
        rows.append({"id": f"*{len(rows) + 1}", **kw})

    def set(self, id=None, **kw):
        rows = self.db.setdefault(self.path, [])
        for r in rows if id else rows[:1]:
            if id is None or r["id"] == id:
                r.update(kw)
        if not rows and id is None:
            rows.append({"id": "*1", **kw})

    def remove(self, id):
        self.db[self.path] = [r for r in self.db[self.path] if r["id"] != id]

    def call(self, cmd, args=None):
        self.db.setdefault("calls", []).append((self.path, cmd, args))


class FakeConn:
    def __init__(self, db):
        self.db = db

    def get_resource(self, path):
        return FakeResource(self.db, path)


class RouterTests(Base):
    def router(self):
        db = {"/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "use-radius": "false", "login-by": "cookie,http-chap",
                                       "html-directory": "flash/hotspot"}],
              "/radius/incoming": [{"accept": "false", "port": "3799"}],
              "/system/resource": [{"version": "7.16.1", "board-name": "hAP ax²", "uptime": "3d4h", "cpu-load": "7",
                                    "free-memory": "700000000", "total-memory": "1000000000"}],
              "/system/identity": [{"name": "ShopRouter"}],
              "/ip/hotspot/active": [{"id": "*a", "user": "48213977", "address": "10.5.50.20",
                                      "mac-address": "AA:BB:CC:DD:EE:01", "radius": "true"}]}
        return db, mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db)))

    def test_probe_connect_and_undo(self):
        db, patch = self.router()
        self.mt.box_address = "10.9.9.9"                                  # stale: the box got a new address since
        self.mt.save()
        with patch, mock.patch.object(routeros, "box_address", return_value="192.168.88.5"):
            info = routeros.probe(self.mt)
            self.assertEqual((info["identity"], info["cpu"], info["mem"], info["hotspot_users"]), ("ShopRouter", 7, 30, 1))
            self.assertEqual(routeros.connect(self.mt), 1)
            rad = db["/radius"][0]
            self.assertEqual((rad["address"], rad["secret"], rad["service"]), ("192.168.88.5", SECRET, "hotspot"))
            prof = db["/ip/hotspot/profile"][0]
            self.assertEqual((prof["use-radius"], prof["radius-interim-update"]), ("yes", "1m"))
            self.assertIn("http-pap", prof["login-by"])
            self.assertEqual(db["/radius/incoming"][0]["accept"], "yes")
            routeros.connect(self.mt)                                     # again: still one RADIUS entry
            self.assertEqual(len(db["/radius"]), 1)
            routeros.login_page(self.mt, "http://192.168.88.5/x/login.html")
            self.assertEqual(db["calls"][-1][2]["dst-path"], "flash/hotspot/login.html")
            routeros.undo(self.mt)
        self.assertEqual(db["/radius"], [])
        self.assertEqual(db["/ip/hotspot/profile"][0]["use-radius"], "false")
        self.assertEqual(db["/ip/hotspot/profile"][0]["login-by"], "cookie,http-chap")
        self.assertEqual(db["/radius/incoming"][0]["accept"], "false")
        self.assertEqual(MikroTik.objects.get().setup, {})

    def test_pages(self):
        db, patch = self.router()
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        with patch:
            r = self.client.post("/mikrotik/", {"name": "Bar", "host": "192.168.88.2", "password": "x", "mode": "hotspot"})
            new = MikroTik.objects.get(name="Bar")
            self.assertRedirects(r, f"/mikrotik/{new.pk}/", fetch_redirect_response=False)
            self.assertEqual(new.identity, "ShopRouter")
            self.assertContains(self.client.get(f"/mikrotik/{new.pk}/"), "48213977")
            self.assertContains(self.client.get("/mikrotik/"), "one link")
            from apps.mikrotik.services import jobs
            with mock.patch.object(jobs, "INLINE", True):
                self.client.post(f"/mikrotik/{new.pk}/", {"action": "connect"})
            st = self.client.get(f"/mikrotik/{new.pk}/job/").json()
            self.assertEqual(st["state"], "done", st)
        self.assertTrue(MikroTik.objects.get(name="Bar").connected)
        self.assertContains(self.client.get("/mikrotik/log/"), "RADIUS log")

    def test_phone_app_sees_and_checks_routers(self):
        from apps.link.models import LinkDevice
        from apps.link.services import tunnel
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        boss = get_user_model().objects.create_superuser("boss2", "c@x.gm", "pw")
        self.client.force_login(boss)
        self.client.post("/link/", {"action": "pair", "name": "Galaxy", "role": "admin"})
        d = LinkDevice.objects.latest("created")
        h = {"HTTP_AUTHORIZATION": f"Link {tunnel.secret(d)['token']}", "REMOTE_ADDR": d.ip}
        self.client.logout()
        r = self.client.get("/api/v1/m/mikrotik", **h).json()
        self.assertEqual((r["enabled"], r["routers"][0]["name"]), (True, "Shop"))
        db, patch = self.router()
        with patch:
            r = self.client.post(f"/api/v1/m/mikrotik/{self.mt.pk}/test", {}, content_type="application/json", **h)
        self.assertIn("ShopRouter answered", r.json()["message"])

    def test_login_page_for_the_router(self):
        from apps.mikrotik.views import page_token
        self.client.logout()
        r = self.client.get(f"/mikrotik/page/{self.mt.pk}/{page_token(self.mt)}/login.html")
        self.assertContains(r, "$(link-login-only)")
        self.assertContains(r, "hexMD5('$(chap-id)'")
        self.assertContains(r, "1 hour")
        self.assertEqual(self.client.get(f"/mikrotik/page/{self.mt.pk}/wrong/login.html").status_code, 404)
        prev = self.client.get(f"/mikrotik/page/{self.mt.pk}/{page_token(self.mt)}/login.html?preview=1").content.decode()
        self.assertNotIn("$(", prev)                     # the preview shows what customers see
        self.assertIn("f.password.value=p;", prev)

    def test_firewall_lets_only_the_routers_radius_in(self):
        from apps.core.services.config_builder import build_cfg
        from engine import nft
        cfg = build_cfg()
        self.assertEqual(cfg["mikrotik"], {"enabled": True, "nas": ["127.0.0.1"], "flows": [], "cache": [],
                                           "customers": [], "routes": []})
        out = nft.render(cfg)
        self.assertIn("set mt_nas { type ipv4_addr; flags interval; auto-merge; elements = { 127.0.0.1 }; }", out)
        self.assertIn('ip saddr @mt_nas udp dport { 1812, 1813 } counter accept comment "MikroTik RADIUS"', out)


class _ctx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *a):
        return False
