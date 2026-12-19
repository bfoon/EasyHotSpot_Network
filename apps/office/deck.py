"""Presentations (Slides): out to PDF and PowerPoint, in from PowerPoint and OpenDocument.

A slide is 960 × 540 units (16:9); one unit is one point in the PDF and 12 700 EMU in PowerPoint. Elements: text
(a little HTML), shape (rect, round, ellipse, triangle, arrow, star, line), image, chart, table, qr.
"""
import base64
import html as H
import io
import math
import re
import zipfile
import xml.etree.ElementTree as ET

W, H_ = 960, 540
EMU = 12700
THEMES = {
    "emerald": {"bg": "#ffffff", "fg": "#0f172a", "accent": "#0b7a4b", "accent2": "#f59e0b", "title": "#0b3d2a"},
    "night": {"bg": "#0f172a", "fg": "#e2e8f0", "accent": "#2dd4bf", "accent2": "#f472b6", "title": "#ffffff"},
    "sunset": {"bg": "#fff7ed", "fg": "#431407", "accent": "#ea580c", "accent2": "#db2777", "title": "#7c2d12"},
    "ocean": {"bg": "#eff6ff", "fg": "#0c1a3a", "accent": "#2563eb", "accent2": "#0891b2", "title": "#1e3a8a"},
    "gambia": {"bg": "#ffffff", "fg": "#111827", "accent": "#ce1126", "accent2": "#0c1c8c", "title": "#3a7728"},
    "mono": {"bg": "#fafafa", "fg": "#171717", "accent": "#171717", "accent2": "#737373", "title": "#000000"},
}


def theme_of(content):
    t = dict(THEMES.get(content.get("themeName") or "emerald", THEMES["emerald"]))
    t.update({k: v for k, v in (content.get("theme") or {}).items() if re.fullmatch(r"#[0-9a-fA-F]{6}", str(v))})
    return t


