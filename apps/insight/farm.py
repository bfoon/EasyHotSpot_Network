"""The land: what stands on each plot, what the weather means for it, and what should come next.

Rules of thumb that farmers and handbooks share: change the family, let beans and groundnuts feed the cereal after them, keep
tomatoes and their relatives apart for some years. They know no single field: the page says so."""
import datetime
import re

from django.utils import timezone

# key: name, family, days to harvest, water it needs (mm a season), gives nitrogen (+) or takes much (-), yield of a small farm
# low … high (kg a hectare, sellable), soils, water it grows with, when it is sown ("rain": first weeks of the rains, "late": two
# months into them, "dry": the cool dry season with water, "any": with water always), what market lists call it
CROPS = {
    "groundnut": ("Groundnut", "beans", 110, 500, 1, (800, 1600), ("sand", "loam"), ("rain", "well"), "rain", r"groundnut|peanut|arachide"),
    "maize": ("Maize", "grass", 95, 550, -1, (1000, 2500), ("loam", "clay"), ("rain", "well"), "rain", r"maize|corn"),
    "millet": ("Millet", "grass", 90, 400, 0, (700, 1300), ("sand", "loam"), ("rain",), "rain", r"millet|\bmil\b"),
    "sorghum": ("Sorghum", "grass", 115, 450, 0, (800, 1500), ("sand", "loam", "clay"), ("rain",), "rain", r"sorghum|sorgho"),
    "rice": ("Rice", "grass", 120, 1000, -1, (1500, 4000), ("clay", "loam"), ("swamp", "well"), "rain", r"^rice|\briz\b"),
    "cowpea": ("Cowpea (beans)", "beans", 75, 350, 1, (500, 1100), ("sand", "loam"), ("rain", "well"), "late", r"cowpea|niebe|niébé|^beans"),
    "sesame": ("Sesame", "sesame", 95, 400, 0, (300, 700), ("sand", "loam"), ("rain",), "late", r"sesame"),
    "cassava": ("Cassava", "cassava", 300, 900, 0, (8000, 15000), ("sand", "loam"), ("rain", "well"), "rain", r"cassava|manioc|\bgari\b"),
    "sweetpotato": ("Sweet potato", "bindweed", 120, 500, 0, (6000, 14000), ("sand", "loam"), ("rain", "well"), "late", r"sweet potato"),
    "cotton": ("Cotton", "mallow", 160, 700, -1, (700, 1300), ("loam", "clay"), ("rain",), "rain", r"cotton"),
    "okra": ("Okra", "mallow", 60, 450, 0, (4000, 9000), ("loam", "sand", "clay"), ("rain", "well"), "any", r"okra|gombo"),
    "tomato": ("Tomato", "nightshade", 85, 550, -1, (8000, 25000), ("loam", "sand"), ("well",), "dry", r"^tomato(?!.*paste)"),
    "pepper": ("Pepper", "nightshade", 100, 600, -1, (4000, 12000), ("loam", "sand"), ("well", "rain"), "dry", r"pepper|chil"),
    "eggplant": ("Garden egg", "nightshade", 90, 550, -1, (8000, 20000), ("loam", "sand"), ("well", "rain"), "any", r"eggplant|garden egg|aubergine"),
    "onion": ("Onion", "onion", 110, 450, 0, (10000, 25000), ("loam", "sand"), ("well",), "dry", r"onion|oignon"),
    "cabbage": ("Cabbage", "cabbage", 80, 400, -1, (12000, 30000), ("loam", "clay"), ("well",), "dry", r"cabbage|chou"),
    "lettuce": ("Lettuce", "daisy", 45, 250, 0, (8000, 16000), ("loam",), ("well",), "dry", r"lettuce|laitue"),
    "carrot": ("Carrot", "carrot", 85, 400, 0, (10000, 22000), ("sand", "loam"), ("well",), "dry", r"carrot"),
    "potato": ("Irish potato", "nightshade", 90, 500, -1, (9000, 20000), ("loam", "sand"), ("well",), "dry", r"^potato"),
    "cucumber": ("Cucumber", "gourd", 55, 400, 0, (8000, 20000), ("loam", "sand"), ("well", "rain"), "any", r"cucumber"),
    "watermelon": ("Watermelon", "gourd", 80, 450, 0, (10000, 25000), ("sand", "loam"), ("rain", "well"), "late", r"watermelon"),
    "cashew": ("Cashew trees", "tree", 0, 800, 0, (300, 800), ("sand", "loam"), ("rain",), "tree", r"cashew"),
    "mango": ("Mango trees", "tree", 0, 800, 0, (4000, 10000), ("sand", "loam", "clay"), ("rain",), "tree", r"mango"),
    "banana": ("Banana", "banana", 330, 1400, -1, (12000, 30000), ("loam", "clay"), ("well", "swamp"), "any", r"banana|plantain"),
}
FAMILY = {"grass": "cereals", "beans": "beans and groundnuts", "nightshade": "tomato, pepper, garden egg and potato", "gourd": "melons and cucumbers", "mallow": "okra and cotton", "cabbage": "cabbages", "onion": "onions"}
REST = {"nightshade": 3, "beans": 2, "cabbage": 2, "gourd": 2, "onion": 2}      # crops of another family before it may come back


