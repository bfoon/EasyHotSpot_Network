"""Phone app tunnel: pairing, QR payloads, tunnel-bound tokens, mobile API, relay, reachability helpers."""
import asyncio
import base64
import json
import socket
import struct
import threading
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.link.models import LinkDevice, LinkSettings
from apps.link.services import reach, relayclient, tunnel


def on(key):
    Module.objects.update_or_create(key=key, defaults={"enabled": True})
    invalidate()


def decode(payload):
    raw = payload.split(":", 1)[1]
    return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


class LinkTests(TestCase):
    def setUp(self):
        cache.clear()
        on("link")
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)

    def pair(self, role="admin"):
        r = self.client.post("/link/", {"action": "pair", "name": "Galaxy", "role": role})
        d = LinkDevice.objects.latest("created")
        self.assertRedirects(r, f"/link/pair/{d.pk}/", fetch_redirect_response=False)
        return d

    def test_pairing_shows_qr_once_and_syncs_the_peer(self):
        s = LinkSettings.get()
        self.assertRegex(s.subnet, r"^10\.250\.\d+\.0/24$")
        d = self.pair()
        self.assertEqual(d.ip, str(s.network.network_address + 2))
        page = self.client.get(f"/link/pair/{d.pk}/")
        self.assertContains(page, "data:image/png;base64")
        data = decode(page.context["app_text"])
        self.assertEqual((data["a"], data["g"], data["role"]), (f"{d.ip}/32", s.box_ip, "admin"))
        self.assertTrue(data["t"].startswith("ehsl_") and len(data["p"]) == 44)
        conf = self.client.get(f"/link/pair/{d.pk}/?download=conf").content.decode()
        self.assertIn(f"Address = {d.ip}/32", conf)
        self.assertIn(data["p"], conf)
        from agent.client import dry_agent
        self.assertEqual(dry_agent().state["link"]["peers"][0]["public_key"], d.public_key)
        self.client.post(f"/link/pair/{d.pk}/")                       # Done → secret wiped
        d.refresh_from_db()
        self.assertEqual(d.secret_enc, "")
        self.assertRedirects(self.client.get(f"/link/pair/{d.pk}/"), "/link/", fetch_redirect_response=False)

    def _token(self, d):
        return tunnel.secret(d)["token"]

    def test_the_relay_door_is_kept_open_and_each_phone_says_what_is_wrong(self):
        """TapTap K, 19 Dec 2026: relay green with 1 pair, phones still not connecting. The box's NAT closed its side
        once WireGuard stopped trying; and the page said nothing about where the phone got stuck."""
        from django.utils import timezone

        from agent.core import Agent
        d = self.pair()
        s = LinkSettings.get()
        s.relay_mode = "taptap"
        s.save()
        LinkDevice.objects.filter(pk=d.pk).update(relay={"host": "185.167.96.175", "phone_port": 40000,
                                                         "box_port": 40001}, secret_enc="", pairing_until=None)
        d.refresh_from_db()
        calls = []
        with mock.patch.object(tunnel, "agent_call", lambda cmd, **kw: calls.append((cmd, kw)) or {}):
            self.assertEqual(tunnel.keep_open(), 1)
        self.assertEqual(calls, [("link_keepopen", {"ips": [d.ip], "timeout": 10})])
        a = Agent.__new__(Agent)
        from agent.core import RecordingRunner
        a.runner, a.state = RecordingRunner(), {}
        self.assertEqual(a.cmd_link_keepopen(ips=[d.ip, "; rm -rf /"])["poked"], 1)   # addresses only
        LinkDevice.objects.filter(pk=d.pk).update(last_handshake=timezone.now())
        with mock.patch.object(tunnel, "agent_call", lambda cmd, **kw: calls.append(cmd) or {}):
            self.assertEqual(tunnel.keep_open(), 0)                                    # connected: nothing to do
        LinkDevice.objects.filter(pk=d.pk).update(last_handshake=None)
        d.refresh_from_db()

        def diag(**relay):
            s.reach = {"relay": {"ok": True, "pairs": 1, **relay}}
            s.save()
            return tunnel.relay_diagnosis(d, s)
        self.assertIn("not running", diag(program={"running": False, "ports": "40000-40999"})["text"])
        row = {"device": f"phone-{d.pk}", "box_seen": "", "phone_seen": ""}
        self.assertIn("box's side", diag(program={"running": True}, detail=[row])["text"])
        row["box_seen"] = "179.64.95.180:51821"
        self.assertIn("never reached it", diag(program={"running": True}, detail=[row])["text"])
        row["phone_seen"] = "41.223.1.2:5555"
        self.assertIn("pair the phone again", diag(program={"running": True}, detail=[row])["text"])
        r = self.client.get("/link/")                                                  # (the dry agent: a handshake now)
        self.assertContains(r, "Connected through")

    def test_token_only_works_through_its_own_tunnel(self):
        d = self.pair()
        tok = self._token(d)
        self.client.logout()
        h = {"HTTP_AUTHORIZATION": f"Link {tok}"}
        self.assertEqual(self.client.get("/api/v1/m/me", REMOTE_ADDR=d.ip, **h).json()["device"]["name"], "Galaxy")
        self.assertEqual(self.client.get("/api/v1/m/me", REMOTE_ADDR="192.168.1.50", **h).status_code, 401)
        tunnel.revoke(d)
        self.assertEqual(self.client.get("/api/v1/m/me", REMOTE_ADDR=d.ip, **h).status_code, 401)

    def test_view_only_phone_cannot_change_things(self):
        d = self.pair(role="viewer")
        tok = self._token(d)
        self.client.logout()
        h = {"HTTP_AUTHORIZATION": f"Link {tok}", "REMOTE_ADDR": d.ip}
        self.assertEqual(self.client.get("/api/v1/m/overview", **h).status_code, 200)
        r = self.client.post("/api/v1/m/shield/block", {"ip": "203.0.113.9"}, content_type="application/json", **h)
        self.assertEqual(r.status_code, 403)

    def test_mobile_api_with_a_full_control_phone(self):
        from apps.hotspot.models import Plan
        Plan.objects.create(name="1 hour", price=10, minutes=60)
        d = self.pair()
        tok = self._token(d)
        self.client.logout()
        h = {"HTTP_AUTHORIZATION": f"Link {tok}", "REMOTE_ADDR": d.ip}
        for ep in ("me", "overview", "live", "sales?days=3", "clients", "plans", "alerts", "events", "shield", "modules",
                   "printing"):
            self.assertEqual(self.client.get("/api/v1/m/" + ep, **h).status_code, 200, ep)
        plan = self.client.get("/api/v1/m/plans", **h).json()["plans"][0]["id"]
        r = self.client.post("/api/v1/m/vouchers", {"plan": plan, "quantity": 3}, content_type="application/json", **h)
        self.assertEqual(len(r.json()["codes"]), 3)
        self.assertEqual(self.client.get("/api/v1/m/overview", **h).json()["sales"]["today"], 30.0)
        ev = self.client.get("/api/v1/m/events?since=2000-01-01T00:00:00", **h).json()["events"]
        self.assertTrue(any(e["kind"] == "sale" for e in ev))
        r = self.client.post("/api/v1/m/modules/link", {"enabled": False}, content_type="application/json", **h)
        self.assertEqual(r.status_code, 400)                          # the app cannot cut its own branch
        r = self.client.post("/api/v1/m/system/reboot", {}, content_type="application/json", **h)
        self.assertEqual(r.status_code, 400)                          # needs confirm

    def test_web_app_and_admin_pages(self):
        for url in ("/link/", "/m/", "/m/manifest.webmanifest", "/m/sw.js", "/m/icon-192.png"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get("/api/v1/m/overview").status_code, 200)     # session (web app)

    def test_firewall_and_service_follow_the_module(self):
        from apps.core.services.config_builder import build_bundle
        from apps.network.models import Network, WanLink
        WanLink.objects.create(name="wan1", iface="eth0", proto="dhcp")
        Network.objects.create(name="office", iface="eth1", cidr="10.10.0.1/24", zone="lan", dhcp_enabled=False)
        s = LinkSettings.get()
        s.allow_lan = True
        s.save()
        b = build_bundle()
        self.assertIn("udp dport 51821", b["nft"])
        self.assertIn('iifname "ehs-link" oifname "eth1"', b["nft"])
        self.assertIn(f"ip saddr {s.subnet}", b["nft"])
        self.assertTrue(any("wg-quick@ehs-link" in c and "enable" in c for c in b["cmds"]))
        Module.objects.update_or_create(key="link", defaults={"enabled": False})
        invalidate()
        b = build_bundle()
        self.assertNotIn("51821", b["nft"])
        self.assertTrue(any("disable --now wg-quick@ehs-link" in c for c in b["cmds"]))


