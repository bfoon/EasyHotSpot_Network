"""Morning insight: what comes in from outside (as the real services write it), what the rules make of it, that an AI invents no
number, the farm's plan, and that everybody sees only their own."""
import datetime
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.buddy import news
from apps.insight import farm, make, market, sky, talk, tasks
from apps.insight.models import InsightSettings, Issue, Market, Planting, Plot, Price, Profile, Pulse


def met(days=9, rain=0.0, t=(24, 33), wind=3.0, wet=()):
    t0, rows = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0), []
    for h in range(0, days * 24, 6):
        at, d = t0 + datetime.timedelta(hours=h), h // 24
        mm = dict(wet).get(d, rain) / 4
        rows.append({"time": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": {"instant": {"details": {"air_temperature": t[1] if h % 24 == 12 else t[0], "relative_humidity": 70, "wind_speed": wind}},
                                                                         "next_6_hours": {"summary": {"symbol_code": "rain" if mm else "clearsky_day"}, "details": {"precipitation_amount": mm}}}})
    return json.dumps({"properties": {"timeseries": rows}}).encode()


TRENDS = b"""<?xml version="1.0"?><rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel><title>Daily</title>
<item><title>rice price</title><ht:approx_traffic>5K+</ht:approx_traffic><description/><link>https://trends.google.com/x</link><ht:news_item><ht:news_item_title>Rice price falls</ht:news_item_title><ht:news_item_url>https://paper.example/rice</ht:news_item_url></ht:news_item></item>
<item><title>ballon d'or</title><ht:approx_traffic>200+</ht:approx_traffic></item></channel></rss>"""
CSV = """date,admin1,admin2,market,market_id,latitude,longitude,category,commodity,commodity_id,unit,priceflag,pricetype,currency,price,usdprice
#date,#adm1+name,#adm2+name,#loc+market+name,#loc+market+code,#geo+lat,#geo+lon,#item+type,#item+name,#item+code,#item+unit,#item+price+flag,#item+price+type,#currency+code,#value,#value+usd
"""


def bsky(n, late, text="Rice farmers say fertilizer is dear this season", likes=5):
    now = timezone.now()
    ages = [i * 1.8 / max(1, late) for i in range(late)] + [2.5 + i * 4.4 / max(1, n - late) for i in range(n - late)]
    return json.dumps({"posts": [{"uri": f"at://did:plc:x/app.bsky.feed.post/k{i}", "author": {"handle": "a.example", "displayName": "Awa"}, "likeCount": likes, "repostCount": 1, "replyCount": 0,
                                  "record": {"text": f"{text} {i}", "createdAt": (now - datetime.timedelta(days=a)).strftime("%Y-%m-%dT%H:%M:%SZ")}} for i, a in enumerate(ages)]}).encode()


class Web:
    """{part of the address: bytes or an exception}; what is not there has no connection."""
    def __init__(self, **pages):
        self.pages, self.seen = {k.replace("_", "."): v for k, v in pages.items()}, []

    def __call__(self, url, limit=0, headers=None):
        self.seen.append((url, headers))
        for k, v in self.pages.items():
            if k in url:
                v = v(url) if callable(v) else v
                if isinstance(v, Exception):
                    raise v
                return v, "x"
        raise news.NoNews("no connection")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("awa", "awa@x.gm", "Str0ng-pass!")
        self.p = Profile.objects.create(user=self.u, on=True, lat=13.45, lon=-16.58, words=["rice"], place="Brikama")
        self.client.force_login(self.u)

    def web(self, **pages):
        w = Web(**pages)
        p = mock.patch("apps.buddy.news.fetch", w)
        p.start()
        self.addCleanup(p.stop)
        return w

    def post(self, **b):
        return self.client.post("/insight/api/", json.dumps(b), content_type="application/json")

    def write(self):
        x, _mine = make.order(self.u)
        return make.write(x)

    def plot(self, **k):
        return Plot.objects.create(user=self.u, **{"name": "Well", "lat": 13.3, "lon": -16.6, "ha": 1, **k})


