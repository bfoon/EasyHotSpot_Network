"""Passwords in a project's code: found, moved into the .env on the box, the code proven to do the same, tried on the
box, and only then sent to GitHub; old versions cleaned; nothing new let out. Every secret here is made up."""
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase


from apps.docker.models import WebApp
from apps.docker.services import pipeline, webapps
from apps.forge.models import Pipeline, Secret
from apps.forge.services import git as G
from apps.forge.services import leaks, secretfix, secretpurge, secretscan
from apps.forge.tasks import link_sync

from .test_github_link import EASYMARKET, AppBoot

SID = "AC" + "0a1b2c3d" * 4
TOKEN = "9f8e7d6c5b4a3210" * 2
GMAIL = "qwqw erer tyty uiui"
KEY = "django-insecure-" + "k#9r$m=x&w(q" * 4
DB = "Rice@pot7"
URL = "postgres://postgres:Rice%40pot7@db:5432/easy_market"
SETTINGS = f'''"""Settings."""
from __future__ import annotations
import os

SECRET_KEY = os.environ.get('SECRET_KEY', '{KEY}')
DEBUG = True
EMAIL_HOST_USER = 'shop@gmail.com'
EMAIL_HOST_PASSWORD = '{GMAIL}'  # app password
TWILIO_ACCOUNT_SID = '{SID}'
TWILIO_AUTH_TOKEN = "{TOKEN}"
# the old token was {TOKEN}
AUTH_PASSWORD_VALIDATORS = [{{'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'}}]
PASSWORD_RESET_URL = 'accounts:password_reset'
GOOGLE_MAPS_API_KEY = 'your_google_maps_api_key_here'
DATABASES = {{'default': {{'ENGINE': 'x', 'PASSWORD': 'Fish_and_9_rice'}}}}
'''
NOTIFY = f"URL = 'https://api.twilio.com/2010-04-01/Accounts/{SID}/Messages.json'\n"
PROJECT = {**EASYMARKET, "easymarket/settings.py": SETTINGS, "marketplace/notifications.py": NOTIFY,
           "README.md": f"Sign in with {GMAIL}\n", "requirements.txt": "Django>=4.2\ngunicorn\n"}
VALUES = (SID, TOKEN, GMAIL, KEY, DB, "Rice%40pot7", "Fish_and_9_rice")


