"""Easy leads: he opens pages, finds things on the box, says what uses the processor, looks deeper, and opens his
workbench (apps/explore) with charts, maps and files. Loaded by apps.py; these skills are asked before the others in brain.py."""
import re
from urllib.parse import quote

from django.core.cache import cache
from django.utils import timezone

from . import brain
from .brain import ALL, SEE, SKILLS, join, n1, skill

BOSS = ("superadmin", "admin")
SHOW = r"\b(charts?|graphs?|plot|draw|diagram|history|trend|over time|compare|play|replay|heat ?map|nodes?|topology|map of|network map|busiest|visuali[sz]e|statistics)\b"
FIRST = ("first", "second", "third", "fourth", "fifth")


def bench(q):
    return "/explore/?q=" + quote(q)


def _links(a):
    return cache.get(f"buddy:links:{a.user.pk}") or []


@skill("back", r"^(please )?(go |take me )?back( please)?[ !.]*$|^(go to )?(the )?(previous|last) page[ !.]*$", deep=False)
def g_back(a):
    return {"text": "Back we go!", "mood": "happy", "go": "back"}


@skill("nth", r"^(please )?(open|show( me)?|take me to|go to|yes,?)?\s*(the )?(first|second|third|fourth|fifth|last|1st|2nd|3rd|[1-5]|it|that|that one|this one)( one| link| page| result)?( please)?[ !.]*$", deep=False)
def g_nth(a):
    ls = _links(a)
    m = re.search(r"\b(first|second|third|fourth|fifth|last|1st|2nd|3rd|[1-5]|it|that|this)\b", a.low)
    if not ls or not m:
        return None
    w = m[1]
    i = FIRST.index(w) if w in FIRST else len(ls) - 1 if w == "last" else int(w[0]) - 1 if w[0].isdigit() else 0
    if i >= len(ls):
        return {"text": f"I only showed you {n1(len(ls), 'link')}.", "mood": "think", "links": ls}
    return {"text": f"{ls[i][0]}: here we go!", "mood": "happy", "go": ls[i][1], "point": ls[i][2] if len(ls[i]) > 2 else "", "links": [ls[i]]}


WORK = (r"\b(who|what|which|why)\b.{0,50}\b(us(es|ing|ed)|eat\w*|tak(es|ing|en)|took|hogg?\w*|spik\w*|so busy|so slow|is slow|slow|caus\w*)\b.{0,40}\b(cpu|processor|memory|ram|resources?|box|system|slow|spik\w*)\b"
        r"|\bwhy (is|was) (the |my |it )?(box|system|cpu|processor|everything|it)?\s*(so )?(slow|busy|hot)\b|\b(top|busiest|heaviest) (process(es)?|programs?)\b|\b(process(es)?|programs?) (are |is )?(running|using)\b")


@skill("work", WORK, SEE, "monitoring", deep=False)
def g_work(a):
    from apps.explore import load, words
    mem = bool(re.search(r"\b(memory|ram)\b", a.low))
    _s, _u, _w, at = words.span(a.low)
    when = "now"
    if at:
        m, exact = load.at(at)
        if m is None:
            return {"text": "I have nothing written down for that moment. I keep every half minute for two days, and one line for each hour after that.", "mood": "think", "links": [["What I do have", bench(a.text)]]}
        r = {"cpu": m.cpu, "mem": getattr(m, "mem", 0), "rows": m.top}
        when = f"at {timezone.localtime(m.ts):%H:%M}" if exact else f"in the hour from {timezone.localtime(m.hour):%H:%M}"
    else:
        r = load.now()
    col = 2 if mem else 1
    rows = [x for x in sorted(r["rows"], key=lambda x: -x[col]) if x[col] > (30 if mem else .5)][:5]
    names = [(load.label(x[0])[0], x) for x in rows]
    verb = "is" if when == "now" else "was"
    does = {"is": ("takes", "holds"), "was": ("took", "held")}[verb][mem]
    head = f"The memory {verb} {r['mem']:.0f}% full {when}." if mem and r["mem"] else f"The processor {verb} at {r['cpu']:.0f}% {when}."
    if not rows:
        text = head + " Nothing big is running."
    elif not mem and r["cpu"] < 25:
        text = head + f" That is quiet. The most of it is {names[0][0]}, with {rows[0][1]:.0f}%."
    else:
        text = head + f" {names[0][0]} {does} the most: {load.gb(rows[0][2]) if mem else f'{rows[0][1]:.0f}%'}." + (f" Then {join([n for n, _ in names[1:3]])}." if len(names) > 1 else "")
    ls = [[n[:28], load.label(x[0])[1]] for n, x in names[:2] if load.label(x[0])[1]]
    return {"text": text, "mood": "worried" if r["cpu"] >= load.BUSY or r["mem"] >= load.FULL else "calm", "bars": [[n, x[col], load.gb(x[2]) if mem else f"{x[1]:.0f}%"] for n, x in names],
            "links": ls + [["Play the last 24 hours", bench("what used the memory" if mem else "what used the processor") if not at else bench(a.text)]], "chips": ["What is using the memory?" if not mem else "What is using the processor?", "Deep analysis of the box"]}


