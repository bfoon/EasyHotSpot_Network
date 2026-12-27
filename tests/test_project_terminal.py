"""A project's terminal: what can be run in it, who may, what the root side accepts, pages being developed, and the relay
that keeps the box's cookies away from them."""
import base64
import importlib.machinery
import importlib.util
import json
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase

from agent import workspace as W
from agent.core import Agent, RecordingRunner
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.docker.models import DockerSettings, WebApp
from apps.forge.models import AccessToken, Workspace
from apps.forge.services import git as G
from apps.forge.services import projscan, terminal

from .test_forge import U, Mixin

BASE = Path(__file__).resolve().parent.parent


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BASE / "packaging" / name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    with mock.patch("sys.dont_write_bytecode", True):
        loader.exec_module(mod)
    return mod


class RelayTests(SimpleTestCase):
    def test_a_page_never_sees_the_box_s_cookies_nor_changes_them(self):
        r = load("ehs-wsrelay")
        got = dict(r.ask([("Host", "10.0.0.1:8200"), ("Cookie", "ehs_session=secret; p8000_sessionid=mine; p3000_x=other"),
                          ("Origin", "https://10.0.0.1:8200"), ("Referer", "https://10.0.0.1:8200/a?b=1"), ("X-EHS-Port", "8000")], 8000))
        self.assertEqual(got["Cookie"], "sessionid=mine")
        self.assertEqual((got["Host"], got["Origin"], got["Referer"]), ("localhost:8000", "http://localhost:8000", "http://localhost:8000/a?b=1"))
        self.assertNotIn("X-EHS-Port", got)
        self.assertNotIn("Cookie", dict(r.ask([("Cookie", "ehs_session=secret")], 8000)))
        back = r.answer([("Set-Cookie", "ehs_session=evil; Path=/; Domain=box.lan; HttpOnly"), ("Location", "http://127.0.0.1:8000/login/"),
                         ("Strict-Transport-Security", "max-age=99"), ("Clear-Site-Data", '"cookies"'), ("X-A", "1")], 8000)
        self.assertEqual(back, [("Set-Cookie", "p8000_ehs_session=evil; Path=/; HttpOnly"), ("Location", "/login/"), ("X-A", "1")])
        self.assertEqual(dict(r.answer([("Location", "https://example.com/")], 8000))["Location"], "https://example.com/")

    def test_live_updates_stay_live(self):
        r = load("ehs-wsrelay")
        self.assertEqual(dict(r.ask([("Upgrade", "websocket"), ("Connection", "Upgrade")], 5173))["Connection"], "Upgrade")
        self.assertEqual(dict(r.ask([("Connection", "keep-alive")], 5173))["Connection"], "close")