def name(k):
    return CROPS[k][0] if k in CROPS else k


def crop_of(text):
    return next((k for k, c in CROPS.items() if re.search(c[9], text.strip(), re.I)), None)


def area(shape):
    """Hectares inside a drawn line."""
    import math
    if len(shape) < 3:
        return 0.0
    k, la = 111_320.0, math.radians(sum(p[0] for p in shape) / len(shape))
    xy = [(p[1] * k * math.cos(la), p[0] * k) for p in shape]
    return round(abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(xy, xy[1:] + xy[:1]))) / 2 / 10_000, 3)


def _in(month, a, b):
    return a <= month <= b if a <= b else month >= a or month <= b


def sow_month(k, water, p, today):
    """The next month in which this crop is sown here. (year, month), or None: it does not fit this land."""
    when = CROPS[k][8]
    if when == "tree":
        return None
    a, b = p.rain_from, p.rain_to
    long = (b - a) % 12 + 1
    good = {"rain": [a, a % 12 + 1], "late": [(a + min(2, long - 1) - 1) % 12 + 1], "dry": [b % 12 + 1, (b + 1) % 12 + 1, (b + 2) % 12 + 1], "any": list(range(1, 13)) if water == "well" else [a, a % 12 + 1]}[when]
    if water != "well" and when == "dry":
        return None
    for i in range(12):
        m = (today.month - 1 + i) % 12 + 1
        if m in good:
            return today.year + (today.month - 1 + i) // 12, m
    return None


# ------------------------------------------------------------------ what should come next
def next_crops(plot, history, p, price, today=None, n=3):
    """history: crop keys, newest first. price: key → {"kg", "cur", "trend", …} or None.
    → [{"crop", "name", "points", "why": […], "when", "money"}]"""
    today, out = today or timezone.localdate(), []
    last = history[0] if history and history[0] in CROPS else None
    for k, (label, fam, _days, _mm, feeds, crop_yield, soils, waters, _when, _rx) in CROPS.items():
        if plot.water not in waters:
            continue
        when = sow_month(k, plot.water, p, today)
        if when is None:
            continue
        pts, why = 0.0, []
        if plot.water == "rain" and CROPS[k][8] == "any":
            pts -= 1.5                                             # vegetables without a well: much work, and thirst between two rains
        if last:
            f, g = CROPS[last][1], CROPS[last][4]
            if k == last:
                pts -= 5
                why.append(f"{label} again: its diseases and pests wait in the soil")
            elif fam == f:
                pts -= 3
                why.append(f"Same family as {name(last).lower()}")
            else:
                pts += 1
                if g > 0 and feeds <= 0:
                    pts += 3 if feeds < 0 else 2
                    why.append(f"{name(last)} left nitrogen in the soil, and {label.lower()} uses it")
                elif feeds > 0 and g <= 0:
                    pts += 2.5
                    why.append(f"Feeds the soil after {name(last).lower()}")
                else:
                    why.append(f"Another family than {name(last).lower()}: its pests go hungry")
        for i, h in enumerate(history[1:REST.get(fam, 1) + 1], 1):
            if h in CROPS and CROPS[h][1] == fam and k != last:
                pts -= 2
                why.append(f"{FAMILY.get(fam, label).capitalize()} stood here {i + 1} crops ago; longer is better")
                break
        if plot.soil in soils:
            pts += .6
        else:
            pts -= 1.2
            why.append({"sand": "Your soil is sandy for it", "clay": "Your soil is heavy for it", "loam": ""}[plot.soil] or "Not its best soil")
        x, money = price(k), None
        if x:
            if x.get("trend") is not None and abs(x["trend"]) >= 8:
                pts += max(-1.5, min(1.5, x["trend"] / 15))
                why.append(f"Its price is {abs(x['trend']):.0f}% {'higher' if x['trend'] > 0 else 'lower'} than a year ago")
            ha = plot.ha or 0
            if ha:
                money = {"lo": _round(crop_yield[0] * ha * x["kg"]), "hi": _round(crop_yield[1] * ha * x["kg"]), "cur": x["cur"], "kg": x["kg"]}
        away = (when[0] - today.year) * 12 + when[1] - today.month
        pts -= away * .12
        out.append({"crop": k, "name": label, "points": round(pts, 1), "why": why[:3], "when": f"{when[0]}-{when[1]:02d}", "money": money})
    out.sort(key=lambda r: -r["points"])
    return out[:n]


def _round(v):
    k = 10 ** max(0, len(str(int(v))) - 2)
    return int(round(v / k) * k)


