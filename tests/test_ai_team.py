"""The AI team: several models in a relay, each maker's own rules, and all of them together."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone

from apps.ai import llm, services, team
from apps.ai.models import AiSettings, Conversation, Member, Message
from apps.core.models import UserProfile

from .test_ai import KeptOpen


class Net:
    """The services on the internet: {host: answer | (status, message) | Exception | function(body)}"""
    def __init__(self, **hosts):
        self.hosts, self.seen = hosts, []

    def __call__(self, url, headers=None, json=None, timeout=None):
        who = next(k for k in self.hosts if k in url)
        self.seen.append((who, dict(json), dict(headers or {})))
        a = self.hosts[who]
        if isinstance(a, list):
            a = a.pop(0) if len(a) > 1 else a[0]
        a = a(json) if callable(a) else a
        if isinstance(a, Exception):
            raise a
        if isinstance(a, tuple):
            r = mock.Mock(status_code=a[0], text="", headers={})
            r.json.return_value = {"error": {"message": a[1]}}
            return r
        r = mock.Mock(status_code=200, headers={})
        msg = a if isinstance(a, dict) else {"content": a}
        r.json.return_value = {"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}
        return r

    def who(self):
        return [x[0] for x in self.seen]


class Base(TransactionTestCase):
    def setUp(self):
        cache.clear()
        s = AiSettings.get()
        s.enabled = True
        s.save()
        self.kimi = self.member("Kimi", "moonshot", "kimi-k3", price_in=3, price_out=15)
        self.deep = self.member("DeepSeek", "deepseek", "deepseek-flash")
        self.glm = self.member("GLM", "zai", "glm-5.2")
        team.mirror()
        self.told = []
        for p in (mock.patch("apps.ai.llm._session", KeptOpen), mock.patch("apps.monitoring.services.notify", side_effect=lambda *a, **k: self.told.append(a))):
            p.start()
            self.addCleanup(p.stop)
        self.boss = self.person("awa", "admin")
        self.client.force_login(self.boss)

    def person(self, name, role):
        u = get_user_model().objects.create_user(name, password="made-up-pw-1")
        UserProfile.objects.update_or_create(user=u, defaults={"role": role})
        return u

    def member(self, name, provider, model, **kw):
        m = Member(name=name, provider=provider, model=model, order=Member.objects.count(), **kw)
        m.set_key(f"made-up-{provider}")
        m.save()
        return m

    def ask(self, net, job="chat", who="", **kw):
        with mock.patch("apps.ai.llm.requests.post", net):
            return llm.chat({**llm.config_from_settings(AiSettings.get(), job, who), **kw}, "sys", [{"role": "user", "content": "hi"}])


class Relay(Base):
    def test_the_first_answers(self):
        n = Net(moonshot="from kimi")
        r = self.ask(n)
        self.assertEqual((r["text"], r["by"]["name"], r["switched"], n.who()), ("from kimi", "Kimi", [], ["moonshot"]))
        self.kimi.refresh_from_db()
        self.assertEqual((self.kimi.tokens_today, self.kimi.answers_today, round(self.kimi.cost_today, 5)), (1100, 1, .0045))

    def test_one_stops_and_the_next_goes_on(self):
        n = Net(moonshot=(402, "Insufficient balance"), deepseek=llm.requests.ConnectionError("no route"), **{"api.z.ai": "from glm"})
        r = self.ask(n)
        self.assertEqual((r["text"], r["by"]["name"]), ("from glm", "GLM"))
        self.assertEqual(team.passed(r), "Kimi has no credit left; DeepSeek cannot be reached. GLM goes on.")
        self.assertEqual(len(self.told), 1)                      # only what a person has to do something about
        n.seen.clear()
        self.assertEqual(self.ask(n)["by"]["name"], "GLM")       # those who rest are not asked again at once
        self.assertEqual(n.who(), ["api.z.ai"])
        Member.objects.update(rest_until=timezone.now() - timezone.timedelta(seconds=1))
        n.hosts["moonshot"] = "back"
        self.assertEqual(self.ask(n)["by"]["name"], "Kimi")
        self.kimi.refresh_from_db()
        self.assertEqual((self.kimi.fails, self.kimi.rest_until), (0, None))

    def test_all_stop(self):
        n = Net(moonshot=(401, "bad key"), deepseek=(500, "oops"), **{"api.z.ai": (429, "slow down")})
        with self.assertRaises(llm.LLMError) as e:
            self.ask(n)
        for x in ("Kimi does not accept its key", "DeepSeek has a problem", "GLM gets too many questions"):
            self.assertIn(x, str(e.exception))
        self.assertNotIn("made-up-", str(e.exception))
        n.hosts.update(moonshot="alive")                         # all rest: better a try than nothing
        self.assertEqual(self.ask(n)["text"], "alive")

    def test_resting_gets_longer(self):
        for want in (90, 180, 360):
            team.note_bad(self.deep.pk, type("E", (llm.LLMError,), {"status": 503})("x"))
            self.deep.refresh_from_db()
            self.assertAlmostEqual((self.deep.rest_until - timezone.now()).total_seconds(), want, delta=5)

    def test_an_empty_answer_and_a_question_it_does_not_like(self):
        r = self.ask(Net(moonshot="", deepseek=(400, "content policy"), **{"api.z.ai": "ok"}))
        self.assertEqual(r["by"]["name"], "GLM")
        self.deep.refresh_from_db()
        self.assertIsNone(self.deep.rest_until)                  # the next question may be fine
        self.assertEqual(self.ask(Net(deepseek=""), who=str(self.deep.pk), may_be_empty=True)["text"], "")

    def test_who_goes_first(self):
        self.glm.good = ["code"]
        self.glm.save()
        self.assertEqual([m.name for m in team.chain("code")], ["GLM", "Kimi", "DeepSeek"])
        self.assertEqual([m.name for m in team.chain("chat", str(self.deep.pk))], ["DeepSeek", "Kimi", "GLM"])
        Member.objects.filter(pk=self.kimi.pk).update(day_limit=100, day=timezone.localdate(), tokens_today=100)
        self.assertEqual([m.name for m in team.chain()], ["DeepSeek", "GLM"])
        Member.objects.update(day_limit=100, day=timezone.localdate(), tokens_today=100)
        with self.assertRaisesMessage(llm.LLMError, "share of today"):
            self.ask(Net())

    def test_what_is_meant_for_the_box_stays_there(self):
        box = Member.objects.create(name="Box", provider="ollama", model="small", order=9)
        cfg = llm.config_from_settings(AiSettings.get(), who=str(box.pk))
        n = Net(**{"127.0.0.1": (500, "no memory"), "moonshot": "secret", "deepseek": "secret", "z.ai": "secret"})
        with mock.patch("apps.ai.llm.requests.post", n), self.assertRaises(llm.LLMError):
            llm.chat(cfg, "", [{"role": "user", "content": "x"}])
        self.assertEqual(set(n.who()), {"127.0.0.1"})
        s = AiSettings.get()
        s.local_only, s.local_chat_model = True, "small"
        s.save()
        self.assertNotIn("relay", llm.config_from_settings(s))

    def test_without_internet_the_box_goes_on(self):
        Member.objects.create(name="Box", provider="ollama", model="small", order=9)
        gone = llm.requests.ConnectionError("x")
        n = Net(moonshot=gone, deepseek=gone, **{"z.ai": gone, "127.0.0.1": "from the box"})
        with mock.patch.object(llm, "_native", return_value=""):
            r = self.ask(n)
        self.assertEqual((r["text"], r["by"]["local"]), ("from the box", True))

    def test_the_assistant_says_who_went_on(self):
        c = Conversation.objects.create(user=self.boss, title="x", who=str(self.deep.pk))
        Message.objects.create(conversation=c, role="user", content="hello")
        n = Net(deepseek=(503, "busy"), moonshot="Hello from Kimi")
        with mock.patch("apps.ai.llm.requests.post", n):
            self.assertEqual(services.run_turn(c), "Hello from Kimi")
        self.assertEqual(n.who(), ["deepseek", "moonshot"])
        self.assertIn("Kimi goes on", c.messages.get(role="note").content)
        self.assertNotIn("goes on", json.dumps(services._history(c)))


class Makers(Base):
    def body(self, provider, model, n, url="", **kw):
        from apps.ai.models import BASE_URLS
        return llm._fit({"base_url": url or BASE_URLS[provider], "model": model}, {"model": model, "max_tokens": n, "temperature": .2, **kw})

    def test_kimi(self):
        b = self.body("moonshot", "kimi-k3", 8000)
        self.assertNotIn("temperature", b)
        self.assertNotIn("max_tokens", b)
        self.assertEqual((b["max_completion_tokens"], b["reasoning_effort"]), (24000, "high"))
        self.assertEqual(self.body("moonshot", "kimi-k3", 200, url="https://api.moonshot.cn/v1")["reasoning_effort"], "low")
        self.assertNotIn("reasoning_effort", self.body("moonshot", "kimi-k2.7-code", 200))
        self.assertEqual(self.body("moonshot", "kimi-k2.6", 200, tool_choice="required")["tool_choice"], "auto")

    def test_deepseek_and_glm(self):
        self.assertEqual(self.body("deepseek", "deepseek-flash", 200)["thinking"], {"type": "disabled"})
        self.assertNotIn("thinking", self.body("deepseek", "deepseek-flash", 8000))
        self.assertEqual(self.body("zai", "glm-5.2", 200)["thinking"], {"type": "disabled"})
        for m in ("glm-5.3", "glm-5.4", "glm-5.3-flash"):        # these refuse to stop thinking
            self.assertNotIn("thinking", self.body("zai", m, 200), m)
        self.assertEqual(self.body("openai", "x", 200), {"model": "x", "max_tokens": 200, "temperature": .2})
        self.assertIn("temperature", self.body("custom", "kimi-k3", 200, url="https://notmoonshot.ai.example/v1"))

    def test_thoughts_go_back_to_the_one_that_wants_them(self):
        msgs = [{"role": "assistant", "content": "a", "tool_calls": [{"id": "1", "name": "t", "args": {}, "extra_content": {"google": {"thought_signature": "s"}}}], "reasoning": "hm"}, {"role": "assistant", "content": "b"}]
        k = llm._to_openai("", msgs, thoughts="tools")
        self.assertEqual((k[0]["reasoning_content"], "reasoning_content" in k[1]), ("hm", False))
        self.assertTrue(all(m["reasoning_content"] for m in llm._to_openai("", msgs, thoughts="all")))
        o = llm._to_openai("", msgs)
        self.assertNotIn("reasoning_content", o[0])
        self.assertNotIn("extra_content", o[0]["tool_calls"][0])   # Gemini's own; others refuse it

    def test_a_refused_setting_is_learned(self):
        m = self.member("New", "custom", "newest", base_url="https://new.example/v1")

        def picky(b):
            if "max_tokens" in b:
                return 400, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."
            if "temperature" in b:
                return 400, "temperature is fixed for this model"
            return (400, "max_completion_tokens must be at most 4096") if b["max_completion_tokens"] > 4096 else "fine"
        n = Net(**{"new.example": picky})
        self.assertEqual(self.ask(n, who=str(m.pk), max_tokens=8000)["text"], "fine")
        self.assertEqual((len(n.seen), n.seen[-1][1]["max_completion_tokens"]), (4, 4096))
        n.seen.clear()
        self.assertEqual(self.ask(n, who=str(m.pk), max_tokens=8000)["text"], "fine")
        self.assertEqual(len(n.seen), 1)


class Together(Base):
    def test_council(self):
        def kimi(b):
            return "The best of both" if "Several advisers" in b["messages"][0]["content"] else "Use SQLite"
        n = Net(moonshot=kimi, deepseek="Use PostgreSQL", **{"z.ai": (500, "x")})
        with mock.patch("apps.ai.llm.requests.post", n):
            r = self.client.post("/ai/team/api/", json.dumps({"do": "ask", "text": "Which database?"}), content_type="application/json").json()
        d = self.client.get("/ai/team/api/", {"ask": r["ask"]}).json()
        self.assertEqual((d["state"], d["text"]), ("done", "The best of both"))
        self.assertEqual({v["name"]: v["ok"] for v in d["voices"]}, {"Kimi": True, "DeepSeek": True, "GLM": False})
        last = n.seen[-1][1]["messages"][-1]["content"]
        self.assertTrue("Use SQLite" in last and "Use PostgreSQL" in last and "Kimi" not in last)
        self.glm.refresh_from_db()
        self.assertTrue(team.resting(self.glm))
        self.client.force_login(self.person("binta", "admin"))
        self.assertEqual(self.client.get("/ai/team/api/", {"ask": r["ask"]}).status_code, 404)

    def test_the_page_and_its_keys(self):
        p = self.client.get("/ai/team/")
        self.assertContains(p, "atBoot")
        self.assertNotContains(p, "made-up-moonshot")
        post = lambda **b: self.client.post("/ai/team/api/", json.dumps(b), content_type="application/json")  # noqa: E731
        d = post(do="save", provider="moonshot", model="kimi-k2.7-code", name="Kimi Code", good=["code", "nonsense"]).json()
        new = Member.objects.get(name="Kimi Code")
        self.assertEqual((new.get_key(), new.good, len(d["members"])), ("made-up-moonshot", ["code"], 4))     # the same service: the same key
        post(do="save", id=str(new.pk), provider="moonshot", base_url="https://evil.example/v1", model="x", name="x")
        new.refresh_from_db()
        self.assertEqual(new.get_key(), "")                      # a key never goes to another address
        for bad in ({"provider": "nonsense"}, {"provider": "custom"}, {"provider": "openai", "model": ""}, {"provider": "custom", "base_url": "file:///etc/passwd", "model": "x"}):
            self.assertEqual(post(do="save", **bad).status_code, 400, bad)
        post(do="order", ids=[str(x.pk) for x in (self.glm, self.kimi, self.deep, new)])
        self.assertEqual(AiSettings.get().model, "glm-5.2")      # the first is "the AI service" for the rest of the box
        post(do="off", id=str(self.glm.pk))
        self.assertEqual((AiSettings.get().provider, AiSettings.get().get_key()), ("moonshot", "made-up-moonshot"))
        for m in list(Member.objects.all()):
            post(do="delete", id=str(m.pk))
        self.assertEqual((AiSettings.get().model, AiSettings.get().ready), ("", False))
        self.client.get("/ai/team/")
        self.assertFalse(Member.objects.exists())

    def test_who_may(self):
        for role in ("operator", "dev", "viewer"):
            self.client.force_login(self.person(role, role))
            self.assertEqual(self.client.post("/ai/team/api/", json.dumps({"do": "delete", "id": str(self.kimi.pk)}), content_type="application/json").status_code, 403, role)

    def test_settings_page_and_team_agree(self):
        self.client.post("/ai/settings/", {"enabled": "on", "provider": "openai", "model": "m-9", "api_key": "made-up-new"})
        self.kimi.refresh_from_db()
        self.assertEqual((self.kimi.provider, self.kimi.model, self.kimi.get_key()), ("openai", "m-9", "made-up-new"))
        Member.objects.all().delete()
        self.client.get("/ai/team/")                             # one model as before: it becomes the first
        self.assertEqual(Member.objects.get().model, "m-9")

    def test_models_of_a_service(self):
        r = mock.Mock(status_code=200)
        r.json.return_value = {"data": [{"id": "kimi-k3"}, {"id": "kimi-k3.1-pro"}]}
        with mock.patch("requests.get", return_value=r) as g:
            d = self.client.post("/ai/team/api/", json.dumps({"do": "models", "provider": "moonshot", "key": "made-up-x"}), content_type="application/json").json()
        self.assertEqual(d["models"], ["kimi-k3", "kimi-k3.1-pro"])
        self.assertEqual(g.call_args[0][0], "https://api.moonshot.ai/v1/models")
