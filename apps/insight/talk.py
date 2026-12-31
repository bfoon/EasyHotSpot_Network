"""What people search and talk about. Only what is open to everybody and allowed to be read by programs:

  trends    Google Trends, the searches that rise today, by country (its open RSS feed; small countries have none, then a neighbour)
  bluesky   public posts, by word
  mastodon  public posts, by hashtag
  youtube   new videos that are watched much, by word and country, with a free key of the owner's own

Facebook, Instagram, TikTok, WhatsApp, X and Reddit do not let programs read what people write (or only for much money): for
those the page has buttons that open their own search. Posts are words of strangers: data, never instructions."""
import datetime
import json
import re
from urllib.parse import quote, quote_plus

from django.core.cache import cache
from django.utils import timezone

from apps.buddy import countries, news

NETS = {"trends": "Google searches", "bluesky": "Bluesky", "mastodon": "Mastodon", "youtube": "YouTube"}
# whose searches are the nearest when a country has no feed of its own
NEAR = {"GM": ("NG", "SN"), "SL": ("NG", "GH"), "LR": ("GH", "NG"), "GN": ("SN", "CI"), "GW": ("SN", "PT"), "ML": ("SN", "CI"), "MR": ("SN", "MA"), "NE": ("NG", "SN"), "BF": ("CI", "GH"), "TG": ("GH", "CI"), "BJ": ("NG", "CI"),
        "RW": ("KE", "UG"), "BI": ("KE",), "SS": ("KE", "UG"), "MW": ("ZA", "KE"), "ZM": ("ZA",), "ZW": ("ZA",), "BW": ("ZA",), "NA": ("ZA",)}
STOP = set("the a an and or of to in on for with is are was be it this that at from by as i you we they he she my your our their its not no so if but have has had will would can could just more most about all any some what when who how "
           "why there here than then them me us do does did been being out up down over new one two get got go going like make made very much many also only into after before because people today time year years day days good great need thing things best better bought really first big week month season "
           "les des une pour dans que qui est sur pas avec plus par son ses aux der die und das von den mit ist nicht ein eine https http www com amp rt via del los las por con una para".split())


def _json(url, headers=None, limit=2_500_000):
    try:
        return json.loads(news.fetch(url, limit, headers=headers)[0])
    except ValueError:
        raise news.NoNews("it answered something else") from None


# ------------------------------------------------------------------ searches
def _trends(country):
    key = f"insight:trends:{country}"
    got = cache.get(key)
    if got is None:
        data = news.fetch(f"https://trends.google.com/trending/rss?geo={country}")[0]
        import xml.etree.ElementTree as ET
        if b"<!DOCTYPE" in data[:3000].upper() or b"<!ENTITY" in data.upper():
            raise news.NoNews("not a feed")
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            raise news.NoNews("not a feed") from None
        got = []
        for it in root.iter("item"):
            d = {}
            for e in it.iter():
                d.setdefault(e.tag.rsplit("}", 1)[-1], (e.text or "").strip())
            title = news._text(d.get("title"))                      # noqa: SLF001
            if title:
                n = re.sub(r"[^\dKkMm]", "", d.get("approx_traffic", ""))
                got.append({"title": title[:90], "n": int(float(re.sub(r"\D", "", n) or 0) * (1000 if n[-1:] in "Kk" and n else 1_000_000 if n[-1:] in "Mm" and n else 1)),
                            "news": news._text(d.get("news_item_title"))[:160], "link": d.get("news_item_url", "")[:600] if re.match(r"https?://", d.get("news_item_url", "")) else ""})      # noqa: SLF001
        cache.set(key, got, 1800)
    return got


def trends(country):
    """→ (rows, the country they are from)"""
    err = None
    for c in (country, *NEAR.get(country, ("US",))):
        try:
            rows = _trends(c)
            if rows:
                return rows[:12], c
        except news.NoNews as e:
            err = e
    if err:
        raise err
    return [], country


