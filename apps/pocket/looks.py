"""What a photo shows, found on the box itself: where it was taken, its colour, how sharp it is, and what it looks like. With that the
phone finds photos, twins and blurred ones by itself, also without the box.

The words ("two children at a river, a red boat") come from the AI the box is set to. Nobody's photo goes there unless that person
switched it on in the app."""
import functools
import gzip
import io
import math
from pathlib import Path

from django.utils import timezone

from apps.files import storage
from apps.files.models import File

from .models import Look, Mine

COLORS = (("red", (200, 40, 40)), ("orange", (235, 130, 40)), ("yellow", (235, 205, 60)), ("green", (70, 150, 70)), ("blue", (60, 120, 205)), ("purple", (130, 80, 170)), ("pink", (235, 130, 170)), ("brown", (120, 80, 50)))
A_DAY = 250                     # photos for which one person's AI is asked in a day


@functools.lru_cache(1)
def _places():
    cells = {}
    for ln in gzip.decompress((Path(__file__).parent / "data/places.tsv.gz").read_bytes()).decode().split("\n"):
        la, lo, c, n, name = ln.split("\t")
        la, lo = float(la), float(lo)
        cells.setdefault((math.floor(la), math.floor(lo)), []).append((la, lo, c, int(n), name))
    return cells


def far(a, b, c, d):
    """km"""
    x = math.radians(d - b) * math.cos(math.radians((a + c) / 2))
    return 6371 * math.hypot(x, math.radians(c - a))


@functools.lru_cache(20000)
def _near(la, lo):
    best, score = None, 1e9
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            x = math.floor(lo) + j
            for p in _places().get((math.floor(la) + i, (x + 180) % 360 - 180), ()):
                d = far(la, lo, p[0], p[1])
                s = d / (1 + math.log10(max(p[3], 10)) / 1.2)      # a town next door is a better name than a hamlet a little nearer
                if d < 45 and s < score:
                    best, score = p, s
    return best


def place(la, lo):
    """"Bakau, Gambia", without asking anybody"""
    if not (-90 <= la <= 90 and -180 <= lo <= 180) or (abs(la) < .01 and abs(lo) < .01):
        return ""
    p = _near(round(la, 3), round(lo, 3))
    return f"{p[4]}, {country(p[2])}" if p else ""


@functools.lru_cache(300)
def country(code):
    return COUNTRY.get(code, code)


COUNTRY = dict(x.split(":") for x in (
    "GM:Gambia|SN:Senegal|GW:Guinea-Bissau|GN:Guinea|ML:Mali|MR:Mauritania|SL:Sierra Leone|LR:Liberia|CI:Ivory Coast|GH:Ghana|NG:Nigeria|BF:Burkina Faso|TG:Togo|BJ:Benin|NE:Niger|CV:Cape Verde|MA:Morocco|DZ:Algeria|TN:Tunisia|LY:Libya|EG:Egypt|"
    "SD:Sudan|ET:Ethiopia|KE:Kenya|UG:Uganda|TZ:Tanzania|RW:Rwanda|CM:Cameroon|GA:Gabon|CD:DR Congo|CG:Congo|AO:Angola|ZM:Zambia|ZW:Zimbabwe|MZ:Mozambique|ZA:South Africa|NA:Namibia|BW:Botswana|MG:Madagascar|SO:Somalia|"
    "GB:United Kingdom|IE:Ireland|FR:France|ES:Spain|PT:Portugal|DE:Germany|NL:Netherlands|BE:Belgium|LU:Luxembourg|CH:Switzerland|AT:Austria|IT:Italy|GR:Greece|SE:Sweden|NO:Norway|DK:Denmark|FI:Finland|IS:Iceland|PL:Poland|CZ:Czechia|"
    "SK:Slovakia|HU:Hungary|RO:Romania|BG:Bulgaria|RS:Serbia|HR:Croatia|SI:Slovenia|UA:Ukraine|RU:Russia|TR:Türkiye|CY:Cyprus|MT:Malta|US:United States|CA:Canada|MX:Mexico|BR:Brazil|AR:Argentina|CL:Chile|CO:Colombia|PE:Peru|CU:Cuba|JM:Jamaica|"
    "SA:Saudi Arabia|AE:United Arab Emirates|QA:Qatar|KW:Kuwait|OM:Oman|BH:Bahrain|JO:Jordan|LB:Lebanon|SY:Syria|IQ:Iraq|IR:Iran|IL:Israel|PS:Palestine|IN:India|PK:Pakistan|BD:Bangladesh|LK:Sri Lanka|NP:Nepal|CN:China|HK:Hong Kong|TW:Taiwan|"
    "JP:Japan|KR:South Korea|TH:Thailand|VN:Vietnam|MY:Malaysia|SG:Singapore|ID:Indonesia|PH:Philippines|AU:Australia|NZ:New Zealand").split("|"))


