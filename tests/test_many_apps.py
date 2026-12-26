"""Several apps on one box, of the same framework or not: each with all its parts, its own settings, data and queue;
one that starts slowly or fails never holds back or harms another."""
import json
import threading
import time
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase

from agent import docker as D
from agent.core import Agent, RecordingRunner
from apps.docker.models import WebApp
from apps.docker.services import webapps
from apps.forge.models import Secret
from apps.forge.services import leaks

from .test_django_kit import KitBoot
from .test_github_link import EASYMARKET, AppBoot

GUARD = {**EASYMARKET, "Dockerfile": 'FROM python:3.12-slim\nCOPY . .\nENTRYPOINT ["/app/entrypoint.sh"]\nEXPOSE 8000\nCMD ["daphne", "config.asgi:application"]\n',
         ".env.example": "DJANGO_SECRET_KEY=replace-with-a-long-random-string\nDJANGO_DEBUG=0\nSITE_URL=http://localhost:8000\nPOSTGRES_DB=guard\n"
                         "POSTGRES_USER=guard\nPOSTGRES_PASSWORD=guard\nPOSTGRES_HOST=db\nTWILIO_AUTH_TOKEN=your_token_here\nTUYA_ACCESS_ID=\n",
         "docker-compose.yml": """x-app: &app
  build: .
  env_file: .env
services:
  worker:
    <<: *app
    command: celery -A config worker
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-guard}
    volumes: [pgdata:/var/lib/postgresql/data]
  web:
    <<: *app
    environment: {RUN_MIGRATIONS: "1"}
    ports: ["8000:8000"]
    command: daphne -b 0.0.0.0 config.asgi:application
  twin:
    <<: *app
  listener:
    <<: *app
    profiles: [tuya]
    command: python manage.py listen
volumes: {pgdata: {}}
"""}


class PartsTests(AppBoot):
    def guard(self):
        self.gh.commit(GUARD, "first")
        app, seen = webapps.from_github("guard", "acme/shop", by="boss")
        app.refresh_from_db()
        return app, seen

    def test_worker_settings_and_what_only_the_web_part_gets(self):
        app, seen = self.guard()
        self.assertEqual(seen["project"]["parts"], ["db", "worker"])
        self.assertTrue(any("profile tuya" in n for n in seen["project"]["notes"]))
        self.assertTrue(any(n.startswith("twin: the same program") for n in seen["project"]["notes"]))
        s = webapps.spec_for(app, app.image_tag)["services"]
        self.assertEqual(s["worker"]["image"], s["web"]["image"])
        self.assertIn("side", s["worker"]["command"][2])
        self.assertEqual(s["worker"]["command"][4:], ["celery", "-A", "config", "worker"])
        self.assertNotIn("RUN_MIGRATIONS", s["worker"]["env"])
        self.assertNotIn("DJANGO_SUPERUSER_PASSWORD", s["worker"]["env"])
        for part in ("web", "worker"):
            self.assertEqual((s[part]["env"]["POSTGRES_HOST"], s[part]["env"]["SITE_URL"]), ("db", "http://guard.apps.lan"))
        self.assertGreater(len(s["web"]["env"]["DJANGO_SECRET_KEY"]), 40)
        self.assertEqual(s["web"]["env"]["TWILIO_AUTH_TOKEN"], "", "a made-up key of somebody else's service would be no use")
        self.assertEqual(app.spec["compose"]["env"]["blank"], ["TWILIO_AUTH_TOKEN", "TUYA_ACCESS_ID"])
        up = json.loads(self.r.files[f"{D.APPS}/guard/compose.json"])["services"]
        self.assertEqual(up["worker"]["image"], up["web"]["image"])
        self.assertNotIn("ports", up["worker"])

    def test_an_app_from_before_is_told_and_set_up_and_keeps_what_the_owner_set(self):
        app, _s = self.guard()
        spec = app.spec
        spec["services"].pop("worker")
        spec["services"]["db"]["env"]["POSTGRES_PASSWORD"] = "made-with-this"
        spec["services"]["web"]["env"]["DJANGO_DEBUG"] = "1"
        spec["compose"].pop("env")
        Secret.objects.filter(repo=app.repo).delete()
        WebApp.objects.filter(pk=app.pk).update(spec=spec)
        from django.core.cache import cache
        cache.clear()
        page = self.client.get("/docker/apps/guard/")
        self.assertContains(page, "runs, but not all of it")
        self.client.post("/docker/apps/guard/", {"a": "rescan", "compose": "on"})
        app.refresh_from_db()
        s = webapps.spec_for(app)["services"]
        self.assertIn("worker", s)
        self.assertEqual((s["web"]["env"]["POSTGRES_PASSWORD"], s["db"]["env"]["POSTGRES_PASSWORD"]), ("made-with-this",) * 2, "they agree")
        self.assertEqual(s["web"]["env"]["DJANGO_DEBUG"], "1")
        key = leaks.env_of(app.repo)["DJANGO_SECRET_KEY"]
        webapps.fill_env(app, app.deploys.first().sha)
        self.assertEqual(leaks.env_of(app.repo)["DJANGO_SECRET_KEY"], key, "made once")
        cache.clear()
        self.assertNotContains(self.client.get("/docker/apps/guard/"), "runs, but not all of it")
        self.assertContains(self.client.get(f"/forge/r/{app.repo.name}/secrets/"), "Fill it in")

    def test_two_django_apps_share_nothing(self):
        self.guard()
        two, _s = webapps.from_github("guard-two", "acme/shop", by="boss")
        a, b = (json.loads(self.r.files[f"{D.APPS}/{n}/compose.json"]) for n in ("guard", "guard-two"))
        for what in (lambda c: c["networks"]["default"]["name"], lambda c: c["networks"]["default"]["driver_opts"]["com.docker.network.bridge.name"],
                     lambda c: c["services"]["web"]["ports"][0], lambda c: c["name"]):
            self.assertNotEqual(what(a), what(b))
        self.assertFalse(set(a["volumes"]) & set(b["volumes"]))
        self.assertFalse({s["container_name"] for s in a["services"].values()} & {s["container_name"] for s in b["services"].values()})
        one = WebApp.objects.get(name="guard")
        self.assertNotEqual(leaks.env_of(one.repo).get("DJANGO_SECRET_KEY"), None)
        self.assertNotEqual(one.host_port, two.host_port)


