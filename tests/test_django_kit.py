"""Django apps on the box: the kit that serves their files, keeps their data and allows their addresses, from outside."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase

from agent import docker as D
from agent.core import RecordingRunner, ShellRunner
from apps.docker.models import WebApp
from apps.docker.services import djangokit, pipeline, webapps
from apps.docker.services.engine import DockerError

from .test_github_link import EASYMARKET, AppBoot

KIT = Path(D.KIT)
SETTINGS = '''
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = "django-insecure-abc"
DEBUG = True
ALLOWED_HOSTS = []
INSTALLED_APPS = ["django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
                  "django.contrib.messages", "django.contrib.staticfiles"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware",
              "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
              "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware"]
ROOT_URLCONF = "shop.urls"
WSGI_APPLICATION = "shop.wsgi.application"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {"context_processors": [
    "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
    "django.contrib.messages.context_processors.messages"]}}]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "assets"]
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
AUTH_PASSWORD_VALIDATORS = [{"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"}]
'''
PROJECT = {
    "manage.py": "import os, sys\nos.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shop.settings')\n"
                 "from django.core.management import execute_from_command_line\nexecute_from_command_line(sys.argv)\n",
    "shop/__init__.py": "", "shop/settings.py": SETTINGS,
    "shop/wsgi.py": "import os\nfrom django.core.wsgi import get_wsgi_application\n"
                    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shop.settings')\napplication = get_wsgi_application()\n",
    "shop/urls.py": "from django.contrib import admin\nfrom django.http import HttpResponse\nfrom django.urls import path\n"
                    "urlpatterns = [path('admin/', admin.site.urls), path('media/mine/<name>', lambda r, name: HttpResponse('no', status=403))]\n",
    "assets/site.css": "body{color:red}" * 60, "media/hello.txt": "hello", "media/bad.html": "<script>1</script>",
    "media/mine/secret.txt": "secret",
}
ASK = r'''
import json, sys
sys.path[:0] = [%r]
import ehs_django; ehs_django.enter()
import django; django.setup()
from django.test import Client
out = []
for path, kw in json.loads(sys.argv[1]):
    r = Client(raise_request_exception=False, HTTP_HOST='em.apps.lan').get(path, **kw)
    out.append({"status": r.status_code, "headers": {k.lower(): v for k, v in r.headers.items()} if hasattr(r, "headers") else {},
                "secure": {k: bool(c["secure"]) for k, c in r.cookies.items()},
                "body": (b"".join(r.streaming_content) if r.streaming else r.content).decode("latin1")[:4000]})
print("@@" + json.dumps(out))
''' % str(KIT)


class KitBoot(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.app, self.keep = self.root / "app", self.root / "keep"
        self.keep.mkdir()
        self.hosts = self.root / "hosts.json"
        self.hosts.write_text(json.dumps({"names": ["em.apps.lan", "shop.example.com"], "local": ["em.apps.lan"], "https": ["shop.example.com"]}))
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "EHS_", "PYTHONPATH", "GUNICORN"))},
                    "EHS_KEEP": str(self.keep), "EHS_TMP": str(self.root / "tmp"), "EHS_HOSTS_FILE": str(self.hosts), "PYTHONDONTWRITEBYTECODE": "1"}
        self.write(PROJECT)

    def write(self, files):
        for name, text in files.items():
            p = self.app / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def settings(self, more):
        self.write({"shop/settings.py": SETTINGS + more})

    def kit(self, *args, data=None, **env):
        return subprocess.run([sys.executable, str(KIT / "ehs_django.py"), *args], cwd=self.app, env={**self.env, **env},
                              input=json.dumps(data or {}), capture_output=True, text=True, timeout=120)

    def start(self, *cmd, **env):
        """What the container does; the "server" prints its command and gunicorn's extra settings."""
        stub = self.root / "bin"
        stub.mkdir(exist_ok=True)
        (stub / "gunicorn").write_text('#!/bin/sh\necho "RAN gunicorn $* | $GUNICORN_CMD_ARGS"\n')
        (stub / "gunicorn").chmod(0o755)
        r = self.kit("run", *(cmd or ("gunicorn", "shop.wsgi")), PATH=f"{stub}:{os.environ['PATH']}", **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def answer(self, *args, **kw):
        return D._kit_answer(0, self.kit(*args, **kw).stdout, "")

    def get(self, *asks, **env):
        r = subprocess.run([sys.executable, "-c", ASK, json.dumps([a if isinstance(a, (list, tuple)) else (a, {}) for a in asks])],
                           cwd=self.app, env={**self.env, **env}, capture_output=True, text=True, timeout=120)
        self.assertIn("@@", r.stdout, r.stderr[-3000:])
        return json.loads(r.stdout.split("@@")[-1])


class KitTests(KitBoot):
    def test_the_admin_has_its_css_with_debug_on_and_off(self):
        self.start()
        for debug in ("0", "1"):
            css, mine, gz, none = self.get("/static/admin/css/base.css", "/static/site.css",
                                           ("/static/site.css", {"HTTP_ACCEPT_ENCODING": "gzip"}), "/static/nope.css", EHS_DEBUG=debug)
            self.assertEqual((css["status"], css["headers"]["content-type"]), (200, "text/css"))
            self.assertIn("body{color:red}", mine["body"])
            self.assertEqual(gz["headers"]["content-encoding"], "gzip")
            self.assertLess(int(gz["headers"]["content-length"]), 200)
            self.assertEqual(none["status"], 404)
        first = self.get("/static/site.css")[0]
        again, part, past = self.get(("/static/site.css", {"HTTP_IF_NONE_MATCH": first["headers"]["etag"]}),
                                     ("/static/site.css", {"HTTP_RANGE": "bytes=4-7"}), ("/static/site.css", {"HTTP_RANGE": "bytes=99999-"}))
        self.assertEqual((again["status"], again["body"]), (304, ""))
        self.assertEqual((part["status"], part["body"], part["headers"]["content-length"]), (206, "{col", "4"))
        self.assertEqual(past["status"], 416)

    def test_nothing_else_is_served(self):
        self.start()
        (self.app / "media" / "link.txt").symlink_to("/etc/passwd") if not (self.app / "media").is_symlink() else \
            (self.keep / "media" / "link.txt").symlink_to("/etc/passwd")
        for r in self.get("/static/../shop/settings.py", "/static/%2e%2e/shop/settings.py", "/media/../manage.py", "/media/..%2fmanage.py",
                          "/media/%2fetc/passwd", "/media/link.txt", "/static/", "/media/", "/static//etc/passwd", "/media/a%00b", EHS_DEBUG="0"):
            self.assertEqual(r["status"], 404, r)
            self.assertNotIn("SECRET_KEY", r["body"])
            self.assertNotIn("root:", r["body"])

    def test_uploads_are_shown_but_never_run_and_the_projects_own_rules_win(self):
        self.start()
        ok, page, mine = self.get("/media/hello.txt", "/media/bad.html", "/media/mine/secret.txt", EHS_DEBUG="0")
        self.assertEqual((ok["status"], ok["body"]), (200, "hello"))
        self.assertIn("sandbox", page["headers"]["content-security-policy"])
        self.assertEqual(mine["status"], 403)
        self.assertEqual(self.get("/media/hello.txt", EHS_DEBUG="0", EHS_MEDIA="off")[0]["status"], 404)

    def test_the_database_and_uploads_survive_a_new_version(self):
        env = {"DJANGO_SUPERUSER_USERNAME": "admin", "DJANGO_SUPERUSER_EMAIL": "a@example.com", "DJANGO_SUPERUSER_PASSWORD": "first-pass-1"}
        out = self.start(**env)
        self.assertIn("RAN gunicorn shop.wsgi | --workers 2 --threads 4", out)
        self.assertTrue((self.keep / "db/default.sqlite3").is_file())
        self.assertEqual((self.keep / "media/hello.txt").read_text(), "hello")
        self.assertEqual(self.answer("person", data={"username": "bfoon", "password": "Keep-me-99", "create": True}), {"ok": True, "new": True})
        (self.keep / "media/new.txt").write_text("mine")
        shutil.rmtree(self.app)                              # the next version: a new container
        shutil.rmtree(self.root / "tmp")
        self.write(PROJECT)
        self.start(**env)
        r = self.answer("report")
        self.assertEqual((r["users"], r["admins"], r["pending"], r["static_ok"]), (2, 2, 0, True))
        self.assertEqual(self.get("/media/new.txt")[0]["body"], "mine")
        self.assertIn("too short", self.answer("person", data={"username": "bfoon", "password": "x", "create": False})["error"])
        self.assertIn("no user", self.answer("person", data={"username": "nobody", "password": "Keep-me-99"})["error"])

    def test_a_database_that_was_inside_the_version_before_comes_along(self):
        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=self.app, env=self.env, check=True, capture_output=True)
        got = self.answer("pack")
        self.assertEqual(got["got"], ["db.sqlite3", "3 uploads"])
        c = sqlite3.connect(Path(got["at"]) / "db/default.sqlite3")
        self.assertEqual(c.execute("SELECT count(*) FROM auth_user").fetchone(), (0,))
        c.close()

    def test_a_leftover_database_is_put_aside_only_when_it_has_no_users_table(self):
        def make(sql):
            (self.app / "db.sqlite3").unlink(missing_ok=True)
            c = sqlite3.connect(self.app / "db.sqlite3")
            c.executescript("CREATE TABLE django_migrations (id integer primary key autoincrement, app varchar(255), name varchar(255), applied datetime);"
                            "INSERT INTO django_migrations (app, name, applied) VALUES ('admin', '0001_initial', '2024-01-01');" + sql)
            c.commit()
            c.close()
        make("")
        self.assertIn("put aside", self.start())
        self.assertEqual(self.answer("report")["pending"], 0)
        self.assertEqual(len(list((self.keep / "db").glob("*.leftover-*"))), 1)
        shutil.rmtree(self.keep / "db")
        make("CREATE TABLE auth_user (id integer primary key);")
        out = self.start()
        self.assertNotIn("put aside", out)
        self.assertIn("its migrations failed", out)
        self.assertIn("InconsistentMigrationHistory", self.answer("report")["migrate_note"])

    def test_a_manifest_storage_that_can_not_be_made_falls_back(self):
        self.settings('STATIC_ROOT = BASE_DIR / "out"\nSTORAGES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}, '
                      '"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"}}\nDEBUG = False\n')
        self.assertNotIn("failed", self.start())
        page = self.get(("/admin/login/", {"HTTP_HOST": "em.apps.lan"}))[0]
        self.assertEqual(page["status"], 200)
        import re
        href = re.search(r'/static/admin/css/base\.[0-9a-f]+\.css', page["body"]).group(0)
        self.assertIn("immutable", self.get(href)[0]["headers"]["cache-control"])
        shutil.rmtree(self.app / "out")
        shutil.rmtree(self.root / "tmp")
        self.write({"assets/site.css": "a{background:url(not-there.png)}"})
        self.assertIn("plain names", self.start())
        page = self.get(("/admin/login/", {"HTTP_HOST": "em.apps.lan"}))[0]
        self.assertEqual(page["status"], 200, "every page was an error before")
        self.assertIn("/static/admin/css/base.css", page["body"])

    def test_its_addresses_and_cookies(self):
        self.settings("DEBUG = False\nALLOWED_HOSTS = ['mine.org']\nSESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True\nSECURE_SSL_REDIRECT = True\n")
        self.start()
        office, public, relay, other = self.get(*[("/admin/login/", kw) for kw in (
            {"HTTP_HOST": "em.apps.lan"}, {"HTTP_HOST": "shop.example.com", "HTTP_X_FORWARDED_PROTO": "https"},
            {"HTTP_HOST": "shop.example.com"}, {"HTTP_HOST": "evil.org"})])
        self.assertEqual((office["status"], office["secure"]), (200, {"csrftoken": False}), "or nobody signs in at the office")
        self.assertEqual((public["status"], public["secure"]), (200, {"csrftoken": True}))
        self.assertEqual((relay["status"], relay["headers"]["location"]), (302, "https://shop.example.com/admin/login/"))
        self.assertEqual(other["status"], 400)

    def test_the_switches_and_the_check_up(self):
        self.settings('CELERY_BROKER_URL = "redis://localhost:6379"\n')
        self.start()
        r = self.answer("report")
        self.assertEqual((r["debug"], r["key_public"], r["localhost"], r["admins"]), (True, True, ["CELERY_BROKER_URL"], 0))
        r = self.answer("report", EHS_DEBUG="0", EHS_SECRET_KEY="k" * 50)
        self.assertEqual((r["debug"], r["key_public"], r["own_key"]), (False, False, True))
        self.assertTrue(self.answer("manage", "showmigrations")["ok"])

    def test_the_development_server_becomes_gunicorn(self):
        code = ("import sys; sys.path[:0] = [%r]\nimport ehs_django as k\nk.enter(); k.has = lambda m: %s\n"
                "import json; print('@@' + json.dumps(k.server(json.loads(sys.argv[1]))))")

        def cmd(argv, has="True"):
            r = subprocess.run([sys.executable, "-c", code % (str(KIT), has), json.dumps(argv)], cwd=self.app, env=self.env,
                               capture_output=True, text=True)
            return json.loads(r.stdout.split("@@")[-1])
        want = ["gunicorn", "shop.wsgi:application", "--bind", "0.0.0.0:8000"]
        self.assertEqual(cmd(["python", "manage.py", "runserver", "0.0.0.0:8000"]), want)
        self.assertEqual(cmd(["python3", "manage.py", "runserver"]), want, "on 127.0.0.1 nobody would reach it")
        self.assertEqual(cmd(["sh", "-c", "python manage.py migrate && python manage.py runserver 0.0.0.0:8000 --noreload"])[2],
                         "python manage.py migrate && gunicorn shop.wsgi:application --bind 0.0.0.0:8000")
        self.assertEqual(cmd(["python", "manage.py", "runserver", "0.0.0.0:9000"], "False")[1:], ["manage.py", "runserver", "0.0.0.0:9000", "--noreload"])
        self.assertEqual(cmd(["daphne", "shop.asgi:application"]), ["daphne", "shop.asgi:application"])
        self.settings('ASGI_APPLICATION = "shop.asgi.application"\n')
        self.assertIn("runserver", cmd(["python", "manage.py", "runserver", "8000"]))

    def test_not_a_django_project_and_broken_settings_start_as_they_are(self):
        self.settings("raise RuntimeError('odd')\n")
        self.assertIn("RAN gunicorn shop.wsgi", self.start())
        (self.app / "manage.py").unlink()
        self.assertIn("starts as it is", self.start())