class ReachTests(TestCase):
    def test_classify(self):
        self.assertEqual(reach.classify("100.70.1.2"), "cgnat")
        self.assertEqual(reach.classify("192.168.1.2"), "private")
        self.assertEqual(reach.classify("41.223.1.9"), "public")

    def test_stun_parses_xor_mapped_address(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        srv.bind(("127.0.0.1", 0))

        def answer():
            data, addr = srv.recvfrom(1024)
            tid = data[8:20]
            port = 40123 ^ 0x2112
            ip = bytes(a ^ b for a, b in zip(socket.inet_aton("198.51.100.7"), struct.pack(">I", 0x2112A442)))
            attr = struct.pack(">HHBBH", 0x0020, 8, 0, 1, port) + ip
            srv.sendto(struct.pack(">HHI", 0x0101, len(attr), 0x2112A442) + tid + attr, addr)
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual(reach.stun(srv.getsockname()), ("198.51.100.7", 40123))
        srv.close()


class RelayTests(TestCase):
    """The relay forwards WireGuard-shaped packets both ways and refuses everything else."""

    def test_forwarding_and_signed_allocation(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ehs_relay", "relay/ehs_relay.py")
        R = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(R)
        hs = struct.pack("<I", 1) + b"\x11" * 144                 # handshake initiation: 148 bytes
        data = struct.pack("<I", 4) + b"\x22" * 60                # transport data

        async def run():
            relay = R.Relay("127.0.0.1", (47000, 47100))
            srv = R.Server(relay, {"default": "s3cret"}, "relay.test", None)
            ts = str(int(time.time()))
            bad = await srv.handle("POST", "/v1/alloc", {"box": "b1", "device": "p1", "ts": ts, "sig": "x"})
            self.assertEqual(bad[0], 403)
            ok = await srv.handle("POST", "/v1/alloc", {"box": "b1", "device": "p1", "ts": ts,
                                                         "sig": R.sign("s3cret", "default", "b1", "p1", ts)})
            self.assertEqual(ok[0], 200)
            pp, bp = ok[1]["phone_port"], ok[1]["box_port"]
            loop = asyncio.get_running_loop()
            got = {"box": [], "phone": []}

            class P(asyncio.DatagramProtocol):
                def __init__(self, k):
                    self.k = k

                def datagram_received(self, d, a):
                    got[self.k].append(d)
            box, _ = await loop.create_datagram_endpoint(lambda: P("box"), local_addr=("127.0.0.1", 0))
            phone, _ = await loop.create_datagram_endpoint(lambda: P("phone"), local_addr=("127.0.0.1", 0))
            box.sendto(data, ("127.0.0.1", bp))                   # box keepalive opens its side
            await asyncio.sleep(0.05)
            phone.sendto(hs, ("127.0.0.1", pp))
            phone.sendto(b"GET / HTTP/1.1\r\n\r\n" * 3, ("127.0.0.1", pp))   # not WireGuard: dropped
            await asyncio.sleep(0.05)
            box.sendto(data, ("127.0.0.1", bp))
            await asyncio.sleep(0.1)
            self.assertEqual(got["box"], [hs])
            self.assertEqual(got["phone"], [data])
            self.assertEqual(relay.pairs["default:b1:p1"].dropped, 1)
            again = await srv.handle("POST", "/v1/alloc", {"box": "b1", "device": "p1", "ts": ts,
                                                            "sig": R.sign("s3cret", "default", "b1", "p1", ts)})
            self.assertEqual((again[1]["phone_port"], again[1]["box_port"]), (pp, bp))   # stable ports
            box.close()
            phone.close()
            for k in list(relay.pairs):
                relay.close(k)
        asyncio.run(run())

    def test_box_signs_its_requests(self):
        s = LinkSettings.get()
        s.relay_mode, s.relay_url, s.relay_tenant = "own", "http://relay.test:51831", "acme"
        s.relay_secret = "s3cret"
        s.save()
        seen = {}

        def fake_post(url, body, headers=None, timeout=10):
            seen.update(url=url, body=body)
            return {"host": "relay.test", "phone_port": 40000, "box_port": 40001}
        with mock.patch.object(relayclient, "_post", fake_post), mock.patch("socket.gethostbyname", return_value="203.0.113.5"):
            r = relayclient.allocate("phone-1")
        b = seen["body"]
        import hashlib
        import hmac
        want = hmac.new(b"s3cret", f"acme|{b['box']}|phone-1|{b['ts']}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(b["sig"], want)
        self.assertNotIn("s3cret", json.dumps(b))
        self.assertEqual((r["ip"], r["box_port"]), ("203.0.113.5", 40001))


class TapTapRelayFallbackTests(TestCase):
    """TapTap K, 18 Dec 2026: the box's Link token was cancelled (the MikroTik's own TapTap script claimed the router),
    so the phone app got no relay ports — the box now asks with its signed fleet identity instead."""

    def setUp(self):
        from apps.taptap.models import TapTapLink
        s = LinkSettings.get()
        s.relay_mode = "taptap"
        s.save()
        t = TapTapLink.get()
        t.enabled, t.token, t.base_url = True, "ttl_cancelled", "https://taptap.test"
        t.save()

    def test_token_refused_then_signed(self):
        import io
        import urllib.error
        from apps.taptap import fleet
        sent = {}

        def refused(url, body, headers=None, timeout=10):
            raise relayclient.RelayError("relay refused: token unknown", code=401)

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=10):
            sent.update(url=req.full_url, body=json.loads(req.data), sig=req.headers.get("X-ehs-signature"),
                        raw=req.data)
            return Resp(json.dumps({"host": "relay.taptap.test", "phone_port": 41000, "box_port": 41001}).encode())
        with mock.patch.object(relayclient, "_post", refused), mock.patch("urllib.request.urlopen", urlopen), \
                mock.patch.object(fleet, "appliance_id", return_value="EHS-ABCD-EFGH-2345-JKLM"), \
                mock.patch("socket.gethostbyname", return_value="203.0.113.9"), \
                mock.patch("apps.taptap.license.relay_allowed", return_value=(True, "")):
            r = relayclient.allocate("phone-1")
        self.assertEqual((r["host"], r["phone_port"], r["box_port"]), ("relay.taptap.test", 41000, 41001))
        self.assertEqual(sent["url"], "https://taptap.test/api/appliance/v1/link-relay/alloc")
        self.assertEqual(sent["body"]["device"], "phone-1")
        self.assertEqual(sent["body"]["pub"], fleet.keys()[1])
        self.assertEqual(sent["sig"], fleet.sign(sent["raw"]))

    def test_other_refusals_are_not_hidden(self):
        def full(url, body, headers=None, timeout=10):
            raise relayclient.RelayError("relay refused: The relay is full.", code=503)
        with mock.patch.object(relayclient, "_post", full), \
                mock.patch("apps.taptap.license.relay_allowed", return_value=(True, "")):
            with self.assertRaisesMessage(relayclient.RelayError, "full"):
                relayclient.allocate("phone-1")


class PhoneAppDownloadTests(TestCase):
    def setUp(self):
        import tempfile
        cache.clear()
        on("link")
        self.tmp = tempfile.mkdtemp()

    def test_login_page_offers_the_app_once_it_is_on_the_box(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        with override_settings(DATA_DIR=self.tmp):
            self.assertNotContains(self.client.get("/login/"), "Get the EasyHotSpot app")
            self.assertContains(self.client.get("/m/get/"), "not on this box yet")
            self.assertEqual(self.client.get("/m/app.apk").status_code, 404)
            admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
            self.client.force_login(admin)
            r = self.client.post("/link/", {"action": "app_upload", "apk": SimpleUploadedFile(
                "EasyHotSpot-1.0.0.apk", b"PK\x03\x04" + b"x" * 2000)}, follow=True)
            self.assertContains(r, "Android app 1.0.0 uploaded")
            bad = self.client.post("/link/", {"action": "app_upload", "apk": SimpleUploadedFile("x.apk", b"MZ" + b"y" * 10)},
                                   follow=True)
            self.assertContains(bad, "not an Android app")
            self.client.logout()
            self.assertContains(self.client.get("/login/"), "Android 1.0.0")
            r = self.client.get("/m/app.apk")
            self.assertEqual(r["Content-Type"], "application/vnd.android.package-archive")
            self.assertEqual(b"".join(r.streaming_content)[:2], b"PK")
            self.assertContains(self.client.get("/m/get/"), "Download for Android")

    def test_fetch_from_github_release_checks_sha256(self):
        import hashlib
        from django.test import override_settings
        from apps.link.services import apk
        from apps.updates.services import UpdateError
        body = b"PK\x03\x04" + b"z" * 500
        good = hashlib.sha256(body).hexdigest()
        rel = [{"tag_name": "app-v1.2.0", "draft": False, "assets": [
            {"name": "EasyHotSpot-1.2.0.apk", "browser_download_url": "https://gh/apk"},
            {"name": "SHA256SUMS", "browser_download_url": "https://gh/sums"}]}]

        def dl(sums):
            return lambda url, s, limit: (f"{sums}  EasyHotSpot-1.2.0.apk\n".encode() if url.endswith("sums") else body)
        with override_settings(DATA_DIR=self.tmp), mock.patch("apps.updates.services.gh", return_value=rel):
            with mock.patch.object(apk, "_download", dl("0" * 64)):
                with self.assertRaises(UpdateError):
                    apk.fetch()
            self.assertIsNone(apk.path())
            with mock.patch.object(apk, "_download", dl(good)):
                self.assertEqual(apk.fetch()["version"], "1.2.0")
            self.assertEqual(apk.info()["sha256"], good)