class ScanTests(SimpleTestCase):
    def names(self, path, text, **kw):
        return {(f["env"], f["how"], f["sure"]) for f in secretscan.scan_file(path, text.encode(), **kw)}

    def test_a_django_project(self):
        got = self.names("shop/settings.py", SETTINGS)
        self.assertEqual({n for n, _h, sure in got if sure},
                         {"SECRET_KEY", "EMAIL_HOST_PASSWORD", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "DB_PASSWORD"})

    def test_what_is_no_secret(self):
        for path, text in (("shop/views.py", 'pw = request.POST.get("password")\nlabel = "Password"\nTOKEN_RE = r"^[A-Za-z0-9]{40}$"\n'
                                             'password = forms.CharField(label="Your password here")\ntoken_url = "https://x.org/token"\n'),
                           ("config/settings.py", 'PASSWORD = os.environ["PW"]\nAPI_KEY = ""\nSECRET = "changeme"\nTOKEN = "<your token>"\n'
                                                  'LOGIN = "postgres://user:${PW}@db/x"\n'),
                           ("tests/test_x.py", 'password = "Correct-horse-9"\n'), ("package-lock.json", '{"token": "Abc123Abc123Abc123"}')):
            self.assertEqual([f for f in secretscan.scan_file(path, text.encode()) if f["sure"]], [], path)
        self.assertFalse(secretscan.wanted("node_modules/x/index.js"))

    def test_a_test_s_password_is_no_secret_a_real_token_there_is(self):
        for p in ("apps/devices/tests.py", "tests.py", "src/test.js", "conftest.py", "tests/test_x.py"):
            self.assertIsNone(secretscan.judge("PW", "k3Jd92kfLs0q-Pz7", p), p)
        self.assertTrue(secretscan.judge("PW", "k3Jd92kfLs0q-Pz7", "apps/devices/services.py")[2])
        self.assertTrue(secretscan.judge("KEY", "ghp_" + "a1B2" * 10, "apps/devices/tests.py")[2])

    def test_known_shapes_anywhere(self):
        tok = "ghp_" + "Ab3" * 12
        for path in ("deploy.sh", "app.js", "notes/README.md", "x.py", "config.yml"):
            text = f'TOKEN="{tok}"\n' if path != "config.yml" else f"token: {tok}\n"
            self.assertTrue(any(f["value"] == tok and f["sure"] for f in secretscan.scan_file(path, text.encode())), path)

    def test_browser_code_is_said_not_moved(self):
        f = secretscan.scan_file("static/app.js", b'const mapsKey = "AIza' + b"B" * 35 + b'";', False)[0]
        self.assertEqual(f["how"], "hand")
        self.assertIn("browser", f["why"])
        self.assertTrue(secretscan.server_js("index.js", '{"dependencies": {"express": "4"}}'))
        self.assertFalse(secretscan.server_js("src/App.js", '{"dependencies": {"vite": "5"}}'))

    def test_env_files_keys_and_databases(self):
        self.assertEqual(secretscan.parse_env("A=1\nexport B='x y'\n# C=2\nD=\"p#q\" # note\nE=v # note\n"), {"A": "1", "B": "x y", "D": "p#q", "E": "v"})
        self.assertEqual(secretscan.scan_file(".env", b"DEBUG=1\nAPI_KEY=Zz9Yy8Xx7Ww6\n")[0]["how"], "env")
        self.assertEqual(secretscan.scan_file(".env.example", b"API_KEY=\n"), [])
        pem = "-----BEGIN PRIVATE KEY-----\n" + "QUJD" * 30 + "\n-----END PRIVATE KEY-----\n"
        self.assertEqual(secretscan.scan_file("certs/server.pem", pem.encode())[0]["how"], "file")
        self.assertEqual(secretscan.scan_file("google.json", json.dumps({"private_key": pem}).encode())[0]["how"], "file")

    def test_a_hint_says_nothing_of_a_short_password(self):
        self.assertNotIn("Fish", secretscan.hint("Fish_and_9_rice"))


