"""Looks: how a document or a presentation is dressed — fonts, colours, room, titles, tables — apart from what it says.

The list is static/office/looks.js, the same one the browser uses. A document keeps its look in content["look"], a presentation its theme
in content["themeName"] and content["theme"]. Changing a look never touches a word."""
import colorsys
import functools
import json
import re
from pathlib import Path

from django.conf import settings

HEX6 = re.compile(r"^#[0-9a-fA-F]{6}$")
TITLES = ("plain", "center", "rule", "bar", "band", "caps", "big")
HEADS = ("plain", "under", "bar", "caps", "tag")
TABLES = ("grid", "lines", "stripes", "band", "plain")
KIND = {"sans": "Arial", "serif": "Times New Roman", "display": "Arial", "hand": "Arial", "mono": "Courier New"}


@functools.lru_cache(maxsize=1)
def book():
    text = (Path(settings.BASE_DIR) / "static" / "office" / "looks.js").read_text("utf-8")
    return json.loads(text[text.index("/*{*/") + 5:text.rindex("/*}*/")])


@functools.lru_cache(maxsize=1)
def fonts():
    """{"playfair display": ("Playfair Display", "serif")}"""
    return {n.lower(): (n, k) for _g, rows in book()["fonts"] for n, k in rows}


def font(v, default=""):
    """The font of the box with this name, written as it is written"""
    name = str(v or "").split(",")[0].strip(" \"'").lower()
    return fonts().get(name, (default,))[0]


def dark(c):
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return (r * 299 + g * 587 + b * 114) / 1000 < 140


def mix(a, b, k):
    """k of a, the rest of b"""
    return "#" + "".join(f"{int(int(a[i:i + 2], 16) * k + int(b[i:i + 2], 16) * (1 - k) + .5):02x}" for i in (1, 3, 5))


def clean(v):
    """A look from a browser, a model or a template → a whole and harmless one, or None"""
    if not isinstance(v, dict) or not v:
        return None
    of = str(v.get("of") or "")
    base = book()["docs"].get(of) or book()["docs"]["office"]
    out = {"of": of if of in book()["docs"] else ""}
    for k in ("head", "body"):
        out[k] = font(v.get(k), base[k])
    for k in ("accent", "ink", "text"):
        out[k] = str(v[k]).lower() if HEX6.match(str(v.get(k) or "")) else base[k]
    for k, lo, hi in (("size", 7, 20), ("line", 1, 3), ("gap", 0, 30)):
        try:
            x = float(v.get(k, base[k]))
            out[k] = round(min(hi, max(lo, x)), 2) if x == x else base[k]
        except (TypeError, ValueError):
            out[k] = base[k]
    for k, may in (("title", TITLES), ("h2", HEADS), ("table", TABLES)):
        out[k] = v[k] if v.get(k) in may else base[k]
    try:
        out["w"] = min(900, max(300, int(v.get("w") or (base["w"] if out["head"] == base["head"] else 700))))
    except (TypeError, ValueError):
        out["w"] = base["w"]
    return out


def named(key):
    return clean({"of": key}) if key in book()["docs"] else None


# ─────────────────────────── presentations ───────────────────────────
PLAIN = ("bg", "fg", "accent", "accent2", "title")


def themes():
    return book()["slides"]


def theme_of(content):
    t = dict(themes().get(content.get("themeName") or "emerald") or themes()["emerald"])
    for k, v in (content.get("theme") or {}).items() if isinstance(content.get("theme"), dict) else ():
        if k in PLAIN and HEX6.match(str(v)):
            t[k] = v
        elif k in ("head", "body") and font(v):
            t[k] = font(v)
            if k == "head":
                t["w"] = 700
    if content.get("plain"):
        t.pop("deco", None)
    return t


def clean_theme(v):
    v = v if isinstance(v, dict) else {}
    return {**{k: str(v[k]).lower() for k in PLAIN if HEX6.match(str(v.get(k) or ""))}, **{k: font(v[k]) for k in ("head", "body") if font(v.get(k))}}


