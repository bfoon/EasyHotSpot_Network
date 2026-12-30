"""From a question to views: "processor and memory last week", "map of my devices", "what used the processor at 14:55",
"deep analysis of TapTap K". No AI: words, names and times. What it cannot read, ai.py may ask a model, which picks from
the same views; clean() lets nothing else through."""
import datetime
import re

from django.utils import timezone

from . import find as F

VIEWS = ("lines", "race", "who", "data", "busy", "heat", "nodes", "map", "files", "space", "kinds", "deep")
METRICS = {                                     # id: (name, unit, words)
    "cpu": ("Processor", "%", r"cpu|processor|proc"), "mem": ("Memory", "%", r"memory|ram|mem"), "disk": ("Disk", "%", r"disk (use|usage|space|history|over time)|disk|storage use"),
    "temp": ("Temperature", "°C", r"temp|temperature|heat|hot"), "load": ("Load", "", r"load average|system load"), "people": ("People online", "", r"people|users?|customers?|sessions?|online|clients?"),
    "in": ("Coming in", "bps", r"download|incoming|traffic|bandwidth|speed|throughput|usage"), "out": ("Going out", "bps", r"upload|outgoing|traffic|bandwidth|throughput"), "ping": ("Answer time", "ms", r"ping|latency|answer time|response|lag|rtt"),
    "loss": ("Packets lost", "%", r"loss|lost packets|packet loss"), "sales": ("Sales", "money", r"sales?|money|income|revenue|earn\w*|takings"), "vouchers": ("Vouchers sold", "", r"vouchers?|codes sold|tickets"), "alerts": ("Alerts", "", r"alerts?|warnings?"),
}
KINDS = {"photo": "image", "picture": "image", "image": "image", "video": "video", "movie": "video", "audio": "audio", "music": "audio", "song": "audio", "document": "doc", "word": "doc", "spreadsheet": "sheet", "excel": "sheet", "sheet": "sheet", "presentation": "slides", "powerpoint": "slides", "pdf": "pdf", "archive": "archive", "zip": "archive"}
UNIT = {"minute": 1, "min": 1, "hour": 60, "hr": 60, "h": 60, "day": 1440, "week": 10080, "month": 43200, "year": 525600}
CLOCK = r"(?:at|around|about|near|@)\s*(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm)?\b"


def span(low, now=None):
    """(since, until, words for it, exact moment or None)"""
    now = now or timezone.localtime()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    m = re.search(CLOCK, low)
    if m and int(m[1]) < 24 and int(m[2] or 0) < 60:
        h = int(m[1]) % 12 + (12 if m[3] == "pm" else 0) if m[3] else int(m[1])
        t = day.replace(hour=h % 24, minute=int(m[2] or 0))
        d = re.search(r"\b(\d{1,2}) days? ago\b", low)
        if "yesterday" in low or "last night" in low:
            t -= datetime.timedelta(days=1)
        elif d:
            t -= datetime.timedelta(days=int(d[1]))
        elif t > now:
            t -= datetime.timedelta(days=1)
        half = datetime.timedelta(minutes=45)
        return t - half, min(now, t + half), f"around {t:%H:%M}" + ("" if t.date() == now.date() else f" on {t:%d %b}"), t
    if "yesterday" in low:
        return day - datetime.timedelta(days=1), day, "yesterday", None
    if "last night" in low:
        return day - datetime.timedelta(hours=4), min(now, day + datetime.timedelta(hours=7)), "last night", None
    if re.search(r"\btoday\b", low):
        return day if now - day > datetime.timedelta(minutes=40) else now - datetime.timedelta(hours=1), now, "today", None
    m = re.search(r"\b(?:last|past|previous|for|in|of)\s+(?:the\s+)?(?:last\s+|past\s+)?(\d{1,3}|an?|two|three|six|twelve)?\s*(minute|min|hour|hr|h|day|week|month|year)s?\b", low) or re.search(r"\b(\d{1,3})\s*(minute|min|hour|hr|h|day|week|month|year)s?\b", low)
    if not m:
        m = re.search(r"\b(this|the)()?\s*(week|month|year)\b", low)
        if m:
            m = (m[0], None, m[3])
    if m:
        n = {"two": 2, "three": 3, "six": 6, "twelve": 12}.get(m[1]) or (int(m[1]) if m[1] and m[1].isdigit() else 1)
        mins = max(15, min(400 * 1440, n * UNIT[m[2]]))
        u = {"min": "minute", "hr": "hour", "h": "hour"}.get(m[2], m[2])
        return now - datetime.timedelta(minutes=mins), now, f"the last {str(n) + ' ' if n > 1 else ''}{u}{'s' if n > 1 else ''}", None
    return now - datetime.timedelta(days=1), now, "the last 24 hours", None


