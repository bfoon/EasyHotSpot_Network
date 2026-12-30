"""The fast lane: which pushes go live in seconds, how they get in, and what happens when they are no good."""
import json
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from agent import docker as D
from apps.docker.models import AppDeploy, WebApp
from apps.docker.services import fast, pipeline
from apps.docker.services.engine import DockerError
from apps.forge.models import ForgeSettings
from apps.forge.services import git as G
from tests.test_ide_live import Live as _Live

DF = """FROM python:3.12-slim
WORKDIR /app
RUN apt-get update \\
    && apt-get install -y curl
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
RUN chmod +x /app/entrypoint.sh && DJANGO_SECRET_KEY=build python manage.py collectstatic --noinput
RUN useradd -m me && chown -R me:me /app
USER me
CMD ["daphne", "config.asgi:application"]
"""


class Reading(SimpleTestCase):
    def test_where_files_go(self):
        steps = fast.read_dockerfile(DF)
        self.assertEqual([s[0] for s in steps], ["run", "copy", "run", "copy", "run", "run"])
        self.assertEqual(fast._lands("a/b.html", *steps[3][1:3]), "/app/a/b.html")
        self.assertEqual(fast._lands("requirements.txt", *steps[1][1:3]), "/app/requirements.txt")
        self.assertIsNone(fast._lands("a/b.html", *steps[1][1:3]))
        self.assertEqual(fast._lands("src/x.js", ["./src"], "/w/s/"), "/w/s/x.js")
        self.assertEqual(fast._lands("a.conf", ["a.conf"], "/etc/b.conf"), "/etc/b.conf")
        s = fast.read_dockerfile("ARG V=1\nFROM a AS one\nENV D=/srv\nWORKDIR $D\nCOPY . .\nFROM one\nCOPY --from=one /srv/x /y\nCOPY --from=nginx:1 /a /b\n")
        self.assertEqual((s[0][2], len(s), s[1][3][0][0]), ("/srv/./", 2, "copy"))
        for bad in ("FROM a\nRUN <<E\nx\nE\n", "FROM a\nCOPY . $NOBODY/\n", "nothing"):
            with self.assertRaises(fast.Whole):
                fast.read_dockerfile(bad)

    def test_steps_that_do_not_care(self):
        for r in ("chmod +x a && chown -R x /app", "SECRET=1 python manage.py collectstatic --noinput", "pip install gunicorn", "set -e; mkdir -p /x", '["chmod", "+x", "a"]'):
            self.assertTrue(fast._calm(r, ["a.html"]), r)
        for r in ("npm run build", "pip install .", "pip install -r requirements.txt", "pip install -e .", "python manage.py compilemessages", "sed -i s/a/b/ a.html", "sed -i s/a/b/ *.html", "chmod +x a && make", "curl x | sh"):
            self.assertFalse(fast._calm(r, ["a.html"]), r)

    def test_ignored(self):
        out = fast.ignored("docs\n*.md\n!README.md\n**/tests\n# x\n")
        self.assertEqual([out(p) for p in ("docs/a", "a.md", "README.md", "x/y/tests/z.py", "app.py")], [True, True, False, True, False])


