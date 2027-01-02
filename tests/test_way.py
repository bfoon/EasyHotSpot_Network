"""The door: which AI goes first, outside or the box, for everything and for documents (apps/ai/way.py)."""
import json
from unittest import mock

from django.core.cache import cache

from apps.ai import desk, docs, llm, local, team, way
from apps.ai.models import AiSettings, Member
from apps.ai.tools import REGISTRY
from apps.buddy import mind as easy
from apps.core.models import AuditLog
from apps.meetings import write as minutes
from apps.office import pen
from tests.test_ai_team import Base, Net

SMALL = {"ram_gb": 3.8, "free_ram_gb": 1.0, "cores": 2, "real": 2, "avx2": True, "arm": False, "disk_free_gb": 20}
BIG = {"ram_gb": 31.0, "free_ram_gb": 20, "cores": 16, "real": 8, "avx2": True, "arm": False, "disk_free_gb": 200}


class WayBase(Base):
    def setUp(self):
        super().setUp()
        from apps.core.models import Module
        from apps.core.modules import invalidate
        for k in ("ai", "buddy", "files"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.boss_ = self.person("way-boss", "superadmin")
        self.seller = self.person("way-seller", "operator")
        self.put(local_chat_model="qwen3:1.7b", enabled=True)
        for p in (mock.patch("apps.ai.local.running", return_value="0.9"), mock.patch("apps.ai.local.tight", return_value="")):
            p.start()
            self.addCleanup(p.stop)
        cache.delete_many(["meet:local", "buddy:local", "ide:local", way.MEASURE, f"ai:way:ask:{self.boss_.pk}"])
        from apps.buddy.models import BuddySettings
        b = BuddySettings.get()
        b.enabled, b.roles = True, ["superadmin", "admin", "operator"]
        b.save()
        self.pace(60, 20)

    def put(self, **kw):
        AiSettings.objects.filter(pk=AiSettings.get().pk).update(**kw)

    def pace(self, read, write):
        cache.set(local.RATES_KEY, {"qwen3:1.7b": {"read": read, "write": write}})

    def s(self):
        return AiSettings.get()

    def post(self, **b):
        self.client.force_login(self.boss_)
        return self.client.post("/ai/way/api/", json.dumps(b), content_type="application/json")


class Order(WayBase):
    def test_nobody_chose_nothing_changes(self):
        c = llm.config_from_settings(self.s(), "docs")
        self.assertEqual((c["name"], [x["name"] for x in c["relay"]]), ("Kimi", ["DeepSeek", "GLM"]))
        self.assertEqual((way.now(self.s()), way.now(self.s(), "docs")), ("outside", "only"))
        self.assertEqual(docs.engine(), ("box", "qwen3:1.7b"))
        self.member("The box", "ollama", "qwen3:1.7b")
        Member.objects.exclude(name="The box").update(order=9)
        c = way.settle(llm.config_from_settings(self.s()), self.s())
        self.assertEqual((c["name"], c.get("open")), ("The box", None))
        with mock.patch("apps.ai.llm.one", side_effect=llm.LLMError("cannot reach")) as one, self.assertRaises(llm.LLMError):
            llm.chat(c, "s", [{"role": "user", "content": "hi"}])
        self.assertEqual({a.args[0]["name"] for a in one.call_args_list}, {"The box"})      # what was meant for the box stays there, as before

    def test_outside_first_the_box_last(self):
        way.choose("all", "outside")
        c = llm.config_from_settings(self.s())
        self.assertEqual([c["name"]] + [x["name"] for x in c["relay"]], ["Kimi", "DeepSeek", "GLM", "The box"])

    def test_box_first_and_it_hands_over(self):
        way.choose("all", "box")
        c = way.settle(llm.config_from_settings(self.s()), self.s(), size="quick")
        self.assertEqual((c["name"], c["model"], c["open"]), ("The box", "qwen3:1.7b", True))
        said = {"The box": llm.LLMError("cannot reach"), "Kimi": {"text": "from kimi", "tool_calls": [], "usage": {}}}

        def one(x, *a, **k):
            if isinstance(said[x["name"]], Exception):
                raise said[x["name"]]
            return said[x["name"]]
        with mock.patch("apps.ai.llm.one", side_effect=one):
            r = llm.chat(c, "s", [{"role": "user", "content": "hi"}])
        self.assertEqual((r["text"], r["by"]["name"], r["by"]["local"]), ("from kimi", "Kimi", False))

    def test_the_patience_of_the_owner(self):
        way.choose("all", "box")
        seen = []

        def one(x, *a, **k):
            seen.append(x["name"])
            return {"text": "ok", "tool_calls": [], "usage": {}}
        ask = lambda n: llm.chat(way.opens(llm.config_from_settings(self.s()), self.s()), "s", [{"role": "user", "content": "word " * n}])   # noqa: E731
        with mock.patch("apps.ai.llm.one", side_effect=one):
            ask(20)
            ask(9000)                                                # 45,000 signs: minutes for this box
            self.put(patience=0)
            ask(4000)
        self.assertEqual(seen, ["The box", "Kimi", "The box"])
        self.put(patience=120)
        self.pace(3, 1)
        self.assertEqual(way.settle(llm.config_from_settings(self.s()), self.s())["name"], "Kimi")
        self.assertNotEqual(desk.pick("normal")[0].name, "The box")
        self.pace(900, 200)
        self.assertEqual(desk.pick("normal", waits=True)[0].name, "The box")

    def test_too_long_for_the_box_as_last_helper(self):
        way.choose("all", "outside")
        with mock.patch("apps.ai.llm.one", side_effect=llm.LLMError("cannot reach")) as one, self.assertRaises(llm.LLMError) as e:
            llm.chat(llm.config_from_settings(self.s()), "s", [{"role": "user", "content": "x" * 40_000}])
        self.assertNotIn("The box", {a.args[0]["name"] for a in one.call_args_list})
        self.assertIn("The box cannot read that much at once", str(e.exception))

    def test_a_person_may_still_ask_for_one(self):
        way.choose("all", "outside")
        box = Member.objects.get(name="The box")
        c = way.settle(llm.config_from_settings(self.s(), who=str(box.pk)), self.s())
        self.assertEqual((c["name"], c.get("open")), ("The box", None))

    def test_without_an_outside_ai(self):
        Member.objects.all().delete()
        self.put(model="", api_key_enc="")
        with self.assertRaises(way.Cannot):
            way.choose("all", "outside")
        way.choose("all", "box")
        self.assertTrue(self.s().ready)
        self.assertEqual(llm.config_from_settings(self.s())["name"], "The box")

    def test_another_model_on_the_box(self):
        way.choose("all", "box")
        self.client.force_login(self.boss_)
        self.client.post("/ai/local/", {"action": "use_chat", "name": "gemma3:1b"})
        self.assertEqual(Member.objects.get(name="The box").model, "gemma3:1b")


class Closed(WayBase):
    def nobody(self, fn):
        with mock.patch("apps.ai.llm.requests.post", side_effect=AssertionError("something went out")):
            return fn()

    def test_only_the_box(self):
        self.put(allow_cloud_docs=True)
        way.choose("all", "only")
        for job in ("chat", "code", "typing", "docs", "eyes"):
            c = llm.config_from_settings(self.s(), job, who=str(self.kimi.pk))
            self.assertEqual((c["provider"], c["base_url"], c.get("relay")), ("ollama", way.BOX, None))
        self.assertIsNone(desk.pick()[0])
        from apps.buddy.models import BuddySettings
        b = BuddySettings.get()
        b.engine = "outside"
        b.save()
        self.assertEqual(easy.engine()[1], "box")                    # it no longer refuses: the box thinks
        way.choose("all", "outside")
        self.assertEqual(easy.engine()[1], "outside")

    def test_documents_only(self):
        from apps.meetings.models import EarSettings
        e = EarSettings.get()
        e.outside_ai = True
        e.save()
        way.choose("docs", "only")
        self.assertFalse(self.s().allow_cloud_docs)
        self.assertEqual(llm.config_from_settings(self.s())["name"], "Kimi")          # questions still go outside
        for got in (pen.engine(True), pen.engine(False), minutes.engine()):
            self.assertEqual((got[0]["provider"], got[1], got[0].get("relay")), ("ollama", "box", None))
        self.assertEqual(docs.engine(), ("box", "qwen3:1.7b"))
        self.assertIsNone(docs._helper())
        from apps.beside.mind import engines
        self.assertEqual([x["id"] for x in engines()[0]], ["box"])
        ctx = {"user": self.boss_.username}
        self.assertIn("error", REGISTRY["read_box_document"].fn(ctx, doc="1"))        # not through the chat's tools either
        with mock.patch("apps.ai.knowledge.search", return_value=[]) as find:
            self.assertIn("note", REGISTRY["search_box"].fn(ctx, query="rent"))
        self.assertEqual(find.call_args.kwargs["sources"], ["facts"])
        from apps.flows import mind
        self.assertTrue(mind.engine()[2])
        with mock.patch("apps.ai.local.running", return_value=""):
            cache.delete("meet:local")
            self.assertIsNone(pen.engine(False)[0])
            self.assertIn("closed", pen.ready()["why"])
            with self.assertRaises(docs.NoEngine):
                docs.engine()

    def test_documents_outside_first(self):
        way.choose("docs", "outside")
        where, cfg = docs.engine()
        self.assertEqual((where, cfg["name"]), ("cloud", "Kimi"))
        self.assertTrue(self.s().allow_cloud_docs)

    def test_documents_box_first(self):
        way.choose("docs", "box")
        self.assertEqual(docs.engine(2000)[0], "box")
        where, cfg = docs.engine(200_000)
        self.assertEqual((where, cfg["name"], cfg["relay"][-1]["name"]), ("cloud", "Kimi", "The box"))
        with mock.patch("apps.ai.local.stream", side_effect=local.LocalError("gone")), mock.patch("apps.ai.llm.requests.post", Net(moonshot="from kimi")):
            self.assertEqual(docs._run("box", "qwen3:1.7b", "s", "hello")[0], "from kimi")
        way.choose("docs", "only")
        with mock.patch("apps.ai.local.stream", side_effect=local.LocalError("gone")), self.assertRaises(local.LocalError):
            self.nobody(lambda: docs._run("box", "qwen3:1.7b", "s", "hello"))

    def test_the_switches_say_the_same(self):
        way.choose("docs", "only")
        self.client.force_login(self.boss_)
        self.client.post("/ai/local/", {"action": "privacy", "allow_cloud_docs": "on", "index_max_mb": "20"})
        self.assertEqual((self.s().docs_first, self.s().allow_cloud_docs), ("", True))
        way.choose("docs", "outside")
        self.client.post("/ai/local/", {"action": "privacy", "index_max_mb": "20"})
        self.assertEqual(way.now(self.s(), "docs"), "only")


class Everywhere(WayBase):
    """Each place that picks an engine, really asked, with an outside AI set up and the door in every position."""
    def test_all_engines(self):
        from apps.agents import crew, plan                           # noqa: F401 — they must at least load
        from apps.beside import mind as beside
        from apps.buddy.models import BuddySettings
        from apps.flows import mind as flows
        from apps.ide import mind as ide
        from apps.ide.models import IdeSettings
        from apps.meetings import draft
        from apps.pocket import looks
        b = BuddySettings.get()
        b.engine = "outside"
        b.save()
        i = IdeSettings.get()
        i.engine = i.typing = "outside"
        i.save()
        for all_, docs_ in ((None, None), ("outside", "outside"), ("outside", "box"), ("outside", "only"), ("box", "outside"), ("box", "box"), ("box", "only"), ("only", None)):
            with self.subTest(all=all_, docs=docs_):
                if all_:
                    way.choose("all", all_)
                if docs_:
                    way.choose("docs", docs_)
                cache.delete_many(["meet:local", "buddy:local", "ide:local"])
                for which in ("build", "typing"):
                    for who in ("", str(self.kimi.pk)):
                        cfg, where, why = ide.engine(which, who)
                        self.assertTrue(cfg, why)
                        self.assertEqual(where, "box" if llm.is_local(cfg) else "outside")
                        if all_ == "only":
                            self.assertEqual(where, "box")
                for cfg, where in (easy.engine()[:2], pen.engine(True), pen.engine(False), minutes.engine()):
                    self.assertTrue(cfg)
                    if all_ == "only":
                        self.assertEqual(where, "box")
                self.assertTrue(flows.engine()[1])
                self.assertTrue(docs.engine())
                self.assertTrue(beside.engines()[0])
                beside.Head()
                looks.engine()
                draft.reader()
                draft.why()
                pen.ready(self.boss_)

    def test_easycode_opens(self):
        from apps.core.models import Module
        from apps.core.modules import invalidate
        for k in Module.objects.values_list("key", flat=True):
            Module.objects.filter(key=k).update(enabled=True)
        Module.objects.update_or_create(key="ide", defaults={"enabled": True})
        invalidate()
        self.client.force_login(self.boss_)
        for w in ("outside", "box", "only"):
            way.choose("all", w)
            self.assertEqual(self.client.get("/ide/-/data/").status_code, 200)


class Say(WayBase):
    def test_what_people_say(self):
        for t, want in {
            "close this box to local AI only": ("all", "only"), "Only use local AI model": ("all", "only"), "first use external AI model": ("all", "outside"), "first use internal AI model": ("all", "box"),
            "Use the box's AI first for documents": ("docs", "box"), "keep my documents in the box": ("docs", "only"), "don't use cloud AI": ("all", "only"), "external first, then local AI": ("all", "outside"),
            "Easy, please close the box": ("all", "only"), "open the box again": ("all", "open"), "allow outside AI to read documents": ("docs", "open"), "which AI do you use?": ("all", "state"),
            "which AI is best for this box?": ("all", "advice"), "local AI is very slow": ("all", "advice"), "how do I close the box to local AI only?": ("all", "state"),
        }.items():
            got = way.parse(t)
            self.assertEqual(got and (got["what"], got["way"]), want, t)
        for t in ("use the local AI to write a letter", "ask the outside AI what the weather is", "write a policy that we only use local AI models", "is the box ok?", "close the shop", "open the files on this box",
                  "don't close the box to local AI", "what is on the internet today", "which model of router is in the box?", "yes", ""):
            self.assertIsNone(way.parse(t), t)

    def easy(self, text, who=None):
        self.client.force_login(who or self.boss_)
        return self.client.post("/buddy/ask/", json.dumps({"text": text}), content_type="application/json").json()

    def test_closing_is_at_once_opening_asks(self):
        r = self.easy("close this box to local AI only")
        self.assertIn("closed", r["text"])
        self.assertTrue(self.s().local_only)
        self.assertTrue(AuditLog.objects.filter(action="ai-way", user=self.boss_).exists())
        r = self.easy("use outside AI first")
        self.assertIn("Shall I?", r["text"])
        self.assertTrue(self.s().local_only)                         # not yet
        self.easy("Yes, open it")
        self.assertEqual((self.s().local_only, self.s().first), (False, "outside"))
        self.assertFalse(self.s().allow_cloud_docs)                  # documents were not asked about
        self.easy("use outside AI first for documents")
        self.assertFalse(self.s().allow_cloud_docs)
        self.easy("yes")
        self.assertEqual((self.s().docs_first, self.s().allow_cloud_docs), ("outside", True))

    def test_only_admins(self):
        r = self.easy("close this box to local AI only", self.seller)
        self.assertIn("administrator", r["text"])
        self.assertFalse(self.s().local_only)
        self.client.force_login(self.seller)
        self.assertEqual(self.client.get("/ai/way/").status_code, 403)
        self.assertEqual(self.client.post("/ai/way/api/", "{}", content_type="application/json").status_code, 403)

    def test_a_small_box_is_told_what_it_costs(self):
        self.pace(8, 2)
        self.assertIn("five pages take it about 10 minutes", self.easy("only use local AI")["text"])

    def test_without_a_model_it_says_so(self):
        self.put(local_chat_model="")
        r = self.easy("close this box to local AI only")
        self.assertTrue(self.s().local_only)
        self.assertIn("silent", r["text"])

    def test_in_the_chat(self):
        self.client.force_login(self.boss_)
        r = self.client.post("/ai/", {"text": "Close this box to local AI only"}, HTTP_X_EHS_AJAX="1")
        self.assertTrue(self.s().local_only, r.content[:300])
        from apps.ai.models import Conversation
        c = Conversation.objects.get(pk=r.json()["conversation"])
        self.assertEqual([m.role for m in c.messages.order_by("created")], ["user", "assistant"])


class Page(WayBase):
    def test_page(self):
        self.client.force_login(self.boss_)
        self.assertContains(self.client.get("/ai/way/"), "wyBoot")
        r = self.post(do="choose", what="all", way="only").json()
        self.assertEqual((r["all"], r["docs"], r["closed"]), ("only", "only", True))
        self.assertEqual(self.post(do="choose", what="docs", way="box").status_code, 400)
        r = self.post(do="choose", what="all", way="box").json()
        self.assertIn("ask", r)
        self.assertTrue(self.s().local_only)
        self.assertEqual(self.post(do="choose", what="all", way="box", sure=True).json()["all"], "box")
        self.assertEqual(self.post(do="patience", seconds=300).json()["patience"], 300)
        for b in ({"do": "patience", "seconds": -1}, {"do": "choose", "what": "x", "way": "only"}, {"do": "zzz"}):
            self.assertEqual(self.post(**b).status_code, 400)
        self.assertIn("did not understand", self.post(do="say", text="dance").json()["say"]["text"])

    def test_advice(self):
        self.pace(8, 2)
        d = way.advice(hw=SMALL)
        self.assertEqual((d["level"], d["all"], d["docs"], d["known"]), ("crawl", "outside", "box", True))
        self.assertTrue(any("qwen3:0.6b" in h for h in d["hints"]))
        self.pace(900, 60)
        d = way.advice(hw=BIG)
        self.assertEqual((d["level"], d["all"], d["docs"]), ("quick", "box", "only"))
        self.put(local_chat_model="qwen3:4b")
        d = way.advice(hw=SMALL)
        self.assertEqual((d["level"], d["known"]), ("crawl", False))
        self.assertTrue(any("wants 8 GB" in h for h in d["hints"]))
        self.put(local_chat_model="")
        self.assertEqual(way.advice(hw=SMALL)["level"], "none")
        Member.objects.all().delete()
        self.put(model="", api_key_enc="", local_chat_model="qwen3:1.7b")
        self.assertEqual(way.advice(hw=SMALL)["all"], "")

    def test_measure(self):
        def chat(model, msgs, **k):
            local.note_rate({"model": model, "prompt_eval_count": 600, "prompt_eval_duration": 60e9, "eval_count": 90, "eval_duration": 30e9})
            return "ok", 690
        with mock.patch("apps.ai.local.chat", side_effect=chat):
            way.measure()
        self.assertEqual((local.rates("qwen3:1.7b")["read"], local.rates("qwen3:1.7b")["write"]), (10, 3))
        with mock.patch("apps.ai.local.chat", side_effect=local.LocalError("gone")):
            way.measure()
        self.assertEqual(cache.get(way.MEASURE)["state"], "failed")
        self.assertTrue(team.chain())
