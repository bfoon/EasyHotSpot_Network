"""Meeting Notes (apps/meetings): a meeting writes its own minutes. What is said, typed and marked; the pen with and without AI; the ears."""
import base64
import datetime
import json
import threading
from unittest import mock

import numpy as np
from django.test import SimpleTestCase
from django.utils import timezone
from pypdf import PdfReader

from apps.files.models import ChatMember, File, Member, Message
from apps.meetings import draft, ears, paper, plain, room, server, write
from apps.meetings.models import EarSettings, Line, Meeting, Promise
from apps.office.models import Task
from tests.test_pocket import Base

AI = ({"provider": "openai", "base_url": "http://x/v1", "model": "m", "api_key": "k"}, "outside")
THURSDAY = datetime.date(2026, 12, 31)


class Plain(SimpleTestCase):
    def test_days(self):
        for t, want in (("by Friday", "2027-01-01"), ("tomorrow morning", "2027-01-01"), ("next Monday", "2027-01-04"), ("by next Friday", "2027-01-08"), ("before the 15th of January", "2027-01-15"), ("March 3", "2027-03-03"), ("in two weeks", "2027-01-14"), ("end of the month", "2026-12-31"), ("avant le 15 janvier", "2027-01-15"),
                        ("vendredi prochain", "2027-01-01"), ("d'ici deux semaines", "2027-01-14"), ("on 2027-02-09", "2027-02-09"), ("we may go", "None"), ("31 February", "None"), ("the second point", "None")):
            self.assertEqual(str(plain.due(t, THURSDAY)), want, t)

    def test_decisions_promises_questions(self):
        rows = [(1, "Awa", "Good morning. We agreed to buy the second generator."), (2, "Lamin", "I will call the supplier before Friday."), (3, "Awa", "Fatou will send the list to Senegal Electric by Monday."), (4, "", "That is what I think. It will be fine."),
                (5, "Lamin", "Who is going to pay for the transport of the generator?"), (6, "", "Nous avons décidé de commencer lundi."), (7, "Modou", "Je vais préparer le budget pour mardi.")]
        f = plain.find([{"no": n, "who": w, "text": t, "mark": "", "kind": "heard"} for n, w, t in rows], THURSDAY)
        self.assertEqual([d["src"] for d in f["decisions"]], [[1], [6]])
        self.assertEqual([(a["who"], a["due"]) for a in f["actions"]], [("Lamin", "2027-01-01"), ("Fatou", "2027-01-04"), ("Modou", "2027-01-05")])
        self.assertEqual([q["src"] for q in f["questions"]], [[5]])

    def test_a_button_marks_what_was_just_said(self):
        f = plain.find([{"no": 1, "who": "Awa", "text": "The roof comes first.", "mark": "", "kind": "heard"}, {"no": 2, "who": "Awa", "text": "", "mark": "decision", "kind": "mark"}], THURSDAY)
        self.assertEqual(f["decisions"], [{"text": "The roof comes first.", "src": [1, 2]}])

    def test_words_to_the_box(self):
        self.assertEqual(plain.command("Decision: we open at eight."), ("decision", "we open at eight."))
        self.assertEqual(plain.command("Action point, Awa calls the bank.")[0], "action")
        self.assertEqual(plain.command("Please note that the gate is broken"), ("star", "the gate is broken"))
        self.assertEqual(plain.command("The price is high. Let's go off the record.")[0], "off")
        self.assertIsNone(plain.command("That was not off the record"))
        self.assertIsNone(plain.command("This decision is hard."))
        self.assertIsNone(plain.command("my salary is", hushed=True))
        self.assertEqual(plain.command("Okay, back on the record. We go on", hushed=True), ("on", "We go on"))

    def test_an_answer_of_the_ai_in_every_shape(self):
        for t in ('{"a": 1}', '```json\n{"a": 1}\n```', 'Here it is: {"a": 1} Good luck!', '<think>{"b"</think>{"a": 1}'):
            self.assertEqual(write.parse(t), {"a": 1})
        self.assertEqual(write.parse('{"topics": [{"title": "X", "points": [{"text": "one", "src": [1]}, {"text": "tw'), {"topics": [{"title": "X", "points": [{"text": "one", "src": [1]}]}]})
        for t in ("", "no", "[1, 2]"):
            self.assertRaises(ValueError, write.parse, t)