class FixTests(SimpleTestCase):
    def run_py(self, text, env, names, folder=None):
        with tempfile.TemporaryDirectory() as d:
            d = folder or d
            Path(d, "settings.py").write_bytes(text if isinstance(text, bytes) else text.encode())
            r = subprocess.run([sys.executable, "-c", f"import json, settings as s; print(json.dumps([getattr(s, n) for n in {names!r}]))"], cwd=d,
                               env={"PATH": "/usr/bin", "PYTHONDONTWRITEBYTECODE": "1", **env}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)

    def test_the_program_reads_what_it_read_before(self):
        chosen = {KEY: "SECRET_KEY", GMAIL: "EMAIL_HOST_PASSWORD", SID: "TWILIO_ACCOUNT_SID", TOKEN: "TWILIO_AUTH_TOKEN", "Fish_and_9_rice": "DB_PASSWORD"}
        new, need = secretfix.fix_python(SETTINGS.encode(), chosen)
        self.assertEqual(need, {n: v for v, n in chosen.items()})
        for v in chosen:
            self.assertNotIn(v, new.decode())
        self.assertIn("# the old token was <TWILIO_AUTH_TOKEN>", new.decode())
        names = ["SECRET_KEY", "EMAIL_HOST_PASSWORD", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "DATABASES", "DEBUG", "PASSWORD_RESET_URL"]
        self.assertEqual(self.run_py(new, need, names), self.run_py(SETTINGS, {}, names))
        with tempfile.TemporaryDirectory() as d:                 # on a developer's computer: a .env file next to it
            Path(d, ".env").write_text(secretfix.env_text(need))
            self.assertEqual(self.run_py(new, {}, names, d), self.run_py(SETTINGS, {}, names))
        bare = self.run_py(new, {}, ["SECRET_KEY", "EMAIL_HOST_PASSWORD"])       # an image being built has no .env
        self.assertGreater(len(bare[0]), 40, "Django refuses to start with an empty key")
        self.assertEqual(bare[1], "")

    def test_odd_python(self):
        v = "Fish_and_9_rice"
        for src in (f"#!/usr/bin/env python\n# -*- coding: utf-8 -*-\nPASSWORD = '{v}'\n", f"PASSWORD = b'{v}'\n", f"é = 'é'; PASSWORD = '{v}'; ü = 1\n",
                    "PASSWORD = ('Fish_and'\n            '_9_rice')\n", f"PASSWORD = '{v}'\r\nX = 1\r\n", f"class C:\n    def f(self, password='{v}'):\n        return password\n"
                    "PASSWORD = C().f()\n", f"PASSWORD = '''{v}'''.upper()\n", f"PASSWORD = f'{{1}}' + '{v}'\n"):
            new, need = secretfix.fix_python(src.encode(), {v: "PASSWORD"})
            self.assertEqual(need, {"PASSWORD": v}, src)
            get = "import settings as s\np = s.PASSWORD\nprint(p.decode() if isinstance(p, bytes) else p)"
            out = []
            for text, env in ((src.encode(), {}), (new, need)):
                with tempfile.TemporaryDirectory() as d:
                    Path(d, "settings.py").write_bytes(text)
                    out.append(subprocess.run([sys.executable, "-c", get], cwd=d, env={"PATH": "/usr/bin", "PYTHONIOENCODING": "utf-8", **env},
                                              capture_output=True, text=True, check=True).stdout)
            self.assertEqual(out[0], out[1], src)
        same, need = secretfix.fix_python(b'"""Say Fish_and_9_rice."""\nX = 1\n', {v: "PASSWORD"})
        self.assertEqual(need, {})
        with self.assertRaises(secretfix.CanNot):
            secretfix.fix_python(b"print 'Fish_and_9_rice'\n", {v: "PASSWORD"})

    def test_docker_compose(self):
        text = EASYMARKET["docker-compose.yml"]
        new, need = secretfix.fix_compose(text.encode(), {DB: "POSTGRES_PASSWORD", URL: "DATABASE_URL"})
        self.assertEqual(need, {"POSTGRES_PASSWORD": DB, "DATABASE_URL": URL})
        self.assertIn("POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}", new.decode())
        self.assertIn("DATABASE_URL=${DATABASE_URL}", new.decode())

    def test_javascript_runs_the_same(self):
        import shutil
        src = f'// key {TOKEN}\nconst apiKey = "{TOKEN}";\nconst o = {{ secret: process.env.APP_KEY || \'Fish_and_9_rice\', url: "https://x.org/{TOKEN}/y" }};\n' \
              'console.log(JSON.stringify([apiKey, o.secret]));\n'
        new, need = secretfix.fix_js(src.replace(f', url: "https://x.org/{TOKEN}/y"', "").encode(), {TOKEN: "API_KEY", "Fish_and_9_rice": "APP_KEY"})
        self.assertEqual(need, {"API_KEY": TOKEN, "APP_KEY": "Fish_and_9_rice"})
        self.assertNotIn(TOKEN, new.decode())
        if shutil.which("node"):
            r = subprocess.run(["node", "-e", new.decode()], env={"PATH": __import__("os").environ["PATH"], **need}, capture_output=True, text=True)
            self.assertEqual(json.loads(r.stdout), [TOKEN, "Fish_and_9_rice"], r.stderr)

    def test_the_env_file_reads_back(self):
        vals = {"A": "x y#z", "B": "it's", "C": "$HOME`x`", "D": "a=b", "E": 'say "hi"'}
        self.assertEqual(secretscan.parse_env(secretfix.env_text(vals)), vals)


