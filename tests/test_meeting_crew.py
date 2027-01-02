"""The AI team in meetings: agents come and go (crew.py), the box learns (learn.py), Easy and the newspaper tell what waits (brief.py)."""
import datetime
import json
from unittest import mock

from django.core.cache import cache
from django.utils import timezone

from apps.ai.llm import LLMError
from apps.ai.models import AiSettings, KnowledgeChunk, Member, Talk
from apps.core.models import Module
from apps.meetings import brief, crew, draft, room, tasks, write
from apps.meetings.models import EarSettings, Lesson, Loan

from .test_meetings import MeetBase

ROOF = "We buy 12 sheets for the roof of the store, and Lamin brings them"
FOUND = {"decisions": [{"text": "Buy 12 sheets.", "src": [1]}]}
LAST = {"summary": "Sheets for the roof.", **FOUND, "actions": [{"text": "Lamin brings the sheets.", "who": "Lamin", "src": [1]}]}
LESSON = {"learn": [{"kind": "person", "text": "Lamin Touray looks after the store.", "src": [1]}, {"kind": "x", "text": "No.", "src": [1]}, {"kind": "habit", "text": "Invented.", "src": [99]}]}


class TeamBase(MeetBase):
    """A real AI team; only the models themselves are played."""
    def setUp(self):
        super().setUp()
        for m in ("ai", "files", "buddy"):
            Module.objects.update_or_create(key=m, defaults={"enabled": True})
        cache.delete("ai:desk:carry")
        s = AiSettings.get()
        s.enabled, s.provider, s.model = True, "moonshot", "kimi"
        s.set_key("k" * 20)
        s.save()
        self.may(True)
        for i, (n, pr, f) in enumerate((("Kimi", "moonshot", "sun"), ("Deep", "deepseek", "lilac"))):
            x = Member(name=n, provider=pr, model=n.lower(), order=i, fur=f)
            x.set_key("k" * 20)
            x.save()
        self.asked, self.says = [], []
        p = mock.patch("apps.ai.llm.one", side_effect=self.model)
        p.start()
        self.addCleanup(p.stop)

    def may(self, on):
        e = EarSettings.get()
        e.outside_ai = on
        e.save()

    def model(self, cfg, system, messages, tools=None, timeout=None):
        self.asked.append((cfg["name"], messages[0]["content"]))
        x = self.says.pop(0) if self.says else "{}"
        if isinstance(x, Exception):
            raise x
        return {"text": json.dumps(x) if isinstance(x, dict) else x, "usage": {"in": 100, "out": 20}, "tool_calls": [], "stop": ""}

    def talk(self, *answers, said=ROOF, **new):
        self.new(**new)
        self.say(said)
        self.says = list(answers)
        write.work(self.mid)

    def over(self, *answers, **new):
        """A meeting from the first word to the last page"""
        self.talk({}, **new)
        self.says = list(answers)
        self.do("finish")
        tasks.close(self.mid)


