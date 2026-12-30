"""Easy's workbench: who uses the processor, questions to views, finding, files, deep looks, and Easy who leads there."""
import datetime
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import resolve
from django.utils import timezone

from apps.buddy import brain
from apps.buddy.models import BuddyPerson, BuddySettings
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.devices.models import Device, DeviceEvent, Site
from apps.explore import ai, deep, disk, find, load, views_data, words
from apps.explore.models import Analysis, Board, LoadHour, LoadMoment
from apps.mikrotik.models import MikroTik
from apps.network.models import WanLink

NOW = timezone.now


def ago(**k):
    return NOW() - datetime.timedelta(**k)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("mikrotik", "devices", "monitoring", "buddy", "files", "network"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        b = BuddySettings.get()
        b.enabled = True
        b.save()
        self.boss = self.user("superadmin", "boss")
        self.client.force_login(self.boss)
        self.wan = WanLink.objects.create(name="fibre", iface="enp1s0")
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.20.0.2", status="online", cpu=20, mem=40)
        self.site = Site.objects.create(name="Kololi", latitude=13.45, longitude=-16.71)
        self.twin = Device.objects.create(name="TapTap K", kind="router", ip="10.20.0.2", status="up", site=self.site)
        self.ap = Device.objects.create(name="AP Pool side", kind="ap", ip="10.20.0.10", status="up", parent=self.twin, site=self.site, latitude=13.451, longitude=-16.712)
        self.ap2 = Device.objects.create(name="AP Garden", kind="ap", ip="10.20.0.11", status="down", down_since=ago(hours=2), parent=self.twin)

    def user(self, role, name):
        u = get_user_model().objects.create_user(name, f"{name}@x.gm", "Str0ng-pass!", is_superuser=role == "superadmin")
        UserProfile.objects.update_or_create(user=u, defaults={"role": role})
        return get_user_model().objects.get(pk=u.pk)

    def ask(self, text, page="/"):
        r = self.client.post("/buddy/ask/", json.dumps({"text": text, "page": page}), content_type="application/json")
        self.assertEqual(r.status_code, 200, text)
        return r.json()

    def draw(self, q, **k):
        r = self.client.get("/explore/draw/", {"q": q, **k})
        self.assertEqual(r.status_code, 200, q)
        return r.json()

    def moment(self, back=1, cpu=97, top=None):
        return LoadMoment.objects.create(ts=ago(minutes=back), cpu=cpu, mem=50, busy=cpu >= load.BUSY, top=top or [["ehs-ollama", 80, 2100], ["postgresql", 9, 300]])


class LoadTests(Base):
    def snap(self, t, busy, whole, p):
        return {"t": t, "busy": busy, "all": whole, "p": p}

    def test_the_culprit_and_the_jobs_that_ended(self):
        a = self.snap(0, 0, 0, {1: (5, 10.0, False, "ollama"), 2: (6, 1.0, False, "bash")})
        b = self.snap(30, 90, 100, {1: (5, 60.0, False, "ollama"), 2: (6, 1.5, False, "bash"), 9: (99, 500.0, False, "old")})
        with mock.patch.object(load, "_key", lambda pid, n: n), mock.patch.object(load, "_rss", lambda pid: 100):
            cpu, rows = load.between(a, b)
        self.assertEqual(cpu, 90)
        self.assertEqual(rows[0][:2], ["ollama", 50.0])
        self.assertEqual(dict((k, v) for k, v, _ in rows)[load.SHORT], 39.5, "the rest is said too")
        self.assertNotIn(500.0, [r[1] for r in rows], "one that ran before the first look is not blamed")

    def test_a_pid_that_is_used_again_is_another_program(self):
        with mock.patch.object(load, "_key", lambda pid, n: n), mock.patch.object(load, "_rss", lambda pid: 0):
            _c, rows = load.between(self.snap(0, 0, 0, {7: (1, 400.0, False, "a")}), self.snap(30, 10, 100, {7: (50, 8.0, False, "b")}))
        self.assertEqual(rows, [["b", 8.0, 0]])

    def test_the_real_machine_and_no_command_lines(self):
        self.assertIsNone(load.tick(), "the first look has nothing to compare with")
        s = cache.get(load.SNAP)
        s["t"] -= 30
        cache.set(load.SNAP, s)
        m = load.tick()
        self.assertGreaterEqual(m.cpu, 0)
        self.assertNotIn("manage.py", json.dumps(m.top))

    def test_easy_tells_each_person_once(self):
        cache.set(load.SPIKE, {"at": NOW().timestamp(), "cpu": 97, "mem": 50, "key": "ehs-ollama", "pct": 80, "mb": 2000, "full": False}, 180)
        s = load.spike(self.boss)
        self.assertIn("Local AI", s["text"])
        self.assertIn("97%", s["text"])
        self.assertIsNone(load.spike(self.boss))
        self.assertIsNotNone(load.spike(self.user("admin", "ada")))

    def test_the_switch_and_the_role(self):
        def spike():
            cache.clear()
            cache.set(load.SPIKE, {"at": NOW().timestamp(), "cpu": 97, "mem": 50, "key": "ehs-ollama", "pct": 80, "mb": 2000, "full": False}, 180)
            return "Local AI" in self.client.get("/buddy/pulse/").content.decode()
        self.assertTrue(spike())
        self.client.post("/buddy/me/", json.dumps({"spikes": False}), content_type="application/json")
        self.assertFalse(BuddyPerson.objects.get(user=self.boss).spikes)
        self.assertFalse(spike())
        self.client.force_login(self.user("operator", "omar"))
        self.assertFalse(spike())

    def test_hours_and_what_goes(self):
        for i in range(1, 4):
            self.moment(back=i)
        old = LoadMoment.objects.create(ts=ago(hours=60), cpu=20, busy=False, top=[])
        busy = LoadMoment.objects.create(ts=ago(hours=60), cpu=99, busy=True, top=[["ehs-ollama", 90, 1]])
        load.rollup()
        self.assertTrue(LoadHour.objects.exists())
        self.assertFalse(LoadMoment.objects.filter(pk=old.pk).exists())
        self.assertTrue(LoadMoment.objects.filter(pk=busy.pk).exists())


class WordsTests(Base):
    def panels(self, q, role=None):
        a = brain.Ask(role or self.boss, q)
        return words.read(a, q)["panels"]

    def views(self, q):
        return [p["view"] for p in self.panels(q)]

    def test_questions(self):
        for q, want in {"what used the processor": ["race", "lines", "busy"], "map of my devices": ["map"], "network diagram": ["nodes"], "busiest hours": ["heat"], "what fills the disk": ["space", "kinds", "files"],
                        "who used the most data": ["data", "lines", "lines"], "analyse the box": ["deep"], "bananas": []}.items():
            self.assertEqual(self.views(q), want, q)
        self.assertEqual(self.views("what happened at 14:05")[:2], ["who", "nodes"])
        self.assertEqual(self.panels("find file budget")[0]["words"], "budget")
        self.assertEqual(self.panels("my budget files")[0]["words"], "budget")
        self.assertEqual(self.panels("deep analysis of TapTap K"), [{"view": "deep", "of": f"router:{self.mt.pk}"}], "the router, not its twin in the devices")
        self.assertEqual(self.panels("clients on TapTap K last 24 hours"), [{"view": "lines", "of": [f"router:{self.mt.pk}:people"]}])

    def test_times(self):
        now = timezone.localtime().replace(hour=15, minute=0, second=0, microsecond=0)
        s, u, _w, at = words.span("at 14:55 yesterday", now)
        self.assertEqual((at.day, at.hour, at.minute), ((now - datetime.timedelta(days=1)).day, 14, 55))
        self.assertTrue(s < at < u)
        self.assertEqual(words.span("at 23:00", now)[3].date(), (now - datetime.timedelta(days=1)).date(), "a time that is still to come was yesterday")
        self.assertEqual((now - words.span("last 7 days", now)[0]).days, 7)
        self.assertEqual((now - words.span("last 999 years", now)[0]).days, 400)

    def test_only_known_views_get_through(self):
        got = words.clean([{"view": "lines", "of": ["cpu", "x'; drop", 5]}, {"view": "shell"}, {"view": "deep", "of": "/etc/passwd"}, "x", {"view": "race", "what": "../"}, {"view": "files", "in": "/", "words": "a" * 200}])
        self.assertEqual(got[0], {"view": "lines", "of": ["cpu"]})
        self.assertEqual([p["view"] for p in got], ["lines", "race", "files"])
        self.assertEqual((got[1]["what"], got[2]["in"], len(got[2]["words"])), ("cpu", "store", 60))
        self.assertEqual(words.clean("no"), [])


class PageTests(Base):
    def test_every_view_draws(self):
        for i in range(1, 40):
            self.moment(back=i * 10, cpu=97 if i == 5 else 20)
        e = DeviceEvent.objects.create(device=self.ap, kind="down")
        DeviceEvent.objects.filter(pk=e.pk).update(created=ago(hours=3))
        e = DeviceEvent.objects.create(device=self.ap, kind="up")
        DeviceEvent.objects.filter(pk=e.pk).update(created=ago(hours=1))
        for v in words.VIEWS:
            d = views_data.draw(words.clean([{"view": v, "of": ["cpu"] if v == "lines" else "box:"}]), {"since": ago(days=1), "until": NOW(), "at": ago(minutes=50), "dated": False, "role": "superadmin", "user": self.boss})
            self.assertEqual(len(d), 1, v)
            self.assertNotEqual(d[0]["title"], "This one did not work", v)
            json.dumps(d)
        n = self.draw("network nodes")["panels"][0]
        by = {x["name"]: x for x in n["nodes"]}
        self.assertEqual(len([x for x in n["nodes"] if x["name"] == "TapTap K"]), 1, "one router, one point")
        self.assertEqual(by["AP Garden"]["up"], False)
        a, b = by["AP Pool side"]["down"][0]
        self.assertAlmostEqual(b - a, 7200, delta=5)
        ids = {x["id"] for x in n["nodes"]}
        self.assertTrue(all(e[0] in ids and e[1] in ids for e in n["edges"]))

    def test_draw_other_times_and_boards(self):
        d = self.draw("processor last 24 hours", minutes=60)
        self.assertAlmostEqual(d["to"] - d["from"], 3600, delta=2)
        f = NOW().timestamp() - 9000
        d = self.draw("processor", **{"from": f, "to": f + 1800})
        self.assertAlmostEqual(d["to"] - d["from"], 1800, delta=2)
        r = self.client.post("/explore/keep/", json.dumps({"title": "Mine", "minutes": 60, "panels": [{"view": "race", "what": "mem"}, {"view": "evil"}]}), content_type="application/json")
        b = Board.objects.get()
        self.assertTrue(r.json()["ok"])
        self.assertEqual([p["view"] for p in b.panels], ["race"])
        self.assertEqual(len(self.client.get("/explore/draw/", {"board": str(b.pk)}).json()["panels"]), 1)
        self.client.force_login(self.user("admin", "ada"))
        self.assertEqual(self.client.get("/explore/draw/", {"board": str(b.pk)}).status_code, 404, "not shared")
        self.client.post("/explore/keep/", {"a": "delete", "id": str(b.pk)})
        self.assertTrue(Board.objects.exists(), "another one's board stays")

    def test_who_may_come_in(self):
        for role, code in (("admin", 200), ("viewer", 200), ("operator", 403), ("reseller", 403), ("files", 403), ("cctv", 403)):
            self.client.force_login(self.user(role, "u" + role))
            for u in ("/explore/", "/explore/draw/?q=cpu", "/explore/now.json"):
                got = self.client.get(u).status_code
                self.assertTrue(got == 200 if code == 200 else got in (302, 403), f"{role} {u} {got}")
        self.client.force_login(get_user_model().objects.get(username="uviewer"))
        for q in ("system files named passwd", "what fills the disk"):
            self.assertEqual(self.draw(q)["panels"][0]["type"], "text", "the box's own disk is for administrators")
        self.assertNotEqual(self.client.post("/explore/keep/", {"a": "delete"}).status_code, 200)

    def test_page(self):
        r = self.client.get("/explore/?q=<script>x")
        self.assertContains(r, "What do you want to see?")
        self.assertNotContains(r, "<script>x")
        self.assertContains(self.client.get("/monitoring/"), 'data-live="failover" data-scroll')


class FindTests(Base):
    def test_ctrl_k_and_roles(self):
        d = self.client.get("/buddy/find.json?q=pool").json()["hits"]
        self.assertEqual((d[0]["kind"], d[0]["name"]), ("Device", "AP Pool side"))
        for h in d:
            resolve(h["url"].split("?")[0])
        self.assertEqual(self.client.get("/buddy/find.json?q=p").json()["hits"], [])
        self.client.force_login(self.user("reseller", "rama"))
        self.assertEqual(self.client.get("/buddy/find.json?q=pool").json()["hits"], [])

    def test_clear_or_not(self):
        a = brain.Ask(self.boss, "")
        self.assertEqual(find.clear(find.find(a, "AP Garden"))["name"], "AP Garden")
        self.assertIsNone(find.clear(find.find(a, "AP")))

    def test_system_files_only_names(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for n, z in (("budget.txt", 10), ("big.bin", 5000)):
                with open(os.path.join(d, n), "wb") as f:
                    f.write(b"x" * z)
            rows, whole = disk.system("", "big", root=d)
            self.assertTrue(whole)
            self.assertEqual([r["name"] for r in rows], ["big.bin", "budget.txt"])
            self.assertEqual([r["name"] for r in disk.system("budget", root=d)[0]], ["budget.txt"])
            self.assertEqual(rows[0]["url"], "")


class LeadTests(Base):
    def test_he_opens_things(self):
        d = self.ask("open AP Garden")
        self.assertEqual((d["go"], d["point"]), (f"/devices/{self.ap2.pk}/view/", "AP Garden"))
        self.assertEqual(self.ask("take me to vouchers")["go"], "/hotspot/vouchers/")
        self.assertEqual(self.ask("open fibre")["point"], "fibre")
        self.assertEqual(self.ask("go back")["go"], "back")
        d = self.ask("find AP")
        self.assertNotIn("go", {k for k, v in d.items() if v})
        second = d["links"][1][1]
        self.assertEqual(self.ask("open the second one")["go"], second)
        self.assertEqual(self.ask("open the fifth one").get("go"), None)
        self.assertEqual(self.ask("tell me about AP Garden")["links"][0][1], f"/devices/{self.ap2.pk}/view/")
        self.assertIsNone(self.ask("open the flying carpet").get("go"))

    def test_he_goes_to_the_workbench(self):
        for q in ("play the last 24 hours", "deep analysis of the box", "analyse TapTap K", "draw the traffic of fibre", "show the network map"):
            self.assertTrue(self.ask(q)["go"].startswith("/explore/?q="), q)
        d = self.ask("analyse the toaster")
        self.assertIsNone(d.get("go"))
        self.assertIn("toaster", d["text"])

    def test_who_uses_it(self):
        self.moment(back=30)
        t = timezone.localtime(ago(minutes=30))
        d = self.ask(f"what used the processor at {t:%H:%M}")
        self.assertIn("Local AI took the most", d["text"])
        self.assertEqual(d["bars"][0][0], "Local AI")
        with mock.patch.object(load, "now", return_value={"cpu": 12, "mem": 40, "rows": [["postgresql", 6, 300]]}):
            self.assertIn("quiet", self.ask("what is using the processor?")["text"])

    def test_the_old_answers_stay(self):
        self.assertIn("It is", self.ask("what is the time")["text"])
        self.assertIsNone(self.ask("how is the box?").get("go"))
        self.assertIsNone(self.ask("how do I make a backup?").get("go"))

    def test_an_operator_is_not_led_where_he_may_not_go(self):
        self.client.force_login(self.user("operator", "omar"))
        for q in ("open AP Garden", "deep analysis of the box", "play the last 24 hours", "what is using the processor?", "system files named passwd"):
            d = self.ask(q)
            self.assertFalse(str(d.get("go") or "").startswith(("/explore", "/devices")), q)
            self.assertNotIn("AP Garden:", d.get("text", ""))


class DeepTests(Base):
    def look(self, of):
        a = deep.begin(self.boss, of)
        a.refresh_from_db()
        self.assertEqual(a.state, "done", a.steps)
        return a

    def test_every_kind(self):
        with mock.patch("apps.mikrotik.services.router_doctor.examine", side_effect=OSError("no road")):
            for of in ("box:", f"router:{self.mt.pk}", f"device:{self.ap2.pk}", f"line:{self.wan.pk}", "taptap:"):
                a = self.look(of)
                self.assertTrue(a.steps, of)
                self.assertTrue(all(s in ("ok", "warn", "bad", "skip") for _t, s in a.steps), of)
                self.assertTrue(deep.in_words(a))
                for f in a.data["findings"]:
                    if f["url"]:
                        resolve(f["url"].split("?")[0].split("#")[0])
                self.assertEqual(words.clean(a.data["charts"]), a.data["charts"], "every chart it names can be drawn")
        self.assertEqual(self.client.get(f"/explore/look/{a.pk}/").json()["state"], "done")
        self.assertEqual(self.client.get(f"/explore/look/{a.pk}/charts/").status_code, 200)

    def test_down_is_bad_and_it_compares(self):
        a = self.look(f"device:{self.ap2.pk}")
        self.assertEqual(a.data["findings"][0]["level"], "bad")
        self.assertLess(a.score, 100)
        self.assertIsNone(deep.begin(self.boss, "device:00000000-0000-0000-0000-000000000000"))
        self.assertIsNone(deep.begin(self.boss, "shell:x"))
        self.assertEqual(Analysis.objects.count(), 1)


class AiTests(SimpleTestCase):
    def test_what_a_model_says_is_only_a_choice(self):
        for t in ("", "sorry", "{", '{"panels": 5}', "[1]"):
            self.assertEqual(ai.parse(t)[0], [], t)


class ToolTests(Base):
    def test_the_assistant_can_ask_too(self):
        from types import SimpleNamespace

        from apps.ai import tools
        ctx = SimpleNamespace(user=self.boss, actor=self.boss, job=None, run=None, session=None)
        with mock.patch.object(tools, "_person", lambda c: self.boss):
            hit = tools.t_find(ctx, "AP Garden")[0]
            self.assertEqual(hit["look"], f"device:{self.ap2.pk}")
            self.assertIn("does not answer", tools.t_deep(ctx, hit["look"])["text"])
            self.assertIn("error", tools.t_deep(ctx, "shell:x"))
            self.assertIn("/explore/?q=", tools.t_workbench(ctx, "processor last 7 days")["url"])
            self.assertIn("error", tools.t_workbench(ctx, "bananas"))
        self.moment(back=30)
        self.assertEqual(tools.t_who_uses(ctx, ago(minutes=30).isoformat())["programs"][0]["name"], "Local AI")
        self.assertIn("error", tools.t_who_uses(ctx, ago(days=300).isoformat()))
        with mock.patch.object(tools, "_person", lambda c: None):
            self.assertIn("error", tools.t_find(ctx, "AP Garden"))
