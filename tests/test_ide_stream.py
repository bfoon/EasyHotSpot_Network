"""EasyCode: the live stream (whole code goes out by itself) and the skills of a project."""
import shutil
import subprocess
from datetime import timedelta
from unittest import mock

from django.utils import timezone

from apps.forge.services import git as G
from apps.ide import build as B
from apps.ide import craft, flow, gitty, whole
from apps.ide import files as F
from apps.ide.models import Desk, Skill, Stream, Turn

from .test_ide import Base

SKILL = '''<skill name="add-a-price" title="Add a price" when="A new product with a price is wanted.">
1. Put the product into app.py, next to the others.
2. Run the tests. Watch out: prices are whole numbers.
</skill>'''


class Streaming(Base):
    def setUp(self):
        super().setUp()
        self.d = self.desk()

    def on(self):
        r = self.post("flow", do="on")
        self.assertEqual(r.status_code, 200, r.content)
        return Stream.objects.get(desk=self.d)

    def quiet(self):
        """The seconds are over, and the page asks."""
        Stream.objects.exclude(due=None).update(due=timezone.now() - timedelta(seconds=1))
        return self.get("flow").json()["stream"]

    def head(self):
        return G.resolve(self.r, "main")

    def test_it_waits_then_sends(self):
        self.on()
        was = self.head()
        self.post("save", path="app.py", text="def price(n):\n    return n * 3\n")
        s = self.get("flow").json()["stream"]
        self.assertEqual((s["state"], self.head()), ("wait", was))
        self.assertGreater(s["left"], 5)
        s = self.quiet()
        self.assertEqual((s["state"], s["count"], s["rows"][0]["text"]), ("sent", 1, "Update app.py"))
        self.assertEqual(G.blob(self.r, "main", "app.py")[0], b"def price(n):\n    return n * 3\n")
        self.assertEqual(self.get("git").json()["files"], [])
        self.assertEqual(self.quiet()["count"], 1)                # nothing new: nothing more

    def test_off_does_nothing(self):
        was = self.head()
        self.post("save", path="app.py", text="x = 1\n")
        self.assertEqual(self.quiet()["state"], "off")
        self.on()
        self.post("flow", do="off")
        self.post("save", path="app.py", text="x = 2\n")
        self.quiet()
        self.assertEqual(self.head(), was)

    def test_broken_code_stays(self):
        self.on()
        was = self.head()
        self.post("save", path="app.py", text="def price(n:\n    return\n")
        s = self.quiet()
        self.assertEqual((s["state"], s["kind"], s["marks"][0]["path"], self.head()), ("held", "broken", "app.py", was))
        self.post("save", path="app.py", text="def price(n):\n    return 1\n")   # whole again: it flows by itself
        self.assertEqual(self.quiet()["state"], "sent")
        self.post("save", path="app.py", text="def price(n:\n")
        self.quiet()
        self.assertEqual(self.post("flow", do="force").json()["stream"]["state"], "sent")

    def test_old_mistakes_do_not_stop_it(self):
        G.commit_files(self.r, "main", {"old.py": b"print(nobody)\n"}, "old", "x")
        self.on()
        gitty.fetch(self.d)
        self.post("save", path="old.py", text="print(nobody)\nprint(1)\n")
        self.assertEqual(self.quiet()["state"], "sent")
        self.post("save", path="old.py", text="print(nobody)\nprint(somebody)\n")
        self.assertEqual(self.quiet()["kind"], "broken")

    def test_a_password_never_leaves(self):
        self.on()
        was = self.head()
        self.post("save", path="settings.py", text='DB_PASSWORD = "Zq8vT2mWk9LxR4pN"\n')
        s = self.quiet()
        self.assertEqual((s["state"], s["kind"]), ("held", "secret"))
        self.assertNotIn("Zq8vT2mWk9LxR4pN", str(s))
        self.assertEqual(self.post("flow", do="force").status_code, 400)
        self.assertEqual(self.head(), was)
        self.post("delete", path="settings.py")
        self.post("save", path=".env", text="DB_PASSWORD=Zq8vT2mWk9LxR4pN\n")
        self.post("save", path="app.py", text="x = 1\n")
        s = self.quiet()
        self.assertEqual((s["state"], s["out"][0]["path"]), ("sent", ".env"))
        self.assertNotIn(".env", gitty.leaks.files_at(self.r, self.head()))

    def test_it_waits_for_easy(self):
        s = self.on()
        t = Turn.objects.create(desk=self.d, prompt="x", status="wait")
        self.post("save", path="app.py", text="x = 1\n")
        self.assertEqual(self.quiet()["kind"], "easy")
        self.post("turn", id=str(t.pk), do="stop")
        self.assertEqual(self.quiet()["state"], "sent")
        s.refresh_from_db()

    def test_easys_work_goes_out_in_one_piece_with_your_words(self):
        self.ai('<ehs-write path="a.py">\na = 1\n</ehs-write>\n<ehs-write path="b.py">\nb = 1\n</ehs-write>\nBoth are there.')
        self.on()
        self.post("ask", text="add two small files. Please hurry", mode="build")
        s = self.quiet()
        self.assertEqual((s["count"], s["rows"][0]["text"], s["rows"][0]["n"]), (1, "Add two small files", 2))

    def test_somebody_else_was_faster(self):
        self.on()
        G.commit_files(self.r, "main", {"README.md": b"# their shop\n"}, "theirs", "x")
        self.post("save", path="app.py", text="x = 1\n")
        self.assertEqual(self.quiet()["state"], "sent")
        self.assertEqual(G.blob(self.r, "main", "README.md")[0], b"# their shop\n")
        G.commit_files(self.r, "main", {"app.py": b"x = 'theirs'\n"}, "theirs", "x")
        self.post("save", path="app.py", text="x = 'mine'\n")
        self.assertEqual(self.quiet()["kind"], "clash")
        self.assertEqual(G.blob(self.r, "main", "app.py")[0], b"x = 'theirs'\n")

    def test_protected(self):
        self.r.protected = ["main"]
        self.r.save()
        self.assertEqual(self.post("flow", do="on").status_code, 400)

    def test_typing_while_it_looks(self):
        self.on()
        self.post("save", path="app.py", text="x = 1\n")
        was, real = self.head(), whole.broken

        def slow(d, paths):
            F.write(d, "app.py", "x = (\n")
            return real(d, paths) and []
        with mock.patch.object(whole, "broken", slow):
            self.assertEqual(self.quiet()["state"], "wait")
        self.assertEqual(self.head(), was)

    def test_back(self):
        self.on()
        self.post("save", path="app.py", text="x = 1\n")
        self.post("save", path="new.py", text="y = 1\n")
        self.quiet()
        self.assertEqual(self.post("flow", do="back").status_code, 200)
        self.assertIn("price", self.get("file", path="app.py").json()["text"])
        self.assertNotIn("new.py", self.get("tree").json()["files"])
        self.assertEqual((self.get("git").json()["files"], G.log(self.r, "main", 1)[0]["subject"]), ([], "Take back: Update app.py, new.py"))
        self.assertEqual(self.post("flow", do="back").status_code, 400)

    def test_somebody_who_left(self):
        self.on()
        self.post("save", path="app.py", text="x = 1\n")
        self.dev.profile.role = "viewer"
        self.dev.profile.save()
        was = self.head()
        Stream.objects.update(due=timezone.now() - timedelta(seconds=1))
        flow.tick(Stream.objects.get().pk)
        self.assertEqual((self.head(), Stream.objects.get().on), (was, False))

    def test_with_a_worker(self):
        from django.test import override_settings

        from apps.ide import tasks
        s, asked = self.on(), []
        with override_settings(CELERY_TASK_ALWAYS_EAGER=False), mock.patch.object(tasks.flow, "apply_async", lambda a, countdown: asked.append(countdown)):
            for n in range(3):
                with self.captureOnCommitCallbacks(execute=True):
                    F.write(self.d, "app.py", f"x = {n}\n")
            self.assertEqual(len(asked), 1)                     # one question for three saves
            with self.captureOnCommitCallbacks(execute=True):
                flow.tick(s.pk)                                 # too early: it asks again
            self.assertEqual(len(asked), 2)
            Stream.objects.update(due=timezone.now())
            flow.tick(s.pk)
        self.assertEqual(Stream.objects.get().state, "sent")

    def test_ai_words(self):
        self.ai("Raise the price\n\n- three times now")
        self.on()
        self.post("flow", do="set", words=True, wait=1)
        self.assertEqual(Stream.objects.get().wait, 3)
        self.post("save", path="app.py", text="def price(n):\n    return n * 3\n")
        self.assertEqual(self.quiet()["rows"][0]["text"], "Raise the price")


