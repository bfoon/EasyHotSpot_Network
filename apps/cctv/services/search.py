"""Search the events in plain words: "person in a red shirt at the gate last night", "white car yesterday after 6pm",
"someone loitering by the back door this week", "loud noise", "man with a backpack" (with AI descriptions on).

The words become filters — what (person / vehicle / animal, line, loitering…), colours of the top and the bottom
or of a vehicle, which cameras and areas, when — and the rest is looked for in the events' descriptions.  Results are
ranked: exact colour matches first, then partial ones, then the newest."""
import datetime
import re

from django.db.models import Q
from django.utils import timezone

OBJECTS = {
    "person": ["person", "people", "man", "men", "woman", "women", "boy", "girl", "child", "children", "kid", "kids",
               "someone", "somebody", "guy", "lady", "intruder", "thief", "visitor", "worker", "pedestrian", "human"],
    "vehicle": ["car", "cars", "vehicle", "vehicles", "truck", "van", "bus", "motorcycle", "motorbike", "moto",
                "bike", "bicycle", "pickup", "lorry", "taxi", "suv", "jeep", "tricycle", "scooter"],
    "animal": ["dog", "dogs", "cat", "cats", "animal", "animals", "goat", "goats", "cow", "cows", "sheep", "horse",
               "donkey", "bird", "birds", "chicken", "monkey"],
}
KINDS = {
    "line": ["crossed", "crossing", "cross", "line", "tripwire", "jumped"],
    "loiter": ["loiter", "loitering", "lingering", "hanging", "waiting", "stayed"],
    "tamper": ["tamper", "tampered", "covered", "blocked", "sprayed", "blinded", "moved camera"],
    "sound": ["sound", "noise", "noisy", "loud", "bang", "scream", "screaming", "shout", "shouting", "glass", "gunshot"],
    "offline": ["offline", "disconnected", "lost", "down"],
    "motion": ["motion", "movement", "moving"],
    "zone": ["entered", "entering", "inside"],
    "bookmark": ["bookmark", "bookmarks", "marked"],
}
COLORS = {"red": "red", "maroon": "red", "crimson": "red", "burgundy": "red", "orange": "orange", "yellow": "yellow",
          "gold": "yellow", "green": "green", "olive": "green", "lime": "green", "blue": "blue", "navy": "blue",
          "denim": "blue", "teal": "blue", "turquoise": "blue", "cyan": "blue", "purple": "purple", "violet": "purple",
          "pink": "pink", "magenta": "pink", "brown": "brown", "khaki": "brown", "tan": "brown", "beige": "brown",
          "black": "black", "dark": "black", "white": "white", "cream": "white", "gray": "gray", "grey": "gray",
          "silver": "gray"}
UPPER = ["shirt", "t-shirt", "tshirt", "tee", "top", "jacket", "hoodie", "hooded", "sweater", "jumper", "coat",
         "dress", "blouse", "vest", "jersey", "kaftan", "boubou", "uniform", "cardigan", "polo", "sweatshirt", "hijab",
         "abaya", "gown", "singlet"]
LOWER = ["trousers", "pants", "jeans", "shorts", "skirt", "leggings", "bottom", "bottoms", "slacks", "chinos",
         "joggers"]
