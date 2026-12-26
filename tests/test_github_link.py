"""GitHub, both ways: pasted addresses, a repository linked safely (its changes in, work done here out — never forced,
nothing deleted there, a branch deleted there not sent back), the Forge pages and API, web apps made from a GitHub
project in one go (the box sees what it is and keeps a Dockerfile of its own), their GitHub card, and where an app's
address opens from (the "doesn't open" diagnosis)."""
import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from agent.client import dry_agent
from agent.core import RecordingRunner
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.devices.models import decrypt, encrypt
from apps.docker.models import DockerSettings, WebApp
from apps.docker.services import pipeline, webapps
from apps.docker.services.engine import DockerError
from apps.forge.models import Pipeline, Repo
from apps.forge.services import git as G
from apps.forge.tasks import link_sync

U = get_user_model()
API = "/api/v1/forge/"
ENV = {"GIT_AUTHOR_NAME": "Ann", "GIT_AUTHOR_EMAIL": "ann@x.gm", "GIT_COMMITTER_NAME": "Ann",
       "GIT_COMMITTER_EMAIL": "ann@x.gm", "GIT_CONFIG_NOSYSTEM": "1", "HOME": tempfile.gettempdir()}


class AddressTests(SimpleTestCase):
    def test_what_people_paste(self):
        for text, want in (("https://github.com/bfoon/taptap", ("https://github.com/bfoon/taptap.git", "")),
                           ("github.com/bfoon/taptap.git", ("https://github.com/bfoon/taptap.git", "")),
                           ("bfoon/taptap", ("https://github.com/bfoon/taptap.git", "")),
                           ("  https://www.github.com/bfoon/taptap/  ", ("https://github.com/bfoon/taptap.git", "")),
                           ("git@github.com:bfoon/EasyHotSpot_Network.git", ("https://github.com/bfoon/EasyHotSpot_Network.git", "")),
                           ("https://github.com/vercel/next.js/tree/canary/examples", ("https://github.com/vercel/next.js.git", "canary/examples")),
                           ("https://gitlab.com/team/app.git", ("https://gitlab.com/team/app.git", ""))):
            self.assertEqual(G.remote_url(text), want, text)
        for bad in ("", "hello", "ftp://x/y", "https://", "../../etc", "a/b c"):
            with self.assertRaises(G.GitError, msg=bad):
                G.remote_url(bad)

    def test_the_branch_it_means(self):
        heads = {"main": 1, "feature/x": 2, "canary": 3}
        self.assertEqual(G.pick_branch("canary/examples", heads), "canary")
        self.assertEqual(G.pick_branch("feature/x/src/app", heads), "feature/x")
        self.assertEqual(G.pick_branch("", heads, "canary"), "canary")
        self.assertEqual(G.pick_branch("", {"master": 1}), "master")
        self.assertEqual(G.pick_branch("nope", {}), "")

    def test_the_token_goes_in_a_header_never_on_a_command_line_and_never_in_a_message(self):
        env = G._auth("https://github.com/a/b.git", "ghp_SECRET")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraHeader", "only ever sent to that host")
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], "Authorization: Basic " + base64.b64encode(b"x-access-token:ghp_SECRET").decode())
        self.assertEqual(G._auth("https://github.com/a/b.git", ""), {})
        said = G._plain("ghp_SECRET", "fatal: unable to access 'https://ghp_SECRET@github.com/': The requested URL returned error: 500")
        self.assertNotIn("ghp_SECRET", said)
        self.assertIn("token may not read", G._plain("t", "remote: Repository not found."))
        self.assertIn("private: add a token", G._plain("", "fatal: could not read Username for 'https://github.com': terminal prompts disabled"))
        self.assertIn("did not take the token", G._plain("ghp_x", "fatal: Authentication failed for 'https://github.com/a/b.git/'"))
        self.assertIn("tick “repo”", G._plain("ghp_x", "remote: Permission to a/b.git denied to ann.\nfatal: ... error: 403"))
        fine = G._plain("github_pat_x", "remote: Write access to repository not granted.\nfatal: unable to access: The requested URL returned error: 403")
        self.assertIn("may only read", fine)
        self.assertIn("Contents to Read and write", fine)
        tail = "\n" + "x" * 400 + "\nerror: failed to push some refs to 'https://github.com/a/b.git'\n!\trefs/heads/m:refs/heads/m\t[remote rejected] (declined)"
        for said, want in (("remote: error: GH013: Repository rule violations found for refs/heads/m.\nremote: - Push cannot contain secrets\n"
                            "remote:   path: shop/settings.py:12", "shop/settings.py:12"),
                           ("remote: error: GH013: Repository rule violations found.\nremote: - Changes must be made through a pull request.", "through a pull request"),
                           ("remote: error: GH006: Protected branch update failed for refs/heads/m.", "protects this branch"),
                           ("remote: error: GH007: Your push would publish a private email address.", "Settings › Emails"),
                           ("refusing to allow a Personal Access Token to create or update workflow `.github/workflows/x.yml` without `workflow` scope", "Workflows"),
                           ("! [rejected] m -> m (non-fast-forward)", "Pull now"), ("remote: something odd happened", "something odd happened · declined")):
            got = G._plain("ghp_SECRET", said + tail)
            self.assertIn(want, got)
            self.assertLess(len(got), 285, "the note holds 300 with the branch's name")
        self.assertIn("internet", G._plain("", "fatal: unable to access: Could not resolve host: github.com"))


class Upstream:
    """A stand-in for the GitHub project: a bare repository on disk and a working copy to change it."""

    def __init__(self, root, default="main"):
        self.bare = root / "gh" / "shop.git"
        self.work = root / "gh-work"
        self.run("git", "init", "--bare", "--quiet", f"--initial-branch={default}", str(self.bare))
        self.run("git", "clone", "--quiet", str(self.bare), str(self.work))
        self.default = default

    def run(self, *argv, cwd=None):
        return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], **ENV}).stdout

    def git(self, *a):
        return self.run("git", *a, cwd=self.work)

    def commit(self, files, msg="change", branch=None):
        branch = branch or self.default
        self.git("fetch", "--quiet", "origin")
        if not self.git("rev-parse", "--all").strip():
            self.git("checkout", "--quiet", "--orphan", branch)
        elif self.has(branch):
            self.git("checkout", "--quiet", "-B", branch, f"origin/{branch}")
        else:
            self.git("checkout", "--quiet", "-B", branch, f"origin/{self.default}")
        for k, v in files.items():
            p = self.work / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(v)
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", msg)
        self.git("push", "--quiet", "origin", branch)
        return self.head(branch)

    def head(self, branch=None):
        if not self.has(branch):
            return ""
        return self.run("git", "--git-dir", str(self.bare), "rev-parse", f"refs/heads/{branch or self.default}").strip()

    def has(self, branch=None):
        p = subprocess.run(["git", "--git-dir", str(self.bare), "show-ref", "--verify", "--quiet",
                            f"refs/heads/{branch or self.default}"], capture_output=True)
        return p.returncode == 0

    def delete(self, branch):
        self.git("push", "--quiet", "origin", "--delete", branch)


