"""Presentations (Slides): out to PDF and PowerPoint, in from PowerPoint and OpenDocument.

A slide is 960 × 540 units (16:9); one unit is one point in the PDF and 12 700 EMU in PowerPoint. Elements: text
(a little HTML), shape (rect, round, ellipse, triangle, arrow, star, line), image, chart, table, qr.
"""
import base64
import html as H
import io
import logging
import math
import re
import zipfile
import xml.etree.ElementTree as ET

from .draw import ends, gradient, outline
from .looks import dressed, ink, theme_of
from .native import HEX, html_runs

W, H_ = 960, 540
EMU = 12700

def _hex(v, default):
    """#rrggbb of a colour; of a gradient its middle; without its transparency."""
    v = str(v or "")
    if "gradient" in v:
        g = gradient(v)
        v = g[2][len(g[2]) // 2][1] if g else ""
    return v[:7] if HEX.match(v) else default


def blank_deck():
    return {"v": 1, "themeName": "emerald", "theme": {}, "size": [W, H_], "slides": [title_slide("Title", "Subtitle")]}


def title_slide(title, sub, sid="s1"):
    return {"id": sid, "layout": "title", "bg": "", "notes": "", "els": [
        {"id": "t1", "type": "text", "x": 80, "y": 170, "w": 800, "h": 110, "html": f"<p>{H.escape(title)}</p>",
         "style": {"size": 54, "bold": 1, "align": "center", "role": "title"}},
        {"id": "t2", "type": "text", "x": 80, "y": 300, "w": 800, "h": 60, "html": f"<p>{H.escape(sub)}</p>",
         "style": {"size": 24, "align": "center", "role": "sub"}}]}


def _num(v, d=0.0):
    try:
        f = float(v)
        return f if math.isfinite(f) else d
    except (TypeError, ValueError):
        return d


def _image_bytes(src):
    from .html import _image_bytes as ib
    return ib(src or "")


# ─────────────────────────── charts as pictures (Pillow) ───────────────────────────
PAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def chart_png(ch, w, h, fg="#1f2937"):
    """A chart drawn as a PNG (for PowerPoint, which wants a picture or a whole chart part)."""
    from PIL import Image, ImageDraw, ImageFont
    S = 2
    PAL = ch.get("colors") or globals()["PAL"]
    W2, H2 = max(60, int(w * S)), max(40, int(h * S))
    im = Image.new("RGBA", (W2, H2), (255, 255, 255, 0))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 11 * S)
        bold = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 13 * S)
    except OSError:
        font = bold = ImageFont.load_default()
    cats = [str(c) for c in (ch.get("cats") or [])][:40]
    series = [(str(s[0]), [_num(x) for x in s[1]]) for s in (ch.get("series") or []) if isinstance(s, (list, tuple)) and len(s) == 2][:8]
    top = 0
    if ch.get("title"):
        d.text((W2 / 2, 6 * S), str(ch["title"])[:60], fill=fg, font=bold, anchor="mt")
        top = 26 * S
    if not series or not cats:
        return _png(im)
    kind = ch.get("type", "column")
    if kind in ("pie", "doughnut"):
        vals = [max(0, x) for x in series[0][1][:len(cats)]]
        tot = sum(vals) or 1
        r = min(W2 * 0.55, H2 - top - 10 * S) / 2
        cx, cy = r + 10 * S, top + (H2 - top) / 2
        a = -90.0
        for i, v in enumerate(vals):
            sweep = 360 * v / tot
            d.pieslice([cx - r, cy - r, cx + r, cy + r], a, a + sweep, fill=PAL[i % len(PAL)], outline="white", width=S)
            a += sweep
        if kind == "doughnut":
            d.ellipse([cx - r / 2, cy - r / 2, cx + r / 2, cy + r / 2], fill="white")
        lx = cx + r + 16 * S
        for i, c in enumerate(cats[:12]):
            y = top + 8 * S + i * 18 * S
            d.rectangle([lx, y, lx + 10 * S, y + 10 * S], fill=PAL[i % len(PAL)])
            d.text((lx + 14 * S, y - 1 * S), f"{c} · {vals[i]:g}"[:30] if i < len(vals) else c, fill=fg, font=font)
        return _png(im)
    left, bottom, right = 44 * S, H2 - 28 * S, W2 - 10 * S
    allv = [x for _n, s in series for x in s] or [0]
    lo, hi = min(0, min(allv)), max(allv) or 1
    if hi == lo:
        hi = lo + 1
    span = hi - lo

    def y(v):
        return bottom - (v - lo) / span * (bottom - top - 6 * S)
    for k in range(5):
        v = lo + span * k / 4
        yy = y(v)
        d.line([left, yy, right, yy], fill="#e5e7eb", width=S)
        d.text((left - 4 * S, yy), f"{v:,.0f}" if abs(span) >= 10 else f"{v:.2g}", fill="#6b7280", font=font, anchor="rm")
    n = len(cats)
    slot = (right - left) / max(1, n)
    if kind in ("line", "area"):
        for si, (_name, vals) in enumerate(series):
            pts = [(left + slot * (i + 0.5), y(vals[i] if i < len(vals) else 0)) for i in range(n)]
            if kind == "area" and len(pts) > 1:
                d.polygon(pts + [(pts[-1][0], y(max(lo, 0))), (pts[0][0], y(max(lo, 0)))], fill=PAL[si % len(PAL)] + "55")
            d.line(pts, fill=PAL[si % len(PAL)], width=3 * S, joint="curve")
            for p in pts:
                d.ellipse([p[0] - 3 * S, p[1] - 3 * S, p[0] + 3 * S, p[1] + 3 * S], fill=PAL[si % len(PAL)])
    else:
        bw = slot * 0.75 / max(1, len(series))
        for si, (_name, vals) in enumerate(series):
            for i in range(n):
                v = vals[i] if i < len(vals) else 0
                x0 = left + slot * i + slot * 0.125 + bw * si
                d.rectangle([x0, min(y(v), y(max(lo, 0))), x0 + bw - S, max(y(v), y(max(lo, 0)))], fill=PAL[si % len(PAL)])
    step = max(1, n // 12)
    for i in range(0, n, step):
        d.text((left + slot * (i + 0.5), bottom + 4 * S), cats[i][:10], fill="#6b7280", font=font, anchor="mt")
    if len(series) > 1:
        x = left
        for si, (name, _v) in enumerate(series):
            d.rectangle([x, H2 - 11 * S, x + 9 * S, H2 - 2 * S], fill=PAL[si % len(PAL)])
            d.text((x + 12 * S, H2 - 12 * S), name[:16], fill=fg, font=font)
            x += (len(name[:16]) * 7 + 30) * S
    return _png(im)


def _png(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def qr_png(text):
    import qrcode
    b = io.BytesIO()
    qrcode.make(str(text or " ")[:600], border=1, box_size=10).save(b, "PNG")
    return b.getvalue()


# ─────────────────────────── PDF ───────────────────────────
def _path(c, ops, x, y, w, h):
    """An outline in a 100 × 100 box as a path of the PDF (which counts from the bottom)."""
    p = c.beginPath()

    def at(a, b):
        return x + a * w / 100, y + h - b * h / 100
    for op in ops:
        if op[0] == "M":
            p.moveTo(*at(*op[1:]))
        elif op[0] == "L":
            p.lineTo(*at(*op[1:]))
        elif op[0] == "C":
            p.curveTo(*at(*op[1:3]), *at(*op[3:5]), *at(*op[5:7]))
        else:
            p.close()
    return p


def _box_path(c, x, y, w, h, rad=0):
    p = c.beginPath()
    if rad > 0:
        p.roundRect(x, y, w, h, min(rad, w / 2, h / 2))
    else:
        p.rect(x, y, w, h)
    return p


def _ink(v, default="#000000"):
    from reportlab.lib import colors
    v = str(v or "")
    return colors.HexColor(v if HEX.match(v) else default, hasAlpha=len(v) == 9)


def _fill_path(c, path, fill, x, y, w, h, stroke=None, sw=0, dash=False):
    """Fill (a colour, a gradient or "none") and outline."""
    g = gradient(fill)
    if g:
        c.saveState()
        c.clipPath(path, stroke=0, fill=0)
        cols, pos = [_ink(k[:7]) for _p, k in g[2]], [q for q, _k in g[2]]
        if g[0] == "radial":
            c.radialGradient(x + w / 2, y + h / 2, max(1, math.hypot(w, h) / 2), cols, pos, extend=True)
        else:
            x0, y0, x1, y1 = ends(g[1], x, 0, w, h)
            c.linearGradient(x0, y + h - y0, x1, y + h - y1, cols, pos, extend=True)
        c.restoreState()
    elif fill != "none":
        c.setFillColor(_ink(fill))
        c.drawPath(path, stroke=0, fill=1)
    if sw > 0 and stroke and stroke != "none":
        c.setStrokeColor(_ink(stroke))
        c.setLineWidth(sw)
        if dash:
            c.setDash(sw * 2.5, sw * 2)
        c.drawPath(path, stroke=1, fill=0)
        c.setDash()


def _pdf_text(c, html, st, color, F, x, y, w, h):
    """A text in its box; what is too long runs out at the bottom, as on the screen."""
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph
    size = max(1, _num(st.get("size"), 24))
    pad_x, pad_y = (size * 0.15, size * 0.1) if st.get("pad") == "em" else (4, 2)
    lead = size * (_num(st.get("lh")) or 1.2)
    from . import fonts
    F = fonts.faces(st.get("font"), F) if st.get("font") else F
    ps = ParagraphStyle("p", fontName=F["b"] if st.get("bold") else F["i"] if st.get("italic") else F["n"], fontSize=size, leading=lead, textColor=_ink(color), splitLongWords=1,
                        alignment={"center": TA_CENTER, "right": TA_RIGHT}.get(st.get("align"), TA_LEFT))
    lines, cur = [], []
    for run in html_runs(html):
        for i, t in enumerate(run["t"].split("\n")):
            if i:
                lines.append(cur)
                cur = []
            if t:
                cur.append({**run, "t": t})
    out = []
    for line in [*lines, cur]:
        big, txt = size, ""
        for run in line:
            own = fonts.family(run["font"]) if run.get("font") else None
            t = fonts.spell(run["t"], own["n"] if own else ps.fontName)
            t = re.sub(" {2,}", lambda m: "&nbsp;" * len(m.group(0)), t)
            at = (f' face="{own["n"]}"' if own else "") + (f' color="{run["color"][:7]}"' if HEX.match(str(run.get("color") or "")) else "") + (f' size="{_num(run["size"], size):g}"' if run.get("size") else "")
            big = max(big, _num(run.get("size"), 0))
            t = f"<font{at}>{t}</font>" if at else t
            t = f"<b>{t}</b>" if _num(run.get("weight")) >= 600 and not st.get("bold") else t
            t = f"<i>{t}</i>" if run.get("italic") and not st.get("italic") else t
            txt += f"<u>{t}</u>" if run.get("u") or st.get("u") else t
        first = line[0]["t"][:3] if line else ""
        hang = size * 0.9 if first.startswith("• ") else 0
        q = Paragraph(txt or "&nbsp;", ParagraphStyle("q", parent=ps, leading=max(lead, big * lead / size), leftIndent=hang, firstLineIndent=-hang))
        out.append((q, q.wrap(max(8, w - 2 * pad_x), 10000)[1]))
    tall = sum(k for _q, k in out)
    top = y + h - pad_y
    if st.get("valign") == "middle":
        top = y + h / 2 + tall / 2
    elif st.get("valign") == "bottom":
        top = y + pad_y + tall
    for q, k in out:
        top -= k
        q.drawOn(c, x + pad_x, top)


def _pdf_image(c, data, fit, x, y, w, h, rad=0):
    from reportlab.lib.utils import ImageReader
    try:
        ir = ImageReader(io.BytesIO(data))
        iw, ih = ir.getSize()
        c.saveState()
        if rad or fit == "cover":
            c.clipPath(_box_path(c, x, y, w, h, rad), stroke=0, fill=0)
        if fit == "fill":
            c.drawImage(ir, x, y, w, h, mask="auto")
        else:
            k = (max if fit == "cover" else min)(w / iw, h / ih)
            c.drawImage(ir, x + (w - iw * k) / 2, y + (h - ih * k) / 2, iw * k, ih * k, mask="auto")
        c.restoreState()
    except Exception:                    # noqa: BLE001 — a picture that is not one
        pass


def look_of(e, t):
    """The colours of a table: its own, or the theme's."""
    k = e.get("look") if isinstance(e.get("look"), dict) else {}
    rows = [[str(v)[:500] for v in r][:24] for r in (e.get("rows") or [])][:60]
    n = max([len(r) for r in rows] or [0])
    rows = [r + [""] * (n - len(r)) for r in rows]
    own = k.get("cells") if isinstance(k.get("cells"), list) and len(k["cells"]) == len(rows) else None
    head = k.get("head", 1)
    out = []
    for i, r in enumerate(rows):
        line = []
        for j, v in enumerate(r):
            c = own[i][j] if own and len(own[i]) == n else {}
            first = head and i == 0
            line.append({"t": v, "bg": c.get("bg") or (k.get("hbg") or t["accent"] if first else k.get("alt") if k.get("alt") and i % 2 == 0 else "none"),
                         "c": c.get("c") or (k.get("hc") or ink("@on", t) if first else k.get("c") or t["fg"]), "b": c.get("b", 1 if first else 0), "a": c.get("a") or "left"})
        out.append(line)
    return out, k.get("line") or "#cbd5e1"


def to_pdf(content, title=""):
    from reportlab.pdfgen import canvas
    from .html import _fonts
    t, content = theme_of(content), dressed(content)
    slides = content.get("slides") or []
    every = " ".join(str(e.get("html") or e.get("text") or e.get("rows") or e.get("label") or "") for s in slides for e in s.get("els") or [])
    F = _fonts(bool(re.search(r"[^\x00-\xff•–—‘’“”…™€]", H.unescape(re.sub(r"<[^>]+>", "", every)))))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H_))
    c.setTitle(title or "Presentation")
    c.setAuthor("EasyOffice")
    for s in slides or [{"els": []}]:
        _fill_path(c, _box_path(c, 0, 0, W, H_), s.get("bg") or t["bg"], 0, 0, W, H_)
        if s.get("bgi"):
            _pdf_image(c, _image_bytes(s["bgi"]) or b"", "cover", 0, 0, W, H_)
        for e in s.get("els") or []:
            x, y, w, h = (_num(e.get(k)) for k in ("x", "y", "w", "h"))
            if w <= 0 or h <= 0:
                continue
            py = H_ - y - h                              # PDF counts from the bottom
            typ, st = e.get("type"), e.get("style") or {}
            c.saveState()
            if _num(e.get("op"), 1) < 1:
                c.setFillAlpha(max(0, _num(e["op"], 1)))
                c.setStrokeAlpha(max(0, _num(e["op"], 1)))
            if _num(e.get("rot")):
                c.translate(x + w / 2, py + h / 2)
                c.rotate(-_num(e.get("rot")))
                c.translate(-(x + w / 2), -(py + h / 2))
            fx = e.get("fx") or {}
            if (fx.get("fh") or fx.get("fv")) and typ != "text":
                c.translate(x + w / 2, py + h / 2)
                c.scale(-1 if fx.get("fh") else 1, -1 if fx.get("fv") else 1)
                c.translate(-(x + w / 2), -(py + h / 2))
            if typ == "shape":
                _pdf_shape(c, e, x, py, w, h, t)
                if e.get("text"):
                    _pdf_text(c, "<p>" + H.escape(str(e["text"])) + "</p>", {"size": 20, "align": "center", "valign": "middle", "lh": 1.15, **st}, st.get("color") or "#ffffff", F, x, py, w, h)
            elif typ == "text":
                if st.get("bg"):
                    _fill_path(c, _box_path(c, x, py, w, h), st["bg"], x, py, w, h)
                _pdf_text(c, e.get("html"), st, st.get("color") or (t["title"] if st.get("role") == "title" else t["fg"]), F, x, py, w, h)
            elif typ in ("image", "qr"):
                data = qr_png(e.get("text")) if typ == "qr" else _image_bytes(e.get("src"))
                if data:
                    _pdf_image(c, data, e.get("fit") or "contain", x, py, w, h, _num(e.get("rad")))
            elif typ == "chart":
                _pdf_image(c, chart_png(e.get("chart") or {}, w, h, t["fg"] if _dark(t["fg"]) != _dark(s.get("bg") or t["bg"]) else "#e2e8f0" if _dark(s.get("bg") or t["bg"]) else "#1f2937"), "fill", x, py, w, h)
            elif typ == "table":
                rows, line = look_of(e, t)
                if rows:
                    cw, rh, size = w / len(rows[0]), h / len(rows), _num(st.get("size"), 16)
                    for i, r in enumerate(rows):
                        for j, k in enumerate(r):
                            cx, cy = x + j * cw, py + h - (i + 1) * rh
                            _fill_path(c, _box_path(c, cx, cy, cw, rh), k["bg"], cx, cy, cw, rh, line, 0.6)
                            _pdf_text(c, "<p>" + H.escape(k["t"]) + "</p>", {"size": size, "bold": k["b"], "align": k["a"], "valign": "middle", "lh": 1.15}, k["c"], F, cx + 3, cy, cw - 6, rh)
            elif typ == "live":
                _pdf_live(c, e, F, x, py, w, h)
            c.restoreState()
        c.showPage()
    c.save()
    return buf.getvalue()


