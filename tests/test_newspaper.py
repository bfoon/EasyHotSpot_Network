"""The newspaper: its designs, the lists beside the news, home and world, the PDF, the email and its public link."""
import datetime
import json
from io import BytesIO
from unittest import mock

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.buddy import countries, news, notices, press, public, relay, tasks
from apps.buddy.models import BuddyPerson, BuddySettings, Paper
from tests.test_buddy import Base, rss

LIST = b"""<html><head><script>x</script></head><body><nav><a href="/careers-tenders">Careers and tenders of the authority</a></nav><h1>Opportunities</h1>
<div class="card"><h3>Supply of solar street lights</h3><p>Closing date: %s</p><a href="/t/1">Read more</a></div>
<div class="card"><h3>Repair of a solar pump</h3><p>Status: Expired</p><a href="/t/2">Read more</a></div>
<div class="card"><h3>Procurement of office chairs</h3><p>Deadline 3 January 2020</p><a href="/t/3">Read more</a></div>
<table><tr><td><a href="https://other.example/t/4">Invitation to bid: solar roof for the market</a></td><td>Banjul</td></tr></table>
<a href="javascript:alert(1)">Tender solar bad link here</a><footer><a href="/privacy-solar-tender">Solar tender privacy</a></footer></body></html>"""


def listing(days=9):
    return LIST % f"{timezone.localdate() + datetime.timedelta(days=days):%d %B %Y}".encode()


class ReadingTests(SimpleTestCase):
    def test_dates(self):
        d = datetime.date
        for s, want in (("Deadline: 13 Dec 2026", d(2026, 12, 13)), ("closing date is December 5th, 2026", d(2026, 12, 5)), ("not later than 04/11/2026 at noon", d(2026, 11, 4)), ("Closes 2026-10-21", d(2026, 10, 21)),
                        ("Deadline 1 May 2026, extended: new deadline 9 May 2026", d(2026, 5, 9)), ("Published 3 May 2026", None), ("Deadline 45 Foo 2026", None)):
            self.assertEqual(notices.due(s), want, s)

    def test_links_of_a_page(self):
        rows = {r["title"]: r for r in notices.links(listing(), "https://a.example/tenders")}
        self.assertEqual(rows["Supply of solar street lights"]["link"], "https://a.example/t/1")
        self.assertIn("Closing date", rows["Supply of solar street lights"]["text"])
        self.assertNotIn("Expired", rows["Supply of solar street lights"]["text"], "each card only its own words")
        self.assertFalse([r for r in rows.values() if r["link"].startswith("javascript")])

    def test_what_is_kept_of_the_setup(self):
        c = notices.clean({"style": "x", "size": "a3", "title": "<b>My paper</b>", "country": "GM", "split": 1, "side": [{"kind": "box"}, {"kind": "box"}, {"kind": "shell"}, {"kind": "jobs", "sites": "gra.gm/jobs, http://a:b@x.gm, file:///etc, https://ok.example:8080, x"}] + [{"kind": "list"}] * 9,
                           "mail": {"on": 1, "to": "a@b.gm, c@d.gm", "days": 999, "base": "javascript:x"}})
        self.assertEqual((c["style"], c["size"], c["country"], c["split"]), ("broadsheet", "a3", "GM", True))
        self.assertNotIn("<", c["title"])
        self.assertEqual([x["kind"] for x in c["side"]], ["box", "jobs"])
        self.assertEqual(c["side"][1]["sites"], ["https://gra.gm/jobs"])
        self.assertEqual((c["mail"]["to"], c["mail"]["days"], c["mail"]["base"]), ("", 7, ""))
        self.assertEqual([x["kind"] for x in notices.clean({})["side"]], ["box"])
        self.assertEqual(notices.clean({"side": []})["side"], [], "nothing beside the news is a choice too")

    def test_countries(self):
        self.assertGreater(len(countries.COUNTRIES), 190)
        here = countries.about("GM")
        self.assertTrue(here.search("Gambians vote in Banjul"))
        self.assertFalse(countries.about("US").search("Join us today"))


