"""EasyMove: web apps with copies on other boxes. Two real boxes (own networks, own Docker, a real PostgreSQL) were tried end
to end: copying, moving under load, pulling the plug on either side. These tests keep the rules that make that work."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from agent import docker as D
from agent import team as T
from agent.core import Agent, ShellRunner
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.docker.models import WebApp
from apps.docker.services import webapps
from apps.docker.services.engine import DockerError
from apps.team import copies, engine
from apps.team.models import AppCopy, Peer, TeamSettings

SPOOL = "a" * 8 + "-" + "b" * 24


class Files(SimpleTestCase):
    """The root side with real folders: what one box packs, the other lays down."""
    class Runner(ShellRunner):
        def __init__(self, root):
            self.root = root

        def run(self, cmd, **kw):
            if cmd[:3] == ["docker", "volume", "inspect"]:
                p = f"{self.root}/volumes/{cmd[-1]}/_data"
                return (0, p, "") if os.path.isdir(p) else (1, "", "no such volume")
            if cmd[:3] == ["docker", "volume", "create"]:
                os.makedirs(f"{self.root}/volumes/{cmd[-1]}/_data")
                return 0, "", ""
            raise AssertionError(cmd)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.at = tmp.name
        for d in ("team/out", "team/in"):
            os.makedirs(f"{self.at}/{d}")
        p = mock.patch.dict(os.environ, {"EHS_DATA_DIR": self.at})
        p.start()
        self.addCleanup(p.stop)
        self.a, self.b = (Agent(runner=self.Runner(f"{self.at}/{x}"), state_file=f"{self.at}/{x}.json") for x in "ab")
        self.src = Path(f"{self.at}/a/volumes/ehs-shop-data/_data")
        self.src.mkdir(parents=True)
        self.dst = Path(f"{self.at}/b/volumes/ehs-shop-data/_data")

    def sync(self):
        """One round, as the two boxes do it."""
        i, o = f"{self.at}/team/in/{SPOOL}", f"{self.at}/team/out/{SPOOL}"
        self.b.cmd_team_scan("shop", "data", SPOOL)
        os.replace(o, i)
        r = self.a.cmd_team_pack("shop", "data", SPOOL, SPOOL)
        os.replace(o, i)
        self.b.cmd_team_unpack("shop", "data", SPOOL)
        return r

    def test_only_what_changed_travels(self):
        (self.src / "media/deep").mkdir(parents=True)
        (self.src / "media/deep/a.txt").write_text("one")
        (self.src / "b.txt").write_text("two")
        os.chmod(self.src / "b.txt", 0o640)
        self.assertEqual(self.sync()["files"], 2)
        self.assertEqual((self.dst / "media/deep/a.txt").read_text(), "one")
        self.assertEqual(os.stat(self.dst / "b.txt").st_mode & 0o777, 0o640)
        r = self.sync()
        self.assertEqual((r["files"], r["gone"]), (0, 0))
        self.assertEqual(r["sig"], self.a.cmd_team_scan("shop", "data")["sig"])
        (self.src / "b.txt").write_text("three")
        (self.src / "media/deep/a.txt").unlink()
        self.assertNotEqual(r["sig"], self.a.cmd_team_scan("shop", "data")["sig"])
        r = self.sync()
        self.assertEqual((r["files"], r["gone"]), (1, 1))
        self.assertEqual((self.dst / "b.txt").read_text(), "three")
        self.assertFalse((self.dst / "media/deep/a.txt").exists())

    def test_sqlite_is_whole_while_it_is_written(self):
        db = sqlite3.connect(self.src / "db.sqlite3")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE t(x)")
        db.executemany("INSERT INTO t VALUES(?)", [(i,) for i in range(5000)])
        db.commit()
        self.assertTrue((self.src / "db.sqlite3-wal").exists())
        self.sync()
        self.assertEqual(sorted(os.listdir(self.dst)), ["db.sqlite3"])
        with sqlite3.connect(self.dst / "db.sqlite3") as c:
            self.assertEqual(c.execute("SELECT count(*) FROM t").fetchone()[0], 5000)
        c.close()
        self.assertEqual(self.sync()["files"], 0)
        time.sleep(0.02)
        db.execute("INSERT INTO t VALUES(1)")
        db.commit()
        self.assertEqual(self.sync()["files"], 1)
        db.close()

    def test_links_never_lead_out(self):
        out = Path(self.at) / "secret"
        out.mkdir()
        (out / "x").write_text("the box's own")
        (self.src / "way").symlink_to(out)
        (self.src / "leaf").symlink_to(out / "x")
        self.sync()
        self.assertTrue((self.dst / "way").is_symlink())
        # now the home has a real folder there: it must not be written through the link of before
        (self.src / "way").unlink()
        (self.src / "way").mkdir()
        (self.src / "way/x").write_text("from the app")
        self.sync()
        self.assertEqual((out / "x").read_text(), "the box's own")
        self.assertEqual((self.dst / "way/x").read_text(), "from the app")
        for bad in ("../x", "/etc/x", "a/../../x", "", "a//b"):
            with self.assertRaises(ValueError):
                T._inside(str(self.dst), bad)

    def test_names_are_checked(self):
        for bad in ("../../etc/passwd", "x", SPOOL + "/..", ""):
            with self.assertRaises(ValueError):
                self.a.cmd_team_pack("shop", "data", bad, SPOOL)
        with self.assertRaises(ValueError):
            self.a.cmd_team_scan("shop", "../x")

    def test_aside_keeps_one_earlier_set(self):
        (self.src / "f").write_text("1")
        self.a.cmd_team_aside("shop", ["data"])
        self.assertEqual(os.listdir(self.src), [])
        self.assertEqual((self.src.parent / "ehs-aside/f").read_text(), "1")


class Line(SimpleTestCase):
    """The private line between two boxes, for real, on this machine."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.at, self.procs = tmp.name, []
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in self.procs])

    def port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def box(self, name, port):
        d = Path(self.at) / name
        (d / "team").mkdir(parents=True)
        with override_settings(DATA_DIR=d):
            cert, text = copies.certificate()
            self.assertEqual(os.stat(cert).st_mode & 0o777, 0o600)
            self.assertNotIn("PRIVATE", text)
        return {"node": name * 32, "port": port, "bind": "127.0.0.1", "cert": cert, "outbox": str(d), "peers": {}, "exports": {}, "imports": {}, "_pem": text, "_at": d / "pipe.json"}

    def run_box(self, c):
        c["_at"].write_text(json.dumps({k: v for k, v in c.items() if k[0] != "_"}))
        self.procs.append(subprocess.Popen(self.prog(c)))

    def prog(self, c, *more):
        # as root (a container that runs the tests) it steps down first, as the program itself refuses root
        down = [] if os.geteuid() else ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups"]
        if down:
            subprocess.run(["chown", "-R", "65534:65534", self.at], check=True)
        return [*down, sys.executable, "-I", str(Path(settings.BASE_DIR) / "packaging/ehs-pipe"), str(c["_at"]), *more]

    def test_carries_what_is_allowed_and_nothing_else(self):
        echo = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(echo.close)

        def serve():
            while True:
                try:
                    c, _ = echo.accept()
                except OSError:
                    return
                with c:
                    c.sendall(b"hello " + c.recv(100))
        import threading
        threading.Thread(target=serve, daemon=True).start()
        pa, pb, door, shut, wrong = self.port(), self.port(), 30990, 30991, 30992
        a, b = self.box("a", pa), self.box("b", pb)
        a["peers"] = {b["node"]: {"key": "k" * 20, "host": "127.0.0.1", "port": pb, "cert": b["_pem"]}}
        b["peers"] = {a["node"]: {"key": "k" * 20, "host": "127.0.0.1", "port": pa, "cert": a["_pem"]}}
        to = f"127.0.0.1:{echo.getsockname()[1]}"
        a["exports"] = {"app/x": {"to": to, "nodes": [b["node"]]}, "in/x": {"to": to, "nodes": ["c" * 32]}}
        b["imports"] = {f"tcp:{door}": {"node": a["node"], "name": "app/x"}, f"tcp:{shut}": {"node": a["node"], "name": "in/x"}, f"tcp:{wrong}": {"node": a["node"], "name": "app/y"}}
        mine = "b" * 8 + "-" + "1" * 24
        (Path(a["outbox"]) / mine).write_bytes(b"z" * 3000000)
        (Path(a["outbox"]) / ("c" * 8 + "-" + "1" * 24)).write_bytes(b"not for b")
        self.run_box(a)
        self.run_box(b)

        def say(port):
            for _ in range(60):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                        s.sendall(b"you")
                        return s.recv(100)
                except ConnectionRefusedError:
                    time.sleep(0.1)
            return None
        self.assertEqual(say(door), b"hello you")
        self.assertEqual(say(shut), b"")
        self.assertEqual(say(wrong), b"")
        get = Path(self.at) / "got"
        self.assertEqual(subprocess.run(self.prog(b, "get", a["node"], f"file/{mine}", str(get)), timeout=20).returncode, 0)
        self.assertEqual(get.stat().st_size, 3000000)
        self.assertNotEqual(subprocess.run(self.prog(b, "get", a["node"], f"file/{'c' * 8}-{'1' * 24}", str(get) + "2"), timeout=20, stderr=subprocess.DEVNULL).returncode, 0)
        # another key, or another certificate than the one that was agreed: nothing
        b["peers"][a["node"]]["key"] = "other"
        b["_at"].write_text(json.dumps({k: v for k, v in b.items() if k[0] != "_"}))
        time.sleep(1)
        self.assertEqual(say(door), b"")
        b["peers"][a["node"]].update(key="k" * 20, cert=b["_pem"])
        b["_at"].write_text(json.dumps({k: v for k, v in b.items() if k[0] != "_"}))
        time.sleep(1)
        self.assertEqual(say(door), b"")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        copies._met.clear()
        for k in ("team", "docker"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        o = override_settings(DATA_DIR=Path(tmp.name))
        o.enable()
        self.addCleanup(o.disable)
        t = TeamSettings.get()
        t.mode, t.acting, t.name, t.node_id = "failover", True, "A", "a" * 32
        t.save()
        self.t = t
        self.p = self.peer("Box B", "b", 20)

    def peer(self, name, n, prio, **kw):
        p = Peer.objects.create(name=name, kind="member", node_id=n * 32, url=f"https://192.168.88.{prio}", status="online", last_seen=timezone.now(), priority=prio,
                                info={"pipe": {"port": 8092, "cert": "x"}}, **kw)
        p.key = "made-up-key"
        p.save()
        return p

    def app(self, **spec):
        parts = spec or {"db": {"image": "postgres:16", "env": {"POSTGRES_USER": "shop", "POSTGRES_PASSWORD": "made-up"}, "volumes": [{"name": "dbdata", "path": "/var/lib/postgresql/data"}]},
                         "cache": {"image": "redis:7"},
                         "web": {"image": "ghcr.io/x/shop:1", "port": 8000, "env": {"A": "b"}, "volumes": [{"name": "data", "path": "/data"}], "depends_on": ["db", "cache"]}}
        return WebApp.objects.create(name="shop", title="Shop", template="image", main="web", port=8000, host_port=20001, status="running", health="ok", spec={"services": parts})

    def copy(self, home="b", **kw):
        d = dict(name="shop", title="Shop", home=home * 32, epoch=3, nodes={"a" * 32: "standby"} if home != "a" else {"b" * 32: "standby"}, state={"ready": True})
        r = AppCopy(**{**d, **kw})
        r.save()
        return r


class Plan(Base):
    def test_what_can_be_copied(self):
        about = copies.look(self.app())
        self.assertEqual((about["pg"]["part"], about["vols"], about["doors"], about["shared"]), ("db", ["data"], {"db": 5432, "cache": 6379}, ""))
        WebApp.objects.all().delete()
        c = copies.can(self.app(web={"image": "x:1", "port": 80}, db={"image": "mariadb:11"}))
        self.assertFalse(c["ok"])
        self.assertIn("mariadb", c["why"])
        WebApp.objects.all().delete()
        c = copies.can(self.app(web={"image": "x:1", "port": 80, "volumes": [{"name": "d", "path": "/d"}]}))
        self.assertTrue(c["ok"])
        self.assertFalse(c["shared"])                                              # it writes files of its own: one box only

    def test_choose_and_take_away(self):
        app = self.app()
        r = copies.plan(app, {"b" * 32: "shared", "z" * 32: "standby", "a" * 32: "standby"})
        self.assertEqual(r.nodes, {"b" * 32: "shared"})                            # only boxes of the team, never itself
        self.assertGreater(len(r.secret), 30)
        self.assertNotIn(r.secret, r.secret_enc)
        with mock.patch.object(copies, "_call", return_value={"id": "sha256:1", "ok": True}):
            copies.tend(AppCopy.objects.get())
            self.assertTrue(AppCopy.objects.get().rev)
            copies.plan(app, {})
            copies.tend(AppCopy.objects.get())
        self.assertFalse(AppCopy.objects.exists())

    def test_the_copys_containers_pass_the_boxs_own_check(self):
        with mock.patch.object(copies, "_call", return_value={"id": "sha256:1"}):
            snap = copies.snapshot(self.app())
        r = self.copy(host_port=20005)
        r.snap, r.secret = snap, "s" * 40
        doc = D.compose("shop", copies.spec_copy(r, "standby"))
        self.assertEqual(list(doc["services"]), ["db-copy"])
        doc = D.compose("shop", copies.spec_copy(r, "shared"))
        self.assertEqual(sorted(doc["services"]), ["cache", "db", "db-copy", "web"])
        self.assertEqual(doc["services"]["web"]["ports"], ["127.0.0.1:20005:8000"])
        self.assertNotIn("volumes", doc["services"]["db"])                         # only a door: never a second database on the same files
        r.nodes = {"a" * 32: "shared"}
        r.save()
        self.assertEqual({(d["container"], d["port"], d["bind"]) for d in copies.doors([r])},
                         {("ehs-shop-db-copy", 6543, "127.0.0.1"), ("ehs-shop-db", 5432, "0.0.0.0"), ("ehs-shop-cache", 6379, "0.0.0.0")})

    def test_it_is_not_started_twice(self):
        app = self.app()
        self.copy(pk=app.pk)
        for fn in (lambda: webapps.start(app), lambda: webapps.action(app, "start"), lambda: webapps.deploy(app, "x:2"), lambda: webapps.remove(app)):
            with self.assertRaisesMessage(DockerError, "lives on Box B"):
                fn()
        AppCopy.objects.update(home="a" * 32)
        with mock.patch("apps.docker.services.webapps.call", return_value={}):
            webapps.action(app, "restart")

    def test_ports_of_copies_are_taken(self):
        self.copy(host_port=20000)
        with mock.patch("apps.docker.tasks.app_start.delay"):
            self.assertEqual(webapps.create("other", image="nginx:1").host_port, 20001)


class Heard(Base):
    def say(self, r, **kw):
        return {"copies": {str(r.pk): {"name": "shop", "title": "Shop", "home": r.home, "epoch": r.epoch, "nodes": r.nodes, "auto": True, "rev": "r1", **kw}}}

    def test_a_new_copy(self):
        r = AppCopy(home="b" * 32, nodes={"a" * 32: "standby"}, epoch=1)
        copies.heard(self.p, self.say(r))
        self.assertEqual(AppCopy.objects.get().pk, r.pk)
        AppCopy.objects.all().delete()
        copies.heard(self.p, self.say(r, nodes={"c" * 32: "standby"}))              # not for this box
        copies.heard(self.p, self.say(r, home="c" * 32))                            # not B's to give
        self.assertFalse(AppCopy.objects.exists())

    def test_a_home_that_was_away_gives_in(self):
        r = self.copy("a")
        copies.heard(self.p, self.say(r, home="b" * 32, epoch=2))                   # older news
        self.assertEqual(AppCopy.objects.get().home, "a" * 32)
        copies.heard(self.p, self.say(r, home="b" * 32, epoch=4, nodes={"a" * 32: "standby"}))
        r = AppCopy.objects.get()
        self.assertEqual((r.home, r.epoch, r.state["demote"]), ("b" * 32, 4, True))
        AppCopy.objects.update(state={"say": "x"})
        copies.heard(self.p, self.say(r))                                           # heard again: not put aside twice
        self.assertNotIn("demote", AppCopy.objects.get().state)

    def test_two_took_over_at_once(self):
        r = self.copy("b", epoch=5)
        copies.heard(self.p, self.say(r, home="c" * 32))
        self.assertEqual(AppCopy.objects.get().home, "b" * 32)                      # b < c: every box comes to the same answer
        copies.heard(self.p, self.say(r, home="a" * 32))
        self.assertEqual(AppCopy.objects.get().home, "a" * 32)

    def test_taken_away_at_home(self):
        self.copy()
        copies.heard(self.p, {})                                                    # an older box says nothing about apps: no reason to delete
        self.assertNotIn("leave", AppCopy.objects.get().state)
        copies.heard(self.p, {"copies": {}})
        self.assertTrue(AppCopy.objects.get().state["leave"])

    def test_leaving_never_leaves_a_second_app(self):
        app = self.app()
        r = self.copy(pk=app.pk, state={"leave": True})
        r.snap = {"about": {"vols": ["data"], "pg": {"vol": "dbdata"}}}
        r.save()
        with mock.patch.object(copies, "_call") as c:
            copies.follow(r)
        self.assertEqual((c.call_args[0][0], c.call_args[1]["keep"], c.call_args[1]["vols"]), ("team_aside", True, ["data", "dbdata"]))
        self.assertFalse(WebApp.objects.exists() or AppCopy.objects.exists())

    def test_travels_in_the_heartbeat(self):
        self.copy()
        d = json.loads(json.dumps(engine.info(for_peer=self.p), default=str))
        self.assertEqual(len(d["copies"]), 1)
        self.assertIn("BEGIN CERTIFICATE", d["pipe"]["cert"])
        self.assertNotIn("PRIVATE", d["pipe"]["cert"])
        engine.seen(self.p, d)
        self.assertIn("pipe", Peer.objects.get().info)


class Watch(Base):
    def due(self, gate=True):
        with mock.patch.object(copies, "gateway", return_value=gate):
            return [r.name for r, _h in copies.watch(list(AppCopy.objects.all()), list(Peer.objects.all()))]

    def gone(self, s=30):
        Peer.objects.filter(pk=self.p.pk).update(status="offline", last_seen=timezone.now() - timezone.timedelta(seconds=s))

    def test_only_when_the_home_is_really_gone(self):
        self.copy()
        copies._met.add("b" * 32)
        self.assertEqual(self.due(), [])
        self.gone(15)
        self.assertEqual(self.due(), [])
        self.gone()
        self.assertEqual(self.due(), ["shop"])
        self.assertEqual(self.due(gate=False), [])                                  # this box may be the one that is cut off
        AppCopy.objects.update(auto=False)
        self.assertEqual(self.due(), [])

    def test_never_with_half_a_copy_or_an_old_one(self):
        r = self.copy()
        self.gone()
        self.assertEqual(self.due(), [])                                            # it was off itself: not heard since
        copies._met.add("b" * 32)
        r.refresh_from_db()
        r.state = {}
        r.save()
        self.assertEqual(self.due(), [])

    def test_one_of_two(self):
        r = self.copy(nodes={"a" * 32: "standby", "c" * 32: "standby"})
        copies._met.add("b" * 32)
        self.gone()
        c = self.peer("Box C", "c", 5)
        c.info = {"copies": {str(r.pk): {"epoch": 3, "st": {"ready": True}}}}
        c.save()
        self.assertEqual(self.due(), [])                                            # C goes first, and is ready
        c.info["copies"][str(r.pk)]["st"]["ready"] = False
        c.save()
        self.assertEqual(self.due(gate=False), ["shop"])                            # C is a witness

    def test_promote(self):
        with mock.patch.object(copies, "_call", return_value={"id": "sha256:1"}):
            app = self.app()
            snap = copies.snapshot(app)
        app.delete()
        r = self.copy(host_port=20007)
        r.snap = snap
        r.save()
        with mock.patch.object(copies, "_call", return_value={"ok": True}) as c, mock.patch.object(webapps, "start") as s:
            copies.promote(r, "test")
        a, r = WebApp.objects.get(), AppCopy.objects.get()
        self.assertEqual((a.pk, a.host_port, a.name), (r.pk, 20007, "shop"))
        self.assertEqual((r.home, r.epoch, r.nodes), ("a" * 32, 4, {"b" * 32: "standby"}))
        self.assertEqual([x[0][0] for x in c.call_args_list][:2], ["team_pg_promote", "docker_app_down"])
        s.assert_called_once()

    def test_move_waits_for_the_newest_version(self):
        app = self.app()
        r = self.copy("a", pk=app.pk, wish={"move": "b" * 32}, rev="new")
        r.snap = {"full": {"services": {"web": {}}}, "about": {}}
        r.save()
        self.p.info["copies"] = {str(r.pk): {"epoch": 3, "st": {"ready": True, "have": "old"}}}
        self.p.save()
        with mock.patch.object(copies, "_call") as c, mock.patch.object(copies, "ask") as a:
            copies.move(r, app, r.wish)
            c.assert_not_called()
            self.assertTrue(AppCopy.objects.get().wish)
            self.p.info["copies"][str(r.pk)]["st"].update(have="new", error="full disk")
            self.p.save()
            with mock.patch.object(webapps, "check_health"):
                copies.move(r, app, r.wish)
            a.assert_called_once()
        r = AppCopy.objects.get()
        self.assertIn("full disk", r.state["error"])
        self.assertEqual(c.call_args_list[-1][0][0], "docker_app_action")           # and it runs here again


class Ways(Base):
    def test_who_answers(self):
        app = self.app()
        r = self.copy("a", pk=app.pk, nodes={"b" * 32: "shared"})
        self.assertEqual(copies.routes()["shop"]["ports"], [20001])
        self.p.info["copies"] = {str(r.pk): {"epoch": 3, "st": {"up": True}}}
        self.p.save()
        self.assertEqual(copies.routes()["shop"]["ports"], [20001, 30000])
        Peer.objects.update(status="offline")
        self.assertEqual(copies.routes()["shop"]["ports"], [20001])
        AppCopy.objects.update(home="b" * 32, nodes={"a" * 32: "standby"})
        self.assertEqual((copies.routes()["shop"]["ports"], copies.routes()["shop"]["here"]), ([30000], False))

    def test_nginx(self):
        t = D.proxy_text([{"name": "shop", "port": 20001, "ports": [20001, 30000], "hosts": ["shop.apps.lan"]}, {"name": "one", "port": 20002, "hosts": ["one.apps.lan"]}])
        self.assertIn("default ehs_home_shop; GET ehs_read_shop;", t)
        self.assertIn("upstream ehs_home_shop { server 127.0.0.1:20001 ", t)
        self.assertIn("proxy_pass http://127.0.0.1:20002;", t)
        with self.assertRaises(ValueError):
            D.proxy_text([{"name": "x", "ports": [22]}])

    def test_the_proxy_gets_apps_of_other_boxes_too(self):
        self.copy()
        with mock.patch("apps.docker.services.webapps.call", return_value={}) as c:
            webapps.sync_proxy()
        a = c.call_args[1]["apps"][0]
        self.assertEqual((a["name"], a["ports"], a["public_port"]), ("shop", [30000], None))

    def test_the_line_offers_only_what_it_must(self):
        app = self.app()
        r = self.copy("a", pk=app.pk)
        r.snap = {"about": {"doors": {"db": 5432}}}
        r.save()
        self.peer("Box C", "c", 30)
        with mock.patch.object(copies, "_ip", return_value="172.20.0.2"):
            c = copies.pipe_config(self.t, list(Peer.objects.all()), [r])
        self.assertEqual(c["exports"][f"in/{r.pk}/db"], {"to": "172.20.0.2:5432", "nodes": ["b" * 32]})       # C keeps no copy: no database for it
        self.assertEqual(sorted(c["exports"][f"app/{r.pk}"]["nodes"]), ["b" * 32, "c" * 32])

    def test_firewall(self):
        from apps.core.services import config_builder
        self.assertEqual(config_builder._team_boxes(), [])
        self.copy()
        self.assertEqual(config_builder._team_boxes(), ["192.168.88.20"])

    def test_page(self):
        app = self.app()
        U = get_user_model()
        self.client.force_login(U.objects.create_superuser("boss", password="made-up-pw-1"))
        self.assertContains(self.client.get("/team/apps/"), "ready to take over")
        self.client.post("/team/apps/", {"a": "plan", "app": app.pk, f"node:{'b' * 32}": "standby", "auto": "1"})
        r = AppCopy.objects.get()
        self.assertEqual(r.nodes, {"b" * 32: "standby"})
        self.client.post("/team/apps/", {"a": "move", "app": app.pk, "to": "c" * 32})
        self.assertFalse(AppCopy.objects.get().wish)
        self.client.post("/team/apps/", {"a": "move", "app": app.pk, "to": "b" * 32})
        self.assertEqual(AppCopy.objects.get().wish["move"], "b" * 32)
        AppCopy.objects.update(home="b" * 32)
        with mock.patch("apps.docker.views.engine.status", return_value={}):
            self.assertContains(self.client.get("/docker/apps/shop/"), "lives on Box B now")

    def test_asked_by_a_box_that_keeps_no_copy(self):
        app = self.app()
        r = self.copy("a", pk=app.pk, nodes={})
        for op in ("snapshot", "files", "image", "git"):
            self.assertFalse(copies.asked(self.p, {"uid": str(r.pk), "op": op})["ok"], op)
        self.assertFalse(copies.asked(self.p, {"uid": "nonsense", "op": "snapshot"})["ok"])
        r.nodes = {"b" * 32: "standby"}
        r.save()
        self.assertTrue(copies.asked(self.p, {"uid": str(r.pk), "op": "snapshot"})["ok"])
        self.assertFalse(copies.asked(self.p, {"uid": str(r.pk), "op": "take", "epoch": 4})["ok"])
