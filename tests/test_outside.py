"""The address on the box's screen, and the box from anywhere: who gets through the door, and who never does."""
import asyncio
import datetime
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.docker.share.client import Client
from apps.network import myaddress
from apps.outside import door, relay
from apps.outside.models import OutsideKey, OutsideSettings, OutsideTicket, OutsideVisit

URL = "https://box-ab12cd.apps.example"


def port(iface, ip, prefix=24, up=True, second=False):
    return {"iface": iface, "ip": ip, "prefix": prefix, "up": up, "second": second}


class AddressTests(TestCase):
    def rows(self, addrs, ways=None):
        return [r["ip"] for r in myaddress.places(lambda: (addrs, ways or {})) if r["opens"]]

    def wan(self, iface="enp1s0", **kw):
        from apps.network.models import WanLink
        return WanLink.objects.create(name=kw.pop("name", "Main"), iface=iface, proto=kw.pop("proto", "dhcp"), **kw)

    def net(self, name, iface, cidr, zone="lan"):
        from apps.network.models import Network
        return Network.objects.create(name=name, iface=iface, cidr=cidr, zone=zone, dhcp_enabled=False)

    def test_the_networks_inside_the_box_are_never_shown(self):
        self.wan()
        got = self.rows([port("lo", "127.0.0.1", 8), port("br-0123456789ab", "172.18.0.1", 16), port("docker0", "172.17.0.1", 16), port("virbr0", "192.168.122.1"),
                         port("wg0", "10.250.1.1"), port("enp1s0", "192.168.100.57"), port("eno9", "169.254.3.3", 16)], {"enp1s0": ""})
        self.assertEqual(got, ["192.168.100.57"])

    def test_a_port_without_a_cable_is_not_the_address(self):
        self.wan("enp5s0")
        self.net("Office", "enp1s0", "10.10.0.1/24")
        with mock.patch.object(myaddress, "_ip", side_effect=lambda *a: [
                {"ifname": "enp1s0", "flags": ["NO-CARRIER", "UP"], "operstate": "DOWN", "addr_info": [{"family": "inet", "local": "10.10.0.1", "prefixlen": 24}]},
                {"ifname": "enp5s0", "flags": ["UP", "LOWER_UP"], "operstate": "UP", "addr_info": [{"family": "inet", "local": "192.168.1.44", "prefixlen": 24}]}]
                if a[0] == "addr" else [{"dst": "default", "dev": "enp5s0", "metric": 100}]):
            rows = myaddress.places()
        self.assertEqual([r["ip"] for r in rows], ["192.168.1.44"])

    def test_the_lease_of_now_and_not_the_one_in_the_settings(self):
        self.wan(proto="static", address="192.168.1.10/24", gateway="192.168.1.1")
        self.assertEqual(self.rows([port("enp1s0", "192.168.1.77")], {"enp1s0": ""}), ["192.168.1.77"])

    def test_two_addresses_on_one_port(self):
        self.wan()
        a = [port("enp1s0", "192.168.1.10"), port("enp1s0", "192.168.1.77")]
        self.assertEqual(self.rows(a, {"enp1s0": "192.168.1.77"})[0], "192.168.1.77", "the one the box speaks with")
        self.assertEqual(self.rows([dict(a[0], second=True), a[1]], {"enp1s0": ""})[0], "192.168.1.77")

    def test_the_firewall_and_the_last_sign_in_decide(self):
        from apps.core.models import AdminSeen
        self.wan()
        self.net("Office", "enp2s0", "10.10.0.1/24")
        self.net("Wi-Fi", "enp3s0", "10.20.0.1/22", "hotspot")
        a = [port("enp1s0", "192.168.1.44"), port("enp2s0", "10.10.0.1"), port("enp3s0", "10.20.0.1", 22)]
        self.assertEqual(self.rows(a, {"enp1s0": ""}), ["10.10.0.1", "10.20.0.1"], "closed on the internet's side")
        AdminSeen.note("192.168.1.20")
        self.assertEqual(self.rows(a, {"enp1s0": ""})[0], "192.168.1.44", "there an admin signed in from")

    def test_the_screen_and_its_code_show_the_same(self):
        from apps.core import console
        from apps.monitoring.frontscreen import big, facts
        self.wan()
        myaddress._kept["at"] = -99
        with mock.patch.object(myaddress, "kernel", return_value=([port("docker0", "172.17.0.1", 16), port("enp1s0", "192.168.1.44")], {"enp1s0": ""})):
            web = console._web_list()
            self.assertEqual(console._web_line(), "http://192.168.1.44/")
        self.assertEqual((web[0][0], web.far), ("http://192.168.1.44/", ""))
        f, codes, words = facts.demo("well"), [], []
        f.update(date="Wed 30 Dec", error=None)
        real, text = big._qr, big.Pen.text
        with mock.patch.object(big, "_qr", lambda t: (codes.append(t), real(t))[1]), \
                mock.patch.object(big.Pen, "text", lambda s, xy, t, *a, **k: (words.append(t), text(s, xy, t, *a, **k))[1]):
            for size in ((800, 600), (1280, 720), (1920, 1080)):
                big.status(size, f, facts.verdict(f), web)
                big.status(size, f, facts.verdict(f), big.Web(web, URL))
        self.assertEqual(set(codes), {"http://192.168.1.44/", URL})
        self.assertIn("http://192.168.1.44/", words)
        self.assertIn("box-ab12cd", words)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = get_user_model().objects.create_superuser("boss", "", "Str0ng-pass!")
        self.agent = mock.patch("apps.docker.services.share.call").start()
        self.ask = mock.patch("apps.docker.services.share._ask", side_effect=self.taptap).start()
        self.tell = mock.patch("apps.outside.door._tell").start()
        self.url, self.asked = URL, []
        self.addCleanup(mock.patch.stopall)

    def taptap(self, path, **kw):
        self.asked.append(kw.get("sites"))
        return {"sites": [{"app": s["app"], "url": self.url, "api": "", "note": ""} for s in kw.get("sites") or []]}

    def out(self, key="", **kw):
        """What a request looks like that ehs-share let through."""
        return {"HTTP_X_EHS_OUTSIDE": f"{door.token()}:{key}", "HTTP_HOST": "box-ab12cd.apps.example", "HTTP_ACCEPT": "text/html", **kw}