class ListTests(Base):
    def setUp(self):
        super().setUp()
        self.set = BuddySettings.get()

    def block(self, pages, **x):
        def fetch(url, *a):
            got = pages.get(url)
            if got is None:
                raise news.NoNews("the news site answered 404")
            return got if isinstance(got, tuple) else (got, "text/html")
        with mock.patch.object(news, "fetch", side_effect=fetch) as self.fetch:
            return notices.block({"kind": "tenders", "title": "T", "words": "", "place": "", "sites": [], **x}, self.set)

    def test_a_website_and_words(self):
        g = self.block({"https://a.example/tenders": listing()}, words="solar", sites=["https://a.example/tenders"])
        self.assertEqual([i["title"] for i in g["items"]], ["Supply of solar street lights", "Invitation to bid: solar roof for the market"], "the nearest last day first; expired and past ones are gone")
        self.assertEqual(g["items"][0]["due"], (timezone.localdate() + datetime.timedelta(days=9)).isoformat())

    def test_a_front_page_leads_to_the_right_page(self):
        front = b'<body><a href="/news">Our news of this week</a><a href="/tenders">Tenders</a></body>'
        g = self.block({"https://a.example": front, "https://a.example/tenders": listing()}, sites=["https://a.example"])
        self.assertIn("Supply of solar street lights", [i["title"] for i in g["items"]])

    def test_the_notice_itself_says_the_last_day(self):
        last = timezone.localdate() + datetime.timedelta(days=20)
        page = b'<table><tr><td><a href="/t/9">Tender for a new water tower</a></td></tr></table>'
        g = self.block({"https://a.example/x": page, "https://a.example/t/9": f"<main>Bids are due on {last:%d/%m/%Y}</main>".encode()}, sites=["https://a.example/x"])
        self.assertEqual(g["items"][0]["due"], last.isoformat())

    def test_robots_and_errors_are_said(self):
        g = self.block({"https://a.example/robots.txt": (b"User-agent: *\nDisallow: /jobs", "text/plain"), "https://a.example/jobs": listing()}, sites=["https://a.example/jobs", "https://gone.example/"])
        self.assertEqual(g["items"], [])
        self.assertIn("does not want programs", g["note"])
        self.assertIn("gone.example", g["note"])

    def test_words_and_place_without_a_website(self):
        soon = (timezone.localdate() + datetime.timedelta(days=5)).isoformat()
        bank = json.dumps({"procnotices": [{"id": "OP00487092", "notice_type": "Request for Expression of Interest", "noticedate": "13-Dec-2026", "submission_deadline_date": soon + "T00:00:00Z", "project_ctry_name": "Gambia, The", "bid_description": "Solar pumps", "contact_organization": "Ministry <b>X</b>"},
                                           {"id": "OP1", "notice_type": "Contract Award", "bid_description": "Given"}, {"id": "../x", "bid_description": "Bad"}, 5]}).encode()
        asked = []

        def fetch(url, *a):
            asked.append(url)
            return (bank, "application/json") if "worldbank" in url else (rss(), "text/xml")
        with mock.patch.object(news, "fetch", side_effect=fetch):
            g = notices.block({"kind": "tenders", "title": "T", "words": "solar", "place": "Gambia", "sites": []}, self.set, (), "SN")
        self.assertEqual((g["items"][0]["title"], g["items"][0]["due"], g["items"][0]["source"]), ("Solar pumps", soon, "Ministry b X /b"))
        self.assertTrue(g["items"][0]["link"].endswith("/OP00487092"))
        self.assertNotIn("Given", [i["title"] for i in g["items"]])
        self.assertIn("qterm=solar%20Gambia", asked[0])
        self.assertIn("gl=SN", asked[1])

    def test_never_inside_the_own_network(self):
        with mock.patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("192.168.88.1", 0))]), mock.patch("requests.Session.get", side_effect=AssertionError):
            g = notices.block({"kind": "jobs", "title": "J", "words": "", "place": "", "sites": ["https://inside.example/"]}, self.set)
        self.assertEqual(g["items"], [])


