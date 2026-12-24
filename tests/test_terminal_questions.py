"""System › Terminal: questions asked of any list — filters, conditions, sums, actions on rows, if/then, saved views,
variables, rules (apps/core/ehs_query.py, apps/core/ehs_rules.py) and the routers' live lists (`router …`)."""
import builtins
import io
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from apps.core import ehs_query as Q
from apps.core import ehs_rules
from apps.core.management.commands.ehs import table

SESSIONS = (["who", "ip", "mac", "time", "data", "speed"], [
    ["B425Y", "172.16.3.110", "02:5e:e0:c7:cf:01", "11h 5m", "2.8 GB", "500k"],
    ["abdoufoon", "172.16.2.130", "2e:98:62:2d:cb:9c", "11h 14m", "1.7 GB", "2000k"],
    ["A3LFN", "172.16.8.222", "88:f8:72:fc:0a:ba", "11h 17m", "5.4 GB", "200k"],
    ["cherno", "172.16.3.186", "0a:66:58:0e:2d:e1", "11h 19m", "468.2 MB", "0k"],
    ["ida", "172.16.3.77", "7a:4a:2d:ca:80:c7", "11h 20m", "1.4 GB", "0k"],
    ["ida", "172.16.3.224", "ee:f4:98:39:4e:96", "11h 48m", "283.6 MB", "0k"],
    ["jallow", "172.16.1.16", "72:68:d2:ba:7a:b8", "14h 9m", "581.7 MB", "2000k"],
    ["XF4ME", "172.16.6.10", "ae:d3:7f:47:2a:0a", "1d 2h 8m", "2.6 GB", "500k"],
])
PLANS = (["plan", "price", "type", "duration", "speed", "data", "devices", "in stock"], [
    ["1 Hour", "1.00", "Time", "1h", "2 Mbps", "∞", "1", "40"],
    ["24 HOURS", "25.00", "Time", "1d", "2 Mbps", "∞", "1", "12"],
    ["7-DAYS", "120.00", "Validity", "7d", "5 Mbps", "∞", "2", "0"],
])


class Fake:
    """Commands that show the tables above, the way the ehs command does (through `table()`)."""

    def __init__(self):
        self.ran = []

    def __call__(self, args):
        self.ran.append(list(args))
        key = " ".join(args[:2])
        if key == "session list":
            table(*reversed(SESSIONS))
        elif key == "plan list":
            table(*reversed(PLANS))
        elif key == "status":
            print("EasyHotSpot  up 3 days\nonline: 8\nlogin failed for A3LFN\nall good")
        elif args[:2] == ["session", "kick"]:
            print(f"Disconnected {args[2]}.")
        else:
            raise Q.QueryError(f"no such fake command {args}")


def run(line, answers=("yes",), **kw):
    fake = Fake()
    out = io.StringIO()
    feed = iter(answers)
    sess = Q.Session(fake, {"session", "plan", "voucher", "status", "router", "fw"}, out=out,
                     ask=lambda _p: next(feed), subs={"voucher": {"show", "list", "gen"}, "net": {"top"}}, **kw)
    with mock.patch("sys.stdout", out):
        res = sess.run(line)
    return out.getvalue(), res, fake, sess


def who(res):
    return [r[0] for r in res[0].rows]


class Values(SimpleTestCase):
    def test_kinds_and_units(self):
        self.assertEqual(Q.column_kind(["2.8 GB", "468.2 MB", "-"]), "size")
        self.assertEqual(Q.column_kind(["11h 5m", "1d 2h 8m", "43m14s"]), "duration")
        self.assertEqual(Q.column_kind(["500k", "2000k", "0k"]), "rate")
        self.assertEqual(Q.column_kind(["172.16.3.1", "10.0.0.2"]), "ip")
        self.assertEqual(Q.column_kind(["1.00", "D120", "1,200"]), "number")
        self.assertEqual(Q.column_kind(["B425Y", "ida", "A3LFN"]), "text")
        self.assertEqual(Q.value("size", "2GB"), 2 * 1024 ** 3)
        self.assertEqual(Q.value("size", "2", hint="g"), 2 * 1024 ** 3)
        self.assertEqual(Q.value("duration", "1d 2h"), 93600)
        self.assertEqual(Q.value("rate", "2M"), 2000)
        self.assertEqual(Q.value("number", "D1,200"), 1200)
        now = datetime(2026, 12, 24, 9, 0)
        self.assertEqual(Q.value("date", "3d ago", now=now), now - timedelta(days=3))
        self.assertEqual(Q.value("date", "today", now=now), datetime(2026, 12, 24))
        self.assertEqual(Q.fmt("size", 3 * 1024 ** 3), "3.0 GB")
        self.assertEqual(Q.fmt("duration", 93720), "1d 2h 2m")

    def test_the_words(self):
        t = Q.tokens('who = "a b" and data>=2GB, (x ~ y) speed => 1,200')
        self.assertIn(("str", "a b"), [x[:2] for x in t])
        self.assertIn(("op", ">="), [x[:2] for x in t])
        self.assertEqual([x[1] for x in t].count(">="), 2)               # => is >=
        self.assertIn(("word", "1,200"), [x[:2] for x in t])