class Lane(_Live):
    def setUp(self):
        super().setUp()
        cache.clear()
        s = ForgeSettings.get()
        s.runner_enabled = True
        s.save()
        self.push({"Dockerfile": DF.encode(), "manage.py": b"#", "requirements.txt": b"django\n", "templates/a.html": b"one", "static/a.css": b"a{}", "shop/views.py": b"x = 1\n", "config/settings.py": b"A = 1\n"})
        self.live()

    def push(self, files):
        G.commit_files(self.r, "main", files, "change", "Binta")
        self.sha = G.resolve(self.r, "main")
        return self.sha

    def live(self):
        AppDeploy.objects.filter(app=self.app).update(status="old")
        self.app.image_tag, self.app.spec, self.app.auto_deploy = "ehs-app-shop:1", {"services": {"web": {"image": "x"}, "worker": {"same": True}}}, True
        self.app.save()
        self.d = AppDeploy.objects.create(app=self.app, image="ehs-app-shop:1", sha=self.sha, status="live")

    def plan(self, files):
        return fast.plan(self.app, self.push(files))

    def test_what_goes_which_way(self):
        p = self.plan({"templates/a.html": b"two", "templates/b.html": b"new", "shop/views.py": None})
        self.assertEqual(p["how"], "hot")
        self.assertEqual([x[1] for x in p["put"]], ["/app/templates/a.html", "/app/templates/b.html"])
        self.assertEqual((p["drop"], [x[1] for x in p["was_put"]], p["was_drop"]), (["/app/shop/views.py"], ["/app/shop/views.py", "/app/templates/a.html"], ["/app/templates/b.html"]))
        self.assertEqual(p["after"], [])
        self.live()
        self.assertIn("collectstatic", self.plan({"static/a.css": b"b{}"})["after"][0])
        for f in ("config/settings.py", "shop/migrations/0002_x.py", "entrypoint.sh"):
            self.live()
            self.assertEqual(self.plan({f: b"# new"})["how"], "layer", f)
        for f in ("requirements.txt", "Dockerfile", "package.json", ".dockerignore", "docker-compose.yml"):
            self.live()
            with self.assertRaises(fast.Whole, msg=f):
                self.plan({f: b"# new"})

    def test_when_only_the_whole_build_is_right(self):
        with self.assertRaises(fast.Whole):
            self.plan({f"templates/{i}.html": b"x" for i in range(fast.MOST + 1)})
        self.live()
        for spec in ({"fast": "off"}, {"thin": fast.LAYERS}, {"made": "another"}):
            self.app.spec = spec
            with self.assertRaises(fast.Whole, msg=spec):
                fast.plan(self.app, self.sha)

    def run_it(self, answers, files=None, ok=True):
        self.push(files or {"templates/a.html": b"two"})
        p = pipeline.deploy_pipeline(self.app, self.sha, trigger="push", start=False)
        asked = []

        def call(cmd, timeout=60, **a):
            asked.append((cmd, a))
            r = answers.get(cmd, {"ok": True})
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(fast, "call", call), mock.patch("apps.docker.services.webapps.call", call), mock.patch("apps.docker.services.webapps.check_health", lambda *a, **k: ok), \
                mock.patch("apps.docker.services.webapps._lives_here"), mock.patch("apps.docker.services.webapps.sync_proxy"), mock.patch("apps.monitoring.services.notify"):
            done = fast.run(p)
        p.refresh_from_db()
        self.app.refresh_from_db()
        return done, p, asked

    def test_live_in_seconds(self):
        done, p, asked = self.run_it({})
        self.assertTrue(done)
        self.assertEqual((p.status, p.jobs.get().status), ("success", "success"))
        self.assertEqual([c for c, _a in asked if c != "docker_image_rm"], ["docker_app_patch", "docker_app_layer", "docker_container"])
        a = dict(asked)["docker_app_patch"]
        self.assertEqual((a["part"], a["others"], a["put"]), ("web", ["worker"], [["n/0", "/app/templates/a.html", ""]]))
        self.assertEqual(self.app.deploys.filter(status="live").get().sha, self.sha)
        self.assertEqual((self.app.spec["thin"], fast.way(self.app)["k"]), (1, "live"))

    def test_a_broken_file_never_goes_live(self):
        done, p, _asked = self.run_it({"docker_app_patch": {"refused": "templates/a.html, line 3: Unclosed tag"}})
        self.assertTrue(done)
        self.assertEqual(p.status, "failed")
        self.assertEqual((self.app.status, self.app.image_tag), ("running", "ehs-app-shop:1"))
        self.assertEqual(self.app.deploys.filter(status="live").get().pk, self.d.pk)
        self.assertEqual((fast.way(self.app)["k"], fast.way(self.app)["why"]), ("no", "templates/a.html, line 3: Unclosed tag"))

    def test_otherwise_the_usual_way(self):
        for answers, ok in (({"docker_app_patch": {"need": "its server can't"}}, True), ({"docker_app_patch": DockerError("away")}, True), ({"docker_app_layer": DockerError("no room")}, True), ({}, False)):
            self.live()
            done, p, asked = self.run_it(answers, {"templates/a.html": repr((answers, ok)).encode()}, ok)
            self.assertFalse(done)
            self.assertEqual((p.status, p.jobs.get().status, self.app.image_tag), ("pending", "pending", "ehs-app-shop:1"))
            self.assertEqual(self.app.deploys.filter(status="live").get().pk, self.d.pk)
        self.assertIn("docker_app_patch_back", [c for c, _a in asked])
        done, p, asked = self.run_it({}, {"config/settings.py": b"B = 1"})
        self.assertEqual((done, asked), (False, []))

    def test_a_push_takes_the_fast_lane_first(self):
        from apps.docker import tasks
        for trigger, first in (("push", "go"), ("editor", "go"), ("manual", "run")):
            with mock.patch.object(tasks.go_live, "delay") as go, mock.patch("apps.forge.tasks.run_pipeline.delay") as run, self.captureOnCommitCallbacks(execute=True):
                pipeline.deploy_pipeline(self.app, self.sha, trigger=trigger)
            self.assertEqual((go.called, run.called), (first == "go", first == "run"), trigger)

    def test_the_page_asks_often(self):
        fast.stage(self.app, "got")
        r = self.client.get("/ide/shop/api/tick/").json()["apps"][0]
        self.assertEqual((r["name"], r["version"], r["way"]["k"]), ("shop", str(self.d.pk), "got"))
        self.assertEqual(fast.kinds(self.app), "page")
        self.push({"static/a.css": b"c{}"})
        AppDeploy.objects.filter(pk=self.d.pk).update(status="old")
        AppDeploy.objects.create(app=self.app, image="ehs-app-shop:2", sha=self.sha, status="live")
        self.assertEqual(fast.kinds(self.app), "css")