# ------------------------------------------------------------------ what to do this week
def week(plot, stand, days, p, today=None):
    """What the weather means for one plot. stand: its Planting that grows now, or None.
    → [{"k": icon word, "do", "why", "level": 0 … 2}]"""
    today, out = today or timezone.localdate(), []
    if not days:
        return out
    rain7, et7 = sum(d["rain"] for d in days[:7]), sum(d["et"] for d in days[:7])
    wet = next((d for d in days[:5] if d["rain"] >= 15), None)
    rains = _in(today.month, p.rain_from, p.rain_to)
    if stand and stand.crop in CROPS and CROPS[stand.crop][2]:
        label, total = name(stand.crop), CROPS[stand.crop][2]
        age = (today - stand.sown).days
        left, part = total - age, age / total
        need = et7 * (.45 if part < .2 else .8 if part < .4 else 1.1 if part < .8 else .7)
        lack = max(0.0, need - rain7 * .8)
        if left <= 10:
            dry = _dry_run(days)
            if left < -30:
                out.append({"k": "harvest", "do": f"Is the {label.lower()} harvested? Write it down", "why": f"It was sown {age} days ago and usually takes {total}.", "level": 1})
            elif dry:
                out.append({"k": "harvest", "do": f"Harvest {label.lower()} from {_day(dry[0])}", "why": f"It is about {age} days old, and {_n(len(dry), 'dry day')} come together." + (" Dry the pods well and at once: damp groundnuts get mould that is poisonous." if stand.crop == "groundnut" else ""), "level": 2})
            else:
                out.append({"k": "harvest", "do": f"Prepare a dry place for the {label.lower()}", "why": f"It is about ready, but no two dry days come together in the next {len(days)}.", "level": 2})
        elif plot.water == "well" and lack >= 8:
            m3 = lack * 10 * plot.ha
            out.append({"k": "water", "do": f"Water the {label.lower()}: about {lack:.0f} mm this week", "why": f"It drinks about {need:.0f} mm, the sky brings {rain7:.0f}." + (f" For this plot that is {m3:,.0f} m³." if m3 >= 1 else ""), "level": 1 if lack < 25 else 2})
        elif plot.water == "rain" and lack >= 20 and rains:
            out.append({"k": "dry", "do": f"Keep the soil under the {label.lower()} covered and free of weeds", "why": f"Only {rain7:.0f} mm of rain in 7 days, and it needs about {need:.0f}. Straw or leaves on the ground hold the water.", "level": 2 if lack >= 30 else 1})
        if wet and left > 10:
            out.append({"k": "rain", "do": f"No fertiliser before {_day(wet['d'])}, and open the ditches", "why": f"{wet['rain']:.0f} mm of rain would wash it away.", "level": 1})
        if left > 10:
            ok = [d for i, d in enumerate(days[:6]) if d["wind"] <= 4 and d["rain"] < 1 and (i + 1 >= len(days) or days[i + 1]["rain"] < 5)]
            if ok and rain7 >= 5:
                out.append({"k": "spray", "do": f"If you must spray or feed the leaves: {_day(ok[0]['d'])} early", "why": "Little wind and no rain the day after.", "level": 0})
        hot = next((d for d in days[:5] if d["max"] >= 39), None)
        if hot and CROPS[stand.crop][8] in ("dry", "any"):
            out.append({"k": "heat", "do": f"Shade and water early on {_day(hot['d'])}", "why": f"{hot['max']}° is too hot for {label.lower()} at midday.", "level": 1})
        if rain7 >= 40 and days[0]["hum"] >= 80 and CROPS[stand.crop][1] in ("nightshade", "gourd", "onion"):
            out.append({"k": "ill", "do": f"Look under the leaves of the {label.lower()}", "why": "Many wet days: the time of leaf diseases. Take ill leaves away and burn them.", "level": 1})
    elif not stand:
        soon = days[:3]
        if plot.water == "rain" and today.month in (p.rain_from, p.rain_from % 12 + 1) and rains:
            if sum(d["rain"] for d in soon) >= 20 and sum(d["rain"] for d in days[3:8]) >= 8:
                out.append({"k": "sow", "do": "Good days to sow", "why": f"{sum(d['rain'] for d in soon):.0f} mm in three days, and more rain after it.", "level": 2})
            elif sum(d["rain"] for d in soon) >= 10:
                out.append({"k": "sow", "do": "Wait with sowing", "why": "Rain comes, but then it stays dry: young plants could die.", "level": 1})
        elif plot.water == "rain" and not rains:
            m = (p.rain_from - today.month) % 12
            if m in (1, 2):
                out.append({"k": "sow", "do": "Get seed and clear the land", "why": f"The rains usually begin in {datetime.date(2000, p.rain_from, 1):%B}.", "level": 1})
    return sorted(out, key=lambda r: -r["level"])[:4]


def _dry_run(days):
    run = []
    for d in days[:8]:
        if d["rain"] < 1:
            run.append(d["d"])
            if len(run) >= 3:
                break
        elif len(run) >= 2:
            break
        else:
            run = []
    return run if len(run) >= 2 else []


def _day(d):
    d = datetime.date.fromisoformat(d) if isinstance(d, str) else d
    n = (d - timezone.localdate()).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"{d:%A}"


def _n(n, w):
    return f"{n} {w}{'' if n == 1 else 's'}"
