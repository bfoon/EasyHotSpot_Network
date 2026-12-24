"""Devices › TP-Link fleet (apps/devices/services/tplink/): the scan behind the MikroTiks, the routers' web API login,
the inventory, Wi-Fi on/off, restart, the forward on the MikroTik, health, the pages and `ehs tplink`."""
import contextlib
import hashlib
import io
import json
import sys
import types
from unittest import mock
from urllib.parse import parse_qs, urlparse

import requests
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase

from apps.devices.models import TPLinkFleet, TPLinkRouter
from apps.devices.services.tplink import fleet, guard, lib, luci, relay, scan
from apps.mikrotik.models import MikroTik

from .test_mikrotik import FakeConn, FakeResource

PW = "fleet-pass-1"


def _key():
    k = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    n = k.public_key().public_numbers()
    return k, format(n.n, "x"), format(n.e, "x")


KEY1, KEY2 = _key(), _key()


class FakeArcher:
    """An Archer's web API, the way its page talks to it (keys, auth, signed AES login, encrypted requests)."""

    def __init__(self, password=PW, model="Archer C6", firmware="1.1.4 Build 20230616 rel.38535(4555)",
                 title="Opening...", locale_model=True, mac="50-C7-BF-11-22-33"):
        self.password, self.model, self.firmware, self.title = password, model, firmware, title
        self.mac = mac                                   # its WAN MAC, as its status says it
        self.locale_model = locale_model
        self.seq = 4321
        self.stok = ""
        self.aes = None
        self.logins = self.reboots = 0
        self.failures, self.max_tries = 0, 10          # it counts wrong passwords and locks at ten, as Archers do
        self.key_reads = []
        self.state = {"wireless_2g_enable": "on", "wireless_5g_enable": "on", "guest_2g_enable": "on",
                      "guest_5g_enable": "off", "wireless_2g_ssid": "Shop WiFi", "wireless_5g_ssid": "Shop WiFi 5G"}

    def power_cycle(self):
        self.failures, self.stok = 0, ""

    def page(self):
        return f"<html><head><title>{self.title}</title></head><body><script src='/webpages/js/su.js'></script>" \
               "<!-- TP-LINK --></body></html>"

    def _sign_ok(self, sign, data, login):
        k = 128 * 2                                          # 1024-bit key: 128 bytes a piece, as hex
        text = b"".join(KEY2[0].decrypt(bytes.fromhex(sign[i:i + k]), padding.PKCS1v15())
                        for i in range(0, len(sign), k)).decode()
        parts = dict(x.split("=", 1) for x in text.split("&"))
        assert int(parts["s"]) == self.seq + len(data), "seq"
        if not login:
            assert parts["h"] == hashlib.md5(("admin" + self.password).encode()).hexdigest(), "hash"
        if login:
            self.aes = luci.AES(parts["k"], parts["i"])
        return parts

    def handle(self, method, url, body):
        u = urlparse(url)
        path, form = u.path, parse_qs(u.query).get("form", [""])[-1]
        if method == "GET":
            return 200, self.page()
        if path.endswith(";stok=/login") and form in ("keys", "auth"):
            self.key_reads.append((form, parse_qs(u.query).get("operation", [""])[-1] or parse_qs(body).get("operation", [""])[-1]))
        if path.endswith(";stok=/login") and form == "keys":
            return 200, {"success": True, "data": {"password": [KEY1[1], KEY1[2]], "mode": "router"}}
        if path.endswith(";stok=/login") and form == "auth":
            return 200, {"success": True, "data": {"key": [KEY2[1], KEY2[2]], "seq": self.seq}}
        if path.endswith(";stok=/locale"):
            return 200, {"success": True, "data": {"locale": "en_US", **({"model": self.model} if self.locale_model else {})}}
        q = parse_qs(body)
        sign, data = q["sign"][0], q["data"][0]
        if path.endswith(";stok=/login") and form == "login":
            self._sign_ok(sign, data, True)
            plain = parse_qs(self.aes.decrypt(data))
            pw = KEY1[0].decrypt(bytes.fromhex(plain["password"][0]), padding.PKCS1v15()).decode()
            self.logins += 1
            if self.failures >= self.max_tries:
                return 200, {"data": self.aes.encrypt(json.dumps(
                    {"success": False, "errorcode": "exceeded max attempts",
                     "data": {"attemptsAllowed": 0, "failureCount": self.failures}}))}
            if pw != self.password:
                self.failures += 1
                code = "exceeded max attempts" if self.failures >= self.max_tries else "login failed"
                return 200, {"data": self.aes.encrypt(json.dumps(
                    {"success": False, "errorcode": code,
                     "data": {"failureCount": self.failures, "attemptsAllowed": self.max_tries - self.failures}}))}
            self.failures = 0
            self.stok = "st0k" + str(self.logins)
            return 200, {"data": self.aes.encrypt(json.dumps({"success": True, "data": {"stok": self.stok}}))}
        if f";stok={self.stok}/" not in path or not self.stok:
            return 403, {"success": False}
        self._sign_ok(sign, data, False)
        plain = parse_qs(self.aes.decrypt(data))
        res = None
        if path.endswith("/admin/firmware") and form == "upgrade":
            res = {"model": self.model, "hardware_version": f"{self.model} v3.20", "firmware_version": self.firmware}
        elif path.endswith("/admin/status") and form == "all":
            res = {**self.state, "wan_ipv4_ipaddr": "172.16.2.3", "lan_ipv4_ipaddr": "192.168.0.1",
                   "wan_macaddr": self.mac, "cpu_usage": 0.12, "mem_usage": 0.4,
                   "access_devices_wired": [{"macaddr": "AA-BB-CC-00-00-01", "ipaddr": "192.168.0.100", "hostname": "pos"}],
                   "access_devices_wireless_host": [{"macaddr": "AA-BB-CC-00-00-02", "ipaddr": "192.168.0.101",
                                                     "hostname": "Fatou-phone"}],
                   "access_devices_wireless_guest": []}
        elif path.endswith("/admin/dhcps") and form == "client":
            res = []
        elif path.endswith("/admin/wireless"):
            for k, v in plain.items():
                if k == "enable":                            # one band, as its page sends it: ?form=guest_2g
                    self.state[f"{form}_enable"] = v[0]
                elif k.endswith("_enable"):
                    self.state[k] = v[0]
            res = {}
        elif path.endswith("/admin/system") and form == "reboot":
            self.reboots += 1
            res = {}
        elif path.endswith("/admin/system") and form == "logout":
            self.stok = ""
            res = {}
        if res is None:
            return 404, {"success": False}
        return 200, {"data": self.aes.encrypt(json.dumps({"success": True, "data": res}))}