STOP = set("a an the in on at of with wearing wears wore dressed and or to from by near for was were is are who that "
           "which show me find all any some any my our there this last today yesterday tonight night morning "
           "afternoon evening after before between since until till around about camera cameras video videos "
           "clip clips event events please look looking see seen".split())
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _clock(txt):
    """'6pm', '18:30', '6:30 pm', 'noon', 'midnight' → (hour, minute)."""
    t = txt.strip().lower()
    if t == "noon":
        return 12, 0
    if t == "midnight":
        return 0, 0
    m = re.match(r"^(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm)?$", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def parse(q, now=None):
    """Plain words → filters.  Returns {"objects", "kinds", "upper", "lower", "color", "any_color", "cameras",
    "zones", "start", "end", "words", "alarm", "chips"}."""
    from ..models import Camera, Zone
    now = timezone.localtime(now or timezone.now())
    text = " " + (q or "").lower().replace("’", "'") + " "
    f = {"objects": set(), "kinds": set(), "upper": set(), "lower": set(), "color": set(), "any_color": set(),
         "cameras": [], "zones": [], "start": None, "end": None, "words": [], "alarm": False, "chips": []}
    used = set()

    def mark(*ws):
        used.update(ws)

    # ---- cameras and areas by name (longest names first)
    for cam in sorted(Camera.objects.all(), key=lambda c: -len(c.name)):
        for name in {cam.name.lower(), cam.location.lower()} - {""}:
            if re.search(rf"\b{re.escape(name)}\b", text):
                if cam.pk not in f["cameras"]:
                    f["cameras"].append(cam.pk)
                    f["chips"].append(("camera", cam.name))
                text = re.sub(rf"\b{re.escape(name)}\b", " ", text)
    for z in Zone.objects.select_related("camera"):
        if len(z.name) > 2 and re.search(rf"\b{re.escape(z.name.lower())}\b", text):
            f["zones"].append(z.pk)
            f["chips"].append(("area", z.name))
            text = re.sub(rf"\b{re.escape(z.name.lower())}\b", " ", text)
    # ---- time
    day = lambda d: now.replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=d)  # noqa: E731
    if re.search(r"\blast night\b", text):
        f["start"], f["end"] = day(1).replace(hour=18), day(0).replace(hour=6)
        f["chips"].append(("when", "last night"))
        text = text.replace("last night", " ")
    m = re.search(r"\b(?:last|past)\s+(\d+)\s*(minute|min|hour|hr|day|week)s?\b", text)
    if m:
        n, u = int(m.group(1)), m.group(2)
        delta = {"minute": datetime.timedelta(minutes=n), "min": datetime.timedelta(minutes=n),
                 "hour": datetime.timedelta(hours=n), "hr": datetime.timedelta(hours=n),
                 "day": datetime.timedelta(days=n), "week": datetime.timedelta(weeks=n)}[u]
        f["start"], f["end"] = now - delta, now
        f["chips"].append(("when", m.group(0).strip()))
    elif re.search(r"\blast hour\b", text):
        f["start"], f["end"] = now - datetime.timedelta(hours=1), now
        f["chips"].append(("when", "last hour"))
    base = None
    if re.search(r"\byesterday\b", text):
        base = day(1)
        f["chips"].append(("when", "yesterday"))
    elif re.search(r"\b(today|tonight|this morning|this afternoon|this evening)\b", text):
        base = day(0)
        f["chips"].append(("when", "today"))
    else:
        for i, wd in enumerate(WEEKDAYS):
            if re.search(rf"\b(on )?{wd}\b", text):
                back = (now.weekday() - i) % 7 or 7
                base = day(back)
                f["chips"].append(("when", wd.title()))
                break
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        try:
            base = now.replace(year=int(m.group(1)), month=int(m.group(2)), day=int(m.group(3)), hour=0, minute=0,
                               second=0, microsecond=0)
            f["chips"].append(("when", m.group(0)))
        except ValueError:
            pass
    else:
        m = re.search(r"\b(\d{1,2})\s*(" + "|".join(MONTHS) + r")[a-z]*\b|\b(" + "|".join(MONTHS) + r")[a-z]*\s+(\d{1,2})\b", text)
        if m:
            d = int(m.group(1) or m.group(4))
            mon = MONTHS.index((m.group(2) or m.group(3))[:3]) + 1
            try:
                cand = now.replace(month=mon, day=d, hour=0, minute=0, second=0, microsecond=0)
                if cand > now:
                    cand = cand.replace(year=cand.year - 1)
                base = cand
                f["chips"].append(("when", m.group(0).strip()))
            except ValueError:
                pass
    if re.search(r"\bthis week\b", text):
        f["start"], f["end"] = day(now.weekday()), now
        f["chips"].append(("when", "this week"))
    elif re.search(r"\blast week\b", text):
        f["start"], f["end"] = day(now.weekday() + 7), day(now.weekday())
        f["chips"].append(("when", "last week"))
    if base is not None:
        f["start"], f["end"] = base, base + datetime.timedelta(days=1)
        for part, (a, b) in (("morning", (5, 12)), ("afternoon", (12, 17)), ("evening", (17, 24)), ("tonight", (17, 24))):
            if re.search(rf"\b{part}\b", text):
                f["start"], f["end"] = base.replace(hour=a), base + datetime.timedelta(hours=b)
    clock = r"(noon|midnight|\d{1,2}(?:[:.h]\d{2})?\s*(?:am|pm)?)"
    m = re.search(rf"\bbetween\s+{clock}\s+(?:and|to|-)\s+{clock}", text)
    ref = f["start"] or day(0)
    if m and _clock(m.group(1)) and _clock(m.group(2)):
        (h1, m1), (h2, m2) = _clock(m.group(1)), _clock(m.group(2))
        f["start"] = ref.replace(hour=h1, minute=m1)
        f["end"] = ref.replace(hour=h2, minute=m2) + (datetime.timedelta(days=1) if (h2, m2) <= (h1, m1) else datetime.timedelta())
        f["chips"].append(("time", m.group(0).strip()))
    else:
        for word, side in (("after", "start"), ("since", "start"), ("before", "end"), ("until", "end"), ("at", "at"),
                           ("around", "at")):
            m = re.search(rf"\b{word}\s+{clock}(?=\W)", text)
            if m and _clock(m.group(1)) and (word not in ("at", "around") or re.search(r"\d", m.group(1))):
                h, mi = _clock(m.group(1))
                t = ref.replace(hour=h, minute=mi)
                if side == "start":
                    f["start"] = t
                    f["end"] = f["end"] if f["end"] and f["end"] > t else ref + datetime.timedelta(days=1)
                elif side == "end":
                    f["end"] = t
                    f["start"] = f["start"] if f["start"] and f["start"] < t else ref
                else:
                    f["start"], f["end"] = t - datetime.timedelta(minutes=30), t + datetime.timedelta(minutes=30)
                f["chips"].append(("time", m.group(0).strip()))
    # ---- what
    words = re.findall(r"[a-z0-9:-]+", text)
    for i, w in enumerate(words):
        for cls, names in OBJECTS.items():
            if w in names:
                f["objects"].add(cls)
                mark(w)
        for kind, names in KINDS.items():
            if w in names:
                f["kinds"].add(kind)
                mark(w)
        if w in ("alarm", "alarms", "intrusion", "intrusions"):
            f["alarm"] = True
            mark(w)
        if w in COLORS:
            col = COLORS[w]
            mark(w)
            nxt = words[i + 1:i + 3]
            prev = words[max(0, i - 2):i]
            if any(n in UPPER for n in nxt):
                f["upper"].add(col)
                mark(*[n for n in nxt if n in UPPER])
            elif any(n in LOWER for n in nxt):
                f["lower"].add(col)
                mark(*[n for n in nxt if n in LOWER])
            elif any(n in OBJECTS["vehicle"] for n in nxt + prev):
                f["color"].add(col)
            else:
                f["any_color"].add(col)
        if w in UPPER + LOWER:
            mark(w)
    if (f["upper"] or f["lower"]) and not f["objects"]:
        f["objects"].add("person")
    for c in sorted(f["upper"]):
        f["chips"].append(("top", c))
    for c in sorted(f["lower"]):
        f["chips"].append(("bottom", c))
    for c in sorted(f["color"] | f["any_color"]):
        f["chips"].append(("colour", c))
    for o in sorted(f["objects"]):
        f["chips"].append(("what", o))
    for k in sorted(f["kinds"]):
        f["chips"].append(("event", k))
    if f["alarm"]:
        f["chips"].append(("only", "alarms"))
    timewords = {"am", "pm", "noon", "midnight", "week", "weeks", "day", "days", "hour", "hours", "minute", "minutes"}
    f["words"] = [w for w in words if w not in used and w not in STOP and w not in timewords and len(w) > 2
                  and not re.match(r"^\d", w) and w not in WEEKDAYS and w[:3] not in MONTHS]
    for w in f["words"]:
        f["chips"].append(("words", w))
    return f


