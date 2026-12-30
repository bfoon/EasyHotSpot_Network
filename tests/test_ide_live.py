"""EasyCode's page shows the project as it is deployed: which app, for whom, on which of the box's ports, and how nginx leads there."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache

from agent import workspace as W
from apps.docker.models import AppDeploy, DockerSettings, WebApp
from apps.forge.models import Repo, Workspace
from apps.forge.services import git as G
from apps.forge.services import terminal
from apps.ide import live
from tests.test_ide import Base


class Live(Base):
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