class Crew(TeamBase):
    def test_one_writes_along_until_the_last_page_and_goes_home(self):
        from apps.ai import desk
        self.talk(FOUND)
        x = Loan.objects.get()
        self.assertEqual((x.what, x.ended, x.tokens, x.name), ("live", None, 120, self.asked[0][0]))
        r = self.one()
        self.assertEqual((r["crew"], r["m"]["wrote"]), ([{"name": x.name, "fur": x.fur, "say": "writes along"}], [x.name]))
        self.assertEqual(desk.carry()[x.member], 1)
        self.assertIn("In a meeting", crew.busy()[x.member])
        self.say("The paint is blue and costs 400 dalasi at the market")
        write.work(self.mid)
        self.assertEqual(Loan.objects.count(), 1, "the same one stays")
        self.says = [LAST]
        self.do("finish")
        write.close(self.mid)
        x.refresh_from_db()
        self.assertEqual((x.what, bool(x.ended), desk.carry()[x.member]), ("close", True, 0))
        self.assertEqual({a[0] for a in self.asked}, {x.name}, "one hand from the first word to the last page")
        self.assertFalse(Loan.objects.filter(ended=None).exists())
        self.assertNotIn("roof", " ".join(Talk.objects.values_list("text", flat=True)).lower(), "the team page never tells what a meeting is about")

    def test_who_cannot_go_on_hands_over(self):
        e = LLMError("insufficient balance")
        e.status = 402
        self.talk(e, FOUND)
        a, b = Loan.objects.order_by("created")
        self.assertEqual((bool(a.ended), a.note, b.ended, {a.name, b.name}), (True, "has no credit left", None, {"Kimi", "Deep"}))
        self.assertTrue(Talk.objects.filter(kind="hand", name=a.name, to_name=b.name).exists())
        self.assertEqual(len(self.one()["m"]["decisions"]), 1)
        self.say("The paint is blue and costs 400 dalasi at the market")
        write.work(self.mid)
        self.assertEqual(self.asked[-1][0], b.name)

    def test_one_that_talks_nonsense_is_replaced(self):
        self.talk("I am sorry", FOUND)
        write.work(self.mid)
        self.assertEqual(len({a[0] for a in self.asked}), 2)
        self.assertEqual(len(self.one()["m"]["decisions"]), 1)

    def test_make_it_better_is_for_fresh_eyes(self):
        self.new()
        self.say(ROOF)

        def pen(**d):
            tid = self.X(self.a, f"m/{self.mid}/pen", {"what": "summary", **d})["id"]
            draft.work(*self.later[-1][1])
            return tid, self.X(self.a, f"m/{self.mid}/pen/{tid}")
        self.says = [{"text": "One."}, {"text": "Two."}]
        t, r = pen()
        _t, q = pen(how="better", base=t)
        self.assertEqual(({r["who"], q["who"]}, r["by"]), ({"Kimi", "Deep"}, "ai"))
        self.assertNotIn("mid", r)
        self.assertFalse(Loan.objects.filter(ended=None).exists())

    def test_only_agents_of_the_team_and_only_who_may(self):
        Member.objects.create(name="Near", provider="ollama", model="qwen", order=9)
        cfg, _w = write.engine()
        self.assertEqual([cfg["name"], *(c["name"] for c in cfg["relay"])], ["Kimi", "Deep", "Near"])
        self.may(False)
        cfg, where = write.engine()
        self.assertEqual((cfg["name"], cfg["relay"], where, draft.why()), ("Near", [], "box", ""))
        Member.objects.filter(name="Near").update(on=False)
        self.assertEqual((write.engine(), draft.why()), ((None, ""), "docs"))
        self.may(True)
        Member.objects.update(day_limit=10, tokens_today=20, day=timezone.localdate())
        self.assertEqual((write.engine(), draft.why()), ((None, ""), "full"))

    def test_nobody_is_forgotten_in_an_empty_room(self):
        self.talk(FOUND)
        crew.sweep()
        self.assertTrue(Loan.objects.filter(ended=None).exists())
        Loan.objects.update(updated=timezone.now() - datetime.timedelta(minutes=30))
        crew.sweep()
        self.assertFalse(Loan.objects.filter(ended=None).exists())


class Learning(TeamBase):
    def learned(self, c=None):
        return [r["text"] for r in self.X(c or self.a, "learned")["rows"]]

    def test_it_learns_and_uses_it_in_the_next_meeting(self):
        self.over(LAST, LESSON)
        self.assertEqual(self.learned(), ["Lamin Touray looks after the store."])
        self.assertEqual(self.learned(self.b), self.learned(), "Lamin was there, too")
        self.talk({}, title="Next", said="Who opens the store on Monday when the sheets come?")
        self.assertIn("Lamin Touray looks after the store.", self.asked[-1][1])

    def test_what_was_learned_among_few_stays_among_them(self):
        self.over(LAST, LESSON, users=[])
        self.assertEqual(self.learned(self.b), [])
        self.talk({}, title="With Lamin", said="Who opens the store on Monday when the sheets come?")
        self.assertNotIn("looks after the store", self.asked[-1][1], "Lamin was not there when it was learned")

    def test_forget_off_the_record_and_switch_off(self):
        self.over(LAST, LESSON)
        i = self.X(self.a, "learned")["rows"][0]["id"]
        self.X(self.b, "learned", {"id": i})
        self.X(self.a, "learned", {"id": i}, 400)
        self.over(LAST, LESSON, title="B")
        with room.change(Lesson.objects.get().meeting_id) as m:
            room.drop(m, {1})
        self.assertEqual(Lesson.objects.count(), 0)
        self.over(LAST, LESSON, title="C")
        self.assertEqual(Lesson.objects.count(), 1)
        self.X(self.as_(self.boss), "ears", {"do": "learn", "on": False})
        self.assertEqual((Lesson.objects.count(), EarSettings.get().learn), (0, False))
        self.over(LAST, LESSON, title="D")
        self.assertEqual(Lesson.objects.count(), 0)

    def test_a_corrected_name_is_remembered_without_ai(self):
        self.may(False)
        self.new()
        self.hear("We meet miss sisay in back our tomorrow", dev="a", n=16, at=1, dur=4)
        self.do("line", no=1, text="We meet Miss Ceesay in Bakau tomorrow")
        self.do("finish")
        write.close(self.mid)
        self.assertEqual(sorted(self.learned()), ["“Bakau” is right; the box heard “back our”.", "“Ceesay” is right; the box heard “sisay”."])
        self.assertEqual(self.asked, [])

    def test_ask_your_box_finds_minutes_only_for_who_was_there(self):
        from apps.ai import knowledge
        self.over(LAST, LESSON, users=[])
        hit = knowledge.search(self.awa, "sheets roof", sources=["meetings"])
        self.assertEqual([(f["source"], f["url"]) for f in hit], [("meetings", f"/files/meetings/{self.mid}/")])
        self.assertIn("Buy 12 sheets", hit[0]["text"])
        self.assertFalse(KnowledgeChunk.objects.filter(doc__source="meetings", text__contains="sheets").exists(), "sealed in the index")
        for u in (self.lamin, self.boss):
            self.assertEqual(knowledge.search(u, "sheets roof", sources=["meetings"]), [])