class Boot(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("docker", "forge"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.over = override_settings(DATA_DIR=self.tmp / "var")
        self.over.enable()
        self.addCleanup(self.over.disable)
        self.boss = U.objects.create_user("boss", password="pw-boss-123", email="boss@x.gm")
        UserProfile.objects.update_or_create(user=self.boss, defaults={"role": "superadmin"})
        self.client.force_login(self.boss)
        self.gh = Upstream(self.tmp)
        real = G.remote_url
        missing = str(self.tmp / "missing.git")

        def paste(t):                                  # what people paste for "GitHub" here is the stand-in on disk
            if "acme/missing" in t:
                return missing, ""
            return (str(self.gh.bare), real(t)[1]) if "acme/shop" in t else real(t)
        self.paste = mock.patch.object(G, "remote_url", side_effect=paste)
        self.paste.start()
        self.addCleanup(self.paste.stop)

    def linked_repo(self, name="shop", secret=""):
        r = Repo(name=name, mirror_url=str(self.gh.bare), mirror_mode="link",
                 mirror_secret_enc=encrypt(secret) if secret else "")
        G.init(r)
        r.save()
        return r


class LinkTests(Boot):
    def test_the_project_comes_in_and_follows_github(self):
        first = self.gh.commit({"index.html": "<h1>hi</h1>"}, "first")
        self.gh.commit({"x.txt": "dev"}, "dev work", branch="dev")
        subprocess.run(["git", "--git-dir", str(self.gh.bare), "tag", "v1", first], check=True, env={**os.environ, **ENV})
        r = self.linked_repo()
        out = link_sync(r)
        self.assertEqual(out["pulled"], {"main": "arrived", "dev": "arrived"})
        self.assertEqual(G.refs(r)["heads"]["main"], first)
        self.assertIn("v1", G.refs(r)["tags"])
        r.refresh_from_db()
        self.assertEqual(r.link_state, {"dev": "same", "main": "same"})
        self.assertEqual(r.mirror_note, "")
        self.assertIsNotNone(r.mirrored)
        second = self.gh.commit({"index.html": "<h1>hello</h1>"}, "second")
        self.assertEqual(link_sync(r)["pulled"]["main"], "pulled")
        self.assertEqual(G.refs(r)["heads"]["main"], second)

    def test_work_done_here_goes_out_only_when_asked_and_never_forced(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo(secret="ghp_x")
        link_sync(r)
        mine = G.commit_files(r, "main", {"b.txt": b"box"}, "on the box", "boss")
        r.refresh_from_db()
        self.assertEqual(link_sync(r)["pushed"], {}, "a pull never pushes")
        r.refresh_from_db()
        self.assertEqual(r.link_state["main"], "ahead")
        self.assertNotEqual(self.gh.head(), mine)
        out = link_sync(r, push=True)
        self.assertEqual(out["pushed"]["main"], "pushed")
        self.assertEqual(self.gh.head(), mine)
        r.refresh_from_db()
        self.assertEqual(r.link_state["main"], "same")
        with self.assertRaisesRegex(G.GitError, "token"):
            G.link_push(r, r.mirror_url, "")

    def test_changed_on_both_sides_waits_for_a_merge(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo(secret="ghp_x")
        link_sync(r)
        mine = G.commit_files(r, "main", {"b.txt": b"box"}, "on the box", "boss")
        theirs = self.gh.commit({"c.txt": "github"}, "on github")
        r.refresh_from_db()
        out = link_sync(r, push=True)
        self.assertEqual(out["pulled"]["main"], "diverged")
        self.assertEqual(out["pushed"]["main"], "changed on both sides: merge first")
        self.assertEqual(G.refs(r)["heads"]["main"], mine, "the box's work is kept")
        self.assertEqual(self.gh.head(), theirs, "GitHub's work is kept")
        r.refresh_from_db()
        self.assertIn("merge first: main", r.mirror_note)

    def test_branches_made_here_go_out_and_a_branch_deleted_there_is_never_sent_back(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo(secret="ghp_x")
        link_sync(r)
        G.git(r, "branch", "wip", "main")
        G.commit_files(r, "wip", {"w.txt": b"wip"}, "wip", "boss")
        r.refresh_from_db()
        self.assertEqual(link_sync(r, push=True)["pushed"]["wip"], "pushed")
        self.assertTrue(self.gh.has("wip"))
        # merged on GitHub, then deleted there: it goes here too
        self.gh.git("fetch", "--quiet")
        self.gh.git("checkout", "--quiet", "main")
        self.gh.git("merge", "--quiet", "--no-ff", "-m", "merge wip", "origin/wip")
        self.gh.git("push", "--quiet", "origin", "main")
        self.gh.delete("wip")
        r.refresh_from_db()
        out = link_sync(r, push=True)
        self.assertTrue(out["pulled"]["wip"].startswith("deleted"))
        self.assertNotIn("wip", G.refs(r)["heads"])
        self.assertFalse(self.gh.has("wip"))
        # with work of its own that GitHub never saw: kept here, still not sent back by itself
        G.git(r, "branch", "idea", "main")
        G.commit_files(r, "idea", {"i.txt": b"1"}, "idea", "boss")
        r.refresh_from_db()
        link_sync(r, push=True)
        G.commit_files(r, "idea", {"i.txt": b"2"}, "idea 2", "boss")
        self.gh.delete("idea")
        r.refresh_from_db()
        out = link_sync(r, push=True)
        self.assertEqual(out["pulled"]["idea"], "gone")
        self.assertIn("idea", G.refs(r)["heads"])
        self.assertFalse(self.gh.has("idea"), "a branch deleted on GitHub is not pushed back by itself")
        r.refresh_from_db()
        self.assertEqual(link_sync(r, push=True, branches=["idea"])["pushed"]["idea"], "pushed")
        self.assertTrue(self.gh.has("idea"))

    def test_the_default_branch_is_never_deleted(self):
        self.gh.commit({"a.txt": "1"}, "first")
        self.gh.commit({"b.txt": "1"}, "other", branch="other")
        r = self.linked_repo()
        link_sync(r)
        subprocess.run(["git", "--git-dir", str(self.gh.bare), "symbolic-ref", "HEAD", "refs/heads/other"], check=True)
        self.gh.git("push", "--quiet", "origin", "--delete", "main")
        r.refresh_from_db()
        self.assertEqual(link_sync(r)["pulled"]["main"], "gone")
        self.assertIn("main", G.refs(r)["heads"])

    def test_a_push_to_the_box_goes_on_to_github_by_itself(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo(secret="ghp_x")
        link_sync(r)
        Repo.objects.filter(pk=r.pk).update(link_push_auto=True)
        r.refresh_from_db()
        from apps.forge.services import ci
        before = G.refs(r)
        G.commit_files(r, "main", {"b.txt": b"box"}, "on the box", "boss")
        with mock.patch("apps.forge.tasks.link_now.delay") as go, self.captureOnCommitCallbacks(execute=True):
            ci.after_push(r, before, G.refs(r), "boss")
        go.assert_called_once_with(r.pk, True)
        with mock.patch("apps.forge.tasks.link_now.delay") as go, self.captureOnCommitCallbacks(execute=True):
            ci.after_push(r, before, G.refs(r), "github")
        go.assert_not_called()

    def test_every_15_minutes(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo()
        from django.utils import timezone

        from apps.forge import tasks
        at = timezone.now().replace(minute=30)
        with mock.patch("apps.forge.tasks.timezone.now", return_value=at), \
                mock.patch("apps.forge.tasks.link_sync") as sync:
            tasks.minute()
        sync.assert_called_once()
        self.assertEqual(sync.call_args.args[0].pk, r.pk)

    def test_a_github_that_does_not_answer(self):
        r = Repo(name="gone", mirror_url=str(self.tmp / "nowhere.git"), mirror_mode="link")
        G.init(r)
        r.save()
        out = link_sync(r)
        self.assertTrue(out["note"])
        r.refresh_from_db()
        self.assertTrue(r.mirror_note)


class TokenTests(Boot):
    def test_a_token_that_may_not_write_is_said_at_once_and_nothing_is_sent(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo(secret="ghp_x")
        link_sync(r)
        self.assertEqual(G.may_push(r, str(self.gh.bare), "ghp_x"), "")
        self.assertNotIn("easyhotspot", self.gh.run("git", "--git-dir", str(self.gh.bare), "branch", "-a"))
        real = G.git

        def refuse(repo, *a, **kw):
            if a[0] == "push":
                return subprocess.CompletedProcess(a, 1, "", "remote: Write access to repository not granted.\nfatal: The requested URL returned error: 403")
            return real(repo, *a, **kw)
        with mock.patch.object(G, "git", side_effect=refuse):
            self.assertIn("may only read", G.may_push(r, str(self.gh.bare), "github_pat_x"))


class ForgeApiTests(Boot):
    def test_peek_before_bringing_it_in(self):
        self.gh.commit({"a.txt": "1"}, "first")
        self.gh.commit({"b.txt": "1"}, "b", branch="beta")
        j = self.client.post(API + "peek/", {"url": "github.com/acme/shop"}, content_type="application/json").json()
        self.assertEqual((j["name"], j["branch"], j["branches"], j["empty"]), ("shop", "main", ["beta", "main"], False))
        Repo.objects.create(name="shop")
        self.assertEqual(self.client.post(API + "peek/", {"url": "acme/shop"}, content_type="application/json").json()["name"], "shop-2")
        r = self.client.post(API + "peek/", {"url": "not an address"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_bring_it_in_linked_with_its_own_default_branch(self):
        self.gh.commit({"a.txt": "1"}, "first")
        self.gh.commit({"b.txt": "1"}, "b", branch="trunk")
        subprocess.run(["git", "--git-dir", str(self.gh.bare), "symbolic-ref", "HEAD", "refs/heads/trunk"], check=True)
        r = self.client.post(API + "repos/", {"name": "shop", "import_url": "github.com/acme/shop", "link": True,
                                              "import_secret": "ghp_x", "link_push_auto": True, "readme": False},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        repo = Repo.objects.get(name="shop")
        self.assertEqual((repo.mirror_mode, repo.default_branch, repo.link_push_auto), ("link", "trunk", True))
        self.assertEqual(decrypt(repo.mirror_secret_enc), "ghp_x")
        self.assertEqual(set(G.refs(repo)["heads"]), {"main", "trunk"})
        j = self.client.get(API + "repos/shop/").json()["repo"]
        self.assertEqual(j["link_state"], {"main": "same", "trunk": "same"})
        self.assertTrue(j["mirror_has_secret"])
        self.assertNotIn("ghp_x", str(j))

    def test_nothing_stays_behind_when_it_fails(self):
        r = self.client.post(API + "repos/", {"name": "nope", "import_url": "github.com/acme/missing", "link": True},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Repo.objects.filter(name="nope").exists())
        self.assertFalse(G.path(Repo(name="nope")).exists())

    def test_pull_and_push_from_the_repository_page(self):
        self.gh.commit({"a.txt": "1"}, "first")
        r = self.linked_repo()
        res = self.client.post(API + "repos/shop/", {"action": "pull_now"}, content_type="application/json").json()
        self.assertEqual(res["link_result"]["pulled"], {"main": "arrived"})
        G.commit_files(r, "main", {"b.txt": b"x"}, "box", "boss")
        bad = self.client.post(API + "repos/shop/", {"action": "push_now"}, content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("token", bad.json()["error"])
        res = self.client.post(API + "repos/shop/", {"action": "push_now", "mirror_secret": "ghp_x"}, content_type="application/json").json()
        self.assertEqual(res["link_result"]["pushed"], {"main": "pushed"})
        self.assertEqual(self.gh.head(), G.refs(r)["heads"]["main"])

    def test_link_an_existing_repository_from_its_settings(self):
        r = Repo(name="site")
        G.init(r)
        r.save()
        G.commit_files(r, "main", {"index.html": b"hi"}, "first", "boss")
        res = self.client.post(API + "repos/site/", {"mirror_mode": "link", "mirror_url": "github.com/acme/shop",
                                                     "mirror_secret": "ghp_x", "action": "push_now"},
                               content_type="application/json").json()
        self.assertEqual(res["link_result"]["pushed"], {"main": "pushed"}, "an empty GitHub project gets the box's code")
        r.refresh_from_db()
        self.assertEqual(r.mirror_mode, "link")
        self.assertTrue(self.gh.has("main"))

    def test_the_repository_pages_draw(self):
        self.gh.commit({"a.txt": "1"}, "first")
        self.linked_repo()
        for url in ("/forge/", "/forge/r/shop/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class DetectTests(Boot):
    def see(self, files):
        r = Repo.objects.filter(name="p").first()
        if r is None:
            r = Repo(name="p")
            G.init(r)
            r.save()
        for b in list(G.refs(r)["heads"]):
            G.git(r, "update-ref", "-d", f"refs/heads/{b}")
        sha = G.commit_files(r, "main", {k: v.encode() for k, v in files.items()}, "x", "boss")
        return pipeline.detect(r, sha)

    def test_what_a_project_is(self):
        s = self.see({"Dockerfile": "FROM node:22\nEXPOSE 3000\n", "package.json": "{}"})
        self.assertEqual((s["stack"], s["port"], s["dockerfile"], s["own"]), ("its own Dockerfile", 3000, "", "Dockerfile"))
        s = self.see({"package.json": '{"scripts": {"build": "vite build", "dev": "vite"}, "devDependencies": {"vite": "5"}}',
                      "package-lock.json": "{}", "index.html": "<div id=app>"})
        self.assertEqual((s["stack"], s["port"]), ("Node.js (Vite, built)", 80))
        self.assertIn("RUN npm ci", s["dockerfile"])
        self.assertIn("try_files $uri $uri/ /index.html", s["dockerfile"])
        s = self.see({"package.json": '{"scripts": {"start": "node server.js"}, "dependencies": {"express": "4"}}',
                      "server.js": "app.listen(process.env.PORT || 4000)"})
        self.assertEqual((s["stack"], s["port"]), ("Node.js", 4000))
        self.assertIn("npm install --omit=dev", s["dockerfile"])
        self.assertIn('CMD ["npm", "start"]', s["dockerfile"])
        s = self.see({"package.json": '{"scripts": {"build": "next build", "start": "next start"}, "dependencies": {"next": "14"}}'})
        self.assertEqual((s["stack"], s["port"]), ("Node.js (Next.js)", 3000))
        s = self.see({"requirements.txt": "flask\n", "app.py": "from flask import Flask\nserver = Flask(__name__)\n"})
        self.assertEqual(s["stack"], "Python (Flask)")
        self.assertIn('"app:server"', s["dockerfile"])
        s = self.see({"requirements.txt": "fastapi\nuvicorn\n", "main.py": "from fastapi import FastAPI\napp = FastAPI()\n"})
        self.assertEqual(s["stack"], "Python (FastAPI)")
        self.assertIn('"uvicorn", "main:app"', s["dockerfile"])
        s = self.see({"requirements.txt": "Django>=5\n", "manage.py": "", "shop/__init__.py": "", "shop/wsgi.py": "", "shop/settings.py": ""})
        self.assertEqual(s["stack"], "Python (Django)")
        self.assertIn("shop.wsgi:application", s["dockerfile"])
        self.assertEqual(s["note"], "", "its addresses, CSS and uploads: the Django kit sees to them")
        s = self.see({"composer.json": "{}", "artisan": "", "public/index.php": "<?php"})
        self.assertEqual(s["stack"], "PHP (Laravel)")
        self.assertIn("APACHE_DOCUMENT_ROOT=/var/www/html/public", s["dockerfile"])
        self.assertIn("composer install", s["dockerfile"])
        s = self.see({"go.mod": "module x", "main.go": "package main"})
        self.assertEqual((s["stack"], s["port"]), ("Go", 8080))
        s = self.see({"docs/index.html": "<h1>", "README.md": "x"})
        self.assertEqual(s["stack"], "A static site (docs/)")
        self.assertIn("COPY docs/ /usr/share/nginx/html", s["dockerfile"])
        with self.assertRaisesRegex(DockerError, "add a Dockerfile"):
            self.see({"README.md": "just words"})


class AppBoot(Boot):
    def setUp(self):
        super().setUp()
        DockerSettings.objects.update_or_create(defaults={"installed": True, "version": "27.4.1"})
        self.r = RecordingRunner()
        dry_agent().runner = self.r
        for p in (mock.patch("apps.docker.services.pipeline.time.sleep"),
                  mock.patch("apps.docker.services.webapps.check_health", return_value=True),
                  mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")),
                  mock.patch("django.db.transaction.on_commit", lambda f: f())):
            p.start()
            self.addCleanup(p.stop)


class GitHubAppTests(AppBoot):
    def test_a_web_app_from_github_in_one_go(self):
        self.gh.commit({"package.json": '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "5"}}',
                        "index.html": "<div id=app>"}, "first")
        app, seen = webapps.from_github("shop", "https://github.com/acme/shop", by="boss")
        self.assertEqual(seen["stack"], "Node.js (Vite, built)")
        app.refresh_from_db()
        self.assertEqual((app.port, app.stack, app.repo.name, app.repo.mirror_mode), (80, "Node.js (Vite, built)", "shop", "link"))
        self.assertIn("FROM nginx", app.box_dockerfile)
        p = Pipeline.objects.get(repo=app.repo)
        self.assertEqual(p.trigger, "github")
        self.assertEqual(p.jobs.get().status, "success", p.jobs.get().note)
        build = next(c for c in self.r.commands if isinstance(c, list) and c[0] == "systemd-run" and "docker build" in c[-1])
        self.assertIn(".ehs-Dockerfile", build[-1])
        self.assertEqual(WebApp.objects.get(pk=app.pk).status, "running")
        self.assertEqual(G.git(app.repo, "ls-tree", "--name-only", "main").split(), ["index.html", "package.json"],
                         "the project itself is not changed")

    def test_a_push_on_github_deploys(self):
        self.gh.commit({"index.html": "1"}, "first")
        app, _ = webapps.from_github("shop", "acme/shop", by="boss")
        self.gh.commit({"index.html": "2"}, "second")
        app.repo.refresh_from_db()
        link_sync(app.repo)
        last = Pipeline.objects.filter(repo=app.repo).order_by("-number").first()
        self.assertEqual((last.number, last.message, last.author), (2, "second", "linked"))   # "github" for github.com
        self.assertEqual(last.jobs.get().status, "success")

    def test_the_project_s_own_dockerfile_wins(self):
        self.gh.commit({"Dockerfile": "FROM nginx\nEXPOSE 8080\n", "index.html": "x"}, "first")
        app, seen = webapps.from_github("shop", "acme/shop", by="boss")
        app.refresh_from_db()
        self.assertEqual((app.port, app.box_dockerfile, seen["own"]), (8080, "", "Dockerfile"))
        build = next(c for c in self.r.commands if isinstance(c, list) and c[0] == "systemd-run" and "docker build" in c[-1])
        self.assertNotIn(".ehs-Dockerfile", build[-1])

    def test_when_it_can_not_be_done(self):
        with self.assertRaises(DockerError):
            webapps.from_github("shop", "acme/missing", by="boss")
        self.assertFalse(Repo.objects.exists())
        self.assertFalse(WebApp.objects.exists())
        self.gh.commit({"README.md": "words only"}, "first")
        app, seen = webapps.from_github("shop", "acme/shop", by="boss")
        self.assertEqual(seen["stack"], "")
        self.assertIn("add a Dockerfile", WebApp.objects.get(pk=app.pk).last_error)
        self.assertFalse(Pipeline.objects.exists(), "nothing to build yet")
        with self.assertRaisesRegex(DockerError, "already"):
            webapps.from_github("shop", "acme/shop", by="boss")

    def test_the_pages(self):
        self.gh.commit({"index.html": "1"}, "first")
        r = self.client.get("/docker/apps/?kind=github&gh_url=acme/shop")
        self.assertContains(r, 'value="github" checked')
        self.assertContains(r, "data-dk-gh-url")
        r = self.client.post("/docker/apps/", {"kind": "github", "name": "shop", "gh_url": "github.com/acme/shop", "gh_link": "on"})
        self.assertRedirects(r, "/docker/apps/shop/", fetch_redirect_response=False)
        page = self.client.get("/docker/apps/shop/")
        self.assertContains(page, 'id="github"')
        self.assertContains(page, "Pull now")
        self.assertContains(page, "To push: add a token")
        self.assertContains(page, "the box builds it with a Dockerfile of its own")
        r = self.client.post("/docker/apps/shop/", {"a": "gh_push"}, follow=True)
        self.assertContains(r, "needs a GitHub token")
        self.client.post("/docker/apps/shop/", {"a": "gh_settings", "gh_token": "ghp_x", "gh_push": "on"})
        repo = Repo.objects.get(name="shop")
        self.assertEqual((decrypt(repo.mirror_secret_enc), repo.link_push_auto), ("ghp_x", True))
        self.assertNotContains(self.client.get("/docker/apps/shop/"), "ghp_x")
        self.client.post("/docker/apps/shop/", {"a": "gh_unlink"})
        repo.refresh_from_db()
        self.assertEqual(repo.mirror_mode, "none")
        self.assertContains(self.client.get("/docker/apps/shop/"), 'value="gh_link"')
        bad = self.client.post("/docker/apps/", {"kind": "github", "name": "two", "gh_url": "nonsense"})
        self.assertIn("kind=github", bad["Location"])
        self.assertIn("gh_url=nonsense", bad["Location"])

    def test_link_a_box_app_to_an_empty_github_project(self):
        r = Repo(name="site")
        G.init(r)
        r.save()
        G.commit_files(r, "main", {"index.html": b"hi"}, "first", "boss")
        webapps.create("site", repo=r, branch="main", start=False)
        self.client.post("/docker/apps/site/", {"a": "gh_link", "gh_url": "github.com/acme/shop", "gh_token": "ghp_x", "gh_push": "on"})
        r.refresh_from_db()
        self.assertEqual((r.mirror_mode, r.link_push_auto), ("link", True))
        self.assertEqual(self.gh.head(), G.refs(r)["heads"]["main"])

    def test_the_box_keeps_a_dockerfile_of_its_own_on_request(self):
        r = Repo(name="site")
        G.init(r)
        r.save()
        sha = G.commit_files(r, "main", {"requirements.txt": b"flask\n", "app.py": b"from flask import Flask\napp = Flask(__name__)\n"}, "first", "boss")
        webapps.create("site", repo=r, branch="main", start=False)
        self.client.post("/docker/apps/site/", {"a": "dockerfile", "kind": "detect", "where": "box"})
        app = WebApp.objects.get(name="site")
        self.assertEqual((app.stack, app.port), ("Python (Flask)", 8000))
        self.assertEqual(G.refs(r)["heads"]["main"], sha, "nothing committed")
        self.client.post("/docker/apps/site/", {"a": "dockerfile", "kind": "detect", "where": "commit"})
        self.assertIn(b"gunicorn", G.blob(r, "main", "Dockerfile")[0])
        self.assertEqual(WebApp.objects.get(name="site").box_dockerfile, "")


class ReachBoot(Boot):
    def setUp(self):
        super().setUp()
        from apps.network.models import Network
        Network.objects.create(name="Office", iface="br-lan", cidr="192.168.1.1/24", zone="lan")
        Network.objects.create(name="Shop LAN", iface="eth2", cidr="10.250.30.1/24", zone="lan", dhcp_enabled=False)
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot")
        self.app = WebApp.objects.create(name="shop", title="Shop", host_port=20000, spec={"services": {"web": {}}})
        self.ready = mock.patch("apps.docker.services.webapps._names_ready", return_value=True)
        self.ready.start()
        self.addCleanup(self.ready.stop)


class ReachTests(ReachBoot):
    """Where an app's address opens from — the "it doesn't open" page."""

    def test_from_the_office_it_opens(self):
        r = webapps.reach_for(self.app, "192.168.1.50", "192.168.1.1")
        self.assertTrue(r["office"]["ok"])
        self.assertEqual(r["best"], "http://shop.apps.lan")
        self.assertEqual(r["tips"], [])

    def test_from_the_internet_side_open_uses_the_internet_port(self):
        WebApp.objects.filter(pk=self.app.pk).update(internet=True, public_port=8100)
        self.app.refresh_from_db()
        with mock.patch("apps.docker.services.webapps.wan_address", return_value="10.10.10.2"):
            r = webapps.reach_for(self.app, "10.10.10.7", "10.10.10.2:80")
        self.assertFalse(r["office"]["ok"])
        self.assertIn("not on the office networks", r["office"]["why"])
        self.assertEqual(r["best"], "http://10.10.10.2:8100")
        WebApp.objects.filter(pk=self.app.pk).update(public_from="203.0.113.0/24")
        self.app.refresh_from_db()
        with mock.patch("apps.docker.services.webapps.wan_address", return_value="10.10.10.2"):
            r = webapps.reach_for(self.app, "10.10.10.7", "10.10.10.2")
        self.assertFalse(r["internet"]["ok"])
        self.assertIn("203.0.113.0/24", r["internet"]["why"])

    def test_from_the_internet_side_without_its_port_a_tip(self):
        r = webapps.reach_for(self.app, "10.10.10.7", "10.10.10.2")
        self.assertEqual([t["kind"] for t in r["tips"]], ["internet"])
        self.assertEqual(r["best"], "http://shop.apps.lan")

    def test_a_hotspot_customer_never(self):
        self.assertFalse(webapps.reach_for(self.app, "10.20.0.9")["office"]["ok"])

    def test_names_wait_for_an_apply(self):
        self.ready.stop()
        from apps.core.models import ApplianceSettings
        ApplianceSettings.objects.update_or_create(defaults={"config_dirty": True})
        DockerSettings.get().save()
        r = webapps.reach_for(self.app, "192.168.1.50")
        self.assertFalse(r["office"]["ok"])
        self.assertEqual([t["kind"] for t in r["tips"]], ["apply"])
        self.ready.start()

    def test_a_network_the_box_gives_no_addresses_to_gets_a_hosts_line(self):
        r = webapps.reach_for(self.app, "10.250.30.40")
        self.assertTrue(r["office"]["ok"])
        tip = r["tips"][0]
        self.assertEqual((tip["kind"], tip["line"]), ("hosts", "10.250.30.1  shop.apps.lan"))

    def test_the_page_says_so(self):
        DockerSettings.objects.update_or_create(defaults={"installed": True})
        with mock.patch("apps.docker.services.engine.status", return_value={"installed": True, "running": False}):
            page = self.client.get("/docker/apps/shop/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.10.10.7")
        self.assertContains(page, "From this computer")
        self.assertContains(page, "10.10.10.7")
        self.assertContains(page, "Let this computer in")


EASYMARKET_COMPOSE = """services:
  db:
    image: postgres:15
    environment:
      POSTGRES_DB: easy_market
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: Rice@pot7
    volumes:
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "5432:5432"

  web:
    build: .
    command: python manage.py runserver 0.0.0.0:8000
    volumes:
      - .:/app
      - media_volume:/app/media
    ports:
      - "8000:8000"
    depends_on:
      - db
    environment:
      - DEBUG=1
      - DATABASE_URL=postgres://postgres:Rice%40pot7@db:5432/easy_market

volumes:
  postgres_data:
  media_volume:
"""
EASYMARKET = {"Dockerfile": "FROM python:3.11-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\n"
                            "COPY . .\nEXPOSE 8000\nCMD [\"gunicorn\", \"easymarket.wsgi:application\", \"--bind\", \"0.0.0.0:8000\"]\n",
              "docker-compose.yml": EASYMARKET_COMPOSE, "manage.py": "", "requirements.txt": "Django>=4.2\ngunicorn\n",
              "easymarket/__init__.py": "", "easymarket/wsgi.py": "", "easymarket/settings.py": ""}


class ComposeTests(Boot):
    """The project's docker-compose.yml: what runs next to the app, its settings and data."""

    def sha(self, files):
        r = Repo.objects.filter(name="p").first() or Repo(name="p")
        if r._state.adding:
            G.init(r)
            r.save()
        for b in list(G.refs(r)["heads"]):
            G.git(r, "update-ref", "-d", f"refs/heads/{b}")
        return r, G.commit_files(r, "main", {k: v.encode() for k, v in files.items()}, "x", "boss")

    def test_easymarket(self):
        r, sha = self.sha(EASYMARKET)
        plan = pipeline.compose_plan(r, sha)
        self.assertEqual(plan["file"], "docker-compose.yml")
        self.assertEqual(plan["parts"], {"db": {"image": "postgres:15", "env": {"POSTGRES_DB": "easy_market", "POSTGRES_USER": "postgres",
                                                                               "POSTGRES_PASSWORD": "Rice@pot7"},
                                                "volumes": [{"name": "postgres_data", "path": "/var/lib/postgresql/data"}]}})
        self.assertEqual(plan["web"]["env"], {"DEBUG": "1", "DATABASE_URL": "postgres://postgres:Rice%40pot7@db:5432/easy_market"})
        self.assertEqual(plan["web"]["volumes"], [{"name": "media_volume", "path": "/app/media"}], "the developer's folder stays out")
        self.assertNotIn("command", plan["web"], "runserver is a development server")
        self.assertEqual(plan["web"]["depends_on"], ["db"])
        self.assertTrue(any("runserver" in n for n in plan["notes"]))
        self.assertTrue(any("folder ." in n for n in plan["notes"]))
        self.assertEqual(pipeline.start_command(r, sha, pipeline.detect(r, sha)),
                         ["gunicorn", "easymarket.wsgi:application", "--bind", "0.0.0.0:8000"])

    def test_names_the_box_does_not_allow_are_changed_and_followed(self):
        r, sha = self.sha({"Dockerfile": "FROM node\nCMD node server.js\n", "compose.yaml":
                           "services:\n  app:\n    build: .\n    environment:\n      DB_HOST: Postgres_DB\n"
                           "      URL: postgres://u:p@Postgres_DB:5432/x\n      PORT: ${PORT:-3000}\n"
                           "  Postgres_DB:\n    image: postgres:16\n  cache:\n    image: redis:7\n    command: redis-server --save 60 1\n"
                           "  tools:\n    build: ./tools\n  bad:\n    image: alpine\n    privileged: true\n"})
        plan = pipeline.compose_plan(r, sha)
        self.assertEqual(sorted(plan["parts"]), ["cache", "postgres-db"])
        self.assertEqual(plan["web"]["env"], {"DB_HOST": "postgres-db", "URL": "postgres://u:p@postgres-db:5432/x", "PORT": "3000"})
        self.assertEqual(plan["parts"]["cache"]["command"], ["redis-server", "--save", "60", "1"])
        self.assertTrue(any("tools" in n for n in plan["notes"]) and any("privileged" in n for n in plan["notes"]))
        self.assertEqual(pipeline.start_command(r, sha, pipeline.detect(r, sha)), ["sh", "-c", "node server.js"])
        self.assertEqual(pipeline.start_command(r, sha, {"dockerfile": "FROM x\nENTRYPOINT [\"/run\"]\nCMD [\"a\"]\n"}), ["a"], "the entry point stays in front")
        self.assertIsNone(pipeline.compose_plan(*self.sha({"index.html": "x"})))


class EasymarketAppTests(AppBoot):
    def test_from_github_with_its_database_and_migrations(self):
        from agent import docker as D
        self.gh.commit(EASYMARKET, "first")
        app, seen = webapps.from_github("em", "acme/shop", by="boss")
        self.assertEqual(seen["project"]["parts"], ["db"])
        self.assertEqual(seen["project"]["release"], "django")
        app.refresh_from_db()
        web = app.spec["services"]["web"]
        self.assertEqual(web["command"][:2], ["sh", "-c"])
        self.assertIn("python manage.py migrate --noinput", web["command"][2])
        self.assertTrue(web["command"][2].endswith("exec gunicorn easymarket.wsgi:application --bind 0.0.0.0:8000"))
        self.assertEqual((web["env"]["DJANGO_SUPERUSER_USERNAME"], len(web["env"]["DJANGO_SUPERUSER_PASSWORD"]) >= 12), ("admin", True))
        self.assertEqual(web["env"]["DATABASE_URL"], "postgres://postgres:Rice%40pot7@db:5432/easy_market")
        compose = __import__("json").loads(self.r.files[f"{D.APPS}/em/compose.json"])
        self.assertEqual(compose["services"]["db"]["image"], "postgres:15")
        self.assertEqual(compose["services"]["db"]["volumes"], ["ehs-em-postgres_data:/var/lib/postgresql/data"])
        self.assertNotIn("ports", compose["services"]["db"])
        self.assertEqual(compose["services"]["web"]["depends_on"], ["db"])
        self.assertIn("ehs-em-media_volume:/app/media", compose["services"]["web"]["volumes"])
        self.assertEqual(WebApp.objects.get(pk=app.pk).status, "running")
        log = self.client.get("/docker/apps/em/logs.json?part=build").json()["text"]
        self.assertIn("with db", log)
        self.assertIn("migrate", log)
        page = self.client.get("/docker/apps/em/")
        self.assertContains(page, "First sign-in")
        self.assertContains(page, "postgres:15")
        # Look again keeps what was changed on the box (the password), and can leave the compose parts out
        spec = app.spec
        spec["services"]["web"]["env"]["DJANGO_SUPERUSER_PASSWORD"] = "mine-123456"
        WebApp.objects.filter(pk=app.pk).update(spec=spec)
        self.client.post("/docker/apps/em/", {"a": "rescan", "compose": "on"})
        app.refresh_from_db()
        self.assertEqual(app.spec["services"]["web"]["env"]["DJANGO_SUPERUSER_PASSWORD"], "mine-123456")
        self.client.post("/docker/apps/em/", {"a": "rescan"})
        app.refresh_from_db()
        self.assertEqual(sorted(app.spec["services"]), ["web"])
        self.assertNotIn("depends_on", app.spec["services"]["web"])
        self.assertEqual(Pipeline.objects.filter(repo=app.repo).count(), 3)

    def test_without_the_compose_file(self):
        self.gh.commit(EASYMARKET, "first")
        app, seen = webapps.from_github("em", "acme/shop", by="boss", compose=False)
        self.assertEqual(sorted(WebApp.objects.get(pk=app.pk).spec["services"]), ["web"])
        self.assertEqual(seen["project"]["release"], "django", "migrations still run first")


class BuildStateTests(AppBoot):
    def setUp(self):
        super().setUp()
        self.gh.commit({"index.html": "1"}, "first")
        with mock.patch("apps.forge.tasks.run_pipeline.delay"):
            self.app, _ = webapps.from_github("shop", "acme/shop", by="boss")
        self.p = Pipeline.objects.get(repo=self.app.repo)
        self.job = self.p.jobs.get()

    def test_waiting_building_failed(self):
        info = webapps.build_info(self.app)
        self.assertEqual((info["state"], info["number"], info["first"]), ("waiting", 1, True))
        from django.utils import timezone
        Pipeline.objects.filter(pk=self.p.pk).update(created=timezone.now() - timezone.timedelta(minutes=5))
        self.assertTrue(webapps.build_info(self.app)["stuck"])
        page = self.client.get("/docker/apps/shop/")
        self.assertContains(page, "waiting to build")
        self.assertContains(page, "has waited 5 minutes")
        self.job.status = "running"
        self.job.save()
        Pipeline.objects.filter(pk=self.p.pk).update(status="running", started=timezone.now())
        self.assertEqual(webapps.build_info(self.app)["state"], "building")
        page = self.client.get("/docker/apps/shop/")
        self.assertContains(page, "The first version is being built from main")
        self.assertContains(page, '<option value="build" selected>')
        from apps.forge.services import ci
        lp = ci.log_path(self.job)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text("$ docker build\nStep 3/9 : RUN apt-get install weasyprint\nE: Unable to locate package\n")
        self.job.status, self.job.note = "failed", "the image build failed (exit 100)"
        self.job.save()
        info = webapps.build_info(self.app)
        self.assertEqual(info["state"], "failed")
        self.assertIn("Unable to locate package", info["tail"])
        page = self.client.get("/docker/apps/shop/")
        self.assertContains(page, "The build of main failed")
        self.assertContains(page, "Unable to locate package")
        self.assertContains(page, "Try again")
        j = self.client.get("/docker/apps/shop/logs.json?part=build").json()
        self.assertIn("pipeline #1 · failed", j["text"])
        self.assertIn("Nothing runs yet", self.client.get("/docker/apps/shop/logs.json?part=web").json()["text"])

    def test_nothing_to_say_once_it_runs(self):
        self.job.status = "success"
        self.job.save()
        self.assertIsNone(webapps.build_info(self.app))


class LetInTests(ReachBoot):
    def test_one_click_from_the_internet_side(self):
        page = self.client.get("/docker/apps/shop/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.10.10.1")
        self.assertContains(page, "Let this computer in")
        self.assertContains(page, "data-dk-then-apply")
        self.assertNotContains(page, "To open it from this side of the box", msg_prefix="the button replaces the tip")
        with mock.patch("apps.docker.services.webapps.sync_proxy"):
            self.client.post("/docker/apps/shop/", {"a": "let_me_in"}, REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.10.10.1")
            self.app.refresh_from_db()
            self.assertEqual((self.app.internet, self.app.public_port, self.app.public_from), (True, 8100, "10.10.10.1/32"))
            from apps.core.models import ApplianceSettings
            self.assertTrue(ApplianceSettings.get().config_dirty, "the firewall opens it at Apply")
            self.assertEqual(webapps.let_in(self.app, "10.10.10.9"), (8100, True))
            self.app.refresh_from_db()
            self.assertEqual(self.app.public_from_list(), ["10.10.10.1/32", "10.10.10.9/32"])
            WebApp.objects.filter(pk=self.app.pk).update(public_from="")
            self.app.refresh_from_db()
            self.assertEqual(webapps.let_in(self.app, "10.10.10.7"), (8100, False), "everyone may come in already")
            with self.assertRaises(DockerError):
                webapps.let_in(self.app, "127.0.0.1")
        with mock.patch("apps.docker.services.webapps.wan_address", return_value="10.10.10.2"):
            page = self.client.get("/docker/apps/shop/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.10.10.1")
        self.assertNotContains(page, "Let this computer in")
        self.assertContains(page, 'href="http://10.10.10.2:8100"')

    def test_not_from_the_office(self):
        page = self.client.get("/docker/apps/shop/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="192.168.1.50")
        self.assertNotContains(page, "Let this computer in")


class NeverBuiltTests(AppBoot):
    def test_start_builds_first(self):
        self.gh.commit({"index.html": "1"}, "first")
        with mock.patch("apps.forge.tasks.run_pipeline.delay"):
            app, _ = webapps.from_github("shop", "acme/shop", by="boss")
            page = self.client.get("/docker/apps/shop/")
            self.assertNotContains(page, 'value="start"')
            self.client.post("/docker/apps/shop/", {"a": "start"})
        self.assertEqual(Pipeline.objects.filter(repo=app.repo).count(), 2)


class WhyDownTests(AppBoot):
    LOG = ("2026-12-25T03:33:16.609006215Z Traceback (most recent call last):\n"
           "2026-12-25T03:33:16.609009056Z   File \"/usr/local/lib/python3.11/site-packages/django/db/backends/utils.py\", line 105, in _execute\n"
           "2026-12-25T03:33:16.609022911Z sqlite3.OperationalError: no such table: marketplace_product\n"
           "2026-12-25T03:33:16.609029579Z The above exception was the direct cause of the following exception:\n"
           "2026-12-25T03:33:16.609180067Z   File \"/usr/local/lib/python3.11/site-packages/django/db/backends/sqlite3/base.py\", line 360\n"
           "2026-12-25T03:33:16.609187041Z django.db.utils.OperationalError: no such table: marketplace_product\n")

    def test_the_app_s_own_log_says_why(self):
        real = webapps.call

        def fake(cmd, **kw):
            return {"text": self.LOG, "ok": True} if cmd == "docker_logs" else real(cmd, **kw)
        self.gh.commit({"Dockerfile": "FROM python\nEXPOSE 8000\nCMD [\"gunicorn\", \"x.wsgi\"]\n", "manage.py": ""}, "first")
        with mock.patch("apps.docker.services.webapps.call", side_effect=fake), \
                mock.patch("apps.docker.services.webapps.check_health", return_value=False):
            app, _ = webapps.from_github("em", "acme/shop", by="boss", compose=False)
        app.refresh_from_db()
        self.assertEqual(app.status, "failed")
        self.assertIn("its log says: django.db.utils.OperationalError: no such table: marketplace_product", app.last_error)
        self.assertIn("although migrate runs first", app.last_error, "the box runs them already here")
        spec = app.spec
        spec["release"] = ""
        WebApp.objects.filter(pk=app.pk).update(spec=spec, last_error="")
        app.refresh_from_db()
        with mock.patch("apps.docker.services.webapps.call", side_effect=fake):
            said = webapps.why_down(app)
        self.assertIn("migrations never ran", said)
        WebApp.objects.filter(pk=app.pk).update(last_error=said)
        page = self.client.get("/docker/apps/em/")
        self.assertContains(page, "Bring its database up to date")

    def test_nothing_to_say(self):
        with mock.patch("apps.docker.services.webapps.call", return_value={"text": "Listening at: http://0.0.0.0:8000\n"}):
            self.assertEqual(webapps.why_down(WebApp(name="x", main="web")), "")
        with mock.patch("apps.docker.services.webapps.call", side_effect=DockerError("no container")):
            self.assertEqual(webapps.why_down(WebApp(name="x", main="web")), "")


class FirstLookTests(AppBoot):
    """Apps made before the box read docker-compose.yml and ran Django's migrations: it looks before they deploy."""

    def repo_app(self):
        r = Repo(name="em")
        G.init(r)
        r.save()
        sha = G.commit_files(r, "main", {k: v.encode() for k, v in EASYMARKET.items()}, "first", "boss")
        app = webapps.create("em", repo=r, branch="main", port=8000, start=False)
        self.assertNotIn("release", app.spec)
        return app, sha

    def test_one_that_never_ran_gets_everything(self):
        app, sha = self.repo_app()
        p = pipeline.deploy_pipeline(app, sha=sha, who="boss")
        app.refresh_from_db()
        self.assertEqual((app.spec["release"], sorted(app.spec["services"])), ("django", ["db", "web"]))
        self.assertEqual(app.status, "running")
        from apps.forge.services import ci
        log = ci.read_log(p.jobs.get())[0]
        self.assertIn("$ the box looked at the project: db from docker-compose.yml, Django's migrations before every start", log)
        self.assertIn("before it starts: python manage.py migrate", log)
        p2 = pipeline.deploy_pipeline(app, sha=sha, who="boss")
        self.assertNotIn("the box looked at the project", ci.read_log(p2.jobs.get())[0], "only once")

    def test_one_that_ran_keeps_its_parts_and_gets_its_migrations(self):
        app, sha = self.repo_app()
        spec = app.spec
        spec["services"]["cache"] = {"image": "redis:7"}
        spec["services"]["web"]["command"] = ["gunicorn", "easymarket.wsgi", "-w", "2"]
        WebApp.objects.filter(pk=app.pk).update(spec=spec)
        from apps.docker.models import AppDeploy
        AppDeploy.objects.create(app=app, image="ehs-app-em:old", status="live")
        app.refresh_from_db()
        webapps.first_look(app, sha)
        app.refresh_from_db()
        self.assertEqual(sorted(app.spec["services"]), ["cache", "web"], "no database added to an app that ran")
        self.assertTrue(app.spec["services"]["web"]["command"][2].endswith("exec gunicorn easymarket.wsgi -w 2"),
                        "its own command is kept, after the migrations")
        webapps.first_look(app, sha)
        self.assertIsNone(webapps.first_look(app, sha))

    def test_never_in_the_way(self):
        app, sha = self.repo_app()
        with mock.patch("apps.docker.services.webapps.project_parts", side_effect=DockerError("odd file")):
            p = pipeline.deploy_pipeline(app, sha=sha, who="boss")
        self.assertEqual(p.jobs.get().status, "success")


class ProxyRevTests(ReachBoot):
    def test_after_an_update_the_sites_are_written_again_once(self):
        from apps.docker import tasks
        WebApp.objects.filter(pk=self.app.pk).update(status="running")
        cache.delete("docker-proxy-rev")
        with mock.patch("apps.docker.services.webapps.sync_proxy") as sync, \
                mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            tasks.health_round()
            tasks.health_round()
        sync.assert_called_once()
        self.assertEqual(cache.get("docker-proxy-rev"), webapps.PROXY_REV)
