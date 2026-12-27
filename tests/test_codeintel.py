"""Code security: the finders on small programs, the comparison between two looks, the careful break-in, repairs, report, pages."""
import json
import textwrap
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from apps.codeintel import tasks
from apps.codeintel.models import CodeScan, CodeSettings, Finding
from apps.codeintel.services import deps, fixes, probe, pycode, report, rules, scan, textcode, understand
from apps.core.models import Module
from apps.forge.models import MergeRequest, Repo
from apps.forge.services import git as G
from apps.monitoring.models import Alert


def d(s):
    return textwrap.dedent(s).lstrip("\n")


def py(**files):
    return pycode.Project({k.replace("__", "/") + ".py": d(v) for k, v in files.items()}).run()


def names(rows, sure=None):
    return sorted(r["rule"] for r in rows if sure is None or r["sure"] == sure)


class PythonTests(SimpleTestCase):
    def test_sql_from_a_visitor_is_followed_to_the_database(self):
        rows = py(views='''
            def find(request):
                q = request.GET.get("q")
                sql = "SELECT * FROM shop WHERE name = '%s'" % q
                cursor.execute(sql)
        ''')
        self.assertEqual(names(rows), ["sql"])
        r = rows[0]
        self.assertEqual((r["level"], r["area"], r["cwe"], r["line"], r["fn"]), ("critical", "A03", 89, 4, "find"))
        self.assertEqual([s["line"] for s in r["flow"]], [2, 3, 4])

    def test_through_functions_and_files(self):
        rows = py(shop__views='''
            from .store import look_up
            def page(request):
                return look_up(request.POST["name"])
        ''', shop__store='''
            import os
            def clean_up(p):
                os.system("rm " + p)
            def look_up(name):
                clean_up(name)
        ''')
        self.assertEqual([(r["rule"], r["path"]) for r in rows], [("cmd", "shop/store.py")])
        self.assertEqual({s["path"] for s in rows[0]["flow"]}, {"shop/views.py", "shop/store.py"})

    def test_what_is_made_harmless_is_left_alone(self):
        rows = py(views='''
            import os, subprocess
            def a(request, pk):
                n = int(request.GET["n"])
                cursor.execute(f"SELECT * FROM t LIMIT {n}")
                cursor.execute("SELECT * FROM t WHERE a = %s", [request.GET["a"]])
                subprocess.run(["ls", request.GET["d"]])
                open(os.path.join("/data", os.path.basename(request.GET["f"])))
                nxt = request.GET.get("next")
                if not url_has_allowed_host_and_scheme(nxt, {request.get_host()}):
                    nxt = "/"
                return redirect(nxt)
            def b(request):
                kind = request.GET["kind"]
                if kind not in ("a", "b"):
                    return None
                cursor.execute(f"SELECT * FROM {kind}")
                return redirect("/shop/" + request.GET["x"])
        ''')
        self.assertEqual(rows, [])

    def test_a_record_from_the_database_is_not_what_was_sent(self):
        self.assertEqual(py(views='def a(request):\n    s = Shop.objects.get(pk=request.GET["s"])\n    return open(s.folder)\n'), [])

    def test_a_looked_at_value_counts_half(self):
        rows = py(views='''
            def a(request):
                f = request.GET["f"]
                if len(f) > 3 and valid(f):
                    return open(f)
        ''')
        self.assertEqual([(r["rule"], r["level"], r["sure"]) for r in rows], [("path", "medium", "maybe")])
        self.assertIn("checks the value", rows[0]["why"])

    def test_the_other_sinks(self):
        rows = py(views='''
            import pickle, yaml, requests
            def a(request):
                pickle.loads(request.body)
                eval(request.GET["x"])
                requests.get(request.GET["url"])
                mark_safe("<b>" + request.GET["name"])
                yaml.load(request.body, Loader=yaml.Loader)
                redirect(request.GET["to"])
                User.objects.create(**request.POST.dict())
                render_template_string(request.args["t"])
                requests.get("https://api.example.com/x/" + request.GET["id"])
        ''')
        self.assertEqual(names(rows), ["code", "deserial", "mass", "redirect", "ssrf", "ssti", "xss", "yaml"])

    def test_a_form_of_ones_own_page_is_not_a_false_link(self):
        rows = py(views='def a(request):\n    return redirect(request.POST.get("next") or "/")\n')
        self.assertEqual([(r["rule"], r["level"], r["sure"]) for r in rows], [("redirect", "low", "maybe")])

    def test_flask_parameters_come_from_outside(self):
        rows = py(app='''
            @app.route("/f/<name>/<int:n>")
            def f(name, n):
                open("/x/" + str(n))
                return open("/data/" + name)
        ''')
        self.assertEqual([(r["rule"], r["line"]) for r in rows], [("path", 4)])

    def test_weak_secrets_and_certificates(self):
        rows = py(a='''
            import random, hashlib, requests
            reset_token = "".join(random.choice("abc") for _ in range(9))
            colour = random.choice(["red", "blue"])
            hashlib.md5(password.encode())
            hashlib.md5(open_file)
            requests.post("https://pay.example.com", verify=False)
        ''')
        self.assertEqual(names(rows), ["hash", "random", "tls"])

    def test_broken_files_do_not_stop_the_others(self):
        p = pycode.Project({"a.py": "def x(:\n", "b.py": "eval(input())\nx = eval(y)\n"})
        self.assertEqual(p.broken, ["a.py"])
        self.assertTrue(p.run())

    def test_settings(self):
        rows = pycode.settings(pycode.Module("shop/settings.py", d('''
            DEBUG = True
            ALLOWED_HOSTS = ["*"]
            CORS_ALLOW_ALL_ORIGINS = True
            CORS_ALLOW_CREDENTIALS = True
            INSTALLED_APPS = ["rest_framework"]
            MIDDLEWARE = ["django.middleware.common.CommonMiddleware"]
        ''')))
        self.assertEqual(names(rows), ["api-open", "cors", "csrf", "debug", "hosts"])
        self.assertEqual({r["rule"]: r["level"] for r in rows}["cors"], "high")
        self.assertEqual(pycode.settings(pycode.Module("shop/settings.py", 'DEBUG = os.environ.get("DEBUG") == "1"\n')), [])