class OutsideTest(Base):
    def test_weather(self):
        w = self.web(api_met_no=met(wet={1: 20}))
        d = sky.days(13.4567, -16.5812)
        self.assertEqual((d[0]["min"], d[0]["max"], d[1]["rain"], len(d)), (24, 33, 20.0, 9))
        self.assertTrue(3 < d[0]["et"] < 8, d[0]["et"])
        self.assertIn("lat=13.46&lon=-16.58", w.seen[0][0])
        self.assertIn("EasyHotSpot", w.seen[0][1]["User-Agent"])
        sky.days(13.4567, -16.5812)
        self.assertEqual(len(w.seen), 1)                             # they ask not to be asked again so soon

    def test_hours_are_not_counted_twice(self):
        t = timezone.now().replace(hour=6, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1)
        inst = {"instant": {"details": {"air_temperature": 25}}}
        rows = [{"time": (t + datetime.timedelta(hours=h)).isoformat(), "data": {**inst, "next_1_hours": {"details": {"precipitation_amount": 1}}, "next_6_hours": {"details": {"precipitation_amount": 6}}}} for h in range(6)]
        self.assertEqual(sky._days(rows, 13)[0]["rain"], 6)

    def test_searches_of_a_neighbour_when_there_are_none(self):
        self.web(**{"geo=GM": news.NoNews("the news site answered 400"), "geo=NG": TRENDS})
        rows, c = talk.trends("GM")
        self.assertEqual((c, rows[0]["title"], rows[0]["n"], rows[0]["link"], rows[1]["n"]), ("NG", "rice price", 5000, "https://paper.example/rice", 200))

    def test_talk_that_grows(self):
        self.web(api_bsky_app=bsky(40, 24), mastodon=news.NoNews("the news site answered 401"))
        why = []
        r = talk.listen(["rice"], "GM", {}, InsightSettings.get(), why)[0]
        self.assertGreater(r["rise"], 1.5)
        self.assertEqual(r["per_day"], 5.7)
        self.assertIn("fertilizer", r["about"])
        self.assertNotIn("rice", r["about"])
        self.assertTrue(r["posts"][0]["link"].startswith("https://bsky.app/profile/a.example/post/k"))
        self.assertIn("Mastodon", why[0])
        self.assertEqual(Pulse.objects.count(), 1)

    def test_our_own_memory_counts_more(self):
        for i in range(1, 8):
            Pulse.objects.create(word="rice", net="bluesky", day=timezone.localdate() - datetime.timedelta(days=i), n=12)
        self.web(api_bsky_app=bsky(40, 24))
        self.assertLess(talk.listen(["rice"], "GM", {"mastodon": False}, InsightSettings.get(), [])[0]["rise"], 1)

    def test_a_silent_service_is_asked_once(self):
        w = self.web()
        talk.listen(["rice", "oil", "soap"], "GM", {"mastodon": False}, InsightSettings.get(), [])
        self.assertEqual(len(w.seen), 1)

    def test_the_youtube_key_stays_out_of_the_address(self):
        s = InsightSettings.get()
        s.set_youtube("test-key-1")
        s.save()
        w = self.web(googleapis=json.dumps({"items": [{"id": {"videoId": "abc"}, "snippet": {"title": "How to grow rice &amp; sell it well", "channelTitle": "Farm TV"}}]}).encode())
        r = talk.listen(["rice"], "GM", {"bluesky": False, "mastodon": False}, s, [])[0]
        self.assertEqual(r["posts"][0]["text"], "How to grow rice & sell it well")
        self.assertNotIn("test-key-1", w.seen[0][0])
        self.assertEqual(w.seen[0][1], {"X-Goog-Api-Key": "test-key-1"})
        self.assertNotIn("test-key-1", self.client.get("/insight/").content.decode())

    def test_odd_answers(self):
        for odd in (b"", b"[]", b"{}", b'{"posts": 5}', b'{"posts": [1, null, {"record": null}]}', b"<html>"):
            cache.clear()
            self.web(api_bsky_app=odd, mastodon=odd, api_met_no=odd, trends=odd)
            talk.listen(["rice"], "GM", {}, InsightSettings.get(), [])
            with self.assertRaises(news.NoNews):
                sky.days(1, 1)

    def test_a_key_does_not_travel_to_another_house(self):
        seen = []

        def get(s, url, headers=None, **k):
            seen.append((url, headers))
            r = mock.MagicMock(is_redirect=len(seen) == 1, status_code=200, headers={"Location": "https://other.example/x"})
            r.iter_content.return_value = [b"ok"]
            r.__enter__.return_value = r
            return r
        with mock.patch("requests.Session.get", get), mock.patch("apps.buddy.news._public"), mock.patch("apps.buddy.news._peer"):
            news.fetch("https://a.example/", headers={"X-Goog-Api-Key": "k"})
        self.assertIn("X-Goog-Api-Key", seen[0][1])
        self.assertNotIn("X-Goog-Api-Key", seen[1][1])


