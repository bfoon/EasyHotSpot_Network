"""A router that gets its address by DHCP and gets a new one: the box recognises it by what doesn't change,
proves the new address before using it, and follows it — RADIUS, firewall and the router's own RADIUS client."""
import socket
import struct
import threading
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik import tasks
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import locate, radius, routeros
from apps.mikrotik.services import radius_codec as rc

from .test_mikrotik import SECRET, FakeConn, _ctx, access_request, acct

SERIAL, MAC = "HG709K3PQ2", "dc:2c:6e:11:22:33"


def router_db(serial=SERIAL, mac=MAC, ident="ShopRouter", addr="192.168.20.17/24", dynamic=True):
    db = {"/system/routerboard": [{"routerboard": "true", "serial-number": serial}],
          "/system/license": [{"software-id": "AB12-CD34"}],
          "/system/identity": [{"name": ident}],
          "/system/resource": [{"version": "7.16.1", "board-name": "hAP ax2", "uptime": "1d", "cpu-load": "3",
                                "free-memory": "5", "total-memory": "10"}],
          "/interface": [{"name": "ether1", "type": "ether", "mac-address": mac.upper()},
                         {"name": "bridge", "type": "bridge", "mac-address": "02:00:00:00:00:01"}],
          "/ip/address": [{"address": addr, "interface": "ether1", "dynamic": "true" if dynamic else "false"},
                          {"address": "10.5.50.1/24", "interface": "bridge"}],
          "/ip/dhcp-client": [{"id": "*d1", "interface": "ether1", "dhcp-server": "192.168.20.1",
                               "expires-after": "9m", "script": ""}] if dynamic else [],
          "/ip/hotspot/profile": [{"id": "*1", "name": "hsprof1", "use-radius": "false"}],
          "/radius/incoming": [{"accept": "false", "port": "3799"}],
          "/ip/hotspot/active": []}
    return db


class Network:
    """Routers by address: what the box reaches when it logs in at an address."""
    def __init__(self, **at):
        self.at = at
        self.logins = []

    def api(self, mt, timeout=8):
        self.logins.append(mt.host)
        db = self.at.get(mt.host)
        if db is None:
            raise routeros.RouterError(f"No answer from {mt.host}:8728 — is the API service on?")
        return _ctx(FakeConn(db))


class Responder:
    """What RouterOS does on port 3799 (/radius incoming): answer a Disconnect-Request signed with its secret."""
    def __init__(self, ip, secret):
        self.sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sk.bind((ip, 3799))
        self.sk.settimeout(0.2)
        self.secret, self.on = secret.encode(), True
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while self.on:
            try:
                data, src = self.sk.recvfrom(4096)
            except OSError:
                continue
            p = rc.decode(data)
            if p.code == rc.DISCONNECT_REQUEST and rc.verify_request(p, self.secret):
                self.sk.sendto(rc.reply(p, rc.DISCONNECT_NAK, self.secret, attrs=[(rc.ERROR_CAUSE,
                                                                                   struct.pack("!I", 503))]), src)

    def close(self):
        self.on = False
        self.sk.close()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.20.17", radius_secret=SECRET, password="pw",
                                          identity="ShopRouter", board="hAP ax2", status="online")
        p = mock.patch.object(tasks.relocate, "apply_async")         # the hint's follow-up runs by hand here
        self.relocate = p.start()
        self.addCleanup(p.stop)

    def learn(self, db):
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))):
            routeros.probe(self.mt)
        self.mt.refresh_from_db()


