"""EHS Chat (apps/chat): messages that are more than text, moments, calls, cards, and the phones' open line."""
import asyncio
import base64
import json
import shutil
import subprocess
import time
import unittest
from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from apps.chat import line, talk
from apps.chat.models import Call, Later, Mark, Me, Moment, More
from apps.chat.server import Line
from apps.files.models import File, Member, Message
from apps.files.services import chat as base
from tests.test_pocket import Base, photo


class ChatBase(Base):
    def setUp(self):
        super().setUp()
        self.rung = []
        p = mock.patch("apps.chat.line._drop", side_effect=self.rung.append)
        p.start()
        self.addCleanup(p.stop)
        self.a, self.b = self.as_(self.awa), self.as_(self.lamin)
        with self.captureOnCommitCallbacks(execute=True):
            self.cid = self.C(self.a, "new", {"users": [self.lamin.pk]})["chat"]["id"]

    def C(self, c, what, d=None, ok=200):
        with self.captureOnCommitCallbacks(execute=True):
            return self.P(c, "chat/" + what, d, ok)

    def say(self, c, text="", cid=None, ok=200, **d):
        return self.C(c, f"c/{cid or self.cid}/send", {"text": text, **d}, ok).get("row")

    def do(self, c, do, cid=None, ok=200, **d):
        return self.C(c, f"c/{cid or self.cid}/do", {"do": do, **d}, ok)

    def msg(self, c, m, do, ok=200, **d):
        return self.C(c, f"m/{m['id']}", {"do": do, **d}, ok)

    def rows(self, c, cid=None):
        return self.C(c, f"c/{cid or self.cid}")["rows"]

    def group(self, **d):
        return self.C(self.a, "new", {"users": [self.lamin.pk], "group": True, "title": "Market day", **d})["chat"]["id"]