@skill("deep", r"\banaly[sz]\w*|\bdiagnos\w*|\bdeep(er)? (look|check|scan|dive|report)|\bx-?ray|\bhealth check|\bcheck ?up\b|\binspect\b|\binvestigate\b", SEE, "monitoring", deep=False)
def g_deep(a):
    from apps.explore import deep, words
    p = [x["of"] for x in words.read(a, a.text if re.search(r"analy|diagnos", a.low) else a.text + " analysis")["panels"] if x["view"] == "deep"]
    named = [t for t in (deep.title_of(*x.partition(":")[::2]) for x in p) if t]
    if not named:
        return None
    if named == ["The box"] and re.search(r"\b(of|analy[sz]e|on|for) (?!(the |my )?(box|system|ehs|server|everything|it)\b)\w+", a.low):
        thing = re.search(r"\b(?:of|analy[sz]e|on|for) (?:the |my )?(.{2,50})$", a.low)
        from apps.explore import find
        hits = [h for h in find.find(a, thing[1], with_pages=False) if h["look"]] if thing else []
        if not hits:
            return {"text": f"I know no router, device or line called “{thing[1] if thing else '?'}”. Shall I look at the box itself?", "mood": "think", "links": [["Yes, the box", bench("Deep analysis of the box")], ["Devices", "/devices/"]]}
        named = [hits[0]["name"]]
        return {"text": f"I look at {named[0]} from every side. Come with me!", "mood": "think", "go": bench(f"Deep analysis of {named[0]}")}
    return {"text": f"I look at {join([n[0].lower() + n[1:] if n.startswith('The ') else n for n in named])} from every side. Come with me!", "mood": "think", "go": bench(a.text)}


@skill("files", r"\b(files?|documents?|photos?|pictures?|videos?|spreadsheets?|pdfs?|presentations?)\b.*\b(called|named|like|about|with|from|big\w*|larg\w*|new\w*|old\w*|last|latest|recent|today|yesterday|system|on the box|on the disk)\b|\b(find|search|where|look for|biggest|largest|newest|latest|oldest|recent|list|show|which|my|all)\b.{0,24}\b(files?|documents?|photos?|pictures?|videos?|spreadsheets?|pdfs?|presentations?)\b"
       r"|\bwhat('s| is)? (fill\w*|tak\w*)\b.{0,16}\b(disk|space|storage)\b|\bwhere did .*\bspace go\b", ALL, deep=False)