class InAContainer(Base):
    """The same with a real git in a real clone; only the container around it is missing."""
    def setUp(self):
        super().setUp()
        self.d = self.desk()
        self.d.light = False
        self.d.save()
        self.top = F.root(self.d)
        shutil.rmtree(self.top)
        subprocess.run(["git", "clone", "-q", str(G.path(self.r)), str(self.top)], check=True)
        for k, v in (("user.name", "Binta"), ("user.email", "b@example.com")):
            subprocess.run(["git", "config", k, v], cwd=self.top, check=True)
        self.lines = []

        def run(d, line, seconds=120, limit=0, tool=""):
            self.lines.append(line)
            p = subprocess.run(["bash", "-c", line], cwd=self.top, capture_output=True, text=True)
            return {"rc": p.returncode, "out": p.stdout + p.stderr, "late": False}
        for p in (mock.patch.object(F, "boxed", lambda d: True), mock.patch.object(F, "sync", lambda d: {}), mock.patch.object(F, "run", run)):
            p.start()
            self.addCleanup(p.stop)
        self.s = Stream.objects.create(desk=self.d, on=True)

    def put(self, path, text):
        (self.top / path).write_text(text)
        flow.touch(self.d)

    def go(self):
        self.s.refresh_from_db()
        flow.go(self.s)
        self.s.refresh_from_db()
        return self.s.state

    def test_send_and_somebody_was_faster(self):
        self.put("app.py", "x = 1\n")
        self.assertEqual(self.go(), "sent", self.s.why)
        self.assertEqual(G.blob(self.r, "main", "app.py")[0], b"x = 1\n")
        G.commit_files(self.r, "main", {"README.md": b"# theirs\n"}, "theirs", "x")
        self.put("app.py", "x = 2\n")
        self.assertEqual(self.go(), "sent", self.s.why)
        self.assertEqual((G.blob(self.r, "main", "app.py")[0], G.blob(self.r, "main", "README.md")[0]), (b"x = 2\n", b"# theirs\n"))

    def test_a_clash_is_said(self):
        G.commit_files(self.r, "main", {"app.py": b"x = 'theirs'\n"}, "theirs", "x")
        self.put("app.py", "x = 'mine'\n")
        self.assertEqual((self.go(), self.s.kind), ("held", "clash"))
        self.assertEqual(G.blob(self.r, "main", "app.py")[0], b"x = 'theirs'\n")

    def test_tests_first(self):
        self.s.gate = "grep -q good app.py"
        self.s.save()
        was = G.resolve(self.r, "main")
        self.put("app.py", "x = 'bad'\n")
        self.assertEqual((self.go(), self.s.kind, G.resolve(self.r, "main")), ("held", "test", was))
        self.put("app.py", "x = 'good'\n")
        self.assertEqual(self.go(), "sent", self.s.why)

    def test_back(self):
        self.put("app.py", "x = 1\n")
        self.go()
        flow.back(self.d, self.s, "Binta")
        self.assertIn(b"price", G.blob(self.r, "main", "app.py")[0])

    def test_asleep(self):
        self.put("app.py", "x = 1\n")
        with mock.patch.object(F, "run", lambda *a, **k: {"rc": 1, "out": "the workspace is not running", "late": False}):
            self.assertEqual((self.go(), self.s.kind), ("held", "sleep"))


