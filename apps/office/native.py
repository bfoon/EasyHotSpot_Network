"""Slides as Hanns keeps them ↔ slides of the box.

to_box():    everything of a slide in the box's own form, so it can be edited, searched, printed and exported here. With
             keep=True every element also carries what it was in Hanns ("hn") and how it looked in the box's form at that
             moment ("was"). The page then draws it with Hanns' own code (static/office/slides-native.js).
to_native(): back again. An element that carries "hn" is that element with only what somebody changed here put into it, so
             effects, fonts, charts and everything the box has no name for stay as they were.

static/office/slides-native.js does the second half in the browser, by the same rules: change both together.
"""
import base64
import copy
import html as H
import json
import math
import re

W, H_ = 960, 540
HEX = re.compile(r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")
GRAD = re.compile(r"^(?!.*(?:url|image|var|env|element|expression)\s*\()(repeating-)?(linear|radial|conic)-gradient\([#\w\s.,%()+\-]+\)$", re.I | re.S)
PIC = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,")
FONT = re.compile(r"^[\"']?[\w \-]{1,60}[\"']?(\s*,\s*[\"']?[\w \-]{1,60}[\"']?){0,6}$")
# hanns_shapes.js, in a 100 × 100 box
SHAPES = {
    "rectangle": "M0,0 H100 V100 H0 Z", "snip_rect": "M14,0 H100 V100 H0 V14 Z", "parallelogram": "M18,0 H100 L82,100 H0 Z",
    "trapezoid": "M20,0 H80 L100,100 H0 Z", "triangle": "M50,0 L100,100 H0 Z", "right_triangle": "M0,0 V100 H100 Z",
    "diamond": "M50,0 L100,50 L50,100 L0,50 Z", "pentagon": "M50,0 L100,38 L81,100 H19 L0,38 Z",
    "hexagon": "M25,0 H75 L100,50 L75,100 H25 L0,50 Z", "octagon": "M30,0 H70 L100,30 V70 L70,100 H30 L0,70 V30 Z",
    "cross": "M35,0 H65 V35 H100 V65 H65 V100 H35 V65 H0 V35 H35 Z",
    "can": "M0,12 C0,5 22,0 50,0 C78,0 100,5 100,12 V88 C100,95 78,100 50,100 C22,100 0,95 0,88 Z",
    "arrow_right": "M0,30 H62 V8 L100,50 L62,92 V70 H0 Z", "arrow_left": "M100,30 H38 V8 L0,50 L38,92 V70 H100 Z",
    "arrow_up": "M30,100 V38 H8 L50,0 L92,38 H70 V100 Z", "arrow_down": "M30,0 V62 H8 L50,100 L92,62 H70 V0 Z",
    "arrow_lr": "M0,50 L26,10 V32 H74 V10 L100,50 L74,90 V68 H26 V90 Z", "chevron": "M0,0 H70 L100,50 L70,100 H0 L30,50 Z",
    "pentagon_arrow": "M0,0 H70 L100,50 L70,100 H0 Z", "star4": "M50,0 L62,38 L100,50 L62,62 L50,100 L38,62 L0,50 L38,38 Z",
    "star5": "M50,0 L61,35 H98 L68,57 L79,92 L50,70 L21,92 L32,57 L2,35 H39 Z",
    "star6": "M50,0 L67,25 H96 L79,50 L96,75 H67 L50,100 L33,75 H4 L21,50 L4,25 H33 Z",
    "burst": "M50,0 L59,22 L79,10 L76,33 L98,32 L84,50 L98,68 L76,67 L79,90 L59,78 L50,100 L41,78 L21,90 L24,67 L2,68 L16,50 L2,32 L24,33 L21,10 L41,22 Z",
    "callout": "M6,0 H94 A6,6 0 0 1 100,6 V64 A6,6 0 0 1 94,70 H36 L18,100 L22,70 H6 A6,6 0 0 1 0,64 V6 A6,6 0 0 1 6,0 Z",
    "cloud_callout": "M22,18 A18,18 0 0 1 54,10 A16,16 0 0 1 82,20 A15,15 0 0 1 84,50 H20 A16,16 0 0 1 22,18 Z M22,60 a7,7 0 1 0 0.1,0 M12,78 a5,5 0 1 0 0.1,0",
    "line": "M0,50 H100", "line_diagonal": "M0,100 L100,0", "bracket_left": "M30,0 H8 V100 H30", "bracket_right": "M70,0 H92 V100 H70"}
OPEN = {"line", "line_diagonal", "bracket_left", "bracket_right"}
CHARTS = {"bar": "column", "column": "column", "horizontalBar": "bar", "groupedBar": "column", "stackedBar": "column", "line": "line", "spline": "line",
          "area": "area", "pie": "pie", "donut": "doughnut", "doughnut": "doughnut", "scatter": "scatter"}
BACK = {"column": "bar", "bar": "horizontalBar", "line": "line", "area": "area", "pie": "pie", "doughnut": "donut", "scatter": "scatter"}
KEYS = ("x", "y", "w", "h", "rot", "html", "text", "style", "fill", "stroke", "sw", "src", "fit", "rows", "chart")


def num(v, d=0.0):
    try:
        f = float(v)
        return f if math.isfinite(f) else d
    except (TypeError, ValueError):
        return d


def _i(v):
    v = round(num(v), 2)
    return int(v) if v == int(v) else v


def colour(v, d=""):
    """A CSS colour → #rrggbb, #rrggbbaa, "none" or d."""
    s = str(v or "").strip().lower()
    if not s:
        return d
    if s in ("none", "transparent"):
        return "none"
    if HEX.match(s):
        return s
    m = re.fullmatch(r"#([0-9a-f])([0-9a-f])([0-9a-f])", s)
    if m:
        return "#" + "".join(c * 2 for c in m.groups())
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.]+)(%?))?\s*\)", s)
    if m:
        a = min(1, num(m.group(4), 1) / (100 if m.group(5) else 1)) if m.group(4) else 1
        if a <= 0.003:
            return "none"
        return "#" + "".join(f"{min(255, int(num(m.group(i)))):02x}" for i in (1, 2, 3)) + ("" if a > 0.995 else f"{round(a * 255):02x}")
    return {"white": "#ffffff", "black": "#000000"}.get(s, d)