class FingerprintTests(Base):
    def test_probe_learns_what_it_is_and_how_it_got_its_address(self):
        self.learn(router_db())
        s = self.mt.setup
        self.assertEqual(s["fp"]["serial"], SERIAL)
        self.assertEqual(s["fp"]["macs"], [MAC])                       # physical ports only, not the bridge
        self.assertEqual(s["host_info"]["iface"], "ether1")
        self.assertTrue(s["host_info"]["dhcp"])
        self.assertEqual(s["host_info"]["network"], "192.168.20.0/24")

    def test_another_router_at_the_old_address_is_noticed(self):
        self.learn(router_db())
        other = router_db(serial="ZZ99", mac="aa:aa:aa:00:00:01", ident="Neighbour")
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(other))):
            with self.assertRaises(locate.WrongRouter) as e:
                routeros.probe(self.mt)
        self.assertIn("different router (Neighbour", str(e.exception))

    def test_same(self):
        self.assertTrue(locate.same({"serial": "A"}, {"serial": "A", "macs": ["x"]}))
        self.assertFalse(locate.same({"serial": "A"}, {"serial": "B"}))
        self.assertTrue(locate.same({"macs": ["a", "b"]}, {"macs": ["b"]}))
        self.assertIsNone(locate.same({}, {"serial": "A"}))

    def test_mndp_announcement_is_read(self):
        def tlv(t, v):
            return struct.pack("!HH", t, len(v)) + v
        pkt = b"\0\0\0\1" + tlv(1, bytes.fromhex("dc2c6e112233")) + tlv(5, b"ShopRouter") + tlv(11, b"AB12-CD34") \
            + tlv(12, b"hAP ax2") + tlv(17, socket.inet_aton("192.168.20.44"))
        nb = locate.parse_mndp(pkt, "192.168.20.44")
        self.assertEqual((nb["mac"], nb["identity"], nb["ip"], nb["software_id"]),
                         (MAC, "ShopRouter", "192.168.20.44", "AB12-CD34"))


class ProofTests(Base):
    def test_only_the_router_with_the_secret_proves_an_address(self):
        good, bad = Responder("127.0.0.42", SECRET), Responder("127.0.0.43", "not-the-secret")
        try:
            self.assertEqual(locate.radius_proof(self.mt, ["127.0.0.41", "127.0.0.42", "127.0.0.43"]), ["127.0.0.42"])
        finally:
            good.close()
            bad.close()


class FollowTests(Base):
    def setUp(self):
        super().setUp()
        db = router_db()
        self.learn(db)
        db["/ip/address"][0]["address"] = "192.168.20.44/24"            # the DHCP server gave it a new address
        self.net = Network(**{"192.168.20.44": db})
        self.db = db
        p = mock.patch.object(routeros, "api", self.net.api)
        p.start()
        self.addCleanup(p.stop)
        self.box = mock.patch.object(routeros, "box_address", return_value="192.168.20.5")
        self.box.start()
        self.addCleanup(self.box.stop)
        self.mt.setup = {**self.mt.setup, "radius": "192.168.20.5"}     # connected: it has this box's secret
        self.mt.box_address = "192.168.20.5"
        self.mt.save()

    def test_its_radius_packets_lead_the_box_to_it(self):
        # the router's usage report arrives from its new address (the firewall lets its DHCP network in)
        out = radius.handle(acct(rc.INTERIM, "81a00001", "48213977"), "192.168.20.44")
        self.assertIsNotNone(out)                                        # answered: signed with its secret
        self.assertEqual(cache.get(f"mt:hint:{self.mt.pk}"), [("192.168.20.44", "its RADIUS packets")])
        self.relocate.assert_called_once()
        with mock.patch.object(locate, "radius_proof", lambda mt, ips, timeout=1.5: [i for i in ips if i == "192.168.20.44"]):
            res = tasks.relocate(str(self.mt.pk))
        self.assertEqual(res, {"at": "192.168.20.44", "moved": True, "how": "its RADIUS packets"})
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.host, "192.168.20.44")
        self.assertEqual(self.mt.setup["moves"][0]["from"], "192.168.20.17")
        rad = self.db["/radius"][0]
        self.assertEqual(rad["address"], "192.168.20.5")
        self.assertNotIn("src-address", rad)                             # a DHCP address is never pinned
        self.assertEqual(radius.router_for("192.168.20.44"), self.mt)

    def test_poll_finds_it_through_the_neighbour_table(self):
        with mock.patch("agent.client.call", side_effect=lambda cmd, **k: [
                {"ip": "192.168.20.44", "mac": MAC}] if cmd == "neighbors" else None), \
                mock.patch.object(locate, "radius_proof", lambda mt, ips, timeout=1.5: list(ips)):
            out = tasks.poll()
        self.assertEqual(out["moved"]["Shop"], {"to": "192.168.20.44", "how": "the box's neighbour table"})
        self.mt.refresh_from_db()
        self.assertEqual((self.mt.host, self.mt.status), ("192.168.20.44", "online"))
        self.assertNotIn("lost", self.mt.setup)

    def test_signed_probe_across_its_network(self):
        cache.clear()
        with mock.patch.object(locate, "sweep_networks", lambda mt: [__import__("ipaddress").IPv4Network("192.168.20.40/29")]), \
                mock.patch.object(locate, "radius_proof", lambda mt, ips, timeout=1.5: [i for i in ips if i == "192.168.20.44"]), \
                mock.patch.object(locate, "discovered", lambda mt, wait=2.5: []), \
                mock.patch.object(locate, "neighbours", lambda mt: []):
            hit = locate.search(self.mt, force=True)
        self.assertEqual(hit, ("192.168.20.44", "a signed probe across 192.168.20.40/29"))
        # only the proven address got the router's password
        self.assertEqual({h for h in self.net.logins if h != "192.168.20.17"}, {"192.168.20.44"})

    def test_an_address_that_cant_prove_it_never_gets_the_password(self):
        self.net.at["192.168.20.66"] = router_db()                       # would even look the same
        cache.set(f"mt:hint:{self.mt.pk}", [("192.168.20.66", "its own call")])
        with mock.patch.object(locate, "radius_proof", lambda mt, ips, timeout=1.5: []), \
                mock.patch.object(locate, "neighbours", lambda mt: []):
            self.assertIsNone(locate.find(self.mt, deep=False))
        self.assertNotIn("192.168.20.66", self.net.logins)

    def test_a_different_router_that_proves_nothing_is_refused(self):
        self.net.at["192.168.20.44"] = router_db(serial="OTHER", mac="aa:aa:aa:00:00:09", ident="Other")
        with mock.patch.object(locate, "radius_proof", lambda mt, ips, timeout=1.5: list(ips)):
            self.assertIsNone(locate.api_proof(self.mt, "192.168.20.44"))

    def test_router_page_shows_the_address_and_follows_a_typed_one(self):
        u = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.client.force_login(u)
        r = self.client.get(f"/mikrotik/{self.mt.pk}/")
        self.assertContains(r, "from DHCP")
        self.assertContains(r, SERIAL)
        r = self.client.post(f"/mikrotik/{self.mt.pk}/", {"action": "move", "ip": "192.168.20.99"}, follow=True)
        self.assertContains(r, "isn&#x27;t Shop")
        self.client.post(f"/mikrotik/{self.mt.pk}/", {"action": "move", "ip": "192.168.20.44"})
        self.mt.refresh_from_db()
        self.assertEqual(self.mt.host, "192.168.20.44")
        self.assertEqual(self.mt.setup["moves"][0]["how"], "typed by the admin")