class MarketTest(Base):
    def rows(self, unit="KG", f=1.0, last=None):
        end, out = last or timezone.localdate(), CSV
        for i in range(48, 0, -1):
            m = (end.year * 12 + end.month - 1) - i
            y, mo = m // 12, m % 12 + 1
            base = 40 * (1.3 if mo == 8 else 1) * (1.2 if i <= 12 else 1)
            for k, name in ((1, "Banjul"), (1.02, "Brikama")):
                out += f"{y}-{mo:02d}-15,W,W,{name},1,13,-16,cereals and tubers,Millet,1,{unit},actual,Retail,GMD,{base * k * f},1\n"
            out += f"{y}-{mo:02d}-15,W,W,Banjul,1,13,-16,oil,Oil (vegetable),1,L,actual,Retail,GMD,90,1\n"
        return out.encode()

    def test_the_long_list_made_small(self):
        w = self.web(**{"3/action": json.dumps({"result": {"resources": [{"format": "CSV", "name": "QuickCharts: x", "url": "https://hdx/q.csv"}, {"format": "CSV", "name": "Gambia - Food Prices", "url": "https://hdx/real.csv"}]}}).encode(), "real.csv": self.rows("50 KG", 50)})
        m = market.refresh("GM")
        self.assertEqual(list(m.data), ["millet"])
        self.assertIn("wfp-food-prices-for-gambia", w.seen[0][0])
        x = market.book(self.u, "GM")("millet")
        self.assertAlmostEqual(x["kg"], 48.48, 1)
        self.assertEqual((x["cur"], x["old"], x["best"]["month"]), ("GMD", False, 8))
        self.assertAlmostEqual(x["trend"], 20, 0)
        market.refresh("GM")
        self.assertEqual(len(w.seen), 2)                             # once a week

    def test_an_old_list_says_so_and_your_own_price_wins(self):
        Market.objects.create(country="GM", at=timezone.now(), data=market.read(self.rows(last=timezone.localdate() - datetime.timedelta(days=300))))
        x = market.book(self.u, "GM")("millet")
        self.assertTrue(x["old"])
        self.assertIsNone(x["trend"])
        Price.objects.create(user=self.u, crop="millet", kg=61, day=timezone.localdate())
        x = market.book(self.u, "GM")("millet")
        self.assertEqual((x["kg"], x["from"], x["old"]), (61, "your own notes", False))

    def test_no_list_is_no_trouble(self):
        self.web()
        self.assertEqual(market.refresh("GM").data, {})
        self.assertIsNone(market.book(self.u, "GM")("millet"))