class EditionTests(Base):
    def person(self, **paper):
        p, _ = BuddyPerson.objects.get_or_create(user=self.u)
        p.paper = notices.clean(paper)
        p.save()
        return p

    def edition(self, **kw):
        soon = (timezone.localdate() + datetime.timedelta(days=3)).isoformat()
        d = {"title": "The Easy Times", "status": "ready", "pages": [{"topic": "football", "stories": [{"title": "Team wins", "source": "S", "link": "https://n.example/1", "when": timezone.now().isoformat(), "say": "They did.", "pic": ""}]}],
             "notices": [{"kind": "jobs", "title": "Vacancies", "items": [{"title": "Nurse", "source": "Clinic", "link": "https://c.example/1", "when": "", "due": soon, "place": "Banjul", "say": "", "new": True}], "note": ""}],
             "box": [{"title": "At the counter", "say": "D 1,250 today"}], **kw}
        return Paper.objects.create(user=self.u, **d)

    def test_home_and_world(self):
        self.person(country="GM", split=True, side=[])

        def fetch(url, *a):
            t = "Gambia wins at home" if "geo/Gambia" in url else "Leaders meet" if "WORLD" in url else "Banjul derby" if "Gambia" in url else "Cup final abroad"
            return rss().replace(b"Team wins the cup - Example Daily", t.encode()).replace(b"New pitch &amp;amp; stands", f"{t} again".encode()), "text/xml"
        with mock.patch.object(news, "fetch", side_effect=fetch):
            x = news.write(news.order(self.u, ["football"]))
        self.assertEqual([(g["part"], g["topic"]) for g in x.pages], [("home", "Today"), ("home", "football"), ("world", "Today"), ("world", "football")])
        self.assertIn("Banjul derby", [r["title"] for r in x.pages[1]["stories"]])
        self.assertNotIn("Gambia", " ".join(r["title"] for g in x.pages[2:] for r in g["stories"]))
        r = self.client.get("/buddy/paper/")
        for t in ("At home", "Around the world", "The Gambia"):
            self.assertContains(r, t)

    def test_the_box_can_be_taken_out(self):
        self.person(side=[{"kind": "jobs", "title": "Vacancies", "words": "nurse"}])
        self.edition()
        r = self.client.get("/buddy/paper/")
        self.assertNotContains(r, "D 1,250 today")
        self.assertContains(r, "Nurse")
        self.assertContains(r, "3 days left")
        self.person(side=[{"kind": "box"}])
        r = self.client.get("/buddy/paper/")
        self.assertContains(r, "D 1,250 today")
        self.assertNotContains(r, "https://c.example/1")

    def test_only_the_lists_again(self):
        self.person(side=[{"kind": "tenders", "words": "solar", "sites": ["a.example/t"]}])
        x = self.edition()
        with mock.patch.object(news, "fetch", return_value=(listing(), "text/html")):
            self.assertEqual(self.post(f"/buddy/paper/{x.pk}/side/").status_code, 200)
        x.refresh_from_db()
        self.assertEqual((x.side, x.notices[0]["title"], x.pages[0]["stories"][0]["title"]), ("", "Calls for procurement", "Team wins"))
        self.assertEqual(self.post(f"/buddy/paper/{x.pk}/side/").status_code, 429)
        self.user("admin", "other")
        self.assertEqual(self.post(f"/buddy/paper/{x.pk}/side/").status_code, 404)

    def test_the_file(self):
        from pypdf import PdfReader
        x = self.edition()
        ops = [["r", 0, 0, 100, 4, 0, "#d3121d"], ["t", 40, 80, 60, 20, "headline", "#111111", "Team "], ["t", 105, 80, 50, 20, "text-bold", "#111111", "wins "], ["a", 40, 60, 120, 24, "https://n.example/1"], ["q", 300, 60, 57, 57, "https://c.example/1", "#111111"]]
        url = f"/buddy/paper/{x.pk}/paper.pdf"
        r = self.post(url, size="a3", pages=[{"bg": "#f9f4e7", "ops": ops}, {"bg": "", "ops": []}])
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"), r.content[:200])
        pdf = PdfReader(BytesIO(r.content))
        self.assertEqual((len(pdf.pages), round(float(pdf.pages[0].mediabox.width))), (2, 842))
        self.assertIn("Team wins", " ".join(pdf.pages[0].extract_text().split()))
        self.assertEqual(pdf.pages[0]["/Annots"][0].get_object()["/A"]["/URI"], "https://n.example/1")
        for bad, why in (([["i", 0, 0, 9, 9, 7]], "picture"), ([["i", 0, 0, 9, 9, "../../x"]], "ValueError"), ([["t", 0, 9, 9, 9, "text", "#111111", "你好"]], "letters"), ([["q", 0, 0, 9, 9, "https://evil.example/", "#111111"]], "link"), ([["t"]], "ValueError"),
                         ([["p", 0, 0, 9, 9, 0]], "IndexError"), ([["r", 0, 0, "nan", 1, 0, "#111111"]], "place")):
            r = self.post(url, size="a4", pages=[{"ops": bad}])
            self.assertEqual((r.status_code, r.json()["error"]), (422, why), bad)
        self.user("admin", "other")
        self.assertEqual(self.post(url, size="a4", pages=[{"ops": []}]).status_code, 404)

    def test_the_link_shows_the_paper_alone(self):
        self.person(style="street", side=[{"kind": "box"}, {"kind": "jobs", "title": "Vacancies"}])
        x = self.edition()
        r = self.post(f"/buddy/paper/{x.pk}/link/", do="open").json()
        x.refresh_from_db()
        self.assertTrue(r["url"].endswith(f"/news/{x.token}/"))
        self.assertGreaterEqual(len(x.token), 32)
        at = f"/news/{x.token}/"
        self.client.logout()
        r = self.client.get(at)
        self.assertEqual(r.status_code, 200)
        for t in ("The Easy Times", "Team wins", "Nurse", 'data-style="street"', "noindex"):
            self.assertContains(r, t)
        for t in ("ehs-side", "<script", "D 1,250 today", "Printed for", self.u.username + "<", "/buddy/"):
            self.assertNotContains(r, t)
        self.assertIn("default-src 'none'", r["Content-Security-Policy"])
        self.assertIn("noindex", r["X-Robots-Tag"])
        self.assertEqual(self.client.get("/news/type/headline.ttf")["Access-Control-Allow-Origin"], "*")
        self.assertEqual(self.client.get("/news/type/passwd.ttf").status_code, 404)
        for bad in ("/news/", "/news/x/", "/news/" + "a" * 32 + "/"):
            self.assertEqual(self.client.get(bad).status_code, 404, bad)
        Paper.objects.filter(pk=x.pk).update(link_until=timezone.now() - datetime.timedelta(minutes=1))
        self.assertEqual(self.client.get(at).status_code, 404, "it ends by itself")
        Paper.objects.filter(pk=x.pk).update(link_until=timezone.now() + datetime.timedelta(days=1))
        self.assertEqual(self.client.get(at).status_code, 200)
        self.client.force_login(self.u)
        self.post(f"/buddy/paper/{x.pk}/link/", do="close")
        self.assertEqual(self.client.get(at).status_code, 404)

    def test_box_news_only_when_wanted_there(self):
        self.person(side=[{"kind": "box"}], mail={"box": True})
        x = self.edition()
        self.assertContains(self.client.get(f"/news/{public.open_link(x, 7)}/"), "D 1,250 today")

    def test_every_morning_by_email(self):
        p = self.person(side=[], mail={"on": True, "to": "me@home.example", "base": "http://10.10.10.2"})
        p.topics, p.paper_time = ["football"], datetime.time(0, 0)
        p.save()
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), mock.patch("apps.core.services.mail.ready", return_value=True), mock.patch.object(news, "fetch", return_value=(rss(), "")):
            self.assertEqual((tasks.morning(), tasks.morning()), (1, 0))
        x = Paper.objects.get()
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["me@home.example"])
        self.assertIn(f"http://10.10.10.2/news/{x.token}/", m.body)
        html = m.alternatives[0][0]
        self.assertIn("Open the newspaper", html)
        self.assertIn("in the network of the box only", " ".join(html.split()))
        self.assertIsNotNone(x.mailed)

    def test_no_email_set_up_is_said(self):
        self.person(mail={"on": True, "to": "me@home.example"})
        x = self.edition()
        with mock.patch("apps.core.services.mail.ready", return_value=False):
            r = self.post(f"/buddy/paper/{x.pk}/link/", do="mail")
        self.assertEqual(r.status_code, 400)
        self.assertIn("not set up", r.json()["error"])
        self.assertEqual(self.post(f"/buddy/paper/{x.pk}/link/", do="mail").status_code, 429)

    def test_the_address_the_page_sends_is_not_believed(self):
        self.post("/buddy/me/", paper={"style": "wire", "mail": {"on": True, "to": "a@b.gm", "base": "https://evil.example"}})
        p = BuddyPerson.objects.get()
        self.assertEqual((p.paper["style"], p.paper["mail"]["base"], p.paper_time), ("wire", "http://testserver", datetime.time(7)))
        self.post("/buddy/me/", paper={"style": "street"})
        self.assertTrue(BuddyPerson.objects.get().paper["mail"]["on"], "the rest stays")

    def test_easy_understands(self):
        with mock.patch.object(news, "fetch", return_value=(rss(), "text/xml")):
            d = self.post("/buddy/ask/", text="find vacancies for nurse in Banjul").json()
        self.assertIn("vacancies for nurse in Banjul", d["text"])
        side = BuddyPerson.objects.get().paper["side"]
        self.assertEqual((side[0]["kind"], side[0]["words"], side[0]["place"]), ("jobs", "nurse", "Banjul"))
        self.assertIn("left", self.post("/buddy/ask/", text="remove my box from my newspaper").json()["text"])
        self.assertEqual([x["kind"] for x in BuddyPerson.objects.get().paper["side"]], ["jobs"])