def paint(v, d=""):
    """A colour, or a gradient as it is."""
    s = str(v or "").strip()
    return s if "gradient" in s and all(GRAD.match(p) or HEX.match(colour(p) or "") for p in layers(s)) else colour(s, d)


def layers(css):
    out, depth, cur = [], 0, ""
    for ch in css:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out + [cur.strip()] if cur.strip() else out


def font(v):
    s = str(v or "").strip()
    return s if FONT.match(s) else ""


# ------------------------------------------------------------------ text
def _runs(el):
    """hanns_core.js textRuns(): the parts of a text that look different, if they still fit the text."""
    runs, text = el.get("runs"), str(el.get("text") or "")
    if not isinstance(runs, list) or not runs or any(not isinstance(r, dict) or not isinstance(r.get("t"), str) for r in runs) or "".join(r["t"] for r in runs) != text:
        return [{"t": text}]
    base = el.get("runsBase") or None
    live = {k: not base or base.get(k) == el.get(k) for k in ("color", "weight", "italic", "size", "font", "ls")}
    return [{"t": r["t"], **{k: r[k] for k in live if r.get(k) is not None and live[k]}, **({"u": r["u"]} if r.get("u") is not None else {})} for r in runs]


def text_html(el):
    paras = [""]
    for r in _runs(el):
        css = []
        if colour(r.get("color")) not in ("", "none"):
            css.append(f"color:{colour(r['color'])}")
        if r.get("size") is not None:
            css.append(f"font-size:{_i(r['size'])}px")
        if r.get("weight") is not None:
            css.append(f"font-weight:{int(num(r['weight'], 400))}")
        if r.get("italic") is not None:
            css.append(f"font-style:{'italic' if r['italic'] else 'normal'}")
        if font(r.get("font")):
            css.append(f"font-family:{font(r['font'])}")
        if r.get("ls") is not None:
            css.append(f"letter-spacing:{_i(r['ls'])}px")
        for i, line in enumerate(re.split(r"\r\n|[\n\r\x0b]", r["t"])):
            if i:
                paras.append("")
            if line:
                t = H.escape(line, quote=False)
                t = f"<u>{t}</u>" if r.get("u") else t
                paras[-1] += f'<span style="{H.escape(";".join(css), quote=True)}">{t}</span>' if css else t
    return "".join(f"<p>{p or '<br>'}</p>" for p in paras)