def _dark(v):
    v = _hex(v, "#ffffff")
    return int(v[1:3], 16) * 0.299 + int(v[3:5], 16) * 0.587 + int(v[5:7], 16) * 0.114 < 128


def _pdf_live(c, e, F, x, y, w, h):
    """Something only Hanns can draw (a map, a video, a moving object): its place and its name."""
    _fill_path(c, _box_path(c, x, y, w, h, 12), "#94a3b833", x, y, w, h, "#94a3b8", 1, True)
    _pdf_text(c, "<p>" + H.escape(str(e.get("label") or "")) + "</p>", {"size": max(9, min(18, h / 5)), "align": "center", "valign": "middle"}, "#64748b", F, x, y, w, h)


def _pdf_shape(c, e, x, y, w, h, t):
    kind, fill, sw = e.get("shape", "rect"), e.get("fill") or t["accent"], max(0.0, _num(e.get("sw"), 0))
    stroke = e.get("stroke")
    if kind == "line":
        c.setStrokeColor(_ink(stroke or e.get("fill") or t["fg"], t["fg"]))
        c.setLineWidth(max(1.0, _num(e.get("sw"), 3)))
        c.line(x, y + h, x + w, y)
        return
    if kind == "bar" and e.get("dash"):                    # a dashed line of Hanns is a flat box
        c.setStrokeColor(_ink(_hex(fill, "#94a3b8")))
        c.setLineWidth(min(w, h))
        c.setDash(8, 8)
        c.line(*((x, y + h / 2, x + w, y + h / 2) if w >= h else (x + w / 2, y, x + w / 2, y + h)))
        return
    if kind == "ellipse":
        p = c.beginPath()
        p.ellipse(x, y, w, h)
    elif kind == "path" and e.get("d"):
        p = _path(c, outline(e["d"]), x, y, w, h)
    elif _poly(kind, x, y, w, h):
        pts = _poly(kind, x, y, w, h)
        p = c.beginPath()
        p.moveTo(*pts[0])
        for q in pts[1:]:
            p.lineTo(*q)
        p.close()
    else:
        p = _box_path(c, x, y, w, h, min(w, h) / 2 if kind == "bar" else min(w, h) * 0.18 if kind == "round" else _num(e.get("rad")))
    _fill_path(c, p, fill, x, y, w, h, stroke, sw, bool(e.get("dash")))