class Questions(SimpleTestCase):
    def test_filters_with_units(self):
        text, res, _f, _s = run("session list where data > 2GB")
        self.assertEqual(who(res), ["B425Y", "A3LFN", "XF4ME"])
        self.assertIn("3 of 8", text)
        self.assertIn("data > 2.0 GB", text)
        _t, res, _f, _s = run("session list where time > 12h and ip in 172.16.0.0/16 sort data desc")
        self.assertEqual(who(res), ["XF4ME", "jallow"])
        _t, res, _f, _s = run("session list where speed >= 2M or speed = 0k")
        self.assertEqual(sorted(set(who(res))), ["abdoufoon", "cherno", "ida", "jallow"])
        _t, res, _f, _s = run("session list where ip in 172.16.3.0/24 and not who = ida")
        self.assertEqual(who(res), ["B425Y", "cherno"])
        _t, res, _f, _s = run("session list where time between 11h 10m and 11h 30m")
        self.assertEqual(who(res), ["abdoufoon", "A3LFN", "cherno", "ida"])
        _t, res, _f, _s = run("session list where who like A3* or who matches ^[a-z]+$ top 3")
        self.assertEqual(who(res), ["abdoufoon", "A3LFN", "cherno"])
        _t, res, _f, _s = run("session list where who contains doufoon")
        self.assertEqual(who(res), ["abdoufoon"])
        _t, res, _f, _s = run("session list where data is over 2")              # a bare 2 against GBs: 2 GB
        self.assertEqual(len(res[0].rows), 3)

    def test_the_users_own_attempt_plan_list_more_than_one_and_a_half(self):
        for line in ("plan list > 1.5", "plan list => 1.5", "plan list where price > 1.5"):
            text, res, _f, _s = run(line)
            self.assertEqual(who(res), ["24 HOURS", "7-DAYS"], line)
            self.assertIn("price", text)
        text, _r, _f, _s = run("plan list > 1.5")
        self.assertIn("the column that fits", text)
        _t, res, _f, _s = run("plan list where in stock > 0")             # a column of two words
        self.assertEqual(who(res), ["1 Hour", "24 HOURS"])

    def test_sort_take_show_hide_find_unique(self):
        _t, res, _f, _s = run("session list top 2 by data")
        self.assertEqual(who(res), ["A3LFN", "B425Y"])
        _t, res, _f, _s = run("session list sort time desc last 2")
        self.assertEqual(who(res), ["abdoufoon", "B425Y"])
        _t, res, _f, _s = run("session list | show who, data | find ida")
        self.assertEqual(res[0].headers, ["who", "data"])
        self.assertEqual(len(res[0].rows), 2)
        _t, res, _f, _s = run("session list hide mac, ip unique who")
        self.assertEqual(len(res[0].rows), 7)
        _t, res, _f, _s = run("status find login failed")             # a command that shows only text
        self.assertEqual(res[0].rows, [["login failed for A3LFN"]])

    def test_count_sum_group(self):
        _t, res, _f, _s = run("session list where data > 1GB | count")
        self.assertEqual(res[0].rows, [["5"]])
        _t, res, _f, _s = run("session list | sum data")
        self.assertEqual(res[0].rows[0][1], "15.2 GB")
        _t, res, _f, _s = run("session list | count by speed")
        self.assertEqual(res[0].rows[0], ["0k", "3"])
        _t, res, _f, _s = run("session list group by speed")
        self.assertIn("data (sum)", res[0].headers)
        _t, res, _f, _s = run("session list | stats time")
        self.assertEqual(res[0].headers, ["rows", "sum time", "avg time", "min time", "max time"])
        self.assertEqual(res[0].rows[0][3], "11h 5m")
        _t, res, _f, _s = run("plan list | avg price by type")
        self.assertEqual(res[0].rows[0][:2], ["Time", "2"])

    def test_formats(self):
        text, _r, _f, _s = run("plan list where price > 20 | csv")
        self.assertIn("plan,price,type", text)
        text, _r, _f, _s = run("plan list where price > 20 | json")
        self.assertIn('"instock": "12"', text)
        text, _r, _f, _s = run("plan list top 1 cards")
        self.assertIn("#1", text)

    def test_telling_what_went_wrong(self):
        for line, want in (("session list where down > 1GB", "The columns: who, ip, mac"),
                           ("session list where data > banana", "not a size"),
                           ("session list where", "A condition is missing"),
                           ("session list florp", None), ("session list sort", "sort COLUMN")):
            if want is None:
                continue
            with self.assertRaises(Q.QueryError) as e:
                run(line)
            self.assertIn(want, str(e.exception), line)

    def test_no_command_of_the_box_is_mistaken_for_a_question(self):
        from apps.core import ehs_shell
        from apps.core.management.commands.ehs import Command
        sess = ehs_shell.query_session(ehs_shell.tree(Command()))
        for line in ("net top", "net watch", "net router Shop top", "voucher show A3LFN", "radius show", "radius watch",
                     "hotspot-dhcp show", "ip show", "security tail", "router Shop log", "voucher list --status unused"):
            self.assertFalse(sess.is_query(line), line)
        self.assertTrue(sess.is_query("net router Shop top | count"))
        self.assertTrue(sess.is_query("voucher list --status unused count by plan"))

    def test_plain_commands_stay_plain(self):
        sess = run("status")[3]
        for line in ("voucher show A3LFN", "net top", 'voucher gen "1 Hour" 20 --name first', "help how to sort",
                     "status", 'sos alert "Fire where the generator is"'):
            self.assertFalse(sess.is_query(line), line)
        for line in ("session list where data > 1GB", "plan list > 1.5", "status | find x", "if a then b",
                     "every 10m x", "save x = y", "session list top 5"):
            self.assertTrue(sess.is_query(line), line)


