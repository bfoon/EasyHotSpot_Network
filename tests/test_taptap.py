"""TapTap Network compatibility: the RouterOS API emulator is driven with the same
`routeros_api` library TapTap uses, and the Link/Tunnel client against a fake TapTap."""
import json
import socket
import threading
from unittest import mock

import routeros_api
from django.test import TransactionTestCase

from apps.hotspot.models import MacRule, Plan, Session, Voucher, WalledGarden
from apps.hotspot.services.auth import LoginError, login_voucher
from apps.network.models import Network
from apps.taptap import link as tt
from apps.taptap.models import RosApiUser, TapTapLink
from apps.taptap.ros.server import serve
from apps.taptap.ros.values import fmt_duration, parse_duration, parse_rate


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ValuesTests(TransactionTestCase):
    def test_durations_and_rates(self):
        self.assertEqual(parse_duration("1d2h"), 93600)
        self.assertEqual(parse_duration("01:30:00"), 5400)
        self.assertEqual(parse_duration("1w"), 604800)
        self.assertEqual(parse_duration("1d00:00:00"), 86400)
        self.assertEqual(fmt_duration(93784), "1d2h3m4s")
        self.assertEqual(parse_rate("1M/4M"), (1000, 4000))
        self.assertEqual(parse_rate("512k"), (512, 512))


class RosApiTests(TransactionTestCase):
    def setUp(self):
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                               dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        u = RosApiUser(name="taptap-tunnel", group="full")
        u.set_password("s3cret-pass")
        u.save()
        self.port = free_port()
        self.srv = serve("127.0.0.1", self.port)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def api(self, plaintext=True, password="s3cret-pass"):
        pool = routeros_api.RouterOsApiPool("127.0.0.1", username="taptap-tunnel", password=password, port=self.port,
                                            plaintext_login=plaintext)
        return pool, pool.get_api()

    def test_login_modern_and_legacy_and_refusal(self):
        for plain in (True, False):
            pool, api = self.api(plain)
            ident = api.get_resource("/system/identity").get()
            self.assertTrue(ident[0]["name"])
            pool.disconnect()
        with self.assertRaises(Exception):
            self.api(True, "wrong")

    def test_taptap_voucher_lifecycle(self):
        pool, api = self.api()
        profiles = api.get_resource("/ip/hotspot/user/profile")
        profiles.add(name="TT-1Hour", shared_users="2", rate_limit="1M/4M")
        p = Plan.objects.get(name="TT-1Hour")
        self.assertEqual((p.max_devices, p.up_kbps, p.down_kbps, p.source), (2, 1000, 4000, "taptap"))
        users = api.get_resource("/ip/hotspot/user")
        users.add(name="482913", password="482913", profile="TT-1Hour", limit_uptime="1h", comment="TapTap voucher", disabled="no")
        v = Voucher.objects.get(code="482913")
        self.assertEqual(v.limit_uptime, 3600)
        row = users.get(name="482913")[0]
        self.assertEqual(row["limit-uptime"], "1h")
        self.assertEqual(row["profile"], "TT-1Hour")
        self.assertTrue(row["id"].startswith("*"))
        # the customer logs in on the EasyHotSpot portal with the code
        s = login_voucher("482913", "10.20.0.50", "aa:bb:cc:dd:ee:01")
        self.assertEqual(s.down_kbps, 4000)
        active = api.get_resource("/ip/hotspot/active").get()
        self.assertEqual(active[0]["user"], "482913")
        self.assertEqual(active[0]["address"], "10.20.0.50")
        # TapTap extends the time (limit-uptime set) and then disconnects the user
        users.set(id=row["id"], limit_uptime="2h")
        self.assertEqual(Voucher.objects.get(code="482913").limit_uptime, 7200)
        api.get_resource("/ip/hotspot/active").remove(id=active[0]["id"])
        self.assertFalse(Session.objects.filter(status="active").exists())
        # disable stops logins
        users.set(id=row["id"], disabled="yes")
        with self.assertRaises(LoginError):
            login_voucher("482913", "10.20.0.50", "aa:bb:cc:dd:ee:01")
        users.remove(id=row["id"])
        # it was used: TapTap no longer sees it, but the box keeps it so the code can't come back as new
        self.assertEqual(users.get(name="482913"), [])
        self.assertIsNotNone(Voucher.objects.get(code="482913").removed_at)
        users.add(name="482913", password="482913", profile="TT-1Hour", limit_uptime="2h", disabled="no")
        v = Voucher.objects.get(code="482913")
        self.assertIsNone(v.removed_at)
        self.assertTrue(v.used_seconds >= 0 and v.first_used_at is not None)   # same code, same history
        pool.disconnect()

    def test_member_with_own_password_and_mac_lock(self):
        pool, api = self.api()
        api.get_resource("/ip/hotspot/user").add(name="awa", password="pw-awa-1", profile="default",
                                                  mac_address="AA:BB:CC:00:00:01")
        from apps.hotspot.services.auth import login_member
        with self.assertRaises(LoginError):
            login_voucher("awa", "10.20.0.60", "aa:bb:cc:00:00:01")      # accounts need their password
        s = login_member("awa", "pw-awa-1", "10.20.0.60", "aa:bb:cc:00:00:01")
        self.assertEqual(s.voucher.code, "awa")
        with self.assertRaises(LoginError):
            login_member("awa", "pw-awa-1", "10.20.0.61", "aa:bb:cc:00:00:02")  # locked to the first MAC
        pool.disconnect()

    def test_bindings_walled_garden_queries_and_generic_store(self):
        pool, api = self.api()
        b = api.get_resource("/ip/hotspot/ip-binding")
        b.add(mac_address="11:22:33:44:55:66", type="bypassed", comment="owner phone")
        self.assertEqual(MacRule.objects.get().action, "bypass")
        self.assertEqual(b.get(type="bypassed")[0]["mac-address"], "11:22:33:44:55:66")
        api.get_resource("/ip/hotspot/walled-garden").add(dst_host="*.wave.com")
        self.assertTrue(WalledGarden.objects.filter(entry="*.wave.com").exists())
        sch = api.get_resource("/system/scheduler")
        sch.add(name="TapTap-Watch", interval="5s", on_event="noop")
        self.assertEqual(sch.get(name="TapTap-Watch")[0]["interval"], "5s")
        res = api.get_resource("/system/resource").get()[0]
        self.assertTrue(res["version"].startswith("7."))
        self.assertTrue(api.get_resource("/interface").get())
        with self.assertRaises(Exception):
            api.get_resource("/ip/firewall/filter").add(chain="input", action="drop")
        pool.disconnect()

    def test_read_only_group(self):
        u = RosApiUser(name="viewer", group="read")
        u.set_password("view-only-1")
        u.save()
        pool = routeros_api.RouterOsApiPool("127.0.0.1", username="viewer", password="view-only-1", port=self.port, plaintext_login=True)
        api = pool.get_api()
        self.assertIsInstance(api.get_resource("/ip/hotspot/user").get(), list)
        with self.assertRaises(Exception):
            api.get_resource("/ip/hotspot/user").add(name="x1", profile="default")
        pool.disconnect()