class WatchOnlyTests(Base):
    def test_a_watch_only_router_is_followed_only_where_the_box_saw_its_mac(self):
        self.mt.mode = "monitor"
        self.mt.save()
        db = router_db()
        self.learn(db)
        net = Network(**{"192.168.20.44": db, "192.168.20.66": router_db()})
        cache.set(f"mt:hint:{self.mt.pk}", [("192.168.20.66", "its own call")])
        with mock.patch.object(routeros, "api", net.api), \
                mock.patch("agent.client.call", side_effect=lambda cmd, **k: [
                    {"ip": "192.168.20.44", "mac": MAC}] if cmd == "neighbors" else None):
            hit = locate.find(self.mt, deep=False)
        self.assertEqual(hit[0], "192.168.20.44")
        self.assertNotIn("192.168.20.66", net.logins)


class RadiusTests(Base):
    def test_a_login_from_a_new_address_is_recognised_by_the_routers_name(self):
        p = rc.Packet(rc.ACCESS_REQUEST, 9, bytes(16))
        p.add(rc.USER_NAME, "48213977").add(rc.NAS_IDENTIFIER, "ShopRouter")
        data = rc._finish(p, SECRET.encode(), sign=False)
        self.assertEqual(radius.identify(data, "192.168.20.80"), self.mt)
        p2 = rc.Packet(rc.ACCESS_REQUEST, 9, bytes(16))
        p2.add(rc.USER_NAME, "48213977").add(rc.NAS_IDENTIFIER, "Somebody")
        self.assertIsNone(radius.identify(rc._finish(p2, SECRET.encode(), sign=False), "192.168.20.81"))

    def test_signed_login_from_a_new_address_is_answered(self):
        out = radius.handle(access_request("nope", chap="nope")[0], "192.168.20.82")
        self.assertIsNotNone(out)
        self.assertEqual(cache.get(f"mt:hint:{self.mt.pk}")[0][0], "192.168.20.82")