class Acting(SimpleTestCase):
    def test_a_verb_on_every_row_asks_first(self):
        text, res, fake, _s = run("session list where data > 2GB | kick", answers=("yes",))
        self.assertEqual([a for a in fake.ran if a[1] == "kick"],
                         [["session", "kick", "172.16.3.110"], ["session", "kick", "172.16.8.222"],
                          ["session", "kick", "172.16.6.10"]])
        self.assertIn("This runs 3 commands", text)
        self.assertIn("3 done", text)
        _t, _r, fake, _s = run("session list where data > 2GB | kick", answers=("no",))
        self.assertFalse([a for a in fake.ran if a[1] == "kick"])

    def test_each_with_placeholders(self):
        _t, _r, fake, _s = run("session list where who = ida | each session kick {ip}")
        self.assertEqual([a[2] for a in fake.ran if a[1] == "kick"], ["172.16.3.77", "172.16.3.224"])
        with self.assertRaises(Q.QueryError):
            run("session list | each nosuch {ip}")
        with self.assertRaises(Q.QueryError):
            run("session list | each session kick {florp}")

    def test_if_then_else_let_and_say(self):
        text, *_ = run('if session list | count > 5 then say "busy evening" else say quiet')
        self.assertIn("busy evening", text)
        text, *_ = run('if session list where data > 50GB then say heavy else say "nobody heavy"')
        self.assertIn("nobody heavy", text)
        out = io.StringIO()
        sess = Q.Session(Fake(), {"session"}, out=out)
        with mock.patch("sys.stdout", out):
            sess.run("let big = 2.7GB")
            res = sess.run("session list where data > $big")
        self.assertEqual(who(res), ["B425Y", "A3LFN"])

    def test_explain(self):
        text, *_ = run("explain session list where data > 2GB and who ~ A sort data desc top 3 | kick")
        for want in ("keep", "sort", "biggest first", "first 3", "for each row run", "session kick {ip}"):
            self.assertIn(want, text)