def things(a, low):
    """Routers, devices and internet lines whose names stand in the question: ["router:<id>", …]"""
    out = []

    def has(name):
        n = (name or "").strip().lower()
        return len(n) > 1 and re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", low)
    from apps.mikrotik.models import MikroTik
    if "mikrotik" in a.on:
        ms = list(MikroTik.objects.all())
        hit = [m for m in ms if has(m.name) or has(m.identity) or str(m.host) in low]
        if not hit and re.search(r"\b(mikrotiks?|routers|all (my )?routers|taptap)\b", low):
            hit = ms if re.search(r"\b(mikrotiks|routers)\b", low) or len(ms) == 1 else [m for m in ms if "taptap" in m.name.lower()] or ms[:4]
        elif not hit and len(ms) == 1 and re.search(r"\b(the |my )router\b", low):
            hit = ms
        out += [f"router:{m.pk}" for m in hit[:6]]
    if "devices" in a.on:
        from apps.devices.models import Device, TPLinkRouter
        out += [f"device:{d.pk}" for d in Device.objects.exclude(kind__in=("client", "gateway")) if has(d.name) or (d.ip and d.ip in low)][:6]
        out += [f"tplink:{d.pk}" for d in TPLinkRouter.objects.all() if has(d.name) or (d.ip and d.ip in low)][:4]
        same = {str(m.host) for m in (MikroTik.objects.all() if "mikrotik" in a.on else ()) if f"router:{m.pk}" in out}
        twin = {f"device:{d.pk}" for d in Device.objects.filter(ip__in=same)} if same else set()     # one box in two lists: the router knows more
        out = [x for x in out if x not in twin]
    if "network" in a.on:
        from apps.network.models import WanLink
        out += [f"line:{w.pk}" for w in WanLink.objects.all() if has(w.name)][:6]
    return out


DRAW = r"\b(charts?|graphs?|plot|draw|diagram|history|trend|over time|compare|play|replay|visuali[sz]e|show|display|see|heat ?map|statistics|stats)\b"
WHO = r"\b(who|what|which|why)\b.{0,46}\b(us(es|ing|ed)|eat\w*|tak\w*|took|hogg?\w*|spik\w*|busy|slow|mak\w*|caus\w*|do(es|ing))\b.{0,40}\b(cpu|processor|memory|ram|resources?|box|system|slow|spik\w*|busy)?|\b(process(es)?|programs?|culprit|resource hog|top)\b"