class Web(requests.adapters.BaseAdapter):
    """requests → the fake routers, by host:port; anything else does not answer."""

    def __init__(self, hosts):
        super().__init__()
        self.hosts = hosts

    def send(self, request, **kw):
        u = urlparse(request.url)
        dev = self.hosts.get(u.netloc) or self.hosts.get(u.hostname)
        if dev is None or (u.scheme == "https" and not getattr(dev, "https", False)):
            raise requests.ConnectionError("timed out")
        body = request.body.decode() if isinstance(request.body, bytes) else (request.body or "")
        if not isinstance(dev, FakeArcher):
            status, out = 200, dev
        else:
            status, out = dev.handle(request.method, request.url, body)
        r = requests.Response()
        r.status_code, r.url, r.request = status, request.url, request
        r._content = (json.dumps(out) if isinstance(out, (dict, list)) else out).encode()
        r.encoding = "utf-8"
        return r

    def close(self):
        pass


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.k = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="x")
        self.db = {
            "/ip/arp": [{"id": "*a1", "address": "172.16.2.3", "mac-address": "50:C7:BF:11:22:33", "interface": "bridge"},
                        {"id": "*a2", "address": "172.16.2.9", "mac-address": "AC:37:43:00:00:09", "interface": "bridge"},
                        {"id": "*a3", "address": "172.16.2.20", "mac-address": "14:CC:20:AA:BB:CC", "interface": "bridge"}],
            "/ip/dhcp-server/lease": [{"id": "*l1", "address": "172.16.2.3", "mac-address": "50:C7:BF:11:22:33",
                                       "host-name": "Archer_C6", "status": "bound"},
                                      {"id": "*l2", "address": "172.16.2.30", "mac-address": "02:00:00:00:00:30",
                                       "host-name": "TL-WR841N", "status": "bound"}],
            "/ip/hotspot/host": [],
            "/ip/firewall/nat": [], "/ip/firewall/address-list": [],
        }
        self.archer = FakeArcher()
        self.hosts = {"172.16.2.3": self.archer, "172.16.2.20": "<html><title>Hikvision</title></html>"}
        web = Web(self.hosts)
        p1 = mock.patch.object(requests.Session, "get_adapter", lambda s, url: web)
        conn = FakeConn(self.db)

        @contextlib.contextmanager
        def api(mt, timeout=8):
            yield conn
        p2 = mock.patch("apps.mikrotik.services.routeros.api", api)
        p3 = mock.patch("apps.mikrotik.services.routeros.box_address", lambda mt: "10.10.10.2")
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

    def fleet_password(self, pw=PW):
        f = TPLinkFleet.get()
        f.password = pw
        f.save()


class TheCryptography(TestCase):
    def test_rsa_and_aes_as_the_page_does_them(self):
        ct = luci.rsa_hex(b"secret", KEY1[1], KEY1[2])
        self.assertEqual(len(ct), 256)
        self.assertEqual(KEY1[0].decrypt(bytes.fromhex(ct), padding.PKCS1v15()), b"secret")
        long = "k=1234567890123456&i=6543210987654321&h=" + "a" * 32 + "&s=99999" + "x" * 80
        hexes = luci.rsa_chunks(long, KEY2[1], KEY2[2])
        self.assertEqual(len(hexes) % 256, 0)
        back = b"".join(KEY2[0].decrypt(bytes.fromhex(hexes[i:i + 256]), padding.PKCS1v15())
                        for i in range(0, len(hexes), 256))
        self.assertEqual(back.decode(), long)
        a = luci.AES()
        self.assertEqual((len(a.key), len(a.iv)), (16, 16))
        self.assertEqual(a.decrypt(a.encrypt("operation=read")), "operation=read")


