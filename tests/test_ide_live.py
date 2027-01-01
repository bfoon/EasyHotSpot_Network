"""EasyCode's page shows the project as it is deployed: which app, for whom, on which of the box's ports, and how nginx leads there."""
import asyncio
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase
from django.utils import timezone

from agent import workspace as W
from apps.docker.models import AppDeploy, DockerSettings, WebApp
from apps.docker.share.client import Client
from apps.forge.models import Repo, Workspace
from apps.forge.services import git as G
from apps.forge.services import terminal
from apps.ide import live
from tests.test_ide import Base


class Ready(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        from apps.core.models import Module
        from apps.core.modules import invalidate
        for k in ("docker", "forge", "ide"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        s = DockerSettings.get()
        s.installed = True
        s.save()
        self.r = Repo.objects.get(name="shop")
        self.app = WebApp.objects.create(name="shop", title="Shop", host_port=20001, status="running", health="ok", repo=self.r)
        self.sha = G.resolve(self.r, "main")
        self.d = AppDeploy.objects.create(app=self.app, image="x:1", sha=self.sha, status="live")
        self.boss, self.dev = self.person("superadmin", "boss2"), self.person("dev", "dev2")
        self.client.force_login(self.boss)
        p = mock.patch("apps.forge.services.terminal.call", side_effect=lambda c, **k: {"ws_doors": {"ports": [8200, 8201], "open": True}, "ws_state": {"on": True, "tools": [], "services": [], "ports": [8000]}}.get(c, {"ok": True}))
        p.start()
        self.addCleanup(p.stop)

    def person(self, role, name):
        from apps.core.models import UserProfile
        u = get_user_model().objects.create_user(name, password="made-up-pw-1", is_superuser=role == "superadmin")
        UserProfile.objects.update_or_create(user=u, defaults={"role": role})
        return get_user_model().objects.get(pk=u.pk)

    def do(self, do, app, code=200):
        r = self.client.post("/ide/shop/api/live/", json.dumps({"do": do, "app": app}), content_type="application/json")
        self.assertEqual(r.status_code, code, r.content[:300])
        return r.json()


class Live(Ready):
    def test_the_project_finds_its_app(self):
        self.assertEqual([a.name for a in live.of(self.r)], ["shop"])
        WebApp.objects.create(name="wiki", title="Wiki", host_port=20002, status="running")
        self.assertEqual([a.name for a in live.of(self.r)], ["shop"], "another app of the box is not this project")
        self.assertEqual([a.name for a in live.others(self.boss, live.of(self.r))], ["wiki"])
        self.assertEqual(live.others(self.dev), [])
        far = Repo.objects.create(name="shop-copy", mirror_url="https://github.com/a/Shop.git")
        Repo.objects.filter(pk=self.r.pk).update(mirror_url="https://github.com/a/shop")
        self.r.refresh_from_db()
        WebApp.objects.create(name="shop2", title="S2", host_port=20003, status="stopped", repo=far)
        self.assertEqual([a.name for a in live.of(self.r)], ["shop", "shop2"], "linked twice from the same address")

    def test_the_door_leads_to_the_app_and_only_for_its_person(self):
        door = self.do("open", "shop")["door"]
        self.assertEqual(self.do("open", "shop")["door"], door, "the same port again")
        ws = Workspace.objects.get(user=self.boss, repo=self.r)
        self.assertEqual(ws.doors, {str(door): f"app:{self.app.pk}"})
        self.assertEqual(terminal.state(ws, self.boss)["ports"], [{"port": 8000, "door": None}])
        other, _open = terminal.open_door(ws, 8000)
        self.assertNotEqual(other, door)
        r = self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR=str(door))
        self.assertEqual((r.status_code, r["X-EHS-To"], r["X-EHS-Live"][:10]), (204, "http://127.0.0.1:20001", "shop.apps."))
        r = self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR=str(other))
        self.assertEqual((r["X-EHS-To"], r["X-EHS-Port"], r.has_header("X-EHS-Live")), (f"http://unix:{W.RUN}/{ws.key}/in.sock:", "8000", False))
        self.client.force_login(self.dev)
        self.assertEqual(self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR=str(door)).status_code, 403)
        self.client.force_login(self.boss)
        self.app.delete()
        self.assertEqual(self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR=str(door)).status_code, 403)

    def test_a_developer_opens_only_the_project_s_own(self):
        WebApp.objects.create(name="wiki", title="Wiki", host_port=20002, status="running")
        self.client.force_login(self.dev)
        self.do("open", "shop")
        self.do("open", "wiki", 400)
        self.assertEqual(self.client.get("/ide/shop/api/live/").json()["others"], [])
        self.client.force_login(self.person("viewer", "vera"))
        self.assertNotEqual(self.client.get("/ide/shop/api/live/").status_code, 200)

    def test_what_is_not_in_it_yet(self):
        self.assertEqual(live.say(self.app)["behind"], 0)
        G.commit_files(self.r, "main", {"a.txt": b"1"}, "One", "x")
        s = live.say(self.app)
        self.assertEqual((s["behind"], s["sha"], s["runs"], s["state"]), (1, self.sha[:8], True, "running"))
        WebApp.objects.filter(pk=self.app.pk).update(status="deploying")
        AppDeploy.objects.create(app=self.app, image="x:2", sha="f" * 40, status="live")
        self.app.refresh_from_db()
        s = live.say(self.app)
        self.assertEqual((s["sha"], s["state"], s["runs"]), (self.sha[:8], "building", True), "until the new one answers, the one before is live")

    def test_put_it_live_and_wake(self):
        with mock.patch("apps.docker.services.pipeline.deploy_pipeline", return_value=mock.Mock(number=7)) as p:
            self.assertEqual(self.do("deploy", "shop"), {"number": 7})
            WebApp.objects.filter(pk=self.app.pk).update(auto_deploy=False)
            self.client.force_login(self.dev)
            self.do("deploy", "shop", 400)
            self.assertEqual(p.call_count, 1)
        WebApp.objects.filter(pk=self.app.pk).update(status="sleeping")
        with mock.patch("apps.docker.tasks.app_wake.delay") as w:
            self.do("wake", "shop")
            w.assert_called_once_with(str(self.app.pk))

    def test_the_page_knows_it_from_the_start(self):
        with mock.patch("apps.forge.services.terminal.tabs", return_value=[]):
            r = self.client.get("/ide/shop/")
        self.assertContains(r, '"name": "shop", "title": "Shop"')
        self.assertContains(r, 'id="vSrc"')

    def test_nginx_keeps_the_box_s_sign_in_away_from_the_app(self):
        t = W.doors_text([8200])
        self.assertIn("proxy_set_header Cookie $ehs_cookie;", t)
        self.assertIn("proxy_pass $ehs_to$request_uri;", t)
        self.assertEqual(t.count("ehs_[A-Za-z0-9_]+="), 8)
        for name in ("SESSION_COOKIE_NAME", "CSRF_COOKIE_NAME"):
            from django.conf import settings
            self.assertTrue(getattr(settings, name).startswith("ehs_"))