def _hex(v, default):
    v = str(v or "")
    return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else default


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
def to_pdf(content, title=""):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Frame, Paragraph, Table, TableStyle
    from .html import _fonts, _inline, tree
    t = theme_of(content)
    slides = content.get("slides") or []
    every = " ".join(str(e.get("html") or e.get("text") or "") for s in slides for e in s.get("els") or [])
    F = _fonts(bool(re.search(r"[^\x00-\xff]", re.sub(r"<[^>]+>", "", every))))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H_))
    c.setTitle(title or "Presentation")
    c.setAuthor("EasyOffice")
    for s in slides or [{"els": []}]:
        bg = _hex(s.get("bg"), t["bg"])
        c.setFillColor(colors.HexColor(bg))
        c.rect(0, 0, W, H_, stroke=0, fill=1)
        for e in s.get("els") or []:
            x, y, w, h = (_num(e.get(k)) for k in ("x", "y", "w", "h"))
            if w <= 0 or h <= 0:
                continue
            py = H_ - y - h                              # PDF counts from the bottom
            typ = e.get("type")
            rot = _num(e.get("rot"))
            c.saveState()
            if rot:
                c.translate(x + w / 2, py + h / 2)
                c.rotate(-rot)
                c.translate(-(x + w / 2), -(py + h / 2))
            if typ == "shape":
                _pdf_shape(c, e, x, py, w, h, t, colors)
                if e.get("text"):
                    st = e.get("style") or {}
                    c.setFillColor(colors.HexColor(_hex(st.get("color"), "#ffffff")))
                    size = _num(st.get("size"), 20)
                    c.setFont(F["b"] if st.get("bold") else F["n"], size)
                    c.drawCentredString(x + w / 2, py + h / 2 - size / 3, str(e["text"])[:200])
            elif typ == "text":
                st = e.get("style") or {}
                role = st.get("role", "")
                color = _hex(st.get("color"), t["title"] if role == "title" else t["fg"])
                size = _num(st.get("size"), 24)
                ps = ParagraphStyle("p", fontName=F["b"] if st.get("bold") else F["n"], fontSize=size, leading=size * 1.2,
                                    textColor=colors.HexColor(color),
                                    alignment={"center": TA_CENTER, "right": TA_RIGHT}.get(st.get("align"), TA_LEFT))
                flows = []
                root = tree(str(e.get("html") or ""))
                for n in root.kids:
                    if n.tag in ("ul", "ol"):
                        for i, li in enumerate([k for k in n.kids if k.tag == "li"], start=1):
                            mark = f"{i}." if n.tag == "ol" else "•"
                            flows.append(Paragraph(f"{mark}&nbsp;&nbsp;" + "".join(_inline(k, F) for k in li.kids),
                                                   ParagraphStyle("li", parent=ps, leftIndent=size * 0.9, firstLineIndent=-size * 0.9)))
                    elif n.tag == "#text":
                        if n.text.strip():
                            flows.append(Paragraph(H.escape(n.text), ps))
                    else:
                        txt = "".join(_inline(k, F) for k in n.kids) if n.tag not in ("br",) else ""
                        flows.append(Paragraph(txt or "&nbsp;", ps))
                fr = Frame(x, py, w, h, leftPadding=4, rightPadding=4, topPadding=2, bottomPadding=2, showBoundary=0)
                fr.addFromList(flows, c)
            elif typ in ("image", "qr"):
                data = qr_png(e.get("text")) if typ == "qr" else _image_bytes(e.get("src"))
                if data:
                    try:
                        ir = ImageReader(io.BytesIO(data))
                        iw, ih = ir.getSize()
                        if e.get("fit") == "cover" and typ == "image":
                            s_ = max(w / iw, h / ih)
                            p = c.beginPath()
                            p.rect(x, py, w, h)
                            c.clipPath(p, stroke=0, fill=0)
                            c.drawImage(ir, x + (w - iw * s_) / 2, py + (h - ih * s_) / 2, iw * s_, ih * s_, mask="auto")
                        else:
                            s_ = min(w / iw, h / ih)
                            c.drawImage(ir, x + (w - iw * s_) / 2, py + (h - ih * s_) / 2, iw * s_, ih * s_, mask="auto")
                    except Exception:                    # noqa: BLE001 — a picture that is not one
                        pass
            elif typ == "chart":
                data = chart_png(e.get("chart") or {}, w, h, t["fg"])
                c.drawImage(ImageReader(io.BytesIO(data)), x, py, w, h, mask="auto")
            elif typ == "table":
                rows = [[str(v)[:200] for v in r][:12] for r in (e.get("rows") or [])][:30]
                if rows:
                    ncol = max(len(r) for r in rows)
                    rows = [r + [""] * (ncol - len(r)) for r in rows]
                    size = _num((e.get("style") or {}).get("size"), 14)
                    tb = Table(rows, colWidths=[w / ncol] * ncol, rowHeights=[h / len(rows)] * len(rows))
                    tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e1")),
                                            ("FONT", (0, 0), (-1, -1), F["n"], size), ("FONT", (0, 0), (-1, 0), F["b"], size),
                                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(t["accent"])),
                                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                                            ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor(t["fg"])),
                                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
                    tb.wrapOn(c, w, h)
                    tb.drawOn(c, x, py)
            c.restoreState()
        c.showPage()
    c.save()
    return buf.getvalue()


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
    return None


def _pdf_shape(c, e, x, y, w, h, t, colors):
    kind = e.get("shape", "rect")
    fill = e.get("fill")
    stroke = e.get("stroke")
    c.setFillColor(colors.HexColor(_hex(fill, t["accent"])))
    c.setStrokeColor(colors.HexColor(_hex(stroke, "#000000")))
    c.setLineWidth(max(0.0, _num(e.get("sw"), 0)))
    do_fill = 0 if fill == "none" else 1
    do_stroke = 1 if (stroke and stroke != "none" and _num(e.get("sw"), 0) > 0) else 0
    if kind == "line":
        c.setStrokeColor(colors.HexColor(_hex(stroke or fill, t["fg"])))
        c.setLineWidth(max(1.0, _num(e.get("sw"), 3)))
        c.line(x, y + h, x + w, y)
        return
    if kind == "ellipse":
        c.ellipse(x, y, x + w, y + h, stroke=do_stroke, fill=do_fill)
    elif kind == "round":
        c.roundRect(x, y, w, h, min(w, h) * 0.18, stroke=do_stroke, fill=do_fill)
    else:
        pts = _poly(kind, x, y, w, h)
        if pts:
            p = c.beginPath()
            p.moveTo(*pts[0])
            for q in pts[1:]:
                p.lineTo(*q)
            p.close()
            c.drawPath(p, stroke=do_stroke, fill=do_fill)
        else:
            c.rect(x, y, w, h, stroke=do_stroke, fill=do_fill)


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