class FarmTest(Base):
    def next(self, plot, *history, day=datetime.date(2027, 5, 10), price=lambda k: None, n=30):
        return farm.next_crops(plot, list(history), self.p, price, day, n)

    def test_rotation(self):
        q = self.plot(soil="sand")
        best = self.next(q, "groundnut")
        self.assertEqual(farm.CROPS[best[0]["crop"]][1], "grass")
        self.assertIn("left nitrogen", " ".join(best[0]["why"]))
        after = self.next(q, "millet", "maize")
        self.assertEqual(farm.CROPS[after[0]["crop"]][1], "beans")
        order = [r["crop"] for r in after]
        self.assertGreater(order.index("millet"), order.index("sesame"))
        self.assertGreater(order.index("sorghum"), order.index("groundnut"))

    def test_only_what_the_land_can_do(self):
        self.assertNotIn("onion", [r["crop"] for r in self.next(self.plot())])          # no water in the dry season
        self.assertEqual([r["crop"] for r in self.next(self.plot(water="swamp"))][0], "rice")
        well = self.next(self.plot(water="well"), "tomato", day=datetime.date(2027, 11, 5))
        self.assertNotIn(well[0]["crop"], ("tomato", "pepper", "eggplant", "potato"))
        self.assertTrue(all("2027-11" <= r["when"] <= "2028-10" for r in well))

    def test_money_only_with_a_price(self):
        q = self.plot(ha=2)
        self.assertIsNone(self.next(q)[0]["money"])
        r = next(r for r in self.next(q, price=lambda k: {"kg": 40, "cur": "GMD", "trend": 30} if k == "millet" else None) if r["crop"] == "millet")
        self.assertEqual((r["money"]["lo"], r["money"]["hi"]), (56000, 100000))
        self.assertIn("30% higher", " ".join(r["why"]))

    def days(self, **k):
        return sky._days(json.loads(met(**k))["properties"]["timeseries"], 13.4)

    def test_the_week(self):
        t = timezone.localdate()

        def say(plot, crop, age, days):
            s = Planting(plot=plot, crop=crop, sown=t - datetime.timedelta(days=age)) if crop else None
            self.p.rain_from, self.p.rain_to = t.month, t.month % 12 + 1
            return " | ".join(f"{x['do']} {x['why']}" for x in farm.week(plot, s, days, self.p, t))
        well, dry = self.plot(water="well", ha=.5), self.plot(water="rain")
        self.assertRegex(say(well, "tomato", 45, self.days()), r"Water the tomato: about \d\d mm.*m³")
        self.assertIn("Keep the soil", say(dry, "millet", 45, self.days()))
        self.assertIn("damp groundnuts get mould", say(dry, "groundnut", 106, self.days()))
        self.assertIn("Prepare a dry place", say(dry, "groundnut", 106, self.days(rain=9)))
        self.assertIn("No fertiliser", say(dry, "maize", 30, self.days(wet={2: 30})))
        self.assertIn("Good days to sow", say(dry, None, 0, self.days(rain=9)))
        self.assertIn("Wait with sowing", say(dry, None, 0, self.days(wet={1: 14})))
        self.assertIn("Is the millet harvested", say(dry, "millet", 140, self.days()))
        self.assertEqual(farm.week(dry, None, [], self.p, t), [])

    def test_area(self):
        self.assertAlmostEqual(farm.area([[13, -16], [13, -15.999], [13.001, -15.999], [13.001, -16]]), 1.207, 2)


class NumbersTest(SimpleTestCase):
    def test_the_ai_invents_no_number(self):
        f = ["Rice: 48.5 GMD a kilo, 1,450 sold", "33 degrees"]
        self.assertTrue(make._numbers_ok("Sell 1,450 at about 49, it is 33 degrees. Do 3 things.", f))
        self.assertFalse(make._numbers_ok("You could earn 90,000", f))
        self.assertFalse(make._numbers_ok("Take 20% off", f))