class Talking(ChatBase):
    def test_a_message_rings_and_shows_on_both_sides_and_in_the_browser(self):
        self.rung.clear()
        m = self.say(self.a, "Is the boat in?", cid=None)
        r = [x for x in self.rung if x["ev"]["k"] == "m"]
        self.assertEqual((set(r[0]["to"]), r[0]["ev"]["m"]), ({self.awa.pk, self.lamin.pk}, m["id"]))
        self.assertEqual(self.rows(self.b)[-1]["text"], "Is the boat in?")
        boot = self.C(self.b, "boot")
        self.assertEqual((boot["chats"][0]["un"], boot["chats"][0]["last"], boot["chats"][0]["title"]), (1, "Is the boat in?", base.display_name(self.awa)))
        web = self.J(self.b, f"/api/v1/files/chats/{self.cid}")
        self.assertEqual(web["messages"][-1]["text"], "Is the boat in?")
        self.do(self.b, "read")
        self.assertEqual(self.C(self.b, "boot")["chats"][0]["un"], 0)
        self.assertGreaterEqual(self.C(self.a, f"c/{self.cid}")["reads"][str(self.lamin.pk)], m["at"])

    def test_sent_twice_is_one(self):
        a = self.C(self.a, f"c/{self.cid}/send", {"text": "x", "cid": "k1"})
        self.assertEqual(a, self.C(self.a, f"c/{self.cid}/send", {"text": "x", "cid": "k1"}))
        self.assertEqual(Message.objects.filter(client_id="k1").count(), 1)

    def test_who_is_not_in_it_gets_nothing(self):
        m = self.say(self.a, "ours")
        c = self.as_(self.person("zainab"))
        self.C(c, f"c/{self.cid}", ok=404)
        self.C(c, f"c/{self.cid}/send", {"text": "x"}, 404)
        self.C(c, f"m/{m['id']}", {"do": "star"}, 404)
        self.C(c, f"m/{m['id']}/once", {}, 404)
        self.assertEqual(self.C(c, "find?q=ours")["rows"], [])
        self.assertEqual(self.C(c, "boot")["chats"], [])

    def person(self, name):
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.create_user(name, password="made-up-pw-1", first_name=name.title())
        Member.objects.update_or_create(user=u, defaults={"enabled": True})
        return u

    def test_only_what_changed(self):
        m = self.say(self.a, "one")
        time.sleep(.01)
        Message.objects.filter(pk=m["id"]).update(created=timezone.now() - timedelta(hours=1), updated=timezone.now() - timedelta(hours=1))
        now = self.C(self.b, f"c/{self.cid}")["now"]
        from urllib.parse import quote
        self.assertEqual(self.C(self.b, f"c/{self.cid}?after={quote(now)}")["rows"], [])
        self.msg(self.a, m, "react", sign="🦀")
        r = self.C(self.b, f"c/{self.cid}?after={quote(now)}")["rows"]
        self.assertEqual(r[0]["re"], {"🦀": [str(self.awa.pk)]})
        self.msg(self.a, m, "react", ok=400, sign="<b>")

    def test_receipts_are_given_and_taken(self):
        self.say(self.a, "x")
        self.C(self.b, "me", {"receipts": False})
        self.do(self.b, "read")
        self.assertEqual(self.C(self.a, f"c/{self.cid}")["reads"], {})
        self.assertEqual(self.C(self.b, f"c/{self.cid}")["reads"], {}, "who hides it does not see it either")
        last = [x for x in self.rung if x["ev"]["k"] == "r"][-1]
        self.assertEqual(last["to"], [self.lamin.pk])

    def test_answers_stars_pins_edits(self):
        m = self.say(self.a, "Bring rice")
        n = self.say(self.b, "How much?", reply=m["id"])
        self.assertEqual(n["rp"], {"id": m["id"], "by": self.awa.pk, "text": "Bring rice"})
        self.assertEqual(self.msg(self.b, m, "star")["row"]["star"], 1)
        self.assertEqual([x["id"] for x in self.C(self.b, "find?star=1")["rows"]], [m["id"]])
        self.assertEqual(self.C(self.a, "find?star=1")["rows"], [])
        self.assertEqual(self.msg(self.a, m, "edit", text="Bring 2 bags")["row"]["ed"], 1)
        self.msg(self.b, m, "edit", 400, text="hm")
        self.assertEqual(self.msg(self.a, m, "delete")["row"]["text"], "")
        self.assertEqual(self.rows(self.b)[-1]["rp"]["text"], "Message deleted")

    def test_later_and_reminders(self):
        t = timezone.now() + timedelta(hours=2)
        x = self.C(self.a, f"c/{self.cid}/send", {"text": "Good morning", "when": t.isoformat()})["later"]
        self.assertEqual(self.rows(self.b), [])
        self.C(self.a, f"c/{self.cid}/send", {"text": "x", "when": (timezone.now() - timedelta(hours=1)).isoformat()}, 400)
        Later.objects.filter(pk=x["id"]).update(at=timezone.now())
        talk.minute()
        talk.minute()
        self.assertEqual([m["text"] for m in self.rows(self.b)], ["Good morning"])
        m = self.rows(self.b)[0]
        y = self.msg(self.b, m, "remind", when=t.isoformat(), note="Answer her")["later"]
        Later.objects.filter(pk=y["id"]).update(at=timezone.now())
        since = (timezone.now() - timedelta(minutes=1)).isoformat()
        talk.minute()
        rows = self.P(self.b, f"chat/news?since={since.replace('+', '%2B')}")["rows"]
        self.assertEqual([r["text"] for r in rows], ["Good morning", "Answer her"])
        self.do(self.b, "mute", on=True, hours=8)
        self.assertEqual([r["text"] for r in self.P(self.b, f"chat/news?since={since.replace('+', '%2B')}")["rows"]], ["Answer her"])
        self.say(self.a, "Lamin, look", at=[self.lamin.pk])
        self.assertIn("Lamin, look", [r["text"] for r in self.P(self.b, f"chat/news?since={since.replace('+', '%2B')}")["rows"]], "named: heard also when muted")

    def test_what_vanishes(self):
        self.do(self.a, "vanish", v=86400)
        m = self.J(self.b, f"/api/v1/files/chats/{self.cid}", {"text": "from the browser"})["message"]
        self.assertTrue(More.objects.get(message=m["id"]).ends)
        More.objects.filter(message=m["id"]).update(ends=timezone.now())
        talk.minute()
        self.assertFalse(Message.objects.filter(pk=m["id"]).exists())

    def test_a_group_where_only_admins_write(self):
        g = self.group(quiet=True, sign="🧺")
        self.say(self.a, "News", cid=None)
        self.C(self.a, f"c/{g}/send", {"text": "News"})
        self.C(self.b, f"c/{g}/send", {"text": "x"}, 400)
        self.J(self.b, f"/api/v1/files/chats/{g}", {"text": "x"}, 400)
        self.do(self.b, "quiet", g, 400, v=False)
        self.do(self.a, "boss", g, user=self.lamin.pk, on=True)
        self.C(self.b, f"c/{g}/send", {"text": "x"})

    def test_a_task_and_passing_on(self):
        from apps.office.models import Task
        m = self.say(self.a, "Pay the electrician")
        self.msg(self.b, m, "task")
        t = Task.objects.get()
        self.assertEqual((t.title, list(t.assignees.all())), ("Pay the electrician", [self.lamin]))
        g = self.group()
        self.assertEqual(self.msg(self.b, m, "forward", to=[g])["n"], 1)
        self.assertEqual((self.rows(self.a, g)[-1]["text"], self.rows(self.a, g)[-1]["fw"]), ("Pay the electrician", 1))