def read(a, text):
    """→ {"title", "since", "until", "at", "when", "panels", "say"}; no panels when it does not understand."""
    low = re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip(" .!?")
    since, until, when, at = span(low)
    out = {"dated": when != "the last 24 hours", "since": since, "until": until, "at": at, "when": when, "panels": [], "title": text.strip()[:80], "say": ""}
    P, refs = out["panels"], things(a, low)
    if re.search(r"\b(deep|full|complete|thorough)(ly)? (analy\w+|look|check|scan|diagnos\w+|dive|report)|\banaly[sz]\w*|\bdiagnos\w*|\bx-?ray|\bhealth check|\bcheck ?up|\binspect\b|\binvestigate\b", low):
        if "taptap" in low and not any(r.startswith("router:") for r in refs if len(refs) < 2):
            refs = ["taptap:", *refs]
        for r in (refs or ["box:"])[:3]:
            P.append({"view": "deep", "of": r})
        return out
    # files and space
    if re.search(r"\b(what('s| is)? (fill\w*|tak\w* (up )?(the )?(disk|space|storage))|disk space|space (is )?used|where did (my|the) (disk|space)|storage (map|use)|what uses (the )?(disk|storage|space))\b", low):
        P.append({"view": "space"})
        if "files" in a.on:
            P += [{"view": "kinds"}, {"view": "files", "order": "big", "in": "store"}]
        return out
    m = re.search(r"\b(files?|documents?|photos?|pictures?|images?|videos?|movies?|spreadsheets?|excel|pdfs?|presentations?|folders?|logs?|archives?)\b", low)
    if m and not re.search(r"\b(chart|graph|plot) of\b", low):
        order = "big" if re.search(r"\b(big\w*|larg\w*|heav\w*|huge)\b", low) else "old" if re.search(r"\b(old\w*)\b", low) else "opened" if "opened" in low else "new"
        sysm = re.search(r"\b(system|on the box|on the disk|linux|config\w*|logs?|/\w+)\b", low) and a.role in F.BOSS
        kind = KINDS.get(m[1].rstrip("s"), "") if m[1].rstrip("s") in KINDS else ""
        n = re.search(r"\b(?:named|called|name|with|containing|about|like|for)\s+[\"“]?([\w ./-]{2,60})", low)
        words = n[1].strip() if n else ""
        words = re.sub(r"\b(in|on|from) (the )?(system|box|storage|disk|file server)\b.*|\b(last|this|past) \w+( \w+)?$|\b(yesterday|today)\b", "", words).strip()
        if not n:                                          # "find file budget", "my budget files": what is left names it
            words = re.sub(r"\b(please|can|you|could|find|search|for|look|show|me|list|open|get|the|a|an|my|our|all|any|of|in|on|from|is|are|where|which|what|big\w*|larg\w*|new\w*|old\w*|recent\w*|latest|last|this|past|opened|\d+|minutes?|hours?|days?|weeks?|months?|years?|yesterday|today|system|box|disk|storage|file server|and|i|have|do|tell|about|files?|documents?|photos?|pictures?|images?|videos?|movies?|spreadsheets?|excel|pdfs?|presentations?|folders?|logs?|archives?|config\w*|linux)\b", " ", low)
            words = re.sub(r"\s+", " ", re.sub(r"[^\w ./-]", " ", words)).strip(" .")[:60]
        if "log" in m[1] and not words:
            words = "log"
        if sysm or ("files" not in a.on and not kind):
            P.append({"view": "files", "in": "system", "order": order, "words": words})
        if ("files" in a.on or kind) and not (sysm and re.search(r"\b(system|linux|config\w*|/\w+)\b", low)):
            P.append({"view": "files", "in": "store", "order": order, "words": words, "kind": kind})
        return out
    # the network, as points or on a map
    if re.search(r"\b(node|nodes|topology|network (map|diagram|graph|plan|view)|(map|diagram|graph|draw\w*) (of )?(the |my )?network|how .* connected|what is connected)\b", low):
        P.append({"view": "nodes"})
        if "geo" not in low and "site" not in low:
            return out
    if re.search(r"\b(map|where are)\b", low):
        P.append({"view": "map"})
        return out
    if P:
        return out
    if re.search(r"\bheat ?map|\b(busy|busiest|quiet\w*|rush|peak) (hours?|times?|days?)|\bwhen (is|are|do) .*(busy|busiest|most|quiet)", low):
        for k in [k for k in ("people", "cpu", "in", "mem", "ping") if re.search(rf"\b({METRICS[k][2]})\b", low)][:2] or ["people"]:
            P.append({"view": "heat", "of": k})
        return out
    # who uses the internet the most
    if "hotspot" in a.on and re.search(r"\b(who|which|what|top|most|biggest|heaviest)\b.{0,40}\b(data|internet|bandwidth|download\w*|traffic|users?|customers?)\b", low) and re.search(r"\b(us(es|ing|ed)|eat\w*|tak\w*|took|top|most|biggest|heaviest|download\w*)\b", low) and not refs:
        P += [{"view": "data"}, {"view": "lines", "of": ["in"]}, {"view": "lines", "of": ["people"]}]
        return out
    # who uses it
    if re.search(WHO, low) and not re.search(r"\b(people|customers?|users?|sales|voucher)\b", low) and not refs:
        what = "mem" if re.search(r"\b(memory|ram)\b", low) else "cpu"
        if at:
            P.append({"view": "who", "what": what})
        P.append({"view": "race", "what": what})
        P.append({"view": "lines", "of": ["cpu", "mem"]})
        if not at and what == "cpu":
            P.append({"view": "busy"})
        return out
    # charts of numbers
    got = [k for k, v in METRICS.items() if re.search(rf"\b({v[2]})\b", low)]
    if "in" in got and "out" in got and not re.search(r"traffic|bandwidth|throughput|upload", low):
        got.remove("out")
    routers = [r for r in refs if r.startswith("router:")]
    pings = [r for r in refs if r.startswith("device:")]
    wans = [r for r in refs if r.startswith("line:")]
    if routers:
        for k in [k for k in got if k in ("cpu", "mem", "people")] or ["cpu", "mem", "people"]:
            P.append({"view": "lines", "of": [f"{r}:{k}" for r in routers]})
    if pings:
        P.append({"view": "lines", "of": pings})
    if wans:
        for k in [k for k in got if k in ("in", "out", "ping", "loss")] or ["in", "out", "ping"]:
            P.append({"view": "lines", "of": [f"{r}:{k}" for r in wans]})
    if P:
        return out
    if got:
        pct = [k for k in got if METRICS[k][1] == "%" and k != "loss"]
        if pct:
            P.append({"view": "lines", "of": pct})
        P += [{"view": "lines", "of": [k]} for k in got if k not in pct]
        return out
    if re.search(r"\b(internet|wan)\b", low):
        P += [{"view": "lines", "of": [k]} for k in ("in", "out", "ping")]
    elif at or re.search(r"\bwhat (happened|was going on|went wrong)\b", low) or re.search(r"\b(everything|all|the box|my box|overview|whole system|ehs|system|day|night|history|replay|play)\b", low) and re.search(DRAW + r"|overview|everything", low):
        if at:
            P.append({"view": "who", "what": "cpu"})
        P += [{"view": "nodes"}, {"view": "race", "what": "cpu"}, {"view": "lines", "of": ["cpu", "mem"]}, {"view": "lines", "of": ["people"]}, {"view": "lines", "of": ["in"]}]
    return out