class DoorTests(Base):
    def test_closed_until_it_is_opened_and_closed_again(self):
        self.assertFalse(relay.wanted() or door.address())
        self.client.force_login(self.boss)
        r = self.client.post("/system/outside/do/open/", {"hours": 1, "password": "wrong"})
        self.assertEqual((r.status_code, relay.on()), (400, False))
        self.assertTrue(self.client.post("/system/outside/do/open/", {"hours": 1, "password": "Str0ng-pass!"}).json()["state"]["open"])
        self.assertEqual(door.address(), URL)
        self.assertEqual(self.asked[-1], [{"app": "box", "title": "EasyHotSpot box", "mode": "site"}])
        self.agent.assert_called_with("share_service", on=True, timeout=60)
        self.client.post("/system/outside/do/close/")
        self.assertEqual((door.address(), self.asked[-1]), ("", []))
        self.agent.assert_called_with("share_service", on=False, timeout=60)

    def test_without_https_it_stays_closed(self):
        self.url = "http://relay.example:42001"
        with self.assertRaisesMessage(door.DoorError, "TAPTAP_APPS_DOMAIN"):
            door.open_up(1)
        self.assertFalse(relay.wanted())
        self.assertEqual(OutsideSettings.get().url, "")

    def test_the_time_ends_and_a_forgotten_door_closes(self):
        door.open_up(1)
        self.assertEqual(door.tick(), "")
        OutsideSettings.objects.update(until=timezone.now() - datetime.timedelta(seconds=1))
        self.assertFalse(relay.on(), "before any task ran")
        self.assertTrue(door.tick())
        door.open_up(0)
        OutsideSettings.objects.update(opened_at=timezone.now() - datetime.timedelta(days=15))
        self.assertIn("14 days", door.tick())
        self.assertFalse(OutsideSettings.get().open)

    def test_a_link_works_once_and_not_for_long(self):
        door.open_up(1)
        secret = door.new_link(self.boss)[0].split("#k=")[1]
        k, key = door.use("link", secret, "41.1.1.1", "iPhone Safari")
        self.assertEqual((k.browser, relay.keys()[k.hash][0]), ("Safari on iPhone", str(k.pk)))
        self.assertNotIn(key, str(OutsideKey.objects.values()))
        with self.assertRaises(door.DoorError):
            door.use("link", secret, "41.1.1.1")
        secret = door.new_link()[0].split("#k=")[1]
        OutsideTicket.objects.update(until=timezone.now() - datetime.timedelta(seconds=1))
        with self.assertRaises(door.DoorError):
            door.use("link", secret, "41.1.1.1")

    def test_spare_keys_and_guessing(self):
        door.open_up(1)
        codes = door.new_spares()
        self.assertEqual(len(set(codes)), 6)
        door.use("spare", codes[0].lower().replace("-", " "), "41.1.1.1")
        for _ in range(6):
            with self.assertRaises(door.DoorError):
                door.use("spare", codes[0], "41.1.1.2")
        with self.assertRaisesMessage(door.DoorError, "Too many"):
            door.use("spare", codes[1], "41.1.1.2")
        door.use("spare", codes[1], "41.1.1.1")

    def test_a_knock_needs_the_right_number(self):
        door.open_up(1)
        t, secret = door.knock("41.1.1.1", "Chrome Windows", "Fatou")
        self.assertIn(t.number, door.choices(t))
        self.assertEqual(door.look(secret)[0], "waiting")
        with self.assertRaises(door.DoorError):
            door.answer(t.pk, t.number % 90 + 11)
        self.assertEqual(door.look(secret), ("no", ""))
        t, secret = door.knock("41.1.1.1", "Chrome Windows", "Fatou")
        with self.assertRaisesMessage(door.DoorError, "already"):
            door.knock("41.1.1.1", "x")
        door.answer(t.pk, str(t.number), self.boss)
        state, key = door.look(secret)
        self.assertEqual((state, bool(key)), ("yes", True))
        self.assertEqual(door.look(secret), ("gone", ""), "one browser, once")

    def test_the_door_page(self):
        door.open_up(1)
        self.assertEqual(self.client.get("/outside/door/").status_code, 404, "nobody at home needs it")
        self.assertEqual(self.client.get("/outside/door/", HTTP_X_EHS_OUTSIDE="guess:").status_code, 404)
        r = self.client.get("/outside/door/?next=https://evil.example/", **self.out())
        self.assertContains(r, 'data-next="/"')
        secret = door.new_link()[0].split("#k=")[1]
        r = self.client.post("/outside/door/link/", {"secret": secret, "name": "Phone"}, **self.out())
        c = r.cookies[door.COOKIE]
        self.assertTrue(c["secure"] and c["httponly"] and c["path"] == "/" and not c["domain"])

    def test_the_console(self):
        from apps.outside import console
        said = []
        with mock.patch("builtins.input", side_effect=["1", "2", "y"]), mock.patch("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a)))):
            console.menu()
        self.assertTrue(relay.on())
        self.assertIn(URL, "\n".join(said))
        with mock.patch("builtins.input", side_effect=["2"]), mock.patch("builtins.print"):
            console.menu()
        self.assertFalse(relay.on())


class RulesTests(Base):
    def setUp(self):
        super().setUp()
        door.open_up(1)
        self.key = door.use("link", door.new_link()[0].split("#k=")[1], "41.1.1.1")[0]
        self.o = self.out(str(self.key.pk), HTTP_X_REAL_IP="41.1.1.1", REMOTE_ADDR="127.0.0.1")

    def test_sign_in_over_https(self):
        from django.test import Client as Browser
        b = Browser(enforce_csrf_checks=True)
        r = b.get("/login/", **self.o)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.cookies["ehs_csrf"]["secure"])
        d = {"username": "boss", "password": "Str0ng-pass!", "csrfmiddlewaretoken": r.context["csrf_token"]}
        self.assertEqual(b.post("/login/", d, HTTP_ORIGIN="https://evil.example", **self.o).status_code, 403)
        r = b.post("/login/", d, HTTP_ORIGIN=URL, **self.o)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.cookies["ehs_session"]["secure"])
        b.get("/system/outside/", **self.o)
        self.key.refresh_from_db()
        self.assertEqual((self.key.last_user, self.key.last_ip), ("boss", "41.1.1.1"))

    def test_admins_only_look_only_and_closed_rooms(self):
        self.client.force_login(self.boss)
        for path in ("/system/terminal/", "/django-admin/", "/system/power/", "/forge/r/shop/terminal/", "/vm/ws-auth/"):
            self.assertEqual(self.client.get(path, **self.o).status_code, 403, path)
        self.assertEqual(self.client.get("/system/terminal/").status_code, 200, "at home it opens")
        for what in ("open", "key", "spares", "rules"):
            self.assertEqual(self.client.post(f"/system/outside/do/{what}/", {"password": "Str0ng-pass!"}, **self.o).status_code, 403, what)
        OutsideSettings.objects.update(look_only=True)
        self.assertEqual(self.client.post("/system/settings/", {}, **self.o).status_code, 403)
        self.assertEqual(self.client.post("/system/outside/do/close/", **self.o).status_code, 200)
        OutsideSettings.objects.update(open=True, look_only=False)
        u = get_user_model().objects.create_user("clerk", password="x")
        self.client.force_login(u)
        self.assertContains(self.client.get("/", **self.o), "Only admins", status_code=403)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_only_admins_see_the_page(self):
        self.client.force_login(get_user_model().objects.create_user("clerk2", password="x"))
        self.assertEqual(self.client.get("/system/outside/").status_code, 403)
        self.assertEqual(self.client.post("/system/outside/do/close/").status_code, 403)
        self.client.force_login(self.boss)
        r = self.client.get("/system/outside/")
        self.assertContains(r, "Open from anywhere")
        self.assertEqual(self.client.post("/system/outside/do/forget/", {"id": str(self.key.pk)}).status_code, 200)
        self.assertEqual(relay.keys(), {})
        self.assertTrue(OutsideVisit.objects.filter(text__contains="taken away").exists())


