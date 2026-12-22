"""Proxy & cache: the engine over real sockets (pretend sites on 127.0.0.1), the rules, the firewall and DNS lines,
the service's database side, the accounting credit and the pages."""
import asyncio
import base64
import datetime
import os
import shutil
import subprocess
import tempfile
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.core.models import ApplianceSettings, Module
from apps.core.modules import invalidate
from apps.proxy import service
from apps.proxy.engine import server as S
from apps.proxy.engine import tls
from apps.proxy.engine.cache import SLICE, Store, lifetime
from apps.proxy.engine.http1 import Headers
from apps.proxy.engine.policy import Policy
from apps.proxy.engine.server import Engine, parse_range
from apps.proxy.models import (
    Credit,
    PersonSiteDay,
    ProxySettings,
    Recent,
    Rule,
    SiteDay,
)

BIG = os.urandom(2 * SLICE + 4321)


def rule(name, action, cats=(), sites=(), who="everyone", days=(), start="", end="", kbps=0, rid=None, **kw):
    return {"id": rid or name, "name": name, "action": action, "categories": list(cats), "sites": list(sites),
            "who": who, "days": list(days), "start": start, "end": end, "kbps": kbps, **kw}


class Sites:
    """Pretend web sites: counts the requests that reach them."""

    def __init__(self):
        self.seen = []

    async def handle(self, reader, writer):
        while True:
            try:
                raw = await reader.readuntil(b"\r\n\r\n")
            except Exception:
                return
            lines = raw.decode().split("\r\n")
            method, path = lines[0].split()[:2]
            h = {ln.split(":", 1)[0].lower(): ln.split(":", 1)[1].strip() for ln in lines[1:] if ":" in ln}
            self.seen.append((method, path, h))
            if "content-length" in h:
                await reader.readexactly(int(h["content-length"]))
            writer.write(self.answer(method, path, h))
            await writer.drain()
            if h.get("connection", "").lower() == "close":
                writer.close()
                return

    def answer(self, method, path, h):
        if path == "/app.js":
            if h.get("if-none-match") == '"v1"':
                return b'HTTP/1.1 304 Not Modified\r\nETag: "v1"\r\nCache-Control: max-age=60\r\n\r\n'
            body = b"x" * 1000
            return (b'HTTP/1.1 200 OK\r\nContent-Type: application/javascript\r\nCache-Control: max-age=60\r\n'
                    b'ETag: "v1"\r\nContent-Length: 1000\r\n\r\n' + body)
        if path == "/stale.js":
            if h.get("if-none-match") == '"s1"':
                return b'HTTP/1.1 304 Not Modified\r\nETag: "s1"\r\nCache-Control: max-age=0\r\n\r\n'
            return b'HTTP/1.1 200 OK\r\nCache-Control: max-age=0\r\nETag: "s1"\r\nContent-Length: 5\r\n\r\nstale'
        if path == "/me":
            return b"HTTP/1.1 200 OK\r\nCache-Control: max-age=600\r\nSet-Cookie: s=1\r\nContent-Length: 2\r\n\r\nme"
        if path == "/private":
            return b"HTTP/1.1 200 OK\r\nCache-Control: private, max-age=600\r\nContent-Length: 6\r\n\r\nsecret"
        if path == "/chunked":
            return (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nCache-Control: max-age=600\r\n\r\n"
                    b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n")
        if path == "/post":
            return b"HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\nok"
        if path.startswith(("/dl/", "/edgedl/", "/2026FallFCS/", "/firmware/")):
            r = h.get("range", "")
            if not r:
                return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(BIG) + BIG
            a, _, b = r[6:].partition("-")
            a, b = int(a), min(int(b) if b else len(BIG) - 1, len(BIG) - 1)
            return (b'HTTP/1.1 206 Partial Content\r\nETag: "d1"\r\nContent-Type: application/octet-stream\r\n'
                    b"Content-Range: bytes %d-%d/%d\r\nContent-Length: %d\r\n\r\n" % (a, b, len(BIG), b - a + 1)
                    + BIG[a:b + 1])
        if path == "/big":
            body = b"z" * (240 * 1024)
            return b"HTTP/1.1 200 OK\r\nCache-Control: no-store\r\nContent-Length: %d\r\n\r\n" % len(body) + body
        return b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"


async def echo(reader, writer):
    d = await reader.read(65536)
    writer.write(b"ECHO" + d[:8])
    await writer.drain()
    writer.close()


async def ask(port, raw, read_body=True):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(raw)
    await w.drain()
    head = (await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 10)).decode()
    body = b""
    hl = head.lower()
    if read_body:
        cl = [ln for ln in hl.split("\r\n") if ln.startswith("content-length:")]
        if cl:
            body = await asyncio.wait_for(r.readexactly(int(cl[0].split(":")[1])), 20)
        elif "transfer-encoding: chunked" in hl:
            while True:
                n = int((await r.readuntil(b"\r\n")).strip(), 16)
                if n == 0:
                    await r.readuntil(b"\r\n")
                    break
                body += await r.readexactly(n)
                await r.readexactly(2)
    w.close()
    return head, body