APP = {"shop/settings.py": 'INSTALLED_APPS = ["django.contrib.admin", "orders"]\nROOT_URLCONF = "shop.urls"\nDEBUG = True\n', "shop/urls.py": 'from django.urls import include, path\nurlpatterns = [path("orders/", include("orders.urls"))]\n',
       "orders/urls.py": d('''
            from django.contrib.auth.decorators import login_required
            from django.urls import path
            from . import views
            urlpatterns = [path("<int:pk>/delete/", views.order_delete), path("<int:pk>/edit/", login_required(views.order_edit)), path("add/", views.order_add), path("box/", views.box_sync)]
        '''), "orders/views.py": d('''
            """Orders: people order bread here."""
            from .models import Order
            from .auth import box_only
            def order_delete(request, pk):
                Order.objects.get(pk=pk).delete()
            def order_edit(request, pk):
                o = Order.objects.get(pk=pk)
                o.save()
            @staff_member_required
            def order_add(request):
                Order.objects.create()
            def box_sync(request):
                if not box_only(request):
                    return None
                Order.objects.get(pk=1).delete()
        '''), "orders/auth.py": 'def box_only(request):\n    return compare_digest(request.headers["X-Key"], KEY)\n',
       "orders/models.py": d('''
            from django.db import models
            class Customer(models.Model):
                phone = models.CharField(max_length=20)
                email = models.EmailField()
            class Order(models.Model):
                """One order"""
                customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
        ''')}