def g_files(a):
    if brain.HOW.search(a.low) and not re.search(r"\bfind|where\b", a.low):
        return None
    from apps.explore import disk, words
    ps = words.read(a, a.text)["panels"]
    p = next((x for x in ps if x["view"] == "files" and x["in"] == "store"), None)
    see = a.role in SEE and "monitoring" in a.on
    if not ps:
        return None
    if ps[0]["view"] == "space" or p is None:              # the disk itself: that takes a look around, on the workbench
        return {"text": "Let me look through the disk. Come with me!", "mood": "think", "go": bench(a.text)} if see and a.role in BOSS else None
    rows = disk.stored(a.user, p.get("words", ""), p["order"], p.get("kind", ""), most=5)
    if rows is None:
        return None
    if not rows:
        return {"text": "I find no such file among the ones you may open." + (" I can look on the box's own disk too." if a.role in BOSS and see else ""), "mood": "think", "links": [["Look on the disk", bench("system files named " + p["words"])]] if a.role in BOSS and see and p.get("words") else []}
    r = rows[0]
    lead = {"big": "The largest", "old": "The oldest", "opened": "The last one opened"}.get(p["order"], "The newest" if not p.get("words") else "Here it is")
    return {"text": f"{lead}: {r['name']}, {r['show']}, changed {r['at']}" + (f" by {r['owner']}" if r["owner"] else "") + f". It is in {r['where']}." + (f" I have {n1(len(rows) - 1, 'more', 'more')}." if len(rows) > 1 else ""), "mood": "happy",
            "links": [[x["name"][:40], x["url"]] for x in rows[:4]] + ([["All of them", bench(a.text)]] if see else [])}


@skill("bench", SHOW, SEE, "monitoring", deep=False)
def g_bench(a):
    from apps.explore import words
    if re.search(r"\b(news|how (do|can|to)|play (music|a song))\b", a.low) or re.match(r"^(please )?(open|go to|take me to)\b", a.low):
        return None
    if not words.read(a, a.text)["panels"]:
        return None
    play = re.search(r"\b(re)?play\b", a.low)
    return {"text": "Lights off, I press Play!" if play else "I draw it for you. Come with me!", "mood": "happy", "act": "hop", "go": bench(a.text)}


LEAD = r"^(?:please |hey |ok |easy,? )*(?:can you |could you |i want to |i want you to |let's )?(open|go to|goto|take me to|bring me to|visit|show me|show|find|search for|search|look for|look up|where is|where are|tell me about|tell me more about|what do you know about|what is|details (?:of|about|on|for)|info(?:rmation)? (?:about|on|of)|who is)\s+(.+?)[ ?!.]*$"


@skill("lead", LEAD, ALL, deep=False)
def g_lead(a):
    from apps.explore import find
    m = re.match(LEAD, a.low)
    verb, what = m[1], m[2]
    if re.search(r"\b(news|headlines|newspaper|time|date|weather|your name|joke)\b", what) or (verb in ("what is", "who is") and re.match(r"(the |my )?(status|state|time|online|best|wrong|new|up|going)\b", what)):
        return None
    and_open = re.search(r"\s+and (?:then )?(?:open|show|go to|take me to)\b.*$", what)        # "find X and open it"
    if and_open:
        what = what[:and_open.start()]
    go = verb in ("open", "go to", "goto", "take me to", "bring me to", "visit") or bool(and_open)
    hits = find.find(a, what)
    if not hits:
        page = brain.find_page(a, what)
        hits = [{"kind": "Page", "name": page[0], "say": "", "url": page[1], "look": "", "fit": .9}] if page else []
    if not hits or (verb in ("what is", "who is", "tell me about", "show me", "show") and hits[0]["fit"] < .7):
        return None if not go and verb not in ("find", "search for", "search", "look for", "look up", "where is", "where are") else \
            None if a.role not in brain.SELL else {"text": f"I find nothing called “{what[:60]}” that you may see. Try another word, or a part of the name.", "mood": "think", "chips": ["What can you do?"]}
    one = find.clear(hits)
    ls = [[(h["name"] if h["kind"] == "Page" else f"{h['kind']}: {h['name']}")[:44], h["url"], "" if h["kind"] == "Page" else h["name"]] for h in hits if h["url"]][:5]
    if go and one and one["url"]:
        return {"text": f"{one['name']}: here we go!", "mood": "happy", "go": one["url"], "point": "" if one["kind"] == "Page" else one["name"], "links": [ls[0]]}
    top = one or hits[0]
    if go:
        return {"text": f"I know {len(ls)} with that name. Which one do you mean?", "mood": "listen", "links": ls, "chips": ["Open the first one", "Open the second one"]}
    if top["kind"] == "Page" and not top["say"]:
        return {"text": f"You find it under {top['name']}.", "mood": "happy", "links": ls}
    text = f"{top['name']} is a page under {top['say']}." if top["kind"] == "Page" else f"{top['name']}: {top['say']}."
    if len(hits) > 1:
        text += f" I also found {n1(len(ls) - 1, 'more', 'more')}." if len(ls) > 1 else ""
    if top["look"] and a.role in SEE and "monitoring" in a.on:
        ls = [*ls[:3], ["Look deeper", bench(f"Deep analysis of {top['name']}")], ["Its history", bench(f"history of {top['name']}")]]
    return {"text": text, "mood": "happy", "links": ls, "chips": ["Open the first one"] if ls else []}