def _runs(html, st, t):
    """Text element HTML → DrawingML paragraphs."""
    from .html import tree
    size = int(_num(st.get("size"), 24) * 100)
    color = _hex(st.get("color"), t["title"] if st.get("role") == "title" else t["fg"])[1:]
    algn = {"center": "ctr", "right": "r"}.get(st.get("align"), "l")
    root = tree(str(html or ""))
    paras = []

    def runs_of(n, b=False, i=False, u=False, col=None):
        out = []
        for k in n.kids:
            if k.tag == "#text":
                if k.text:
                    attrs = f' lang="en-GB" sz="{size}"' + (' b="1"' if b or st.get("bold") else "") + (' i="1"' if i else "") + (' u="sng"' if u else "")
                    out.append(f'<a:r><a:rPr{attrs} dirty="0"><a:solidFill><a:srgbClr val="{col or color}"/></a:solidFill>'
                               f'</a:rPr><a:t>{_x(k.text)}</a:t></a:r>')
            elif k.tag == "br":
                out.append("<a:br/>")
            else:
                from .html import _color
                c2 = _color(k.style("color"))[1:] if k.tag == "span" and k.style("color") else col
                out.extend(runs_of(k, b or k.tag in ("b", "strong"), i or k.tag in ("i", "em"), u or k.tag == "u", c2))
        return out
    for n in root.kids:
        if n.tag in ("ul", "ol"):
            for li in [k for k in n.kids if k.tag == "li"]:
                bullet = '<a:buAutoNum type="arabicPeriod"/>' if n.tag == "ol" else '<a:buChar char="•"/>'
                paras.append(f'<a:p><a:pPr marL="342900" indent="-342900" algn="{algn}">{bullet}</a:pPr>{"".join(runs_of(li))}</a:p>')
        elif n.tag == "#text":
            if n.text.strip():
                holder = type(n)("p")
                holder.kids = [n]
                paras.append(f'<a:p><a:pPr algn="{algn}"/>{"".join(runs_of(holder))}</a:p>')
        else:
            paras.append(f'<a:p><a:pPr algn="{algn}"/>{"".join(runs_of(n))}<a:endParaRPr lang="en-GB" sz="{size}"/></a:p>')
    return "".join(paras) or f'<a:p><a:endParaRPr lang="en-GB" sz="{size}"/></a:p>'


GEOM = {"rect": "rect", "round": "roundRect", "ellipse": "ellipse", "triangle": "triangle", "arrow": "rightArrow",
        "star": "star5", "line": "line"}