class OutsideTests(Base):
    def test_through_taptap(self):
        from apps.docker.services import share
        from apps.docker.services.engine import DockerError
        from apps.docker.share.client import public_now
        answer = {"sites": [{"app": relay.NAME, "url": "http://t.example:42001", "api": "https://t.example/gw/newspaper-abc", "note": ""}]}
        with mock.patch("django.db.close_old_connections"), mock.patch.object(share, "_ask", return_value=answer) as ask, mock.patch.object(share, "call") as call:
            self.assertNotIn(relay.NAME, public_now())
            self.assertEqual(relay.switch(True), "")
            self.assertEqual([s["app"] for s in ask.call_args.kwargs["sites"]], [relay.NAME])
            call.assert_called_with("share_service", on=True, timeout=60)
            self.assertEqual(public_now()[relay.NAME]["box"], "/news")
            self.assertEqual(relay.base("http://10.0.0.1"), ("https://t.example/gw/newspaper-abc", True))
            relay.switch(False)
            self.assertNotIn(relay.NAME, public_now())
            self.assertEqual(relay.base("http://10.0.0.1"), ("http://10.0.0.1/news", False))
        with mock.patch.object(share, "_ask", side_effect=DockerError("needs a subscription")):
            self.assertIn("subscription", relay.switch(True))
        self.assertFalse(BuddySettings.get().outside)

    def test_only_an_administrator_opens_it(self):
        self.user("operator", "omar")
        x = Paper.objects.create(user=self.client.get("/buddy/paper/").wsgi_request.user, status="ready")
        self.assertEqual(self.post(f"/buddy/paper/{x.pk}/link/", do="outside").status_code, 403)

    def test_the_codes(self):
        self.assertEqual(len(press.matrix("https://a.example/1")), len(press.matrix("https://a.example/1")[0]))
        self.assertEqual(press.matrix("https://a.example/" + "x" * 300), [])