def _poly(kind, x, y, w, h):
    if kind == "triangle":
        return [(x + w / 2, y + h), (x + w, y), (x, y)]
    if kind == "arrow":
        return [(x, y + h * 0.3), (x + w * 0.65, y + h * 0.3), (x + w * 0.65, y), (x + w, y + h / 2),
                (x + w * 0.65, y + h), (x + w * 0.65, y + h * 0.7), (x, y + h * 0.7)]
    if kind == "star":
        pts = []
        for i in range(10):
            a = math.pi / 2 + i * math.pi / 5
            r = 0.5 if i % 2 == 0 else 0.2
            pts.append((x + w / 2 + math.cos(a) * w * r, y + h / 2 + math.sin(a) * h * r))
        return pts
    if kind in MORE:
        return [(x + w * a / 100, y + h * (1 - b / 100)) for a, b in MORE[kind]]
    return None


# the same corners as in slides-render.js, in hundredths of the box from its top left
MORE = {"diamond": [(50, 0), (100, 50), (50, 100), (0, 50)], "hexagon": [(25, 0), (75, 0), (100, 50), (75, 100), (25, 100), (0, 50)], "chevron": [(0, 0), (75, 0), (100, 50), (75, 100), (0, 100), (25, 50)],
        "pentagon": [(0, 0), (78, 0), (100, 50), (78, 100), (0, 100)], "plus": [(35, 0), (65, 0), (65, 35), (100, 35), (100, 65), (65, 65), (65, 100), (35, 100), (35, 65), (0, 65), (0, 35), (35, 35)],
        "speech": [(0, 0), (100, 0), (100, 75), (45, 75), (22, 100), (25, 75), (0, 75)],
        "heart": [(50 + 50 * (16 * math.sin(a) ** 3) / 16, 45 - 50 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a) - math.cos(4 * a)) / 15.5) for a in (i * math.pi / 24 for i in range(48))]}


