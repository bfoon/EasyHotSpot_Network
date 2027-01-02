"""Slides out of what they say. A slide is described in a few words (a kind, a title, points, a table, notes); this lays it out on the
960 × 540 stage with colours that follow the theme (@accent, @soft …), so it is at home in every theme.

Used by the templates, by the pen of the AI team (it writes words, never places boxes) and by “Design ideas”, which needs no AI: it reads a
slide back into its words and shows other ways to lay them out."""
import html as H
import math
import re

W, H_ = 960, 540
KINDS = ("title", "section", "points", "panel", "cards", "steps", "timeline", "two", "numbers", "big", "quote", "chart", "table", "picture", "agenda", "end")
CHARTS = ("column", "bar", "line", "area", "pie", "doughnut")
NUM = re.compile(r"^\s*([<>~≈+\-−]?\s?(?:GMD|USD|EUR|D|\$|€|£)?\s?\d[\d.,]*\s?(?:%|[kKmMx×]|bn|million|billion|GMD|€)?\+?)(?=\s|$|[:;,–—-])")
LABELS = {"title": "Title", "section": "Chapter", "points": "Points", "panel": "Side panel", "cards": "Cards", "steps": "Steps", "timeline": "Timeline", "two": "Two sides", "numbers": "Key numbers", "big": "One big thing",
          "quote": "Quote", "chart": "Chart", "table": "Table", "picture": "Picture", "agenda": "Agenda", "end": "Ending"}


def _in(s):
    """**bold** and *italic* of a line, everything else as plain text"""
    s = H.escape(str(s), quote=False)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*", r"<i>\1</i>", s)


def bare(s):
    return re.sub(r"\*+", "", str(s)).strip()


def part(p):
    """“Fast: ready in a minute” → ("Fast", "ready in a minute")"""
    p = str(p).strip()
    m = re.match(r"^\*\*([^*]{1,60})\*\*\s*[:–—-]?\s*(.*)$", p, re.S) or re.match(r"^([^:.!?]{1,48}):\s+(.+)$", p, re.S) or re.match(r"^([^–—.!?]{1,40})\s[–—]\s(.+)$", p, re.S)
    return (bare(m.group(1).rstrip(":")), m.group(2).strip()) if m else ("", p)


def number(p):
    """“87% of customers come back” → ("87%", "of customers come back")"""
    p = bare(p)
    m = NUM.match(p)
    if m and len(p) > m.end():
        return m.group(1).strip(), p[m.end():].lstrip(" :;,–—-")
    a, b = part(p)
    if a and re.fullmatch(r"[<>~+\-]?[^\d]{0,4}\d[\d.,]*\s?\S{0,4}", b.strip()):
        return b.strip(), a
    return "", p


def fit(text, w, h, top, low=12, wide=.53):
    """The largest size at which these words stand in this box"""
    lines = [bare(re.sub("<[^>]+>", "", x)) for x in (text if isinstance(text, (list, tuple)) else [text])]
    s = top
    while s > low:
        per = max(1, w / (s * wide))
        rows = sum(max(1, math.ceil(len(x) / per)) for x in lines)
        if rows * s * 1.22 + (len(lines) - 1) * s * .35 <= h and max([len(q) for x in lines for q in x.split()] or [0]) <= per * 1.05:
            break
        s -= 1
    return round(s)


class Stage:
    def __init__(self):
        self.els, self.n = [], 0

    def _put(self, e):
        self.n += 1
        self.els.append({"id": f"e{self.n}", **e})

    def text(self, x, y, w, h, html, size, **st):
        self._put({"type": "text", "x": round(x), "y": round(y), "w": round(w), "h": round(h), "html": html if html.startswith("<") else f"<p>{html}</p>", "style": {"size": size, **st}})

    def shape(self, kind, x, y, w, h, fill="@accent", text="", size=20, color="", **more):
        e = {"type": "shape", "shape": kind, "x": round(x), "y": round(y), "w": round(w), "h": round(h), "fill": fill, **more}
        if text:
            e.update(text=text, style={"size": size, "bold": 1, "color": color or ("@on2" if fill == "@accent2" else "@on")})
        self._put(e)

    def title(self, text, w=840, x=60, y=34, rule=True):
        size = fit(text, w, 84, 38, 20, .55)
        rows = math.ceil(len(bare(text)) * .55 * size / w)
        self.text(x, y, w, 88, _in(text), size, bold=1, role="title", valign="bottom" if rows > 1 else "middle")
        if rule:
            self.shape("rect", x + 4, y + 92, 64, 5, "@accent2")