class Scanning(Base):
    def test_found_behind_the_mikrotik_identified_and_inventoried(self):
        self.fleet_password()
        res = scan.scan()
        macs = set(TPLinkRouter.objects.values_list("mac", flat=True))
        self.assertIn("50:c7:bf:11:22:33", macs)                  # TP-Link MAC + named Archer_C6
        self.assertIn("02:00:00:00:00:30", macs)                  # only its DHCP name says TL-WR841N
        self.assertNotIn("ac:37:43:00:00:09", macs)               # an iPhone
        self.assertNotIn("14:cc:20:aa:bb:cc", macs)               # a TP-Link prefix, but its page is a camera's
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        self.assertEqual((tp.router, tp.reach, tp.family, tp.state), (self.k, "direct", "luci", "online"))
        self.assertEqual((tp.model, tp.hardware), ("Archer C6", "Archer C6 v3.20"))
        self.assertTrue(tp.firmware.startswith("1.1.4"))
        self.assertEqual(tp.info["wifi"], {"2g": True, "5g": True, "guest2g": True, "guest5g": False})
        self.assertEqual(tp.info["ssid"]["2g"], "Shop WiFi")
        self.assertEqual((tp.info["cpu"], tp.info["mem"], tp.info["clients"]), (12, 40, 2))
        self.assertEqual({c["name"] for c in tp.clients}, {"pos", "Fatou-phone"})
        self.assertIn("named Archer_C6", tp.signals)
        self.assertEqual(self.archer.stok, "")                    # logged out again
        wr = TPLinkRouter.objects.get(mac="02:00:00:00:00:30")
        self.assertEqual(wr.state, "closed")
        self.assertIn("Reach it through TapTap K", wr.error)
        self.assertEqual((res["found"], res["reachable"]), (2, 1))

    def test_a_wrong_password_is_not_tried_again(self):
        self.fleet_password("wrong")
        scan.scan()
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        self.assertEqual(tp.state, "login")
        self.assertIn("Wrong password", tp.error)
        tries = self.archer.logins
        fleet.tick()
        scan.scan()
        self.assertEqual(self.archer.logins, tries)              # it would lock itself
        self.fleet_password(PW)                                  # the page clears the refusals on a new password
        TPLinkRouter.objects.filter(state="login").update(error="")
        fleet.tick()
        self.assertEqual(TPLinkRouter.objects.get(pk=tp.pk).state, "online")


