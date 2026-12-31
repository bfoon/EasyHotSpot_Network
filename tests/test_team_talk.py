"""The AI team shares out work: who can take what (desk), what they say (huddle), small agents with a limit of their own (crew),
and the box's own model at its best speed without taking the box from the customers."""
import json
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.agents import crew
from apps.agents.models import AgentSettings, Helper, Order
from apps.ai import desk, huddle, llm, local, team
from apps.ai.models import AiSettings, Member, Talk
from apps.core import resources

from .test_ai_team import Base


def ans(text="", calls=(), a=500, b=100, who=None, **k):
    return {"text": text, "tool_calls": [{"id": f"c{i}", "name": n, "args": x} for i, (n, x) in enumerate(calls)], "stop": "stop", "usage": {"in": a, "out": b}, "by": {"id": str(who.pk), "name": who.name, "local": False} if who else {}, **k}


class DeskTest(Base):
    def setUp(self):
        super().setUp()
        self.box = self.member("Box", "ollama", "qwen3:1.7b")
        p = mock.patch("apps.ai.local.tight", return_value="")
        self.tight = p.start()
        self.addCleanup(p.stop)

    def used(self, m, n, limit=0):
        Member.objects.filter(pk=m.pk).update(tokens_today=n, day=timezone.localdate(), day_limit=limit)

    def test_the_box_gets_what_is_small_and_nobody_waits_for(self):
        cache.set(local.RATES_KEY, {"qwen3:1.7b": {"read": 60, "write": 8}}, 99)
        self.assertEqual(desk.pick("quick")[0], self.box)
        self.assertNotEqual(desk.pick("quick", waits=True)[0], self.box)      # 1200/60 + 300/8: nearly a minute
        self.assertNotEqual(desk.pick("big")[0], self.box)
        cache.set(local.RATES_KEY, {"qwen3:1.7b": {"read": 9, "write": 1.5}}, 99)
        self.assertNotEqual(desk.pick("quick")[0], self.box)                  # measured: too slow even for that
        cache.set(local.RATES_KEY, {"qwen3:1.7b": {"read": 60, "write": 8}}, 99)
        self.tight.return_value = "Customers go first now"
        self.assertNotEqual(desk.pick("quick")[0], self.box)

    def test_nobody_uses_up_all_of_theirs(self):
        self.used(self.deep, 990_000, 1_000_000)
        self.used(self.glm, 100_000, 1_000_000)
        for size in desk.SIZES:
            self.assertNotEqual(desk.pick(size, waits=True)[0], self.deep)
        self.deep.refresh_from_db()
        self.assertEqual(desk.allowance("big", self.deep), 5_000)             # never more than half of what is left
        self.used(self.deep, 1_000_000, 1_000_000)
        self.deep.refresh_from_db()
        self.assertIsNone(desk.weigh(self.deep, "quick")[0])

    def test_work_is_spread(self):
        self.box.delete()
        load, got = {}, []
        for _ in range(6):
            m, _w = desk.pick("normal", waits=True, load=load)
            load[str(m.pk)] = load.get(str(m.pk), 0) + 1
            got.append(m.name)
        self.assertEqual(len(set(got)), 3)

    def test_a_dear_one_is_not_for_small_things(self):
        self.box.delete()
        self.assertNotEqual(desk.pick("quick", waits=True)[0], self.kimi)

    def test_everything_in_the_box(self):
        AiSettings.objects.update(local_only=True)
        self.assertIsNone(desk.pick()[0])