def _tall(text, w, size):
    return math.ceil(len(bare(text)) * .53 * size / w + .25) * size * 1.25


def _list(points, w, h, top=27, low=13):
    lines = [str(p) for p in points]
    return fit(lines, w - 30, h, top, low), "<ul>" + "".join(f"<li>{'<b>' + H.escape(a) + ':</b> ' if a else ''}{_in(b)}</li>" for a, b in map(part, lines)) + "</ul>"


def guess(d, before=""):
    """Which kind suits these words"""
    pts, rows = d.get("points") or [], d.get("rows") or []
    if len(rows) > 1:
        nums = [sum(_val(c) is not None for c in r[1:]) for r in rows[1:]]
        return "chart" if len(rows) > 2 and len(rows[0]) in (2, 3, 4) and all(n == len(rows[0]) - 1 for n in nums) else "table"
    if d.get("pic"):
        return "picture"
    if not pts:
        return "section"
    if sum(bool(number(p)[0]) for p in pts) == len(pts) <= 4:
        return "numbers" if len(pts) > 1 else "big"
    named, size = sum(bool(part(p)[0]) for p in pts), max(len(p) for p in pts)
    if named == len(pts) and 2 <= len(pts) <= 6 and size < 170:
        if re.search(r"\b(step|how|process|begin|start|next|plan|path)\b", str(d.get("title") or ""), re.I) and len(pts) <= 5:
            return "steps" if before != "steps" else "cards"
        return "cards" if before != "cards" else "panel"
    if len(pts) == 1 and len(pts[0]) < 90:
        return "big"
    return "panel" if before == "points" and len(pts) <= 5 else "points"


def _val(c):
    t = re.sub(r"[\s,]|GMD|USD|EUR|[$€£%D]", "", str(c))
    try:
        return float(t)
    except ValueError:
        return None