class Managing(Base):
    def setUp(self):
        super().setUp()
        self.fleet_password()
        scan.scan()
        self.tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")

    def test_wifi_off_and_on_and_restart(self):
        fleet.wifi(self.tp, "guest2g", False, who="boss")
        self.assertEqual(self.archer.state["guest_2g_enable"], "off")
        self.assertFalse(TPLinkRouter.objects.get(pk=self.tp.pk).info["wifi"]["guest2g"])
        fleet.wifi(self.tp, "5 GHz", False)
        self.assertEqual(self.archer.state["wireless_5g_enable"], "off")
        fleet.reboot(self.tp, who="boss")
        self.assertEqual(self.archer.reboots, 1)
        tp = TPLinkRouter.objects.get(pk=self.tp.pk)
        self.assertEqual(tp.state, "offline")
        self.assertIn("Restarted by boss", [e["text"] for e in tp.events])
        with self.assertRaises(luci.TPLinkError):
            fleet.wifi(tp, "9g", True)

    def test_reaching_one_through_the_mikrotik(self):
        wr = TPLinkRouter.objects.get(mac="02:00:00:00:00:30")
        hidden = FakeArcher(model="Archer AX23", mac="02-00-00-00-00-30")
        wr = fleet.reach(wr)                                     # the forward is made first …
        port = wr.relay_port
        self.assertTrue(47000 <= port < 47900)
        nat = self.db["/ip/firewall/nat"]
        self.assertEqual(len(nat), 3)
        dst = [r for r in nat if r["chain"] == "dstnat"]
        self.assertEqual({(r["dst-address"], r["dst-port"], r["to-addresses"], r["to-ports"]) for r in dst},
                         {("10.10.10.1", str(port), "172.16.2.30", "80"), ("10.10.10.1", str(port + 1000), "172.16.2.30", "443")})
        self.assertTrue(all(r["comment"].startswith("EHS TP-Link 02:00:00:00:00:30") for r in nat))
        self.assertEqual(self.db["/ip/firewall/address-list"][0]["address"], "10.10.10.2")
        self.assertEqual(wr.reach, "")                           # … but nothing answers there yet
        self.hosts[f"10.10.10.1:{port}"] = hidden
        wr = fleet.reach(TPLinkRouter.objects.get(pk=wr.pk))
        self.assertEqual(wr.reach, "relay")
        self.assertEqual(len(self.db["/ip/firewall/nat"]), 3)   # not made twice
        fleet.refresh(wr)
        self.assertEqual(TPLinkRouter.objects.get(pk=wr.pk).model, "Archer AX23")
        wr.ip = "172.16.2.31"                                   # a new address: the forward follows
        relay.ensure(wr)
        self.assertEqual({r.get("to-addresses") for r in self.db["/ip/firewall/nat"] if r["chain"] == "dstnat"},
                         {"172.16.2.31"})
        self.assertEqual(fleet.forget_reach(wr), 3)
        self.assertEqual(self.db["/ip/firewall/nat"], [])

    def test_health_and_the_offline_alert(self):
        from datetime import timedelta
        from django.utils import timezone
        self.hosts.pop("172.16.2.3")
        t0 = timezone.now()
        fleet.health(t0)
        tp = TPLinkRouter.objects.get(pk=self.tp.pk)
        self.assertEqual(tp.state, "offline")
        with mock.patch("apps.monitoring.services.notify") as n:
            self.assertEqual(fleet.health(t0 + timedelta(minutes=11))["gone"], 1)
        self.assertIn("not answering", n.call_args.args[2])
        self.hosts["172.16.2.3"] = self.archer
        fleet.health(t0 + timedelta(minutes=12))
        self.assertEqual(TPLinkRouter.objects.get(pk=self.tp.pk).state, "online")

    def test_firmware_spread(self):
        TPLinkRouter.objects.create(mac="50:c7:bf:00:00:01", model="Archer C6", hardware="Archer C6 v3.20",
                                    firmware="1.0.9 Build 20220101")
        TPLinkRouter.objects.create(mac="50:c7:bf:00:00:02", model="Archer C6", hardware="Archer C6 v3.20",
                                    firmware="1.1.4 Build 20230616 rel.38535(4555)")
        m = fleet.spread()[0]
        self.assertEqual((m["model"], m["count"], m["newest"][:5]), ("Archer C6", 3, "1.1.4"))
        self.assertEqual([t.mac for t in m["behind"]], ["50:c7:bf:00:00:01"])
        self.assertEqual(fleet.summary()["behind"], 1)


class Library(Base):
    def test_the_open_source_library_when_switched_on(self):
        calls = []

        class Conn:
            HOST_2G, HOST_5G, GUEST_2G, GUEST_5G = "h2", "h5", "g2", "g5"

        wifi_now = {"h2": True, "h5": False}

        class FakeLibRouter:
            def __init__(self, host, password, username="admin", logger=None, verify_ssl=True, timeout=30):
                calls.append(("made", host, username, verify_ssl))
                self._retry_login_on_403 = True

            def authorize(self):
                calls.append(("auth", self._retry_login_on_403))

            def logout(self):
                calls.append("out")

            def get_firmware(self):
                return types.SimpleNamespace(model="Archer MR600", hardware_version="v2", firmware_version="1.9.0")

            def get_status(self):
                return types.SimpleNamespace(wifi_2g_enable=wifi_now["h2"], wifi_5g_enable=wifi_now["h5"], guest_2g_enable=None,
                                             wan_ipv4_addr="10.0.0.2", lan_ipv4_addr="192.168.1.1", cpu_usage=0.3,
                                             mem_usage=0.5, clients_total=1,
                                             devices=[types.SimpleNamespace(macaddr="AA-BB-CC-00-00-05", ipaddr="192.168.1.5",
                                                                            hostname="till", type=types.SimpleNamespace(name="HOST_2G"))])

            def set_wifi(self, c, on):
                calls.append(("wifi", c, on))
                wifi_now[c] = on

            def reboot(self):
                calls.append("reboot")
        def never(*a, **kw):
            raise AssertionError("get_client tries several logins in turn: the box must not use it")
        mod = types.ModuleType("tplinkrouterc6u")
        mod.Connection = Conn
        mod.TplinkRouter = FakeLibRouter
        mod.TplinkRouterProvider = types.SimpleNamespace(
            get_client=never, get_client_safe=never, get_clients=lambda: {"TplinkRouter": FakeLibRouter},
            discover=lambda base, verify_ssl=True, timeout=30: types.SimpleNamespace(
                client_name="TplinkRouter", confidence="medium", evidence="1024-bit LuCI password RSA key"))
        with mock.patch.dict(sys.modules, {"tplinkrouterc6u": mod}):
            self.assertTrue(lib.available())
            f = TPLinkFleet.get()
            f.password, f.use_library = PW, True
            f.save()
            tp = TPLinkRouter.objects.create(mac="50:c7:bf:99:99:99", ip="172.16.2.3", reach="direct")
            fleet.refresh(tp)
            tp.refresh_from_db()
            self.assertEqual((tp.model, tp.firmware, tp.info["wifi"], tp.info["cpu"]), ("Archer MR600", "1.9.0",
                                                                                         {"2g": True, "5g": False}, 30))
            self.assertEqual(tp.clients[0]["name"], "till")
            self.assertEqual(TPLinkRouter.objects.get(pk=tp.pk).login_kind, "TplinkRouter")
            fleet.wifi(tp, "5g", True)
            self.assertIn(("wifi", "h5", True), calls)
            self.assertTrue(TPLinkRouter.objects.get(pk=tp.pk).info["wifi"]["5g"])
            auths = [c for c in calls if c[0] == "auth"]
            self.assertEqual(auths, [("auth", False), ("auth", False)])     # one login a job, no second try on a 403
            self.assertEqual(len(auths), calls.count("out"))
        self.assertEqual(self.archer.logins, 0)                  # the box's own login stayed out of it

    def test_only_that_package_may_be_added(self):
        from agent.core import Agent
        with self.assertRaisesMessage(ValueError, "not a package"):
            Agent.cmd_python_extra(Agent.__new__(Agent), "requests-evil")


