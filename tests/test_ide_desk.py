"""EasyCode as a program: its first page, the files of a desk in one go, and the pages of a project through TapTap's door."""
import base64
import hashlib
import time

from django.core import signing

from apps.docker.share.client import page_of
from apps.forge.models import Repo
from apps.ide.models import Desk

from .test_ide import Base

b64 = lambda t: base64.b64encode(t.encode()).decode()            # noqa: E731
sha = lambda t: hashlib.sha1(t.encode()).hexdigest()             # noqa: E731


class Program(Base):
    def op(self, name, **d):
        return self.client.post(f"/ide/shop/api/{name}/", d, content_type="application/json")

    def test_the_first_page_and_a_new_project(self):
        d = self.client.get("/ide/-/data/").json()
        self.assertEqual([(p["name"], p["opened"]) for p in d["projects"]], [("shop", "")])
        self.assertEqual(d["me"]["user"], "binta")
        a = self.client.post("/ide/-/new/", {"name": "Barber shop"}).json()
        self.assertTrue(Repo.objects.filter(name=a["name"]).exists())
        self.assertTrue(Desk.objects.get(ws__repo__name=a["name"]).light)
        self.assertEqual(self.client.post("/ide/-/new/", {"name": "Barber shop"}).status_code, 400)
        k = self.client.get("/ide/-/kit/").json()
        self.assertTrue([1 for p, _m in k["static"] if p.endswith("ide/core.js")])

    def test_who_may_not_write_code_gets_nothing(self):
        self.client.force_login(self.person("lamin", "viewer"))
        for u in ("/ide/-/data/", "/ide/-/kit/", "/ide/shop/api/have/"):
            self.assertIn(self.client.get(u).status_code, (302, 403, 404), u)
        self.assertIn(self.client.post("/ide/-/new/", {"name": "x"}).status_code, (302, 403, 404))
        self.assertIn(self.op("put", files=[{"path": "x", "data": b64("x"), "base": ""}]).status_code, (302, 403, 404))
        self.client.logout()
        self.assertIn(self.client.get("/ide/-/data/").status_code, (302, 401, 403, 404))

    def test_all_files_in_one_go_and_back(self):
        h = self.client.get("/ide/shop/api/have/").json()
        self.assertEqual(h["files"]["README.md"], [sha("# shop\n"), 7])
        self.assertEqual(h["git"]["files"], [])
        got = self.op("bring", paths=["README.md", "nothing.txt", "../../etc/passwd"]).json()["files"]
        self.assertEqual(base64.b64decode(got["README.md"]), b"# shop\n")
        self.assertIsNone(got["nothing.txt"])
        self.assertIsNone(got["../../etc/passwd"])
        a = self.op("put", files=[{"path": "README.md", "data": b64("# mine\n"), "base": sha("# shop\n")}, {"path": "new/a.txt", "data": b64("a"), "base": ""},
                                  {"path": "app.py", "data": b64("lost"), "base": sha("something older")}, {"path": "../out.txt", "data": b64("x"), "base": ""}, {"path": ".git/hooks/x", "data": b64("x"), "base": ""}],
                    gone=[{"path": "web/index.html", "base": sha("not this one")}]).json()
        self.assertEqual(a["done"], {"README.md": sha("# mine\n"), "new/a.txt": sha("a")})
        self.assertEqual(set(a["other"]), {"app.py", "web/index.html"})
        self.assertEqual(set(a["bad"]), {"../out.txt", ".git/hooks/x"})
        h = self.client.get("/ide/shop/api/have/").json()
        self.assertEqual(h["files"]["README.md"][0], sha("# mine\n"))
        self.assertEqual(h["texts"], {"README.md": "# shop\n"})
        self.assertIn("app.py", h["files"])
        a = self.op("put", files=[], gone=[{"path": "app.py", "base": h["files"]["app.py"][0]}, {"path": "never.txt", "base": "x"}]).json()
        self.assertEqual(set(a["done"]), {"app.py", "never.txt"})
        self.assertNotIn("app.py", self.client.get("/ide/shop/api/have/").json()["files"])

    def test_a_commit_made_far_away_is_made_with_only_its_files(self):
        self.client.get("/ide/shop/api/have/")
        self.op("put", files=[{"path": "a.txt", "data": b64("a"), "base": ""}, {"path": "b.txt", "data": b64("b"), "base": ""}])
        self.assertEqual(self.op("commit", message="On the ferry", paths=["a.txt"]).status_code, 200)
        h = self.client.get("/ide/shop/api/have/").json()
        self.assertEqual(h["log"][0]["text"], "On the ferry")
        self.assertEqual([f["path"] for f in h["git"]["files"]], ["b.txt"])


class PagesThroughTheDoor(Base):
    """A project's page runs shut away and has no cookies: from outside its address names the door key it was made with."""
    def key(self, v):
        return signing.dumps(v, salt="ide.site").replace(":", "~")

    def test_only_with_a_key_that_opens_now(self):
        keys = {"h1": ("7", time.time() + 60), "h2": ("8", time.time() - 1)}
        ok = f"/ide/site/{self.key(['3', '7'])}/"
        self.assertEqual(page_of(ok + "css/a.css", keys), ("h1", "7"))
        self.assertEqual(page_of(ok, {}), ("", ""))                                      # the key was taken away
        for p in (f"/ide/site/{self.key(['3', '8'])}/", f"/ide/site/{self.key('3')}/", f"/ide/site/{self.key(['3', ''])}/", ok[:-4] + "AAA/", ok + "../../../files/", ok + "//x", ok + "%2e%2e/%2e%2e/%2e%2e/files/", ok + "a%2f..%2f..%2f..%2ffiles/", ok + "%5c..", "/ide/shop/", "/files/",
                  f"/ide/site/{signing.dumps(['3', '7'], salt='other').replace(':', '~')}/"):
            self.assertEqual(page_of(p, keys), ("", ""), p)

    def test_the_page_itself_opens_with_both_kinds_of_address(self):
        pk = str(self.desk().pk)
        for v in (pk, [pk, "7"]):
            r = self.client.get(f"/ide/site/{self.key(v)}/web/")
            self.assertContains(r, "Hi")
            self.assertIn("sandbox", r["Content-Security-Policy"])
        self.assertEqual(self.client.get(f"/ide/site/{self.key(['00000000-0000-4000-8000-000000000009', '7'])}/").status_code, 404)