BOOTSTRAP = ''':local ifName "taptap-wg"
:local srvKey "SRVPUBKEYbase64AAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
:local srvHost "taptapnetwork.com"
:local srvPort 51820
:local srvIp "10.77.0.1"
:local srvAllow "10.77.0.1/32"
:local myAddr "10.77.0.23/16"
:local fwComment "TapTap tunnel API"
:local apiGroup "taptap-tunnel"
:local apiUser "taptap-tunnel"
:local apiPass "Zx9_long-random-password"
:if ([:len [/interface wireguard find where name=$ifName]] = 0) do={ }
'''


class FakeResp:
    def __init__(self, status=200, text="ok"):
        self.status_code, self.text, self.ok = status, text, status < 400

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class LinkTests(TransactionTestCase):
    def test_connect_poll_ack_and_tunnel(self):
        calls = []

        def fake_get(self_, url, **kw):
            calls.append(("GET", url))
            if url.endswith("/hello"):
                return FakeResp(200, "TapTap Link OK - token accepted for Bakau tower")
            return FakeResp(200, "ok")

        def fake_post(self_, url, data=None, **kw):
            calls.append(("POST", url, data))
            if url.endswith("/poll"):
                return FakeResp(200, ':do { :local ttRun [:parse "/ip hotspot user add name=1"]; $ttRun; '
                                     '/tool fetch url="https://taptapnetwork.com/api/agent/v1/ack?c=41&n=ab12cd&s=ok" } '
                                     'on-error={ /tool fetch url="https://taptapnetwork.com/api/agent/v1/ack?c=41&n=ab12cd&s=fail" }')
            if url.endswith("/bootstrap"):
                return FakeResp(200, BOOTSTRAP)
            return FakeResp(200, "ok")

        script = '/system script add name=taptap-link source=":local url \\"https://taptapnetwork.com/api/agent/v1\\"\\n:local tok \\"ttl_AbCdEf1234567890xyz\\""'
        with mock.patch("requests.Session.get", fake_get), mock.patch("requests.Session.post", fake_post):
            res = tt.connect(script)
        self.assertEqual(res["router"], "Bakau tower")
        lk = TapTapLink.get()
        self.assertEqual(lk.token, "ttl_AbCdEf1234567890xyz")
        self.assertEqual(lk.base_url, "https://taptapnetwork.com")
        self.assertEqual((lk.mode, lk.tunnel_address, lk.server_ip), ("tunnel", "10.77.0.23/16", "10.77.0.1"))
        poll = next(c for c in calls if c[1].endswith("/poll"))
        self.assertIn("id=", poll[2])
        self.assertIn("ver=7.16", poll[2])
        ack = next(c for c in calls if "/ack?" in c[1])
        self.assertIn("c=41&n=ab12cd&s=ok", ack[1])                   # the Link command really ran
        self.assertTrue(Voucher.objects.filter(code="1").exists())
        reg = next(c for c in calls if "/register?" in c[1])
        self.assertIn(f"pub={lk.wg_public.replace('+', '%2B').replace('/', '%2F').replace('=', '%3D')}", reg[1])
        u = RosApiUser.objects.get(name="taptap-tunnel")
        self.assertEqual((u.password, u.address), ("Zx9_long-random-password", "10.77.0.1/32"))
        # firewall now admits TapTap's API only through the tunnel, from the TapTap server
        from apps.core.services.config_builder import build_cfg
        from engine import nft
        text = nft.render({**build_cfg(), "wans": [{"name": "w", "iface": "eth0", "mark": 1}],
                           "lans": [{"name": "l", "iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan"}]})
        self.assertIn('iifname "taptap-wg" ip saddr 10.77.0.1 tcp dport 8728 accept', text)