def html_runs(html):
    """A text of the box → [{"t", "weight", "italic", "u", "color", "size", "font", "ls"}], lines divided by \\n."""
    from .html import tree
    lines = []

    def look(n, st):
        st = dict(st)
        if n.tag in ("b", "strong"):
            st["weight"] = 700
        elif n.tag in ("i", "em"):
            st["italic"] = True
        elif n.tag == "u":
            st["u"] = True
        for css, k in (("color", "color"), ("font-size", "size"), ("font-weight", "weight"), ("font-family", "font"), ("letter-spacing", "ls")):
            v = n.style(css)
            if v:
                st[k] = {"color": lambda: colour(v), "size": lambda: num(v[:-2]) * (4 / 3 if v.endswith("pt") else 1), "weight": lambda: 700 if v == "bold" else int(num(v, 400)), "font": lambda: v, "ls": lambda: num(v[:-2])}[k]()
        if n.style("font-style"):
            st["italic"] = n.style("font-style") == "italic"
        if "underline" in n.style("text-decoration"):
            st["u"] = True
        return st

    def walk(n, st, line):
        for k in n.kids:
            if k.tag == "#text":
                line.append({"t": k.text.replace("\n", " ").replace("\xa0", " "), **st})
            elif k.tag == "br":
                line.append({"t": "\n"})
            else:
                walk(k, look(k, st), line)

    def block(n, st, mark=""):
        line = [{"t": mark, **st}] if mark else []
        for k in n.kids:
            if k.tag in ("p", "div", "ul", "ol", "li", "h1", "h2", "h3", "h4", "blockquote"):
                if line:
                    lines.append(line)
                    line = []
                if k.tag in ("ul", "ol"):
                    for i, li in enumerate([x for x in k.kids if x.tag == "li"], 1):
                        block(li, look(li, st), f"{i}. " if k.tag == "ol" else "• ")
                else:
                    block(k, look(k, st), mark if not line and n.tag == "li" else "")
            elif k.tag == "#text":
                if k.text.strip() or line:
                    line.append({"t": k.text.replace("\n", " ").replace("\xa0", " "), **st})
            elif k.tag == "br":
                line.append({"t": "\n"})
            else:
                walk(k, look(k, st), line)
        if line or n.tag in ("p", "div") and not n.kids:
            lines.append(line)
    block(tree(str(html or "")), {})
    out = []
    for i, line in enumerate(lines):
        if line and line[-1]["t"] == "\n":                       # the <br> an empty line needs
            line = line[:-1]
        out += ([{"t": "\n"}] if i else []) + line
    done = []
    for r in out:
        if r["t"] == "":
            continue
        if done and {k: v for k, v in done[-1].items() if k != "t"} == {k: v for k, v in r.items() if k != "t"}:
            done[-1]["t"] += r["t"]
        else:
            done.append(dict(r))
    return done


# ------------------------------------------------------------------ Hanns → box
def _d(points, closed, corner=0, smooth=False):
    """hanns_core.js freeformPath()."""
    p = [(num(q.get("x")), num(q.get("y"))) for q in points if isinstance(q, dict)]
    n, f = len(p), lambda v: f"{round(v, 3):g}"
    if n < 2:
        return ""
    if smooth:
        def at(i):
            return p[i % n] if closed else p[max(0, min(n - 1, i))]
        d = f"M{f(p[0][0])} {f(p[0][1])}"
        for i in range(n if closed else n - 1):
            a, b, c, e = at(i - 1), at(i), at(i + 1), at(i + 2)
            d += f"C{f(b[0] + (c[0] - a[0]) / 6)} {f(b[1] + (c[1] - a[1]) / 6)},{f(c[0] - (e[0] - b[0]) / 6)} {f(c[1] - (e[1] - b[1]) / 6)},{f(c[0])} {f(c[1])}"
        return d + ("Z" if closed else "")
    r = max(0, min(1, num(corner)))
    if r <= 0.001:
        return "M" + "L".join(f"{f(x)} {f(y)}" for x, y in p) + ("Z" if closed else "")

    def dist(a, b):
        return math.hypot(b[0] - a[0], b[1] - a[1]) or 1e-6

    def lerp(a, b, t):
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
    d = ""
    for i, v in enumerate(p):
        if not closed and i in (0, n - 1):
            d += ("L" if d else "M") + f"{f(v[0])} {f(v[1])}"
            continue
        q, s = p[i - 1], p[(i + 1) % n]
        cut = min(dist(v, q), dist(v, s)) / 2 * r
        a, b = lerp(v, q, cut / dist(v, q)), lerp(v, s, cut / dist(v, s))
        d += ("L" if d else "M") + f"{f(a[0])} {f(a[1])}Q{f(v[0])} {f(v[1])},{f(b[0])} {f(b[1])}"
    return d + ("Z" if closed else "")