def to_pptx(content, title=""):
    t = theme_of(content)
    slides = content.get("slides") or [title_slide("", "")]
    files = {}
    media = []
    slide_entries = []
    for si, s in enumerate(slides, start=1):
        rels = [("rId1", f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml")]
        shapes = []
        nid = 2
        for e in s.get("els") or []:
            x, y, w, h = (_e(e.get(k)) for k in ("x", "y", "w", "h"))
            if w <= 0 or h <= 0:
                continue
            rot = int(_num(e.get("rot")) * 60000)
            rot_attr = f' rot="{rot}"' if rot else ""
            xfrm = f'<a:xfrm{rot_attr}><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            typ = e.get("type")
            nid += 1
            if typ == "text":
                st = e.get("style") or {}
                shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{nid}" name="Text {nid}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
                              f'<p:spPr>{xfrm}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
                              f'<p:txBody><a:bodyPr wrap="square" lIns="50800" rIns="50800" tIns="25400" bIns="25400" anchor="t">'
                              f'<a:normAutofit/></a:bodyPr><a:lstStyle/>{_runs(e.get("html"), st, t)}</p:txBody></p:sp>')
            elif typ == "shape":
                kind = e.get("shape", "rect")
                fill = e.get("fill")
                fillx = "<a:noFill/>" if fill == "none" else f'<a:solidFill><a:srgbClr val="{_hex(fill, t["accent"])[1:]}"/></a:solidFill>'
                sw = _num(e.get("sw"), 3 if kind == "line" else 0)
                stroke = e.get("stroke")
                if kind == "line":
                    ln = f'<a:ln w="{int(max(1, sw) * EMU)}"><a:solidFill><a:srgbClr val="{_hex(stroke or fill, t["fg"])[1:]}"/></a:solidFill></a:ln>'
                    fillx = "<a:noFill/>"
                elif sw > 0 and stroke and stroke != "none":
                    ln = f'<a:ln w="{int(sw * EMU)}"><a:solidFill><a:srgbClr val="{_hex(stroke, "#000000")[1:]}"/></a:solidFill></a:ln>'
                else:
                    ln = "<a:ln><a:noFill/></a:ln>"
                body = ""
                if e.get("text"):
                    st = dict(e.get("style") or {})
                    st.setdefault("color", "#ffffff")
                    st.setdefault("align", "center")
                    body = (f'<p:txBody><a:bodyPr anchor="ctr"/><a:lstStyle/>{_runs("<p>" + H.escape(str(e["text"])) + "</p>", st, t)}'
                            '</p:txBody>')
                shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{nid}" name="Shape {nid}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                              f'<p:spPr>{xfrm}<a:prstGeom prst="{GEOM.get(kind, "rect")}"><a:avLst/></a:prstGeom>{fillx}{ln}'
                              f'</p:spPr>{body}</p:sp>')
            elif typ in ("image", "qr", "chart"):
                if typ == "qr":
                    data, ext = qr_png(e.get("text")), "png"
                elif typ == "chart":
                    data, ext = chart_png(e.get("chart") or {}, _num(e.get("w")), _num(e.get("h")), t["fg"]), "png"
                else:
                    data = _image_bytes(e.get("src"))
                    ext = "png"
                    if data:
                        if data[:3] == b"\xff\xd8\xff":
                            ext = "jpeg"
                        elif data[:4] == b"GIF8":
                            ext = "gif"
                        elif data[:4] != b"\x89PNG":
                            try:
                                from PIL import Image
                                b2 = io.BytesIO()
                                Image.open(io.BytesIO(data)).convert("RGBA").save(b2, "PNG")
                                data = b2.getvalue()
                            except Exception:            # noqa: BLE001
                                data = None
                if not data:
                    continue
                media.append((f"image{len(media) + 1}.{ext}", data))
                rid = f"rId{len(rels) + 1}"
                rels.append((rid, f"{REL}/image", f"../media/{media[-1][0]}"))
                shapes.append(f'<p:pic><p:nvPicPr><p:cNvPr id="{nid}" name="Picture {nid}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/>'
                              f'</p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/>'
                              f'</a:stretch></p:blipFill><p:spPr>{xfrm}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')
            elif typ == "table":
                rows = [[str(v)[:200] for v in r][:12] for r in (e.get("rows") or [])][:30]
                if not rows:
                    continue
                ncol = max(len(r) for r in rows)
                cw, rh = w // ncol, h // len(rows)
                size = int(_num((e.get("style") or {}).get("size"), 14) * 100)
                trs = []
                for ri, r in enumerate(rows):
                    tcs = []
                    for ci in range(ncol):
                        v = r[ci] if ci < len(r) else ""
                        col = "FFFFFF" if ri == 0 else t["fg"][1:]
                        fill = f'<a:solidFill><a:srgbClr val="{t["accent"][1:]}"/></a:solidFill>' if ri == 0 else '<a:noFill/>'
                        bold = ' b="1"' if ri == 0 else ""
                        tcs.append(f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-GB" sz="{size}"{bold}>'
                                   f'<a:solidFill><a:srgbClr val="{col}"/></a:solidFill></a:rPr><a:t>{_x(v)}</a:t></a:r></a:p>'
                                   f'</a:txBody><a:tcPr>{_cell_border()}{fill}</a:tcPr></a:tc>')
                    trs.append(f'<a:tr h="{rh}">{"".join(tcs)}</a:tr>')
                grid = "".join(f'<a:gridCol w="{cw}"/>' for _ in range(ncol))
                shapes.append(f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{nid}" name="Table {nid}"/><p:cNvGraphicFramePr>'
                              f'<a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
                              f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></p:xfrm><a:graphic>'
                              f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/>'
                              f'<a:tblGrid>{grid}</a:tblGrid>{"".join(trs)}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
        bg = _hex(s.get("bg"), t["bg"])[1:]
        files[f"ppt/slides/slide{si}.xml"] = (
            XML + f'<p:sld {P_NS}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg}"/></a:solidFill><a:effectLst/>'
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
    files["ppt/viewProps.xml"] = XML + f'<p:viewPr {P_NS}><p:normalViewPr/><p:gridSpacing cx="76200" cy="76200"/></p:viewPr>'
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
    return b.getvalue()


def _cell_border():
    ln = '<a:solidFill><a:srgbClr val="CBD5E1"/></a:solidFill>'
    return "".join(f'<a:{s} w="9525">{ln}</a:{s}>' for s in ("lnL", "lnR", "lnT", "lnB"))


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
                        "style": {"size": round(size * scale * cx / (W * EMU), 1), "bold": 1 if bold or is_title else 0,
                                  "role": "title" if is_title else ""}})
        slides.append({"id": f"s{si}", "layout": "content", "bg": "", "notes": "", "els": els})
    return {**blank_deck(), "slides": slides or blank_deck()["slides"]}