class TunnelRefusedTests(TransactionTestCase):
    def test_says_why_taptap_gave_no_tunnel(self):
        from apps.taptap import link
        with self.assertRaisesRegex(link.LinkError, "disabled on the server.*docker-compose.tunnel.yml"):
            link.parse_bootstrap(':log warning "TapTap Tunnel is disabled on the server"')
        with self.assertRaisesRegex(link.LinkError, "not ready yet.*tunnel_key"):
            link.parse_bootstrap(':log warning "TapTap Tunnel server is not ready yet; retry the tunnel bootstrap shortly"')
        with self.assertRaisesRegex(link.LinkError, "did not include srvKey"):
            link.parse_bootstrap(":local other 1")


class HeartbeatLaneTests(TransactionTestCase):
    """The box went offline in TapTap: a big reply (a voucher sync) kept it from checking in for minutes."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        lk = TapTapLink.get()
        lk.enabled, lk.token, lk.base_url = True, "ttl_x" * 5, "https://taptapnetwork.com"
        lk.save()

    def _resp(self, text):
        r = mock.Mock(status_code=200, ok=True, text=text)
        return r

    def test_big_reply_runs_behind_the_check_in(self):
        from django.core.cache import cache
        big = "\n".join(f'/ip hotspot user add name=c{i} profile=default' for i in range(30)) + \
            "".join(f'\n/tool fetch url="https://taptapnetwork.com/api/agent/v1/ack?c={i}&n=a{i}&s=ok"' for i in range(20))
        cache.set(tt.LANE_KEY, 1, 60)                          # the check-in lane is running
        ran = []
        with mock.patch("requests.Session.post", return_value=self._resp(big)), \
                mock.patch.object(tt, "handle_commands", side_effect=lambda s, l, sc: ran.append(sc) or 0):
            t = __import__("time").time()
            self.assertTrue(tt.poll())
            self.assertLess(__import__("time").time() - t, 2)
        self.assertEqual(ran, [])                              # not in the check-in
        self.assertTrue(tt._pending())
        with mock.patch.object(tt, "handle_commands", side_effect=lambda s, l, sc: ran.append(sc) or 0):
            tt.run_replies()                                   # the lane's runner
        self.assertEqual(ran, [big])
        self.assertFalse(tt._pending())

    def test_small_reply_and_no_lane_run_at_once(self):
        ran = []
        with mock.patch("requests.Session.post", return_value=self._resp("/ip hotspot user add name=z1")), \
                mock.patch.object(tt, "handle_commands", side_effect=lambda s, l, sc: ran.append(sc) or 1):
            tt.poll()
        self.assertEqual(len(ran), 1)
        big = "\n".join(f'/ip hotspot user add name=c{i}' for i in range(2000))
        with mock.patch("requests.Session.post", return_value=self._resp(big)), \
                mock.patch.object(tt, "handle_commands", side_effect=lambda s, l, sc: ran.append(sc) or 1):
            tt.poll()                                          # no lane (ehs-rosapi stopped): as before
        self.assertEqual(len(ran), 2)