class Briefing(TeamBase):
    def paper(self, u, **setup):
        from apps.buddy import news, notices
        from apps.buddy.models import BuddyPerson, BuddySettings, Paper
        b = BuddySettings.get()
        b.enabled = b.news = True
        b.save()
        p, _ = BuddyPerson.objects.get_or_create(user=u)
        p.paper = notices.clean({"side": [], **setup})
        p.save()
        return news.write(Paper.objects.create(user=u, topics=[]))

    def test_a_new_paper_opens_with_the_briefing(self):
        from apps.buddy import notices
        from apps.buddy.public import context
        from apps.buddy.views import _side
        self.over(LAST, {"learn": []}, title="Roof")
        self.says = [{"title": "Twelve sheets for the store", "text": "Twelve sheets for the roof of the store are decided, and you bring them yourself this week."}]
        p = self.paper(self.lamin, mail={"box": True})
        g = _side(p, notices.clean({"side": []}))[0]
        self.assertEqual((p.status, g["title"], [i["title"] for i in g["items"]]), ("ready", "From your meetings", ["Twelve sheets for the store", "Waits for you", "Roof"]))
        self.assertIn("Lamin brings the sheets", g["items"][1]["say"])
        self.assertIn("Buy 12 sheets.", g["items"][2]["say"])
        self.assertNotIn("sheets", json.dumps(p.notices), "encrypted like the minutes")
        self.assertEqual(context(p)["side"], [], "never behind a public link")
        self.assertEqual(_side(p, notices.clean({"side": [], "meetings": False})), [])

    def test_nothing_to_tell_no_block_and_without_ai_the_facts(self):
        from apps.buddy import notices
        self.assertFalse(notices.from_meetings(self.lamin, notices.clean({})))
        self.assertEqual(self.paper(self.lamin).status, "failed")
        self.may(False)
        self.new()
        self.do("promise", text="Call the supplier", who="lamin", due=str(timezone.localdate()))
        self.assertTrue(notices.from_meetings(self.lamin, notices.clean({})))
        self.assertEqual(brief.unseal(self.paper(self.lamin).notices[0]["sealed"]), [{"title": "Waits for you", "say": "Call the supplier (today)."}])
        self.assertEqual(self.asked, [])

    def test_easy_and_the_bell_tell_what_waits(self):
        from apps.buddy import brain
        from apps.core import background
        self.over(LAST, {"learn": []})
        told = set()

        def once(k, ttl=0):
            return k not in told and not told.add(k)
        a = brief.pulse(self.lamin, once)
        self.assertEqual((len(a), a[0]["links"][0][1]), (1, f"/files/meetings/{self.mid}/"))
        self.assertIn("You promised: Lamin brings the sheets", a[0]["text"])
        self.assertEqual(brief.pulse(self.lamin, once), [], "once is enough")
        self.assertEqual(brief.pulse(self.boss, once), [], "was not in it")
        for q in ("What did I promise?", "what came out of my last meeting", "what waits for me"):
            self.assertEqual(next(x for x in brain.SKILLS if x["rx"].search(q))["name"], "meetings", q)
        self.assertIn("Lamin brings the sheets", brief.say(self.lamin)["text"])
        self.assertIn("You promised: Lamin brings the sheets", cache.get(background._feed_key(self.lamin.pk))[0]["text"])

    def test_late_and_today_are_said_in_the_morning(self):
        self.new()
        t = timezone.localdate()
        self.do("promise", text="Call the supplier", who="lamin", due=str(t))
        self.do("promise", text="Pay the painter", who="lamin", due=str(t - datetime.timedelta(days=2)))
        self.assertEqual(brief.first_words(self.lamin), "1 promise from your meetings is for today and 1 promise is late")
        self.assertEqual(brief.first_words(self.awa), "")