class Whole(Base):
    def test_brackets(self):
        good = ["const a = {b: [1, (2)]};", "x = 'it(' + \"{\" // (\n/* { */", "const r = /[/(]\\(/g; f(r)", "`a ${b({c: `x${d}`})} (`", "return /\\{/.test(s)", "<p>Don't {x}</p>\nf()", "a = b / c; d = (e) / f", "if (x) { a = `\n${b}\n` }",
                "export default () => (\n  <Foo bar={{a: 1}} />\n)", "a{b:url(data:x;y)}"]
        for x in good:
            self.assertIsNone(whole.brackets(x), x)
        for x in ("function f() {\n  return (1;\n}", "f(", "a = `hello ${b}", "}", "/* never"):
            self.assertIsNotNone(whole.brackets(x), x)
        self.assertIsNone(whole.brackets("a{b:url(http://x/y)}\n@media(x){c{d:e}}", True, False))
        self.assertEqual(whole.brackets("\n\nfunction a() {\n")[0], 3)

    def test_this_projects_own_scripts_are_whole(self):
        from pathlib import Path

        from django.conf import settings
        rows = [p for p in Path(settings.BASE_DIR, "static").rglob("*.js") if "vendor" not in p.parts] + list(Path(settings.BASE_DIR, "templates").rglob("*.html"))
        self.assertGreater(len(rows), 100)
        bad = [(str(p), x) for p in rows if (x := whole.shape(p.name, p.read_text(errors="replace")))]
        self.assertEqual(bad, [])

    def test_pages(self):
        self.assertIsNone(whole.template("{% if a %}{% for x in y %}{% empty %}{% endfor %}{% else %}{% endif %}<script>1</script>"))
        for x in ("{% if a %}", "{% for a in b %}{% endif %}", "{% endif %}", "<script>", "<!-- x"):
            self.assertIsNotNone(whole.template(x), x)
        self.assertIsNotNone(whole.shape("a.py", "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> x\n"))