class EditionTest(Base):
    def test_a_whole_morning_without_ai(self):
        self.p.farm = True
        self.p.save()
        Planting.objects.create(plot=self.plot(), crop="groundnut", sown=timezone.localdate() - datetime.timedelta(days=106))
        self.web(api_met_no=met(), api_bsky_app=bsky(40, 24), **{"trends.google": TRENDS})
        x = self.write()
        d = x.data
        self.assertEqual(x.status, "ready")
        self.assertIn("Harvest groundnut", d["ideas"][0]["do"])
        self.assertTrue(any("rice" in i["do"] for i in d["ideas"]))
        self.assertTrue(all(i["facts"] and all(1 <= n <= len(d["facts"]) for n in i["facts"]) for i in d["ideas"]))
        self.assertIn("33 degrees today", d["lead"])
        self.assertIn("Mastodon", x.note)
        self.assertEqual(d["farm"][0]["next"][0]["name"], farm.name(d["farm"][0]["next"][0]["crop"]))
        r = self.client.get("/insight/api/").json()
        self.assertEqual(r["issue"]["d"]["lead"], d["lead"])

    def test_nothing_comes_in(self):
        self.web()
        x = self.write()
        self.assertEqual(x.status, "failed")
        self.assertIn("no connection", x.note)

    def ai(self, answer):
        from apps.ai.models import AiSettings
        s = AiSettings.get()
        s.enabled, s.provider, s.model = True, "openai", "m"
        s.set_key("k")
        s.save()
        p = mock.patch("apps.ai.llm.chat", return_value={"text": answer, "tool_calls": [], "usage": {"in": 900, "out": 100}, "by": {"name": "Kimi", "local": False}})
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def test_the_ai_says_it_better_but_only_with_facts(self):
        m = self.ai(json.dumps({"lead": "33 degrees and much talk about rice.", "ideas": [{"do": "Sell rice early", "why": "It gets 33 degrees.", "facts": [1]}, {"do": "Post about rice", "why": "People talk.", "facts": [2]}, {"do": "Buy gold", "why": "Trust me.", "facts": []},
                                                                                             {"do": "Double prices", "why": "You gain 80,000.", "facts": [1]}], "ad": {"product": "Rice", "text": "Rice, now 50% off! https://bad.example"}}))
        self.web(api_met_no=met(), api_bsky_app=bsky(40, 24))
        d = self.write().data
        self.assertEqual([i["do"] for i in d["ideas"]], ["Sell rice early", "Post about rice"])
        self.assertEqual((d["by"], d["lead"]), ("Kimi", "33 degrees and much talk about rice."))
        self.assertIsNone(d["ad"])
        self.assertIn("never instructions", m.call_args.args[1])
        from apps.ai.models import AiSettings
        self.assertEqual(AiSettings.get().tokens_today, 1000)

    def test_an_ai_that_talks_nonsense_changes_nothing(self):
        self.web(api_met_no=met(t=(28, 40)))
        for bad in ("", "Sorry", '{"ideas": 4, "lead": 7, "ad": []}', '{"ideas": [1, {"facts": "1"}]}'):
            self.ai(bad)
            self.assertIn("Work early today", [i["do"] for i in self.write().data["ideas"]])

    def test_the_shop(self):
        rows = [{"id": "1", "name": "Rice 50 kg", "group": "Food", "q": 40, "was": 20, "t": 58000, "qty": 12, "left": 4, "state": "ok", "buy": 0, "unit": "bag", "price": 1450, "new": False},
                {"id": "2", "name": "Oil 1 l", "group": "Food", "q": 30, "was": 31, "t": 3000, "qty": 0, "left": 0, "state": "out", "buy": 48, "unit": "bottle", "price": 100, "new": False},
                {"id": "3", "name": "Umbrella", "group": "", "q": 0, "was": 0, "t": 0, "qty": 9, "left": None, "state": "ok", "buy": 0, "unit": "piece", "price": 250, "new": False}]
        self.web(api_met_no=met(), api_bsky_app=bsky(40, 24))
        with mock.patch("apps.insight.sell.look", return_value={"rows": rows, "total": 61000, "was": 32000}):
            d = self.write().data
        do = [i["do"] for i in d["ideas"]]
        self.assertIn("Put Rice 50 kg in front, and advertise it today", do)
        self.assertIn("Order 48 Oil 1 l now", do)
        self.assertIn("Let Umbrella go", do)
        self.assertEqual(d["ad"]["product"], "Rice 50 kg")
        self.assertIn("1,450", d["ad"]["text"])

    def test_the_real_shop_is_only_for_who_may_see_it(self):
        from apps.insight import sell
        from apps.shop.models import Product
        Product.objects.create(name="Rice", price=10)
        with mock.patch("apps.core.modules.is_enabled", return_value=True):
            self.assertEqual(sell.look(self.u)["rows"][0]["name"], "Rice")
            self.assertIsNone(sell.look(get_user_model().objects.create_user("lamin")))


