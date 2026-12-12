"""Code & pipelines: git plumbing (web commits, merges, conflicts), a real clone and push over HTTP with protected
branches, pipelines (stages, artifacts, secrets, manual steps, environments, roll back), merge requests, the box's
configuration history, pages and roles."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import LiveServerTestCase, TestCase, override_settings

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.forge.models import Deployment, Pipeline, Repo
from apps.forge.services import boxconfig, ci
from apps.forge.services import git as G

U = get_user_model()
API = "/api/v1/forge/"
CI = """stages: [build, test, deploy]
variables: {GREETING: hello}
build:
  stage: build
  script:
    - mkdir -p dist
    - echo "$GREETING from $CI_COMMIT_REF_NAME" > dist/app.txt
  artifacts: [dist/]
tests:
  stage: test
  script:
    - test -f dist/app.txt
    - echo "the secret is $API_KEY"
    - "%s"
go live:
  stage: deploy
  only: [main]
  when: manual
  environment: production
  script: cat dist/app.txt > "$OUT"
"""


class Mixin:
    def boot(self):
        cache.clear()
        Module.objects.update_or_create(key="forge", defaults={"enabled": True})
        invalidate()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.over = override_settings(DATA_DIR=self.tmp / "var")
        self.over.enable()
        self.addCleanup(self.over.disable)
        self.boss = U.objects.create_user("boss", password="pw-boss-123", email="boss@x.gm")
        UserProfile.objects.update_or_create(user=self.boss, defaults={"role": "superadmin"})
        self.dev = U.objects.create_user("dev", password="pw-dev-1234")
        UserProfile.objects.update_or_create(user=self.dev, defaults={"role": "dev"})
        self.client.force_login(self.boss)

    def post(self, path, data=None, status=200):
        r = self.client.post(API + path, json.dumps(data or {}), content_type="application/json")
        self.assertEqual(r.status_code, status, r.content[:400])
        return r.json()

    def get(self, path, status=200):
        r = self.client.get(API + path)
        self.assertEqual(r.status_code, status, r.content[:400])
        return r.json()

    def repo(self, name="shop", pipeline=False):
        self.post("repos/", {"name": name, "description": "The shop", "pipeline": pipeline})
        return Repo.objects.get(name=name)


class GitTests(Mixin, TestCase):
    def setUp(self):
        self.boot()
        m = mock.patch("apps.forge.services.ci.transaction.on_commit", lambda f: f())    # tests run inside a transaction
        m.start()
        self.addCleanup(m.stop)

    def test_web_commits_merges_conflicts(self):
        r = self.repo()
        self.assertEqual([b["name"] for b in G.branches(r)], ["main"])
        t = self.get("repos/shop/tree/")
        self.assertEqual([i["name"] for i in t["items"]], ["README.md"])
        self.assertIn("# shop", t["readme"])
        out = self.post("repos/shop/blob/", {"path": "src/app.py", "content": "print('one')\n", "message": "Add app"})
        self.assertEqual(self.get("repos/shop/blob/?path=src/app.py")["text"], "print('one')\n")
        c = self.get(f"repos/shop/commits/{out['sha']}/")["commit"]
        self.assertEqual((c["author"], c["files"][0]["path"], c["files"][0]["added"]), ("boss", "src/app.py", 1))
        self.post("repos/shop/blob/", {"path": "src/app.py", "content": "x"}, 200)
        self.post("repos/shop/blob/", {"path": "src/app.py", "content": "x"}, 400)       # nothing changed
        self.post("repos/shop/blob/", {"path": "../evil", "content": "x"}, 400)
        self.post("repos/shop/branch/", {"name": "feature", "from": "main"})
        self.post("repos/shop/branch/", {"name": "bad name"}, 400)
        self.post("repos/shop/blob/", {"branch": "feature", "path": "new.txt", "content": "new\n"})
        mr = self.post("repos/shop/mrs/", {"source": "feature", "title": "A new file"})["mr"]
        self.assertEqual((mr["ahead"], mr["can_merge"], mr["diff"]["files"][0]["path"]), (1, True, "new.txt"))
        self.post("repos/shop/mrs/", {"source": "feature"}, 400)                          # already open
        self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "comment", "body": "why?", "path": "new.txt", "line": 1})
        m = self.get(f"repos/shop/mrs/{mr['number']}/")["mr"]
        self.assertFalse(m["can_merge"])                                                  # an open review comment
        self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "resolve", "comment": m["thread"][0]["id"]})
        self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "approve"}, 400)          # not your own
        done = self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "merge", "delete_branch": True})["mr"]
        self.assertEqual(done["status"], "merged")
        self.assertEqual(self.get("repos/shop/blob/?path=new.txt")["text"], "new\n")
        self.assertEqual([b["name"] for b in G.branches(r)], ["main"])
        # a conflict is reported, nothing is merged
        self.post("repos/shop/branch/", {"name": "left", "from": "main"})
        self.post("repos/shop/blob/", {"branch": "left", "path": "new.txt", "content": "left\n"})
        self.post("repos/shop/blob/", {"branch": "main", "path": "new.txt", "content": "main\n"})
        mr = self.post("repos/shop/mrs/", {"source": "left"})["mr"]
        err = self.client.post(API + f"repos/shop/mrs/{mr['number']}/", json.dumps({"action": "merge"}), content_type="application/json")
        self.assertEqual(err.status_code, 400)
        self.assertIn("new.txt", err.json()["error"])
        self.assertEqual(self.get("repos/shop/blob/?path=new.txt")["text"], "main\n")
        # a true (non fast-forward) merge keeps both sides
        self.post("repos/shop/branch/", {"name": "right", "from": "main"})
        self.post("repos/shop/blob/", {"branch": "right", "path": "right.txt", "content": "r\n"})
        self.post("repos/shop/blob/", {"branch": "main", "path": "main.txt", "content": "m\n"})
        mr = self.post("repos/shop/mrs/", {"source": "right"})["mr"]
        self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "merge"})
        self.assertEqual({i["name"] for i in self.get("repos/shop/tree/")["items"]} >= {"right.txt", "main.txt"}, True)
        self.assertEqual(len(G.log(r, "main", 1)[0]["parents"]), 2)

    def test_pipeline_stages_artifacts_secrets_manual_rollback(self):
        r = self.repo()
        out_file = self.tmp / "live.txt"
        self.post("secrets/", {"name": "API_KEY", "value": "s3cr3t-value"})
        self.post("secrets/", {"name": "bad name", "value": "x"}, 400)
        self.post("repos/shop/blob/", {"path": ".ehs-ci.yml", "content": CI % "true"})
        p = Pipeline.objects.get(repo=r)
        self.assertEqual(p.status, "success", p.error)
        jobs = {j.name: j for j in p.jobs.all()}
        self.assertEqual({n: j.status for n, j in jobs.items()}, {"build": "success", "tests": "success", "go live": "manual"})
        self.assertEqual(jobs["build"].artifacts, ["dist"])
        log = self.get(f"jobs/{jobs['tests'].pk}/log/")["text"]
        self.assertIn("the secret is •••", log)
        self.assertNotIn("s3cr3t-value", log)
        self.assertIn("$ test -f dist/app.txt", log)
        # the manual deploy
        Pipeline.objects.filter(pk=p.pk).update(variables={**p.variables, "OUT": str(out_file)})
        self.post(f"pipelines/{p.pk}/", {"action": "play", "job": str(jobs["go live"].pk)})
        self.assertEqual(out_file.read_text(), "hello from main\n")
        d1 = Deployment.objects.get()
        self.assertEqual((d1.environment, d1.sha), ("production", p.sha))
        # a failing test stops the later stage; a branch has no deploy step at all
        self.post("repos/shop/blob/", {"path": ".ehs-ci.yml", "content": CI % "false", "new_branch": "broken"})
        p2 = Pipeline.objects.get(repo=r, ref="broken")
        self.assertEqual(p2.status, "failed")
        self.assertEqual({j.name: j.status for j in p2.jobs.all()}, {"build": "success", "tests": "failed"})
        mr = self.post("repos/shop/mrs/", {"source": "broken"})["mr"]
        self.assertEqual((mr["can_merge"], mr["why_not"]), (False, "The pipeline failed."))
        # bad YAML is explained
        self.post("repos/shop/blob/", {"path": ".ehs-ci.yml", "content": "build:\n  stage: build\n", "new_branch": "yaml"})
        self.assertIn("needs a script", Pipeline.objects.get(repo=r, ref="yaml").error)
        # roll back = the old commit's pipeline again
        self.post("repos/shop/blob/", {"path": "README.md", "content": "v2\n"})
        rb = self.post("repos/shop/rollback/", {"environment": "production", "sha": d1.sha})["pipeline"]
        self.assertEqual((rb["sha"], rb["trigger"]), (d1.sha, "rollback"))
        self.post("repos/shop/rollback/", {"environment": "production", "sha": "0" * 40}, 400)
        envs = self.get("repos/shop/")["environments"]
        self.assertEqual(envs[0]["name"], "production")

    def test_parse(self):
        st, v, jobs = ci.parse("a:\n  script: echo 1\nb:\n  stage: deploy\n  script: [x, y]\n  only: main\n")
        self.assertEqual((st, jobs[1]["only"], jobs[0]["stage"]), (["test", "deploy"], ["main"], "test"))
        for bad in ("- 1", "a: {script: x, when: sometimes}", "stages: [a]", "{"):
            with self.assertRaises(ci.CiError):
                ci.parse(bad)

    def test_box_configuration_history(self):
        from apps.core.models import ApplianceSettings
        s = ApplianceSettings.get()
        s.hostname = "one"
        s.save()
        a = boxconfig.snapshot("Apply #1", "boss")
        self.assertIsNone(boxconfig.snapshot("again", "boss"))                           # nothing changed: no commit
        s.hostname = "two"
        s.save()
        b = boxconfig.snapshot("Apply #2", "boss")
        self.assertNotEqual(a, b)
        d = self.get(f"repos/box-config/commits/{b}/")["commit"]
        self.assertIn("core.appliancesettings.json", d["files"][0]["path"])
        self.assertRegex(d["patch"], r'-\s+"hostname": "one"')
        self.assertRegex(d["patch"], r'\+\s+"hostname": "two"')
        self.post("config/", {"action": "restore", "sha": a}, 400)
        out = self.post("config/", {"action": "restore", "sha": a, "confirm": "ROLLBACK"})
        self.assertGreater(out["rows"], 0)
        s = ApplianceSettings.get()
        self.assertEqual((s.hostname, s.config_dirty), ("one", True))
        self.assertGreaterEqual(len(self.get("config/")["commits"]), 3)
        self.client.force_login(self.dev)                                                # developers never see it
        self.get("repos/box-config/", 403)
        self.get("config/", 403)
        self.assertEqual([x["name"] for x in self.get("repos/")["repos"]], [])

    def test_an_apply_is_recorded(self):
        from apps.core.services.apply import apply_config
        with mock.patch("apps.core.services.apply.validate_cfg", return_value=[]):
            rec = apply_config(safe=False)
        self.assertIn(rec.status, ("applied", "confirmed"), rec.error)
        r = Repo.objects.get(name="box-config")
        self.assertIn(f"Apply #{rec.pk}", G.log(r, "main", 1)[0]["subject"])

    def test_pages_and_roles(self):
        self.repo()
        for p in ("", "pipelines/", "config/", "settings/", "r/shop/"):
            self.assertContains(self.client.get("/forge/" + p), "forge/forge.js")
        self.client.force_login(self.dev)
        self.assertEqual(self.client.get("/forge/").status_code, 200)
        self.assertEqual(self.client.get("/forge/settings/").status_code, 403)
        self.assertIn(self.client.get("/vault/").status_code, (302, 403))
        self.assertEqual(self.client.get("/").status_code, 302)
        self.get("secrets/", 403)
        self.post("repos/", {"name": "mine"})
        Module.objects.filter(key="forge").update(enabled=False)
        invalidate()
        self.assertNotEqual(self.client.get("/forge/").status_code, 200)


class PushTests(Mixin, LiveServerTestCase):
    def setUp(self):
        self.boot()

    def git(self, *args, cwd=None, ok=True):
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.tmp),
               "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "d@x", "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "d@x"}
        p = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def test_clone_push_protected_branch_and_pipeline(self):
        r = self.repo()
        url = self.live_server_url.replace("http://", "http://dev:pw-dev-1234@") + "/git/shop.git"
        anon = self.live_server_url + "/git/shop.git"
        self.assertNotEqual(self.git("clone", anon, str(self.tmp / "anon"), ok=False).returncode, 0)      # private
        self.git("clone", url, str(self.tmp / "work"))
        w = self.tmp / "work"
        self.assertTrue((w / "README.md").exists())
        (w / ".ehs-ci.yml").write_text("check:\n  script: test -f README.md\n")
        self.git("add", ".", cwd=w)
        self.git("commit", "-m", "Add a pipeline", cwd=w)
        self.git("push", "origin", "main", cwd=w)
        p = Pipeline.objects.get(repo=r)
        self.assertEqual((p.status, p.author, p.trigger, p.message), ("success", "dev", "push", "Add a pipeline"))
        # protect main: a direct push is refused, a branch + merge request is the way
        self.post("repos/shop/", {"protected": ["main"]})
        (w / "x.txt").write_text("x")
        self.git("add", ".", cwd=w)
        self.git("commit", "-m", "Direct", cwd=w)
        bad = self.git("push", "origin", "main", cwd=w, ok=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("protected", bad.stderr)
        self.git("push", "origin", "main:feature", cwd=w)
        mr = self.post("repos/shop/mrs/", {"source": "feature", "title": "x"})["mr"]
        self.assertTrue(mr["can_merge"], mr)
        self.post(f"repos/shop/mrs/{mr['number']}/", {"action": "merge"})
        self.assertIn("x.txt", [i["name"] for i in self.get("repos/shop/tree/")["items"]])
        self.post("repos/shop/blob/", {"path": "y.txt", "content": "y"}, 400)            # web edits obey it too
        # an access token that may only clone; a public repository
        tok = self.post("repos/shop/token/", {"name": "ci"})["token"]
        turl = self.live_server_url.replace("http://", f"http://x:{tok}@") + "/git/shop.git"
        self.git("clone", turl, str(self.tmp / "tok"))
        self.assertNotEqual(self.git("push", turl, "HEAD:refs/heads/nope", cwd=w, ok=False).returncode, 0)
        wrong = self.live_server_url.replace("http://", "http://dev:wrong@") + "/git/shop.git"
        self.assertNotEqual(self.git("clone", wrong, str(self.tmp / "wrong"), ok=False).returncode, 0)
        self.post("repos/shop/", {"public": True})
        self.git("clone", anon, str(self.tmp / "anon2"))
        self.assertNotEqual(self.git("push", anon, "HEAD:refs/heads/nope", cwd=w, ok=False).returncode, 0)