# ─────────────────────────── PowerPoint out ───────────────────────────
P_NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _x(s):
    return H.escape(str(s or ""), quote=True)


def _e(v):
    return int(round(_num(v) * EMU))


THEME_XML = (XML + '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="EasyOffice">'
             '<a:themeElements><a:clrScheme name="EasyOffice"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
             '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:srgbClr val="0F172A"/></a:dk2>'
             '<a:lt2><a:srgbClr val="F1F5F9"/></a:lt2><a:accent1><a:srgbClr val="0B7A4B"/></a:accent1>'
             '<a:accent2><a:srgbClr val="2563EB"/></a:accent2><a:accent3><a:srgbClr val="D97706"/></a:accent3>'
             '<a:accent4><a:srgbClr val="DB2777"/></a:accent4><a:accent5><a:srgbClr val="7C3AED"/></a:accent5>'
             '<a:accent6><a:srgbClr val="0891B2"/></a:accent6><a:hlink><a:srgbClr val="0B5CAD"/></a:hlink>'
             '<a:folHlink><a:srgbClr val="7C3AED"/></a:folHlink></a:clrScheme><a:fontScheme name="EasyOffice">'
             '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
             '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
             '<a:fmtScheme name="EasyOffice"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
             '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
             '</a:fillStyleLst><a:lnStyleLst><a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
             '<a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill>'
             '<a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/>'
             '</a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle>'
             '</a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill>'
             '<a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
             '</a:fmtScheme></a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>')

MASTER_XML = (XML + f'<p:sldMaster {P_NS}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
              '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr>'
              '<a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm>'
              '</p:grpSpPr></p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
              'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
              'folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
              '<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="4400"/></a:lvl1pPr></p:titleStyle><p:bodyStyle>'
              '<a:lvl1pPr><a:defRPr sz="2400"/></a:lvl1pPr></p:bodyStyle><p:otherStyle><a:lvl1pPr><a:defRPr sz="1800"/>'
              '</a:lvl1pPr></p:otherStyle></p:txStyles></p:sldMaster>')

LAYOUT_XML = (XML + f'<p:sldLayout {P_NS} type="blank" preserve="1"><p:cSld name="Blank"><p:spTree><p:nvGrpSpPr>'
              '<p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
              '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree>'
              '</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')