class WaitTests(TestCase):
    def app(self):
        return WebApp(name="slow", title="Slow", main="web", host_port=20001, spec={"services": {"web": {}}})

    def go(self, pulses, answers=None, wait=100):
        """Time goes on 5 s with every sleep. → (did it answer, seconds waited, Progress)"""
        import requests
        t = [1000.0]
        seq = iter(pulses)
        state = {}

        def pulse(cmd, **kw):
            state["p"] = next(seq, state.get("p"))
            return {"there": True, "running": True, "restarts": 0, "exit": 0, "oom": False, "restarting": False, "cpu_ms": 0, "last": "", **state["p"]}

        def get(*a, **kw):
            got = answers(t[0] - 1000) if answers else None
            if got is None:
                raise requests.ConnectionError("refused")
            return mock.Mock(status_code=got)
        clock = mock.Mock(time=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + 5))
        with mock.patch.object(webapps, "time", clock), mock.patch.object(webapps, "call", pulse), mock.patch.object(webapps.requests.Session, "get", get):
            prog = webapps.Progress(self.app())
            ok = webapps.check_health(self.app(), wait=wait, progress=prog)
        return ok, t[0] - 1000, prog

    def test_one_that_works_at_its_start_gets_the_time_it_needs(self):
        ok, took, _p = self.go(({"cpu_ms": i * 2000, "last": f"Applying {i}"} for i in range(999)), lambda s: 302 if s > 600 else None)
        self.assertTrue(ok)
        self.assertGreater(took, 600)

    def test_not_for_ever_and_not_when_nothing_happens(self):
        ok, took, _p = self.go({"cpu_ms": i * 2000} for i in range(999))
        self.assertFalse(ok)
        self.assertLess(took, webapps.LONGEST + 30)
        ok, took, _p = self.go([{"cpu_ms": 5}])
        self.assertFalse(ok)
        self.assertLess(took, 120)

    def test_one_that_stops_again_and_again_is_not_waited_for(self):
        ok, took, p = self.go(({"restarts": i, "exit": 1, "oom": True, "cpu_ms": i * 9000} for i in range(99)), wait=240)
        self.assertFalse(ok)
        self.assertLess(took, 80)
        self.assertIn("ran out of memory", p.why)

    def test_an_error_page_is_an_answer(self):
        ok, took, p = self.go(({"cpu_ms": i * 9000} for i in range(999)), lambda s: 500)
        self.assertFalse(ok)
        self.assertLess(took, 120)
        self.assertIn("HTTP 500", p.said)

    def test_no_room_starts_nothing(self):
        vm = mock.Mock(available=80 * 1048576)
        with mock.patch("psutil.virtual_memory", return_value=vm):
            self.assertIn("only 80 MB of memory", webapps.no_room(self.app()))

    def test_the_log_of_a_failed_start_is_kept(self):
        with mock.patch.object(webapps, "call", return_value={"text": "2026-12-26T06:40:11.1Z one\n2026-12-26T06:40:12.1Z two\n"}):
            self.assertEqual(webapps.log_tail(self.app()), ["one", "two"])