class Saved(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ov = override_settings(DATA_DIR=Path(self.tmp.name))
        self.ov.enable()
        self.addCleanup(self.ov.disable)

    def session(self, answers=("yes",)):
        out = io.StringIO()
        feed = iter(answers)
        fake = Fake()
        return Q.Session(fake, {"session", "plan", "status", "voucher", "router", "fw"}, user="admin", out=out,
                         ask=lambda _p: next(feed)), out, fake

    def test_save_a_view_and_build_on_it(self):
        sess, out, fake = self.session()
        with mock.patch("sys.stdout", out):
            sess.run("save heavy = session list where data > 2GB")
            self.assertTrue(sess.is_query("heavy | count"))
            res = sess.run("heavy | count")
            self.assertEqual(res[0].rows, [["3"]])
            sess.run("views")
            sess.run("forget heavy")
        self.assertIn("heavy", out.getvalue())
        with self.assertRaises(Q.QueryError):
            sess.run("save session = plan list")                      # a command's own name

    def test_a_rule_runs_by_itself(self):
        sess, out, fake = self.session(answers=("yes",))
        with mock.patch("sys.stdout", out):
            sess.run("every 10m session list where data > 5GB | kick")
        self.assertIn("Right now it would run 1 command (session kick 172.16.8.222)", out.getvalue())
        rules = ehs_rules.load()
        self.assertEqual((rules[0]["id"], rules[0]["every"], rules[0]["on"]), ("r1", 600, True))
        self.assertFalse([a for a in fake.ran if a[1:2] == ["kick"]])     # the dry run did nothing
        self.assertTrue(ehs_rules.due(rules[0]))
        entry = ehs_rules.run_one(rules[0], runner=fake, known={"session"})
        self.assertTrue(entry["ok"], entry)
        self.assertEqual([a for a in fake.ran if a[1:2] == ["kick"]], [["session", "kick", "172.16.8.222"]])
        self.assertIn("1 done", entry["said"])
        r = ehs_rules.get("r1")
        self.assertFalse(ehs_rules.due(r))
        self.assertTrue(ehs_rules.due(r, datetime.now() + timedelta(minutes=11)))
        ehs_rules.set_on("r1", False)
        self.assertFalse(ehs_rules.due(ehs_rules.get("r1"), datetime.now() + timedelta(hours=1)))
        with mock.patch("sys.stdout", out):
            sess.run("rules")
            sess.run("rule log r1")
            sess.run("rule del r1")
        self.assertEqual(ehs_rules.load(), [])

    def test_every_day_at_and_what_a_rule_may_not_do(self):
        r = ehs_rules.parse_every("day at 21:00 if session list | count > 40 then alert busy")
        self.assertEqual((r["at"], r["every"]), ("21:00", None))
        now = datetime.now().replace(hour=21, minute=1)
        self.assertTrue(ehs_rules.due({**r, "on": True}, now))
        self.assertFalse(ehs_rules.due({**r, "on": True, "last_at": now.isoformat()}, now + timedelta(minutes=5)))
        self.assertFalse(ehs_rules.due({**r, "on": True}, now.replace(hour=20)))
        for bad in ("30s session list", "every banana"):
            with self.assertRaises(Q.QueryError):
                ehs_rules.parse_every(bad)
        fake = Fake()
        for line, why in (("session list | each plan add x", "can't run `plan add x`"),
                          ("voucher gen x 5 | count", "only reads lists"),
                          ("voucher gen x 100", "can't run `voucher gen x 100`")):
            e = ehs_rules.run_one({"id": "rx", "line": line}, runner=fake, known={"session", "plan", "voucher"})
            self.assertFalse(e["ok"])
            self.assertIn(why, e["said"])

    def test_the_minute_tick(self):
        ehs_rules.add(ehs_rules.parse_every("5m session list | count"))
        with mock.patch.object(ehs_rules, "_default_runner", Fake()), mock.patch.object(ehs_rules, "_known",
                                                                                     lambda: {"session"}):
            self.assertEqual(ehs_rules.tick()["ran"], [("r1", True)])
            self.assertEqual(ehs_rules.tick()["ran"], [])                 # not due again yet
        self.assertEqual(ehs_rules.get("r1")["last"]["said"], "count 8")
        from easyhotspot.celery import app
        self.assertEqual(app.conf.beat_schedule["terminal-rules"]["task"], "apps.core.tasks.terminal_rules")


class RealTerminal(TestCase):
    """The real `ehs` commands in the real shell."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from apps.hotspot.models import Plan
        get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        Plan.objects.create(name="Cheap", price=1, minutes=60)
        Plan.objects.create(name="Day", price=25, minutes=1440)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ov = override_settings(DATA_DIR=Path(self.tmp.name))
        self.ov.enable()
        self.addCleanup(self.ov.disable)

    def shell(self, lines):
        from apps.core import ehs_shell
        from apps.core.management.commands.ehs import Command
        feed = iter(lines)

        def fake_input(prompt=""):
            try:
                return next(feed)
            except StopIteration:
                raise EOFError
        out = io.StringIO()
        with mock.patch.object(builtins, "input", fake_input), mock.patch("sys.stdout", out):
            ehs_shell.run_shell(Command(), web_user="admin")
        return out.getvalue()

    def test_plan_list_more_than_one_and_a_half(self):
        text = self.shell(["plan list > 1.5", "plan list where price > 100", "plan list where florp > 1",
                           "help filters", "exit"])
        first = text.split("1 of 2")[0]
        self.assertIn("Day", first)
        self.assertNotIn("Cheap", first.split("PLAN")[-1])
        self.assertIn("(none)", text)
        self.assertIn("No column `florp`", text)
        self.assertIn("Ask any list a question", text)
        from apps.core.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="terminal", detail__command="plan list > 1.5").exists())

    def test_ehs_q_from_a_plain_shell(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            call_command("ehs", "q", "plan list where price < 10 | show plan, price")
        self.assertIn("Cheap", out.getvalue())
        self.assertNotIn("Day", out.getvalue().split("PLAN")[-1].split("1 of 2")[0])
        with mock.patch("sys.stdin.isatty", lambda: False), self.assertRaisesMessage(CommandError, "--yes"):
            call_command("ehs", "q", "plan list | each say {plan}")


class Routers(TestCase):
    def setUp(self):
        from apps.mikrotik.models import MikroTik
        from .test_mikrotik import FakeConn, _ctx
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="x")
        self.db = {
            "/ip/hotspot/active": [
                {"id": "*1", "user": "W6V5K", "address": "172.16.2.3", "mac-address": "00:27:01:2C:7F:1D",
                 "uptime": "5h15m50s", "bytes-out": str(2 * 1024 ** 3), "bytes-in": "1000", "radius": "false",
                 "login-by": "cookie", "idle-time": "0s"},
                {"id": "*2", "user": "A9RPY", "address": "172.16.3.9", "mac-address": "D2:A1:B8:54:CE:BF",
                 "uptime": "3h15m40s", "bytes-out": str(480 * 1024 ** 2), "bytes-in": "1000", "radius": "true",
                 "login-by": "http-chap", "idle-time": "1m"}],
            "/ip/hotspot/user": [{"id": "*u1", "name": "bfoon1", "profile": "default", "disabled": "false",
                                  "uptime": "1h", "bytes-out": "0", "bytes-in": "0", "comment": ""}],
            "/log": [{"time": "09:01:02", "topics": "hotspot,info", "message": "W6V5K (172.16.2.3): login failed"},
                     {"time": "09:01:03", "topics": "hotspot,info", "message": "A9RPY logged in"}],
        }
        conn = FakeConn(self.db)
        p = mock.patch("apps.mikrotik.services.routeros.api", lambda mt, timeout=8: _ctx(conn))
        p.start()
        self.addCleanup(p.stop)

    def q(self, line, answers=("yes",)):
        from django.core.management import call_command
        out = io.StringIO()
        feed = iter(answers)
        sess = Q.Session(lambda a: call_command("ehs", *a), {"router", "session"}, out=out, ask=lambda _p: next(feed))
        with mock.patch("sys.stdout", out):
            res = sess.run(line)
        return out.getvalue(), res

    def test_who_the_router_let_in_by_itself(self):
        text, res = self.q("router taptap active where checked = router")
        self.assertEqual([r[0] for r in res[0].rows], ["W6V5K"])
        self.assertEqual(res[0].rows[0][3], "5h 15m")
        self.assertEqual(res[0].rows[0][4], "2.0 GB")
        text, res = self.q("router 10.10.10.1 active | sum down")
        self.assertIn("2.5 GB", res[0].rows[0][1])
        _t, res = self.q('router taptap log find "login failed"')
        self.assertEqual(len(res[0].rows), 1)

    def test_kick_them_and_switch_a_user_off(self):
        with mock.patch("apps.mikrotik.services.keeper.forget"):
            text, _r = self.q("router taptap active where checked = router | kick")
        self.assertIn("router taptap kick 172.16.2.3", text)
        self.assertEqual([r["user"] for r in self.db["/ip/hotspot/active"]], ["A9RPY"])
        self.q("router taptap users where name = bfoon1 | disable")
        self.assertEqual(self.db["/ip/hotspot/user"][0]["disabled"], "yes")

    def test_router_list(self):
        _t, res = self.q("router list where status = new")
        self.assertEqual(res[0].rows[0][0], "TapTap K")