class LeakBoot(AppBoot):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(leaks, "upstream_public", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def em(self, token=True, files=None):
        self.gh.commit(files or PROJECT, "first")
        self.gh.commit({"shop.txt": "1"}, "second")
        app, _seen = webapps.from_github("em", "acme/shop", by="boss", secret="ghp_x" if token else "")
        app.refresh_from_db()
        self.repo = app.repo
        self.repo.refresh_from_db()
        return app

    def ids(self, sure=True):
        return [r["id"] for r in self.repo.leaks["rows"] if r["how"] != "hand" and (r["sure"] or not sure)]

    def github(self, rev="main"):
        return self.gh.run("git", "--git-dir", str(self.gh.bare), "grep", "-h", "-e", "", rev)

    def everything_on_github(self):
        out = b""
        bare = ["git", "--git-dir", str(self.gh.bare)]
        for ln in subprocess.run([*bare, "rev-list", "--objects", "--all"], capture_output=True, text=True).stdout.splitlines():
            out += subprocess.run([*bare, "cat-file", "-p", ln.split()[0]], capture_output=True).stdout
        return out


class LeakTests(LeakBoot):
    def test_found_after_it_arrives_and_no_value_is_kept_or_shown(self):
        from apps.monitoring.models import Alert
        self.em()
        self.assertEqual({r["env"] for r in self.repo.leaks["rows"] if r["sure"]},
                         {"SECRET_KEY", "EMAIL_HOST_PASSWORD", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "DB_PASSWORD", "POSTGRES_PASSWORD", "DATABASE_URL"})
        self.assertTrue(Alert.objects.filter(title__contains="Passwords or keys in the code of em").exists())
        page = self.client.get("/forge/r/em/secrets/").content.decode() + self.client.get("/docker/apps/em/").content.decode().split("Settings of")[0]
        self.assertIn("Anyone can read this project", page)
        self.assertIn("See and fix", page)
        for v in VALUES:
            self.assertNotIn(v, json.dumps(self.repo.leaks))
            self.assertNotIn(v, page)
        self.assertContains(self.client.get("/forge/r/em/"), "in the code")

    def test_moved_tried_on_the_box_then_sent(self):
        app = self.em()
        n = app.deploys.count()
        self.client.post("/forge/r/em/secrets/", {"a": "fix", "id": self.ids()})
        st = leaks.progress(self.repo)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual([s["state"] for s in st["steps"]], ["ok"] * len(st["steps"]), st)
        now = self.github()
        for v in VALUES:
            self.assertNotIn(v, now)
        self.assertIn('os.environ.get("TWILIO_ACCOUNT_SID", "") + \'/Messages.json\'', now)
        self.assertIn("EMAIL_HOST_PASSWORD=\n", now)
        self.assertIn("!.env.example", now)
        self.assertIn("Sign in with <EMAIL_HOST_PASSWORD>", now)
        app.refresh_from_db()
        self.assertEqual(app.deploys.count(), n + 1, "tried once, not deployed again after the push")
        from agent import docker as D
        env = json.loads(self.r.files[f"{D.APPS}/em/compose.json"])["services"]["web"]["environment"]
        self.assertEqual((env["EMAIL_HOST_PASSWORD"], env["TWILIO_AUTH_TOKEN"], env["DATABASE_URL"]), (GMAIL, TOKEN, URL))
        self.assertNotIn("EMAIL_HOST_PASSWORD", str(app.spec))
        s = Secret.objects.get(repo=self.repo, name="EMAIL_HOST_PASSWORD")
        self.assertNotIn(GMAIL, s.value_enc)
        self.assertTrue(s.was_public)
        plan = pipeline.compose_plan(self.repo, G.resolve(self.repo, "main"))
        self.assertEqual((plan["parts"]["db"]["env"]["POSTGRES_PASSWORD"], plan["web"]["env"]["DATABASE_URL"]), (DB, URL), "the .env fills the compose file")
        self.repo.refresh_from_db()
        self.assertEqual(leaks.open_rows(self.repo), [])
        self.assertTrue(self.repo.leaks["history"])

    def test_when_the_app_does_not_answer_nothing_changes_anywhere(self):
        app = self.em()
        before, there = G.refs(self.repo), self.github()
        with mock.patch.object(webapps, "check_health", side_effect=[False, True, True, True]), mock.patch.object(webapps, "why_down", return_value=""):
            self.assertFalse(leaks.fix(self.repo, self.ids(), "boss"))
        st = leaks.progress(self.repo)
        self.assertIn("Nothing was changed", st["text"])
        self.assertEqual((G.refs(self.repo), self.github()), (before, there))
        self.assertFalse(Secret.objects.filter(repo=self.repo).exists())
        app.refresh_from_db()
        self.assertEqual(app.status, "running")

    def test_every_branch_and_without_a_token(self):
        self.gh.commit(PROJECT, "first")
        self.gh.commit({"easymarket/settings.py": SETTINGS + "EXTRA = 1\n"}, "work", branch="dev")
        app, _s = webapps.from_github("em", "acme/shop", by="boss")
        self.repo = app.repo
        self.repo.refresh_from_db()
        self.assertTrue(leaks.fix(self.repo, self.ids(), "boss"))
        dev = G.blob(self.repo, "dev", "easymarket/settings.py")[0].decode()
        self.assertIn("EXTRA = 1", dev)
        self.assertNotIn(GMAIL, dev)
        self.assertIn("GitHub still has the old code", leaks.progress(self.repo)["text"])
        self.assertIn(GMAIL, self.github())

    def test_a_committed_env_file_and_a_key_file(self):
        pem = "-----BEGIN PRIVATE KEY-----\n" + "QUJD" * 30 + "\n-----END PRIVATE KEY-----\n"
        app = self.em(files={**EASYMARKET, ".env": f"DEBUG=1\nSTRIPE_SECRET='{TOKEN}'\n", "keys/server.pem": pem})
        self.assertTrue(leaks.fix(self.repo, self.ids(), "boss"), leaks.progress(self.repo))
        files = leaks.files_at(self.repo, "main")
        self.assertNotIn(".env", files)
        self.assertNotIn("keys/server.pem", files)
        self.assertEqual({k: leaks.env_of(self.repo)[k] for k in ("DEBUG", "STRIPE_SECRET")}, {"DEBUG": "1", "STRIPE_SECRET": TOKEN})
        with tempfile.TemporaryDirectory() as d:
            leaks.put_files(self.repo, d)
            self.assertEqual(Path(d, "keys/server.pem").read_text(), pem, "the build still has it")
        z = self.client.post("/forge/r/em/secrets/", {"a": "download"})
        with zipfile.ZipFile(io.BytesIO(z.content)) as f:
            self.assertEqual(sorted(f.namelist()), [".env", "keys/server.pem"])
        self.assertIn("/keys/server.pem", G.blob(self.repo, "main", ".gitignore")[0].decode())
        self.assertEqual(app.name, "em")

    def test_a_name_the_app_uses_for_something_else(self):
        app = self.em()
        app.spec["services"]["web"]["env"]["EMAIL_HOST_PASSWORD"] = "another-1-here"
        WebApp.objects.filter(pk=app.pk).update(spec=app.spec)
        self.assertTrue(leaks.fix(self.repo, self.ids(), "boss"))
        self.assertEqual(leaks.env_of(self.repo)["EMAIL_HOST_PASSWORD_2"], GMAIL)
        self.assertIn('EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD_2", "")', G.blob(self.repo, "main", "easymarket/settings.py")[0].decode())

    def test_made_new(self):
        self.em()
        leaks.fix(self.repo, self.ids(), "boss")
        page = self.client.get("/forge/r/em/secrets/")
        self.assertContains(page, "myaccount.google.com/apppasswords")
        self.assertContains(page, "console.twilio.com")
        with mock.patch("apps.docker.tasks.app_start.delay") as go:
            self.client.post("/forge/r/em/secrets/", {"a": "value", "name": "EMAIL_HOST_PASSWORD", "value": "abab cdcd efef ghgh"})
            go.assert_called_once()
        self.assertEqual(leaks.env_of(self.repo)["EMAIL_HOST_PASSWORD"], "abab cdcd efef ghgh")
        self.assertFalse(Secret.objects.get(repo=self.repo, name="EMAIL_HOST_PASSWORD").was_public)
        self.assertFalse(Secret.objects.get(repo=self.repo, name="TWILIO_ACCOUNT_SID").was_public, "an account's id can't be made new")
        self.client.post("/forge/r/em/secrets/", {"a": "new_key", "name": "SECRET_KEY"})
        self.assertGreater(len(leaks.env_of(self.repo)["SECRET_KEY"]), 50)
        self.assertNotEqual(leaks.env_of(self.repo)["SECRET_KEY"], KEY)
        with self.assertRaises(leaks.LeakError):
            leaks.new_key(self.repo, "TWILIO_AUTH_TOKEN")
        self.assertTrue(leaks.inside(self.repo, "POSTGRES_PASSWORD") and leaks.inside(self.repo, "DATABASE_URL"))
        with self.assertRaisesRegex(leaks.LeakError, "own database"):
            leaks.set_value(self.repo, "POSTGRES_PASSWORD", "x")

    def test_pipelines_get_the_env_and_hide_it(self):
        self.em()
        leaks.fix(self.repo, self.ids(), "boss")
        from apps.forge.services import ci
        env, mask = ci._env(Pipeline.objects.filter(repo=self.repo).first().jobs.first())
        self.assertEqual(env["TWILIO_AUTH_TOKEN"], TOKEN)
        self.assertIn(TOKEN, mask)

    def test_said_to_be_no_secret(self):
        self.em()
        row = next(r for r in self.repo.leaks["rows"] if r["env"] == "DB_PASSWORD")
        self.client.post("/forge/r/em/secrets/", {"a": "ok", "fp": row["fp"]})
        self.repo.refresh_from_db()
        self.assertNotIn("DB_PASSWORD", {r["env"] for r in leaks.open_rows(self.repo)})

    def test_nothing_new_goes_to_github(self):
        self.em(files=EASYMARKET)
        G.commit_files(self.repo, "main", {"pay.py": f'STRIPE_SECRET = "{TOKEN}"\n'.encode()}, "pay", "boss")
        r = link_sync(self.repo, push=True)
        self.assertIn("held back: pay.py", r["note"] + str(r["pushed"]))
        self.assertNotIn(TOKEN, self.github())
        self.repo.refresh_from_db()
        leaks.look(self.repo)
        self.assertTrue(leaks.fix(self.repo, self.ids(), "boss"))
        self.assertIn("STRIPE_SECRET", self.github(), "fixed, cleaned on the way, and sent")
        self.assertNotIn(TOKEN.encode(), self.everything_on_github())

    # ------------------------------------------------ held back: what then
    def held(self, how="ask", files=None):
        self.em(files=EASYMARKET)
        self.repo.on_secret = how
        self.repo.save()
        G.commit_files(self.repo, "main", files or {"pay.py": f'STRIPE_SECRET = "{TOKEN}"\n'.encode()}, f"pay with {TOKEN}", "boss")
        G.commit_files(self.repo, "main", {"note.txt": b"later\n"}, "later", "boss")
        r = link_sync(self.repo, push=True)
        self.repo.refresh_from_db()
        return r

    def release(self, how, status=200, **kw):
        r = self.client.post("/api/v1/forge/repos/em/", json.dumps({"action": "release", "how": how, **kw}), content_type="application/json")
        self.assertEqual(r.status_code, status, r.content[:300])
        self.repo.refresh_from_db()
        return r.json()

    def test_held_back_and_asked_without_showing_it(self):
        from apps.monitoring.models import Alert
        self.held()
        row = self.repo.held["main"][0]
        self.assertEqual((row["path"], row["line"], row["env"], row["now"]), ("pay.py", 1, "STRIPE_SECRET", True))
        self.assertEqual(Alert.objects.filter(title__contains="waits for you").count(), 1)
        info = self.client.get("/api/v1/forge/repos/em/").content.decode() + self.client.get("/forge/r/em/secrets/").content.decode()
        self.assertIn("Fix it and push", info)
        self.assertNotIn(TOKEN, info + json.dumps(self.repo.held))

    def test_fix_it_and_push(self):
        self.held()
        old = G.resolve(self.repo, "main")
        self.release("fix")
        st = leaks.progress(self.repo)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual((self.repo.held, self.repo.link_state["main"]), ({}, "same"))
        self.assertNotIn(TOKEN.encode(), self.everything_on_github())
        self.assertIn("os.environ", self.github())
        self.assertEqual(leaks.env_of(self.repo)["STRIPE_SECRET"], TOKEN)
        log = G.log(self.repo, "main", 10)
        self.assertEqual([c["subject"] for c in log][1:3], ["later", "pay with REMOVED-SECRET"], "the same commits, cleaned")
        self.assertNotEqual(G.git(self.repo, "merge-base", "--is-ancestor", old, "main", check=False).returncode, 0)
        self.assertTrue(secretpurge.backups(self.repo))

    def test_only_in_a_commit_on_the_way(self):
        self.held()
        G.commit_files(self.repo, "main", {"pay.py": b'STRIPE_SECRET = ""\n'}, "by hand", "boss")
        tree, count = G.git(self.repo, "rev-parse", "main^{tree}"), G.git(self.repo, "rev-list", "--count", "main")
        link_sync(self.repo, push=True)
        self.repo.refresh_from_db()
        self.assertFalse(self.repo.held["main"][0]["now"])
        self.release("fix")
        self.assertEqual(leaks.progress(self.repo)["state"], "done", leaks.progress(self.repo))
        self.assertEqual((G.git(self.repo, "rev-parse", "main^{tree}"), G.git(self.repo, "rev-list", "--count", "main")), (tree, count))
        self.assertNotIn(TOKEN.encode(), self.everything_on_github())
        self.assertEqual(self.repo.link_state["main"], "same")

    def test_a_key_file_that_was_taken_out_again(self):
        self.held(files={"server.key": b"-----BEGIN PRIVATE KEY-----\nMIIBmadeup" + b"QUJD" * 30 + b"\n-----END PRIVATE KEY-----\n"})
        self.assertIn("main", self.repo.held)
        G.commit_files(self.repo, "main", {"server.key": None}, "out", "boss")
        self.release("fix")
        self.assertEqual(self.repo.link_state["main"], "same", leaks.progress(self.repo))
        self.assertNotIn(b"MIIBmadeup", self.everything_on_github())

    def test_by_itself(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.held("fix")
        self.assertIn("the box takes a password out", str(r["pushed"]))
        self.repo.refresh_from_db()
        self.assertEqual((self.repo.held, self.repo.link_state["main"]), ({}, "same"), leaks.progress(self.repo))
        self.assertNotIn(TOKEN.encode(), self.everything_on_github())

    def test_by_itself_tries_once_then_asks(self):
        with mock.patch.object(leaks, "fix", return_value=False) as fix:
            with self.captureOnCommitCallbacks(execute=True):
                self.held("fix")
            fix.assert_called_once()
            from django.core.cache import cache
            cache.delete(leaks._key(self.repo))
            with self.captureOnCommitCallbacks(execute=True):
                r = link_sync(self.repo, push=True)
            fix.assert_called_once()
        self.assertIn("held back", r["note"])
        self.assertNotIn("STRIPE", self.github())

    def test_not_a_secret_or_pushed_anyway(self):
        self.held()
        self.release("ok", fps=[self.repo.held["main"][0]["fp"]])
        self.assertIn(TOKEN, self.github())
        self.assertEqual(self.repo.held, {})
        G.commit_files(self.repo, "main", {"x.py": b'PAY_SECRET = "k3Jd92kfLs0qPz7Tq1"\n'}, "x", "boss")
        link_sync(self.repo, push=True)
        self.assertNotIn("PAY_SECRET", self.github())
        self.repo.refresh_from_db()
        self.release("push")
        self.assertIn("PAY_SECRET", self.github())
        self.assertEqual(self.repo.on_secret, "ask", "this once")

    def test_never_check_is_for_administrators(self):
        from django.contrib.auth import get_user_model

        from apps.core.models import UserProfile
        self.held()
        u = get_user_model().objects.create_user("devx", password="pw")
        UserProfile.objects.update_or_create(user=u, defaults={"role": "dev"})
        boss = self.client.session["_auth_user_id"]
        self.client.force_login(u)
        r = self.client.post("/api/v1/forge/repos/em/", json.dumps({"on_secret": "push"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.client.force_login(get_user_model().objects.get(pk=boss))
        self.client.post("/api/v1/forge/repos/em/", json.dumps({"on_secret": "push"}), content_type="application/json")
        self.repo.refresh_from_db()
        link_sync(self.repo, push=True)
        self.assertIn(TOKEN, self.github())


class PurgeTests(LeakBoot):
    def fixed(self, **kw):
        app = self.em(**kw)
        self.gh.git("tag", "-a", "v1", "-m", f"with {TOKEN}")
        self.gh.git("push", "--quiet", "origin", "v1")
        link_sync(self.repo)
        leaks.fix(self.repo, self.ids(), "boss")
        self.repo.refresh_from_db()
        return app

    def test_the_old_versions_too_here_and_on_github(self):
        self.fixed()
        self.assertIn(TOKEN.encode(), self.everything_on_github())
        tree, count = G.git(self.repo, "rev-parse", "main^{tree}"), G.git(self.repo, "rev-list", "--count", "main")
        old = G.resolve(self.repo, "main")
        self.client.post("/forge/r/em/secrets/", {"a": "purge", "confirm": "nope"})
        self.assertEqual(G.resolve(self.repo, "main"), old)
        self.client.post("/forge/r/em/secrets/", {"a": "purge", "confirm": "em"})
        st = leaks.progress(self.repo)
        self.assertEqual(st["state"], "done", st)
        every = self.everything_on_github()
        for v in VALUES:
            self.assertNotIn(v.encode(), every)
        self.assertEqual((G.git(self.repo, "rev-parse", "main^{tree}"), G.git(self.repo, "rev-list", "--count", "main")), (tree, count))
        self.assertIsNone(G.resolve(self.repo, old), "gone from the box too")
        new = G.resolve(self.repo, "main")
        self.assertEqual(self.gh.run("git", "--git-dir", str(self.gh.bare), "rev-parse", "main").strip(), new)
        self.assertEqual(WebApp.objects.get(name="em").deploys.filter(status="live").first().sha, new, "its versions follow")
        self.repo.refresh_from_db()
        self.assertEqual((self.repo.leaks["history"], self.repo.link_state["main"]), ([], "same"))
        b = secretpurge.backups(self.repo)
        self.assertEqual(len(b), 1)
        self.assertEqual((secretpurge.folder() / b[0]["name"]).stat().st_mode & 0o077, 0)
        self.assertEqual(link_sync(self.repo)["note"], "")

    def test_one_left_by_hand_does_not_keep_the_others(self):
        js = "AIza" + "B" * 35
        self.fixed(files={**PROJECT, "static/app.js": f"const mapsKey = '{js}';\n"})
        self.assertIn("1 is left for you", leaks.progress(self.repo)["text"])
        self.assertTrue(secretpurge.purge(self.repo), leaks.progress(self.repo))
        every = self.everything_on_github()
        self.assertIn(js.encode(), every)
        self.assertNotIn(TOKEN.encode(), every)

    def test_refused_by_github_changes_nothing(self):
        self.fixed()
        hook = self.gh.bare / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'GH006: Protected branch update failed' >&2\nexit 1\n")
        hook.chmod(0o755)
        before = G.refs(self.repo)
        self.assertFalse(secretpurge.purge(self.repo))
        self.assertIn("Allow force pushes", leaks.progress(self.repo)["text"])
        self.assertEqual(G.refs(self.repo), before)

    def test_not_while_the_code_still_has_them(self):
        self.em()
        self.assertFalse(secretpurge.purge(self.repo))
        self.assertIn("still has them", leaks.progress(self.repo)["text"])

    def test_somebody_pushed_in_between(self):
        self.fixed()
        real = G.remote_heads
        with mock.patch.object(G, "remote_heads", side_effect=lambda *a: {**real(*a), "heads": {"main": "f" * 40}}):
            self.assertFalse(secretpurge.purge(self.repo))
        self.assertIn("a moment ago", leaks.progress(self.repo)["text"])

    def test_only_an_administrator(self):
        from apps.core.models import UserProfile
        self.fixed()
        UserProfile.objects.update(role="viewer")
        self.assertEqual(self.client.post("/forge/r/em/secrets/", {"a": "purge", "confirm": "em"}).status_code, 403)
        self.assertEqual(self.client.post("/forge/r/em/secrets/", {"a": "download"}).status_code, 403)