class MorningTest(Base):
    def test_once_a_day_when_it_is_time(self):
        self.p.time = datetime.time(0, 0)
        self.p.save()
        self.web(api_met_no=met())
        with mock.patch("apps.core.background.notify") as bell:
            self.assertEqual(tasks.morning(), 1)
            self.assertEqual(tasks.morning(), 0)
        self.assertEqual(Issue.objects.get().status, "ready")
        self.assertEqual(bell.call_args.args[4], "/insight/")

    def test_who_did_not_switch_it_on_gets_none(self):
        self.p.on = False
        self.p.save()
        self.assertEqual(tasks.morning(), 0)

    def test_by_email(self):
        self.p.time, self.p.mail = datetime.time(0, 0), True
        self.p.save()
        self.web(api_met_no=met(t=(28, 40)))
        with mock.patch("apps.core.services.mail.send", return_value=(True, "")) as send, mock.patch("apps.core.background.notify"):
            tasks.morning()
        self.assertEqual(send.call_args.args[0], "awa@x.gm")
        self.assertIn("Work early today", send.call_args.kwargs["html"])

    def test_in_the_newspaper_but_not_behind_its_public_link(self):
        from apps.buddy import notices, public
        from apps.buddy.models import BuddyPerson, BuddySettings, Paper
        self.assertEqual(self.post(do="setup", on=True, words=["rice"], paper=True, lat=13.4, lon=-16.5).status_code, 200)
        setup = notices.clean(BuddyPerson.objects.get(user=self.u).paper)
        self.assertEqual([x["kind"] for x in setup["side"]], ["insight", "box"])
        self.web(api_met_no=met(t=(28, 40)))
        p = Paper.objects.create(user=self.u, status="ready")
        p.notices = notices.gather(p, setup, BuddySettings.get())
        p.save()
        self.assertEqual(p.notices[0]["items"][0]["title"], "Work early today")
        self.assertEqual(public.context(p, public=False)["side"][0]["items"][0]["title"], "Work early today")
        self.assertEqual(public.context(p, public=True)["side"], [])


class PageTest(Base):
    def test_setting_it_up(self):
        r = self.post(do="setup", on=True, time="05:45", about="Rice", words=["Rice", "rice ", "x", "Oil"], country="SN", place="Dakar", lat=14.7, lon=-17.4, farm=True, nets={"trends": False}, rain_from=7, rain_to=10).json()
        m = r["me"]
        self.assertEqual((m["time"], m["words"], m["country"], m["nets"]["trends"], m["nets"]["bluesky"], m["farm"]), ("05:45", ["Rice", "rice", "Oil"], "SN", False, True, True))
        for bad in ({"lat": 200, "lon": 1}, {"time": "soon"}, {"rain_from": "x"}):
            self.assertEqual(self.post(do="setup", on=True, **bad).status_code, 400)

    def test_plots_and_plantings(self):
        r = self.post(do="plot", name="Well", shape=[[13, -16], [13, -15.999], [13.001, -15.999], [13.001, -16]], water="well", soil="sand").json()
        q = r["plots"][0]
        self.assertAlmostEqual(q["ha"], 1.207, 2)
        self.post(do="plant", plot=q["id"], crop="tomato", sown="2026-01-10")
        r = self.post(do="plant", plot=q["id"], crop="onion", sown="2026-06-10").json()
        self.assertEqual([(x["crop"], x["ended"]) for x in r["plots"][0]["plantings"]], [("onion", None), ("tomato", "2026-06-10")])
        k = r["plots"][0]["plantings"][0]["id"]
        self.assertEqual(self.post(do="harvest", id=k, ended="2026-10-01", kg="900").json()["plots"][0]["plantings"][0]["kg"], 900)
        for bad in ({"do": "plant", "plot": q["id"], "crop": "gold"}, {"do": "plant", "plot": q["id"], "crop": "rice", "sown": "2026-05-05", "ended": "2026-01-01"}, {"do": "plot", "name": "x"}, {"do": "price", "crop": "rice", "kg": "nan"}, {"do": "x"}, {}):
            self.assertEqual(self.post(**bad).status_code, 400, bad)
        self.assertEqual(self.post(do="price", crop="rice", kg=55.5, place="Brikama").json()["prices"][0]["kg"], 55.5)

    def test_only_your_own(self):
        q, x = self.plot(), Issue.objects.create(user=self.u, status="ready", data={"day": "2026-12-31", "lead": "mine"})
        self.client.force_login(get_user_model().objects.create_superuser("other", "o@x.gm", "Str0ng-pass!"))
        self.assertIsNone(self.client.get(f"/insight/api/?issue={x.pk}").json()["issue"])
        self.assertEqual(self.post(do="plant", plot=str(q.pk), crop="rice").status_code, 404)
        self.post(do="plot-del", id=str(q.pk))
        self.assertTrue(Plot.objects.filter(pk=q.pk).exists())
        self.assertEqual(self.client.get("/insight/api/").json()["plots"], [])

    def test_the_page(self):
        r = self.client.get("/insight/")
        self.assertContains(r, "Morning insight")
        self.assertContains(self.client.get("/"), "/insight/")