def _points(el):
    if isinstance(el.get("points"), list) and len(el["points"]) >= 2:
        return el["points"]
    n, k = int(max(3, min(24, num(el.get("sides"), 6)))), str(el.get("shapeKind") or "polygon")
    if k in ("star", "burst"):
        ins = max(0.1, min(0.95, num(el.get("inset"), 0.45)))
        return [{"x": 50 + 50 * (1 if i % 2 == 0 else ins) * math.cos(-math.pi / 2 + i * math.pi / n), "y": 50 + 50 * (1 if i % 2 == 0 else ins) * math.sin(-math.pi / 2 + i * math.pi / n)} for i in range(n * 2)]
    return [{"x": 50 + 50 * math.cos(-math.pi / 2 + i * 2 * math.pi / n), "y": 50 + 50 * math.sin(-math.pi / 2 + i * 2 * math.pi / n)} for i in range(n)]


def _fx(el):
    f = el.get("fx") if isinstance(el.get("fx"), dict) else {}
    out = {}
    if f.get("shadow"):
        out["sh"] = [_i(f.get("sx", 0)), _i(f.get("sy", 6)), _i(f.get("sblur", 14)), colour(f.get("scolor"), "#00000061")]
    if f.get("glow"):
        out["gl"] = [_i(f.get("gsize", 12)), colour(f.get("gcolor"), "#7dd3fc")]
    out.update({k: 1 for k, n in (("fh", "flipH"), ("fv", "flipV")) if f.get(n)})
    return out


LABEL = {"map": "Map", "video": "Video", "gallery": "Gallery", "link": "Link", "group": "Group", "focus": "Close-up", "creative_shape": "Shape", "object": "Object", "chart": "Chart", "image": "Picture", "table": "Table"}