INKS = ("@accent", "@accent2", "@title", "@fg", "@bg", "@soft", "@soft2", "@line", "@muted", "@on", "@on2", "@strong")


def ink(v, t):
    """A colour that follows the theme (@accent …) → the colour itself. OXS.ink in slides-render.js does the same."""
    v = str(v or "")
    if not v.startswith("@"):
        return v
    k = v[1:]
    if k in PLAIN:
        return t[k]
    return {"soft": mix(t["accent"], t["bg"], .11), "soft2": mix(t["accent2"], t["bg"], .16), "line": mix(t["fg"], t["bg"], .2), "muted": mix(t["fg"], t["bg"], .68),
            "on": "#ffffff" if dark(t["accent"]) else "#111111", "on2": "#ffffff" if dark(t["accent2"]) else "#111111", "strong": mix(t["accent"], t["title"], .7)}.get(k, t["accent"])


def palette(t):
    """Colours for the parts of a chart, from the theme"""
    a, b = t["accent"], t["accent2"]
    return [a, b, mix(a, t["bg"], .55), mix(b, t["fg"], .6), mix(a, t["fg"], .55), mix(b, t["bg"], .55), mix(t["fg"], t["bg"], .6), mix(a, b, .5)]


def dressed(content):
    """The slides with the theme worn: colours with @ made real, the theme's fonts named, its decorations put behind. For PDF and PowerPoint."""
    t = theme_of(content)
    out = []
    for s in content.get("slides") or []:
        deco = (t.get("deco") or {}).get("title" if s.get("layout") in ("title", "section", "end") else "all") or []
        back = [] if s.get("bg") or s.get("bgi") or s.get("plain") else [{"type": "shape", **d} for d in deco]
        els = []
        for e in back + [x for x in s.get("els") or [] if isinstance(x, dict)]:
            e = {**e, **{k: ink(e[k], t) for k in ("fill", "stroke") if str(e.get(k) or "").startswith("@")}}
            if e.get("type") == "shape" and e.get("op") is not None and HEX6.match(str(e.get("fill") or t["accent"])) and 0 <= float(e["op"]) < 1:      # seen through: in the colour itself
                see = f"{round(float(e.pop('op')) * 255):02x}"
                e["fill"] = str(e.get("fill") or t["accent"]) + see
                if HEX6.match(str(e.get("stroke") or "")):
                    e["stroke"] += see
            elif e.get("fill") == "none" and e.get("op") is not None and HEX6.match(str(e.get("stroke") or "")):
                e["stroke"] += f"{round(float(e.pop('op')) * 255):02x}"
            st = dict(e.get("style") or {})
            if str(st.get("color") or "").startswith("@"):
                st["color"] = ink(st["color"], t)
            if str(st.get("bg") or "").startswith("@"):
                st["bg"] = ink(st["bg"], t)
            if t.get("head") and not st.get("font"):
                st["font"] = t["head"] if st.get("role") == "title" else t["body"]
                if st.get("role") == "title" and t.get("w", 700) < 600:
                    st.pop("bold", None)
            if t.get("head") and e.get("type") == "chart" and not (e.get("chart") or {}).get("colors"):
                e["chart"] = {**(e.get("chart") or {}), "colors": palette(t)}
            e["style"] = st
            els.append(e)
        out.append({**s, "els": els, **({"bg": ink(s["bg"], t)} if str(s.get("bg") or "").startswith("@") else {})})
    return {**content, "slides": out}


def hue(c):
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)


def readable(c, bg="#ffffff"):
    """An accent somebody (or a model) chose, dark enough to be read on paper"""
    h, l, s = hue(c)
    lim = .42 if not dark(bg) else 1
    if not dark(bg) and l > lim:
        r, g, b = colorsys.hls_to_rgb(h, lim, s)
        return "#" + "".join(f"{round(x * 255):02x}" for x in (r, g, b))
    return c
