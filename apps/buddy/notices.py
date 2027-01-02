"""The side column of the newspaper: what somebody wants beside the news. The box's own news, calls for procurement,
vacancies, or a list of their own; each from words, a place and websites, whichever of these they gave.

  websites given   → only those are read: their own feed when they have one, else the links on the page itself. For a bare
                     address (gra.gm) the page about tenders or jobs is found from the front page.
  no websites      → tenders: the World Bank's open list of procurement notices, and the news; the rest: the news.

What a site does not want programs to read (robots.txt) is not read. Every address goes through news.fetch, which never
opens anything inside the box's own network. A notice keeps its title, who published it, its last day and its address."""
import datetime
import json
import logging
import re
from urllib.parse import quote, quote_plus, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from django.core.cache import cache
from django.utils import timezone

from . import brain, news
from .countries import NAMES

log = logging.getLogger("ehs.buddy")
KINDS = {"box": "From your own box", "insight": "My business this morning", "tenders": "Calls for procurement", "jobs": "Vacancies", "list": "Your own list"}
ICONS = {"box": "bi-hdd-network", "insight": "bi-sunrise", "tenders": "bi-briefcase", "jobs": "bi-person-workspace", "list": "bi-list-stars"}
WORDS = {"tenders": r"tender|procure|bid\b|bids\b|bidding|rfp\b|rfq\b|eoi\b|reoi|expressions? of interest|request for (proposal|quotation|application)s?|quotation|appel d.offres|call for",
         "jobs": r"vacanc|job\b|jobs\b|career|recruit|employment|hiring|position|officer|assistant|manager|specialist|consultant|internship|emploi|recrutement"}
DOORS = {"tenders": r"tender|procurement|bids?\b|appels? d.offres", "jobs": r"jobs?\b|vacanc|career|recruitment|employment|work with us|emploi"}
OVER = re.compile(r"\b(expired|position filled|deadline passed|no longer (open|available)|applications? closed|closed\b|cancell?ed|awarded|contract award)\b", re.I)
GENERIC = re.compile(r"^(read more|more|view|view details|details|apply|apply now|download|click here|continue reading|see more|learn more|open|here|next|previous|share|home|login|sign in|register|contact.*|about.*|privacy.*|terms.*)\W*$", re.I)
SUGGEST = {"GM": {"tenders": ["gra.gm/jobs", "nawec.gm/?tag=bid"], "jobs": ["unjobs.org/countries/gambia", "gra.gm/jobs"]}}
STYLES = ("broadsheet", "street", "market", "glossy", "gazette", "wire")
SIZES = ("a4", "a3", "letter")
SITES, BLOCKS, ITEMS = 5, 4, 12
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


# ------------------------------------------------------------------ how somebody wants their paper
def _s(x, n):
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f]", " ", str(x or ""))).strip()[:n]


def site(x):
    """gra.gm/jobs, https://…: → an address, or "" """
    x = _s(x, 300).replace(" ", "")
    if not x:
        return ""
    if not re.match(r"https?://", x, re.I):
        x = "https://" + x
    try:
        u = urlsplit(x)
        ok = u.hostname and "." in u.hostname and u.port in (None, 80, 443) and not u.username and re.fullmatch(r"[\w.-]+", u.hostname)
    except ValueError:
        ok = False
    return x if ok else ""


def clean(d):
    """What the page sent, as the box keeps it."""
    d = d if isinstance(d, dict) else {}
    side = []
    for r in d["side"][:BLOCKS] if isinstance(d.get("side"), list) else [{"kind": "box"}]:
        if not isinstance(r, dict) or r.get("kind") not in KINDS:
            continue
        x = {"kind": r["kind"], "title": _s(r.get("title"), 50) or KINDS[r["kind"]]}
        if r["kind"] not in ("box", "insight"):
            x["words"] = _s(r.get("words"), 160)
            x["place"] = _s(r.get("place"), 60)
            sites = r.get("sites") if isinstance(r.get("sites"), list) else re.split(r"[\s,]+", str(r.get("sites") or ""))
            x["sites"] = list(dict.fromkeys(s for s in map(site, sites) if s))[:SITES]
        elif any(y["kind"] == r["kind"] for y in side):
            continue
        side.append(x)
    return {"style": d.get("style") if d.get("style") in STYLES else "broadsheet", "size": d.get("size") if d.get("size") in SIZES else "a4", "title": _s(d.get("title"), 34),
            "country": d.get("country") if d.get("country") in NAMES else "", "split": bool(d.get("split")), "white": bool(d.get("white")), "codes": d.get("codes") is not False, "puzzle": d.get("puzzle") is not False, "meetings": d.get("meetings") is not False, "side": side,
            "mail": _mail(d.get("mail") if isinstance(d.get("mail"), dict) else {})}