class Away(Ready):
    """Opened from outside, the page beside the code is the app's public address."""
    def setUp(self):
        super().setUp()
        self.agent = mock.patch("apps.docker.services.share.call").start()
        self.url = "https://shop-ab12cd.apps.example"
        mock.patch("apps.docker.services.share._ask", side_effect=lambda path, **k: {"sites": [{"app": s["app"], "url": self.url, "api": "", "note": "" if self.url else "No room."} for s in k.get("sites") or []]}).start()
        self.addCleanup(mock.patch.stopall)

    def test_only_what_is_public_has_an_address(self):
        WebApp.objects.filter(pk=self.app.pk).update(share_url=self.url)
        self.assertEqual(live.rows(self.boss, self.r)["apps"][0]["public"], "", "closed: an address left over says nothing")
        WebApp.objects.filter(pk=self.app.pk).update(share="api")
        self.assertEqual(live.rows(self.boss, self.r)["apps"][0]["public"], "", "only its API")
        WebApp.objects.filter(pk=self.app.pk).update(share="site")
        self.assertEqual(live.rows(self.boss, self.r)["apps"][0]["public"], self.url)
        WebApp.objects.create(name="wiki", title="Wiki", host_port=20002, status="running", share="site", share_url="https://wiki-ab12cd.apps.example/")
        self.assertEqual(live.rows(self.boss, self.r)["others"][0]["public"], "https://wiki-ab12cd.apps.example")
        DockerSettings.objects.update(access_stopped=True)
        self.assertEqual(live.rows(self.boss, self.r)["apps"][0]["public"], "", "the big switch")

    def test_an_administrator_opens_it_for_a_day(self):
        self.client.force_login(self.dev)
        self.assertIn("administrator", self.do("share", "shop", 400)["error"])
        self.client.force_login(self.boss)
        self.assertEqual(self.do("share", "shop")["app"]["public"], self.url)
        self.app.refresh_from_db()
        left = (self.app.share_until - timezone.now()).total_seconds() / 3600
        self.assertTrue(self.app.share == "site" and 23.9 < left <= 24)

    def test_no_address_is_said(self):
        self.url = ""
        self.assertEqual(self.do("share", "shop", 400)["error"], "No room.")