def run(f, cameras=None, limit=200, offset=0, extra=None):
    """Events matching the filters, best first, with their score."""
    from ..models import Event
    qs = Event.objects.select_related("camera", "zone")
    if cameras is not None:
        qs = qs.filter(camera_id__in=cameras)
    if f.get("cameras"):
        qs = qs.filter(camera_id__in=f["cameras"])
    if f.get("zones"):
        qs = qs.filter(zone_id__in=f["zones"])
    if f.get("start"):
        qs = qs.filter(start__gte=f["start"])
    if f.get("end"):
        qs = qs.filter(start__lt=f["end"])
    kinds = set(f.get("kinds") or set())
    objs = set(f.get("objects") or set())
    if kinds:
        q = Q(kind__in=kinds)
        if objs and kinds & {"line", "loiter", "zone"}:
            q &= Q(attrs__cls__in=list(objs)) | Q(kind__in=kinds - {"line", "loiter", "zone"})
        qs = qs.filter(q)
    elif objs:
        qs = qs.filter(Q(kind__in=objs) | Q(kind__in=("line", "loiter", "zone"), attrs__cls__in=list(objs)))
    if f.get("alarm"):
        qs = qs.filter(alarm=True)
    for col in f.get("upper") or ():
        qs = qs.filter(Q(search_text__contains=f"upper:{col}") | Q(caption__icontains=col))
    for col in f.get("lower") or ():
        qs = qs.filter(Q(search_text__contains=f"lower:{col}") | Q(caption__icontains=col))
    for col in f.get("color") or ():
        qs = qs.filter(Q(search_text__contains=f"color:{col}") | Q(caption__icontains=col))
    for col in f.get("any_color") or ():
        qs = qs.filter(Q(search_text__contains=f"upper:{col}") | Q(search_text__contains=f"lower:{col}")
                       | Q(search_text__contains=f"color:{col}") | Q(caption__icontains=col))
    for w in f.get("words") or ():
        qs = qs.filter(search_text__contains=w)
    if extra:
        qs = qs.filter(**extra)
    rows = list(qs.order_by("-start")[:3000])
    scored = []
    for e in rows:
        a = e.attrs or {}
        s = 0.0
        ups = [c for c, _ in a.get("upper_all") or []] or ([a["upper"]] if a.get("upper") else [])
        lows = [c for c, _ in a.get("lower_all") or []] or ([a["lower"]] if a.get("lower") else [])
        cols = [c for c, _ in a.get("color_all") or []] or ([a["color"]] if a.get("color") else [])
        for c in f.get("upper") or ():
            s += 3 if a.get("upper") == c else (1.5 if c in ups else (0.5 if c in e.caption.lower() else -2))
        for c in f.get("lower") or ():
            s += 3 if a.get("lower") == c else (1.5 if c in lows else (0.5 if c in e.caption.lower() else -2))
        for c in f.get("color") or ():
            s += 3 if a.get("color") == c else (1.5 if c in cols else 0.3)
        for c in f.get("any_color") or ():
            s += 2.5 if c in (a.get("upper"), a.get("lower"), a.get("color")) else (1 if c in ups + lows + cols else 0.3)
        if objs and (e.kind in objs or a.get("cls") in objs):
            s += 1.5 if not a.get("guess") else 0.8
        s += min(1.0, e.score)
        if e.alarm:
            s += 0.3
        if e.caption:
            s += 0.2 * sum(1 for w in f.get("words") or () if w in e.caption.lower())
        scored.append((s, e))
    if any(f.get(k) for k in ("upper", "lower", "color", "any_color")):
        scored = [x for x in scored if x[0] > 0]
        scored.sort(key=lambda x: (-round(x[0], 1), -x[1].start.timestamp()))
    return scored[offset:offset + limit], len(scored)


def similar(e, limit=60):
    """Events that look like this one: same kind of thing, same colours, any camera."""
    a = e.attrs or {}
    f = {"objects": {a.get("cls") or e.kind} if (a.get("cls") or e.kind) in ("person", "vehicle", "animal") else set(),
         "upper": {a["upper"]} if a.get("upper") else set(), "lower": {a["lower"]} if a.get("lower") else set(),
         "color": {a["color"]} if a.get("color") else set(), "any_color": set(), "kinds": set(), "words": []}
    res, _ = run(f, limit=limit + 1)
    return [(s, x) for s, x in res if x.pk != e.pk][:limit]