class Skills(Base):
    def setUp(self):
        super().setUp()
        self.d = self.desk()

    def turn(self, prompt="Add a price", *steps):
        return Turn.objects.create(desk=self.d, prompt=prompt, status="done", steps=list(steps) or [{"k": "write", "path": "app.py"}])

    def run_(self, line, rc=0, out=""):
        return {"k": "run", "line": line, "rc": rc, "out": out}

    def rows(self):
        return self.get("skills").json()["rows"]

    def test_from_work_to_a_skill_that_is_used(self):
        m = self.ai(SKILL)
        for _ in range(3):
            craft.after(self.turn())
        k = self.rows()[0]
        self.assertEqual((k["status"], k["title"], self.get("flow").json()["skills"]), ("new", "Add a price", 1))
        self.assertNotIn("add-a-price", craft.told(self.d))          # not before a person says yes
        self.assertEqual(self.post("skill", do="accept", id=k["id"]).json()["skill"]["status"], "on")
        m.answers[:] = ["Done, it is there."]
        self.post("ask", text="A new product with a price of 5, please", mode="ask")
        system, msgs = m.seen[-1]
        self.assertIn("skill:add-a-price", system)
        self.assertIn("prices are whole numbers", msgs[0]["content"])
        self.assertEqual((Skill.objects.get().uses, Turn.objects.first().steps[0]["k"]), (1, "skill"))

    def test_declined_is_not_asked_again(self):
        m = self.ai(SKILL)
        craft.learn(self.d)
        self.post("skill", do="decline", id=self.rows()[0]["id"])
        for text in (SKILL, SKILL.replace("add-a-price", "new-price")):
            m.answers[:] = [text]
            self.assertEqual(craft.learn(self.d), [])
        self.assertIn("never again", m.seen[-1][1][0]["content"])
        self.assertEqual([k["status"] for k in self.rows()], ["no"])
        self.assertEqual(craft.told(self.d), "")
        self.post("skill", do="on", id=self.rows()[0]["id"])         # you may change your mind
        self.assertIn("add-a-price", craft.told(self.d))

    def test_better_words_wait_for_a_yes_too(self):
        m = self.ai(SKILL)
        craft.learn(self.d)
        k = Skill.objects.get()
        self.post("skill", do="accept", id=str(k.pk))
        m.answers[:] = [SKILL.replace("whole numbers", "in dalasi")]
        craft.learn(self.d)
        new = Skill.objects.get(status="new")
        self.assertEqual(new.betters_id, k.pk)
        self.assertIn("whole numbers", craft.read(self.d, "add-a-price").text)
        self.post("skill", do="accept", id=str(new.pk))
        k.refresh_from_db()
        self.assertIn("dalasi", k.text)
        self.assertEqual(Skill.objects.count(), 1)
        self.post("skill", do="back", id=str(k.pk))
        self.assertIn("whole numbers", craft.read(self.d, "add-a-price").text)

    def test_easy_reads_one(self):
        Skill.objects.create(repo=self.r, slug="deploy", title="Deploy", when="It goes out.", text="Press the button twice.", status="on")
        Skill.objects.create(repo=self.r, slug="secret-idea", title="Idea", when="Never mind.", text="not accepted yet", status="new")
        m = self.ai('<ehs-read path="skill:deploy"/>', '<ehs-read path="skill:secret-idea"/>', "All good.")
        self.post("ask", text="hello there", mode="ask")
        self.assertIn("Press the button twice.", str(m.seen[1][1]))
        self.assertNotIn("not accepted yet", str(m.seen))
        self.assertEqual(Skill.objects.get(slug="deploy").uses, 1)

    def test_without_an_ai(self):
        self.turn("x", self.run_("ls"), self.run_("python manage.py test", 1, "no such table: shop"), self.run_("python manage.py migrate"), self.run_("python manage.py test"))
        with mock.patch("apps.ide.mind.engine", lambda *a, **k: (None, "", "off")):
            k = craft.learn(self.d)[0]
        self.assertIn("`python manage.py test`", k.text)
        self.assertIn("no such table: shop", k.text)
        self.assertNotIn("`ls`", k.text)
        self.assertEqual(k.source, "facts")

    def test_no_passwords_and_no_nonsense(self):
        self.ai(SKILL.replace("whole numbers", 'whole. API_KEY = "sk_live_' + "9a8b7c6d5e4f3a2b1c0d9e8f" + '"'), "NOTHING", '<skill name="x" title="" when="">a</skill>')
        for _ in range(3):
            craft.learn(self.d)
        for k in Skill.objects.all():
            self.assertNotIn("9a8b7c6d", k.text)

    def test_your_own_and_as_a_file(self):
        self.assertEqual(self.post("skill", do="make", title="", when="", text="x").status_code, 400)
        k = self.post("skill", do="make", title="Our colours", when="A page gets colours.", text="Green and cream.").json()["skill"]
        self.assertEqual((k["status"], k["slug"]), ("on", "our-colours"))
        p = self.post("skill", do="file", id=k["id"]).json()["path"]
        self.assertIn("name: our-colours", self.get("file", path=p).json()["text"])
        self.assertEqual(self.post("skill", do="box", id=k["id"]).status_code, 400)
        self.client.force_login(self.person("awa", "admin"))
        from apps.ai.models import AiSkill
        self.assertEqual(self.post("skill", do="box", id=k["id"]).status_code, 200)
        self.assertIn("Green and cream.", AiSkill.objects.get().instructions)

    def test_another_project_does_not_see_it(self):
        from apps.forge.models import Repo
        o = Repo(name="other", default_branch="main")
        G.init(o)
        o.save()
        k = Skill.objects.create(repo=o, slug="x-y", title="T", when="W", text="t", status="new")
        self.assertEqual(self.post("skill", do="accept", id=str(k.pk)).status_code, 404)
        self.assertEqual(self.rows(), [])

    def test_switched_off(self):
        m = self.ai(SKILL)
        self.post("skill", do="auto", on=False)
        for _ in range(5):
            craft.after(self.turn())
        self.assertEqual((m.seen, Desk.objects.get().points), ([], 5))
        self.assertIsNotNone(B)