def _mail(m):
    """The link in their email every morning. "base": the box's address as this person uses it (the page never sets it)."""
    to = _s(m.get("to"), 120)
    return {"on": bool(m.get("on")), "to": to if re.fullmatch(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]{2,}", to) else "", "box": bool(m.get("box")), "days": m.get("days") if m.get("days") in (1, 7, 30) else 7,
            "base": m["base"][:200] if re.match(r"https?://[\w.:\[\]-]+$", str(m.get("base") or "")) else ""}


# ------------------------------------------------------------------ dates in words
DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?[\s-]+(?:of\s+)?[A-Z][a-z]{2,8}\.?,?[\s-]+\d{4}|[A-Z][a-z]{2,8}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}[/.]\d{1,2}[/.]\d{4})"
DUE = re.compile(r"(?i:deadline|closing date|clos(?:es|ing)|due|submi(?:t|ssion)|not later than|no later than|on or before|apply by|expires?|before)\b[^.\n]{0,60}?" + DATE)


def date(s):
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s.strip().replace(",", " ").replace(" of ", " "))
    try:
        if m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", s):
            return datetime.date(*map(int, m.groups()))
        if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", s):
            return datetime.date(int(m[3]), int(m[2]), int(m[1]))          # day first, as most of the world writes
        if m := re.fullmatch(r"(\d{1,2})[\s-]+([A-Za-z]+)\.?[\s-]+(\d{4})", s):
            return datetime.date(int(m[3]), MONTHS[m[2][:3].lower()], int(m[1]))
        if m := re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2})\s+(\d{4})", s):
            return datetime.date(int(m[3]), MONTHS[m[1][:3].lower()], int(m[2]))
    except (ValueError, KeyError):
        pass
    return None


def due(text):
    """The last day, when the text names one."""
    got = [d for d in (date(m.group(1)) for m in DUE.finditer(text or "")) if d]
    if got:
        return max(got)                                     # an extended deadline counts, not the first one
    m = re.search(r"(?i)\bcloses? in (\d{1,3}) days?", text or "")
    return timezone.localdate() + datetime.timedelta(days=int(m[1])) if m else None


# ------------------------------------------------------------------ reading a website
def allowed(url):
    u = urlsplit(url)
    key = f"buddy:robots:{u.scheme}:{u.netloc}"
    text = cache.get(key)
    if text is None:
        try:
            text = news.fetch(f"{u.scheme}://{u.netloc}/robots.txt", 200_000)[0].decode(errors="replace")
        except news.NoNews:
            text = ""
        cache.set(key, text, 86400)
    if "disallow" not in text.lower():
        return True
    p = RobotFileParser()
    p.parse(text.splitlines())
    return p.can_fetch("EasyHotSpot", url)


def get(url):
    """→ (bytes, type, the address it was read from)"""
    key = "buddy:page:" + re.sub(r"\W", "_", url)[-200:]
    got = cache.get(key)
    if got is None:
        if not allowed(url):
            raise news.NoNews("it does not want programs to read this page")
        try:
            got = (*news.fetch(url), url)
        except news.NoNews as e:
            if not url.startswith("https:") or "no connection" not in str(e):
                raise
            url = "http:" + url[6:]                          # many small sites have no https
            got = (*news.fetch(url), url)
        cache.set(key, got, 1800)
    return got