ID = r"[0-9a-fA-F-]{32,36}"


def clean(panels):
    """Only views that exist, with only what they understand."""
    out = []
    for p in panels if isinstance(panels, list) else []:
        if not isinstance(p, dict) or p.get("view") not in VIEWS or len(out) >= 12:
            continue
        v, q = p["view"], {"view": p["view"]}
        if v == "lines":
            of = [str(x) for x in p.get("of") or [] if isinstance(x, str) and (x in METRICS or re.fullmatch(rf"(router:{ID}:(cpu|mem|people)|device:{ID}|line:{ID}:(in|out|ping|loss))", x))][:6]
            if not of:
                continue
            q["of"] = of
        elif v in ("race", "who"):
            q["what"] = "mem" if p.get("what") == "mem" else "cpu"
        elif v == "heat":
            q["of"] = p.get("of") if p.get("of") in METRICS else "people"
        elif v == "files":
            q.update({"in": "system" if p.get("in") == "system" else "store", "order": p.get("order") if p.get("order") in ("new", "big", "old", "opened") else "new", "words": str(p.get("words") or "")[:60], "kind": p.get("kind") if p.get("kind") in set(KINDS.values()) else ""})
        elif v == "deep":
            q["of"] = str(p.get("of") or "")
            if not re.fullmatch(rf"box:|taptap:|(router|device|tplink|line):{ID}", q["of"]):
                continue
        if q not in out:
            out.append(q)
    return out