class NeverLocksIt(Base):
    """A TP-Link locks its login after ten wrong passwords — whoever sends them. The box must never be the one."""

    def setUp(self):
        super().setUp()
        self.fleet_password("wrong")
        scan.scan()
        self.tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")

    def tp_now(self):
        return TPLinkRouter.objects.get(pk=self.tp.pk)

    def test_a_refused_password_is_never_sent_again_by_anything(self):
        self.assertEqual((self.archer.logins, self.archer.failures), (1, 1))
        tp = self.tp_now()
        self.assertEqual(tp.state, "login")
        self.assertIn("9 tries left", tp.error)
        self.assertNotIn("wrong", json.dumps(tp.guard))                     # a keyed fingerprint, not the password
        for go in (lambda: fleet.refresh(self.tp_now()), lambda: fleet.reboot(self.tp_now()),
                   lambda: fleet.wifi(self.tp_now(), "5g", False), lambda: fleet.refresh(self.tp_now(), auto=True)):
            with self.assertRaises(luci.Guarded) as e:
                go()
            self.assertIn("won't send it again", str(e.exception))
        for _ in range(5):
            fleet.tick()
            scan.scan()
        self.assertEqual(self.archer.logins, 1)                              # ten of these would have locked it
        with self.assertRaises(luci.WrongPassword):                         # a person, on purpose: once
            fleet.refresh(self.tp_now(), force=True)
        self.assertEqual(self.archer.logins, 2)
        self.fleet_password(PW)                                              # the right one, after two failures
        fleet.tick()                                                         # this hour: the schedule leaves it
        self.assertEqual(self.archer.logins, 2)
        fleet.refresh(self.tp_now())                                         # to a person (Read it again)
        tp = self.tp_now()
        self.assertEqual((tp.state, tp.guard, self.archer.failures), ("online", {}, 0))

    def test_the_router_says_locked_and_the_box_waits_or_is_told_it_was_restarted(self):
        self.archer.failures = 9                                             # Tether / a guest tried before
        self.fleet_password("also-wrong")
        with self.assertRaises(luci.Locked) as e:
            fleet.refresh(self.tp_now())
        self.assertIn("pull its power", str(e.exception))
        tp = self.tp_now()
        self.assertEqual(tp.state, "locked")
        self.assertTrue(fleet.guard.locked_until(tp))
        tries = self.archer.logins
        self.fleet_password(PW)                                              # even the right one waits: it is locked
        for go in (lambda: fleet.refresh(self.tp_now()), lambda: fleet.refresh(self.tp_now(), force=True)):
            with self.assertRaisesMessage(luci.Guarded, "locked until"):
                go()
        fleet.tick()
        self.assertEqual(self.archer.logins, tries)
        self.archer.power_cycle()                                            # the owner pulls its power
        fleet.restarted(self.tp_now(), who="boss")
        fleet.refresh(self.tp_now())
        self.assertEqual((self.tp_now().state, self.archer.logins), ("online", tries + 1))
        self.assertIn("Restarted by hand (boss): the box may try its password once more",
                      [x["text"] for x in self.tp_now().events])

    def test_its_last_tries_are_left_to_a_person_and_a_few_an_hour_at_most(self):
        self.archer.failures = 6                                             # four left after the box's first
        self.fleet_password("guess-2")
        with self.assertRaises(luci.WrongPassword):
            fleet.refresh(self.tp_now())
        self.assertEqual(self.tp_now().guard["left"], 3)
        self.fleet_password("guess-3")                                       # a new one, but only three left:
        fleet.tick()                                                         # the schedule leaves them alone
        self.assertEqual(self.archer.failures, 7)
        with self.assertRaises(luci.WrongPassword):                         # a person may (the hour's third)
            fleet.refresh(self.tp_now())
        self.fleet_password("guess-4")
        with self.assertRaisesMessage(luci.Guarded, "in the last hour"):
            fleet.refresh(self.tp_now())
        tp = self.tp_now()
        tp.guard["tries"] = []                                               # an hour later
        tp.save()
        tp.guard["left"] = 1
        tp.save()
        with self.assertRaisesMessage(luci.Guarded, "last login try"):
            fleet.refresh(self.tp_now(), force=True)
        self.assertEqual(self.archer.failures, 8)                            # never locked by the box

    def test_a_terminal_rule_never_forces(self):
        from apps.core import ehs_rules
        token = ehs_rules._running.set("r1")
        try:
            self.assertTrue(fleet.unattended())
            with self.assertRaises(luci.Guarded):
                fleet.refresh(self.tp_now(), force=True)
        finally:
            ehs_rules._running.reset(token)
        self.assertEqual(self.archer.logins, 1)

    def test_one_login_a_job_and_the_login_keys_read_like_the_routers_page(self):
        self.fleet_password(PW)
        fleet.refresh(self.tp_now())
        before = self.archer.logins
        fleet.wifi(self.tp_now(), "guest2g", False)
        self.assertEqual(self.archer.logins, before + 1)                     # the order and its read-back: one login
        self.assertEqual(self.archer.state["guest_2g_enable"], "off")
        self.assertTrue(self.archer.key_reads)
        self.assertTrue(all(op == "read" for _f, op in self.archer.key_reads))

    def test_someone_else_signed_in_spends_no_try(self):
        e = luci.refusal("user conflict")
        self.assertIsInstance(e, luci.Busy)
        tp = self.tp_now()
        fleet.guard.ok(tp)
        fleet.guard.failed(tp, "admin", "x", e)
        self.assertEqual(tp.guard, {})