def _clr(v, default="#000000"):
    v = str(v or "")
    v = v if HEX.match(v) else default
    return f'<a:srgbClr val="{v[1:7].upper()}">' + (f'<a:alpha val="{round(int(v[7:9], 16) / 255 * 100000)}"/>' if len(v) == 9 else "") + "</a:srgbClr>"


def _fillx(v, default="#000000"):
    """A colour, a gradient or "none" for DrawingML."""
    if v == "none":
        return "<a:noFill/>"
    g = gradient(v)
    if g:
        gs = "".join(f'<a:gs pos="{round(p * 100000)}">{_clr(c)}</a:gs>' for p, c in sorted(g[2]))
        how = '<a:path path="circle"><a:fillToRect l="50000" t="50000" r="50000" b="50000"/></a:path>' if g[0] == "radial" else f'<a:lin ang="{round((g[1] - 90) % 360 * 60000)}" scaled="0"/>'
        return f'<a:gradFill rotWithShape="1"><a:gsLst>{gs}</a:gsLst>{how}</a:gradFill>'
    return f"<a:solidFill>{_clr(v, default)}</a:solidFill>"


def _fxx(e):
    f, out = e.get("fx") or {}, ""
    if f.get("gl"):
        out += f'<a:glow rad="{int(_num(f["gl"][0]) * EMU)}">{_clr(f["gl"][1])}</a:glow>'
    if f.get("sh"):
        sx, sy, blur, col = f["sh"]
        out += (f'<a:outerShdw blurRad="{int(_num(blur) * EMU)}" dist="{int(math.hypot(sx, sy) * EMU)}" dir="{round(math.degrees(math.atan2(sy, sx)) % 360 * 60000)}" algn="ctr" rotWithShape="0">'
                f"{_clr(col)}</a:outerShdw>")
    return f"<a:effectLst>{out}</a:effectLst>" if out else ""


def _runs(html, st, t):
    """Text element HTML → DrawingML paragraphs."""
    size = max(1, _num(st.get("size"), 24))
    color = st.get("color") or (t["title"] if st.get("role") == "title" else t["fg"])
    algn = {"center": "ctr", "right": "r"}.get(st.get("align"), "l")
    space = f'<a:lnSpc><a:spcPct val="{round(min(4, max(0.4, _num(st["lh"]) / 1.2)) * 100000)}"/></a:lnSpc>' if _num(st.get("lh")) else ""
    paras, cur = [], []

    def face(v):
        name = str(v or "").split(",")[0].strip(" \"'")
        return f'<a:latin typeface="{_x(name)}"/>' if name else ""

    def close():
        mark, first = "", cur[0]["t"] if cur else ""
        if first.startswith("• "):
            cur[0] = {**cur[0], "t": first[2:]}
            mark = '<a:buChar char="•"/>'
        elif re.match(r"\d{1,2}\. ", first):
            n = int(first.split(".")[0])
            cur[0] = {**cur[0], "t": first.split(". ", 1)[1]}
            mark = f'<a:buAutoNum type="arabicPeriod"{f" startAt={chr(34)}{n}{chr(34)}" if n > 1 else ""}/>'
        indent = f' marL="{int(size * 0.9 * EMU)}" indent="-{int(size * 0.9 * EMU)}"' if mark else ""
        body = ""
        for r in cur:
            if not r["t"]:
                continue
            sz = _num(r.get("size"), size) or size
            bold = _num(r["weight"]) >= 600 if r.get("weight") is not None else st.get("bold")
            ital = r["italic"] if r.get("italic") is not None else st.get("italic")
            under = r["u"] if r.get("u") is not None else st.get("u")
            ls = _num(r.get("ls") if r.get("ls") is not None else st.get("ls"))
            body += (f'<a:r><a:rPr lang="en-GB" sz="{round(sz * 100)}"{" b=" + chr(34) + "1" + chr(34) if bold else ""}{" i=" + chr(34) + "1" + chr(34) if ital else ""}{" u=" + chr(34) + "sng" + chr(34) if under else ""}'
                     f'{f" spc={chr(34)}{round(ls * 100)}{chr(34)}" if ls else ""} dirty="0"><a:solidFill>{_clr(r.get("color") or color)}</a:solidFill>{face(r.get("font") or st.get("font"))}</a:rPr><a:t>{_x(r["t"])}</a:t></a:r>')
        paras.append(f'<a:p><a:pPr{indent} algn="{algn}">{space}{mark}</a:pPr>{body}<a:endParaRPr lang="en-GB" sz="{round(size * 100)}"/></a:p>')
        cur.clear()
    for run in html_runs(html):
        for i, part in enumerate(run["t"].split("\n")):
            if i:
                close()
            if part:
                cur.append({**run, "t": part})
    close()
    return "".join(paras)


def _geom(e, w, h):
    """The outline of a shape for DrawingML."""
    kind = e.get("shape", "rect")
    if kind == "path" and e.get("d"):
        out = ""
        for op in outline(e["d"]):
            pts = [f'<a:pt x="{round(op[i] * 1000)}" y="{round(op[i + 1] * 1000)}"/>' for i in range(1, len(op), 2)]
            out += {"M": "<a:moveTo>{}</a:moveTo>", "L": "<a:lnTo>{}</a:lnTo>", "C": "<a:cubicBezTo>{}</a:cubicBezTo>", "Z": "<a:close/>"}[op[0]].format("".join(pts))
        return f'<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="0" t="0" r="r" b="b"/><a:pathLst><a:path w="100000" h="100000">{out}</a:path></a:pathLst></a:custGeom>'
    rad = min(w, h) / 2 if kind == "bar" else _num(e.get("rad"))
    if kind in ("rect", "bar", "image") and rad > 0:
        return f'<a:prstGeom prst="roundRect"><a:avLst><a:gd name="adj" fmla="val {round(min(0.5, rad / max(1, min(w, h))) * 100000)}"/></a:avLst></a:prstGeom>'
    return f'<a:prstGeom prst="{GEOM.get(kind, "rect")}"><a:avLst/></a:prstGeom>'