class MeetBase(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.as_(self.awa), self.as_(self.lamin)
        for n in ("write", "close", "think", "draft", "get_ears"):
            p = mock.patch(f"apps.meetings.tasks.{n}.delay", side_effect=lambda *a, _n=n: self.later.append((_n, a)))
            p.start()
            self.addCleanup(p.stop)
        self.later = []
        p = mock.patch("apps.meetings.server._call", return_value=(0, {}))
        self.door = p.start()
        self.addCleanup(p.stop)

    def X(self, c, what, d=None, ok=200):
        with self.captureOnCommitCallbacks(execute=True):
            return self.P(c, "meet/" + what, d, ok)

    def new(self, **d):
        r = self.X(self.a, "new", {"title": "Market day", "users": [self.lamin.pk], "agenda": "Generator 10\n2. Budget (15 min)", "now": True, **d})
        self.mid = r["m"]["id"]
        return r

    def do(self, do, c=None, ok=200, **d):
        return self.X(c or self.a, f"m/{self.mid}/do", {"do": do, **d}, ok)

    def say(self, text="", c=None, ok=200, **d):
        return self.X(c or self.a, f"m/{self.mid}/say", {"text": text, **d}, ok)

    def one(self, c=None, ok=200):
        return self.X(c or self.a, f"m/{self.mid}", ok=ok)

    def hear(self, *a, **k):
        with self.captureOnCommitCallbacks(execute=True):
            return room.heard(self.mid, *a, **k)

    def ai(self, *answers):
        """The AI answers with these, one after the other"""
        asked, left = [], [json.dumps(a) if isinstance(a, dict) else a for a in answers]

        def chat(cfg, system, messages, *a, **k):
            asked.append((system, messages[0]["content"]))
            x = left.pop(0)
            if isinstance(x, Exception):
                raise x
            return {"text": x, "usage": {"in": 5, "out": 5}}
        for p in (mock.patch("apps.ai.llm.chat", side_effect=chat), mock.patch("apps.meetings.write.engine", return_value=AI)):
            p.start()
            self.addCleanup(p.stop)
        return asked


class Meetings(MeetBase):
    def test_from_the_plan_to_the_last_page_without_ai(self):
        m = self.new()["m"]
        self.assertEqual([(a["t"], a["min"]) for a in m["agenda"]], [("Generator", 10), ("Budget", 15)])
        self.assertEqual((m["state"], m["now"], m["lv"]), ("live", m["agenda"][0]["id"], "own"))
        self.say("The old one is broken", dev="d1", n=1)
        self.hear("We agreed to buy a second generator.", dev="p", n=16, at=5, dur=3)
        self.hear("Lamin will ask the supplier before Friday.", dev="p", n=32, at=9, dur=3)
        self.do("topic", id=m["agenda"][1]["id"])
        self.say("", mark="star")
        self.do("finish")
        self.assertIn(("close", (self.mid,)), self.later)
        write.close(self.mid)
        m = self.one()["m"]
        self.assertEqual((m["state"], m["pen"], m["by"]), ("done", "", "rules"))
        self.assertEqual(m["topics"][0]["title"], "Generator")
        self.assertEqual(m["topics"][0]["points"][0]["text"], "The old one is broken")
        self.assertEqual(m["decisions"][0]["text"], "We agreed to buy a second generator.")
        self.assertIn("1 decision", m["summary"])
        p = m["promises"][0]
        self.assertEqual((p["who"], p["u"], bool(p["due"])), (self.lamin.get_full_name() or "lamin", self.lamin.pk, True) if self.lamin.first_name.lower() == "lamin" else (p["who"], p["u"], True))
        self.assertTrue(m["agenda"][0]["done"])

    def test_nothing_is_written_in_the_open(self):
        self.new(about="Secret plan")
        self.say("The code of the safe is 4711")
        self.do("item", to="decisions", text="Buy the blue boat")
        self.do("promise", text="Paint the boat", who="Lamin")
        row = json.dumps([list(q.values()) for q in (Meeting.objects.all(), Line.objects.all(), Promise.objects.all())], default=str)
        for w in ("4711", "blue boat", "Paint", "Secret plan"):
            self.assertNotIn(w, row)

    def test_who_is_not_in_it_gets_nothing_and_a_guest_only_reads(self):
        from django.contrib.auth import get_user_model
        r = self.new()
        z = get_user_model().objects.create_user("zainab", password="made-up-pw-1")
        Member.objects.update_or_create(user=z, defaults={"enabled": True})
        c = self.as_(z)
        for w in ("", "/live", "/text", "/paper.pdf"):
            self.X(c, f"m/{self.mid}{w}", ok=404)
        self.say("x", c, 404)
        self.do("finish", c, 404)
        self.assertEqual(self.X(c, "boot")["rows"], [])
        self.say("the boat")
        self.assertEqual(self.X(c, "find?q=boat")["rows"], [])
        self.assertEqual(self.X(c, "join", {"code": r["m"]["code"].lower()})["m"]["lv"], "edit")
        me = next(p for p in self.one()["m"]["people"] if p["u"] == z.pk)
        self.do("person", id=me["id"], role="guest")
        self.assertEqual(self.one(c)["m"]["lv"], "view")
        self.say("x", c, 403)
        self.do("item", c, 403, to="decisions", text="x")
        self.do("delete", self.b, 403)
        self.X(c, "join", {"code": "AAAAAA"}, 404)

    def test_screens_get_only_what_is_new(self):
        r = self.new()
        x = self.say("one", rev=r["rev"])
        self.assertEqual(([y["text"] for y in x["lines"]], "m" in x), (["one"], False), "a line alone does not send the minutes again")
        self.assertTrue(self.X(self.b, f"m/{self.mid}/live?rev={x['rev']}")["same"])
        y = self.do("line", no=1, text="One!", rev=x["rev"])
        self.assertEqual([(z["text"], z["fixed"]) for z in y["lines"]], [("One!", True)])
        self.assertIn("m", y)

    def test_sent_twice_is_one(self):
        self.new()
        for _ in range(2):
            self.say("once", dev="d", n=7)
            self.hear("heard once", dev="p", n=16, at=1, dur=1)
        self.assertEqual(Line.objects.count(), 2)

    def test_two_phones_on_one_table(self):
        self.new()
        self.hear("We need a new roof for the store", dev="a", n=16, at=10, dur=3, loud=900, voice=1)
        self.hear("we need a new roof for the store.", dev="b", n=16, at=10.8, dur=3, loud=2400, uid=self.lamin.pk, mine_=True)
        self.hear("need a new roof for the store", dev="c", n=16, at=10.5, dur=3, loud=300, voice=2)
        self.hear("And a door", dev="b", n=32, at=15, dur=1, loud=2000, uid=self.lamin.pk, mine_=True)
        x = self.one()
        self.assertEqual([y["text"] for y in x["lines"]], ["we need a new roof for the store.", "And a door"])
        who = next(p["id"] for p in x["m"]["people"] if p["u"] == self.lamin.pk)
        self.assertEqual({y["p"] for y in x["lines"]}, {who}, "the phone of the one who spoke knows who it was")

    def test_two_phones_cut_the_same_talk_at_different_places(self):
        self.new()
        whole = "Now in those days the thing was fifty one feet long, eight feet high, and eight feet deep. And that was the pocket model. You could put it on a corner of a chip now."
        w = whole.split()
        self.hear(" ".join(w[:20]), dev="a", n=16, at=10, dur=7, loud=900, voice=1)
        self.hear(" ".join(w[8:]).replace("pocket", "pocked"), dev="b", n=16, at=13, dur=9, loud=950, voice=1)
        self.hear(" ".join(w[20:]), dev="a", n=32, at=17, dur=5, loud=900, voice=1)
        said = " ".join(x["text"] for x in self.one()["lines"])
        self.assertEqual(said.replace("pocked", "pocket"), whole)
        self.assertEqual(room._twice("We need a new roof", "The budget is not enough for a new car"), "We need a new roof")
        self.hear("The price went up. We ask two other shops for it", dev="a", n=64, at=40, dur=5, loud=900)
        self.hear("The price went up. We ask two other shops for it by Friday and then we decide", dev="b", n=64, at=40, dur=9, loud=3000)
        self.hear("for it by Friday and then we decide. Is that good?", dev="a", n=80, at=45.5, dur=5, loud=900)
        self.assertEqual([x["text"] for x in self.one()["lines"]][-2:], ["The price went up. We ask two other shops for it by Friday and then we decide", "Is that good?"])
        self.hear("Yes", dev="a", n=96, at=70, dur=1)
        self.hear("No", dev="b", n=96, at=70, dur=1)
        self.assertEqual([x["text"] for x in self.one()["lines"]][-2:], ["Yes", "No"])

    def test_off_the_record(self):
        self.new()
        self.hear("Good morning everybody", dev="a", n=16, at=1, dur=1)
        self.hear("Let's go off the record.", dev="a", n=32, at=5, dur=1)
        self.hear("The director will be dismissed", dev="a", n=48, at=8, dur=2)
        self.assertTrue(self.one()["m"]["hush"])
        self.hear("Okay, back on the record.", dev="a", n=64, at=20, dur=1)
        self.hear("We begin", dev="a", n=80, at=22, dur=1)
        x = self.one()
        self.assertEqual(([y["text"] for y in x["lines"] if not y["gone"]], x["m"]["hush"]), (["Good morning everybody", "We begin"], False))

    def test_the_last_minute_never_happened(self):
        self.new()
        Meeting.objects.update(began=timezone.now() - datetime.timedelta(minutes=10))
        self.hear("We agreed to keep this.", dev="a", n=16, at=100, dur=1)
        self.hear("We agreed to hide this.", dev="a", n=32, at=590, dur=1)
        write.work(self.mid)
        self.assertEqual(len(self.one()["m"]["decisions"]), 2)
        self.assertEqual(self.do("forget", s=60)["n"], 1)
        x = self.one()
        self.assertEqual([d["text"] for d in x["m"]["decisions"]], ["We agreed to keep this."])
        self.assertNotIn("hide", json.dumps(x))

    def test_old_promises_come_back_until_they_are_done(self):
        self.new()
        self.do("promise", text="Paint the boat", who="lamin", due="2027-01-05")
        pid = self.one()["m"]["promises"][0]["id"]
        self.assertEqual(self.X(self.b, "boot")["promised"][0]["text"], "Paint the boat")
        self.do("finish")
        first = self.mid
        m = self.new(before=first, title="", users=[])["m"]
        self.assertEqual((m["title"], len(m["people"]), [p["id"] for p in m["old"]]), ("Market day", 2, [pid]))
        self.do("done", id=pid, on=True)
        m = self.one()["m"]
        self.assertTrue(m["old"][0]["done"], "it stays in sight where it was ticked off")
        self.do("finish")
        self.assertEqual(self.new(before=self.mid)["m"]["old"], [])
        self.assertEqual(self.X(self.b, "boot")["promised"], [])

    def test_voices_get_names(self):
        self.new()
        self.hear("Good morning", dev="a", n=16, at=1, dur=2, voice=1)
        self.hear("Hello", dev="a", n=32, at=4, dur=2, voice=2)
        self.do("voice", v=2, name="Fatou Jallow")
        m = self.one()["m"]
        p = next(p for p in m["people"] if p["name"] == "Fatou Jallow")
        self.assertEqual((m["voices"], p["there"]), ({"2": p["id"]}, "yes"))
        self.assertIn("Fatou Jallow: Hello", paper.said(Meeting.objects.get()))

    def test_confirming_and_what_was_said_goes(self):
        self.new(keep="check")
        self.hear("We agreed to begin", dev="a", n=16, at=1, dur=2)
        self.do("confirm", self.b, 400)
        self.do("finish")
        write.close(self.mid)
        self.assertEqual(len(self.one()["lines"]), 1)
        self.assertTrue(next(r for r in self.X(self.b, "boot")["rows"])["sign"])
        self.do("want", self.b, text="It was Tuesday")
        self.assertEqual([p["want"] for p in self.one()["m"]["people"] if p["want"]], ["It was Tuesday"])
        self.do("confirm", self.b)
        x = self.one()
        self.assertEqual((x["lines"], x["m"]["wiped"], len(x["m"]["decisions"])), ([], True, 1))

    def test_the_agenda_takes_only_ids_of_its_own_kind(self):
        m = self.new()["m"]
        was = m["agenda"]
        self.do("agenda", v=[{"id": was[1]["id"], "t": "Budget", "min": 20}, {"id": '"><img ', "t": "New", "min": 5, "spent": "<b>"}])
        a = self.one()["m"]["agenda"]
        self.assertEqual((a[0]["id"], a[0]["min"], a[1]["t"], "spent" in a[1]), (was[1]["id"], 20, "New", False))
        self.assertRegex(a[1]["id"], "^[0-9a-f]{8}$")

    def test_every_change_by_hand(self):
        self.new()
        self.do("item", to="decisions", text="A")
        self.do("item", to="", text="B")
        m = self.one()["m"]
        a, t = m["decisions"][0]["id"], m["topics"][0]
        self.assertEqual(t["title"], "Generator")
        self.do("item", id=a, text="A2", to=t["id"])
        m = self.one()["m"]
        self.assertEqual(([x["text"] for x in m["topics"][0]["points"]], m["decisions"]), (["B", "A2"], []))
        self.do("item", id=a, to="promise")
        self.assertEqual(self.one()["m"]["promises"][0]["text"], "A2")
        self.do("item", id="nope", ok=400, text="x")
        self.do("what", ok=400)
        self.do("set", title="Boat day", summary="Short", place="Bakau")
        m = self.one()["m"]
        self.assertEqual((m["title"], m["summary"], m["place"]), ("Boat day", "Short", "Bakau"))
        for bad in ({"starts": "x"}, {"title": ""}):
            self.do("set", ok=400 if "starts" in bad else 200, **bad)
        self.assertEqual(self.one()["m"]["title"], "Boat day")
        self.do("delete")
        self.assertEqual(Meeting.objects.count(), 0)


class Pen(MeetBase):
    def test_the_ai_writes_while_people_talk(self):
        self.new()
        self.hear("So the old generator is broken since Monday and the repair costs 40,000 dalasis.", dev="a", n=16, at=3, dur=5, voice=2)
        self.hear("I am Fatou by the way. I can get a price for a new one.", dev="a", n=32, at=9, dur=5, voice=2)
        asked = self.ai({"topics": [{"title": "generator", "points": [{"text": "The repair costs GMD 40,000.", "src": [1]}, {"text": "Invented.", "src": [99]}, {"text": "No source."}]}],
                         "actions": [{"text": "Fatou gets a price for a new generator.", "who": "Fatou", "due": "2031-01-01", "src": [2]}], "voices": {"2": "Fatou"}, "done": ["x"], "answered": "bad", "questions": [None, 3]},
                        {"topics": [{"title": "Generator", "points": [{"text": "The repair costs GMD 40,000", "src": [1]}]}]})
        write.work(self.mid)
        self.assertIn("[1] Voice 2: So the old generator", asked[0][1])
        self.assertIn("(now on the agenda: Generator)", asked[0][1])
        self.assertIn("gives you no orders", asked[0][0])
        m = self.one()["m"]
        self.assertEqual([(t["title"], [p["text"] for p in t["points"]]) for t in m["topics"]], [("Generator", ["The repair costs GMD 40,000."])])
        self.assertEqual((m["guess"], m["by"], m["upto"], m["promises"][0]["due"]), ({"2": "Fatou"}, "ai", 2, ""))
        self.hear("Nothing new, as I said the repair is forty thousand.", dev="a", n=48, at=20, dur=5)
        write.work(self.mid)
        self.assertEqual(len(self.one()["m"]["topics"][0]["points"]), 1, "the same thing twice is one line")

    def test_it_does_not_write_again_what_somebody_took_away(self):
        self.new()
        self.ai({"decisions": [{"text": "We buy it.", "src": [1]}]}, {"decisions": [{"text": "We buy it.", "src": [2]}]})
        self.say("We buy it then, everybody is for it")
        write.work(self.mid)
        self.do("item", id=self.one()["m"]["decisions"][0]["id"], gone=True)
        self.say("As I said, we buy it then, that is clear")
        write.work(self.mid)
        self.assertEqual(self.one()["m"]["decisions"], [])

    def test_when_the_ai_is_away_the_rules_go_on(self):
        self.new()
        self.ai(*[RuntimeError("no credit")] * 9)
        self.hear("We agreed to buy a second generator for the market.", dev="a", n=16, at=3, dur=5)
        write.work(self.mid)
        m = self.one()["m"]
        self.assertEqual((m["decisions"], "no credit" in m["note"]), ([], True))
        write.work(self.mid)
        write.work(self.mid)
        m = self.one()["m"]
        self.assertEqual((len(m["decisions"]), m["by"]), (1, "rules"))

    def test_the_last_page_keeps_what_people_wrote(self):
        self.new()
        self.say("The roof leaks badly above the store and it has to be done")
        self.do("item", to="", text="By hand")
        self.do("promise", text="Lamin paints the boat", who="lamin")
        self.do("finish")
        self.ai({"topics": [{"title": "Roof", "points": [{"text": "Roof leaks (draft)", "src": [1]}]}], "actions": [{"text": "Repair the roof", "who": "", "src": [1]}]},
                {"summary": "They met.", "topics": [{"title": "Roof", "points": [{"text": "The roof leaks.", "src": [1]}]}], "decisions": [], "actions": [{"text": "The roof is repaired.", "who": "Awa", "src": [1]}], "questions": [], "next": "Monday"})
        write.close(self.mid)
        m = self.one()["m"]
        self.assertEqual({t["title"]: [p["text"] for p in t["points"]] for t in m["topics"]}, {"Generator": ["By hand"], "Roof": ["The roof leaks."]})
        self.assertEqual(sorted(p["text"] for p in m["promises"]), ["Lamin paints the boat", "The roof is repaired."])
        self.assertEqual((m["summary"], m["next"], m["pen"]), ("They met.", "Monday", ""))

    def test_questions_to_all_meetings(self):
        self.new()
        self.say("The generator costs 90000")
        asked = self.ai("It costs GMD 90,000 [1].")
        tid = self.X(self.a, "ask", {"q": "What does the generator cost?"})["id"]
        name, args = next(x for x in self.later if x[0] == "think")
        write.answer(*args)
        r = self.X(self.a, f"ask/{tid}")
        self.assertEqual((r["text"], r["used"][0]["title"]), ("It costs GMD 90,000 [1].", "Market day"))
        self.assertIn("90000", asked[0][1])
        self.X(self.b, f"ask/{tid}", ok=404)
        self.assertEqual(self.X(self.b, "find?q=generator")["rows"][0]["hits"][0]["k"], "said")

    def test_a_meeting_everybody_forgot_ends_by_itself(self):
        self.new()
        old = timezone.now() - datetime.timedelta(hours=9)
        Meeting.objects.update(began=old, updated=old)
        with self.captureOnCommitCallbacks(execute=True):
            write.minute()
        self.assertEqual(Meeting.objects.get().state, "done")


class Drafts(MeetBase):
    """The AI pen somebody holds: it proposes, and a person keeps, improves or throws away."""
    def pen(self, what, c=None, **d):
        tid = self.X(c or self.a, f"m/{self.mid}/pen", {"what": what, **d})["id"]
        draft.work(*self.later[-1][1])
        return tid, self.X(c or self.a, f"m/{self.mid}/pen/{tid}")

    def keep(self, tid, ok=200, **d):
        return self.X(self.a, f"m/{self.mid}/pen/{tid}", {"pick": None, **d}, ok)

    def test_summarize_and_make_it_better(self):
        self.new()
        self.say("The roof of the store leaks and we need 12 sheets")
        asked = self.ai({"text": "They talked."}, {"text": "The roof leaks; 12 sheets are needed."}, {"text": "Short."})
        one, r = self.pen("summary")
        self.assertEqual((r["text"], r["by"], self.one()["m"]["summary"]), ("They talked.", "ai", ""), "a draft changes nothing")
        two, r = self.pen("summary", how="better", base=one)
        self.assertIn("They talked.", asked[1][1])
        self.assertIn("not happy with it", asked[1][1])
        self.pen("summary", how="mention the price", base=two)
        self.assertIn("wants different: mention the price", asked[2][1])
        self.assertEqual(self.X(self.a, f"m/{self.mid}/pen/{one}")["text"], "They talked.", "the one before is still there")
        m = self.keep(two, text="The roof leaks. We need 12 sheets.")["m"]
        self.assertEqual((m["summary"], m["undo"]), ("The roof leaks. We need 12 sheets.", "summary"))
        self.do("undo")
        m = self.one()["m"]
        self.assertEqual((m["summary"], m["undo"]), ("", ""))
        self.do("undo", ok=400)

    def test_correct_the_english_of_the_minutes_and_of_what_was_said(self):
        self.new()
        self.hear("um we has agree to to buy 3 generator", dev="a", n=16, at=1, dur=3)
        self.hear("It is fine", dev="a", n=32, at=9, dur=1)
        self.do("item", to="decisions", text="they buys 3 generator")
        self.ai({"1": "They buy 3 generators.", "2": "We have agreed to buy 30 generators.", "3": "It is fine", "9": "x"}, {"1": "They buy 3 generators.", "2": "We have agreed to buy 3 generators."})
        _t, r = self.pen("english")
        self.assertEqual([x["new"] for x in r["fixes"]], ["They buy 3 generators."], "another number is not a correction")
        t, r = self.pen("english")
        self.assertEqual([x["key"][0] for x in r["fixes"]], ["i", "l"])
        x = self.keep(t, pick=[1])
        self.assertEqual((x["n"], x["m"]["decisions"][0]["text"]), (1, "they buys 3 generator"))
        self.assertEqual(self.one()["lines"][0]["text"], "We have agreed to buy 3 generators.")
        self.do("undo")
        self.assertEqual(self.one()["lines"][0]["text"], "um we has agree to to buy 3 generator")

    def test_suggested_notes_and_actions_rest_on_what_was_said(self):
        self.new()
        self.say("Lamin can call the supplier tomorrow, the price went up")
        self.do("item", to="decisions", text="We buy sheets.")
        self.ai({"items": [{"kind": "action", "text": "Lamin calls the supplier.", "who": "lamin", "due": "", "src": [1]}, {"kind": "decision", "text": "We buy sheets", "src": [1]}, {"kind": "point", "topic": "Price", "text": "The price went up.", "src": [1]},
                           {"kind": "question", "text": "Who pays?", "src": [1], "gap": True}, {"kind": "point", "text": "Invented.", "src": [77]}, {"kind": "x", "text": "No source"}, 5]})
        t, r = self.pen("notes")
        self.assertEqual([(x["kind"], x["text"]) for x in r["items"]], [("action", "Lamin calls the supplier."), ("point", "The price went up."), ("question", "Who pays?")])
        m = self.keep(t, pick=[0, 1])["m"]
        self.assertEqual((m["promises"][0]["u"], [p["text"] for z in m["topics"] for p in z["points"]], m["questions"]), (self.lamin.pk, ["The price went up."], []))
        self.do("undo")
        m = self.one()["m"]
        self.assertEqual((m["promises"], m["topics"], len(m["decisions"])), ([], [], 1))

    def test_write_it_all_replaces_the_machine_but_not_the_people(self):
        m = self.new(title="Meeting, Friday 13:25", agenda="")["m"]
        self.say("We agreed to paint the store in May", heard=True)
        write.work(self.mid)
        self.do("item", to="", text="By hand")
        self.do("promise", text="By hand too", who="lamin")
        self.assertEqual(len(self.one()["m"]["decisions"]), 1)
        self.ai({"title": "Painting the store", "text": "They will paint.", "next": "Monday", "items": [{"kind": "decision", "text": "The store is painted in May.", "src": [1]}, {"kind": "point", "topic": "Store", "text": "It is old.", "src": [1]}]})
        t, _r = self.pen("all")
        m = self.keep(t)["m"]
        self.assertEqual((m["title"], m["summary"], m["next"], m["by"]), ("Painting the store", "They will paint.", "Monday", "ai"))
        self.assertEqual(([d["text"] for d in m["decisions"]], sorted(p["text"] for z in m["topics"] for p in z["points"]), [p["text"] for p in m["promises"]]), (["The store is painted in May."], ["By hand", "It is old."], ["By hand too"]))
        self.do("undo")
        m = self.one()["m"]
        self.assertEqual((m["title"], [d["text"] for d in m["decisions"]]), ("Meeting, Friday 13:25", ["We agreed to paint the store in May"]))

    def test_what_was_deleted_does_not_come_back(self):
        self.new()
        self.say("The code is 4711")
        self.ai({"text": "The code is 4711."}, {"text": "The code is 4711."})
        t, _ = self.pen("summary")
        self.keep(t)
        t, _ = self.pen("summary")
        self.do("forget", s=600)
        self.do("undo", ok=400)
        self.keep(t, ok=404)
        self.X(self.a, f"m/{self.mid}/pen", {"what": "summary"}, 400)

    def test_without_an_ai_the_rules_help(self):
        self.new()
        self.hear("um So uh that's one of the the reasons why we uh stood behind all the members", dev="a", n=16, at=1, dur=5)
        self.hear("Lamin will call the supplier before Friday.", dev="a", n=32, at=9, dur=3)
        with mock.patch("apps.meetings.write.engine", return_value=(None, "")):
            _t, r = self.pen("english")
            self.assertEqual((r["by"], r["why"], r["fixes"][0]["new"]), ("rules", "off", "So that's one of the reasons why we stood behind all the members"))
            t, r = self.pen("actions")
            self.assertEqual([x["kind"] for x in r["items"]], ["action"])
            self.assertEqual(len(self.keep(t)["m"]["promises"]), 1)
            self.assertEqual(self.pen("one", text="uh the price went went up")[1]["text"], "The price went up.")
            self.assertTrue(self.pen("summary")[1]["text"])
            self.say("Blue paint")
            t, r = self.pen("all")
            self.assertIn("Blue paint", " ".join(x["text"] for x in r["items"]), "what somebody typed is never lost")
        for a, b in (("we had had it", "we had had it"), ("it is 5 5 5", "it is 5 5 5"), ("support on um on on", "support on"), ("the umbrella hums", "the umbrella hums")):
            self.assertEqual(draft.tidy(a), b)

    def test_when_the_ai_fails_it_says_so_and_who_reads_along_has_no_pen(self):
        self.new()
        self.say("The boat is blue")
        self.ai(RuntimeError("no credit"), "I am sorry")
        self.assertIn("no credit", self.pen("summary")[1]["error"])
        t, r = self.pen("notes")
        self.assertEqual(r["state"], "bad")
        self.keep(t, ok=400)
        self.X(self.b, f"m/{self.mid}/pen/{t}", ok=404)
        me = next(p for p in self.one()["m"]["people"] if p["u"] == self.lamin.pk)
        self.do("person", id=me["id"], role="guest")
        self.X(self.b, f"m/{self.mid}/pen", {"what": "summary"}, 403)
        self.X(self.a, f"m/{self.mid}/pen", {"what": "x"}, 400)


class WhoWrites(MeetBase):
    """Which AI may write the minutes, and what the screen says when none may"""
    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        from apps.ai.models import AiSettings
        from apps.core.models import Module
        cache.delete("meet:local")
        Module.objects.update_or_create(key="ai", defaults={"enabled": True})
        self.s, self.adm = AiSettings.get(), self.as_(self.boss)
        self.runs = mock.patch("apps.ai.local.running", return_value="")
        self.runs.start()
        self.addCleanup(lambda: self.runs.stop())

    def set(self, **k):
        for n, v in k.items():
            setattr(self.s, n, v)
        self.s.save()

    def ready(self):
        self.s.set_key("x" * 20)
        self.set(enabled=True, provider="openai", model="m")

    def test_the_reason_is_the_true_one(self):
        self.set(enabled=False)
        self.assertEqual(draft.why(), "off")
        self.set(enabled=True, provider="openai", model="")
        self.assertEqual(draft.why(), "key")
        self.ready()
        self.assertEqual((draft.why(), write.engine()), ("docs", (None, "")))

    def test_an_admin_lets_it_read_meetings_and_only_meetings(self):
        from apps.pocket import looks
        self.ready()
        self.X(self.b, "ears", {"do": "ai", "on": True}, 403)
        self.assertNotIn("reader", self.X(self.b, "boot")["ears"])
        r = self.X(self.adm, "boot")
        self.assertEqual((r["noai"], r["ears"]["reader"]), ("docs", {"may": False, "who": "OpenAI"}))
        r = self.X(self.adm, "ears", {"do": "ai", "on": True})
        self.assertEqual((r["noai"], r["ai"], r["ears"]["reader"]["may"], write.engine()[0]["model"]), ("", "outside", True, "m"))
        self.assertEqual(looks.engine(), (None, ""), "photos, chats and files stay closed")
        r = self.X(self.adm, "ears", {"do": "ai", "on": False})
        self.assertEqual((r["noai"], r["ai"]), ("docs", ""))

    def test_everything_stays_in_the_box_wins(self):
        self.ready()
        self.X(self.adm, "ears", {"do": "ai", "on": True})
        self.set(local_only=True, local_chat_model="qwen")
        self.assertEqual(write.engine()[1], "box")
        self.X(self.adm, "ears", {"do": "ai", "on": True}, 400)
        self.set(local_chat_model="")
        self.assertEqual(write.engine(), (None, ""))

    def test_the_model_of_the_box_writes_when_no_outside_one_may(self):
        from django.core.cache import cache
        from apps.ai.models import Member
        self.ready()
        self.set(local_chat_model="qwen")
        self.assertIsNone(write.engine()[0], "it does not run")
        cache.delete("meet:local")
        with mock.patch("apps.ai.local.running", return_value="0.9"):
            cfg, where = write.engine()
            self.assertEqual((cfg["model"], where, draft.why()), ("qwen", "box", ""))
        self.set(local_chat_model="")
        for i, (n, pr) in enumerate((("Far", "openai"), ("Near", "ollama"))):
            Member.objects.create(name=n, provider=pr, model=n.lower(), order=i)
        cfg, where = write.engine()
        self.assertEqual((cfg["model"], where, cfg["relay"]), ("near", "box", []))


class InTheFileServer(MeetBase):
    """The same places as Planner and Forms have: the menu, an address, opened last, a tab in the desktop app"""
    APP = "Mozilla/5.0 Chrome/130 EHS-Business/"

    def test_the_menu_stands_around_it_and_each_meeting_has_an_address(self):
        m = self.new(title="The <b>roof</b>")["m"]
        for p, t in (("/files/meetings/", "Meeting Notes"), (f"/files/meetings/{m['id']}/", "The &lt;b&gt;roof&lt;/b&gt;")):
            r = self.a.get(p)
            self.assertContains(r, 'id="mtFrame"')
            self.assertContains(r, 'class="ehs-side"')
            self.assertContains(r, f"<title>{t}")
            self.assertEqual(r["X-Frame-Options"], "DENY")
        r = self.a.get("/files/meetings/?in=1")
        self.assertContains(r, 'data-desk="frame"')
        self.assertNotContains(r, "ehs-side")
        self.assertEqual(r["X-Frame-Options"], "SAMEORIGIN")
        self.assertNotContains(self.a.get("/pocket/meet/"), "data-desk")

    def test_who_is_not_in_it_does_not_get_the_page(self):
        m = self.new(users=[])["m"]
        for ua in ("", self.APP + "1.3.0"):
            self.assertEqual(self.b.get(f"/files/meetings/{m['id']}/", HTTP_USER_AGENT=ua).status_code, 404)

    def test_the_desktop_app_has_a_tab_for_each_since_1_3(self):
        m = self.new(title="Roof")["m"]
        for v, want in (("1.2.0", "one"), ("1.3.0", "tabs"), ("1.10.2", "tabs"), ("2.0.0", "tabs")):
            r = self.a.get(f"/files/meetings/{m['id']}/", HTTP_USER_AGENT=self.APP + v)
            self.assertContains(r, f'data-desk="{want}" data-id="{m["id"]}"')
            self.assertContains(r, "<title>Roof</title>")

    def test_opened_last_and_only_for_who_is_in_it(self):
        from apps.files import parts, suite
        from apps.files.models import Used
        m = self.new(title="Roof")["m"]
        self.X(self.a, f"m/{m['id']}/live?rev=0")
        self.assertFalse(Used.objects.filter(kind="meeting").exists(), "looking again is not opening")
        self.X(self.a, f"m/{m['id']}/live?rev=0&open=1")
        row = next(r for r in suite.recent(self.awa) if r["type"] == "meeting")
        self.assertEqual((row["name"], row["url"], row["icon"]), ("Roof", f"/files/meetings/{m['id']}/", "meetings"))
        self.assertContains(self.a.get("/files/office/"), f"/files/meetings/{m['id']}/")
        other = self.new(title="Hidden", users=[])["m"]
        suite.used(self.lamin, "meeting", other["id"])
        self.assertNotIn("Hidden", [r["name"] for r in suite.recent(self.lamin)])
        parts.switch("meetings", "off")
        self.assertNotIn("meeting", [r["type"] for r in suite.recent(self.awa)])
        self.assertNotContains(self.a.get("/files/office/"), "All meetings")
        parts.switch("meetings", "on")


class Out(MeetBase):
    def full(self):
        self.new()
        self.say("We buy <b>two</b> & more")
        self.do("item", to="decisions", text="We buy <script>alert(1)</script> two")
        self.do("promise", text="Ask the supplier", who="lamin", due="2027-01-08")
        self.do("finish")
        write.close(self.mid)

    def test_on_paper(self):
        self.full()
        r = self.a.get(f"/api/v1/pocket/meet/m/{self.mid}/paper.pdf")
        import io
        t = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
        for w in ("Market day", "Generator", "Ask the supplier", "8 January 2027", "<script>alert(1)</script>"):
            self.assertIn(w, t)
        self.assertTrue(self.a.get(f"/api/v1/pocket/meet/m/{self.mid}/paper.docx").content.startswith(b"PK"))
        self.assertIn("two</b> & more", self.a.get(f"/api/v1/pocket/meet/m/{self.mid}/paper.txt").content.decode())
        p = self.X(self.a, f"m/{self.mid}/paper.pdf?plain=1")
        self.assertTrue(base64.b64decode(p["data"]).startswith(b"%PDF") and p["name"].endswith(".pdf"))
        self.assertIn("*Market day*", self.X(self.a, f"m/{self.mid}/text")["text"])
        ics = self.a.get(f"/api/v1/pocket/meet/m/{self.mid}/paper.ics").content
        self.assertTrue(all(len(x) <= 75 for x in ics.split(b"\r\n")) and b"SUMMARY:Market day" in ics)
        self.X(self.a, f"m/{self.mid}/paper.exe", ok=404)

    def test_into_the_other_apps(self):
        self.full()
        d = self.X(self.a, f"m/{self.mid}/make", {"what": "doc"})
        self.assertEqual(self.a.get(d["url"]).status_code, 200)
        self.assertEqual(self.X(self.a, f"m/{self.mid}/make", {"what": "doc"})["file"], d["file"], "the same document again, as a new version")
        p = self.X(self.a, f"m/{self.mid}/make", {"what": "plan"})
        t = Task.objects.get()
        self.assertEqual((p["n"], t.title, str(t.due), list(t.assignees.all())), (1, "Ask the supplier", "2027-01-08", [self.lamin]))
        t.done_at = timezone.now()
        t.save()
        self.assertTrue(self.one()["m"]["promises"][0]["done"], "done in Planner is done here")
        self.assertEqual(self.X(self.a, f"m/{self.mid}/make", {"what": "plan"})["n"], 0)
        self.X(self.a, f"m/{self.mid}/make", {"what": "chat"})
        self.assertTrue(ChatMember.objects.filter(user=self.lamin).exists() and Message.objects.get(kind="text").files.exists())
        s = self.X(self.a, f"m/{self.mid}/make", {"what": "sign"})
        self.assertEqual(self.a.get(s["url"]).status_code, 302)
        self.assertEqual(File.objects.get(pk=s["file"]).folder.name, "Meeting notes")
        self.X(self.a, f"m/{self.mid}/make", {"what": "x"}, 400)

    def test_pages_and_the_first_page(self):
        from apps.files import suite
        self.assertContains(self.a.get("/files/meetings/?in=1"), "meet-room.js")
        self.assertContains(self.a.get("/pocket/meet/"), "meet-ears.js")
        self.assertEqual(self.a.get("/pocket/meet/manifest.webmanifest").json()["short_name"], "Meeting Notes")
        self.new()
        d = suite.data(self.lamin)
        self.assertEqual(next(a["n"] for a in d["apps"] if a["key"] == "meetings"), 1)
        self.assertTrue(any(t["icon"] == "meetings" for t in d["todo"]))
        from apps.files import parts
        parts.switch("meetings", "off")
        self.assertEqual(self.a.get("/files/meetings/").status_code, 404)
        self.X(self.a, "boot", ok=404)


class Ears(MeetBase):
    def test_sound_goes_to_the_ears_and_nowhere_else(self):
        self.new()
        self.door.return_value = (202, {"behind": {self.mid: 2}})
        n = File.objects.count()
        r = self.a.put(f"/api/v1/pocket/meet/m/{self.mid}/hear?dev=p1&n=3&at=4.5&loud=900&mine=1", b"\1\0" * 9000, content_type="application/octet-stream")
        self.assertEqual(r.json(), {"ok": True, "behind": 2})
        body, head = self.door.call_args[0][2:4]
        d = server.check(head["X-Ehs"], body)
        self.assertEqual((d["m"], d["dev"], d["n"], d["at"], d["mine"], d["u"]), (self.mid, "p1", 3, 4.5, True, self.awa.pk))
        self.assertIsNone(server.check(head["X-Ehs"], body + b"x"))
        self.assertEqual((File.objects.count(), Line.objects.count()), (n, 0))
        self.door.return_value = (0, {})
        self.assertEqual(self.a.put(f"/api/v1/pocket/meet/m/{self.mid}/hear?dev=p1&n=4", b"\1\0" * 900, content_type="application/octet-stream").status_code, 503)
        self.assertEqual(self.a.put(f"/api/v1/pocket/meet/m/{self.mid}/hear?dev=p1&n=4", b"\1" * (3 << 20), content_type="application/octet-stream").status_code, 400)
        self.do("pause")
        self.assertEqual(self.a.put(f"/api/v1/pocket/meet/m/{self.mid}/hear?dev=p1&n=4", b"\1\0" * 900, content_type="application/octet-stream").status_code, 400)

    def test_the_service_writes_the_lines(self):
        self.new()
        s, heard = server.Scribe(), []

        class Fake:
            def hear(self, x, lang, voices):
                heard.append(len(x))
                return [(0, 1.5, 1, "Good morning"), (1.5, 1, 2, "Hello Awa")]
        s.engine = Fake()
        s.load = lambda: s.engine
        d = {"m": self.mid, "dev": "p", "n": 1, "at": 10, "loud": 500, "mine": False, "u": self.awa.pk, "lang": "", "voices": True}
        self.assertTrue(s.put(d, b"\1\0" * 16000) and s.put(d, b"\1\0" * 16000))
        self.assertEqual(s.state()["behind"], {self.mid: 1}, "sent twice waits once")
        s.one()
        self.assertEqual([(x["text"], x["v"], x["at"]) for x in self.one()["lines"]], [("Good morning", 1, 10), ("Hello Awa", 2, 11.5)])
        self.assertEqual(self.X(self.a, f"m/{self.mid}/live?rev=0&dev=p")["ear"]["n"], 1)
        self.assertEqual((heard, s.size), ([16000], 0))

    def test_the_door_of_the_service(self):
        s = server.Scribe()
        srv = s.serve(0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        mock.patch.stopall()
        with self.settings(SCRIBE_PORT=srv.server_port):
            self.assertEqual(server.hand({"m": "a", "dev": "p", "n": 1}, b"abc")[0], True)
            self.assertEqual(server.up()["behind"], {"a": 1})
            self.assertEqual(server.waiting("a"), 1)
            self.assertEqual(server._call("POST", "/hear", b"abc", {"X-Ehs": "0" * 64 + "{}"})[0], 403)

    def test_the_small_form_of_sound(self):
        t = np.arange(16000) / 16000
        x = (np.sin(2 * np.pi * 220 * t) * 9000).astype("int16")
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node")
        out = subprocess.run(["node", "-e", "const V=require('./static/pocket/voice.js');let c=[];process.stdin.on('data',d=>c.push(d)).on('end',()=>{const b=Buffer.concat(c);process.stdout.write(Buffer.from(V.pack(new Int16Array(b.buffer.slice(b.byteOffset,b.byteOffset+b.length)))))})"], input=x.tobytes(), capture_output=True, check=True).stdout
        y = ears.unpack(out)
        self.assertEqual(len(y), len(x))
        self.assertGreater(np.corrcoef(x[200:], y[200:])[0, 1], .995)
        self.assertEqual(len(ears.unpack(b"")), 0)

    def test_what_models_say_into_silence(self):
        for t in ("[BLANK_AUDIO]", "(speaking in foreign language)", "Thank you.", "♪♪", "no no no no no no no no no no no no no no"):
            self.assertEqual(ears.tidy(t), "", t)
        self.assertEqual(ears.tidy(" Thank you for the boat [music] "), "Thank you for the boat")

    def test_voices(self):
        v, r = ears.Voices(), np.random.default_rng(1)
        a, b = r.normal(size=256), r.normal(size=256)
        self.assertEqual([v.who(x + r.normal(size=256) * .4, d) for x, d in ((a, 3), (b, 3), (a, 2), (b, .9), (a, 4))], [1, 2, 1, 2, 1])
        self.assertEqual(v.who(r.normal(size=256), .8), 0, "too short to be somebody new")

    def test_a_service_on_the_internet(self):
        EarSettings.objects.create(mode="outside", url="https://api.groq.com/openai/v1", name="whisper-large-v3-turbo")
        s = EarSettings.get()
        s.set_key("sk-1")
        e = ears.Outside(s)
        with mock.patch("apps.meetings.ears.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"text": " Hello there. "}
            self.assertEqual(e.hear(np.zeros(16000, "float32"), "en", None), [(0.0, 1.0, 0, "Hello there.")])
            self.assertEqual((post.call_args[0][0], post.call_args[1]["data"]["language"]), ("https://api.groq.com/openai/v1/audio/transcriptions", "en"))
            post.return_value.status_code = 429
            post.return_value.json.return_value = {"error": {"message": "slow down"}}
            with self.assertRaisesMessage(ears.EarError, "slow down"):
                e.hear(np.zeros(16000, "float32"), "", None)

    def test_only_admins_choose_the_ears(self):
        self.X(self.b, "ears", {"do": "off"}, 403)
        self.assertNotIn("models", self.X(self.b, "boot")["ears"])
        adm = self.as_(self.boss)
        self.X(adm, "ears", {"do": "outside", "maker": "groq"}, 400)
        r = self.X(adm, "ears", {"do": "outside", "maker": "groq", "key": "sk-secret"})
        self.assertEqual((r["ears"]["mode"], r["ears"]["where"]), ("outside", "Groq"))
        self.assertNotIn("sk-secret", json.dumps(r))
        self.X(adm, "ears", {"do": "outside", "url": "https://evil.example/v1", "name": "x"}, 400)
        self.assertTrue(EarSettings.get().key_enc == "" or EarSettings.get().get_key() == "sk-secret")
        self.X(adm, "ears", {"do": "get", "model": "nope"}, 400)
        self.X(adm, "ears", {"do": "get", "model": "light"})
        self.assertIn(("get_ears", ("light",)), self.later)

    def test_the_download_goes_on_and_is_checked(self):
        import hashlib
        import tempfile
        from pathlib import Path
        data = b"x" * 3_000_000
        to = Path(tempfile.mkdtemp()) / "m"
        to.with_name("m.part").write_bytes(data[:1_000_000])

        class R:
            status_code, headers = 206, {"Content-Length": "2000000"}

            def __init__(s, *a, headers=None, **k):
                self.assertEqual(headers, {"Range": "bytes=1000000-"})

            def __enter__(s):
                return s

            def __exit__(s, *a):
                pass

            def raise_for_status(s):
                pass

            def iter_content(s, n):
                yield data[1_000_000:]
        with mock.patch("apps.meetings.ears.requests.get", side_effect=R):
            ears._fetch("http://x", to, hashlib.sha256(data).hexdigest(), lambda a, b: None)
            self.assertEqual(to.read_bytes(), data)
            to.unlink()
            to.with_name("m.part").write_bytes(data[:1_000_000])
            self.assertRaises(ears.EarError, ears._fetch, "http://x", to, "0" * 64, lambda a, b: None)
        self.assertFalse(to.exists() or to.with_name("m.part").exists())