def element(el, media, keep):
    """One element of Hanns → one of the box, or None."""
    typ = str(el.get("type") or "").lower()
    out = {"x": _i(el.get("x")), "y": _i(el.get("y")), "w": max(1, _i(el.get("w", 100))), "h": max(1, _i(el.get("h", 40)))}
    if num(el.get("rot")):
        out["rot"] = _i(num(el["rot"]) % 360)
    if _fx(el):
        out["fx"] = _fx(el)
    if el.get("opacity") is not None and num(el["opacity"], 1) < 0.995:
        out["op"] = _i(max(0, num(el["opacity"], 1)))
    if typ == "text":
        w = int(num(el.get("weight"), 500))
        st = {"size": _i(el.get("size", 24)), "color": colour(el.get("color"), "#16140f"), "lh": _i(el.get("lh", 1.15)), "weight": w, "pad": "em"}
        st.update({k: v for k, v in {"bold": 1 if w >= 600 else 0, "italic": 1 if el.get("italic") else 0, "u": 1 if el.get("underline") else 0, "ls": _i(el.get("ls")), "font": font(el.get("font")),
                                     "align": el["align"] if el.get("align") in ("center", "right") else "", "valign": el["valign"] if el.get("valign") in ("middle", "bottom") else "",
                                     "bg": paint(el.get("fill")) if paint(el.get("fill")) != "none" else ""}.items() if v})
        return {"type": "text", **out, "html": text_html(el), "style": st}
    if typ in ("rect", "rectangle", "ellipse", "line", "shape", "freeform"):
        sw = num(el.get("strokeW")) if colour(el.get("stroke"), "none") != "none" else 0
        out.update(type="shape", fill=paint(el.get("fill"), "none"), stroke=colour(el.get("stroke"), "none") if sw else "none", sw=_i(sw))
        if el.get("dashed") or num(el.get("dash")) > 0:
            out["dash"] = 1
        if typ == "line":
            return {**out, "shape": "bar", "stroke": "none", "sw": 0}
        if typ == "shape":
            key = el.get("shape") if el.get("shape") in SHAPES or el.get("shape") in ("ellipse", "round_rect") else "rectangle"
            out["shape"] = {"rectangle": "rect", "ellipse": "ellipse", "round_rect": "rect"}.get(key, "path")
            if key == "round_rect":
                out["rad"] = _i(max(0, min(50, num(el.get("radius"), 12))) / 100 * min(out["w"], out["h"]))
            if out["shape"] == "path":
                out["d"] = SHAPES[key]
            if key in OPEN:
                out["fill"] = "none"
            if el.get("text"):
                out.update(text=str(el["text"])[:2000], style={"size": _i(el.get("textSize", 20)), "color": colour(el.get("textColor"), "#ffffff")})
            return out
        if typ == "freeform":
            shut = el.get("closed") is not False
            out.update(shape="path", d=_d(_points(el), shut, el.get("corner"), bool(el.get("smooth"))))
            mode, a, b = el.get("fillMode") or "solid", colour(el.get("fill"), "#e8482b"), colour(el.get("fill2"), "#f2c14e")
            out["fill"] = "none" if mode == "none" or not shut else f"linear-gradient({_i(el.get('gradAngle', 135))}deg, {a} 0%, {b} 100%)" if mode == "linear" else f"radial-gradient(circle, {a} 0%, {b} 100%)" if mode == "radial" else a
            return out if out["d"] else None
        out["shape"] = "ellipse" if typ == "ellipse" else "rect"
        if typ != "ellipse" and num(el.get("radius")):
            out["rad"] = _i(min(num(el["radius"]), out["w"] / 2, out["h"] / 2))
        return out
    if typ == "image":
        src = media.get(el.get("src")) or el.get("src") or ""
        if PIC.match(src):
            fit = str(el.get("fit") or "cover")
            out.update(type="image", src=src, fit=fit if fit in ("contain", "cover") else "fill")
            if num(el.get("radius")):
                out["rad"] = _i(el["radius"])
            return out
        if not keep:
            return None
    if typ == "table":
        src = el.get("tableData") if isinstance(el.get("tableData"), list) and el.get("tableData") else [["Item", "Value"]]
        rows = [[str("" if v is None else v)[:500] for v in r] if isinstance(r, list) else [] for r in src][:60]
        n = min(24, max(len(r) for r in rows) or 1)
        rows = [(r + [""] * n)[:n] for r in rows]
        look = {"hbg": colour(el.get("headerColor") or el.get("accent"), "#1d4e89"), "hc": colour(el.get("headerTextColor"), "#ffffff"), "c": colour(el.get("textColor"), "#16140f"), "head": 0 if el.get("header") is False else 1,
                "alt": colour(el.get("rowAltColor"), "") if el.get("striped") is not False else "", "line": colour(el.get("borderColor"), "#16140f1f")}
        cs = el.get("cellStyles")
        if isinstance(cs, list) and len(cs) == len(rows):
            look["cells"] = [[{k: v for k, v in {"bg": colour(c.get("bg")), "c": colour(c.get("color")), "b": None if c.get("bold") is None else int(bool(c["bold"])), "a": c.get("align") if c.get("align") in ("center", "right") else ""}.items() if v not in ("", None)} if isinstance(c, dict) else {} for c in (r if isinstance(r, list) else [])] for r in cs]
        out.update(type="table", rows=rows, look=look, style={"size": _i(el.get("size", 18)), **({"font": font(el.get("font"))} if font(el.get("font")) else {})})
        return out
    if typ == "chart" and (el.get("chartKind") or el.get("chartType") or "bar") in CHARTS or typ == "chart" and not keep:
        kind = str(el.get("chartKind") or el.get("chartType") or "bar")
        data = [r for r in el.get("chartData") or [] if isinstance(r, dict)][:200]
        cats = [str(r.get("label") if r.get("label") is not None else i + 1)[:80] for i, r in enumerate(data)]
        many = max([len(r.get("series") or []) for r in data if isinstance(r.get("series"), list)] or [0]) if kind in ("groupedBar", "stackedBar", "line", "area", "spline") else 0
        names = el.get("seriesNames") if isinstance(el.get("seriesNames"), list) else []
        series = [[str(names[j] if j < len(names) else f"Series {j + 1}")[:60], [num((r.get("series") or [])[j]) if j < len(r.get("series") or []) else 0 for r in data]] for j in range(min(many, 8))] if many > 1 else [[str(names[0] if len(names) == 1 else el.get("title") or "Values")[:60], [num(r.get("value")) for r in data]]]
        pal = [c for c in (colour(x) for x in (el.get("palette") if isinstance(el.get("palette"), list) else [])) if HEX.match(c or "")]
        accent = colour(el.get("accent"))
        out.update(type="chart", chart={"type": CHARTS.get(kind, "column"), "title": str(el.get("title") or "")[:200] if el.get("showTitle") is not False else "", "cats": cats, "series": series,
                                        **({"stacked": 1} if kind == "stackedBar" else {}), **({"colors": pal[:12] or [accent]} if pal or HEX.match(accent or "") else {})})
        return out
    if typ == "link" and not keep:
        return {**out, "type": "shape", "shape": "rect", "rad": _i(min(18, out["h"] / 2)), "fill": colour(el.get("bg"), "#2563eb"), "stroke": "none", "sw": 0, "text": str(el.get("label") or el.get("url") or "")[:200], "style": {"size": 20, "color": "#ffffff", "bold": 1}}
    if not keep:
        return element({**el, "type": "text"}, media, keep) if el.get("text") else None
    name = str(el.get("title") or el.get("label") or el.get("statTitle") or el.get("name") or "").strip()
    kind = str(el.get("objectType") or "").replace("_", " ").strip().capitalize() or LABEL.get(typ, typ.capitalize() or "Object")
    raw = json.dumps(el, ensure_ascii=False)
    return {**out, "type": "live", "label": f"{kind}: {name}"[:120] if name and name.lower() != kind.lower() else kind[:120], "media": {k: v for k, v in media.items() if k in raw}}