class Rig:
    """A proxy engine with pretend sites, all on 127.0.0.1."""

    def __init__(self, rules=(), **conf):
        self.rules, self.conf = list(rules), conf

    async def __aenter__(self):
        self.sites = Sites()
        self.site = await asyncio.start_server(self.sites.handle, "127.0.0.1", 0)
        self.sp = self.site.sockets[0].getsockname()[1]
        self.tl = await asyncio.start_server(echo, "127.0.0.1", 0)
        self.tp = self.tl.sockets[0].getsockname()[1]
        self.dir = tempfile.mkdtemp()
        self.resolved = {}

        async def resolver(host):
            return self.resolved.get(host, ["127.0.0.1"])
        self.dst = ("127.0.0.1", self.sp)
        self.e = Engine(store=Store(self.dir, 1 << 30), resolver=resolver, allow_private=True,
                        orig_dst=lambda w: self.dst)
        self.e.configure(self.conf, self.rules)
        self.patch = mock.patch.multiple(S, WEB_PORTS=S.WEB_PORTS | {self.sp}, TUNNEL_PORTS=S.TUNNEL_PORTS | {self.tp})
        self.patch.start()
        self.ep, self.wp, self.tlsp = await self.e.start("127.0.0.1", 0, 0, 0)
        return self

    async def __aexit__(self, *a):
        self.patch.stop()
        await self.e.close()
        for s in (self.site, self.tl):
            s.close()
            if hasattr(s, "close_clients"):
                s.close_clients()
        shutil.rmtree(self.dir, ignore_errors=True)

    def get(self, path, host="site.test", extra=""):
        return f"GET http://{host}:{self.sp}{path} HTTP/1.1\r\nHost: {host}\r\n{extra}\r\n".encode()

    def tget(self, path, host, extra=""):
        return f"GET {path} HTTP/1.1\r\nHost: {host}\r\n{extra}\r\n".encode()


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 60))