def measure(data):
    """{dhash, sharp, light, color} of a picture (its small preview is enough)"""
    import numpy as np
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        g = np.asarray(im.convert("L").resize((9, 8), Image.LANCZOS), dtype="int16")
        bits = "".join("1" if x else "0" for x in (g[:, 1:] > g[:, :-1]).flatten())
        a = np.asarray(im.convert("L"), dtype="float32")
        lap = 4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:] if min(a.shape) > 2 else a * 0
        small = np.asarray(im.resize((24, 24), Image.BOX), dtype="float32").reshape(-1, 3)
    top, low = small.max(1), small.min(1)
    strong = small[(top - low) > 45]                          # what has a colour at all
    color = ""
    if len(strong) < 60:
        m = float(small.mean())
        color = "white" if m > 205 else "black" if m < 50 else "grey"
    else:
        votes = {}
        for p in strong:
            n = min(COLORS, key=lambda c: sum((float(x) - y) ** 2 for x, y in zip(p, c[1])))[0]
            votes[n] = votes.get(n, 0) + 1
        color = max(votes, key=votes.get)
    return {"dhash": f"{int(bits, 2):016x}", "sharp": round(float(lap.var()), 1), "light": round(float(a.mean()), 1), "color": color}


def look(f):
    """Look at one file, once for each content."""
    row = Look.objects.filter(file=f).first() or Look(file=f)
    sha = f.blob.sha256 if f.blob_id else ""
    if row.sha == sha and row.dhash:
        return row
    data = storage.load_thumb(f.blob, "s") if f.blob_id else None
    if data is None and f.blob_id and not f.blob.preview:
        return None                                           # its preview is still being made
    row.sha, row.words, row.told = sha, "", None
    if row.small and row.small != sha:
        row.small = ""                                        # the original came
    if data:
        for k, v in measure(data).items():
            setattr(row, k, v)
    e = (f.meta or {}).get("exif") or {}
    row.place = place(e["lat"], e["lng"]) if "lat" in e and "lng" in e else ""
    row.save()
    return row


def some(limit=400):
    """Files nobody looked at yet, or whose content changed."""
    from django.db.models import F, Q
    q = File.objects.filter(kind__in=("image", "video"), trashed_at=None, blob__preview__in=("yes", "none")).filter(Q(look=None) | ~Q(look__sha=F("blob__sha256")))
    n = 0
    for f in q.select_related("blob", "blob__drive")[:limit]:
        try:
            look(f)
        except Exception:                                     # noqa: BLE001 — one broken picture does not stop the others
            Look.objects.update_or_create(file=f, defaults={"sha": f.blob.sha256, "dhash": ""})
        n += 1
    return n


ASK = ("You describe a photo so that its owner finds it again by searching. Answer with one line: up to 25 plain English words, separated by commas. Name things, animals, the kind of place, the weather, the occasion, "
       "what people do and wear, and any large readable words. Do not guess who somebody is, where they come from, what they believe, or their health. No sentence, no introduction.")


def engine():
    """→ (cfg or None, "box" | "outside" | ""): the box's own model, or an outside one only when AI settings let it read what people keep here."""
    from apps.ai import llm
    from apps.ai.models import AiSettings
    from apps.core.modules import is_enabled
    s = AiSettings.get()
    if not is_enabled("ai") or not s.ready or s.over_budget():
        return None, ""
    if s.local_only:
        return {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": s.local_chat_model, "api_key": ""}, "box"
    cfg = llm.config_from_settings(s)
    where = "box" if llm.is_local(cfg) else "outside"
    return (None, "") if where == "outside" and not s.allow_cloud_docs else (cfg, where)


def tell(limit=20):
    """Ask the AI for words, for the people who want that."""
    from django.core.cache import cache

    from apps.ai import llm
    from apps.ai.models import AiSettings
    who = list(Mine.objects.filter(words=True).values_list("user_id", flat=True))
    if not who:
        return 0
    cfg, _where = engine()
    if not cfg:
        return 0
    n, today = 0, timezone.localdate().isoformat()
    for uid in who:
        key = f"pocket:told:{uid}:{today}"
        cache.add(key, 0, 90000)
        for row in Look.objects.filter(file__owner=uid, file__trashed_at=None, file__aside=None, told=None).exclude(dhash="").select_related("file", "file__blob").order_by("-file__taken_at")[:limit]:
            if cache.get(key, 0) >= A_DAY or n >= limit:
                break
            data = storage.load_thumb(row.file.blob, "m") or storage.load_thumb(row.file.blob, "s")
            row.told = timezone.now()
            if data:
                try:
                    r = llm.chat({**cfg, "temperature": .1, "max_tokens": 160, "may_be_empty": True}, ASK, [{"role": "user", "content": "This photo:", "images": [_jpeg(data)]}], timeout=90)
                except llm.LLMError:
                    return n                                  # no answer now, or a model that cannot see: later
                row.words = " ".join(str(r.get("text") or "").split())[:400]
                u = r.get("usage") or {}
                AiSettings.get().charge(sum(v for v in u.values() if isinstance(v, int)) or 900)
                cache.incr(key)
            row.save(update_fields=["told", "words", "updated"])
            n += 1
    return n


def _jpeg(data, px=768):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((px, px))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=80)
        return b.getvalue()