def to_box(slides, media=None, keep=False, player="", title=""):
    """→ the content of an .ehslides file"""
    media, out = media or {}, []
    for i, s in enumerate(slides, 1):
        bg = str(s.get("bg") or "#ffffff")
        m = re.search(r"url\(\s*[\"']?([^\"')]+)[\"']?\s*\)", bg)
        sl = {"id": f"s{i}", "layout": "content", "bg": "" if m else paint(bg, "#ffffff"), "notes": str(s.get("notes") or "")[:5000], "els": []}
        if sl["bg"] == "none":
            sl["bg"] = "#ffffff"
        if m:
            pic = media.get(m.group(1)) or m.group(1)
            if PIC.match(pic):
                sl["bgi"] = pic
        for n, el in enumerate(s.get("els") or [], 1):
            if not isinstance(el, dict):
                continue
            e = element(el, media, keep)
            if e is None:
                continue
            e = {"id": f"e{n}", **e}
            if keep:
                e["hn"] = el
            sl["els"].append(e)
        _title(sl["els"])
        if keep:
            sl["hn"] = {k: v for k, v in s.items() if k not in ("els", "notes")}
        out.append(sl)
    c = {"v": 1, "themeName": "emerald", "theme": {}, "size": [W, H_], "slides": out or [{"id": "s1", "layout": "blank", "bg": "#ffffff", "notes": "", "els": []}]}
    if keep:
        from .views import clean
        c["hanns"] = {"player": str(player)[:40]}
        clean("slides", c)
        for s in c["slides"]:                                    # how it looks now: what differs from it later is a change
            s["was"] = {"bg": s.get("bg")}
            for e in s["els"]:
                e["was"] = {**{k: copy.deepcopy(e[k]) for k in KEYS if k in e and k != "src"}, **({"src": short(e["src"])} if e.get("src") else {})}
    return c


def short(src):
    """Enough of a picture to see that it is another one."""
    return f"{len(src)}:{src[-24:]}"


def _title(els):
    """Which text is the heading of the slide: the largest in the upper two thirds. (For search, the outline and Easy.)"""
    texts = [e for e in els if e["type"] == "text" and e["y"] < H_ * 0.66 and re.sub(r"<[^>]+>", "", e["html"]).strip(" 0123456789.%•\n")]
    if texts:
        best = max(texts, key=lambda e: (num(e["style"].get("size")), -e["y"]))
        if num(best["style"].get("size")) >= 20:
            best["style"]["role"] = "title"


# ------------------------------------------------------------------ box → Hanns
def _css_font(st):
    return st.get("font") or '"Inter",sans-serif'