class EngineCacheTests(SimpleTestCase):
    def test_kept_served_revalidated_and_never_keeps_private_things(self):
        async def go():
            async with Rig() as x:
                h, b = await ask(x.ep, x.get("/app.js", extra="Accept-Encoding: gzip\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 200") and len(b) == 1000)
                n = len(x.sites.seen)
                h, b = await ask(x.ep, x.get("/app.js", extra="Accept-Encoding: gzip\r\n"))
                self.assertIn("X-Cache: HIT", h)
                self.assertEqual(len(b), 1000)
                self.assertEqual(len(x.sites.seen), n)                       # the site was not asked again
                h, _ = await ask(x.ep, x.get("/app.js", extra='Accept-Encoding: gzip\r\nIf-None-Match: "v1"\r\n'))
                self.assertTrue(h.startswith("HTTP/1.1 304"))                # the browser's own copy is good
                h, b = await ask(x.ep, x.get("/app.js", extra="Accept-Encoding: gzip\r\nRange: bytes=10-19\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 206") and b == b"x" * 10)
                await ask(x.ep, x.get("/stale.js"))                          # max-age=0: checked with the site…
                n = len(x.sites.seen)
                h, b = await ask(x.ep, x.get("/stale.js"))
                self.assertIn("X-Cache: HIT", h)
                self.assertEqual(b, b"stale")
                self.assertEqual(x.sites.seen[n][2].get("if-none-match"), '"s1"')   # …with If-None-Match → 304
                for path, body in (("/private", b"secret"), ("/me", b"me")):
                    await ask(x.ep, x.get(path))
                    h, b = await ask(x.ep, x.get(path))
                    self.assertNotIn("X-Cache", h)
                    self.assertEqual(b, body)
                h, b = await ask(x.ep, x.get("/chunked"))
                self.assertEqual(b, b"hello world")
                h, b = await ask(x.ep, x.get("/chunked"))
                self.assertIn("X-Cache: HIT", h)
                self.assertEqual(b, b"hello world")
                h, b = await ask(x.ep, f"POST http://site.test:{x.sp}/post HTTP/1.1\r\nHost: site.test\r\n"
                                       f"Content-Length: 4\r\n\r\ndata".encode())
                self.assertTrue(h.startswith("HTTP/1.1 201") and b == b"ok")
                self.assertGreater(x.e.counts.total["cached"], 0)
        run(go())

    def test_update_cache_fetches_each_slice_once_whatever_the_mirror(self):
        async def go():
            async with Rig() as x:
                host = "dl.delivery.mp.microsoft.com"
                h, b = await ask(x.wp, x.tget("/dl/kb1.cab?a=1", host, "Range: bytes=1000-1500000\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 206"))
                self.assertEqual(b, BIG[1000:1500001])
                h, b = await ask(x.wp, x.tget("/dl/kb1.cab?a=2", host))
                self.assertEqual(b, BIG)
                fetched = len(x.sites.seen)
                self.assertEqual(fetched, 3)                                 # three slices, each fetched once
                h, b = await ask(x.wp, x.tget("/dl/kb1.cab", "7.tlu.dl.delivery.mp.microsoft.com"))
                self.assertEqual(b, BIG)
                self.assertEqual(len(x.sites.seen), fetched)                 # another mirror: all from the disk
                self.assertGreaterEqual(x.e.counts.total["cached"], len(BIG))
                h, b = await ask(x.wp, x.tget("/dl/kb1.cab", host, f"Range: bytes={len(BIG) + 5}-\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 416"))
        run(go())

    def test_one_copy_whatever_node_google_or_apple_sent_the_phone_to(self):
        """TapTap K, 21 Dec 2026: 46.8 GB on gvt1.com and nothing from the box — every phone is sent to its own
        "rN---sn-….gvt1.com" node with its own query string, and each node was kept as a different file."""
        async def go():
            async with Rig() as x:
                h, b = await ask(x.wp, x.tget("/edgedl/android/apk/x.apk?mip=196.1.2.3&mm=28&mn=sn-4g5e6nsz",
                                              "r3---sn-4g5e6nsz.gvt1.com"))
                self.assertEqual(b, BIG)
                fetched = len(x.sites.seen)
                for host in ("r1---sn-hgn7yn7z.gvt1.com", "redirector.gvt1.com", "r7.sn-ab5l6nr6.gvt1.com"):
                    h, b = await ask(x.wp, x.tget("/edgedl/android/apk/x.apk?mip=41.2.3.4&mn=sn-other", host))
                    self.assertEqual(b, BIG, host)
                self.assertEqual(len(x.sites.seen), fetched)                 # the other phones: all from the disk
                h, b = await ask(x.wp, x.tget("/2026FallFCS/patches/ios.zip", "updates-http.cdn-apple.com"))
                n = len(x.sites.seen)
                h, b = await ask(x.wp, x.tget("/2026FallFCS/patches/ios.zip?x=1", "updates.cdn-apple.com"))
                self.assertEqual((b, len(x.sites.seen)), (BIG, n))
                h, b = await ask(x.wp, x.tget("/firmware/SM-A145F/full.zip?px-time=1&px-hash=a",
                                              "fota-cloud-dn.ospserver.net"))
                self.assertEqual(b, BIG)                                     # Samsung's own phone updates
                self.assertIn("phones", x.e.conf["groups"])
        run(go())

    def test_what_the_box_has_comes_at_full_speed_whatever_the_speed_rule(self):
        """A piece on the box's disk costs no internet: a speed rule on updates slows only what must be fetched."""
        async def go():
            async with Rig([rule("slow updates", "limit", cats=["updates"], kbps=64)]) as x:
                host = "r3---sn-4g5e6nsz.gvt1.com"
                key = x.e._dl_key("google", f"{host}:80", "/edgedl/b.apk")
                x.e.store.dl_start(key, len(BIG), [], '"e1"', None, host=host)
                for n in range(0, len(BIG), SLICE):
                    x.e.store.put_slice(key, n // SLICE, BIG[n:n + SLICE])
                x.dst = ("127.0.0.1", 80)
                t = time.monotonic()
                h, b = await ask(x.wp, x.tget("/edgedl/b.apk", host))
                self.assertEqual(b, BIG)
                self.assertLess(time.monotonic() - t, 5)                    # 2 MB at 64 kbit/s: over four minutes
        run(go())

    def test_files_kept_under_the_old_key_are_still_given(self):
        async def go():
            async with Rig() as x:
                host = "r3---sn-4g5e6nsz.gvt1.com:80"
                old = x.e._dl_key_before("google", host, "/edgedl/a.apk")
                self.assertNotEqual(old, x.e._dl_key("google", host, "/edgedl/a.apk"))
                x.e.store.dl_start(old, len(BIG), [["Content-Type", "application/vnd.android.package-archive"]],
                                   '"e1"', None, host="r3---sn-4g5e6nsz.gvt1.com")
                for n in range(0, len(BIG), SLICE):
                    x.e.store.put_slice(old, n // SLICE, BIG[n:n + SLICE])
                x.dst = ("127.0.0.1", 80)
                h, b = await ask(x.wp, x.tget("/edgedl/a.apk", "r3---sn-4g5e6nsz.gvt1.com", "Range: bytes=10-99\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 206"), h)
                self.assertEqual(b, BIG[10:100])
                self.assertEqual(x.sites.seen, [])                           # nothing asked of the site
        run(go())

    def test_a_routers_customers_sent_straight_to_the_cache_port(self):
        """TapTap K: a MikroTik dst-nats its customers' web to the box's cache port — the connection is not redirected
        on the box, so the site comes from the Host header (looked up), and updates are kept and served."""
        async def go():
            async with Rig() as x:
                x.dst = ("127.0.0.1", x.wp)                                  # "where it was going": the box itself
                host = f"dl.delivery.mp.microsoft.com:{x.sp}"
                h, b = await ask(x.wp, x.tget("/dl/kb9.cab", host))
                self.assertTrue(h.startswith("HTTP/1.1 200"), h)
                self.assertEqual(b, BIG)
                n = len(x.sites.seen)
                h, b = await ask(x.wp, x.tget("/dl/kb9.cab", host))
                self.assertEqual(b, BIG)
                self.assertEqual(len(x.sites.seen), n)                       # the second device: from the disk
                h, _ = await ask(x.wp, x.tget("/x", ""))
                self.assertTrue(h.startswith("HTTP/1.1 400"))                # no Host: nothing to guess
        run(go())

    def test_a_fake_host_header_never_fills_the_cache(self):
        async def go():
            async with Rig() as x:
                x.resolved["dl.delivery.mp.microsoft.com"] = ["203.0.113.9"]   # not where the device was going
                for _ in range(2):
                    h, b = await ask(x.wp, x.tget("/dl/evil.cab", "dl.delivery.mp.microsoft.com"))
                    self.assertEqual(b, BIG)
                    self.assertNotIn("X-Cache", h)
                self.assertEqual(len(x.sites.seen), 2)                       # passed through both times
                self.assertEqual(x.e.store.summary()["dl_items"], 0)
        run(go())


class EngineRuleTests(SimpleTestCase):
    def test_block_limit_and_allow(self):
        rules = [rule("Calls", "allow", ["messaging"], rid="a"), rule("No video", "block", ["video"], rid="b"),
                 rule("Slow", "limit", sites=["slow.test"], kbps=640, rid="c")]

        async def go():
            async with Rig(rules, block_message="Not on our Wi-Fi") as x:
                h, b = await ask(x.ep, x.get("/app.js", "m.youtube.com"))
                self.assertTrue(h.startswith("HTTP/1.1 403"))
                self.assertIn(b"Not on our Wi-Fi", b)
                self.assertIn(b"No video", b)
                t0 = time.monotonic()
                h, b = await ask(x.ep, x.get("/big", "slow.test"))
                self.assertEqual(len(b), 240 * 1024)
                self.assertGreater(time.monotonic() - t0, 1.5)              # 240 KB at 80 KB/s, minus the burst
                h, b = await ask(x.ep, x.get("/app.js", "web.whatsapp.com"))
                self.assertTrue(h.startswith("HTTP/1.1 200"))
                self.assertEqual(x.e.counts.rules, {"b": 1, "c": 1, "a": 1})
        run(go())

    def test_secure_sites_by_name_and_other_protocols_pass(self):
        async def go():
            async with Rig([rule("No video", "block", ["video"])]) as x:
                x.dst = ("127.0.0.1", x.tp)
                r, w = await asyncio.open_connection("127.0.0.1", x.tlsp)
                w.write(tls.client_hello("www.netflix.com"))
                self.assertEqual(await r.read(100), tls.ALERT_ACCESS_DENIED)
                hello = tls.client_hello("bank.gm")
                r, w = await asyncio.open_connection("127.0.0.1", x.tlsp)
                w.write(hello)
                self.assertEqual(await r.read(100), b"ECHO" + hello[:8])     # passed through, untouched
                r, w = await asyncio.open_connection("127.0.0.1", x.tlsp)
                w.write(b"WA\x02\x05noise!")                                  # WhatsApp's own protocol on 443
                self.assertEqual(await r.read(100), b"ECHOWA\x02\x05noise!"[:12])
                self.assertEqual(x.e.counts.sites["netflix.com"][3], 1)
        run(go())

    def test_office_proxy_tunnels_and_safety(self):
        async def go():
            async with Rig() as x:
                r, w = await asyncio.open_connection("127.0.0.1", x.ep)
                w.write(f"CONNECT bank.gm:{x.tp} HTTP/1.1\r\nHost: bank.gm\r\n\r\n".encode())
                self.assertIn(b"200", await r.readuntil(b"\r\n\r\n"))
                w.write(b"hello")
                self.assertEqual(await r.read(100), b"ECHOhello")
                h, _ = await ask(x.ep, b"CONNECT mail.example.com:25 HTTP/1.1\r\n\r\n")
                self.assertTrue(h.startswith("HTTP/1.1 403"))                 # not a web port
                h, b = await ask(x.ep, f"GET http://site.test:{x.sp}/app.js HTTP/1.1\r\n\r\n".encode())
                self.assertTrue(h.startswith("HTTP/1.1 200"))
                x.e.allow_private = False                                    # the real rule: internet only
                h, b = await ask(x.ep, x.get("/app.js", "intranet.test"))
                self.assertTrue(h.startswith("HTTP/1.1 403"))
                self.assertIn(b"internet", b)
                self.assertFalse(x.e.allowed("10.0.0.5"))
                self.assertFalse(x.e.allowed("100.64.1.1"))
                self.assertTrue(x.e.allowed("8.8.8.8"))
                h, b = await ask(x.ep, b"GET /wpad.dat HTTP/1.1\r\nHost: wpad\r\n\r\n")
                self.assertIn("application/x-ns-proxy-autoconfig", h)
                self.assertIn(b'PROXY 127.0.0.1:3128; DIRECT', b)
                h, _ = await ask(x.ep, b"GET https://bank.gm/ HTTP/1.1\r\n\r\n")
                self.assertTrue(h.startswith("HTTP/1.1 400"))
        run(go())

    def test_office_proxy_sign_in(self):
        async def check(user, pw, mode):
            return {"person": f"Staff {user}", "staff": True, "user": user} if pw == "right" else None

        async def go():
            async with Rig(login="staff") as x:
                x.e.auth = check
                h, _ = await ask(x.ep, x.get("/app.js"))
                self.assertTrue(h.startswith("HTTP/1.1 407"))
                self.assertIn("Proxy-Authenticate: Basic", h)
                bad = base64.b64encode(b"awa:wrong").decode()
                h, _ = await ask(x.ep, x.get("/app.js", extra=f"Proxy-Authorization: Basic {bad}\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 407"))
                good = base64.b64encode(b"awa:right").decode()
                h, _ = await ask(x.ep, x.get("/app.js", extra=f"Proxy-Authorization: Basic {good}\r\n"))
                self.assertTrue(h.startswith("HTTP/1.1 200"))
                self.assertIn(("Staff awa", "site.test"), x.e.counts.people)
        run(go())


class PolicyTests(SimpleTestCase):
    def test_first_match_people_and_hours(self):
        p = Policy([
            rule("WhatsApp", "allow", ["messaging"]),
            rule("Trial video", "limit", ["video"], who="trial", kbps=256),
            rule("Peak", "limit", ["video"], who="customers", start="18:00", end="23:00", kbps=1024),
            rule("Night games", "block", ["games"], start="22:00", end="06:00"),
            rule("Plan X", "block", sites=["netflix.com"], who="plans", plans=["p1"]),
            rule("Office", "block", ["social"], who="office", days=[0, 1, 2, 3, 4], start="08:00", end="17:00"),
        ])
        mon_20 = datetime.datetime(2026, 12, 14, 20, 0)
        mon_10 = datetime.datetime(2026, 12, 14, 10, 0)
        voucher = {"kind": "voucher", "plan": "p2", "zone": "hotspot"}
        self.assertEqual(p.decide(voucher, "rr1.googlevideo.com", mon_20)["kbps"], 1024)
        self.assertEqual(p.decide(voucher, "rr1.googlevideo.com", mon_10)["action"], "pass")
        self.assertEqual(p.decide({"kind": "trial"}, "tiktok.com", mon_10)["kbps"], 256)
        self.assertEqual(p.decide(voucher, "web.whatsapp.com", mon_20)["rule"]["name"], "WhatsApp")
        self.assertEqual(p.decide(voucher, "steampowered.com", datetime.datetime(2026, 12, 14, 2, 0))["action"],
                         "block")                                            # 22:00–06:00 goes past midnight
        self.assertEqual(p.decide(voucher, "steampowered.com", mon_20)["action"], "pass")
        self.assertEqual(p.decide({**voucher, "plan": "p1"}, "www.netflix.com", mon_10)["action"], "block")
        self.assertEqual(p.decide({"zone": "lan"}, "facebook.com", mon_10)["action"], "block")
        self.assertEqual(p.decide({"zone": "lan"}, "facebook.com", datetime.datetime(2026, 12, 19, 10))["action"],
                         "pass")                                             # Saturday
        self.assertEqual(p.decide(voucher, "notyoutube.com", mon_20)["action"], "pass")   # suffix, not substring

    def test_reading_the_site_name_and_cache_rules(self):
        from apps.proxy.engine.tls import sni
        hello = tls.client_hello("www.Example.COM")
        self.assertEqual(sni(hello[5:]), "www.example.com")
        self.assertEqual(sni(b"\x01\x00\x00\x05abcde"), "")
        self.assertEqual(parse_range("bytes=0-9", 100), (0, 9))
        self.assertEqual(parse_range("bytes=-10", 100), (90, 99))
        self.assertEqual(parse_range("bytes=100-", 100), "bad")
        self.assertIsNone(parse_range("bytes=0-1,5-6", 100))
        self.assertIsNone(lifetime(Headers([("Cache-Control", "no-store")])))
        self.assertEqual(lifetime(Headers([("Cache-Control", "max-age=60")])), 60)
        self.assertIsNone(lifetime(Headers([])))                             # nothing to go by: not kept
        self.assertEqual(lifetime(Headers([("ETag", '"a"')])), 0)            # kept, checked every time


CFG_LANS = {"lans": [{"name": "hs", "iface": "br-hs", "cidr": "10.5.50.1/24", "zone": "hotspot",
                      "dhcp": {"start": "10.5.50.10", "end": "10.5.50.250"}},
                     {"name": "office", "iface": "br-lan", "cidr": "10.10.10.1/24", "zone": "lan",
                      "dhcp": {"start": "10.10.10.10", "end": "10.10.10.250"}}],
            "wans": [{"name": "wan", "iface": "eth0", "mark": 1}], "hotspot": {"ifaces": ["br-hs"]},
            "dns": {"local_domain": "lan"}}


class FirewallTests(SimpleTestCase):
    def test_redirects_counting_and_guards(self):
        from engine import dnsmasq, nft
        cfg = {**CFG_LANS, "proxy": {"enabled": True, "web": ["br-hs", "br-lan"], "tls": ["br-hs"],
                                     "office": ["br-lan"], "quic": ["br-hs"], "wpad": True, "port_explicit": 3128,
                                     "port_web": 3129, "port_tls": 3130}}
        text = nft.render(cfg)
        dst = text.split("chain dstnat")[1].split("chain ids_guard")[0]
        # customers only, after the portal itself and before "logged in: return"
        self.assertLess(dst.index("fib daddr type local return"), dst.index("redirect to :3129"))
        self.assertLess(dst.index("redirect to :3130"), dst.index("ip saddr @hs_auth return"))
        self.assertIn('iifname "br-hs" ip saddr @hs_auth ip daddr != @local_nets tcp dport 80 counter redirect to :3129',
                      dst)
        self.assertIn('iifname "br-lan" ether saddr != @no_inet_mac fib daddr type != local ip daddr != @local_nets'
                      ' tcp dport 80 counter redirect to :3129', dst)
        inp = text.split("chain input")[1].split("chain forward")[0]
        self.assertLess(inp.index("proxy: customer upload"), inp.index("ct state established"))
        self.assertLess(inp.index("proxy: Shield quarantine"), inp.index("ct state established"))
        self.assertIn("proxy: paid address used by another device", inp)
        self.assertIn('iifname "br-lan" tcp dport 3128 counter accept', inp)
        self.assertIn("ct reply proto-src { 3128, 3129, 3130 } ip daddr @hs_acct_dl", text)
        self.assertIn('iifname "br-hs" udp dport 443 counter reject comment "proxy: QUIC back to TCP"', text)
        if shutil.which("nft"):
            r = subprocess.run(["nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if "Operation not permitted" not in r.stderr:
                self.assertEqual(r.returncode, 0, r.stderr)
        d = dnsmasq.render(cfg)
        self.assertIn('dhcp-option=tag:br-lan,252,"http://10.10.10.1:3128/wpad.dat"', d)
        self.assertIn("interface-name=wpad.lan,br-lan", d)
        self.assertNotIn("tag:br-hs,252", d)
        off = nft.render({**CFG_LANS, "proxy": {"enabled": False}})
        self.assertNotIn("3129", off)
        self.assertNotIn("chain output", off)


class ServiceTests(TestCase):
    def setUp(self):
        from apps.hotspot.models import Plan, Session, Voucher
        from apps.network.models import Network
        Module.objects.update_or_create(key="proxy", defaults={"enabled": True})
        invalidate()
        self.net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.5.50.1/24", zone="hotspot",
                                          dhcp_enabled=False)
        self.office = Network.objects.create(name="Office", iface="br-lan", cidr="10.10.10.1/24", zone="lan",
                                             dhcp_enabled=False)
        self.plan = Plan.objects.create(name="Day", price=25)
        self.v = Voucher.objects.create(code="55501234", plan=self.plan)
        self.s = Session.objects.create(voucher=self.v, ip="10.5.50.23", mac="aa:bb:cc:00:00:01", network=self.net)

    def tearDown(self):
        invalidate()

    def test_who_flush_and_free_cache(self):
        sessions, nets = service.who_now()
        self.assertEqual(sessions["10.5.50.23"]["person"], "Voucher 55501234")
        self.assertEqual(sessions["10.5.50.23"]["plan"], str(self.plan.pk))
        e = Engine(allow_private=True)
        e.who.update(sessions, nets)
        who = e.ident("10.5.50.23")
        self.assertEqual((who["kind"], who["zone"]), ("voucher", "hotspot"))
        self.assertEqual(e.ident("10.10.10.7")["zone"], "lan")
        r = Rule.objects.create(name="No video", action="block", categories=["video"])
        e.counts.add(who, "rr1.googlevideo.com", bytes_=0, action="block", rule={"id": str(r.pk)})
        e.counts.add(who, "dl.delivery.mp.microsoft.com", bytes_=5000, cached=4000, action="hit")
        e.counts.log(who, "dl.delivery.mp.microsoft.com", "/x.cab", "web", "hit", None, 200, 5000, 12)
        service.flush(e.counts.drain())
        e.counts.add(who, "dl.delivery.mp.microsoft.com", bytes_=1000, cached=1000, action="hit")
        service.flush(e.counts.drain())
        day = SiteDay.objects.get(site="microsoft.com")
        self.assertEqual((day.bytes, day.cached, day.requests, day.category), (6000, 5000, 2, "updates"))
        self.assertEqual(SiteDay.objects.get(site="googlevideo.com").blocked, 1)
        self.assertEqual(PersonSiteDay.objects.get(person="Voucher 55501234", site="microsoft.com").bytes, 6000)
        self.assertEqual(Recent.objects.get().person, "Voucher 55501234")
        self.assertEqual(Rule.objects.get(pk=r.pk).hits, 1)
        self.assertEqual(Credit.objects.get(ip="10.5.50.23").bytes, 5000)
        # the accounting tick: the cache's bytes are free only when the setting says so
        from apps.hotspot.services import accounting
        counters = {"10.5.50.23": {"up": 1000, "down": 9000}}
        with mock.patch("agent.client.call", return_value=counters):
            accounting.tick()
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_bytes, 10000)                     # setting off: everything counted
        ProxySettings.get(); ProxySettings.objects.update(free_cache=True)
        counters["10.5.50.23"] = {"up": 2000, "down": 17000}            # 9 000 more, 5 000 of it from the cache
        with mock.patch("agent.client.call", return_value=counters):
            accounting.tick()
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_bytes, 14000)
        self.assertEqual(Credit.objects.get(ip="10.5.50.23").bytes, 0)

    def test_sign_in_and_config(self):
        from apps.core.services.config_builder import build_bundle, build_cfg
        from apps.hotspot.models import Member
        from apps.network.models import WanLink
        WanLink.objects.create(name="fibre", iface="eth0", proto="dhcp")
        get_user_model().objects.create_user("awa", "a@x.gm", "pw-staff")
        m = Member(username="lamin", plan=self.plan)
        m.set_password("pw-member")
        m.save()
        self.assertTrue(service.check_login("awa", "pw-staff", "staff")["staff"])
        self.assertIsNone(service.check_login("lamin", "pw-member", "staff"))
        self.assertEqual(service.check_login("lamin", "pw-member", "people")["person"], "Member lamin")
        self.assertIsNone(service.check_login("lamin", "wrong", "people"))
        st = ProxySettings.get()
        st.web_networks, st.tls_networks, st.office_networks = [str(self.net.pk)], [str(self.net.pk)], [str(self.office.pk)]
        st.save()
        cfg = build_cfg()
        self.assertEqual(cfg["proxy"]["web"], ["br-hs"])
        self.assertEqual(cfg["proxy"]["office"], ["br-lan"])
        self.assertEqual(cfg["proxy"]["quic"], ["br-hs"])
        self.assertTrue(cfg["proxy"]["wpad"])
        bundle = build_bundle(cfg)
        self.assertIn("systemctl enable --now ehs-proxy", " ".join(bundle["cmds"]))
        self.assertIn('iifname "br-hs" ip saddr @hs_auth ip daddr != @local_nets tcp dport 443 counter redirect to :3130',
                      bundle["nft"])
        Module.objects.filter(key="proxy").update(enabled=False)
        invalidate()
        cfg = build_cfg()
        self.assertEqual(cfg["proxy"], {"enabled": False})
        self.assertIn("systemctl disable --now ehs-proxy", " ".join(build_bundle(cfg)["cmds"]))

    def test_the_service_starts_and_reports(self):
        tmp = tempfile.mkdtemp()
        Rule.objects.create(name="No video", action="block", categories=["video"])
        who = service.who_now()          # read here: inside the event loop Django would use another connection

        async def go(svc):
            await svc.engine.start("127.0.0.1", 0, 0, 0)
            await svc.round(0)
            await svc.engine.close()
        try:
            with mock.patch.dict(os.environ, {"EHS_PROXY_CACHE": tmp}):
                svc = service.Service("127.0.0.1", ports=(0, 0, 0))
                with mock.patch.object(service, "who_now", lambda: who), \
                        mock.patch.object(service.Service, "reload", lambda self, st=None: False):
                    asyncio.run(go(svc))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(svc.engine.policy.rules[0]["name"], "No video")
        self.assertIn("10.5.50.23", svc.engine.who.sessions)
        h = service.health()
        self.assertIsNotNone(h)
        self.assertEqual(h["active"], 0)
        self.assertEqual(h["cache"]["bytes"], 0)


class PageTests(TestCase):
    def setUp(self):
        Module.objects.update_or_create(key="proxy", defaults={"enabled": True})
        invalidate()
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        from apps.network.models import Network
        self.net = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.5.50.1/24", zone="hotspot")
        today = timezone.localdate()
        SiteDay.objects.create(day=today, site="googlevideo.com", category="video", requests=9, bytes=9 << 20,
                               blocked=2)
        SiteDay.objects.create(day=today, site="microsoft.com", category="updates", requests=4, bytes=3 << 30,
                               cached=2 << 30)
        PersonSiteDay.objects.create(day=today, person="Voucher 55501234", site="googlevideo.com", bytes=9 << 20)
        Recent.objects.create(client="10.5.50.23", person="Voucher 55501234", site="microsoft.com", path="/a.cab",
                              kind="web", action="hit", status=200, bytes=1000)

    def tearDown(self):
        invalidate()

    def test_every_page_opens(self):
        ProxySettings.get(); ProxySettings.objects.update(cost_per_gb=50)
        for url, text in (("/proxy/", "100.0 GMD"), ("/proxy/?days=7", "Where the data goes"),
                          ("/proxy/rules/", "Ready-made rules"), ("/proxy/rules/?edit=new", "New rule"),
                          ("/proxy/sites/", "googlevideo.com"), ("/proxy/sites/?cat=video", "googlevideo.com"),
                          ("/proxy/sites/?person=Voucher%2055501234", "Voucher 55501234"),
                          ("/proxy/cache/", "The update cache"), ("/proxy/log/", "a.cab"),
                          ("/proxy/log/?action=block", "Nothing yet"), ("/proxy/settings/", "Where the proxy works")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, text, msg_prefix=url)

    def test_rules_starters_and_the_tester(self):
        self.client.post("/proxy/rules/", {"action": "starter", "i": "1"})       # no ads
        self.client.post("/proxy/rules/", {"action": "starter", "i": "1"})       # once only
        self.assertEqual(Rule.objects.filter(name="No ads & trackers").count(), 1)
        self.client.post("/proxy/rules/", {"action": "rule", "name": "Evening video", "rule_action": "limit",
                                           "categories": ["video"], "who": "customers", "start": "18:00",
                                           "end": "23:00", "limit_kbps": "768", "order": "5"})
        r = Rule.objects.get(name="Evening video")
        self.assertEqual((r.limit_kbps, r.start.hour, r.categories), (768, 18, ["video"]))
        page = self.client.get("/proxy/rules/?try=youtube.com&as=voucher&when=20:30").content.decode()
        self.assertIn("slowed to 768 kbit/s", page)
        self.assertIn("Evening video", page)
        page = self.client.get("/proxy/rules/?try=youtube.com&as=voucher&when=10:00").content.decode()
        self.assertIn("goes through at full speed", page)
        page = self.client.get("/proxy/rules/?try=doubleclick.net&as=office").content.decode()
        self.assertIn("No ads &amp; trackers", page)
        r = self.client.post("/proxy/rules/", {"action": "rule", "name": "Everything", "rule_action": "block",
                                               "who": "everyone"}, follow=True)
        self.assertContains(r, "would block every site for everyone")
        self.assertFalse(Rule.objects.filter(name="Everything").exists())
        first = Rule.objects.order_by("order").first()
        self.client.post("/proxy/rules/", {"action": "rule_down", "id": first.pk})
        self.assertNotEqual(Rule.objects.order_by("order").first().pk, first.pk)

    def test_settings_mark_the_firewall_changed_and_the_pac_file(self):
        ApplianceSettings.objects.update(config_dirty=False)
        self.client.post("/proxy/settings/", {"action": "settings", "web": [str(self.net.pk)], "login": "staff",
                                              "cache_on": "on", "downloads_on": "on", "groups": ["windows", "apple"],
                                              "cache_gb": "50", "max_object_mb": "100", "download_days": "30",
                                              "keep_days": "7", "cost_per_gb": "45.5", "currency": "GMD"})
        st = ProxySettings.get()
        self.assertEqual((st.web_networks, st.login, st.cache_gb, st.download_groups, float(st.cost_per_gb)),
                         ([str(self.net.pk)], "staff", 50, ["windows", "apple"], 45.5))
        self.assertFalse(st.free_cache)
        self.assertTrue(ApplianceSettings.get().config_dirty)
        r = self.client.get("/wpad.dat", HTTP_HOST="10.10.10.1")
        self.assertEqual(r["Content-Type"], "application/x-ns-proxy-autoconfig")
        self.assertContains(r, "PROXY 10.10.10.1:3128; DIRECT")
        self.client.logout()
        self.assertEqual(self.client.get("/proxy.pac", HTTP_HOST="10.10.10.1").status_code, 200)   # no sign-in
        Module.objects.filter(key="proxy").update(enabled=False)
        invalidate()
        self.assertEqual(self.client.get("/wpad.dat").status_code, 404)

    def test_wanted_service(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertIn("ehs-proxy", out.getvalue())