class Stream:
    def __init__(self, target, info=None, method="GET", **headers):
        self.info, self.said, self.closed_ = info or {"app": "box", "ip": "41.1.1.1"}, b"", False
        h = {"Host": "box-ab12cd.apps.example", "X-Forwarded-Proto": "https", "Accept": "text/html", **{k.replace("_", "-"): v for k, v in headers.items()}}
        self.b = (f"{method} {target} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode()

    async def read(self, n=65536):
        b, self.b = self.b, b""
        return b

    async def write(self, b):
        self.said += b

    async def end(self):
        pass

    async def close(self):
        self.closed_ = True


class ShareTests(SimpleTestCase):
    """ehs-share's own look at each request, before anything of the website sees it."""
    KEY = "k" * 43

    def through(self, *streams, keys=None):
        import hashlib
        got = []

        async def web(r, w):
            got.append((await r.readuntil(b"\r\n\r\n")).decode())
            w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await w.drain()
            w.close()

        async def run():
            srv = await asyncio.start_server(web, "127.0.0.1", 0)
            keys_ = {hashlib.sha256(self.KEY.encode()).hexdigest(): ("7", time.time() + 60)} if keys is None else keys
            now = {"box": {"mode": "site", "port": srv.sockets[0].getsockname()[1], "status": "box", "whole": True, "keys": keys_}}
            c = Client(look=lambda: now)
            c.public = now
            for s in streams:
                try:
                    await asyncio.wait_for(c.serve(s), 4)
                except asyncio.TimeoutError:
                    pass
            srv.close()
        asyncio.run(run())
        return got

    def test_without_a_key_only_the_door(self):
        bad = [Stream(t) for t in ("/", "/login/", "/media/a.jpg", "/api/v1/", "/healthz", "/static/../media/x", "/static/%2e%2e/media/x", "/static//x", "/outside/door/../../files/",
                                   "/_ehs/api/v1/", "/outside/doors/")]
        bad += [Stream("/files/", Cookie="__Host-ehs_door=guess"), Stream("/vm/ws/a", Connection="Upgrade", Upgrade="websocket")]
        self.assertEqual(self.through(*bad), [])
        for s in bad:
            self.assertRegex(s.said.decode(), r"^HTTP/1.1 (302|401)")
        good = self.through(Stream("/outside/door/"), Stream("/static/outside/door.css?v=1"), Stream("/outside/door/knock/", method="POST", Origin=URL))
        self.assertEqual(len(good), 3)

    def test_with_a_key_everything_and_who_asks(self):
        s = Stream("/files/?a=1", Cookie=f"ehs_session=s1; __Host-ehs_door={self.KEY}", X_EHS_Outside="forged", X_Real_IP="10.0.0.1", X_EHS_Public="site")
        got = self.through(s)[0]
        self.assertTrue(got.startswith("PROXY TCP4 41.1.1.1 127.0.0.1 40000 "), got)
        self.assertIn("GET /files/?a=1 HTTP/1.1", got)
        self.assertIn("Cookie: ehs_session=s1\r\n", got)
        self.assertIn(f"X-EHS-Outside: {door.token()}:7", got)
        self.assertIn("Connection: close", got)
        for no in ("forged", "10.0.0.1", self.KEY, "X-EHS-Public"):
            self.assertNotIn(no, got)
        self.assertTrue(self.through(Stream("/", {"app": "box", "ip": "2c0f:f248::7"}, Cookie=f"__Host-ehs_door={self.KEY}"))[0].startswith("PROXY TCP6 2c0f:f248::7 ::1 "))

    def test_a_projects_page_brings_no_cookie(self):
        key = signing.dumps(["3", "7"], salt="ide.site").replace(":", "~")
        got = self.through(Stream(f"/ide/site/{key}/style.css"), Stream(f"/ide/site/{key}/", method="POST"), Stream(f"/ide/site/{key}/%2e%2e/%2e%2e/files/"))
        self.assertEqual(len(got), 1)
        self.assertIn(f"X-EHS-Outside: {door.token()}:7", got[0])

    def test_what_is_refused_even_with_a_key(self):
        c = f"__Host-ehs_door={self.KEY}"
        bad = [Stream("/", Cookie=c, X_Forwarded_Proto="http"), Stream("/", {"app": "box", "ip": "x"}, Cookie=c), Stream("/", method="POST", Cookie=c, Origin="https://other.apps.example"),
               Stream("/talk/ws", Cookie=c, Connection="Upgrade", Upgrade="websocket", Origin="https://other.apps.example")]
        self.assertEqual(self.through(*bad), [])
        got = self.through(Stream("/files/", Cookie=c, Connection="Upgrade", Upgrade="websocket"), Stream("/talk/ws", Cookie=c, Connection="Upgrade", Upgrade="websocket", Origin=URL))
        self.assertIn("Connection: close", got[0])
        self.assertIn("Connection: Upgrade", got[1])

    def test_a_key_taken_away_ends_what_runs(self):
        async def run():
            s, t = Stream("/"), Stream("/")
            c = Client(look=lambda: {"box": {"keys": {"b": ("2", 0)}}})
            c.live, c.held = {s: "box", t: "box"}, {s: "a", t: "b"}
            await c.refresh()
            return s.closed_, t.closed_
        self.assertEqual(asyncio.run(run()), (True, False))