def _put_text(n, html, st):
    runs = html_runs(html)
    n["text"] = "".join(r["t"] for r in runs)
    base = {"color": n.get("color"), "size": n.get("size"), "weight": n.get("weight"), "italic": bool(n.get("italic")), "font": n.get("font"), "ls": n.get("ls", 0)}
    for k in ("runs", "runsBase"):
        n.pop(k, None)
    own = [{"t": r["t"], **{k: v for k, v in r.items() if k != "t" and v not in (None, "") and v != base.get(k, False)}} for r in runs]
    if any(len(r) > 1 for r in own):
        n["runs"], n["runsBase"] = own, {k: n.get(k) for k in base}


def _style_text(n, st, was):
    for k, to, f in (("size", "size", lambda v: num(v, 24)), ("color", "color", lambda v: v or "#0f172a"), ("italic", "italic", bool), ("u", "underline", bool), ("align", "align", lambda v: v or "left"),
                     ("valign", "valign", lambda v: v or "top"), ("lh", "lh", lambda v: num(v, 1.2)), ("ls", "ls", num), ("font", "font", lambda v: v or '"Inter",sans-serif'), ("bg", "fill", lambda v: v or "none")):
        if st.get(k) != was.get(k):
            n[to] = f(st.get(k))
    if bool(st.get("bold")) != bool(was.get("bold")):
        n["weight"] = 700 if st.get("bold") else 400


def _chart(n, ch):
    series = [(s[0], s[1]) if isinstance(s, (list, tuple)) else (s.get("name"), s.get("values")) for s in ch.get("series") or []] or [("", [])]
    kind = BACK.get(ch.get("type"), "bar")
    if kind == "bar" and len(series) > 1:
        kind = "stackedBar" if ch.get("stacked") else "groupedBar"
    n.update(chartKind=kind, chartType=kind, title=ch.get("title") or "", showTitle=bool(ch.get("title")), seriesNames=[str(a or "") for a, _b in series], showLegend=len(series) > 1)
    n["chartData"] = [{"label": str(c), "value": num(series[0][1][i] if i < len(series[0][1]) else 0), **({"series": [num(v[i] if i < len(v) else 0) for _a, v in series]} if len(series) > 1 else {})} for i, c in enumerate(ch.get("cats") or [])]
    if ch.get("colors"):
        n["palette"] = ch["colors"]