LISTS = r"\b(vacanc(y|ies)|job openings?|jobs?|tenders?|procurement|calls? for (tenders?|bids?|proposals?|procurement))\b"


@skill("lists", LISTS + r".{0,80}\b(news|newspaper|paper)\b|\b(news|newspaper|paper)\b.{0,60}" + LISTS + r"|^(please )?(find|get|bring|search|look for)( me)? (the |some |any )?(open )?" + LISTS + r"|\b(remove|take|drop|hide|without|put|bring)\b.{0,30}\b(my|the|own) box\b.{0,30}\b(news|newspaper|paper)\b", ALL, deep=False)
def g_lists(a):
    """Vacancies and calls for procurement beside the news; or the box's own news out of the paper."""
    from . import notices
    from .models import BuddyPerson, BuddySettings
    if not BuddySettings.get().news:
        return None
    p, _ = BuddyPerson.objects.get_or_create(user=a.user)
    s, away = notices.clean(p.paper), bool(re.search(r"\b(remove|take|drop|hide|without|stop|no more)\b", a.low))
    kind = "box" if re.search(r"\bbox\b", a.low) and not re.search(LISTS, a.low) else "jobs" if re.search(r"\b(vacanc|jobs?\b)", a.low) else "tenders"
    name = {"box": "news of the box", "jobs": "vacancies", "tenders": "calls for procurement"}[kind]
    if away:
        s["side"] = [x for x in s["side"] if x["kind"] != kind]
    else:
        rest = re.sub(r"\b(in|into|to|on|from|of|beside)\s+(my|the)\s+(news|newspaper|paper)\b.*$", "", a.low).strip(" .!?")
        m = re.search(LISTS + r"(?:\s+(?:for|about|on|as|with)\s+(?P<w>.+?))?(?:\s+(?:in|at|near|from)\s+(?P<p>.+?))?$", rest)
        words, place = (re.sub(r"^(an?|the)\s+", "", (m[g] or "").strip()) if m else "" for g in ("w", "p"))
        had = next((x for x in s["side"] if x["kind"] == kind), None)
        if kind == "box":
            s["side"] = s["side"] if had else [*s["side"], {"kind": "box"}]
        else:
            place = place.title() or (had or {}).get("place") or ("" if words else notices.NAMES.get(s["country"], ""))
            if not words and not place and not had:
                return {"text": f"Gladly! What kind, or where? Say for example: “find {'vacancies for nurse' if kind == 'jobs' else 'tenders for solar'} in Banjul”.", "mood": "listen", "links": [["Set up your lists", "/buddy/paper/"]]}
            new = {**(had or {"kind": kind}), "words": words.replace(" and ", ", ") or (had or {}).get("words", ""), "place": place}
            s["side"] = [new if x is had else x for x in s["side"]] if had else [new, *s["side"]][:notices.BLOCKS]
    base = s["mail"]["base"]
    p.paper = notices.clean(s)
    p.paper["mail"]["base"] = base
    p.save(update_fields=["paper", "updated"])
    if kind == "box" or away:
        return {"text": f"Done. The {name} {'left' if away else 'came back into'} your newspaper.", "mood": "happy", "act": "nod", "links": [["Your newspaper", "/buddy/paper/"]]}
    return {"text": f"I'll look for {name}{f' for {words}' if words else ''}{f' in {place}' if place else ''} and print them beside the news!", "mood": "happy", "act": "hop", "paper": p.topics}


# asked before the others, in this order
MINE = ("lists", "back", "nth", "work", "deep", "files", "bench", "lead")
_mine = {s["name"]: s for s in SKILLS if s["fn"].__module__ == __name__}
SKILLS[:] = [{**_mine[n], "first": True} for n in MINE] + [s for s in SKILLS if s["fn"].__module__ != __name__]