class AgentTests(TestCase):
    SPEC = {"services": {"web": {"image": "ehs-app-em:1", "command": ["sh", "-c", 'exec "$P" "$@"'], "env": {"PW": "a$b"}, "port": 8000,
                                 "host_port": 20001, "kit": "django", "hosts": {"names": ["em.apps.lan", "1.2.3.4", 'x"y', "../z"]}}}}

    def agent(self):
        class A:
            runner = RecordingRunner()
        D.attach(A)
        return A()

    def test_the_kit_is_the_only_folder_of_the_box_an_app_sees(self):
        c = D.compose("em", self.SPEC)
        self.assertEqual(c["services"]["web"]["volumes"], [f"{D.APPS}/em/kit:/ehs:ro", "ehs-em-django:/ehs-data"])
        self.assertTrue(c["volumes"]["ehs-em-django"]["external"])
        with self.assertRaises(ValueError):
            D.compose("em", {"services": {"web": {**self.SPEC["services"]["web"], "kit": "/etc"}}})

    def test_a_dollar_stays_a_dollar(self):
        a = self.agent()
        a.cmd_docker_app_up("em", self.SPEC)
        path = f"{D.APPS}/em/compose.json"
        web = json.loads(a.runner.files[path])["services"]["web"]
        self.assertEqual((web["command"][2], web["environment"]["PW"]), ('exec "$$P" "$$@"', "a$$b"))
        self.assertEqual(json.loads(a.runner.files[f"{D.APPS}/em/kit/hosts.json"])["names"], ["em.apps.lan", "1.2.3.4"])
        a.runner.files[path] = json.dumps({"services": {"web": {"environment": {"PW": "a$b"}}}})
        a.cmd_docker_app_up("em", self.SPEC)
        web = json.loads(a.runner.files[path])["services"]["web"]
        self.assertEqual(web["environment"]["PW"], "a$b", "its database was made with it as it was")
        self.assertTrue(a.cmd_docker_app_hosts("em", {"names": ["new.example.com"]})["changed"])
        self.assertFalse(a.cmd_docker_app_hosts("em", {"names": ["new.example.com"]})["changed"])

    def test_only_a_fixed_list_and_no_password_on_the_command_line(self):
        a = self.agent()
        a.cmd_docker_django("em", "web", "person", {"username": "x", "password": "S3cret-pass"})
        self.assertNotIn("S3cret-pass", str(a.runner.commands))
        for bad in ("shell", "run", "flush"):
            with self.assertRaises(ValueError):
                a.cmd_docker_django("em", "web", bad)

    def test_a_version_that_does_not_answer_still_gives_its_database(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        dest = root / "volumes" / "v"
        dest.mkdir(parents=True)

        class R(ShellRunner):
            ran, fail_cp = [], False

            def run(self, cmd, input_text=None, timeout=60, check=False):
                self.ran.append(cmd)
                if cmd[:2] == ["docker", "inspect"]:
                    return 0, "true\n", ""
                if cmd[:3] == ["docker", "volume", "inspect"]:
                    return 0, str(dest) + "\n", ""
                if cmd[:2] == ["docker", "exec"]:
                    return 1, "", "is restarting"
                if cmd[:2] == ["docker", "diff"]:
                    return 0, "C /app\nC /app/db.sqlite3\nA /app/x.pyc\n", ""
                if cmd[:2] == ["docker", "cp"]:
                    if self.fail_cp or not cmd[2].endswith("/app/db.sqlite3"):
                        return 1, "", "no such file"
                    Path(cmd[3]).write_text("DATA")
                    return 0, "", ""
                return super().run(cmd, input_text, timeout, check)
        a = self.agent()
        a.runner = R()
        with mock.patch.object(D, "APPS", str(root / "apps")):
            self.assertEqual(a.cmd_docker_app_rescue("em", "web")["got"], ["db.sqlite3"])
            self.assertEqual((dest / "db/default.sqlite3").read_text(), "DATA")
            self.assertEqual(a.cmd_docker_app_rescue("em", "web")["note"], "its data is kept already")
            shutil.rmtree(dest / "db")
            R.fail_cp = True
            with self.assertRaisesRegex(RuntimeError, "could not be saved"):
                a.cmd_docker_app_rescue("em", "web")


class BoxTests(AppBoot):
    def em(self):
        self.gh.commit(EASYMARKET, "first")
        app, _seen = webapps.from_github("em", "acme/shop", by="boss")
        app.refresh_from_db()
        return app

    def compose(self):
        return json.loads(self.r.files[f"{D.APPS}/em/compose.json"])["services"]["web"]

    def test_a_django_app_starts_with_the_kit(self):
        app = self.em()
        web = self.compose()
        self.assertEqual(web["command"][3:], ["ehs", "gunicorn", "easymarket.wsgi:application", "--bind", "0.0.0.0:8000"])
        self.assertIn(f"{D.APPS}/em/kit:/ehs:ro", web["volumes"])
        self.assertIn("em.apps.lan", json.loads(self.r.files[f"{D.APPS}/em/kit/hosts.json"])["names"])
        self.assertEqual((app.spec["kit"], djangokit.stale(app)), (1, False))
        WebApp.objects.filter(pk=app.pk).update(share="site", share_url="https://em-1.apps.example.com", share_api="https://t.net/gw/em-1")
        djangokit.sync_hosts()
        h = json.loads(self.r.files[f"{D.APPS}/em/kit/hosts.json"])
        self.assertIn("em-1.apps.example.com", h["names"])
        self.assertEqual(h["https"], ["em-1.apps.example.com"])

    def test_one_from_before_asks_for_a_restart_and_its_data_comes_first(self):
        app = self.em()
        app.spec.pop("kit")
        WebApp.objects.filter(pk=app.pk).update(spec=app.spec)
        self.assertContains(self.client.get("/docker/apps/em/"), "Restart with it")
        calls = []
        real = djangokit.call

        def seen(cmd, **kw):
            calls.append(cmd)
            return {"got": ["db.sqlite3"]} if cmd == "docker_app_rescue" else real(cmd, **kw)
        with mock.patch.object(djangokit, "call", seen), mock.patch.object(webapps, "call", seen):
            self.client.post("/docker/apps/em/", {"a": "restart"})
        self.assertLess(calls.index("docker_app_rescue"), calls.index("docker_app_up"))
        self.assertEqual(WebApp.objects.get(pk=app.pk).spec["kit"], 1)

    def test_data_that_can_not_be_brought_along_stops_the_deploy_untouched(self):
        app = self.em()
        app.spec.pop("kit")
        WebApp.objects.filter(pk=app.pk).update(spec=app.spec)
        n = app.deploys.count()
        with mock.patch.object(djangokit, "call", side_effect=DockerError("no space")), mock.patch.object(webapps, "call") as up:
            with self.assertRaisesRegex(DockerError, "no space"):
                webapps.deploy(WebApp.objects.get(pk=app.pk), "ehs-app-em:next")
            up.assert_not_called()
        self.assertEqual((WebApp.objects.get(pk=app.pk).status, app.deploys.count()), ("running", n))

    def test_a_restart_brings_the_newest_kit(self):
        app = self.em()
        self.assertEqual((app.spec["kit"], djangokit.older(app)), (1, False))
        self.assertEqual(webapps.spec_for(app, app.image_tag)["services"]["web"]["env"]["EHS_APP"], app.name)
        app.spec["kit_rev"] = "of-before"
        app.save()
        self.assertContains(self.client.get(f"/docker/apps/{app.name}/"), "The box has improvements for this app")
        self.client.post(f"/docker/apps/{app.name}/", {"a": "restart"})
        app.refresh_from_db()
        self.assertFalse(djangokit.older(app))
        self.assertNotContains(self.client.get(f"/docker/apps/{app.name}/"), "The box has improvements for this app")

    def test_the_switches(self):
        self.em()
        self.client.post("/docker/apps/em/", {"a": "dj_debug", "debug": "0"})
        self.assertEqual(self.compose()["environment"]["EHS_DEBUG"], "0")
        self.client.post("/docker/apps/em/", {"a": "dj_key"})
        key = self.compose()["environment"]["EHS_SECRET_KEY"]
        self.assertGreater(len(key), 50)
        page = self.client.get("/docker/apps/em/")
        self.assertContains(page, "its own SECRET_KEY")
        self.assertNotContains(page, key)
        self.client.post("/docker/apps/em/", {"a": "dj_debug", "debug": ""})
        self.assertNotIn("EHS_DEBUG", self.compose()["environment"])
        self.assertEqual(self.compose()["environment"]["EHS_SECRET_KEY"], key)

    def test_the_card(self):
        app = self.em()
        rep = {"django": "5.2", "python": "3.12.1", "settings": "easymarket.settings", "static_ok": True, "debug": True, "key_public": True,
               "admin": True, "admins": 0, "users": 1, "pending": 2, "unmade": ["shop"], "localhost": ["CELERY_BROKER_URL"],
               "db": {"kind": "postgresql", "kept": True}, "media": {"set": True, "kept": True, "url": "/media/"}}
        with mock.patch.object(djangokit, "ask", return_value=rep):
            r = self.client.get("/docker/apps/em/django.json?fresh=1").json()
        self.assertIn("1 user", r["about"])
        self.assertEqual({x["do"] for x in r["rows"] if x["do"]}, {"migrate", "debug_off", "key"})
        self.assertEqual(next(x["tone"] for x in r["rows"] if x["title"] == "DEBUG is on"), "warn")
        WebApp.objects.filter(pk=app.pk).update(share="site")
        app.refresh_from_db()
        self.assertEqual(next(x["tone"] for x in djangokit.rows(app, rep) if x["title"] == "DEBUG is on"), "bad", "it is public")
        with mock.patch.object(djangokit, "ask", return_value={"ok": True, "new": True}) as ask:
            r = self.client.post("/docker/apps/em/django.json", {"what": "person", "username": "bfoon", "password": "Pw-123456", "create": "1"})
            self.assertTrue(r.json()["ok"])
            self.assertEqual(ask.call_args.args[2]["username"], "bfoon")
        self.assertIn("Choose", self.client.post("/docker/apps/em/django.json", {"what": "flush"}).json()["text"])

    def test_what_the_box_builds(self):
        self.gh.commit({"manage.py": "", "shop/wsgi.py": "", "shop/asgi.py": "", "requirements.txt": "Django\nchannels\nWeasyPrint\npsycopg2\n"}, "x")
        app, seen = webapps.from_github("live", "acme/shop", by="boss", deploy_now=False)
        self.assertEqual(seen["stack"], "Python (Django, live)")
        self.assertIn("libpango-1.0-0", seen["dockerfile"])
        self.assertIn("gcc libpq-dev", seen["dockerfile"])
        self.assertIn('"uvicorn", "shop.asgi:application"', seen["dockerfile"])
        self.assertEqual(seen["project"]["release"], "django")
        self.assertEqual(pipeline._py_system("django\npsycopg2-binary\npsycopg[binary]\n"), "")


class NeighbourTests(SimpleTestCase):
    """Two apps at one address, and live pages that wait."""
    def kit(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ehs_django_t", KIT / "ehs_django.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_each_app_has_its_own_session_cookie(self):
        k = self.kit()
        for app, ns, want in (("easy-guard", {}, "sessionid_easy_guard"), ("em", {"SESSION_COOKIE_NAME": "sessionid"}, "sessionid_em"),
                              ("em", {"SESSION_COOKIE_NAME": "mine"}, "mine"), ("", {}, None)):
            with mock.patch.dict(os.environ, {"EHS_APP": app}):
                k.own_cookie(ns)
            self.assertEqual(ns.get("SESSION_COOKIE_NAME"), want)

    def test_live_pages_wait_longer_than_a_message_takes(self):
        k = self.kit()
        old = {"default": {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": ["redis://redis:6379/0", ("redis", 6379), {"address": "redis://r", "socket_timeout": 60}], "capacity": 9}},
               "mem": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
        ns = {"CHANNEL_LAYERS": old}
        k.patient_channels(ns)
        conf = ns["CHANNEL_LAYERS"]["default"]["CONFIG"]
        self.assertEqual(conf["hosts"], [{"socket_timeout": 30, "address": "redis://redis:6379/0"}, {"socket_timeout": 30, "host": "redis", "port": 6379},
                                         {"socket_timeout": 60, "address": "redis://r"}])
        self.assertEqual((conf["capacity"], ns["CHANNEL_LAYERS"]["mem"]), (9, old["mem"]))
        self.assertEqual(old["default"]["CONFIG"]["hosts"][0], "redis://redis:6379/0", "the project's own settings are not touched")
        for odd in ({}, {"CHANNEL_LAYERS": None}, {"CHANNEL_LAYERS": {"default": None}}, {"CHANNEL_LAYERS": {"default": {"BACKEND": "channels_redis.core.X"}}}):
            k.patient_channels(odd)