def element_back(e, theme):
    st, typ, hn = e.get("style") or {}, e.get("type"), e.get("hn")
    fill = e.get("fill") or theme["accent"]
    if isinstance(hn, dict):
        n, was = copy.deepcopy(hn), e.get("was") or {}
        ws = was.get("style") or {}
        if any(e.get(k) != was.get(k) for k in ("w", "h")) and isinstance(n.get("children"), list) and was.get("w") and was.get("h"):
            kx, ky = num(e["w"]) / num(was["w"], 1), num(e["h"]) / num(was["h"], 1)
            for c in n["children"]:
                if isinstance(c, dict):
                    c.update(x=_i(num(c.get("x")) * kx), w=_i(num(c.get("w")) * kx), y=_i(num(c.get("y")) * ky), h=_i(num(c.get("h")) * ky))
                    if c.get("size"):
                        c["size"] = _i(num(c["size"]) * min(kx, ky))
        for k in ("x", "y", "w", "h"):
            if e.get(k) != was.get(k):
                n[k] = e.get(k)
        if num(e.get("rot")) != num(was.get("rot")):
            n["rot"] = num(e.get("rot"))
        if typ == "text":
            _style_text(n, st, ws)
            if e.get("html") != was.get("html"):
                _put_text(n, e.get("html"), st)
        elif typ == "shape":
            if e.get("fill") != was.get("fill"):
                n["fill"] = fill
                if n.get("type") == "freeform":
                    n["fillMode"] = "none" if fill == "none" else "solid"
            if e.get("stroke") != was.get("stroke") or e.get("sw") != was.get("sw"):
                n["stroke"], n["strokeW"] = e.get("stroke") or "none", num(e.get("sw"))
            if e.get("text") != was.get("text"):
                n["text"] = e.get("text") or ""
            if st.get("size") != ws.get("size"):
                n["textSize"] = num(st.get("size"), 20)
        elif typ == "image":
            if short(e.get("src") or "") != was.get("src"):
                n["src"] = e.get("src")
            if e.get("fit") != was.get("fit"):
                n["fit"] = e.get("fit") or "contain"
        elif typ == "table":
            if e.get("rows") != was.get("rows"):
                n["tableData"], n["rows"], n["cols"] = e["rows"], len(e["rows"]), max([len(r) for r in e["rows"]] or [1])
            if st.get("size") != ws.get("size"):
                n["size"] = num(st.get("size"), 18)
        elif typ == "chart" and e.get("chart") != was.get("chart"):
            _chart(n, e.get("chart") or {})
        return n
    n = {"id": "box_" + str(e.get("id") or ""), "x": num(e.get("x")), "y": num(e.get("y")), "w": num(e.get("w"), 100), "h": num(e.get("h"), 40), "rot": num(e.get("rot")), "anim": "fade", "animDelay": 0}
    if typ == "text":
        n.update(type="text", font=_css_font(st), size=num(st.get("size"), 24), weight=700 if st.get("bold") else 400, italic=bool(st.get("italic")), color=st.get("color") or (theme["title"] if st.get("role") == "title" else theme["fg"]),
                 align=st.get("align") or "left", valign=st.get("valign") or "top", lh=num(st.get("lh"), 1.08 if st.get("role") == "title" else 1.2), ls=num(st.get("ls")), fill=st.get("bg") or "none")
        _put_text(n, e.get("html"), st)
    elif typ == "shape" and e.get("shape") == "line":
        ln, t = math.hypot(n["w"], n["h"]), max(1, num(e.get("sw"), 3) or 3)
        n.update(type="line", x=n["x"] + n["w"] / 2 - ln / 2, y=n["y"] + n["h"] / 2 - t / 2, rot=n["rot"] + math.degrees(math.atan2(n["h"], n["w"])), w=ln, h=t, fill=e.get("stroke") or e.get("fill") or theme["fg"])
    elif typ == "shape":
        n.update(type="shape", shape={"rect": "rectangle", "round": "round_rect", "ellipse": "ellipse", "triangle": "triangle", "arrow": "arrow_right", "star": "star5"}.get(e.get("shape"), "rectangle"), fill=fill, stroke=e.get("stroke") or "none",
                 strokeW=num(e.get("sw")), dashed=bool(e.get("dash")), radius=18, opacity=1, text=e.get("text") or "", textColor=st.get("color") or "#ffffff", textSize=num(st.get("size"), 20))
    elif typ == "image":
        n.update(type="image", src=e.get("src"), fit=e.get("fit") or "contain", radius=num(e.get("rad")))
    elif typ == "qr":
        from .deck import qr_png
        n.update(type="image", fit="contain", radius=0, src="data:image/png;base64," + base64.b64encode(qr_png(e.get("text"))).decode())
    elif typ == "table":
        rows = e.get("rows") or [[""]]
        n.update(type="table", tableData=rows, rows=len(rows), cols=max(len(r) for r in rows), header=True, striped=True, headerPlain=True, theme="clean", accent=theme["accent"], headerColor=theme["accent"], textColor=theme["fg"], font='"Inter",sans-serif', size=num(st.get("size"), 16))
    elif typ == "chart":
        n.update(type="chart", renderEngine="svg", accent=theme["accent"], palette=[theme["accent"], theme["accent2"], "#2563eb", "#7c3aed", "#0891b2", "#db2777"], showValues=True, showLabels=True)
        _chart(n, e.get("chart") or {})
    else:
        return None
    return n


def to_native(content):
    """The slides for Hanns."""
    from .looks import dressed, theme_of
    t, content, out = theme_of(content), dressed(content), []
    for s in content.get("slides") or []:
        n = copy.deepcopy(s["hn"]) if isinstance(s.get("hn"), dict) else {"bgSize": None, "bgFx": "none", "transition": "fade"}
        if not isinstance(s.get("hn"), dict) or s.get("bg") != (s.get("was") or {}).get("bg"):
            n["bg"], n["bgSize"] = s.get("bg") or t["bg"], None
        n["notes"] = s.get("notes") or ""
        n["els"], seen = [], set()
        for e in s.get("els") or []:
            x = element_back(e, t) if isinstance(e, dict) else None
            if x:
                if x.get("id") in seen:                          # a copy of an element of Hanns
                    x["id"] = f"box_{e.get('id')}"
                seen.add(x.get("id"))
                n["els"].append(x)
        out.append(n)
    return out