class RootSideTests(SimpleTestCase):
    def setUp(self):
        self.a = Agent(runner=RecordingRunner(), state_file="/dev/null")

    def plan(self, **kw):
        return {"id": "abcdef012345", "repo": "shop", "branch": "main", "tool": {"key": "python", "image": "python:3.12", "cache": "python"},
                "services": [], "token": base64.b64encode(b"terminal:x").decode(), **kw}

    def ticket(self, kind="project", user="dev", **kw):
        return self.a.handle({"cmd": "ws_ticket", "args": {"kind": kind, "user": user, "plan": self.plan(**kw)}})

    def test_only_what_it_knows(self):
        self.assertTrue(self.ticket()["ok"])
        for bad in ({"id": "../../etc"}, {"repo": "a/../b"}, {"repo": "a b"}, {"branch": "--upload-pack=x"}, {"branch": "a..b"}, {"branch": "$(id)"},
                    {"services": ["docker"]}, {"token": "a\nb: c"}, {"tool": {"key": "x", "image": "--privileged"}},
                    {"tool": {"key": "x;id", "image": "python:3"}}, {"tool": {"key": "x", "image": "python:3", "cache": "../x"}}):
            self.assertFalse(self.ticket(**bad)["ok"], bad)
        self.assertFalse(self.ticket(user="a b")["ok"])
        self.assertFalse(self.ticket(kind="root")["ok"])
        for app, part, ok in (("shop", "web", True), ("shop", "web;id", False), ("--rm", "web", False)):
            self.assertEqual(self.ticket(kind="live", app=app, part=part)["ok"], ok)
        for cmd in ("ws_stop", "ws_state"):
            self.assertFalse(self.a.handle({"cmd": cmd, "args": {"id": "x; rm -rf /"}})["ok"])

    def test_the_container_gets_nothing_of_the_box(self):
        h = load("ehs-projshell")
        seen = []
        with mock.patch.object(h, "out", side_effect=lambda *a, **k: (seen.append(a), (0, "", ""))[1]), \
                mock.patch.object(h, "running", return_value=None), mock.patch.object(h, "image"):
            h.tool_box({"id": "abcdef012345", "memory_mb": 2048, "cpus": 2.0}, {"key": "python", "image": "python:3.12", "cache": "python"},
                       "ehs-ws-abcdef012345", ["--network", "bridge"])
        run = next(a for a in seen if a[:2] == ("docker", "run"))
        self.assertEqual([run[i + 1] for i, x in enumerate(run) if x == "-v"], ["ehs-ws-abcdef012345:/work", "ehs-cache-python:/cache"])
        self.assertIn("no-new-privileges:true", run)
        self.assertEqual(run[run.index("--cap-drop") + 1], "ALL")
        self.assertNotIn("SYS_ADMIN", run)
        self.assertNotIn("--privileged", run)
        self.assertIn("--memory", run)

    def test_its_tickets_open_no_root_shell(self):
        from agent import shell
        self.assertNotEqual(W.TICKETS, shell.TICKETS)
        self.assertIn("ehs ALL=(root) NOPASSWD: /usr/local/sbin/ehs-projshell\n", shell.SUDO_RULE)

    def test_nginx_asks_first_and_leaves_taken_ports(self):
        text = W.doors_text([8200, 8202])
        self.assertIn("auth_request /_ehs_preview;", text)
        self.assertNotIn("8201", text)


class ReadyTests(SimpleTestCase):
    """packaging/ehs-wsready, with a stand-in for python's pip and Django."""

    def setUp(self):
        import tempfile
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.t, True)
        (self.t / "bin").mkdir()
        (self.t / "p").mkdir()
        # "python -m venv X" makes X/bin/python: this same script, which writes down what it was asked
        fake = f"""#!/bin/sh
echo "$@" >> {self.t}/log
case "$1$2" in
  -V*) echo Python 3.12.1;;
  -mvenv) mkdir -p "$3/bin"; cp {self.t}/bin/python "$3/bin/python"; echo : > "$3/bin/activate";;
  -mpip) [ ! -e {self.t}/broken ];;
esac
"""
        (self.t / "bin/python").write_text(fake)
        (self.t / "bin/python").chmod(0o755)

    def ready(self, *a, tool="python"):
        import os
        import subprocess
        (self.t / "log").write_text("")
        p = subprocess.run(["sh", str(BASE / "packaging/ehs-wsready"), *a], cwd=self.t / "p", capture_output=True, text=True,
                           env={"PATH": f"{self.t}/bin:{os.environ['PATH']}", "HOME": str(self.t), "EHS_TOOL": tool})
        return p.returncode, p.stdout + p.stderr, (self.t / "log").read_text()

    def test_a_django_project_is_prepared_once(self):
        p = self.t / "p"
        (p / "manage.py").write_text("")
        (p / "requirements.txt").write_text("Django\n")
        (p / ".env.example").write_text("DJANGO_SECRET_KEY=change-me\nDJANGO_DEBUG=0\nPOSTGRES_HOST=db\nPOSTGRES_DB=x\nSITE=a\n")
        (p / ".git").mkdir()
        rc, out, log = self.ready("auto")
        self.assertEqual(rc, 0, out)
        self.assertIn("-m pip install -q -r requirements.txt", log)
        self.assertIn("manage.py migrate --noinput", log)
        env = (p / ".env").read_text()
        self.assertNotIn("change-me", env)
        self.assertIn("DJANGO_DEBUG=1", env)
        self.assertIn("# (only between Docker containers) POSTGRES_DB=x", env)
        self.assertIn(".venv/\n", (p / ".git/info/exclude").read_text())
        rc, out, log = self.ready("auto")
        self.assertEqual((rc, out), (0, ""), "nothing to do, nothing to say")
        self.assertNotIn("install", log)
        (p / "requirements.txt").write_text("Django\nredis\n")
        (p / ".env").write_text("MINE=1\n")
        self.assertIn("pip install", self.ready()[2])
        self.assertEqual((p / ".env").read_text(), "MINE=1\n", "a person's own stays")
        (p / "shop/migrations").mkdir(parents=True)
        (p / "shop/migrations/0001.py").write_text("")
        log = self.ready()[2]
        self.assertIn("migrate", log)
        self.assertNotIn("install", log)
        self.assertIn("pip install", self.ready("again")[2])

    def test_what_failed_is_said_and_tried_again(self):
        (self.t / "p/requirements.txt").write_text("nope\n")
        (self.t / "broken").write_text("")
        rc, out, _ = self.ready("auto")
        self.assertEqual(rc, 1)
        self.assertIn("could not be installed", out)
        (self.t / "broken").unlink()
        rc, out, log = self.ready("auto")
        self.assertEqual(rc, 0)
        self.assertIn("pip install", log)

    def test_only_the_language_of_the_tab(self):
        (self.t / "p/requirements.txt").write_text("x\n")
        self.assertEqual(self.ready("auto", tool="go")[2], "")