class TheLibrarysAnswers(TestCase):
    def test_its_messages_become_the_routers_counters(self):
        msg = ("TplinkRouter - TplinkRouter - Cannot authorize! Error - 'stok'; Response - {'errorcode': 'exceeded max "
               "attempts', 'data': {'attemptsAllowed': 0, 'failureCount': 10}, 'success': False}")
        e = lib.translate(Exception(msg))
        self.assertIsInstance(e, luci.Locked)
        self.assertEqual((e.left, e.failures, e.tried), (0, 10, True))
        self.assertIn("after 10 wrong passwords", str(e))
        e = lib.translate(Exception("TplinkRouterV1_11 - Login failed: login failed (failureCount=3, attemptsAllowed=7, "
                                    "remainTime=0)"))
        self.assertIsInstance(e, luci.WrongPassword)
        self.assertEqual((e.left, e.failures), (7, 3))
        e = lib.translate(requests.ConnectionError("Max retries exceeded"))
        self.assertFalse(e.tried)

    @mock.patch("apps.devices.services.tplink.lib.own_guess", lambda *a, **k: ("", ""))
    def test_it_never_guesses_which_login(self):
        made = []
        mod = types.ModuleType("tplinkrouterc6u")
        mod.TplinkRouterSG = lambda *a, **k: made.append(a) or types.SimpleNamespace(authorize=lambda: None)
        mod.TplinkRouterProvider = types.SimpleNamespace(
            get_clients=lambda: {}, discover=lambda base, verify_ssl=True, timeout=30: types.SimpleNamespace(
                client_name=None, confidence="unknown", evidence="512-bit auth key is ambiguous between SG and AX72"))
        with mock.patch.dict(sys.modules, {"tplinkrouterc6u": mod}):
            with self.assertRaisesMessage(luci.NotThisKind, "without trying passwords"):
                lib.LibClient("http://192.168.0.1", "admin", PW).login()
            self.assertEqual(made, [])
            c = lib.LibClient("http://192.168.0.1", "admin", PW, kind="TplinkRouterSG")       # picked on its page
            c.login()
            self.assertEqual(len(made), 1)