class DoorTests(SimpleTestCase):
    def look(self, files=APP, **kw):
        return scan.analyse({p: t for p, t in files.items() if p.endswith(".py")}, {p: t for p, t in files.items() if not p.endswith(".py")}, {p: t.count("\n") + 1 for p, t in files.items()}, online=False, **kw)

    def test_who_may_change_what(self):
        rows, data, looked = self.look()
        self.assertEqual([(r["rule"], r["fn"]) for r in rows if r["area"] == "A01"], [("open-write", "order_delete"), ("owner", "order_edit")])
        by = {r["url"]: r for r in data["routes"]}
        self.assertEqual({u: bool(r["guarded"]) for u, r in by.items()}, {"/orders/<int:pk>/delete/": False, "/orders/<int:pk>/edit/": True, "/orders/add/": True, "/orders/box/": True})
        self.assertEqual(looked, {"code"})

    def test_an_own_middleware_guards_everything(self):
        files = {**APP, "shop/settings.py": APP["shop/settings.py"] + 'MIDDLEWARE = ["shop.gate.GateMiddleware", "django.middleware.csrf.CsrfViewMiddleware"]\n',
                 "shop/gate.py": "class GateMiddleware:\n    def __call__(self, request):\n        if not request.user.is_authenticated:\n            return redirect('/login/')\n"}
        self.assertNotIn("open-write", names(self.look(files)[0]))

    def test_what_it_does_and_why(self):
        log = understand.history("\x01aaaaaaaaaaaa\x022026-02-03\x02Let customers cancel an order themselves\n\norders/views.py\n\x01bbbbbbbbbbbb\x022026-01-02\x02hotfix\n\norders/models.py\n")
        files = {**APP, "README.md": "# Shop\n\nSells bread to people in the neighbourhood, every morning.\n"}
        _r, data, _l = self.look(files, history=log)
        story = " ".join(understand.story("shop", data, [("Python", 9)]))
        for say in ("shop is a web app written in Python with Django. Sells bread", "delete order", "2 kinds of records", "phone numbers, e-mail addresses", "4 addresses; 1 of them open"):
            self.assertIn(say, story)
        part = data["parts"][0]
        self.assertEqual((part["key"], part["doors"], part["open"], part["models"]), ("orders", 4, 1, ["Customer", "Order"]))
        self.assertEqual([w["text"] for w in part["why"]], ["Let customers cancel an order themselves"])
        self.assertEqual({f["path"]: f["says"] for f in data["files"]}["orders/views.py"], "Orders: people order bread here.")


class OtherLanguageTests(SimpleTestCase):
    def rules(self, path, text, django=False):
        return names(textcode.look(path, d(text), django))

    def test_javascript(self):
        self.assertEqual(self.rules("web/a.js", '''
            const name = new URLSearchParams(location.search).get("name");
            box.innerHTML = "<b>" + name + "</b>";
            box.innerHTML = "<b>" + esc(name) + "</b>";
            box.textContent = name;
        '''), ["xss"])
        self.assertEqual(self.rules("server.js", '''
            const express = require("express"); const cp = require("child_process");
            app.get("/x", (req, res) => {
              const id = req.query.id;
              db.query(`SELECT * FROM t WHERE id = ${id}`);
              db.query("SELECT * FROM t WHERE id = ?", [id]);
              cp.exec("ls " + req.query.dir);
              res.sendFile(req.params.file);
              res.redirect(req.query.next);
            });
        '''), ["cmd", "path", "redirect", "sql"])

    def test_php(self):
        self.assertEqual(self.rules("a.php", '''
            <?php
            $id = $_GET["id"];
            mysqli_query($db, "SELECT * FROM t WHERE id = $id");
            echo $_GET["name"];
            echo htmlspecialchars($_GET["name"]);
            $h = md5($_POST["password"]);
        '''), ["hash", "sql", "xss"])

    def test_templates(self):
        rows = textcode.look("t/a.html", d('''
            {% load x %}<p>{{ text|safe }}</p>
            <form method="post"><input></form>
            <form method="post">{% csrf_token %}</form>
            <form method="get"></form>
            <script>
            el.innerHTML = location.hash;
            </script>
        '''), True)
        self.assertEqual([(r["rule"], r["line"]) for r in rows], [("safe", 1), ("csrf-form", 2), ("xss", 6)])

    def test_docker(self):
        self.assertEqual(self.rules("docker-compose.yml", '''
            services:
              web:
                privileged: true
                volumes: ["/var/run/docker.sock:/var/run/docker.sock"]
              db:
                image: postgres:16
                ports: ["5432:5432"]
              cache:
                image: redis:7
                ports: ["127.0.0.1:6379:6379"]
        '''), ["db-port", "docker-priv", "docker-sock"])
        self.assertEqual(self.rules("Dockerfile", 'FROM python\nCMD ["x"]\n'), ["docker-root"])
        self.assertEqual(self.rules("Dockerfile", 'FROM python\nUSER app\nCMD ["x"]\n'), [])


class LibraryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_lock_files(self):
        self.assertEqual(deps.read("requirements.txt", "Django==4.2.1  # web\nrequests>=2\n-r x.txt\nuvicorn[standard]==0.3\n"), [("PyPI", "Django", "4.2.1", 1), ("PyPI", "requests", "", 2), ("PyPI", "uvicorn", "0.3", 4)])
        lock = json.dumps({"packages": {"": {"name": "x"}, "node_modules/lodash": {"version": "4.17.1"}, "node_modules/a/node_modules/@b/c": {"version": "1.0.0"}}})
        self.assertEqual([x[:3] for x in deps.read("web/package-lock.json", lock)], [("npm", "lodash", "4.17.1"), ("npm", "@b/c", "1.0.0")])
        self.assertEqual([x[:3] for x in deps.read("go.mod", "module x\nrequire (\n\tgithub.com/a/b v1.2.3\n)\n")], [("Go", "github.com/a/b", "1.2.3")])
        self.assertEqual([x[:3] for x in deps.read("pubspec.lock", 'packages:\n  http:\n    dependency: "direct main"\n    version: "0.13.1"\n')], [("Pub", "http", "0.13.1")])

    def osv(self, method, url, **kw):
        self.asked.append((method, url, kw))
        r = requests.Response()
        r.status_code = 200
        vuln = {"id": "GHSA-x", "aliases": ["CVE-2024-0001"], "summary": "SQL injection in the ORM", "database_specific": {"severity": "CRITICAL"},
                "affected": [{"package": {"name": "django"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.2.9"}, {"fixed": "4.2.10"}]}]}]}
        body = {"results": [{"vulns": [{"id": "GHSA-x"}, {"id": "PYSEC-y"}]}, {}]} if url.endswith("querybatch") else vuln if url.endswith("GHSA-x") else {**vuln, "id": "PYSEC-y"}
        r._content = json.dumps(body).encode()
        return r

    def test_known_holes(self):
        self.asked = []
        files = {"requirements.txt": "Django==4.2.1\nrequests==2.31.0\nfree\n"}
        with mock.patch("requests.request", self.osv):
            rows, info = deps.look(files)
            again, _i = deps.look(files)
        self.assertEqual([(r["title"], r["level"], r["path"], r["line"]) for r in rows], [("Django 4.2.1 has 1 known hole", "critical", "requirements.txt", 1)])      # one hole under two names
        self.assertIn("4.2.10", rows[0]["how"])
        self.assertIn("CVE-2024-0001", rows[0]["why"])
        self.assertEqual((info["libs"], info["open"], info["bad"]), (3, 1, 1))
        self.assertEqual(len(again), 1)
        self.assertEqual(len(self.asked), 3)                     # the second time from memory
        self.assertEqual(self.asked[0][2]["json"], {"queries": [{"package": {"ecosystem": "PyPI", "name": "Django"}, "version": "4.2.1"}, {"package": {"ecosystem": "PyPI", "name": "requests"}, "version": "2.31.0"}]})

    def test_no_internet_is_no_all_clear(self):
        with mock.patch("requests.request", side_effect=requests.ConnectionError):
            rows, info = deps.look({"requirements.txt": "Django==4.2.1\n"})
        self.assertIsNone(rows)
        self.assertIn("could not be reached", info["say"])

    def test_switched_off_asks_nobody(self):
        with mock.patch("requests.request", side_effect=AssertionError):
            self.assertEqual(deps.look({"requirements.txt": "Django==4.2.1\n"}, online=False)[0], [])


class ScoreTests(SimpleTestCase):
    def test_score(self):
        self.assertEqual(rules.score([]), (100, "A"))
        self.assertEqual(rules.score([{"level": "critical", "sure": "sure"}])[1], "F")
        self.assertEqual(rules.score([{"level": "high", "sure": "sure"}])[1], "C")
        self.assertEqual(rules.score([{"level": "low", "sure": "maybe"}] * 9)[1], "A")

    def test_passwords_next_to_a_finding_are_covered(self):
        self.assertNotIn("made-up", scan.mask('DB_PASSWORD = "made-up-1"; x("postgres://a:made-up-2@db/x", api_key="made-up-3"); os.environ["SECRET_KEY"] = "made-up-4"'))
        self.assertIn('name = "shop"', scan.mask('name = "shop"'))


BAD = {"views.py": d('''
        import yaml
        def show(request):
            q = request.GET["q"]
            cursor.execute("SELECT * FROM t WHERE a = '" + q + "'")
        def load(request):
            return yaml.load(open("conf.yml"))
     '''), "settings.py": '"""Settings"""\nDB_PASSWORD = "made-up-pw"\nDEBUG = True\nINSTALLED_APPS = []\n', "templates/a.html": '{% block x %}<form method="post">\n<input></form>{% endblock %}\n'}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("forge", "codeintel"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        cache.clear()
        self.r = Repo.objects.create(name="shop")
        G.init(self.r)
        self.addCleanup(G.delete, self.r)
        s = CodeSettings.get()
        s.online = False
        s.save()

    def push(self, files, msg="Add things"):
        return G.commit_files(self.r, "main", {p: t.encode() if t is not None else None for p, t in files.items()}, msg, "awa")

    def user(self, role="superadmin", name="awa"):
        u = get_user_model().objects.create_user(name, password="made-up-pw-1", is_superuser=role == "superadmin", is_staff=role == "superadmin")
        if role != "superadmin":
            from apps.core.models import UserProfile
            UserProfile.objects.update_or_create(user=u, defaults={"role": role})
        self.client.force_login(u)
        return u


class ScanTests(Base):
    def test_two_looks(self):
        self.push(BAD, "Search for customers")
        sc = scan.run(self.r)
        self.assertEqual((sc.status, sc.grade, sc.fixed), ("done", "F", 0))
        f = Finding.objects.get(rule="sql")
        self.assertEqual((f.path, f.line, f.status, f.since["text"], f.since["who"]), ("views.py", 4, "open", "Search for customers", "awa"))
        a = Alert.objects.get(source="codesec")
        self.assertEqual(a.level, "critical")
        self.assertIn("The first look at shop", a.title)
        # moved down three lines, and one is repaired
        self.push({"views.py": "# one\n# two\n# three\n" + BAD["views.py"].replace("yaml.load", "yaml.safe_load")})
        sc = scan.run(self.r)
        self.assertEqual((sc.new, sc.fixed), (0, 1))
        f.refresh_from_db()
        self.assertEqual((f.line, f.status), (7, "open"))
        self.assertEqual(Finding.objects.get(rule="yaml").status, "fixed")
        self.assertEqual(Alert.objects.filter(source="codesec").count(), 1)          # nothing new, nobody is told
        self.assertEqual(CodeScan.objects.filter(repo=self.r).exclude(data={}).count(), 1)
        # it comes back
        self.push({"views.py": BAD["views.py"]}, "Go back")
        self.assertEqual(scan.run(self.r).new, 1)
        self.assertEqual(Finding.objects.get(rule="yaml").status, "open")

    def test_accepted_stays_accepted(self):
        self.push(BAD)
        scan.run(self.r)
        Finding.objects.filter(rule="sql").update(status="ignored", reason="demo")
        sc = scan.run(self.r)
        self.assertEqual(Finding.objects.get(rule="sql").status, "ignored")
        self.assertEqual(sc.counts["critical"], 0)

    def test_no_internet_keeps_the_library_findings(self):
        self.push({"requirements.txt": "Django==4.2.1\n"})
        s = CodeSettings.get()
        s.online = True
        s.save()
        Finding.objects.create(repo=self.r, fp="x", source="library", rule="dep", level="high", area="A06", title="Django 4.2.1 has 1 known hole", path="requirements.txt")
        with mock.patch("requests.request", side_effect=requests.ConnectionError):
            scan.run(self.r)
        self.assertEqual(Finding.objects.get(fp="x").status, "open")

    def test_the_known_secrets_come_in_without_their_value(self):
        self.push(BAD)
        Repo.objects.filter(pk=self.r.pk).update(leaks={"at": "2026-12-27T00:00:00+00:00", "rows": [{"id": "1", "fp": "a", "path": "settings.py", "line": 2, "sure": True, "what": "database password", "env": "DB_PASSWORD", "how": "code"}]})
        self.r.refresh_from_db()
        scan.run(self.r)
        self.assertEqual(Finding.objects.get(source="secret").title, "A database password in the code")
        self.assertNotIn("made-up-pw", json.dumps(list(Finding.objects.values("code", "flow", "why")), default=str) + json.dumps([s.data for s in CodeScan.objects.all()]))

    def test_after_a_push_only_when_main_moved(self):
        self.push(BAD)
        self.assertEqual(tasks.after_push(str(self.r.pk)), "done")
        self.assertIsNone(tasks.after_push(str(self.r.pk)))
        s = CodeSettings.get()
        s.on_push = False
        s.save()
        self.push({"b.py": "x = 1\n"})
        self.assertIsNone(tasks.after_push(str(self.r.pk)))

    def test_the_round_takes_one_that_was_never_looked_at(self):
        from django.utils import timezone
        self.push(BAD)
        Repo.objects.filter(pk=self.r.pk).update(last_push=timezone.now())
        self.assertEqual(tasks.round(), "shop")
        self.assertIsNone(tasks.round())

    def test_an_empty_project(self):
        self.assertIsNone(scan.run(self.r))


class FixTests(Base):
    def test_repairs_come_as_a_merge_request(self):
        head = self.push(BAD)
        scan.run(self.r)
        mr, done, left = fixes.make(self.r, list(Finding.objects.filter(status="open")), "awa")
        self.assertEqual((sorted(f.rule for f in done), left), (["csrf-form", "debug", "yaml"], []))
        self.assertEqual(G.resolve(self.r, "main"), head)        # main stays as it is
        self.assertEqual(MergeRequest.objects.get().source, mr.source)
        get = lambda p: G.blob(self.r, mr.source, p)[0].decode()  # noqa: E731
        self.assertIn('yaml.safe_load(open("conf.yml"))', get("views.py"))
        self.assertEqual(get("settings.py"), '"""Settings"""\nimport os\nDB_PASSWORD = "made-up-pw"\nDEBUG = os.environ.get("DEBUG", "") == "1"\nINSTALLED_APPS = []\n')
        self.assertIn('<form method="post">{% csrf_token %}', get("templates/a.html"))
        self.assertIn("DEBUG=1", mr.description)

    def test_a_repair_that_does_not_work_is_not_made(self):
        self.assertIsNone(fixes.one("a.py", "x = 1\n", "yaml", 1))
        self.assertIsNone(fixes.one("a.py", "x = 1\n", "yaml", 99))
        self.assertEqual(fixes.one("a.py", 'import requests\nrequests.get(\n    u,\n    timeout=3, verify=False)\n', "tls", 2), 'import requests\nrequests.get(\n    u,\n    timeout=3)\n')


class Shop:
    """A small app with doors left open; keeps what was asked."""
    def __init__(self, good=False):
        self.good, self.asked = good, []

    def __call__(self, url, headers):
        from html import escape
        from urllib.parse import parse_qs, urlsplit
        u, h = urlsplit(url), {"Content-Type": "text/html"}
        self.asked.append((u.path, headers))
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        esc = escape if self.good else (lambda s: s)
        if headers["Host"] not in ("shop.apps.lan", "ehs-check.invalid"):
            return 400, h, b"", []
        if self.good:
            h.update({"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'", "X-Content-Type-Options": "nosniff"})
        if u.path == "/":
            link = f"https://{headers['Host']}/about" if not self.good else "/about"
            return 200, h, f'<a href="{link}">x</a><a href="/find?q=a">f</a><a href="/staff/">s</a><a href="/logout">o</a><a href="/orders/1/delete/">d</a><a href="https://other.example.com/">o</a><img src="/media/a.png">'.encode(), [("sessionid", {"HttpOnly": None} if self.good else {}, False)]
        if u.path == "/find":
            v = q.get("q", "")
            if "'" in v and not self.good:
                return 500, h, b'near "x": syntax error', []
            return 200, h, f"<p>You looked for {esc(v)}</p>".encode(), []
        if u.path == "/staff/":
            return (302, {"Location": "/login/?next=/staff/"}, b"", []) if self.good else (200, h, b"all customers", [])
        if u.path == "/login/":
            return 200, h, b'<form><input type="password"></form>', []
        if u.path == "/.env" and not self.good:
            return 200, {"Content-Type": "text/plain"}, b"DB_PASSWORD=made-up-pw\n", []
        if u.path == "/media/" and not self.good:
            return 200, h, b"<title>Index of /media/</title>", []
        return 404, h, b"no" if self.good else b"You're seeing this error because you have <code>DEBUG = True</code>", []


class ProbeTests(SimpleTestCase):
    def go(self, shop, routes=()):
        with mock.patch("time.sleep"):
            return probe.look(20001, "shop.apps.lan", routes, get=shop)

    def test_open_doors_are_found(self):
        shop = Shop()
        rows, tests, n = self.go(shop)
        self.assertEqual(sorted({r["rule"] for r in rows}), ["live-cookie", "live-debug", "live-file", "live-headers", "live-host", "live-list", "live-open", "live-sql"])
        self.assertNotIn("made-up-pw", json.dumps(rows) + json.dumps(tests))
        self.assertEqual(len(shop.asked), n)
        asked = {p for p, _h in shop.asked}
        self.assertFalse(asked & {"/logout", "/orders/1/delete/"})
        shop = Shop()
        self.go(shop, [{"url": "/find", "writes": True, "how": ""}, {"url": "/hello/", "writes": False, "how": ""}])      # the code says: changes data
        asked = {p for p, _h in shop.asked}
        self.assertNotIn("/find", asked)
        self.assertIn("/hello/", asked)

    def test_a_field_that_repeats_html(self):
        class Echo(Shop):
            def __call__(self, url, headers):
                from urllib.parse import parse_qs, urlsplit
                if "/find" in url:
                    return 200, {"Content-Type": "text/html"}, parse_qs(urlsplit(url).query).get("q", [""])[0].encode(), []
                return super().__call__(url, headers)
        self.assertIn("live-xss", {r["rule"] for r in self.go(Echo())[0]})

    def test_a_good_app_holds(self):
        rows, tests, _n = self.go(Shop(good=True))
        self.assertEqual(rows, [])
        self.assertTrue(all(t["ok"] for t in tests))

    def test_never_leaves_the_app(self):
        shop = Shop()
        v = probe.Visitor(20001, "shop.apps.lan", shop)
        for p in ("https://other.example.com/", "//other.example.com/x", "http://127.0.0.1:200010/"):
            self.assertIsNone(v.get(p))
        self.assertEqual(shop.asked, [])

    def test_stops_at_the_limit(self):
        with mock.patch.object(probe, "LIMIT", 10):
            _r, tests, n = self.go(Shop())
        self.assertEqual(n, 10)
        self.assertEqual(tests[-1]["name"], "Stopped at the limit")

    def test_an_app_that_is_off(self):
        def off(url, headers):
            raise requests.ConnectionError
        with self.assertRaises(ConnectionError):
            self.go(off)


class PageTests(Base):
    def test_pages(self):
        self.push(BAD)
        self.user()
        self.assertContains(self.client.get("/codesec/"), "shop")
        scan.run(self.r)
        r = self.client.get("/codesec/shop/")
        self.assertContains(r, "ciData")
        f = Finding.objects.get(rule="sql")
        x = self.client.get(f"/codesec/shop/f/{f.pk}/lines.json").json()
        self.assertEqual((x["hit"], x["lines"][3]["t"]), (4, "    cursor.execute(\"SELECT * FROM t WHERE a = '\" + q + \"'\")"))
        dbg = Finding.objects.get(rule="debug")
        self.assertNotContains(self.client.get(f"/codesec/shop/f/{dbg.pk}/lines.json"), "made-up-pw")
        self.assertEqual(self.client.get(f"/codesec/shop/f/{f.pk}/lines.json?path=settings.py").json(), {"lines": []})
        self.assertContains(self.client.get("/forge/r/shop/"), "/codesec/shop/")
        self.assertEqual(self.client.get("/codesec/nothing/").status_code, 404)

    def test_text_from_the_code_cannot_leave_the_data_block(self):
        self.push({"a.py": 'def a(request):\n    eval(request.GET["</script><script>alert(1)</script>"])\n'})
        self.user()
        scan.run(self.r)
        self.assertNotContains(self.client.get("/codesec/shop/"), "<script>alert(1)")

    def test_accept_needs_a_reason(self):
        self.push(BAD)
        self.user()
        scan.run(self.r)
        f = Finding.objects.get(rule="sql")
        self.client.post("/codesec/shop/", {"a": "ignore", "id": f.pk, "reason": " "})
        f.refresh_from_db()
        self.assertEqual(f.status, "open")
        self.client.post("/codesec/shop/", {"a": "ignore", "id": f.pk, "reason": "A demo"})
        f.refresh_from_db()
        self.assertEqual((f.status, f.reason, f.decided_by), ("ignored", "A demo", "awa"))
        self.client.post("/codesec/shop/", {"a": "reopen", "id": f.pk})
        f.refresh_from_db()
        self.assertEqual(f.status, "open")

    def test_who_may(self):
        self.push(BAD)
        scan.run(self.r)
        self.user("viewer", "guest")
        self.assertEqual(self.client.get("/codesec/shop/").status_code, 200)
        self.assertEqual(self.client.post("/codesec/shop/", {"a": "look"}).status_code, 403)
        self.user("cashier", "till")
        self.assertIn(self.client.get("/codesec/shop/").status_code, (302, 403))

    def test_fix_button(self):
        self.push(BAD)
        self.user()
        scan.run(self.r)
        r = self.client.post("/codesec/shop/", {"a": "fix", "id": [str(f.pk) for f in Finding.objects.filter(rule="yaml")]})
        self.assertRedirects(r, "/forge/r/shop/#tab=mrs&n=1", fetch_redirect_response=False)

    def test_report(self):
        self.push({**BAD, "x.py": 'def x(request):\n    eval(request.GET["=1<b>&"])\n'})
        self.user()
        scan.run(self.r)
        Finding.objects.filter(rule="yaml").update(status="ignored", reason="=cmd()", decided_by="awa")
        r = self.client.get("/codesec/shop/report.pdf")
        self.assertEqual((r["Content-Type"], r.content[:5]), ("application/pdf", b"%PDF-"))
        t = self.client.get("/codesec/shop/report.csv").content.decode()
        self.assertIn("critical", t)
        self.assertIn("'=cmd()", t)

    def test_ai_gets_no_password_and_no_orders(self):
        from apps.ai.models import AiSettings
        self.push(BAD)
        self.user()
        scan.run(self.r)
        f = Finding.objects.get(rule="debug")
        with mock.patch("apps.ai.services.settings_ready", return_value=AiSettings.get()), mock.patch("apps.ai.llm.chat", return_value={"text": "<b>It is real.</b>", "usage": {"in": 5, "out": 6}}) as chat:
            r = self.client.post(f"/codesec/shop/f/{f.pk}/explain/")
        self.assertEqual(r.json(), {"text": "<b>It is real.</b>"})
        self.assertNotIn("made-up-pw", str(chat.call_args))
        f.refresh_from_db()
        self.assertEqual(f.ai, "<b>It is real.</b>")

    def test_break_in_only_on_an_app_of_this_project(self):
        from apps.docker.models import WebApp
        Module.objects.update_or_create(key="docker", defaults={"enabled": True})
        cache.clear()
        self.push(BAD)
        self.user()
        scan.run(self.r)
        mine = WebApp.objects.create(name="shop", title="Shop", host_port=20001, repo=self.r, status="running")
        other = WebApp.objects.create(name="other", title="Other", host_port=20002, status="running")
        with mock.patch("apps.codeintel.tasks.knock.delay") as go:
            self.client.post("/codesec/shop/", {"a": "knock", "app": other.pk})
            go.assert_not_called()
            self.client.post("/codesec/shop/", {"a": "knock", "app": mine.pk})
            go.assert_called_once()
        cache.clear()
        with mock.patch.object(probe.Visitor, "_net", lambda self, url, headers: Shop()(url, headers)), mock.patch("time.sleep"):
            self.assertEqual(tasks.knock(str(self.r.pk), str(mine.pk), "awa"), "done")
        self.assertIsNone(tasks.knock(str(self.r.pk), str(other.pk), "awa"))
        self.assertTrue(Finding.objects.filter(source="live", rule="live-file").exists())
        self.assertTrue(Finding.objects.filter(source="code", status="open").exists())     # a live look says nothing about the code
        self.assertEqual(report.pdf(self.r)[:5], b"%PDF-")