def _doc(data):
    from lxml import html as H
    try:
        d = H.fromstring(data, parser=H.HTMLParser(encoding=_charset(data), no_network=True))
    except (ValueError, TypeError, LookupError, H.etree.ParserError):
        raise news.NoNews("the page cannot be read") from None
    for bad in d.xpath("//script|//style|//noscript|//template|//svg|//form"):
        bad.drop_tree()
    return d


def _charset(data):
    m = re.search(rb"charset=[\"']?([\w-]+)", data[:3000], re.I)
    return m[1].decode() if m else "utf-8"


def _t(e):
    return re.sub(r"\s+", " ", " ".join(e.itertext())).strip()


def links(data, base):
    """Every link of a page that could be a notice: [{title, link, text (what stands around it)}]"""
    d = _doc(data)
    own = urlsplit(base).hostname or ""
    out, seen = [], set()
    for a in d.iter("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        try:
            link = urljoin(base, href)
        except ValueError:
            continue
        if not re.match(r"https?://", link) or link.split("#")[0].rstrip("/") == base.split("#")[0].rstrip("/"):
            continue
        if any(p.tag in ("nav", "footer") for p in a.iterancestors() if isinstance(p.tag, str)):
            menu = True
        else:
            menu = False
        title, block = _t(a), a
        for p in a.iterancestors():                          # the row, card or paragraph it stands in, not the whole page
            if p.tag == "body" or len(_t(p)) > 700 or len({x.get("href") for x in p.iter("a") if len(_t(x)) > 15 and x.get("href") != a.get("href")}) > 1:
                break
            block = p
        head = a.xpath(".//h1|.//h2|.//h3|.//h4|.//h5") or (block.xpath(".//h1|.//h2|.//h3|.//h4|.//h5") if GENERIC.match(title) or len(title) < 12 else [])
        if head and len(_t(head[0])) > 8:
            title = _t(head[0])
        if len(title) < 6 or GENERIC.match(title):
            continue
        key = link.split("#")[0]
        if key in seen:
            continue
        seen.add(key)
        out.append({"title": title[:220], "link": link[:900], "text": _t(block)[:900], "menu": menu, "own": own})
    return out


def _any(words):
    ws = [w.strip().lower() for w in re.split(r"[,;\n]", words or "") if w.strip()]
    return re.compile("|".join(r"\b" + re.escape(w).replace(r"\ ", r"\s+") for w in ws), re.I) if ws else None


def _feed_of(data, base):
    m = re.search(rb"<link\b[^>]*type=[\"']application/(?:rss|atom)\+xml[\"'][^>]*>", data[:200_000], re.I)
    h = re.search(rb"href=[\"']([^\"']+)", m[0], re.I) if m else None
    return urljoin(base, h[1].decode(errors="replace").replace("&amp;", "&")) if h else ""


def read(url, kind, words):
    """One website → its notices."""
    data, ct, at = get(url)
    host = (urlsplit(at).hostname or "").removeprefix("www.")
    want, usual = _any(words), re.compile(WORDS[kind], re.I) if kind in WORDS else None

    def fits(text, near=""):
        if want is not None:
            return bool(want.search(text) or want.search(near))
        return usual is None or bool(usual.search(text) or usual.search(near))
    if "xml" in ct or data[:200].lstrip().startswith((b"<?xml", b"<rss", b"<feed")):
        return [_from_feed(r) for r in news.parse(data, host) if fits(r["title"], r["say"])]

    def page(data, at, listing):
        out = []
        for x in links(data, at):
            if x["menu"] or not (fits(x["title"], x["text"]) if want is not None or not listing else fits(x["title"], x["text"]) or len(x["title"]) > 25):
                continue
            out.append({"title": x["title"], "source": host, "link": x["link"], "when": "", "text": x["text"], "place": "", "say": ""})
        return out
    bare = urlsplit(at).path in ("", "/") and not urlsplit(at).query
    out = []
    if bare and kind in DOORS:                               # the front page: go to the page about tenders, or about jobs
        door, tried = re.compile(DOORS[kind], re.I), 0
        for x in links(data, at):
            if tried < 2 and len(x["title"]) < 40 and (door.search(x["title"]) or door.search(urlsplit(x["link"]).path)) and (urlsplit(x["link"]).hostname or "").removeprefix("www.") == host:
                tried += 1
                try:
                    d2, c2, a2 = get(x["link"])
                    if "html" in c2:
                        out += page(d2, a2, True)
                except news.NoNews:
                    continue
    out = out or page(data, at, not bare)
    f = _feed_of(data, at)
    if f and len(out) < 4:
        try:
            out += [_from_feed(r) for r in news.parse(get(f)[0], host) if fits(r["title"], r["say"])]
        except news.NoNews:
            pass
    return out


def _from_feed(r):
    return {"title": r["title"], "source": r["source"], "link": r["link"], "when": r["when"].isoformat() if r["when"] else "", "text": r["title"] + ". " + r["say"], "place": "", "say": r["say"]}


# ------------------------------------------------------------------ open lists
def world_bank(words, place):
    """The World Bank publishes the tenders of the projects it pays for, in every country, as open data."""
    out = []
    for w in ([x.strip() for x in re.split(r"[,;]", words) if x.strip()] or [""])[:4]:
        q = " ".join(x for x in (w, place) if x)
        if not q:
            continue
        url = f"https://search.worldbank.org/api/v2/procnotices?format=json&rows=20&srt=submission_date&order=desc&qterm={quote(q)}"
        try:
            rows = json.loads(news.fetch(url, 4_000_000)[0]).get("procnotices") or []
        except (ValueError, AttributeError):
            continue
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or re.search(r"award", str(r.get("notice_type")), re.I) or not re.fullmatch(r"\w{4,20}", str(r.get("id") or "")):
                continue
            last = date(str(r.get("submission_deadline_date") or r.get("submission_date") or "")[:10]) if r.get("submission_deadline_date") else None
            when = date(str(r.get("noticedate") or ""))
            title = _s(r.get("bid_description") or r.get("project_name"), 220)
            if title:
                out.append({"title": title, "source": _s(r.get("contact_organization"), 60) or "World Bank", "link": f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{r['id']}", "when": when.isoformat() if when else "",
                            "due": last.isoformat() if last else "", "text": title, "place": _s(r.get("project_ctry_name"), 40), "say": _s(r.get("notice_type"), 80)})
    return out


def from_news(kind, words, place, b, country=""):
    """No website given: what the papers write about it."""
    ask = {"tenders": '(tender OR procurement OR "invitation to bid" OR "expression of interest")', "jobs": '(vacancy OR vacancies OR recruitment OR "job opening")'}.get(kind, "")
    ws = [f'"{w.strip()}"' if " " in w.strip() else w.strip() for w in re.split(r"[,;]", words) if w.strip()][:6]
    q = " ".join(x for x in (ask, f"({' OR '.join(ws)})" if len(ws) > 1 else "".join(ws), f'"{place}"' if place and " " in place else place) if x)
    if not q:
        return []
    gl, lang = (country or b.country or "US").upper(), b.language or "en"
    return [_from_feed(r) for r in news.feed(f"https://news.google.com/rss/search?q={quote_plus(q + ' when:30d')}&hl={lang}&gl={gl}&ceid={gl}:{lang}")]


# ------------------------------------------------------------------ one block, filled
def block(x, b, old=(), country=""):
    """→ {"kind", "title", "items": [{title, source, link, when, due, place, say, new}], "note"}"""
    kind, words, place, why, rows = x["kind"], x.get("words", ""), x.get("place", ""), [], []
    if x.get("sites"):
        for s in x["sites"]:
            try:
                rows += read(s, kind, words)
            except news.NoNews as e:
                why.append(f"{(urlsplit(s).hostname or s).removeprefix('www.')}: {e}")
            except Exception:  # noqa: BLE001 — one strange website never costs the paper
                news.log.exception("newspaper: %s", s)
                why.append(f"{(urlsplit(s).hostname or s).removeprefix('www.')}: its page cannot be read")
    elif words or place:
        for f in ([lambda: world_bank(words, place)] if kind == "tenders" else []) + [lambda: from_news(kind, words, place, b, country)]:
            try:
                rows += f()
            except news.NoNews as e:
                why.append(str(e))
    else:
        why.append("Give it words, a place or a website")
    today, seen, out = timezone.localdate(), set(), []
    near = _any(place) if x.get("sites") else None
    for r in rows:
        k = re.sub(r"\W+", "", r["title"].lower())[:70]
        last = date(r["due"]) if r.get("due") else due(r["text"])
        if k in seen or OVER.search(r["text"]) or last and last < today or not last and r["when"] and r["when"][:10] < (today - datetime.timedelta(days=120)).isoformat():
            continue
        seen.add(k)
        out.append({**r, "due": last.isoformat() if last else "", "near": bool(near and near.search(r["text"]))})
    if near and any(r["near"] for r in out):
        out = [r for r in out if r["near"]]
    out = out[:ITEMS * 2]
    looked = 0
    for r in out[:ITEMS]:                                    # the notice itself often says the last day; the list does not
        if r["due"] or kind not in DOORS or not x.get("sites") or looked >= 5:
            continue
        looked += 1
        try:
            data, ct, _at = get(r["link"])
            if "html" in ct:
                d = _doc(data)
                text = " ".join(_t(e) for e in (d.xpath("//article|//main") or [d])[:1])[:20_000]
                last = due(text)
                r["due"] = last.isoformat() if last else ""
        except news.NoNews:
            continue
    out = [r for r in out if not r["due"] or r["due"] >= today.isoformat()]
    out.sort(key=lambda r: (not r["due"], r["due"] or "", "".join(chr(255 - ord(c)) if ord(c) < 255 else c for c in r["when"])))      # the nearest last day first, then the newest
    items = [{"title": brain.short(r["title"], 170), "source": r["source"], "link": r["link"], "when": r["when"], "due": r["due"], "place": r["place"], "say": brain.short(r["say"], 110) if kind != "jobs" else "", "new": r["link"] not in old} for r in out[:ITEMS]]
    note = ("Nothing open was found." if not items and not why else "") + ("; ".join(why)[:200] + "." if why else "")
    return {"kind": kind, "title": x["title"], "items": items, "note": note}


def from_meetings(user, setup):
    """Is there something from their meetings? Then there is a paper, also without topics."""
    from apps.meetings import brief
    return setup["meetings"] and brief.anything(user)


def gather(p, setup, b):
    """The blocks of an edition. "new": it was in none of this reader's earlier papers."""
    from .models import Paper
    old = {i["link"] for q in Paper.objects.filter(user=p.user, status="ready").exclude(pk=p.pk)[:12] for g in q.notices for i in g.get("items", [])}
    first = not old
    out = []
    if setup["meetings"]:                                       # first what their own meetings brought, when there is something
        from apps.meetings import brief
        last = Paper.objects.filter(user=p.user, status="ready").exclude(pk=p.pk).order_by("-created").values_list("created", flat=True).first()
        try:
            if rows := brief.for_paper(p.user, last):
                out.append({"kind": "meetings", "title": "From your meetings", "items": [], "sealed": brief.seal(rows), "note": ""})
        except Exception:                                      # noqa: BLE001 — the news comes, whatever the meetings do
            log.exception("newspaper: meetings")
    for x in setup["side"]:
        if x["kind"] == "box":
            out.append({"kind": "box", "title": x["title"], "items": [], "note": ""})
            continue
        if x["kind"] == "insight":
            from apps.core.modules import is_enabled
            rows = None
            if is_enabled("insight"):
                from apps.insight import make
                rows = make.for_paper(p.user)
            out.append({"kind": "insight", "title": x["title"], "items": rows or [], "note": "" if rows else "Nothing came in this morning." if rows is not None else "Switch it on under Morning insight."})
            continue
        g = block(x, b, old, setup["country"])
        if first:
            for i in g["items"]:
                i["new"] = False
        out.append(g)
    return out