class PagesAndTerminal(Base):
    def setUp(self):
        super().setUp()
        self.boss = get_user_model().objects.create_superuser("boss", "", "pw")
        self.c = Client()
        self.c.force_login(self.boss)

    def test_the_fleet_page_scan_and_settings(self):
        self.assertContains(self.c.get("/devices/tplink/"), "No TP-Link found yet")
        self.c.post("/devices/tplink/", {"do": "settings", "username": "admin", "password": PW, "auto_scan": "on"})
        self.assertEqual(TPLinkFleet.get().get_password(), PW)
        self.c.post("/devices/tplink/", {"do": "scan"})
        page = self.c.get("/devices/tplink/")
        for want in ("Archer C6", "TapTap K", "straight", "Firmware across the fleet", "Behind on firmware"):
            self.assertContains(page, want)
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        detail = self.c.get(f"/devices/tplink/{tp.pk}/")
        self.assertContains(detail, "Fatou-phone")
        self.assertContains(detail, "Open its page")
        self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "wifi", "band": "guest2g", "state": "off"})
        self.assertEqual(self.archer.state["guest_2g_enable"], "off")
        self.c.post("/devices/tplink/", {"do": "reboot", "ids": [str(tp.pk)]})
        self.assertEqual(self.archer.reboots, 1)
        self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "save", "name": "Shop front", "tags": "shop, outdoor",
                                                  "managed": "on"})
        self.assertEqual(TPLinkRouter.objects.get(pk=tp.pk).tag_list(), ["shop", "outdoor"])

    def test_open_its_page_through_the_mikrotik_lets_this_computer_in(self):
        scan.scan()
        wr = TPLinkRouter.objects.get(mac="02:00:00:00:00:30")
        relay.ensure(wr)
        wr.reach = "relay"
        wr.save()
        r = self.c.get(f"/devices/tplink/{wr.pk}/open/", REMOTE_ADDR="172.16.5.50")
        self.assertEqual(r["Location"], f"http://10.10.10.1:{wr.relay_port}/")
        admin = [x for x in self.db["/ip/firewall/address-list"] if "admin" in x.get("comment", "")]
        self.assertEqual((admin[0]["address"], admin[0]["timeout"]), ("172.16.5.50", "60m"))

    def test_ehs_tplink_and_questions(self):
        from django.core.management import call_command

        from apps.core import ehs_query as Q
        self.fleet_password()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "tplink", "scan")
            call_command("ehs", "tplink", "show", "archer_c6")
            call_command("ehs", "tplink", "firmware")
        text = out.getvalue()
        for want in ("2 TP-Link(s)", "Archer C6", "why a TP-Link", "NEWEST HERE"):
            self.assertIn(want, text)
        out = io.StringIO()
        sess = Q.Session(lambda a: call_command("ehs", *a), {"tplink"}, out=out, ask=lambda _p: "yes")
        with mock.patch("sys.stdout", out):
            res = sess.run("tplink list where clients > 1")
            self.assertEqual([r[0] for r in res[0].rows], ["Archer_C6"])
            sess.run("tplink list where model ~ archer | reboot")
        self.assertEqual(self.archer.reboots, 1)
        self.assertTrue(Q.rule_may(["tplink", "reboot", "50:c7:bf:11:22:33"]))
        self.assertFalse(Q.rule_may(["tplink", "password"]))


class LockedOnThePageAndInTheTerminal(Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(get_user_model().objects.create_superuser("boss", "", "pw"))

    def test_the_lock_banner_unlock_and_retry(self):
        from django.core.management import call_command
        self.fleet_password("wrong")
        self.archer.failures = 9
        scan.scan()
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        self.assertEqual(tp.state, "locked")
        page = self.c.get(f"/devices/tplink/{tp.pk}/")
        for want in ("Its login is locked", "pull its power", "It was restarted"):
            self.assertContains(page, want)
        tries = self.archer.logins
        self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "refresh"})
        self.assertEqual(self.archer.logins, tries)                          # the button can't spend a try
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "tplink", "show", "archer_c6")
            call_command("ehs", "tplink", "refresh", "archer_c6", "--force")
        self.assertIn("locked until", out.getvalue())
        self.assertEqual(self.archer.logins, tries)
        self.archer.power_cycle()
        self.c.post("/devices/tplink/", {"do": "settings", "username": "admin", "password": PW, "auto_scan": "on"})
        r = self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "restarted"}, follow=True)
        self.assertContains(r, "Unlocked")
        self.assertEqual(TPLinkRouter.objects.get(pk=tp.pk).state, "online")

    def test_a_refused_password_retry_once_and_the_terminal_unlock(self):
        from django.core.management import call_command
        self.fleet_password("wrong")
        scan.scan()
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        page = self.c.get(f"/devices/tplink/{tp.pk}/")
        self.assertContains(page, "It refused this login")
        self.assertContains(page, "Try this password once more")
        self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "retry"})
        self.assertEqual(self.archer.logins, 2)
        self.c.post(f"/devices/tplink/{tp.pk}/", {"do": "refresh"})
        self.assertEqual(self.archer.logins, 2)
        self.fleet_password(PW)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "tplink", "unlock", "archer_c6")
            call_command("ehs", "tplink", "show", "archer_c6")
        self.assertIn("unlocked and read again", out.getvalue())
        self.assertIn("all well", out.getvalue())