BOX, APP = "https://box-ab12cd.apps.example", "https://shop-ab12cd.apps.example"


class Beside(SimpleTestCase):
    """ehs-share, when EasyCode asks for a public app's page for its frame (apps/docker/share/beside.py)."""
    HTML = b"<!doctype html><html><head lang=en><title>Shop</title></head><body>Hello</body></html>"

    def get(self, target="/", answer=None, box=BOX, mode="site", method="GET", body=b"", **headers):
        """→ (what the app was asked, the status line, its headers, its body)"""
        h = {"Host": "shop-ab12cd.apps.example", "X-Forwarded-Proto": "https", "Accept-Encoding": "gzip", **{k.replace("_", "-"): v for k, v in headers.items()}}
        asked = []
        answer = answer if answer is not None else self.plain()

        class Visitor:
            info, said = {"app": "shop", "ip": "41.1.1.1"}, b""
            left = (f"{method} {target} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode() + body

            async def read(s):
                b, s.left = s.left, b""
                return b

            async def write(s, b):
                s.said += b

            async def end(s):
                pass

            async def close(s):
                pass

        async def app(r, w):
            asked.append((await r.readuntil(b"\r\n\r\n")).decode())
            for piece in (answer if isinstance(answer, list) else [answer]):
                w.write(piece)
                await w.drain()
                await asyncio.sleep(0.01)
            w.close()

        async def run():
            srv = await asyncio.start_server(app, "127.0.0.1", 0)
            now = {"shop": {"mode": mode, "port": srv.sockets[0].getsockname()[1], "status": "running"}, **({"box": {"mode": "site", "port": 0, "status": "box", "whole": True, "keys": {}, "url": box}} if box else {})}
            c, v = Client(look=lambda: now), Visitor()
            c.public, c.touched = now, {"shop": time.monotonic()}
            await asyncio.wait_for(c.serve(v), 6)
            srv.close()
            return v.said
        said = asyncio.run(run())
        head, _, rest = said.partition(b"\r\n\r\n")
        first, *lines = head.decode().split("\r\n")
        return asked[0] if asked else "", first, [tuple(x.split(": ", 1)) for x in lines], rest

    def plain(self, *more, html=None):
        html = html if html is not None else self.HTML
        return ("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nX-Frame-Options: DENY\r\nCache-Control: max-age=600\r\n" + "".join(m + "\r\n" for m in more)
                + f"Content-Length: {len(html)}\r\n\r\n").encode() + html

    FRAME = {"Sec_Fetch_Dest": "iframe", "Referer": BOX + "/"}

    def test_the_frame_gets_it_and_nobody_else(self):
        asked, first, h, body = self.get(**self.FRAME)
        d = dict(h)
        self.assertEqual(first, "HTTP/1.1 200 OK")
        self.assertNotIn("X-Frame-Options", d)
        self.assertEqual(d["Content-Security-Policy"], f"frame-ancestors 'self' {BOX}")
        self.assertIn(b'<head lang=en><script src="/_ehs_ide.js"></script><title>', body)
        self.assertEqual(int(d["Content-Length"]), len(body))
        self.assertIn("SameSite=Lax", d["Set-Cookie"])
        self.assertNotIn("Accept-Encoding", asked)
        self.assertNotIn("Referer", asked)

    def test_every_other_visitor_gets_the_app_as_it_is(self):
        for kw in ({}, {"Sec_Fetch_Dest": "document", "Referer": BOX + "/"}, {"Sec_Fetch_Dest": "iframe"}, {"Sec_Fetch_Dest": "iframe", "Referer": "https://evil.example/"},
                   {"Sec_Fetch_Dest": "iframe", "Referer": BOX + ".evil.example/"}, {"Sec_Fetch_Dest": "iframe", "Referer": BOX + "/", "box": ""}):
            asked, _f, h, body = self.get(**kw)
            self.assertEqual((dict(h)["X-Frame-Options"], dict(h)["Cache-Control"], body), ("DENY", "max-age=600", self.HTML), kw)
            self.assertIn("Accept-Encoding: gzip", asked)

    def test_the_next_page_inside_it(self):
        mark = "a=1; __Host-ehs_beside=1; b=2"
        asked, _f, h, body = self.get("/cart/", Sec_Fetch_Dest="iframe", Referer=APP + "/", Cookie=mark)
        self.assertIn("Cookie: a=1; b=2\r\n", asked, "the app never sees the mark")
        self.assertIn(f"Referer: {APP}/", asked)
        self.assertIn(b"_ehs_ide.js", body)
        # its files: as they are, but never an old one
        asked, _f, h, body = self.get("/a.css", self.plain("ETag: x"), Sec_Fetch_Dest="style", Cookie=mark, If_None_Match="x")
        self.assertEqual((dict(h)["Cache-Control"], dict(h)["ETag"], dict(h)["X-Frame-Options"], body), ("no-cache", "x", "DENY", self.HTML))
        self.assertIn("If-None-Match: x", asked)
        self.assertNotIn("ehs_beside", self.get("/", Sec_Fetch_Dest="document", Cookie=mark)[0])

    def test_a_policy_of_its_own(self):
        _a, _f, h, body = self.get(answer=self.plain("Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; script-src 'nonce-Ab1+/=='"), **self.FRAME)
        self.assertEqual([v for k, v in h if k == "Content-Security-Policy"], ["default-src 'self'; script-src 'nonce-Ab1+/=='", f"frame-ancestors 'self' {BOX}"])
        self.assertIn(b'<script src="/_ehs_ide.js" nonce="Ab1+/=="></script>', body)

    def test_a_page_in_pieces(self):
        def piece(b):
            return b"%x\r\n%s\r\n" % (len(b), b)
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n"
        whole = head + piece(b"<html><he") + piece(b"ad><title>x</title></head>") + piece(b"y" * 3000) + b"0\r\n\r\n"
        want = b'<html><head><script src="/_ehs_ide.js"></script><title>x</title></head>' + b"y" * 3000
        for answer in (whole, [whole[i:i + 7] for i in range(0, 200, 7)] + [whole[203:]]):
            body, out = self.get(answer=answer, **self.FRAME)[3], b""
            while True:
                n, _, body = body.partition(b"\r\n")
                if int(n, 16) == 0:
                    break
                out, body = out + body[:int(n, 16)], body[int(n, 16) + 2:]
            self.assertEqual(out, want)

    def test_what_has_no_place_for_the_script(self):
        for a in (self.plain("Content-Encoding: gzip"), self.plain(html=b"<p>a piece</p><header>no</header>"), b"HTTP/1.1 302 Found\r\nLocation: /login/\r\nContent-Length: 0\r\n\r\n",
                  b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: 6\r\n\r\n<head>"):
            _a, _f, h, body = self.get(answer=a, **self.FRAME)
            self.assertEqual(body, a.partition(b"\r\n\r\n")[2])
            self.assertIn(("Content-Security-Policy", f"frame-ancestors 'self' {BOX}"), h)

    def test_a_form_in_it_and_a_page_without_an_end(self):
        asked, _f, _h, body = self.get(method="POST", body=b"n=1", answer=b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<head></head>ok", Content_Length="3", **self.FRAME)
        self.assertTrue(asked.startswith("POST / "))
        self.assertEqual(body, b'<head><script src="/_ehs_ide.js"></script></head>ok')

    def test_the_script_itself(self):
        asked, first, h, body = self.get("/_ehs_ide.js?x=1")
        self.assertEqual((asked, first, dict(h)["Content-Type"]), ("", "HTTP/1.1 200 OK", "application/javascript; charset=utf-8"))
        self.assertIn(b"__ehsIde", body)
        self.assertIn("404", self.get("/_ehs_ide.js", mode="api")[1], "only the app's API is public")