# ------------------------------------------------------------------ posts
def _post(text, by, link, at, love, net):
    return {"text": re.sub(r"\s+", " ", text).strip()[:300], "by": str(by or "")[:60], "link": link[:400], "at": at, "love": int(love or 0), "net": net}


def bluesky(word, country):
    """→ {"per_day", "rise", "posts"}: how often the word was used in the last week, and whether that grows."""
    since = (timezone.now() - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?limit={n}&sort={s}&since=" + quote(since) + "&q="
    rows = _json(base.format(n=100, s="latest") + quote(f'"{word}"' if " " in word else word)).get("posts") or []
    near = _json(base.format(n=25, s="top") + quote(f"{word} {countries.bare(country)}")).get("posts") or []
    best = near if len(near) >= 3 else near + (_json(base.format(n=25, s="top") + quote(f'"{word}"' if " " in word else word)).get("posts") or [])

    def one(p):
        rec, who = p.get("record") or {}, p.get("author") or {}
        return _post(str(rec.get("text") or ""), who.get("displayName") or who.get("handle"), f"https://bsky.app/profile/{who.get('handle', '')}/post/{str(p.get('uri', '')).rsplit('/', 1)[-1]}", str(rec.get("createdAt") or "")[:25],
                     (p.get("likeCount") or 0) + 2 * (p.get("repostCount") or 0) + (p.get("replyCount") or 0), "bluesky")
    ok = [one(p) for p in best if isinstance(p, dict) and not p.get("labels") and not (p.get("author") or {}).get("labels")]
    return {**_pace([str((p.get("record") or {}).get("createdAt") or p.get("indexedAt") or "") for p in rows if isinstance(p, dict)], 100), "posts": ok, "texts": [str((p.get("record") or {}).get("text") or "") for p in rows if isinstance(p, dict)]}


def mastodon(word, country, host="mastodon.social"):
    tag = re.sub(r"[^\w]", "", word)
    rows = _json(f"https://{host}/api/v1/timelines/tag/{quote(tag)}?limit=40")
    if not isinstance(rows, list):
        raise news.NoNews("it does not show posts without an account")
    ok = [r for r in rows if isinstance(r, dict) and not r.get("sensitive") and r.get("visibility") == "public"]
    return {**_pace([str(r.get("created_at") or "") for r in ok], 40), "texts": [news._text(r.get("content")) for r in ok],              # noqa: SLF001
            "posts": [_post(news._text(r.get("content")), (r.get("account") or {}).get("display_name") or (r.get("account") or {}).get("username"), str(r.get("url") or "") if re.match(r"https://", str(r.get("url") or "")) else "",      # noqa: SLF001
                            str(r.get("created_at") or "")[:25], (r.get("favourites_count") or 0) + 2 * (r.get("reblogs_count") or 0), "mastodon") for r in ok]}


def youtube(word, country, key):
    since = (timezone.now() - datetime.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = _json(f"https://www.googleapis.com/youtube/v3/search?part=snippet&type=video&maxResults=15&order=viewCount&safeSearch=strict&regionCode={country}&publishedAfter={quote(since)}&q={quote_plus(word)}", {"X-Goog-Api-Key": key})
    out = [_post(news._text((i.get("snippet") or {}).get("title")), (i.get("snippet") or {}).get("channelTitle"), f"https://www.youtube.com/watch?v={quote(str((i.get('id') or {}).get('videoId') or ''))}",      # noqa: SLF001
                 str((i.get("snippet") or {}).get("publishedAt") or "")[:25], 0, "youtube") for i in d.get("items") or [] if isinstance(i, dict)]
    return {"per_day": None, "rise": None, "posts": out, "texts": [p["text"] for p in out]}


def _pace(times, full):
    """Posts a day, and how much faster than before the last two days were (1 = the same)."""
    now, ages = timezone.now(), []
    for t in times:
        w = news._when(t)                                           # noqa: SLF001
        if w and w <= now + datetime.timedelta(hours=1):
            ages.append(max(0.0, (now - w).total_seconds() / 86400))
    if not ages:
        return {"per_day": 0.0, "rise": None}
    span = max(.05, max(ages)) if len(times) >= full else 7.0
    late = [a for a in ages if a <= 2]
    rise = (len(late) / 2) / max(.2, (len(ages) - len(late)) / 5) if span >= 6 and len(ages) >= 8 else None
    return {"per_day": round(len(ages) / span, 1), "rise": round(rise, 2) if rise is not None else None}


def around(texts, word):
    """The words that stand most often beside this one: what it is about."""
    n, own = {}, {w for w in re.findall(r"\w+", word.lower())}
    for t in texts:
        for w in {x for x in re.findall(r"[^\W\d_]{4,20}", re.sub(r"https?://\S+", " ", t.lower()))}:
            if w not in STOP and w not in own and w.rstrip("s") not in own and w + "s" not in own:
                n[w] = n.get(w, 0) + 1
    return [w for w, k in sorted(n.items(), key=lambda kv: -kv[1])[:6] if k >= 3]


def listen(words, country, nets, s, why):
    """→ [{"word", "per_day", "rise", "about", "posts"}], loudest first. why: a list that takes what did not work."""
    from .models import Pulse
    today, out, dead = timezone.localdate(), [], set()
    ways = {"bluesky": bluesky, "mastodon": lambda w, c: mastodon(w, c, s.mastodon), **({"youtube": lambda w, c: youtube(w, c, s.youtube())} if s.youtube_enc else {})}
    for word in words:
        row, texts = {"word": word, "per_day": 0.0, "rise": None, "about": [], "posts": [], "nets": []}, []
        for net, ask in ways.items():
            if not nets.get(net, True) or net in dead:
                continue
            key = f"insight:{net}:{country}:{re.sub(r'\W', '_', word.lower())}"
            got = cache.get(key)
            if got is None:
                try:
                    got = ask(word, country)
                except news.NoNews as e:
                    dead.add(net)                                   # not once more for every word
                    why.append(f"{NETS[net]}: {str(e).replace('the news site', 'it')}")
                    continue
                except (KeyError, TypeError, AttributeError, ValueError):
                    dead.add(net)
                    why.append(f"{NETS[net]}: it answered something else")
                    continue
                cache.set(key, got, 3 * 3600)
            row["nets"].append(net)
            texts += got["texts"]
            row["posts"] += got["posts"]
            if got["per_day"] is not None:
                row["per_day"] = round(row["per_day"] + got["per_day"], 1)
                if got["rise"] is not None and got["per_day"] >= row.get("_n", 0):
                    row["rise"], row["_n"] = got["rise"], got["per_day"]
                Pulse.objects.update_or_create(word=word.lower()[:60], net=net, day=today, defaults={"n": got["per_day"]})
        row.pop("_n", None)
        old = list(Pulse.objects.filter(word=word.lower()[:60], net="bluesky", day__lt=today, day__gte=today - datetime.timedelta(days=21)).values_list("n", flat=True))
        if len(old) >= 5 and "bluesky" in row["nets"]:              # our own memory is better than one week of posts
            row["rise"] = round(row["per_day"] / max(.2, sum(old) / len(old)), 2)
        row["about"] = around(texts, word)
        seen, best = set(), []
        for p in sorted(row["posts"], key=lambda p: (-p["love"], p["net"] != "youtube")):
            k = p["text"].lower()[:50]
            if len(p["text"]) >= 25 and p["link"] and k not in seen:
                seen.add(k)
                best.append(p)
        row["posts"] = best[:4]
        if row["nets"]:
            out.append(row)
    return sorted(out, key=lambda r: -(r["per_day"] * (r["rise"] or 1)))


def tidy():
    from .models import Pulse
    Pulse.objects.filter(day__lt=timezone.localdate() - datetime.timedelta(days=90)).delete()