class RouterSideTests(Base):
    def test_connect_doesnt_pin_a_dhcp_address_and_installs_the_hello(self):
        db = router_db()
        db["/radius"] = [{"id": "*r", "comment": "EasyHotSpot — do not edit", "src-address": "192.168.20.17"}]
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))), \
                mock.patch.object(routeros, "box_address", return_value="192.168.20.5"):
            routeros.connect(self.mt)
        self.assertEqual(db["/radius"][0]["src-address"], "0.0.0.0")      # an old pin is taken off
        script = db["/system/script"][0]
        self.assertEqual(script["name"], "ehs-moved")
        self.assertIn(f"/mikrotik/hello/{self.mt.pk}/{locate.hello_token(self.mt)}/", script["source"])
        self.assertIn('[find interface="ether1"]', script["source"])
        self.assertEqual(db["/system/scheduler"][0]["interval"], "5m")
        self.assertEqual(db["/ip/dhcp-client"][0]["script"], ":if ($bound=1) do={ /system script run ehs-moved }")
        self.assertTrue(self.mt.setup["hello"])
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))):
            routeros.undo(self.mt)
        self.assertEqual(db.get("/system/script"), [])
        self.assertEqual(db["/ip/dhcp-client"][0]["script"], "")

    def test_a_static_address_is_still_pinned_and_a_users_own_dhcp_script_is_kept(self):
        db = router_db(dynamic=False)
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))), \
                mock.patch.object(routeros, "box_address", return_value="192.168.20.5"):
            routeros.connect(self.mt)
        self.assertEqual(db["/radius"][0]["src-address"], "192.168.20.17")
        self.assertFalse(self.mt.setup["hello"])
        db2 = router_db()
        db2["/ip/dhcp-client"][0]["script"] = ":log info mine"
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db2))), \
                mock.patch.object(routeros, "box_address", return_value="192.168.20.5"):
            routeros.connect(self.mt)
        self.assertEqual(db2["/ip/dhcp-client"][0]["script"], ":log info mine")
        self.assertEqual(db2["/system/scheduler"][0]["name"], "ehs-moved")      # the scheduler covers it

    def test_hello_from_the_router(self):
        url = f"/mikrotik/hello/{self.mt.pk}/{locate.hello_token(self.mt)}/?ip=192.168.20.44"
        self.assertEqual(self.client.get(f"/mikrotik/hello/{self.mt.pk}/wrong/").status_code, 404)
        r = self.client.get(url, REMOTE_ADDR="192.168.20.44")
        self.assertEqual(r.content, b"ok\n")
        self.assertEqual(cache.get(f"mt:hint:{self.mt.pk}"), [("192.168.20.44", "its own call")])


class FirewallTests(Base):
    def test_sets_hold_addresses_and_dhcp_networks_and_are_pushed_live(self):
        self.learn(router_db())
        nas, flows = locate.firewall_sets()
        self.assertEqual(nas, ["10.5.50.1", "192.168.20.0/24"])        # its address is inside its DHCP network
        from agent.client import dry_agent
        dry_agent().runner.commands.clear()
        cache.delete("mt:fw:last")
        self.assertEqual(locate.sync_firewall(), "ok")
        self.assertTrue(any(c == "nft -f - <<< [" or c.startswith("nft -f -") for c in dry_agent().runner.commands))
        self.assertEqual(locate.sync_firewall(), "unchanged")

    def test_agent_command(self):
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        res = a.handle({"cmd": "mt_sets", "args": {"nas": ["192.168.20.0/24", "10.5.50.1"], "flows": []}})
        self.assertTrue(res["ok"])
        self.assertEqual(res["result"]["nas"], ["10.5.50.1", "192.168.20.0/24"])

    def test_live_sets_dont_mark_the_configuration_unapplied(self):
        from apps.core.services.config_builder import build_cfg, fingerprint
        before = fingerprint(build_cfg())
        self.learn(router_db())
        self.assertEqual(fingerprint(build_cfg()), before)


class ReserveTests(Base):
    def test_keep_this_address_on_the_boxs_dhcp(self):
        from apps.network.models import Network as Net
        n = Net.objects.create(name="Routers", iface="eth1", cidr="192.168.20.1/24", zone="lan", dhcp_enabled=True)
        self.learn(router_db())
        with mock.patch("apps.network.services.read_leases", return_value=[{"ip": "192.168.20.17", "mac": MAC}]):
            lease = locate.reserve(self.mt)
        self.assertEqual((lease.network, lease.ip, lease.mac), (n, "192.168.20.17", MAC))
