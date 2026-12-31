"""What a kilo costs. First what the farmer wrote down; then the list the World Food Programme publishes for many countries (on
the Humanitarian Data Exchange), once a week, made small. It is often some months old: the month always stands beside it."""
import csv
import datetime
import io
import json
import re
from collections import defaultdict
from statistics import median

from django.utils import timezone

from apps.buddy import countries, news

from . import farm
from .models import Market, Price

OLD = 150                          # days: a price older than this says nothing about "now"


def _slug(c):
    import unicodedata
    return re.sub(r"[^a-z]+", "-", unicodedata.normalize("NFKD", countries.bare(c)).encode("ascii", "ignore").decode().lower()).strip("-")


def refresh(country, force=False):
    m = Market.objects.filter(pk=country).first()
    now = timezone.now()
    if m and not force and now - m.at < datetime.timedelta(days=7 if m.data else 1):
        return m
    try:
        d = json.loads(news.fetch(f"https://data.humdata.org/api/3/action/package_show?id=wfp-food-prices-for-{_slug(country)}")[0])
        url = next(r["url"] for r in d["result"]["resources"] if str(r.get("format", "")).upper() == "CSV" and "quickchart" not in str(r.get("name", "")).lower())
        data, note = read(news.fetch(url, 40_000_000)[0]), ""
    except (news.NoNews, StopIteration, KeyError, TypeError, ValueError) as e:
        data, note = m.data if m else {}, f"No market list for this country came in ({e if isinstance(e, news.NoNews) else 'it is not there'})."
    m, _new = Market.objects.update_or_create(country=country, defaults={"at": now, "data": data, "note": note[:200]})
    return m


def read(raw):
    """The long list → {crop: {"cur", "m": {month: a kilo, the middle of all markets}}}"""
    got, cur = defaultdict(lambda: defaultdict(list)), {}
    since = (timezone.localdate() - datetime.timedelta(days=5 * 366)).isoformat()
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))):
        d = r.get("date") or ""
        if not re.match(r"\d{4}-\d\d", d) or d < since or (r.get("pricetype") or "").lower() not in ("retail", "wholesale", "farm gate", "producer"):
            continue
        k, u = farm.crop_of(r.get("commodity") or ""), re.fullmatch(r"\s*([\d.]*)\s*(kg|g|mt)\s*", (r.get("unit") or "").lower())
        if not k or not u:
            continue
        try:
            kg = float(u[1] or 1) * {"kg": 1, "g": .001, "mt": 1000}[u[2]]
            v = float(r["price"]) / kg
        except (ValueError, ZeroDivisionError, KeyError):
            continue
        if v > 0:
            got[k][d[:7]].append(v)
            cur[k] = (r.get("currency") or "")[:3]
    return {k: {"cur": cur[k], "m": {m: round(median(v), 2) for m, v in sorted(ms.items())}} for k, ms in got.items()}


def book(user, country):
    """→ a function: crop → {"kg", "cur", "from", "when", "old", "trend", "best"} or None"""
    from apps.core.models import ApplianceSettings
    mk = Market.objects.filter(pk=country).first()
    data, own, today = mk.data if mk else {}, defaultdict(list), timezone.localdate()
    for x in Price.objects.filter(user=user, day__gte=today - datetime.timedelta(days=400)):
        own[x.crop].append(x)

    def price(k):
        ms, out = (data.get(k) or {}).get("m") or {}, None
        if ms:
            months = sorted(ms)
            last = months[-1]
            age = (today - datetime.date(int(last[:4]), int(last[5:]), 28)).days
            out = {"kg": ms[last], "cur": data[k]["cur"], "from": "market list", "when": last, "old": age > OLD, "trend": None, "best": best(ms)}
            before = f"{int(last[:4]) - 1}{last[4:]}"
            if not out["old"] and before in ms and ms[before]:
                out["trend"] = round((ms[last] / ms[before] - 1) * 100, 1)
        fresh = [x for x in own.get(k, []) if (today - x.day).days <= 90]
        if fresh:
            mid = float(median([x.kg for x in fresh[:5]]))
            ago = [float(x.kg) for x in own[k] if 270 <= (today - x.day).days]
            out = {"kg": round(mid, 2), "cur": ApplianceSettings.get().currency, "from": "your own notes", "when": fresh[0].day.isoformat(), "old": False,
                   "trend": round((mid / median(ago) - 1) * 100, 1) if ago else (out or {}).get("trend"), "best": (out or {}).get("best")}
        return out
    return price


def best(ms):
    """In which month it is usually dearest: {"month": 8, "more": 22} (percent above its year), when three years say so."""
    years, by = defaultdict(dict), defaultdict(list)
    for m, v in ms.items():
        years[m[:4]][int(m[5:])] = v
    for y in years.values():
        if len(y) >= 8:
            mid = sum(y.values()) / len(y)
            for m, v in y.items():
                by[m].append(v / mid)
    seen = {m: sum(v) / len(v) for m, v in by.items() if len(v) >= 3}
    if len(seen) < 8:
        return None
    m = max(seen, key=seen.get)
    return {"month": m, "more": round((seen[m] - 1) * 100)} if seen[m] >= 1.05 else None