class OneAddressManyRouters(Base):
    """Five TP-Links all at their factory 192.168.0.1 behind TapTap K: the box can't tell which one answers."""
    MACS = ["b0:95:8e:79:05:12", "cc:08:fb:62:51:94", "b0:95:8e:84:55:53"]

    def setUp(self):
        super().setUp()
        self.db["/ip/hotspot/host"] = [{"id": f"*h{i}", "mac-address": m.upper(), "address": "192.168.0.1",
                                        "to-address": f"172.16.2.{200 + i}", "authorized": "true"}
                                       for i, m in enumerate(self.MACS)]
        self.ac = FakeArcher(model="AC1200 MU-MIMO Wi-Fi Router", mac="B0-95-8E-79-05-13")
        self.hosts["192.168.0.1"] = self.ac
        self.fleet_password(PW)
        self.sees = ""
        p = mock.patch("apps.devices.services.tplink.scan.box_sees", lambda ip: self.sees if ip == "192.168.0.1" else "")
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        return [TPLinkRouter.objects.get(mac=m) for m in self.MACS]

    def test_none_of_them_is_logged_in_to(self):
        scan.scan()
        self.assertEqual(self.ac.logins, 0)
        for tp in self.rows():
            self.assertEqual((tp.reach, tp.model), ("", ""))
            self.assertIn("3 TP-Links say they are 192.168.0.1", tp.error)
            with self.assertRaisesMessage(luci.Guarded, "logs in to none of them"):
                fleet.refresh(tp)
            with self.assertRaisesMessage(luci.TPLinkError, "say they are"):
                fleet.reach(TPLinkRouter.objects.get(pk=tp.pk))       # its MikroTik can't tell them apart either
        for _ in range(3):
            fleet.tick()
        self.assertEqual(self.ac.logins, 0)
        self.assertEqual(self.db["/ip/firewall/nat"], [])

    def test_the_one_the_box_sees_next_door_is_reached_the_others_not(self):
        self.sees = "b0:95:8e:79:05:12"                               # the box's ARP: this MAC is at 192.168.0.1
        scan.scan()
        one, *rest = self.rows()
        self.assertEqual(one.reach, "direct")
        self.assertEqual((one.state, self.ac.logins), ("online", 1))
        self.assertEqual(one.model, "AC1200 MU-MIMO Wi-Fi Router")
        for tp in rest:
            self.assertEqual(tp.reach, "")
            self.assertIn("Another device answers at 192.168.0.1 from the box: your TP-Link", tp.error)
            self.assertIn("(b0:95:8e:79:05:12)", tp.error)
            with self.assertRaises(luci.Guarded):
                fleet.refresh(tp)
        self.assertEqual(self.ac.logins, 1)


class TheRightRouterOnly(Base):
    def test_another_device_next_door_is_not_logged_in_to(self):
        with mock.patch("apps.devices.services.tplink.scan.box_sees",
                        lambda ip: "e4:8d:8c:00:00:01" if ip == "172.16.2.3" else ""):
            self.fleet_password(PW)
            scan.scan()
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        self.assertEqual(tp.reach, "")
        self.assertIn("Another device answers at 172.16.2.3", tp.error)
        self.assertEqual(self.archer.logins, 0)

    def test_after_the_login_its_own_mac_must_match(self):
        self.archer.mac = "B0-95-8E-00-00-01"                         # another router took this address
        self.fleet_password(PW)
        scan.scan()
        tp = TPLinkRouter.objects.get(mac="50:c7:bf:11:22:33")
        self.assertEqual(self.archer.logins, 1)
        self.assertIn("answered as another router (MAC b0:95:8e:00:00:01)", tp.error)
        self.assertEqual((tp.reach, tp.firmware, tp.clients), ("", "", []))

    def test_near_macs_are_one_router(self):
        self.assertTrue(guard.near("50:c7:bf:11:22:33", "50-C7-BF-11-22-34"))
        self.assertTrue(guard.near("50:c7:bf:11:22:33", "52:c7:bf:11:22:30"))     # a locally administered Wi-Fi MAC
        self.assertFalse(guard.near("b0:95:8e:79:05:12", "b0:95:8e:84:55:53"))
        self.assertFalse(guard.near("b0:95:8e:79:05:12", "cc:08:fb:79:05:12"))
        self.assertFalse(guard.near("", "b0:95:8e:79:05:12"))

    def test_when_the_library_leaves_an_archer_open_the_box_reads_its_keys(self):
        self.assertEqual(lib.own_guess("http://172.16.2.3")[0], "TplinkRouter")      # 1024-bit password key
        self.assertEqual(self.archer.logins, 0)
        made = []

        class Classic:
            def __init__(self, *a):
                made.append(a)

            def authorize(self):
                raise Exception("TplinkRouter - Cannot authorize! Error - 'stok'; Response - {'errorcode': 'login "
                                "failed', 'data': {'attemptsAllowed': 9, 'failureCount': 1}}")
        mod = types.ModuleType("tplinkrouterc6u")
        mod.TplinkRouter = Classic
        mod.TplinkRouterProvider = types.SimpleNamespace(
            get_clients=lambda: {}, discover=lambda base, verify_ssl=True, timeout=30: types.SimpleNamespace(
                client_name=None, confidence="unknown", evidence="512-bit auth key is ambiguous between SG and AX72"))
        with mock.patch.dict(sys.modules, {"tplinkrouterc6u": mod}):
            c = lib.LibClient("http://172.16.2.3", "admin", "nope")
            with self.assertRaises(luci.WrongPassword) as e:
                c.login()
        self.assertEqual((len(made), c.kind, e.exception.left), (1, "TplinkRouter", 9))
        self.assertIn("pick its Login kind", str(e.exception))