class More_(ChatBase):
    def test_sealed(self):
        iv, ct = base64.b64encode(b"1" * 12).decode(), base64.b64encode(b"x" * 40).decode()
        m = self.say(self.a, more={"k": "seal", "iv": iv, "ct": ct})
        self.assertEqual((m["mo"]["ct"], "secret word" in m["text"]), (ct, True))
        self.say(self.a, more={"k": "seal", "iv": "<script>", "ct": ct}, ok=400)
        self.msg(self.b, m, "forward", 400, to=[self.cid])

    def test_to_see_once(self):
        raw = base64.b64encode(photo(size=(300, 200))).decode()
        m = self.say(self.a, more={"k": "once", "raw": raw, "mime": "image/jpeg"})
        self.assertNotIn("raw", m["mo"])
        self.assertNotIn(raw[:60], More.objects.get().once_enc)
        self.C(self.a, f"m/{m['id']}/once", {}, 400)
        self.assertEqual(self.C(self.b, f"m/{m['id']}/once", {})["data"], raw)
        self.C(self.b, f"m/{m['id']}/once", {}, 404)
        self.assertEqual(More.objects.get().once_enc, "")
        self.assertTrue(self.rows(self.a)[-1]["mo"]["gone"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "no ffmpeg here")
    def test_a_voice_plays_everywhere(self):
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", "-c:a", "libopus", "-f", "webm", "-"], capture_output=True)
        f = self.send(self.a, r.stdout, "voice.webm", self.C(self.a, f"c/{self.cid}")["chat"]["folder"])
        m = self.say(self.a, files=[str(f.pk)], more={"k": "voice", "dur": 2, "peaks": [3, 50, 99]})
        self.assertEqual((m["fl"][0]["m"], m["mo"]["peaks"], m["fl"][0]["k"]), ("audio/mp4", [3, 50, 99], "audio"))
        self.assertFalse(File.objects.filter(pk=f.pk, trashed_at=None).exists())
        self.assertEqual(self.msg(self.b, m, "heard")["row"]["mo"]["seen"], [self.lamin.pk])
        self.assertEqual(self.b.get(f"/api/v1/files/files/{m['fl'][0]['id']}/content?inline=1").status_code, 200)

    def test_a_drawing_a_place_a_sticker(self):
        m = self.say(self.a, more={"k": "ink", "w": 300, "h": 200, "lines": [{"c": "#123456", "w": 3, "p": [1, 2, 0, 10, 20, 30]}]})
        self.assertEqual(m["mo"]["lines"][0]["p"], [1, 2, 0, 10, 20, 30])
        self.say(self.a, more={"k": "ink", "w": 300, "h": 200, "lines": [{"c": "#123456", "w": 3, "p": ["x"]}]}, ok=400)
        m = self.say(self.a, more={"k": "place", "la": 13.4781, "lo": -16.6819})
        self.assertIn("Gambia", m["mo"]["name"])
        self.say(self.a, more={"k": "place", "la": 130, "lo": 0}, ok=400)
        self.assertEqual(self.say(self.a, more={"k": "sticker", "s": "happy"})["mo"]["s"], "happy")
        self.say(self.a, more={"k": "sticker", "s": "../x"}, ok=400)

    def card(self, c=None, **d):
        return self.say(c or self.a, more={"k": "card", **d})

    def test_a_question(self):
        m = self.card(t="poll", title="When?", opts=["Friday", "Saturday", "Friday"])
        self.assertEqual(m["mo"]["opts"], ["Friday", "Saturday"])
        self.msg(self.b, m, "mark", key="0")
        r = self.msg(self.b, m, "mark", key="1")["row"]
        self.assertEqual(r["marks"], [[self.lamin.pk, "1", "1"]])
        self.msg(self.b, m, "mark", 400, key="7")
        self.say(self.a, more={"k": "card", "t": "poll", "title": "x", "opts": ["one"]}, ok=400)

    def test_a_list_everybody_ticks(self):
        m = self.card(t="list", title="Shopping", items=["Rice", "Oil"])
        i = m["mo"]["items"][0]["i"]
        r = self.msg(self.b, m, "mark", key=i)["row"]
        self.assertEqual(r["marks"][0][:2], [self.lamin.pk, i])
        r = self.msg(self.b, m, "mark", add="Onions")["row"]
        self.assertEqual([x["t"] for x in r["mo"]["items"]], ["Rice", "Oil", "Onions"])
        r = self.msg(self.a, m, "mark", key=i, off=True)["row"]
        self.assertNotIn("marks", r)

    def test_an_event_reminds_who_comes(self):
        at = timezone.now() + timedelta(hours=3)
        m = self.card(t="event", title="Naming ceremony", at=at.isoformat(), place="Bakau")
        self.msg(self.b, m, "mark", key="yes")
        talk.minute()
        self.assertEqual(Later.objects.count(), 0)
        x = More.objects.get(message=m["id"])
        x.data = {**x.data, "at": (timezone.now() + timedelta(minutes=50)).isoformat()}
        x.save()
        talk.minute()
        talk.minute()
        self.assertEqual([(y.user_id, y.note[:15]) for y in Later.objects.all()], [(self.lamin.pk, "Naming ceremony")])

    def test_osusu(self):
        start = timezone.now() - timedelta(days=8)
        m = self.card(t="osusu", title="Market women", amount=500, every="week", start=start.isoformat(), order=[self.lamin.pk, self.awa.pk])
        now, days = talk.turn(m["mo"])
        self.assertEqual((now, (days[1] - days[0]).days), (2 if days[1] < timezone.localdate() else 1, 7))
        self.msg(self.b, m, "mark", key=f"0:{self.awa.pk}")
        self.msg(self.b, m, "mark", 400, key=f"1:{self.awa.pk}")       # not his round, not his card
        self.msg(self.a, m, "mark", key=f"1:{self.lamin.pk}")
        self.assertEqual(set(Mark.objects.values_list("user_id", "key")), {(self.awa.pk, "0"), (self.lamin.pk, "1")})
        d = {**m["mo"], "every": "month", "start": "2027-01-31T10:00:00+00:00", "order": [1, 2, 3]}
        self.assertEqual([str(x) for x in talk.turn(d)[1]], ["2027-01-31", "2027-02-28", "2027-03-31"])
        self.say(self.a, more={"k": "card", "t": "osusu", "title": "x", "amount": 5, "start": start.isoformat(), "order": [self.awa.pk, 99999]}, ok=400)

    def test_sharing_a_bill(self):
        m = self.card(t="split", title="Taxi", total=900, who=[self.awa.pk, self.lamin.pk])
        self.msg(self.b, m, "mark", 400, key=str(self.lamin.pk))
        self.msg(self.a, m, "mark", key=str(self.lamin.pk))
        self.assertEqual(Mark.objects.get().key, "paid")


class Moments(ChatBase):
    def test_words_for_a_day(self):
        self.C(self.a, "moments", {"kind": "text", "text": "New shop open!", "bg": "3"})
        d = self.C(self.b, "moments")["moments"]
        self.assertEqual((d[0]["u"], d[0]["rows"][0]["text"], d[0]["rows"][0]["seen"]), (self.awa.pk, "New shop open!", False))
        i = d[0]["rows"][0]["id"]
        self.C(self.b, f"moments/{i}", {"do": "seen"})
        self.assertEqual(self.C(self.a, "moments")["moments"][0]["rows"][0]["who"][0][0], self.lamin.pk)
        self.assertNotIn("who", self.C(self.b, "moments")["moments"][0]["rows"][0])
        self.C(self.b, f"moments/{i}", {"do": "say", "text": "Congratulations"})
        self.assertIn("Congratulations", self.rows(self.a)[-1]["text"])
        self.C(self.b, f"moments/{i}", {"do": "delete"}, 400)
        Moment.objects.update(ends=timezone.now())
        self.assertEqual(self.C(self.b, "moments")["moments"], [])
        talk.minute()
        self.assertFalse(Moment.objects.exists())

    def test_a_picture_for_some(self):
        f = self.send(self.a, photo(), "shop.jpg", self.root(self.awa))
        self.C(self.a, "me", {"never": [self.lamin.pk]})
        i = self.C(self.a, "moments", {"kind": "photo", "file": str(f.pk)})["moments"][0]["rows"][0]["id"]
        self.assertEqual(self.C(self.b, "moments")["moments"], [])
        self.assertEqual(self.b.get(f"/api/v1/pocket/chat/moments/{i}/body").status_code, 404)
        self.C(self.a, "me", {"never": []})
        i = self.C(self.a, "moments", {"kind": "photo", "file": str(f.pk)})["moments"][0]["rows"][-1]["id"]
        self.assertEqual(self.b.get(f"/api/v1/pocket/chat/moments/{i}/body").status_code, 200)
        self.assertEqual(self.b.get(f"/api/v1/files/files/{f.pk}/content").status_code, 404, "the moment gives no way to the file itself")
        self.C(self.b, "moments", {"kind": "photo", "file": str(f.pk)}, 404)

    def test_how_somebody_shows(self):
        f = self.send(self.a, photo(), "me.jpg", self.root(self.awa))
        self.C(self.a, "me", {"doing": "Driving", "sign": "🚗", "until": (timezone.now() + timedelta(hours=1)).isoformat(), "photo": str(f.pk)})
        p = next(x for x in self.C(self.b, "people")["people"] if x["id"] == self.awa.pk)
        self.assertEqual((p["doing"], p["sign"], p["photo"]), ("Driving", "🚗", str(f.pk)))
        self.assertEqual(self.b.get(f"/api/v1/pocket/chat/face/{self.awa.pk}/thumb").status_code, 200)
        Me.objects.update(until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(next(x for x in self.C(self.b, "people")["people"] if x["id"] == self.awa.pk)["doing"], "")


class Calls(ChatBase):
    def test_a_call_from_the_ring_to_its_line_in_the_chat(self):
        self.rung.clear()
        k = self.C(self.a, "calls", {"c": self.cid, "kind": "voice"})["call"]
        self.assertEqual([x["to"] for x in self.rung if x.get("ev", {}).get("k") == "c"], [[self.lamin.pk]])
        self.assertEqual(set(next(x for x in self.rung if "room" in x)["users"]), {self.awa.pk, self.lamin.pk})
        k = self.C(self.b, f"calls/{k['id']}", {"do": "join"})["call"]
        self.assertTrue(k["began"])
        k = self.C(self.b, f"calls/{k['id']}", {"do": "leave"})["call"]
        self.assertTrue(k["ended"])
        self.assertIsNone(self.rung[-1]["users"] if "users" in self.rung[-1] else next(x for x in self.rung[::-1] if "room" in x)["users"])
        m = self.rows(self.a)[-1]
        self.assertEqual((m["k"], m["mo"]["k"], sorted(m["mo"]["who"])), ("call", "call", sorted([self.awa.pk, self.lamin.pk])))
        self.C(self.a, f"calls/{k['id']}", {"do": "join"}, 400)

    def test_the_walkie_talkie_stays_while_somebody_is_there(self):
        k = self.C(self.a, "calls", {"c": self.cid, "kind": "air"})["call"]
        self.assertEqual(self.C(self.b, "calls", {"c": self.cid, "kind": "air"})["call"]["id"], k["id"])
        self.assertFalse(self.C(self.a, f"calls/{k['id']}", {"do": "leave"})["call"]["ended"])
        self.assertTrue(self.C(self.b, f"calls/{k['id']}", {"do": "leave"})["call"]["ended"])
        self.assertEqual(self.rows(self.a), [], "it leaves no line in the chat")

    def test_no_and_nobody(self):
        k = self.C(self.a, "calls", {"c": self.cid, "kind": "video"})["call"]
        self.assertTrue(self.C(self.b, f"calls/{k['id']}", {"do": "no"})["call"]["ended"])
        self.assertIn("nobody answered", self.rows(self.b)[-1]["text"])
        self.C(self.a, "calls", {"c": self.cid, "kind": "voice"})
        Call.objects.filter(ended=None).update(created=timezone.now() - timedelta(minutes=2))
        talk.minute()
        self.assertFalse(Call.objects.filter(ended=None).exists())
        self.assertEqual(len(self.C(self.b, "calls")["calls"]), 2)


class Mind(ChatBase):
    def test_easy_reads_only_when_he_may(self):
        self.say(self.a, "The container comes on Friday, D45000 is due")
        self.C(self.b, "think", {"c": self.cid, "what": "catchup"}, 400)
        with mock.patch("apps.pocket.looks.engine", return_value=({"model": "m", "base_url": "http://x"}, "box")), mock.patch("apps.ai.llm.chat", return_value={"text": "• Friday: the container", "usage": {}}) as ai:
            i = self.C(self.b, "think", {"c": self.cid, "what": "catchup"})["id"]
            self.assertEqual(self.C(self.b, f"think/{i}")["text"], "• Friday: the container")
            self.C(self.a, f"think/{i}", ok=404)
            self.assertIn("D45000", ai.call_args[0][2][0]["content"])
            self.say(self.a, more={"k": "seal", "iv": "MTExMTExMTExMTEx", "ct": "AAAABBBBCCCC"})
            self.C(self.b, "think", {"c": self.cid, "what": "easy", "text": "When?"})
            self.assertNotIn("AAAABBBB", ai.call_args[0][2][0]["content"])
        self.assertEqual(self.rows(self.a)[-1]["k"], "easy")


class TheLine(SimpleTestCase):
    """The service itself, over real connections."""
    def t(self, uid, hidden=False):
        return line.ticket(mock.Mock(pk=uid), hidden)

    def run_(self, f):
        async def go():
            gone = []
            ln = Line(seen=gone.append)
            srv, port = await ln.start(0)
            try:
                with self.settings(CHAT_LINE_PORT=port):
                    await asyncio.wait_for(f(ln, port), 15)
            finally:
                srv.close()
                ln.udp.close()
            return gone
        return asyncio.run(go())

    async def ear(self, port, t, bg=0):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"GET {line.PATH}ears?t={t}&bg={bg} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        await r.readuntil(b"\r\n\r\n")
        self.kept = [*getattr(self, "kept", ()), w]           # a connection nobody holds is closed
        self.assertEqual((await self.next(r))["k"], "hi")
        return r, w

    async def next(self, r):
        while True:
            b = await asyncio.wait_for(r.readuntil(b"\n\n"), 5)
            if b.startswith(b"data: "):
                return json.loads(b[6:])

    async def post(self, port, t, body, q="", kind="application/json"):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        w.write(f"POST {line.PATH}say?t={t}{q} HTTP/1.1\r\nHost: x\r\nContent-Type: {kind}\r\nContent-Length: {len(b)}\r\n\r\n".encode() + b)
        a = await r.read()
        return int(a.split(b" ")[1]), json.loads(a.partition(b"\r\n\r\n")[2])

    def test_a_note_reaches_its_people_only(self):
        async def f(ln, port):
            (a, _), (b, bw) = await self.ear(port, self.t(1)), await self.ear(port, self.t(2))
            line._drop({"to": [2], "ev": {"k": "m", "c": "x"}})
            self.assertEqual(await self.next(b), {"k": "m", "c": "x"})
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(a.read(1), .3)
            bw.close()
            for _ in range(50):
                await asyncio.sleep(.02)
                if 2 not in ln.ears:
                    break
            self.assertNotIn(2, ln.ears)
        self.assertEqual(self.run_(f)[0], 2)

    def test_nobody_without_a_ticket_and_no_forged_note(self):
        async def f(ln, port):
            self.assertEqual((await self.post(port, "made-up", {"watch": [1]}))[0], 401)
            with mock.patch("apps.chat.line.AGE", -1):
                self.assertEqual((await self.post(port, self.t(1), {"watch": [1]}))[0], 401)
            ln.datagram_received(b"0" * 32 + b'{"to":[1],"ev":{}}', None)
            good = line.pack({"to": [1], "ev": {}})
            ln.tell = mock.Mock()
            ln.datagram_received(good[:-1] + b"]", None)
            ln.tell.assert_not_called()
            ln.datagram_received(good, None)
            ln.tell.assert_called_once()
        self.run_(f)

    def test_a_call_stays_between_its_people(self):
        async def f(ln, port):
            b, _ = await self.ear(port, self.t(2))
            line._drop({"room": "r1", "users": [1, 2]})
            await asyncio.sleep(.05)
            self.assertEqual((await self.post(port, self.t(3), {"room": "r1", "d": 1}))[1], {"ok": False})
            self.assertEqual((await self.post(port, self.t(3), b"xx", "&room=r1&n=1", "application/octet-stream"))[1], {"ok": False})
            await self.post(port, self.t(1), {"room": "r1", "d": {"offer": "…"}})
            self.assertEqual(await self.next(b), {"k": "x", "room": "r1", "u": 1, "d": {"offer": "…"}})
            await self.post(port, self.t(1), b"\x01\x02", "&room=r1&n=7", "application/octet-stream")
            self.assertEqual(await self.next(b), {"k": "a", "room": "r1", "u": 1, "n": 7, "t": "s", "d": "AQI="})
            line._drop({"room": "r1", "users": None})
            await asyncio.sleep(.05)
            self.assertEqual((await self.post(port, self.t(1), {"room": "r1", "d": 1}))[1], {"ok": False})
        self.run_(f)

    def test_who_is_here(self):
        async def f(ln, port):
            a, _ = await self.ear(port, self.t(1))
            self.assertEqual((await self.post(port, self.t(1), {"watch": [2, 3]}))[1], {"on": []})
            _, w = await self.ear(port, self.t(2))
            self.assertEqual(await self.next(a), {"k": "p", "u": 2, "on": True})
            await self.ear(port, self.t(3, True))
            await self.ear(port, self.t(3), bg=1)
            self.assertEqual((await self.post(port, self.t(1), {"watch": [2, 3]}))[1], {"on": [2]}, "hidden, or only its background: not shown")
            w.close()
            self.assertEqual(await self.next(a), {"k": "p", "u": 2, "on": False})
        self.run_(f)