class AgentTests(SimpleTestCase):
    def test_one_app_never_waits_for_another(self):
        a = Agent.__new__(Agent)
        a._own_locks = {}
        busy, go_on, done = threading.Event(), threading.Event(), []

        def up(name, **kw):
            if name == "big":
                busy.set()
                go_on.wait(10)
            done.append(name)
        a.cmd_docker_app_up = up
        t = threading.Thread(target=a.handle, args=({"cmd": "docker_app_up", "args": {"name": "big"}},))
        t.start()
        busy.wait(2)
        a.handle({"cmd": "docker_app_up", "args": {"name": "small"}})
        self.assertEqual(done, ["small"], "while the big one is still at it")
        go_on.set()
        t.join()

    def test_the_kit_goes_in_front_of_an_entrypoint(self):
        class R(RecordingRunner):
            def run(self, cmd, *a, **kw):
                if cmd[:3] == ["docker", "image", "inspect"]:
                    return 0, '["/app/entrypoint.sh"]\n', ""
                return super().run(cmd, *a, **kw)

        class A:
            runner = R()
        D.attach(A)
        a = A()
        a.cmd_docker_app_up("em", {"services": {"web": {"image": "x:1", "command": ["sh", "-c", 'exec "$@"', "ehs", "daphne", "a:b"], "port": 8000,
                                                        "host_port": 20001, "kit": "django", "hosts": {}}}})
        web = json.loads(a.runner.files[f"{D.APPS}/em/compose.json"])["services"]["web"]
        self.assertEqual((web["entrypoint"], web["command"]), (["sh", "-c", 'exec "$$@"', "ehs"], ["/app/entrypoint.sh", "daphne", "a:b"]))


class BesideTests(KitBoot):
    def test_a_worker_waits_for_the_database_of_the_web_part(self):
        import subprocess
        import sys

        from agent import docker
        kit = str(Path(docker.KIT) / "ehs_django.py")
        p = subprocess.Popen([sys.executable, kit, "side", "echo", "WORKER RUNS"], cwd=self.app, env=self.env, stdout=subprocess.PIPE, text=True)
        time.sleep(3)
        self.assertIsNone(p.poll())
        self.assertFalse((self.keep / "db/default.sqlite3").exists(), "it never makes an empty database itself")
        self.start()
        out, _ = p.communicate(timeout=60)
        self.assertIn("waiting for the database", out)
        self.assertIn("WORKER RUNS", out)

    def test_data_that_can_not_move_stays_where_it_is(self):
        env = {"DJANGO_SUPERUSER_USERNAME": "admin", "DJANGO_SUPERUSER_EMAIL": "a@example.com", "DJANGO_SUPERUSER_PASSWORD": "first-pass-1"}
        self.start(**env)
        # the project wants a real database now, and it can't be used
        self.settings('DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "x", "HOST": "127.0.0.1", "PORT": "1"}}\n')
        with mock.patch.dict(self.env, {}):
            (self.root / "slow.py").write_text("")
            kit = (Path(D.KIT) / "ehs_django.py").read_text().replace("range(30)", "range(1)").replace("time.sleep(2)", "time.sleep(0)")
            fast = self.root / "kit"
            fast.mkdir()
            (fast / "ehs_django.py").write_text(kit)
            (fast / "ehs_settings.py").write_text((Path(D.KIT) / "ehs_settings.py").read_text())
            with mock.patch("tests.test_django_kit.KIT", fast):
                out = self.start(**env)
                self.assertIn("stays on its SQLite database", out)
                r = self.answer("report")
        self.assertEqual((r["db"]["kind"], r["admins"]), ("sqlite3", 1))
        self.assertTrue(r["move_note"])
        self.assertTrue((self.keep / "db/default.sqlite3").exists())


class AuditPageTests(AppBoot):
    def test_a_detail_called_items_does_not_break_the_page(self):
        from apps.core.models import AuditLog
        AuditLog.objects.create(action="mikrotik.footprint", detail={"what": "remove", "items": ["dns_records", "ntp_client"]})
        r = self.client.get("/system/audit/")
        self.assertContains(r, "dns_records")
        self.assertContains(r, "what=remove")