def slide(d, i=1):
    """{"kind", "title", "sub", "points", "rows", "notes", "pic", "chart"} → a slide"""
    s = Stage()
    title, sub = str(d.get("title") or "").strip()[:200], str(d.get("sub") or "").strip()[:300]
    pts = [str(p).strip()[:600] for p in d.get("points") or [] if str(p).strip()][:12]
    rows = [[bare(c)[:200] for c in r][:10] for r in d.get("rows") or [] if any(str(c).strip() for c in r)][:16]
    kind = d.get("kind") if d.get("kind") in KINDS else guess(d)
    if kind in ("chart", "table") and len(rows) < 2 or kind in ("cards", "steps", "timeline", "numbers", "agenda", "panel", "points") and not pts or kind in ("two",) and len(pts) < 2:
        kind = guess({**d, "points": pts, "rows": rows})
    if kind in ("title", "end"):
        size = fit(title, 720, 190, 58, 28, .56)
        s.text(70, 128, 740, 200, _in(title or ("Thank you" if kind == "end" else "Title")), size, bold=1, role="title", valign="bottom")
        s.shape("rect", 75, 346, 84, 6, "@accent2")
        rest = sub or " · ".join(pts[:3])
        if rest:
            s.text(70, 364, 620, 90, _in(rest), fit(rest, 610, 84, 24, 14), role="sub", color="@muted")
    elif kind == "section":
        s.text(70, 120, 200, 110, f"{d.get('no') or i:02d}" if isinstance(d.get("no") or i, int) else "", 84, bold=1, role="title", color="@accent", valign="bottom")
        s.text(70, 234, 760, 120, _in(title), fit(title, 750, 116, 50, 26, .56), bold=1, role="title")
        rest = sub or " ".join(pts)
        if rest:
            s.text(70, 366, 640, 100, _in(rest), fit(rest, 630, 96, 22, 13), color="@muted")
    elif kind == "panel":
        s.shape("rect", 0, 0, 340, 540, "@accent")
        s.text(44, 70, 262, 330, _in(title), fit(title, 250, 320, 40, 20, .58), bold=1, role="title", color="@on", valign="middle")
        if sub:
            s.text(44, 410, 262, 80, _in(sub), fit(sub, 250, 76, 17, 11), color="@on")
        size, ul = _list(pts, 520, 400, 26)
        s.text(392, 70, 520, 400, ul, size, valign="middle")
    elif kind == "agenda":
        s.title(title or "Agenda")
        per = min(6, max(3, math.ceil(len(pts) / 2))) if len(pts) > 5 else len(pts)
        cols = math.ceil(len(pts) / per)
        cw, rh = 840 / cols, min(68, 350 / per)
        for k, p in enumerate(pts):
            x, y = 60 + cw * (k // per), 146 + rh * (k % per)
            s.shape("ellipse", x, y + 4, 40, 40, "@soft", str(k + 1), 18, "@strong")
            a, b = part(p)
            s.text(x + 54, y, cw - 66, rh - 6, (f"<b>{H.escape(a)}</b>  " if a else "") + _in(b), fit(p, cw - 70, rh - 10, 26, 12), valign="middle")
    elif kind == "cards":
        s.title(title)
        n = len(pts)
        cols = n if n <= 3 else 2 if n == 4 else 3
        lines = math.ceil(n / cols)
        gap, top, high = 18, 148, 348 if not sub else 318
        cw, ch = (840 - gap * (cols - 1)) / cols, (high - gap * (lines - 1)) / lines
        small = min(fit(part(p)[1], cw - 44, ch - (80 if part(p)[0] else 40), 24 if lines == 1 else 18, 11) for p in pts)
        big = min([fit(part(p)[0], cw - 40, 32, 26, 13, .58) for p in pts if part(p)[0]] or [20])
        need = max(_tall(part(p)[1], cw - 44, small) + (92 if part(p)[0] else 56) for p in pts)
        ch = min(ch, max(need, 190 if lines == 1 else 130))
        for k, p in enumerate(pts):
            x, y = 60 + (cw + gap) * (k % cols), top + (ch + gap) * (k // cols)
            a, b = part(p)
            s.shape("rect", x, y, cw, ch, "@soft", rad=14)
            s.shape("rect", x + 20, y + 18, 34, 5, "@accent" if k % 2 == 0 else "@accent2")
            if a:
                s.text(x + 16, y + 30, cw - 32, 34, H.escape(a), big, bold=1, role="title")
            s.text(x + 16, y + (66 if a else 32), cw - 32, ch - (74 if a else 40), _in(b), small)
        if sub:
            s.text(60, 476, 840, 30, _in(sub), fit(sub, 830, 28, 16, 11), color="@muted")
    elif kind == "steps":
        s.title(title)
        n = min(5, len(pts))
        pts = pts[:n - 1] + [" ".join(pts[n - 1:])] if len(pts) > n else pts
        gap, cw = 10, (840 - 10 * (n - 1)) / n
        small = min(fit(part(p)[1], cw - 22, 190, 22, 11) for p in pts)
        big = min([fit(part(p)[0], cw - 22, 52, 21, 12, .6) for p in pts if part(p)[0]] or [18])
        for k, p in enumerate(pts):
            x = 60 + (cw + gap) * k
            a, b = part(p)
            s.shape("pentagon" if k == 0 else "chevron", x, 158, cw + 12 if k < n - 1 else cw, 66, "@accent" if k % 2 == 0 else "@strong", str(k + 1), 26)
            if a:
                s.text(x + 6, 240, cw - 12, 56, H.escape(a), big, bold=1, role="title")
            s.text(x + 6, 300 if a else 244, cw - 12, 196 if a else 250, _in(b), small)
    elif kind == "timeline":
        s.title(title)
        n = min(6, len(pts))
        pts = pts[:n]
        cw = 840 / n
        s.shape("rect", 60, 302, 840, 4, "@line")
        small = min(fit(part(p)[1], cw * 1.3 - 18, 104, 20, 11) for p in pts)
        for k, p in enumerate(pts):
            x = 60 + cw * k
            a, b = part(p)
            up = k % 2 == 0
            s.shape("ellipse", x + 6, 293, 22, 22, "@accent" if up else "@accent2")
            s.text(x + 2, 256 if up else 318, cw - 8, 34, H.escape(a or str(k + 1)), fit(a or "1", cw - 14, 30, 22, 12, .6), bold=1, role="title", color="@strong")
            s.text(x + 2, 146 if up else 352, cw + (cw * .5 if k < n - 1 else 0) - 14, 110, _in(b), small, valign="bottom" if up else "top")
    elif kind == "two":
        s.title(title)
        half = math.ceil(len(pts) / 2)
        pair = [part(p) for p in pts[:2]] if len(pts) == 2 else None
        for k, (x, chunk) in enumerate(((60, pts[:half]), (490, pts[half:]))):
            s.shape("rect", x, 148, 410, 346, "@soft" if k == 0 else "@soft2", rad=16)
            if pair:
                a, b = pair[k]
                bits = [q.strip() for q in re.split(r"\s*;\s+", b) if q.strip()]
                s.text(x + 20, 164, 370, 44, H.escape(a or ("First", "Second")[k]), fit(a, 360, 40, 26, 15, .58), bold=1, role="title")
                size, ul = _list(bits, 370, 260, 26) if len(bits) > 1 else (fit(b, 360, 260, 26, 12), f"<p>{_in(b)}</p>")
                s.text(x + 20, 214, 370, 270, ul, size)
            else:
                size, ul = _list(chunk, 370, 310, 22)
                s.text(x + 20, 166, 370, 314, ul, size)
    elif kind == "numbers":
        s.title(title)
        got = [(number(p)[0] or str(k + 1), number(p)[1]) for k, p in enumerate(pts[:4])]
        n, gap = len(got), 20
        cw = (840 - gap * (n - 1)) / n
        big = min(fit(a, cw - 24, 92, 74, 24, .68) for a, _b in got)
        small = min(fit(b, cw - 40, 104, 20, 12) for _a, b in got)
        for k, (a, b) in enumerate(got):
            x = 60 + (cw + gap) * k
            s.shape("rect", x, 160, cw, 300, "@soft", rad=18)
            s.shape("rect", x, 160, cw, 8, "@accent" if k % 2 == 0 else "@accent2")
            s.text(x + 8, 196, cw - 16, 110, H.escape(a), big, bold=1, align="center", role="title", color="@strong", valign="middle")
            s.text(x + 18, 326, cw - 36, 120, _in(b), small, align="center")
    elif kind == "big":
        p = pts[0] if pts else title
        a, b = number(p)
        if a and title and not b.lower().startswith(title.lower()[:20]):
            s.text(60, 44, 840, 50, _in(title), fit(title, 830, 46, 26, 16), align="center", color="@muted")
        a = a.replace(" ", "\u00a0")
        s.text(60, 120, 840, 210, _in(a or p), fit(a or p, 820, 200, 160 if a else 62, 26, .62), bold=1, align="center", role="title", color="@strong" if a else "", valign="middle")
        rest = b if a else sub or (title if title != p else "")
        if rest:
            s.text(130, 350, 700, 110, _in(rest), fit(rest, 690, 100, 28, 15), align="center")
    elif kind == "quote":
        words = pts[0] if pts else title
        who = sub or (title if pts else "")
        s.text(60, 40, 160, 150, "“", 200, bold=1, role="title", color="@accent")
        s.text(120, 150, 740, 210, _in(words.strip("“”\"")), fit(words, 720, 200, 42, 20, .55), role="title", italic=1, valign="middle")
        if who:
            s.shape("rect", 125, 388, 50, 4, "@accent2")
            s.text(190, 372, 660, 40, _in(who), fit(who, 640, 36, 21, 13), color="@muted")
    elif kind == "chart":
        s.title(title)
        head, vals = rows[0], rows[1:]
        typ = d.get("chart") if d.get("chart") in CHARTS else "column" if len(vals) <= 8 else "line"
        series = [[head[j] or f"Series {j}", [_val(r[j]) or 0 if j < len(r) else 0 for r in vals]] for j in range(1, len(head))][:6]
        w = 840 if not pts else 540
        s._put({"type": "chart", "x": 60, "y": 146, "w": w, "h": 350, "chart": {"type": typ, "title": "", "cats": [r[0] for r in vals], "series": series}})
        if pts:
            size, ul = _list(pts, 260, 320, 20, 12)
            s.shape("rect", 626, 160, 4, 320, "@line")
            s.text(642, 160, 260, 320, ul, size, valign="middle")
    elif kind == "table":
        s.title(title)
        n = max(len(r) for r in rows)
        rows = [r + [""] * (n - len(r)) for r in rows]
        high = min(350 if not (sub or pts) else 300, 44 * len(rows) + 10)
        size = min(20, max(10, int(high / len(rows) * .42)), min(fit(c, 840 / n - 16, high / len(rows) * 1.5, 20, 9) for r in rows for c in r if c) if any(any(r) for r in rows) else 20)
        s._put({"type": "table", "x": 60, "y": 150, "w": 840, "h": round(high), "rows": rows, "style": {"size": size}})
        rest = sub or " · ".join(pts)
        if rest:
            s.text(60, 160 + high, 840, 50, _in(rest), fit(rest, 830, 46, 17, 11), color="@muted")
    elif kind == "picture":
        if d.get("pic"):
            s._put({"type": "image", "src": d["pic"], "x": 0, "y": 0, "w": 430, "h": 540, "fit": "cover"})
        else:
            s.shape("rect", 0, 0, 430, 540, "@soft")
            s.shape("ellipse", 175, 200, 80, 80, "@accent", "+", 44)
            s.text(60, 300, 310, 60, "Put your picture here", 18, align="center", color="@muted")
        s.text(470, 50, 440, 110, _in(title), fit(title, 430, 104, 36, 20, .56), bold=1, role="title", valign="bottom")
        s.shape("rect", 474, 170, 64, 5, "@accent2")
        if pts:
            size, ul = _list(pts, 430, 300, 24)
            s.text(470, 194, 440, 306, ul, size)
        elif sub:
            s.text(470, 194, 440, 306, _in(sub), fit(sub, 430, 290, 24, 13))
    else:
        s.title(title)
        size, ul = _list(pts, 820, 330 if not sub else 290, 32)
        if sub:
            s.text(60, 138, 840, 40, _in(sub), fit(sub, 830, 36, 20, 12), color="@muted")
        s.text(64, 184 if sub else 150, 830, 320 if sub else 350, ul, size)
    return {"id": f"s{i}", "layout": kind, "bg": "", "notes": str(d.get("notes") or "")[:5000], "els": s.els}


def deck(slides, theme="emerald", **more):
    out, before, no = [], "", 0
    for i, d in enumerate(slides, 1):
        d = dict(d)
        if d.get("kind") not in KINDS:
            d["kind"] = "title" if i == 1 and not (d.get("rows") or len(d.get("points") or []) > 2) else "end" if i == len(slides) > 3 and not d.get("rows") and len(d.get("points") or []) < 2 and re.search(r"thank|question|contact", str(d.get("title")), re.I) else guess(d, before)
        if d["kind"] == "section":
            no += 1
            d.setdefault("no", no)
        out.append(slide(d, i))
        before = out[-1]["layout"]
    return {"v": 1, "themeName": theme, "theme": {}, "size": [W, H_], "slides": out, **more}


# ─────────────────────────── from a text, and back ───────────────────────────
def read(text):
    """What a model writes → descriptions of slides:

    # Title of the slide
    kind: cards
    sub: a line under it
    - Point: words
    | Month | Sales |
    > what the speaker says"""
    out = []
    for ln in str(text).replace("\r", "").split("\n"):
        t = ln.strip()
        if not t or re.fullmatch(r"`{3,}\w*|[-*_]{3,}|[|:\-\s]+", t):
            continue
        m = re.match(r"^#{1,4}\s+(.*)", t)
        if m:
            out.append({"title": bare(re.sub(r"^(?:slide|folie)\s*\d+\s*[:.–-]?\s*", "", bare(m.group(1)), flags=re.I))[:200], "points": [], "rows": [], "notes": ""})
            continue
        if not out:
            continue
        d = out[-1]
        k = re.match(r"^\**(kind|layout|sub|subtitle|chart)\**\s*:\s*\**\s*(.*)$", t, re.I)
        if k:
            key, v = k.group(1).lower(), bare(k.group(2))
            if key in ("kind", "layout"):
                d["kind"] = v.lower().split(" ")[0].strip(".,")
            elif key == "chart":
                d["chart"], d["kind"] = v.lower().split(" ")[0], "chart"
            else:
                d["sub"] = v
        elif t.startswith(">") or re.match(r"^\**(notes?|speaker notes?)\**\s*:", t, re.I):
            d["notes"] = (d["notes"] + "\n" + bare(re.sub(r"^>\s*|^\**(notes?|speaker notes?)\**\s*:\s*", "", t, flags=re.I))).strip()
        elif t.startswith("|"):
            d["rows"].append([c.strip() for c in t.strip("|").split("|")])
        else:
            p = re.sub(r"^\[[ xX]?\]\s+", "", re.sub(r"^(?:[-*•+]|\d+[.)])\s+", "", t))
            if p:
                d["points"].append(p)
    return [d for d in out if d["title"] or d["points"] or d["rows"]][:60]


def _lines(html):
    from .html import tree
    out = []

    def walk(n):
        for k in n.kids:
            if k.tag == "li" or k.tag in ("p", "h1", "h2", "h3", "h4") and not any(x.tag in ("ul", "ol") for x in k.kids):
                t = re.sub(r"\s+", " ", k.plain()).strip()
                if t:
                    out.append(t)
            elif k.tag == "#text":
                if k.text.strip():
                    out.append(k.text.strip())
            else:
                walk(k)
    walk(tree(str(html or "")))
    return out


def words(s):
    """A slide, read back into what it says. "rest": what stands on it that words cannot carry (shapes somebody drew, a second picture …)."""
    d = {"kind": s.get("layout") if s.get("layout") in KINDS else "", "title": "", "sub": "", "points": [], "rows": [], "notes": s.get("notes") or "", "rest": 0}
    texts = [e for e in s.get("els") or [] if e.get("type") == "text" and _lines(e.get("html"))]
    kind = d["kind"]
    lead = next((e for e in texts if (e.get("style") or {}).get("role") == "title" and not re.fullmatch(r"[\d“”\"]{1,3}", _lines(e["html"])[0])), None)
    if lead is None and texts:
        lead = max(texts, key=lambda e: ((e.get("style") or {}).get("size") or 24) - (e.get("y") or 0) / 20)
    if lead is not None:
        d["title"] = " ".join(_lines(lead["html"]))
    laid = kind in ("cards", "steps", "timeline", "two", "numbers", "agenda")           # laid out here: the order they were written in
    order = [e for e in texts if e is not lead] if laid else sorted([e for e in texts if e is not lead], key=lambda e: (e.get("y") or 0, e.get("x") or 0))
    head = ""
    for e in order:
        st, ls = e.get("style") or {}, _lines(e["html"])
        one = " ".join(ls)
        if one == "“" or kind == "section" and re.fullmatch(r"\d{2}", one):
            continue
        if kind in ("cards", "steps", "timeline", "two", "numbers") and st.get("role") == "title":
            if head:
                d["points"].append(head)
            head = one
        elif kind in ("cards", "steps", "timeline", "two", "numbers") and head:
            d["points"].append(f"{head} {one}" if kind == "numbers" else f"{head}: {'; '.join(ls)}")
            head = ""
        elif kind in ("title", "end", "section", "quote") or st.get("role") == "sub" or st.get("color") == "@muted":
            d["sub"] = (d["sub"] + " " + one).strip()
        else:
            d["points"] += ls
    if head:
        d["points"].append(head)
    for e in s.get("els") or []:
        t = e.get("type")
        if t == "table" and not d["rows"]:
            d["rows"] = [[str(c) for c in r] for r in e.get("rows") or []]
        elif t == "chart" and not d["rows"]:
            c = e.get("chart") or {}
            ser = [x if isinstance(x, (list, tuple)) else [x.get("name"), x.get("values")] for x in c.get("series") or []]
            d["rows"] = [["", *[str(x[0]) for x in ser]]] + [[str(k), *[f"{x[1][i]:g}" if i < len(x[1]) and isinstance(x[1][i], (int, float)) else "" for x in ser]] for i, k in enumerate(c.get("cats") or [])]
            d["chart"] = c.get("type")
        elif t == "image" and not d.get("pic"):
            d["pic"] = e.get("src")
        elif t in ("image", "chart", "table", "qr", "live") or t == "shape" and e.get("text") and not re.fullmatch(r"\d{1,2}|\+", str(e["text"]).strip()):
            d["rest"] += 1
    return d


def _bag(s):
    out = {}
    d = words(s)
    for t in [d["title"], d["sub"], *d["points"], *[c for r in d["rows"] for c in r]]:
        for w in re.findall(r"\w+", t.replace("\u00a0", " ").lower()):
            out[w] = out.get(w, 0) + 1
    return out


def holds(old, new):
    """Does every word of the old slide stand on the new one?"""
    a, b = _bag(old), _bag(new)
    return all(b.get(w, 0) >= n for w, n in a.items())


def relay(s, kind, i=1):
    """The same words in another layout; None when something would get lost"""
    d = words(s)
    if d["rest"]:
        return None
    new = slide({**d, "kind": kind}, i)
    if new["layout"] != kind or not holds(s, new):
        return None
    return {**new, "id": s.get("id") or new["id"], **({"bg": s["bg"]} if s.get("bg") and kind not in ("panel", "picture") else {})}


def ideas(s, i=1):
    """Other ways to lay out this slide, its words unchanged → [{"kind", "name", "slide"}]"""
    d = words(s)
    n, rows = len(d["points"]), len(d["rows"])
    may = []
    if rows > 1:
        may += ["chart", "table"] if all(_val(c) is not None for r in d["rows"][1:] for c in r[1:]) else ["table"]
    if d.get("pic"):
        may.append("picture")
    if n and rows < 2 and not d.get("pic"):
        nums = sum(bool(number(p)[0]) for p in d["points"])
        may += ["numbers"] if 1 < nums == n <= 4 else []
        may += ["cards", "panel", "points"] if 2 <= n <= 6 else ["points"] if n > 6 else ["big", "quote", "section"]
        may += ["steps"] if 2 <= n <= 5 else []
        may += ["timeline"] if 3 <= n <= 6 else []
        may += ["two", "agenda", "picture"] if n >= 2 else []
    if not n and not rows and not d.get("pic"):
        may += ["title", "section", "big", "quote", "end"]
    out, seen = [], set()
    for k in may:
        if k in seen or n and k == s.get("layout"):
            continue
        seen.add(k)
        new = slide({**d, "kind": k}, i)
        if new["layout"] == k and holds(s, new):
            out.append({"kind": k, "name": LABELS[k], "slide": {**new, "id": s.get("id") or new["id"]}})
    if d.get("chart") and rows > 1:
        out += [{"kind": "chart", "name": c.capitalize(), "slide": {**slide({**d, "kind": "chart", "chart": c}, i), "id": s.get("id") or "s1"}} for c in ("bar", "line", "doughnut") if c != d["chart"]]
    return out[:9], d["rest"]


SAMPLE = {
    "section": {"title": "A new chapter", "sub": "One line on what comes next"},
    "panel": {"title": "The point of this slide", "points": ["First thing to remember", "Second thing to remember", "Third thing to remember"]},
    "cards": {"title": "Three good reasons", "points": ["First: say it in one sentence", "Second: say it in one sentence", "Third: say it in one sentence"]},
    "steps": {"title": "How it works", "points": ["Ask: what the customer needs", "Agree: on the price", "Deliver: and check it works", "Follow up: a week later"]},
    "timeline": {"title": "The plan", "points": ["January: we begin", "March: the first part is ready", "June: everybody uses it", "December: we look back"]},
    "numbers": {"title": "In numbers", "points": ["87% come back within a week", "1,240 customers a month", "14 markets"]},
    "agenda": {"title": "Today", "points": ["Where we are", "What we want", "How we get there", "Questions"]},
    "end": {"title": "Thank you", "sub": "Name · phone · email"},
}


def samples():
    """New slides to begin with, for the editor"""
    return [{"kind": k, "name": LABELS[k], "slide": slide({**v, "kind": k})} for k, v in SAMPLE.items()]