class TerminalTests(Mixin, TestCase):
    def setUp(self):
        self.boot()
        Module.objects.update_or_create(key="docker", defaults={"enabled": True})
        invalidate()
        s = DockerSettings.get()
        s.installed = True
        s.save()
        self.r = self.repo()
        self.calls = []

        def call(cmd, timeout=0, **kw):
            self.calls.append((cmd, kw))
            return {"ws_ticket": {"ticket": "a" * 32}, "ws_doors": {"ports": [8200, 8201], "open": True},
                    "ws_state": {"on": True, "tools": [], "services": [], "ports": [8000]}}.get(cmd, {"ok": True})
        for target, new in (("apps.forge.services.terminal.call", call), ("apps.core.webterm.start", mock.Mock(return_value="20261227-000000-abcd"))):
            p = mock.patch(target, new)
            m = p.start()
            self.addCleanup(p.stop)
        self.start = m
        self.client.force_login(self.dev)
        self.url = "/forge/r/shop/terminal/"

    def commit(self, files):
        G.commit_files(self.r, "main", {k: v.encode() for k, v in files.items()}, "x", "dev", "", start="main")

    def test_the_commands_of_a_project(self):
        self.commit({"manage.py": "", "requirements.txt": "django\npsycopg2\nredis", "web/package.json": '{"scripts": {"dev": "vite", "x; rm": "1", "build": "vite build"}}',
                     "api/go.mod": "module x", "Makefile": "all: a\n\techo\nV := 1\n", "tools/my script.py": "", "node_modules/a.js": "", "x.sh": ""})
        s = projscan.scan(self.r)
        by = {g["title"]: g for g in s["groups"]}
        self.assertEqual(s["tool"], "python")
        self.assertIn("python manage.py runserver", [i["line"] for i in by["Django"]["items"]])
        self.assertIn("(cd web && npm run dev)", [i["line"] for i in by["Node.js · web"]["items"]])
        self.assertFalse([i for g in s["groups"] for i in g["items"] if "rm" in i["line"].split()], "an odd script name is left out")
        self.assertEqual(by["Go · api"]["tool"], "go")
        self.assertEqual([i["label"] for i in by["Makefile"]["items"]], ["all"])
        self.assertEqual({x["path"]: x["line"] for x in s["scripts"]}, {"tools/my script.py": "python 'tools/my script.py'", "x.sh": "bash x.sh"})
        self.assertEqual(s["wants"], ["postgres", "redis"])

    def test_every_language_is_an_image_the_root_side_takes(self):
        for t in terminal.tools():
            W._tool(t)
        have = {t["key"] for t in terminal.tools()}
        self.assertLessEqual({tool for _l, tool in projscan.RUNNERS.values() if tool}, have)
        self.assertLessEqual({"python", "node", "php", "java", "go", "dotnet", "flutter", "ruby", "rust", "c", "linux"}, have)

    def test_a_tab_opens_with_a_key_for_git_that_ends_with_the_workspace(self):
        self.commit({"main.go": "package main"})
        self.assertEqual(self.client.get(self.url).status_code, 200)
        r = self.client.post(self.url + "start/", {"cols": 120, "rows": 40})
        self.assertEqual(r.json()["tool"], "go", r.content)
        plan = self.calls[-1][1]["plan"]
        user, _, tok = base64.b64decode(plan["token"]).decode().partition(":")
        t = AccessToken.find(tok)
        self.assertTrue(t.write)
        self.assertEqual(t.repo, self.r)
        cmd = self.start.call_args.kwargs["cmd"]
        self.assertEqual(cmd[-2:], [terminal.HELPER, "a" * 32])
        self.assertNotIn(tok, json.dumps(cmd))
        self.assertEqual(self.client.post(self.url + "state/", {"action": "stop"}).status_code, 200)
        self.assertIsNone(AccessToken.find(tok))
        self.assertEqual(self.client.post(self.url + "state/", {"action": "remove"}).status_code, 200)
        self.assertFalse(Workspace.objects.exists())

    def test_who_may(self):
        see = U.objects.create_user("see", password="pw")
        UserProfile.objects.update_or_create(user=see, defaults={"role": "viewer"})
        WebApp.objects.create(name="shop", title="Shop", repo=self.r, host_port=20001, status="running", spec={"services": {"web": {}}})
        r = self.client.post(self.url + "start/", {"app": "shop", "part": "web"})
        self.assertEqual(r.status_code, 400, "a running app's real data: administrators only")
        self.client.force_login(self.boss)
        self.assertIn("sid", self.client.post(self.url + "start/", {"app": "shop", "part": "web"}).json())
        self.assertEqual(self.client.post(self.url + "start/", {"app": "shop", "part": "db"}).status_code, 400)
        self.client.force_login(see)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self.assertNotEqual(self.client.post(self.url + "start/").status_code, 200)

    def test_a_page_in_development_is_for_its_own_person(self):
        self.client.post(self.url + "start/", {"tool": "python"})
        r = self.client.post(self.url + "state/", {"action": "door", "port": 8000}).json()
        self.assertEqual(r, {"door": 8200, "apply": False})
        self.assertEqual(self.client.get(self.url + "state/").json()["ports"], [{"port": 8000, "door": 8200}])
        ok = self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR="8200")
        self.assertEqual((ok.status_code, ok["X-EHS-Port"], ok["X-EHS-WS"]), (204, "8000", Workspace.objects.get().key))
        self.assertEqual(self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR="8201").status_code, 403)
        self.assertEqual(self.client.post(self.url + "state/", {"action": "door", "port": 7979}).status_code, 400)
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get("/forge/preview-auth/", HTTP_X_EHS_DOOR="8200").status_code, 403)

    def test_without_docker_it_says_what_is_missing(self):
        DockerSettings.objects.update(installed=False)
        self.assertContains(self.client.get(self.url), "Terminals need Docker")
        self.assertEqual(self.client.post(self.url + "start/").status_code, 400)

    def test_an_unused_workspace_rests_and_a_deleted_project_leaves_nothing(self):
        from django.utils import timezone
        self.client.post(self.url + "start/", {"tool": "python"})
        terminal.rest()
        self.assertNotIn("ws_stop", [c for c, _ in self.calls], "just used")
        Workspace.objects.update(last_used=timezone.now() - timezone.timedelta(hours=1))
        terminal.rest()
        self.assertEqual(self.calls[-1], ("ws_stop", {"id": Workspace.objects.get().key, "remove": False}))
        self.assertFalse(Workspace.objects.get().running)
        terminal.leaving(self.r)
        self.assertTrue(self.calls[-1][1]["remove"])
        self.assertFalse(Workspace.objects.exists())