class ShareTest(Base):
    def script(self, *rows):
        rows = list(rows)

        def chat(cfg, system, messages, tools=None, timeout=0):
            self.asked.append((cfg, system, messages))
            r = rows.pop(0)
            return ans(r, who=self.glm) if isinstance(r, str) else r
        self.asked = []
        p = mock.patch("apps.ai.llm.chat", side_effect=chat)
        p.start()
        self.addCleanup(p.stop)

    def one(self, fn):
        p = mock.patch("apps.ai.llm.one", side_effect=fn)
        p.start()
        self.addCleanup(p.stop)

    PLAN = json.dumps({"pieces": [{"title": "Prices", "task": "Find prices", "to": "A", "size": "normal"}, {"title": "Text", "task": "Write the text", "to": "B", "size": "quick"}],
                       "talk": [{"from": "A", "to": "B", "say": "I take the prices, you are quicker with words."}, {"from": "B", "to": "A", "say": "Good, I need only few tokens."}, {"from": "Z", "say": "nobody"}]})

    def test_cut_talk_do_and_put_together(self):
        self.script("Here: " + self.PLAN, "All of it")
        seen = []

        def one(c, system, messages, tools, timeout):
            seen.append((c["name"], c["max_tokens"], messages[0]["content"]))
            return ans("piece of " + c["name"], a=100, b=50)
        self.one(one)
        r = self.client.post("/ai/team/api/", json.dumps({"do": "share", "text": "Make an offer"}), content_type="application/json").json()
        d = self.client.get("/ai/team/api/?ask=" + r["ask"]).json()
        self.assertEqual((d["state"], d["text"], d["kind"]), ("done", "All of it", "share"))
        self.assertEqual({p["title"]: p["ok"] for p in d["pieces"]}, {"Prices": True, "Text": True})
        self.assertTrue(all(p["limit"] and p["tokens"] == 150 for p in d["pieces"]))
        self.assertLess(dict((x[2], x[1]) for x in seen)["Write the text"], dict((x[2], x[1]) for x in seen)["Find prices"])      # a small piece, a small limit
        self.assertEqual([(t["name"], t["to_name"]) for t in d["talk"]][:2], [("Kimi", "DeepSeek"), ("DeepSeek", "Kimi")])
        self.assertIn("piece of Kimi", self.asked[-1][2][0]["content"])
        s = AiSettings.get()
        self.assertEqual(s.tokens_today, 600 + 300 + 600)
        self.assertEqual(self.client.get("/ai/team/api/?since=0").json()["talk"][-1]["kind"], "take")

    def test_who_cannot_hands_over(self):
        self.script(self.PLAN, "Together")

        def one(c, system, messages, tools, timeout):
            if c["name"] == "Kimi":
                e = llm.LLMError("no credit")
                e.status = 402
                raise e
            return ans("by " + c["name"], a=10, b=5)
        self.one(one)
        r = huddle.share(AiSettings.get(), "Make an offer")
        self.assertEqual(r["text"], "Together")
        self.assertNotIn("Kimi", r["used"])
        self.assertTrue(team.resting(Member.objects.get(name="Kimi")))
        self.assertTrue(Talk.objects.filter(kind="hand", name="Kimi", text__contains="I have no credit left").exists())

    def test_a_small_thing_is_not_cut(self):
        self.script(json.dumps({"pieces": [{"title": "x", "task": "y", "to": "A", "size": "quick"}]}), "Paris")
        self.assertEqual(huddle.share(AiSettings.get(), "Capital of France?")["text"], "Paris")

    def test_nonsense_from_the_one_who_shares_out(self):
        for bad in ("", "no", '{"pieces": 5}', '{"pieces": [1, {"task": ""}], "talk": 7}', '{"pieces": [{"task": "a", "to": 9, "size": []}, {"task": "b"}], "talk": [3, {"from": 1}]}'):
            Talk.objects.all().delete()
            self.script(bad, "Fine")
            self.one(lambda c, *a: ans("ok"))
            self.assertEqual(huddle.share(AiSettings.get(), "Q")["text"], "Fine")

    def test_the_relay_says_it_too(self):
        def one(c, *a):
            if c["name"] == "Kimi":
                e = llm.LLMError("busy")
                e.status = 429
                raise e
            return ans("hi")
        self.one(one)
        cfg = llm.config_from_settings(AiSettings.get(), who=str(self.kimi.pk))
        llm.chat(cfg, "", [{"role": "user", "content": "x"}], None)
        self.assertEqual([t.name for t in Talk.objects.all()], ["Kimi", "DeepSeek"])
        self.assertIn("I get too many questions", Talk.objects.first().text)

    def test_only_admins_hear_it(self):
        Talk.objects.create(src="x", name="A", text="secret plan")
        self.client.force_login(self.person("lamin", "staff"))
        self.assertNotContains(self.client.get("/ai/team/api/"), "secret plan", status_code=self.client.get("/ai/team/api/").status_code)