class Runner:
    """A container that answers like one with this process list."""
    def __init__(self, top, ok="", tried='@@q{"ok": 1}'):
        self.top, self.ok, self.tried, self.files, self.cmds = top, ok, tried, {}, []

    def run(self, cmd, input_text=None, timeout=60, check=False):
        self.cmds.append(cmd)
        t = " ".join(cmd)
        if cmd[:2] == ["docker", "top"]:
            return 0, "PID PPID COMMAND\n" + self.top, ""
        if "ls pages-ok" in t:
            return 0, self.ok, ""
        if input_text:
            return 0, "noise\n" + self.tried + "\n", ""
        return 0, "", ""

    def write(self, p, c, mode=0o644):
        self.files[p] = c

    def read(self, p):
        return self.files.get(p)

    def remove(self, p):
        self.files.pop(p, None)


class InTheContainer(SimpleTestCase):
    W = "/var/lib/x/forge/work/p1-j1-q"

    def patch(self, r, path="/app/a.html"):
        class A:
            runner = r
        return D.cmd_docker_app_patch(A, "shop", "web", [], self.W, [["n/0", path, ""]], [], [["o/0", path, ""]], [])

    def test_each_server(self):
        dj = "10 1 python3 daphne config.asgi:application\n"
        r = Runner(dj, "pages-ok code-ok")
        self.assertEqual(self.patch(r), {"ok": True, "how": "pages"})
        self.assertIn("put n/0 /app/a.html", r.files[self.W + "/q/do.sh"])
        self.assertIn("put o/0 /app/a.html", r.files[self.W + "/q/back.sh"])
        self.assertIn("need", self.patch(Runner(dj, "pages-ok"), "/app/a.py"))
        self.assertIn("need", self.patch(Runner(dj, "")))
        self.assertEqual(self.patch(Runner("10 1 nginx: master process nginx\n"))["how"], "none")
        self.assertIn("need", self.patch(Runner("10 1 gunicorn --preload a:b\n11 10 gunicorn --preload a:b\n")))
        self.assertIn("need", self.patch(Runner("10 1 /srv/own-program\n")))

    def test_no_good_goes_back(self):
        r = Runner("10 1 python3 daphne x\n", "pages-ok", '@@q' + json.dumps({"bad": "a.html, line 1: no"}))
        self.assertEqual(self.patch(r), {"refused": "a.html, line 1: no"})
        self.assertTrue(any("back.sh" in " ".join(c) for c in r.cmds))
        self.assertFalse(any("/pages" in " ".join(c) for c in r.cmds if "echo" in " ".join(c)))

    def test_only_what_it_may(self):
        for put, drop, work in (([["n/0", "/ehs/x", ""]], [], self.W), ([["n/0", "/app/../etc/x", ""]], [], self.W), ([["../x", "/a", ""]], [], self.W), ([], ["/proc/1"], self.W), ([], ["/a\nb"], self.W), ([], ["/a"], "/etc")):
            with self.assertRaises(ValueError):
                D._quick("shop", work, put, drop)
        self.assertIn("rm -f '/a b;$(x)'", D._quick("shop", self.W, [], ["/a b;$(x)"]))

    def test_after_it_a_start_is_a_new_one(self):
        r = Runner("")
        r.files[f"{D.APPS}/shop/patched"] = "hup\n"

        class A:
            runner = r
            dry_run = True
        with mock.patch.object(D, "compose", lambda *a: {"services": {}}), mock.patch.object(D, "_literal", lambda d, o: d), mock.patch.object(D, "_dry", lambda s: True), mock.patch.object(D, "cmd_docker_app_state", lambda *a: {}):
            D.cmd_docker_app_up(A, "shop", {"services": {}})
            self.assertIn("--force-recreate", r.cmds[-1])
            D.cmd_docker_app_up(A, "shop", {"services": {}})
            self.assertNotIn("--force-recreate", r.cmds[-1])


for _n in [n for n in dir(_Live) if n.startswith("test_")]:        # those run in their own file
    setattr(Lane, _n, None)
del _Live