GEOM = {"rect": "rect", "round": "roundRect", "ellipse": "ellipse", "triangle": "triangle", "arrow": "rightArrow",
        "star": "star5", "line": "line", "diamond": "diamond", "hexagon": "hexagon", "chevron": "chevron", "pentagon": "homePlate",
        "plus": "mathPlus", "speech": "wedgeRectCallout", "heart": "heart", "drop": "teardrop"}


def to_pptx(content, title=""):
    t, content = theme_of(content), dressed(content)
    slides = content.get("slides") or [title_slide("", "")]
    files = {}
    media, notes = [], {}
    slide_entries = []

    def add_pic(data, ext, rels):
        media.append((f"image{len(media) + 1}.{ext}", data))
        rels.append((f"rId{len(rels) + 1}", f"{REL}/image", f"../media/{media[-1][0]}"))
        return rels[-1][0]
    for si, s in enumerate(slides, start=1):
        rels = [("rId1", f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml")]
        shapes = []
        nid = 2
        for e in s.get("els") or []:
            x, y, w, h = (_e(e.get(k)) for k in ("x", "y", "w", "h"))
            if w <= 0 or h <= 0:
                continue
            rot = int(_num(e.get("rot")) * 60000)
            rot_attr = (f' rot="{rot}"' if rot else "") + "".join(f' {k}="1"' for f, k in (("fh", "flipH"), ("fv", "flipV")) if (e.get("fx") or {}).get(f) and e.get("type") != "text")
            xfrm = f'<a:xfrm{rot_attr}><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            typ = e.get("type")
            nid += 1
            if typ == "live":                                # only Hanns can draw it: its place and its name
                typ, e = "shape", {**e, "shape": "rect", "rad": 12, "fill": "#94a3b833", "stroke": "#94a3b8", "sw": 1, "dash": 1, "text": e.get("label") or "", "style": {"size": 16, "color": "#64748b"}}
            if typ == "text":
                st = e.get("style") or {}
                px, py = (_e(_num(st.get("size"), 24) * k) for k in (0.15, 0.1)) if st.get("pad") == "em" else (50800, 25400)
                shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{nid}" name="Text {nid}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
                              f'<p:spPr>{xfrm}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{_fillx(st.get("bg") or "none")}{_fxx(e)}</p:spPr>'
                              f'<p:txBody><a:bodyPr wrap="square" lIns="{px}" rIns="{px}" tIns="{py}" bIns="{py}" anchor="{ {"middle": "ctr", "bottom": "b"}.get(st.get("valign"), "t") }">'
                              f'{"" if st.get("lh") else "<a:normAutofit/>"}</a:bodyPr><a:lstStyle/>{_runs(e.get("html"), st, t)}</p:txBody></p:sp>')
            elif typ == "shape":
                kind = e.get("shape", "rect")
                fill = e.get("fill") or t["accent"]
                fillx = _fillx(fill, t["accent"])
                sw = _num(e.get("sw"), 3 if kind == "line" else 0)
                stroke = e.get("stroke")
                dash = '<a:prstDash val="dash"/>' if e.get("dash") else ""
                if kind == "line":
                    ln = f'<a:ln w="{int(max(1, sw) * EMU)}"><a:solidFill>{_clr(stroke or e.get("fill"), t["fg"])}</a:solidFill></a:ln>'
                    fillx = "<a:noFill/>"
                elif sw > 0 and stroke and stroke != "none":
                    ln = f'<a:ln w="{int(sw * EMU)}"><a:solidFill>{_clr(stroke)}</a:solidFill>{dash}</a:ln>'
                else:
                    ln = "<a:ln><a:noFill/></a:ln>"
                body = ""
                if e.get("text"):
                    st = dict(e.get("style") or {})
                    st["color"] = st.get("color") or "#ffffff"
                    st.setdefault("align", "center")
                    st.setdefault("size", 20)
                    body = (f'<p:txBody><a:bodyPr wrap="square" anchor="ctr"/><a:lstStyle/>{_runs("<p>" + H.escape(str(e["text"])) + "</p>", st, t)}'
                            '</p:txBody>')
                shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{nid}" name="Shape {nid}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                              f'<p:spPr>{xfrm}{_geom(e, _num(e.get("w")), _num(e.get("h")))}{fillx}{ln}{_fxx(e)}'
                              f'</p:spPr>{body}</p:sp>')
            elif typ in ("image", "qr", "chart"):
                if typ == "qr":
                    data, ext = qr_png(e.get("text")), "png"
                elif typ == "chart":
                    data, ext = chart_png(e.get("chart") or {}, _num(e.get("w")), _num(e.get("h")), "#e2e8f0" if _dark(s.get("bg") or t["bg"]) else "#1f2937"), "png"
                else:
                    data, ext = _ppt_pic(_image_bytes(e.get("src")))
                if not data:
                    continue
                rid = add_pic(data, ext, rels)
                crop, fit = "", "fill" if typ == "chart" else e.get("fit") or "contain"
                size = _px(data) if fit in ("cover", "contain") else None
                if size:
                    a, b = _num(e.get("w"), 1) / max(1, _num(e.get("h"), 1)), size[0] / max(1, size[1])
                    if fit == "cover":
                        cut = round((1 - min(a, b) / max(a, b)) / 2 * 100000)
                        crop = f'<a:srcRect l="{cut}" r="{cut}"/>' if b > a else f'<a:srcRect t="{cut}" b="{cut}"/>'
                    elif not e.get("rot"):                     # the whole picture, in the middle of its box
                        nw, nh = (w, int(w / b)) if b > a else (int(h * b), h)
                        xfrm = f'<a:xfrm{rot_attr}><a:off x="{x + (w - nw) // 2}" y="{y + (h - nh) // 2}"/><a:ext cx="{nw}" cy="{nh}"/></a:xfrm>'
                shapes.append(f'<p:pic><p:nvPicPr><p:cNvPr id="{nid}" name="Picture {nid}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>'
                              f'</p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rid}"/>{crop}<a:stretch><a:fillRect/>'
                              f'</a:stretch></p:blipFill><p:spPr>{xfrm}{_geom({"shape": "image", "rad": e.get("rad")}, _num(e.get("w")), _num(e.get("h")))}{_fxx(e)}</p:spPr></p:pic>')
            elif typ == "table":
                rows, line = look_of(e, t)
                if not rows or not rows[0]:
                    continue
                ncol = len(rows[0])
                cw, rh = w // ncol, h // len(rows)
                st = e.get("style") or {}
                size, face = round(_num(st.get("size"), 16) * 100), str(st.get("font") or "").split(",")[0].strip(" \"'")
                border = "".join(f'<a:{k} w="9525"><a:solidFill>{_clr(line, "#cbd5e1")}</a:solidFill></a:{k}>' for k in ("lnL", "lnR", "lnT", "lnB")) if line != "none" else ""
                trs = []
                for r in rows:
                    tcs = "".join(f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr algn="{ {"center": "ctr", "right": "r"}.get(k["a"], "l") }"/><a:r><a:rPr lang="en-GB" sz="{size}"{" b=" + chr(34) + "1" + chr(34) if k["b"] else ""}>'
                                  f'<a:solidFill>{_clr(k["c"])}</a:solidFill>{f"<a:latin typeface={chr(34)}{_x(face)}{chr(34)}/>" if face else ""}</a:rPr><a:t>{_x(k["t"])}</a:t></a:r></a:p></a:txBody><a:tcPr anchor="ctr">{border}{_fillx(k["bg"])}</a:tcPr></a:tc>' for k in r)
                    trs.append(f'<a:tr h="{rh}">{tcs}</a:tr>')
                grid = "".join(f'<a:gridCol w="{cw}"/>' for _ in range(ncol))
                shapes.append(f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{nid}" name="Table {nid}"/><p:cNvGraphicFramePr>'
                              f'<a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
                              f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></p:xfrm><a:graphic>'
                              f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/>'
                              f'<a:tblGrid>{grid}</a:tblGrid>{"".join(trs)}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
        bg = _fillx(s.get("bg") or t["bg"], t["bg"])
        pic, ext = _ppt_pic(_image_bytes(s["bgi"]) if s.get("bgi") else None)
        if pic:
            bg = f'<a:blipFill rotWithShape="1"><a:blip r:embed="{add_pic(pic, ext, rels)}"/><a:stretch><a:fillRect/></a:stretch></a:blipFill>'
        if s.get("notes"):
            notes[si] = str(s["notes"])
        files[f"ppt/slides/slide{si}.xml"] = (
            XML + f'<p:sld {P_NS}><p:cSld><p:bg><p:bgPr>{bg}<a:effectLst/>'
            '</p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr>'
            '<a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            f'{"".join(shapes)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
        files[f"ppt/slides/_rels/slide{si}.xml.rels"] = _rels(rels)
        slide_entries.append(si)
    pres_rels = [("rId1", f"{REL}/slideMaster", "slideMasters/slideMaster1.xml"),
                 ("rId2", f"{REL}/theme", "theme/theme1.xml"),
                 ("rId3", f"{REL}/presProps", "presProps.xml"), ("rId4", f"{REL}/viewProps", "viewProps.xml"),
                 ("rId5", f"{REL}/tableStyles", "tableStyles.xml")]
    sld_ids = []
    for i in slide_entries:
        rid = f"rId{len(pres_rels) + 1}"
        pres_rels.append((rid, f"{REL}/slide", f"slides/slide{i}.xml"))
        sld_ids.append(f'<p:sldId id="{255 + i}" r:id="{rid}"/>')
    files["ppt/presentation.xml"] = (XML + f'<p:presentation {P_NS} saveSubsetFonts="1"><p:sldMasterIdLst>'
                                     '<p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                                     f'<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst><p:sldSz cx="{W * EMU}" cy="{H_ * EMU}"/>'
                                     '<p:notesSz cx="6858000" cy="9144000"/><p:defaultTextStyle><a:lvl1pPr><a:defRPr sz="1800"/>'
                                     '</a:lvl1pPr></p:defaultTextStyle></p:presentation>')
    files["ppt/_rels/presentation.xml.rels"] = _rels(pres_rels)
    files["ppt/slideMasters/slideMaster1.xml"] = MASTER_XML
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels([("rId1", f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml"),
                                                                   ("rId2", f"{REL}/theme", "../theme/theme1.xml")])
    files["ppt/slideLayouts/slideLayout1.xml"] = LAYOUT_XML
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels([("rId1", f"{REL}/slideMaster", "../slideMasters/slideMaster1.xml")])
    files["ppt/theme/theme1.xml"] = THEME_XML
    files["ppt/presProps.xml"] = XML + f'<p:presentationPr {P_NS}/>'
    files["ppt/viewProps.xml"] = XML + f'<p:viewPr {P_NS}><p:gridSpacing cx="76200" cy="76200"/></p:viewPr>'
    files["ppt/tableStyles.xml"] = XML + '<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'
    files["docProps/core.xml"] = (XML + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                                  f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{_x(title)}</dc:title><dc:creator>EasyOffice</dc:creator></cp:coreProperties>')
    files["_rels/.rels"] = _rels([("rId1", f"{REL}/officeDocument", "ppt/presentation.xml"),
                                  ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml")])
    ct = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>', '<Default Extension="png" ContentType="image/png"/>',
          '<Default Extension="jpeg" ContentType="image/jpeg"/>', '<Default Extension="gif" ContentType="image/gif"/>',
          '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
          '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
          '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
          '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
          '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
          '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
          '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>']
    ct += [f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
           for i in slide_entries]
    files["[Content_Types].xml"] = XML + f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">{"".join(ct)}</Types>'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", files.pop("[Content_Types].xml"))
        for name, text in files.items():
            z.writestr(name, text)
        for name, data in media:
            z.writestr(f"ppt/media/{name}", data)
    return _with_notes(b.getvalue(), notes) if notes else b.getvalue()


def _ppt_pic(data):
    """A picture PowerPoint knows (it does not know WebP)."""
    if not data:
        return None, "png"
    for head, ext in ((b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif"), (b"\x89PNG", "png")):
        if data.startswith(head):
            return data, ext
    try:
        from PIL import Image
        b = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGBA").save(b, "PNG")
        return b.getvalue(), "png"
    except Exception:                    # noqa: BLE001
        return None, "png"


def _with_notes(data, notes):
    """What the speaker says, on the notes pages."""
    try:
        from pptx import Presentation
        p = Presentation(io.BytesIO(data))
        for i, s in enumerate(p.slides, 1):
            if notes.get(i):
                s.notes_slide.notes_text_frame.text = notes[i]
        b = io.BytesIO()
        p.save(b)
        return b.getvalue()
    except Exception:                    # noqa: BLE001 - the slides matter more
        logging.getLogger("ehs.office").info("pptx: without notes", exc_info=True)
        return data


def _px(data):
    try:
        from PIL import Image
        return Image.open(io.BytesIO(data)).size
    except Exception:                    # noqa: BLE001
        return None


def _rels(items):
    body = "".join(f'<Relationship Id="{rid}" Type="{typ}" Target="{_x(t)}"/>' for rid, typ, t in items)
    return XML + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{body}</Relationships>'


# ─────────────────────────── in: PowerPoint, OpenDocument ───────────────────────────
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
PN = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
RN = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def import_deck(data, ext):
    if ext == "odp":
        from apps.files.peek import _odp
        slides = []
        for i, s in enumerate(_odp(zipfile.ZipFile(io.BytesIO(data)))["slides"], start=1):
            sl = title_slide(s["title"], "", f"s{i}")
            sl["layout"] = "content"
            sl["els"][0].update({"y": 40, "h": 80, "style": {"size": 36, "bold": 1, "role": "title"}})
            sl["els"][1].update({"y": 140, "h": 360, "html": "<ul>" + "".join(f"<li>{H.escape(x)}</li>" for x in s["lines"]) + "</ul>",
                                 "style": {"size": 22, "align": "left"}})
            slides.append(sl)
        return {**blank_deck(), "slides": slides or blank_deck()["slides"]}
    try:
        from . import pptin
        from .native import to_box
        slides = pptin.read(data)
        if slides:
            return to_box(slides)
    except Exception as e:               # noqa: BLE001 - python-pptx missing, or a file it cannot open: the plain way below
        logging.getLogger("ehs.office").info("pptx: read the plain way (%s: %s)", type(e).__name__, e)
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    pres = ET.fromstring(z.read("ppt/presentation.xml")) if "ppt/presentation.xml" in names else None
    sz = pres.find(PN + "sldSz") if pres is not None else None
    cx = int(sz.get("cx")) if sz is not None else 12192000
    scale = W / cx
    order = []
    if pres is not None and "ppt/_rels/presentation.xml.rels" in names:
        prels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))}
        order = [prels.get(s.get(RN + "id")) for s in pres.iter(PN + "sldId") if prels.get(s.get(RN + "id"))]
    if not order:                         # no slide list: take the slides by their number
        found = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        order = ["slides/" + n.rsplit("/", 1)[1] for n in sorted(found, key=lambda n: int(re.sub(r"\D", "", n.rsplit("/", 1)[1])))]
    slides = []
    for si, target in enumerate(order[:200], start=1):
        path = "ppt/" + target.lstrip("/").replace("../", "")
        if path not in z.namelist():
            continue
        root = ET.fromstring(z.read(path))
        rp = path.replace("slides/", "slides/_rels/") + ".rels"
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read(rp))} if rp in z.namelist() else {}
        els = []
        for n, sp in enumerate(root.iter(), start=1):
            if sp.tag not in (PN + "sp", PN + "pic"):
                continue
            off, ext_ = sp.find(f".//{A}off"), sp.find(f".//{A}ext")
            ph = sp.find(f".//{PN}ph")
            if off is not None and ext_ is not None:
                x, y = int(off.get("x", 0)) * scale, int(off.get("y", 0)) * scale
                w, h = int(ext_.get("cx", 0)) * scale, int(ext_.get("cy", 0)) * scale
            elif sp.tag == PN + "sp":         # a placeholder that takes its place from the layout: put it where a layout would
                kind = (ph.get("type") if ph is not None else "") or "body"
                x, w = 60, W - 120
                y, h = {"title": (40, 90), "ctrTitle": (170, 110), "subTitle": (300, 80)}.get(kind, (150 + 30 * len(els), 340))
            else:
                continue
            if sp.tag == PN + "pic":
                blip = sp.find(f".//{A}blip")
                tgt = rels.get(blip.get(RN + "embed")) if blip is not None else None
                mp = "ppt/" + tgt.replace("../", "") if tgt else ""
                if mp in z.namelist() and z.getinfo(mp).file_size < 4 * 1024 * 1024:
                    e = mp.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
                    if e in ("png", "jpeg", "gif"):
                        els.append({"id": f"e{n}", "type": "image", "x": x, "y": y, "w": w, "h": h, "fit": "contain",
                                    "src": f"data:image/{e};base64,{base64.b64encode(z.read(mp)).decode()}"})
                continue
            paras, size, bold = [], None, False
            for p in sp.iter(A + "p"):
                text = "".join(r.text or "" for r in p.iter(A + "t"))
                if text.strip():
                    paras.append(text)
                rpr = p.find(f".//{A}rPr")
                if rpr is not None and rpr.get("sz") and size is None:
                    size = int(rpr.get("sz")) / 100
                if rpr is not None and rpr.get("b") == "1":
                    bold = True
            if not paras:
                continue
            is_title = ph is not None and (ph.get("type") or "") in ("title", "ctrTitle")
            size = size or (40 if is_title else 22)
            html = "".join(f"<p>{H.escape(t)}</p>" for t in paras) if is_title or len(paras) == 1 else \
                "<ul>" + "".join(f"<li>{H.escape(t)}</li>" for t in paras) + "</ul>"
            els.append({"id": f"e{n}", "type": "text", "x": x, "y": y, "w": max(w, 40), "h": max(h, 30), "html": html,
                        "style": {"size": round(size * EMU * scale, 1), "bold": 1 if bold or is_title else 0,
                                  "role": "title" if is_title else ""}})
        slides.append({"id": f"s{si}", "layout": "content", "bg": "", "notes": "", "els": els})
    return {**blank_deck(), "slides": slides or blank_deck()["slides"]}