class CrewShareTest(Base):
    def setUp(self):
        super().setUp()
        for p in (mock.patch("apps.agents.crew.kick"), mock.patch("apps.agents.crew.full", return_value="")):
            p.start()
            self.addCleanup(p.stop)
        self.seen = []

    def order(self, *helpers, **k):
        o = Order.objects.create(user=self.boss, wish="Look at the sales", title="Sales", status="ready", **k)
        for i, h in enumerate(helpers, 1):
            Helper.objects.create(order=o, n=i, **{"name": f"H{i}", "task": "Find out how it goes", "kits": ["sales"], "status": "wait", **h})
        crew.start(o)
        return o

    def work(self, *rows):
        rows = list(rows)

        def chat(cfg, system, messages, tools=None, timeout=0):
            self.seen.append((cfg, system, [*messages], [t["name"] for t in tools or []]))
            r = rows.pop(0) if rows else ans("nothing")
            return r(cfg) if callable(r) else r
        with mock.patch("apps.ai.llm.chat", side_effect=chat):
            crew.work()

    def test_shared_out_with_words_and_limits(self):
        deal = ans(json.dumps({"give": {"1": {"to": "B", "size": "normal"}, "2": {"to": "C", "size": "quick"}}, "talk": [{"n": 1, "to": 2, "say": "I count, you check the names."}, {"n": 9, "say": "x"}]}), a=300, b=60)
        fin = ans(calls=[("finish", {"result": "ok"})])
        o = self.order({}, {"task": "Check the names"})
        self.work(deal, fin, fin, ans("All"))
        a, b = o.helpers.order_by("n")
        self.assertEqual((a.who, b.who), (str(self.deep.pk), str(self.glm.pk)))
        self.assertEqual((a.size, b.size, b.limit), ("normal", "quick", desk.SIZES["quick"][2]))
        self.assertGreater(a.limit, b.limit)
        self.assertEqual([c[0]["name"] for c in self.seen[1:3]], ["DeepSeek", "GLM"])
        self.assertEqual([(t.n, t.to, t.name, t.to_name) for t in Talk.objects.filter(room=str(o.pk))], [(1, 2, "H1", "H2")])
        o.refresh_from_db()
        self.assertEqual((o.status, o.result), ("done", "All"))
        self.assertEqual(o.tokens, 360 + 600 * 3)
        d = self.client.get(f"/agents/{o.pk}/state/").json()
        self.assertEqual((d["talk"][0]["text"], d["helpers"][0]["mind"]), ("I count, you check the names.", "DeepSeek"))

    def test_words_that_are_not_true_are_not_said(self):
        self.member("Box", "ollama", "qwen3:1.7b")
        cache.set(local.RATES_KEY, {"qwen3:1.7b": {"read": 5, "write": 1}}, 99)
        deal = ans(json.dumps({"give": {"1": {"to": "D", "size": "big"}, "2": {"to": "B", "size": "quick"}}, "talk": [{"n": 1, "to": 2, "say": "The box does the big one."}]}))
        fin = ans(calls=[("finish", {"result": "ok"})])
        o = self.order({}, {})
        self.work(deal, fin, fin, ans("All"))
        self.assertFalse(Talk.objects.filter(text__contains="The box does").exists())
        self.assertTrue(Talk.objects.filter(room=str(o.pk), text__startswith="I take").exists())

    def test_a_small_agent_has_its_own_limit_and_brings_back_the_rest(self):
        o = self.order({})

        def call(cfg):
            return ans(calls=[("start_helper", {"name": "Tiny", "task": "Read the list and count", "tokens": 9000, "mind": "quick"}), ("come_back", {"minutes": 30})])
        self.work(call, ans(calls=[("finish", {"result": "42 names"})], a=900, b=100), ans(calls=[("finish", {"result": "It is 42"})]))
        big, tiny = o.helpers.order_by("n")
        self.assertEqual((tiny.boss, tiny.status, tiny.limit), (1, "done", 1000))            # what it did not use went home
        self.assertNotIn("start_helper", self.seen[1][3])                                      # a small one calls nobody
        self.assertIn("9,000 for all your steps", self.seen[1][1])
        self.assertEqual((big.status, big.result), ("done", "It is 42"))                       # woken at once, not after 30 minutes
        self.assertIn("42 names", str(self.seen[2][2]))
        self.assertEqual(big.limit + tiny.limit, 40_000)
        self.assertEqual(list(Talk.objects.filter(room=str(o.pk)).values_list("n", "to")), [(1, 2), (2, 1)])

    def test_near_the_limit_it_must_finish_and_past_it_is_stopped(self):
        o = self.order({"limit": 0})
        look = ans("I have half", calls=[("tell_crew", {"text": "half"})], a=35_000, b=100)
        self.work(look, ans("still", calls=[("tell_crew", {"text": "more"})], a=20_000, b=0), ans("no"))
        self.assertEqual(self.seen[1][3], ["finish"])
        h = o.helpers.get()
        self.assertEqual((h.status, len(self.seen)), ("done", 2))
        self.assertIn("I stopped at my limit of 40,000 tokens. still", h.result)

    def test_who_is_finished_gives_what_is_left(self):
        o = self.order({}, {"after": [1]})
        fin = ans(calls=[("finish", {"result": "ok"})])
        with mock.patch("apps.ai.huddle._chair", return_value=None):
            self.work(fin, ans(calls=[("tell_crew", {"text": "x"})], a=39_000, b=0), fin, ans("All"))
        a, b = o.helpers.order_by("n")
        self.assertIn("start_helper", self.seen[2][3])                                         # it may go on
        self.assertGreater(b.limit, 40_000)
        self.assertTrue(Talk.objects.filter(text__startswith="Take 20,000 of mine", n=1, to=2).exists())

    def test_a_model_that_must_rest_hands_the_work_on(self):
        o = self.order({})
        self.work(ans(calls=[("tell_crew", {"text": "first"})]))
        h = o.helpers.get()
        first = Member.objects.get(pk=self.seen[0][0]["id"])
        Helper.objects.filter(pk=h.pk).update(status="queue", result="", msgs=[{"role": "user", "content": "x"}])
        Order.objects.filter(pk=o.pk).update(status="run", result="")
        Member.objects.filter(pk=first.pk).update(rest_until=timezone.now() + timezone.timedelta(hours=1))
        self.work(ans(calls=[("finish", {"result": "ok"})]))
        h.refresh_from_db()
        self.assertNotEqual(h.who, str(first.pk))
        self.assertEqual(self.seen[-1][0]["id"], h.who)
        self.assertTrue(Talk.objects.filter(kind="hand", n=1).exists())

    def test_the_box_makes_room_for_the_customers(self):
        box = self.member("Box", "ollama", "qwen3:1.7b")
        o = self.order({})
        Order.objects.filter(pk=o.pk).update(dealt=True)
        Helper.objects.update(who=str(box.pk), size="quick", limit=6000)
        with mock.patch("apps.agents.crew.full", return_value="Customers go first now"):
            self.work(ans(calls=[("finish", {"result": "ok"})]))
        self.assertFalse(llm.is_local(self.seen[0][0]))
        self.assertTrue(Talk.objects.filter(src=str(box.pk), text__contains="the box needs its strength").exists())

    def test_the_person_decides_who_thinks(self):
        o = self.order({}, {}, who=str(self.glm.pk))
        fin = ans(calls=[("finish", {"result": "ok"})])
        self.work(fin, fin, ans("All"))
        self.assertEqual({c[0]["name"] for c in self.seen}, {"GLM"})
        self.assertEqual(set(o.helpers.values_list("who", flat=True)), {str(self.glm.pk)})

    def test_once_more_begins_fresh(self):
        o = self.order({})
        self.work(ans(calls=[("start_helper", {"name": "T", "task": "count"})]), ans(calls=[("finish", {"result": "1"})]), ans(calls=[("finish", {"result": "2"})]))
        crew.again(o)
        h = o.helpers.get()
        self.assertEqual((h.who, h.limit, h.status), ("", 0, "queue"))

    def test_words_to_one_colleague(self):
        o = self.order({}, {})
        fin = ans(calls=[("finish", {"result": "ok"})])
        with mock.patch("apps.ai.huddle._chair", return_value=None):
            self.work(ans(calls=[("tell_crew", {"text": "Look at May", "to": 2})]), fin, fin, ans("All"))
        self.assertIn("H1 to you: Look at May", str(self.seen))
        self.assertEqual(o.notes.get(text="Look at May").to, 2)


class EngineTest(TestCase):
    def setUp(self):
        cache.clear()

    def test_real_cores_and_one_stays_free(self):
        self.assertEqual(local.limits({"ram_gb": 16, "cores": 4, "real": 4})[0], 3)
        self.assertEqual(local.limits({"ram_gb": 16, "cores": 8, "real": 4})[0], 4)
        self.assertEqual(local.limits({"ram_gb": 4, "cores": 1, "real": 0})[0], 1)

    def test_every_question_runs_the_same_way(self):
        cache.set(local.THREADS_KEY, 3, 99)
        seen = []

        def post(url, headers, body, timeout, stream=False):
            seen.append(body["options"])
            return {"message": {"content": "hi"}, "done": True, "prompt_eval_count": 600, "prompt_eval_duration": 6_000_000_000, "eval_count": 80, "eval_duration": 10_000_000_000}
        with mock.patch("apps.ai.llm._post", post):
            llm.one({"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "m"}, "", [{"role": "user", "content": "x"}], None, 60)
            llm.one({"provider": "ollama", "base_url": "http://192.168.1.9:11434/v1", "model": "m"}, "", [{"role": "user", "content": "x"}], None, 60)
        self.assertEqual((seen[0]["num_thread"], seen[0]["num_ctx"]), (3, 8192))
        self.assertNotIn("num_thread", seen[1])
        self.assertEqual(local.rates("m"), {"read": 100.0, "write": 8.0, "known": True})
        r = mock.Mock(status_code=200)
        r.json.return_value = {"message": {"content": "hi"}}
        with mock.patch("apps.ai.local.requests.post", return_value=r) as p:
            local.chat("m", [], options={"num_predict": 5})
        self.assertEqual(p.call_args.kwargs["json"]["options"], {"num_thread": 3, "num_ctx": 8192, "temperature": .3, "num_predict": 5})

    def test_what_it_still_knew_is_not_a_speed(self):
        local.note_rate({"model": "m", "prompt_eval_count": 4000, "prompt_eval_duration": 10_000_000, "eval_count": 3, "eval_duration": 900_000_000})
        self.assertFalse(local.rates("m")["known"])
        for odd in (None, {}, {"model": "m", "eval_count": "x"}):
            local.note_rate(odd)

    def test_the_small_model_for_short_things(self):
        s = AiSettings.get()
        s.local_quick_model = "qwen3:0.6b"
        here = {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen3:4b"}
        self.assertEqual(local.quick(here, s)["model"], "qwen3:0.6b")
        away = {**here, "provider": "openai", "base_url": "https://api.example.com/v1", "model": "x"}
        self.assertEqual(local.quick(away, s)["model"], "x")

    def test_never_held_back_in_the_middle_of_a_step(self):
        f = {"cores": 4, "ai_threads": 3, "mem_total_mb": 8000}
        self.assertEqual(resources.plan("customers", f, [])[0]["ehs-ollama.service"]["quota"], 300)
        self.assertEqual(resources.plan("ai", f, [])[0]["ehs-ollama.service"]["quota"], 0)

    def test_room(self):
        import time
        vm = mock.Mock(available=4 * 1024 ** 3, total=8 * 1024 ** 3)
        with mock.patch("psutil.virtual_memory", return_value=vm), mock.patch("os.getloadavg", return_value=(.1, 0, 0)):
            self.assertEqual(resources.room(), "")
            cache.set(resources.STATE, {"mood": "customers", "at": time.time()}, 99)
            self.assertIn("Customers", resources.room())
            cache.set(resources.STATE, {"mood": "customers", "at": time.time() - 900}, 99)
            self.assertEqual(resources.room(), "")
            vm.available = 100 * 1048576
            self.assertIn("memory", resources.room())


class UnitTest(SimpleTestCase):
    def test_the_owners_number_stays(self):
        from agent import localai

        class R:
            def __init__(self, lim):
                self.f = {localai.UNIT: localai.unit_text(2, 100), "lim": lim}

            def read(self, p):
                return self.f.get(p)

            def write(self, p, t, mode=0):
                self.f[p] = t

            def run(self, *a, **k):
                return 0, "", ""
        for saved, want in ((2, 3), (1, 1)):
            a = mock.Mock(runner=R(""))
            with mock.patch("agent.localai._settings", return_value=(saved, 100)), mock.patch("os.cpu_count", return_value=4):
                self.assertEqual(localai.cmd_localai_tune(a, threads=3)["threads"], want)
            self.assertIn(f"CPUQuota={want * 100}%", a.runner.f[localai.UNIT])
