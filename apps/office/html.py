"""Documents (Docs): their HTML made safe, and turned into PDF, Word, Markdown, text — and back in from Word,
OpenDocument, Markdown, text and RTF.

What a document may contain is a short list (TAGS, STYLES): text with its formatting, headings, lists and to-do lists,
quotes, code, tables, pictures, links, lines and page breaks. Everything else is dropped on save, so a document can
never carry a script to the next person who opens it.
"""
import base64
import contextlib
import contextvars
import html as H
import inspect
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

TAGS = {"p", "h1", "h2", "h3", "h4", "blockquote", "pre", "code", "strong", "b", "em", "i", "u", "s", "sub", "sup",
        "span", "a", "br", "hr", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "img", "div", "mark"}
VOID = {"br", "hr", "img"}
DROP = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math", "head", "title", "form",
        "input", "button", "select", "textarea", "link", "meta"}
BLOCKS = {"p", "h1", "h2", "h3", "h4", "blockquote", "pre", "ul", "ol", "li", "table", "hr", "div", "img"}
ATTRS = {"a": {"href"}, "img": {"src", "alt", "width"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"},
         "li": {"data-checked"}, "ul": {"data-type"}, "ol": {"start"}, "div": {"class"}, "p": {"class"}, "table": {"class"}, "sup": {"data-note"}}
CLASSES = {"div": {"pb", "callout", "callout warn", "callout ok", "cover", "cover light"}, "p": {"lead", "small"},
           "table": {"t-grid", "t-lines", "t-stripes", "t-band", "t-plain", "t-cols", "t-stats", "t-sign"}}
STYLES = {"text-align": r"(left|center|right|justify)", "color": r"(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\))",
          "background-color": r"(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|transparent)",
          "font-size": r"\d{1,3}(\.\d{1,2})?(pt|px)", "margin-left": r"\d{1,3}(px|em)",
          "font-family": r"[\"']?[\w \-]{1,60}[\"']?(\s*,\s*[\"']?[\w \-]{1,60}[\"']?){0,6}",
          "font-weight": r"(bold|normal|[1-9]00)", "font-style": r"(italic|normal)", "letter-spacing": r"-?\d{1,2}(\.\d{1,2})?px",
          "line-height": r"[1-3](\.\d{1,2})?",
          "text-decoration": r"(underline|none)", "text-decoration-line": r"(underline|none)", "width": r"\d{1,3}%"}
IMG_SRC = re.compile(r"^(/api/v1/files/files/[0-9a-f-]{32,36}/content\?inline=1|data:image/(png|jpeg|gif|webp);base64,"
                     r"[A-Za-z0-9+/=\s]+)$")
MAX_HTML = 30 * 1024 * 1024


# ─────────────────────────── safe HTML ───────────────────────────
def _style(v):
    out = []
    for part in (v or "").split(";"):
        if ":" not in part:
            continue
        k, val = (x.strip() for x in part.split(":", 1))
        k, val = k.lower(), val if k.lower() == "font-family" else val.lower()
        pat = STYLES.get(k)
        if pat and re.fullmatch(pat, val):
            out.append(f"{k}:{val}")
    return ";".join(out)


class _Clean(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.drop = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in DROP:
            if tag not in VOID and tag not in ("input", "link", "meta"):
                self.drop += 1
            return
        if self.drop or tag not in TAGS:
            return
        keep = []
        for k, v in attrs:
            v = v or ""
            if k == "style":
                st = _style(v)
                if st:
                    keep.append(("style", st))
            elif k in ATTRS.get(tag, ()):
                if k == "href" and not re.match(r"^(https?:|mailto:|tel:|#|/)", v.strip(), re.I):
                    continue
                if k == "src" and not IMG_SRC.match(v.strip()):
                    continue
                if k in ("colspan", "rowspan", "start") and not v.isdigit():
                    continue
                if k == "width" and not re.fullmatch(r"\d{1,4}(%|px)?", v):
                    continue
                if k == "class" and v.strip() not in CLASSES[tag]:
                    continue
                if k == "data-note" and not (0 < len(v.strip()) <= 1500):
                    continue
                if k == "data-checked" and v not in ("true", "false"):
                    continue
                if k == "data-type" and v != "check":
                    continue
                keep.append((k, v.strip()))
        if tag == "img" and not any(k == "src" for k, _ in keep):
            return
        if tag == "a":
            keep.append(("rel", "noopener nofollow"))
            keep.append(("target", "_blank"))
        a = "".join(f' {k}="{H.escape(v, quote=True)}"' for k, v in keep)
        self.out.append(f"<{tag}{a}>")
        if tag not in VOID:
            self.stack.append(tag)

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag in DROP:
            self.drop = max(0, self.drop - 1)
            return
        if self.drop or tag not in TAGS or tag in VOID:
            return
        if tag in self.stack:
            while self.stack:
                t = self.stack.pop()
                self.out.append(f"</{t}>")
                if t == tag:
                    break

    def handle_data(self, data):
        if not self.drop:
            self.out.append(H.escape(data, quote=False))

    def close(self):
        super().close()
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def sanitize(html):
    if len(html) > MAX_HTML:
        raise ValueError("This document is too large.")
    p = _Clean()
    p.feed(html)
    return p.close()


# ─────────────────────────── a small tree, to lay the document out ───────────────────────────
class Node:
    __slots__ = ("tag", "attrs", "kids", "text")

    def __init__(self, tag, attrs=None, text=""):
        self.tag, self.attrs, self.kids, self.text = tag, attrs or {}, [], text

    def style(self, k):
        for part in self.attrs.get("style", "").split(";"):
            if ":" in part:
                a, b = part.split(":", 1)
                if a.strip() == k:
                    return b.strip()
        return ""

    def plain(self):
        if self.tag == "#text":
            return self.text
        if self.tag == "br":
            return "\n"
        return "".join(k.plain() for k in self.kids)


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        n = Node(tag, dict(attrs))
        self.stack[-1].kids.append(n)
        if tag not in VOID:
            self.stack.append(n)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].kids.append(Node("#text", text=data))


def tree(html):
    t = _Tree()
    t.feed(sanitize(html))
    t.close()
    return t.root


# ─────────────────────────── PDF ───────────────────────────
_FAMILY = {}


def _fonts(unicode):
    """Helvetica (real italics) for Latin text; DejaVu for every other alphabet."""
    if not unicode:
        return {"n": "Helvetica", "b": "Helvetica-Bold", "i": "Helvetica-Oblique", "bi": "Helvetica-BoldOblique",
                "mono": "Courier", "serif": "Times-Roman"}
    if not _FAMILY:
        from pathlib import Path
        from reportlab.lib.fonts import addMapping
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        d = Path("/usr/share/fonts/truetype/dejavu")
        files = {"n": "DejaVuSans.ttf", "b": "DejaVuSans-Bold.ttf", "i": "DejaVuSans-Oblique.ttf",
                 "bi": "DejaVuSans-BoldOblique.ttf", "mono": "DejaVuSansMono.ttf", "serif": "DejaVuSerif.ttf"}
        got = {}
        for k, fn in files.items():
            if (d / fn).exists():
                name = f"EO-{k}"
                pdfmetrics.registerFont(TTFont(name, str(d / fn)))
                got[k] = name
        if "n" not in got:
            return _fonts(False)
        for k in ("b", "i", "bi"):
            got.setdefault(k, got["b"] if k == "bi" and "b" in got else got["n"])
        got.setdefault("mono", got["n"])
        got.setdefault("serif", got["n"])
        addMapping(got["n"], 0, 0, got["n"])
        addMapping(got["n"], 1, 0, got["b"])
        addMapping(got["n"], 0, 1, got["i"])
        addMapping(got["n"], 1, 1, got["bi"])
        _FAMILY.update(got)
    return dict(_FAMILY)


def _color(v):
    v = (v or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v
    if re.fullmatch(r"#[0-9a-fA-F]{3}", v):
        return "#" + "".join(c * 2 for c in v[1:])
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", v.split(")")[0] + ")" if v.startswith("rgb") else "")
    if m:
        return "#%02x%02x%02x" % tuple(min(255, int(x)) for x in m.groups())
    return ""


def _inline(n, F, ps=""):
    """A node's content in reportlab's paragraph markup. ps: the font it stands in"""
    from . import fonts
    ps = ps or F["n"]
    if n.tag == "#text":
        return fonts.spell(n.text, ps)
    if n.tag == "br":
        return "<br/>"
    if n.tag == "img":
        return ""
    fam = fonts.family(n.style("font-family")) if n.tag == "span" and n.style("font-family") else None
    inner = "".join(_inline(k, F, fam["n"] if fam else ps) for k in n.kids)
    t = n.tag
    if t in ("strong", "b"):
        return f"<b>{inner}</b>"
    if t in ("em", "i"):
        return f"<i>{inner}</i>"
    if t == "u":
        return f"<u>{inner}</u>"
    if t == "s":
        return f"<strike>{inner}</strike>"
    if t == "sub":
        return f"<sub>{inner}</sub>"
    if t == "sup":
        if n.attrs.get("data-note") and "notes" in F:
            F["notes"].append(n.attrs["data-note"])
            return f'<super>{len(F["notes"])}</super>'
        return f"<super>{inner}</super>"
    if t == "code":
        return f'<font face="{F["mono"]}">{inner}</font>'
    if t == "a":
        href = H.escape(n.attrs.get("href", ""), quote=True)
        return f'<a href="{href}" color="{F.get("link", "#0b5cad")}"><u>{inner}</u></a>' if href.startswith(("http", "mailto")) else inner
    if t in ("span", "mark"):
        c, bg, fs = _color(n.style("color")), _color(n.style("background-color")), n.style("font-size")
        if t == "mark" and not bg:
            bg = "#fef08a"
        attrs = ""
        if fam:
            attrs += f' face="{fam["n"]}"'
        if c:
            attrs += f' color="{c}"'
        if fs:
            size = float(re.match(r"[\d.]+", fs).group(0)) * (0.75 if fs.endswith("px") else 1)
            attrs += f' size="{max(5, min(96, size)):.1f}"'
        if bg:
            attrs += f' backColor="{bg}"'
        out = f"<font{attrs}>{inner}</font>" if attrs else inner
        return f"<b>{out}</b>" if n.style("font-weight") in ("bold", "600", "700", "800", "900") else out
    return inner


def _biggest(n):
    """The largest letters inside (points), for the room between lines"""
    top = 0.0
    for k in n.kids:
        if k.tag == "span" and k.style("font-size"):
            v = k.style("font-size")
            top = max(top, min(96, float(re.match(r"[\d.]+", v).group(0)) * (0.75 if v.endswith("px") else 1)))
        top = max(top, _biggest(k))
    return top


def _upper(n):
    """The same node in capitals"""
    c = Node(n.tag, n.attrs, n.text.upper())
    c.kids = [_upper(k) for k in n.kids]
    return c


def _rows(n):
    """[(is a heading row, [cells])] of a table"""
    out = []
    for tr in [x for sec in n.kids for x in ([sec] if sec.tag == "tr" else sec.kids) if x.tag == "tr"]:
        cells = [c for c in tr.kids if c.tag in ("td", "th")]
        if cells:
            out.append((all(c.tag == "th" for c in cells), cells))
    return out


def _span(c):
    v = c.attrs.get("colspan", "")
    return max(1, min(50, int(v))) if v.isdigit() else 1


def _shares(rows, even=False):
    """How the width of a table is shared out: what somebody set, else by what stands in the columns"""
    n = max(sum(_span(c) for c in r) for _h, r in rows)
    if even:
        return [1 / n] * n
    want, have = [3.0] * n, [0.0] * n
    for _h, r in rows[:80]:
        i = 0
        for c in r:
            if _span(c) == 1:
                text = c.plain().strip()
                want[i] = max(want[i], min(46, max([len(x) for x in text.split("\n")] or [0])), 1.5 * max([len(w) for w in text.split()] or [0]))
                if c.style("width"):
                    have[i] = float(c.style("width")[:-1]) / 100
            i += _span(c)
    w = [x ** .72 for x in want]
    w = [max(x, sum(w) * .5 / n) for x in w]
    w = [x / sum(w) for x in w]
    if any(have) and sum(have) < 1.02:
        free = max(.04 * n, 1 - sum(have))
        rest = sum(x for x, h in zip(w, have) if not h) or 1
        w = [h or x / rest * free for x, h in zip(w, have)]
    return [x / sum(w) for x in w]


def has_cover(root):
    first = next((k for k in root.kids if k.tag != "#text" or k.text.strip()), None)
    return first is not None and (first.attrs.get("class") or "").startswith("cover")


def to_pdf(content, title=""):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (CondPageBreak, HRFlowable, Image, ListFlowable, ListItem, PageBreak, Paragraph, Preformatted,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)

    from . import fonts, looks
    html = str(content.get("html") or "")
    root = tree(html)
    look = looks.clean(content.get("look"))
    mark = str(content.get("mark") or "").strip()[:40]
    F = _fonts(bool(re.search(r"[^\x00-\xff]", root.plain() + (content.get("header") or "") + (content.get("footer") or "") + mark)))
    F["notes"] = []
    A, Hd = "#3b82f6", F
    if look:
        A = look["accent"]
        F = {**F, **fonts.faces(look["body"], F), "link": looks.readable(A)}
        Hd = {**F, **fonts.faces(look["head"], F)}
    page = content.get("page") or {}
    size = letter if page.get("size") == "letter" else A4
    if page.get("orient") == "landscape":
        size = landscape(size)
    margin = max(8, min(50, float(page.get("margin") or 20))) * mm
    hb = Hd["b"] if not look or look["w"] >= 600 else Hd["n"]
    if look:
        z, line, ink = look["size"], look["line"], look["ink"]
        base = ParagraphStyle("n", fontName=F["n"], fontSize=z, leading=z * line, spaceAfter=look["gap"], textColor=look["text"], splitLongWords=1)
        sizes = {"h1": z * (3.1 if look["title"] == "big" else 2.25), "h2": z * (1.18 if look["h2"] == "caps" else 1.5), "h3": z * 1.22, "h4": z * 1.05}
        heads = {k: ParagraphStyle(k, parent=base, fontName=hb, fontSize=v, leading=v * 1.2, spaceBefore=z * {"h1": .4, "h2": 1.1, "h3": .9, "h4": .7}[k], spaceAfter=z * .5, keepWithNext=1,
                                   textColor=A if k == "h2" and look["h2"] in ("caps", "tag") else ink, alignment=TA_CENTER if k == "h1" and look["title"] == "center" else TA_LEFT)
                 for k, v in sizes.items()}
    else:
        z = 11
        base = ParagraphStyle("n", fontName=F["n"], fontSize=11, leading=15.5, spaceAfter=6, textColor="#1f2937", splitLongWords=1)
        heads = {"h1": ParagraphStyle("h1", parent=base, fontName=F["b"], fontSize=22, leading=27, spaceBefore=10, spaceAfter=8, textColor="#0f172a", keepWithNext=1),
                 "h2": ParagraphStyle("h2", parent=base, fontName=F["b"], fontSize=16, leading=21, spaceBefore=10, spaceAfter=6, textColor="#0f172a", keepWithNext=1),
                 "h3": ParagraphStyle("h3", parent=base, fontName=F["b"], fontSize=13, leading=17, spaceBefore=8, spaceAfter=4, keepWithNext=1),
                 "h4": ParagraphStyle("h4", parent=base, fontName=F["b"], fontSize=11.5, leading=15, spaceBefore=6, keepWithNext=1)}
    cz = z * .9 if look else 9.5
    S = {"p": base, **heads,
         "blockquote": ParagraphStyle("q", parent=base, fontName=F["i"], textColor="#4b5563"),
         "pre": ParagraphStyle("pre", parent=base, fontName=F["mono"], fontSize=9, leading=12, backColor="#f3f4f6",
                               borderPadding=6, spaceBefore=4, spaceAfter=8),
         "lead": ParagraphStyle("lead", parent=base, fontSize=z * 1.22, leading=z * 1.22 * 1.45, textColor=looks.mix(look["ink"], "#ffffff", .8) if look else "#475569", spaceAfter=z),
         "small": ParagraphStyle("small", parent=base, fontSize=z * .82, leading=z * .82 * 1.4, textColor="#6b7280"),
         "cell": ParagraphStyle("cell", parent=base, fontSize=cz, leading=cz * 1.32, spaceAfter=0)}
    width = size[0] - 2 * margin - 12
    can_split = {"splitInRow": 1} if "splitInRow" in inspect.signature(Table.__init__).parameters else {}       # a row taller than a page
    align = {"center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY, "left": TA_LEFT}

    def para(n, style):
        st = style
        a, ml, lh, big = n.style("text-align"), n.style("margin-left"), n.style("line-height"), _biggest(n)
        if a or ml or lh or big > style.fontSize:
            lead = style.fontSize * float(lh) if lh else style.leading
            if big > style.fontSize:
                lead = max(lead, big * (float(lh) if lh else 1.25))
            st = ParagraphStyle(f"x{id(n)}", parent=style, alignment=align.get(a, style.alignment), leading=lead,
                                leftIndent=style.leftIndent + (float(re.match(r"\d+", ml).group(0)) * (0.75 if ml.endswith("px") else 11) if ml else 0))
        seen = len(F["notes"])
        text = "".join(_inline(k, F, st.fontName) for k in n.kids).strip() or "&nbsp;"
        try:
            return Paragraph(text, st)
        except ValueError:                              # markup reportlab will not take: the words alone
            del F["notes"][seen:]
            return Paragraph(H.escape(n.plain()), st)

    def heading(n, t, maxw, st=None):
        """A heading the way the look draws it"""
        st = st or S[t]
        how = (look["title"] if t == "h1" else look["h2"] if t == "h2" else "plain") if look else "plain"
        if how == "caps":
            n = _upper(n)
        if how == "band":
            st = ParagraphStyle("band", parent=st, textColor=looks.ink("@on", {"accent": A, "bg": "#ffffff", "fg": "#111111", "accent2": A, "title": A}), spaceAfter=0, spaceBefore=0)
        q = para(n, st)
        if how in ("bar", "band"):
            q.spaceAfter = q.spaceBefore = 0
            q.style = ParagraphStyle(f"b{id(q)}", parent=q.style, spaceAfter=0, spaceBefore=0)
            tb = Table([[[q]]], colWidths=[maxw], spaceBefore=st.spaceBefore or z * .6, spaceAfter=z * .8)
            pad = 12 if t == "h1" else 8
            tb.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), pad), ("TOPPADDING", (0, 0), (-1, -1), z * .9 if how == "band" else 1), ("BOTTOMPADDING", (0, 0), (-1, -1), z if how == "band" else 3),
                                    *([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(A))] if how == "band" else [("LINEBEFORE", (0, 0), (0, 0), 5 if t == "h1" else 3.2, colors.HexColor(A))])]))
            tb.keepWithNext = 1
            return [tb]
        if how in ("rule", "under"):
            hr = HRFlowable(width="100%", color=A, thickness=2 if how == "rule" else .8, spaceBefore=0, spaceAfter=z * .8)
            q.keepWithNext = hr.keepWithNext = 1
            return [q, hr]
        return [q]

    def image(n, maxw):
        src = n.attrs.get("src", "")
        data = _image_bytes(src)
        if not data:
            return None
        try:
            from PIL import Image as PI
            im = PI.open(io.BytesIO(data))
            iw, ih = im.size
        except Exception:                                # noqa: BLE001 — not a picture
            return None
        w = n.attrs.get("width", "") or n.style("width")
        tw = maxw * (float(w[:-1]) / 100) if w.endswith("%") else min(maxw, float(re.sub(r"\D", "", w) or iw) * 0.75)
        tw = min(tw, maxw)
        th = tw * ih / iw
        if th > size[1] - 2 * margin - 40:
            th = size[1] - 2 * margin - 40
            tw = th * iw / ih
        return Image(io.BytesIO(data), width=tw, height=th)

    def kind_of(n):
        return S.get(n.attrs.get("class") or "") or S["p"]

    def cover(n):
        """The first page, full of colour"""
        light = n.attrs.get("class") == "cover light"
        bg = looks.mix(A, "#ffffff", .12) if light else A if look else "#0f4c5c"
        fg = (look["ink"] if look else "#0f172a") if light or not looks.dark(bg) else "#ffffff"
        held = dict(S)
        big = z * 3.4
        S["h1"] = ParagraphStyle("c1", parent=S["h1"], fontSize=big, leading=big * 1.12, textColor=fg, alignment=TA_LEFT, spaceAfter=z * 1.4)
        S["h2"] = ParagraphStyle("c2", parent=S["h2"], textColor=fg, fontSize=z * 1.6, leading=z * 2)
        for k in ("p", "lead", "small"):
            S[k] = ParagraphStyle("c" + k, parent=S[k], textColor=fg)
        inner = []
        for k in n.kids:
            if k.tag in ("h1", "h2", "h3", "h4"):
                inner.append(para(k, S[k.tag] if k.tag in ("h1", "h2") else S["h2"]))
            elif k.tag in BLOCKS:
                inner += [para(k, S.get(k.attrs.get("class") or "", S["p"]))] if k.tag == "p" and not any(x.tag == "img" for x in k.kids) else blocks([k], width - 64)
        S.clear()
        S.update(held)
        tall = size[1] - 2 * margin - 14
        need = sum(f.wrap(width - 64, 10000)[1] + 12 for f in inner)
        tb = Table([[inner or [Paragraph("&nbsp;", base)]]], colWidths=[width], rowHeights=[tall] if need < tall - 80 else None)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 34), ("RIGHTPADDING", (0, 0), (-1, -1), 30),
                                ("TOPPADDING", (0, 0), (-1, -1), 30), ("BOTTOMPADDING", (0, 0), (-1, -1), 30), *([("LINEBEFORE", (0, 0), (0, 0), 8, colors.HexColor(A))] if light else [])]))
        return [tb, PageBreak()]

    def tall(cells):
        """May a row break inside? Only one that takes much of a page: [(things, width)]"""
        room = size[1] - 2 * margin - 12
        return can_split if any(sum(f.wrapOn(None, w, 100000)[1] + f.getSpaceAfter() for f in fl) > room * .35 for fl, w in cells) else {}

    def boxed(inner, maxw, style, pad):
        """Things in one box. Each has a row of its own, so that a long box goes on on the next page; a heading stays with what follows."""
        rows = []
        for f in inner:
            if isinstance(f, PageBreak):
                continue
            if rows and getattr(rows[-1][-1], "getKeepWithNext", lambda: 0)():
                rows[-1].append(f)
            else:
                rows.append([f])
        rows = rows or [[Paragraph("&nbsp;", base)]]
        tb = Table([[r] for r in rows], colWidths=[maxw], **tall([(r, maxw - 26) for r in rows]))
        last = len(rows) - 1
        tb.setStyle(TableStyle([*style, ("TOPPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, 0), pad), ("BOTTOMPADDING", (0, last), (-1, last), pad),
                                *[("BOTTOMPADDING", (0, i), (-1, i), max(0, r[-1].getSpaceAfter())) for i, r in enumerate(rows[:-1])],
                                *[("TOPPADDING", (0, i), (-1, i), max(0, r[0].getSpaceBefore() - rows[i - 1][-1].getSpaceAfter())) for i, r in enumerate(rows) if i]]))
        return tb

    def blocks(nodes, maxw):
        out, inline = [], []

        def flush():
            if inline:
                holder = Node("p", {})
                holder.kids = inline[:]
                if holder.plain().strip():
                    out.append(para(holder, S["p"]))
                inline.clear()
        for n in nodes:
            t = n.tag
            if t == "#text" or t not in BLOCKS:
                if t == "#text" and not n.text.strip() and not inline:
                    continue
                inline.append(n)
                continue
            flush()
            if t in ("p", "h1", "h2", "h3", "h4"):
                imgs = [k for k in n.kids if k.tag == "img"]
                if n.plain().strip() or not imgs:
                    if t == "p":
                        out.append(para(n, kind_of(n)))
                    else:
                        out.extend(heading(n, t, maxw))
                for k in imgs:
                    im = image(k, maxw)
                    if im:
                        out.append(im)
            elif t == "blockquote":
                inner = [para(k, S["blockquote"]) if k.tag == "p" else x for k in n.kids if k.tag in BLOCKS for x in ([None] if k.tag == "p" else blocks([k], maxw - 14))] or [para(n, S["blockquote"])]
                out.append(CondPageBreak(z * 7))
                out.append(boxed(inner, maxw, [("LINEBEFORE", (0, 0), (0, -1), 2.5, colors.HexColor(A if look else "#cbd5e1")), ("LEFTPADDING", (0, 0), (-1, -1), 10)], 3))
            elif t == "div" and n.attrs.get("class") == "pb":
                out.append(PageBreak())
            elif t == "div" and (n.attrs.get("class") or "").startswith("cover"):
                out.extend(cover(n))
            elif t == "div" and (n.attrs.get("class") or "").startswith("callout"):
                bg, line = {"callout warn": ("#fffbeb", "#f59e0b"), "callout ok": ("#f0fdf4", "#22c55e")}.get(
                    n.attrs.get("class"), (looks.mix(A, "#ffffff", .1), A) if look else ("#eff6ff", "#3b82f6"))
                inner = blocks(n.kids, maxw - 26) or [para(n, base)]
                out.append(CondPageBreak(z * 7))
                out.append(boxed(inner, maxw, [("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)), ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(line)),
                                               ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 10)], 6))
                out.append(Spacer(1, 6))
            elif t == "div":
                out.extend(blocks(n.kids, maxw))
            elif t == "pre":
                out.append(Preformatted(n.plain(), S["pre"]))
            elif t == "hr":
                out.append(HRFlowable(width="100%", color="#d1d5db", thickness=0.8, spaceBefore=6, spaceAfter=8))
            elif t == "img":
                im = image(n, maxw)
                if im:
                    out.append(im)
            elif t in ("ul", "ol"):
                out.append(lst(n, maxw))
            elif t == "table":
                tb = table(n, maxw)
                if tb:
                    out.append(tb)
                    out.append(Spacer(1, 6))
            elif t == "li":
                out.append(para(n, base))
        flush()
        return out

    def lst(n, maxw):
        items = []
        check = n.attrs.get("data-type") == "check"
        for li in [k for k in n.kids if k.tag == "li"]:
            sub = [k for k in li.kids if k.tag in ("ul", "ol")]
            head = Node("p", li.attrs)
            head.kids = [k for k in li.kids if k.tag not in ("ul", "ol")]
            if check:
                mark = "☑" if li.attrs.get("data-checked") == "true" else "☐"
                head.kids.insert(0, Node("#text", text=mark + " "))
            flows = [para(head, S["p"])] + [lst(s, maxw - 18) for s in sub]
            items.append(ListItem(flows, leftIndent=18, value=None))
        if check:
            return ListFlowable(items, bulletType="bullet", start="", leftIndent=14)
        if n.tag == "ol":
            return ListFlowable(items, bulletType="1", start=int(n.attrs.get("start") or 1), leftIndent=18,
                                bulletFontName=F["n"], bulletFontSize=z * .95)
        return ListFlowable(items, bulletType="bullet", start="•", leftIndent=16, bulletFontSize=z * .8, bulletColor=A if look else "#1f2937")

    def table(n, maxw):
        rows = _rows(n)
        if not rows:
            return None
        how = (n.attrs.get("class") or "")[2:] or (look["table"] if look else "grid")
        free = how in ("plain", "cols", "stats", "sign")
        share = _shares(rows, free)
        cols = len(share)
        cw = [maxw * x for x in share]
        head_ink = looks.ink("@on", {"accent": A, "bg": "#ffffff", "fg": "#111111", "accent2": A, "title": A}) if how == "band" else (looks.readable(A) if how in ("lines", "stripes") and look else None)
        data, st = [], [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        for y, (is_head, r) in enumerate(rows):
            line, x = [], 0
            for c in r:
                n_, w = _span(c), 0
                w = sum(cw[x:x + n_])
                cell = S["cell"]
                if c.tag == "th":
                    cell = ParagraphStyle("th", parent=cell, fontName=F["b"], **({"textColor": head_ink} if head_ink else {}))
                elif how == "stats":
                    cell = ParagraphStyle("stat", parent=base, alignment=TA_CENTER, spaceAfter=2)
                elif how in ("cols", "plain"):
                    cell = base
                if c.style("text-align"):
                    cell = ParagraphStyle(f"ca{id(c)}", parent=cell, alignment=align.get(c.style("text-align"), 0))
                held, S["p"] = S["p"], cell
                if any(k.tag in BLOCKS for k in c.kids):
                    fl = []
                    for k in c.kids:
                        if k.tag == "p" and not any(q.tag == "img" for q in k.kids):
                            fl.append(para(k, S[k.attrs["class"]] if k.attrs.get("class") in S else cell))
                        elif k.tag in ("h1", "h2", "h3") and how == "stats":
                            fl.append(para(k, ParagraphStyle("sn", parent=S[k.tag], alignment=TA_CENTER, textColor=looks.readable(A) if look else "#0f172a", fontSize=z * 2.4, leading=z * 2.8, spaceBefore=0, spaceAfter=2)))
                        elif k.tag in BLOCKS or k.plain().strip():
                            fl += blocks([k], w - 12)
                else:
                    fl = [para(c, cell)]
                S["p"] = held
                line.append(fl)
                line += [""] * (n_ - 1)
                if n_ > 1:
                    st.append(("SPAN", (x, y), (min(cols, x + n_) - 1, y)))
                bg = _color(c.style("background-color"))
                if bg:
                    st.append(("BACKGROUND", (x, y), (min(cols, x + n_) - 1, y), colors.HexColor(bg)))
                x += n_
            line = (line + [""] * cols)[:cols]
            data.append(line)
            if is_head and not free:
                st.insert(0, ("BACKGROUND", (0, y), (-1, y), colors.HexColor(A if how == "band" else looks.mix(A, "#ffffff", .1) if look and how == "grid" else "#f1f5f9")) if how in ("band", "grid") else ("LINEBELOW", (0, y), (-1, y), 1.4, colors.HexColor(A if look else "#334155")))
            elif how == "stripes" and y % 2 == 0:
                st.insert(0, ("BACKGROUND", (0, y), (-1, y), colors.HexColor(looks.mix(A, "#ffffff", .08) if look else "#f8fafc")))
        if how in ("grid", "band"):
            st.append(("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")))
        elif how == "lines":
            st.append(("LINEBELOW", (0, 0), (-1, -1), .5, colors.HexColor("#d4d4d8")))
        elif how == "cols":
            st += [("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (-1, 0), (-1, -1), 0), ("LEFTPADDING", (1, 0), (-1, -1), 12)]
        elif how == "stats":
            st += [("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(looks.mix(A, "#ffffff", .1) if look else "#f1f5f9")), ("INNERGRID", (0, 0), (-1, -1), 5, colors.white), ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]
        elif how == "sign":
            st += [("LINEABOVE", (i, y), (i, y), .8, colors.HexColor("#475569")) for y in range(len(rows)) for i in range(0, cols, 1) if "".join(c.plain() for c in rows[y][1][i:i + 1]).strip()]
        tb = Table(data, colWidths=cw, repeatRows=1 if rows[0][0] and len(rows) > 1 else 0, spaceBefore=36 if how == "sign" else 2, **tall([(c, w - 12) for r in data for c, w in zip(r, cw) if c]))
        tb.setStyle(TableStyle(st))
        return tb

    story = blocks(root.kids, width) or [Paragraph("&nbsp;", base)]
    if F["notes"]:
        story += [Spacer(1, 14), HRFlowable(width="30%", color="#9ca3af", thickness=.6, hAlign="LEFT", spaceAfter=5)]
        story += [Paragraph(f"<super>{i}</super> {fonts.spell(x, F['n'])}", S["small"]) for i, x in enumerate(F["notes"], 1)]
    while len(story) > 1 and isinstance(story[-1], PageBreak):
        story.pop()
    buf = io.BytesIO()
    header, footer, numbers = (content.get("header") or "").strip(), (content.get("footer") or "").strip(), \
        content.get("numbers", True)
    bare = has_cover(root)

    def deco(c, doc):
        c.saveState()
        if mark:
            face = Hd["b"]
            fs = min(150, .82 * (size[0] ** 2 + size[1] ** 2) ** .5 / max(1, c.stringWidth(mark, face, 1)))
            c.saveState()
            c.translate(size[0] / 2, size[1] / 2)
            c.rotate(50 if size[1] > size[0] else 32)
            c.setFont(face, fs)
            c.setFillColor(colors.HexColor(A if look else "#64748b"), alpha=.11)
            c.drawCentredString(0, -fs * .35, mark)
            c.restoreState()
        if not (bare and doc.page == 1):
            c.setFont(F["n"], 8.5)
            c.setFillGray(0.4)
            if header:
                c.drawString(margin, size[1] - margin / 2 - 3, header[:150])
            if footer:
                c.drawString(margin, margin / 2 - 3, footer[:150])
            if numbers and numbers != "of":
                c.drawRightString(size[0] - margin, margin / 2 - 3, f"{doc.page}")
        c.restoreState()

    class Counted(Canvas):
        """“Page 2 of 9” is known only at the end."""
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.kept = []

        def showPage(self):
            self.kept.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            n = len(self.kept)
            for st in self.kept:
                self.__dict__.update(st)
                if not (bare and self._pageNumber == 1):
                    self.setFont(F["n"], 8.5)
                    self.setFillGray(0.4)
                    self.drawRightString(size[0] - margin, margin / 2 - 3, f"Page {self._pageNumber} of {n}")
                super().showPage()
            super().save()
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=margin, rightMargin=margin, topMargin=margin,
                            bottomMargin=margin, title=title or "Document", author="EasyOffice")
    doc.build(story, onFirstPage=deco, onLaterPages=deco, **({"canvasmaker": Counted} if numbers == "of" else {}))
    return buf.getvalue()


# Who is exporting: a document may point at any picture in Files by its id, so a picture is read only when this
# person may see it (otherwise a document could carry someone else's photo out in a PDF). Nobody → no pictures.
VIEWER = contextvars.ContextVar("office_viewer", default=None)


@contextlib.contextmanager
def as_user(user):
    tok = VIEWER.set(user)
    try:
        yield
    finally:
        VIEWER.reset(tok)


def _image_bytes(src):
    if src.startswith("data:image/"):
        try:
            return base64.b64decode(src.split(",", 1)[1])
        except (ValueError, IndexError):
            return None
    m = re.match(r"^/api/v1/files/files/([0-9a-f-]{32,36})/content", src)
    if m:
        from apps.files import storage
        from apps.files.models import File
        from apps.files import access
        user = VIEWER.get()
        f = File.objects.filter(pk=m.group(1), trashed_at=None, kind="image").select_related("blob", "folder").first()
        if f is None or user is None or not access.can(access.file_level(user, f), "view"):
            return None
        if f.size < 25 * 1024 * 1024:
            try:
                return storage.read_bytes(f.blob)
            except Exception:                            # noqa: BLE001 — a drive that is away
                return None
    return None


# ─────────────────────────── Word (.docx) ───────────────────────────
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')


def _x(s):
    return H.escape(s or "", quote=True)


class _Docx:
    def __init__(self, look=None):
        self.rels, self.media, self.nums, self.pic = [], [], [], 0
        self.look, self.notes, self.base = look, [], {}

    def rel(self, typ, target, external=False):
        rid = f"rId{len(self.rels) + 10}"
        self.rels.append((rid, typ, target, external))
        return rid

    def runs(self, n, fmt=None):
        fmt = dict(self.base if fmt is None else fmt)
        t = n.tag
        if t == "#text":
            text = n.text
            if not text:
                return ""
            pr = '<w:rStyle w:val="Hyperlink"/>' if fmt.get("link") else ""
            if fmt.get("mono") or fmt.get("font"):
                face = _x(fmt.get("font") or "Consolas")
                pr += f'<w:rFonts w:ascii="{face}" w:hAnsi="{face}" w:cs="{face}"/>'
            if fmt.get("b"):
                pr += "<w:b/>"
            if fmt.get("i"):
                pr += "<w:i/>"
            if fmt.get("caps"):
                pr += "<w:caps/>"
            if fmt.get("s"):
                pr += "<w:strike/>"
            if fmt.get("color"):
                pr += f'<w:color w:val="{fmt["color"][1:]}"/>'
            if fmt.get("sz"):
                pr += f'<w:sz w:val="{int(fmt["sz"] * 2)}"/>'
            if fmt.get("u"):
                pr += '<w:u w:val="single"/>'
            if fmt.get("bg"):
                pr += f'<w:shd w:val="clear" w:color="auto" w:fill="{fmt["bg"][1:]}"/>'
            if fmt.get("va"):
                pr += f'<w:vertAlign w:val="{fmt["va"]}"/>'
            parts = text.split("\n")
            out = []
            for i, part in enumerate(parts):
                if i:
                    out.append(f"<w:r><w:rPr>{pr}</w:rPr><w:br/></w:r>")
                if part:
                    out.append(f'<w:r><w:rPr>{pr}</w:rPr><w:t xml:space="preserve">{_x(part)}</w:t></w:r>')
            return "".join(out)
        if t == "br":
            return "<w:r><w:br/></w:r>"
        if t == "img":
            return self.image(n)
        if t in ("strong", "b"):
            fmt["b"] = True
        elif t in ("em", "i"):
            fmt["i"] = True
        elif t == "u":
            fmt["u"] = True
        elif t == "s":
            fmt["s"] = True
        elif t == "code":
            fmt["mono"] = True
        elif t == "sub":
            fmt["va"] = "subscript"
        elif t == "sup":
            if n.attrs.get("data-note"):
                self.notes.append(n.attrs["data-note"])
                return f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="{len(self.notes) + 1}"/></w:r>'
            fmt["va"] = "superscript"
        elif t in ("span", "mark"):
            from .fonts import SAME
            from .looks import font
            fam = n.style("font-family")
            if fam:
                fmt["font"] = font(SAME.get(fam.strip().lower(), fam)) or fam.split(",")[0].strip(" \"'")
            if n.style("font-weight") in ("bold", "600", "700", "800", "900"):
                fmt["b"] = True
            c, bg, fs = _color(n.style("color")), _color(n.style("background-color")), n.style("font-size")
            if c:
                fmt["color"] = c
            if bg or t == "mark":
                fmt["bg"] = bg or "#fef08a"
            if fs:
                fmt["sz"] = float(re.match(r"[\d.]+", fs).group(0)) * (0.75 if fs.endswith("px") else 1)
        elif t == "a":
            href = n.attrs.get("href", "")
            inner = "".join(self.runs(k, {**fmt, "link": True, "color": "#0b5cad", "u": True}) for k in n.kids)
            if href.startswith(("http", "mailto")):
                rid = self.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", href, True)
                return f'<w:hyperlink r:id="{rid}">{inner}</w:hyperlink>'
            return inner
        return "".join(self.runs(k, fmt) for k in n.kids)

    def image(self, n):
        data = _image_bytes(n.attrs.get("src", ""))
        if not data:
            return ""
        try:
            from PIL import Image as PI
            im = PI.open(io.BytesIO(data))
            iw, ih = im.size
            fmt = (im.format or "PNG").lower()
        except Exception:                                # noqa: BLE001
            return ""
        ext = {"jpeg": "jpeg", "png": "png", "gif": "gif"}.get(fmt)
        if not ext:
            b = io.BytesIO()
            im.convert("RGBA").save(b, "PNG")
            data, ext = b.getvalue(), "png"
        self.pic += 1
        name = f"image{self.pic}.{ext}"
        self.media.append((name, data))
        rid = self.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", f"media/{name}")
        maxw = 6.3 * 914400
        w = n.attrs.get("width", "")
        cx = maxw * float(w[:-1]) / 100 if w.endswith("%") else min(maxw, iw * 9525)
        cy = cx * ih / iw
        cx, cy = int(cx), int(cy)
        return (f'<w:r><w:drawing><wp:inline><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{self.pic}" '
                f'name="Picture {self.pic}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{self.pic}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>'
                f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect">'
                f'<a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')

    def para(self, n, style="", num=None, lvl=0, extra=""):
        style = style or {"lead": "Lead", "small": "Small"}.get(n.attrs.get("class") or "", "")
        a = {"center": "center", "right": "right", "justify": "both"}.get(n.style("text-align"))
        ml = n.style("margin-left")
        pr = f'<w:pStyle w:val="{style}"/>' if style else ""
        if num is not None:
            pr += f'<w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="{num}"/></w:numPr>'
        if n.style("line-height"):
            pr += f'<w:spacing w:line="{int(float(n.style("line-height")) * 220)}" w:lineRule="auto"/>'
        if ml and num is None:
            px = float(re.match(r"\d+", ml).group(0)) * (1 if ml.endswith("px") else 16)
            pr += f'<w:ind w:left="{int(px * 15)}"/>'
        if a:
            pr += f'<w:jc w:val="{a}"/>'
        return f"<w:p><w:pPr>{pr}</w:pPr>{extra}{''.join(self.runs(k) for k in n.kids)}</w:p>"

    def blocks(self, nodes, lvl=0):
        out, inline = [], []

        def flush():
            if inline:
                p = Node("p")
                p.kids = inline[:]
                if p.plain().strip():
                    out.append(self.para(p))
                inline.clear()
        for n in nodes:
            t = n.tag
            if t == "#text" or t not in BLOCKS:
                if t == "#text" and not n.text.strip() and not inline:
                    continue
                inline.append(n)
                continue
            flush()
            if t == "p":
                out.append(self.para(n))
            elif t in ("h1", "h2", "h3", "h4"):
                out.append(self.para(n, f"Heading{t[1]}"))
            elif t == "blockquote":
                kids = [k for k in n.kids if k.tag in BLOCKS] or [n]
                for k in kids:
                    out.append(self.para(k if k is not n else n, "Quote"))
            elif t == "pre":
                for line in n.plain().split("\n"):
                    out.append(f'<w:p><w:pPr><w:pStyle w:val="Code"/></w:pPr><w:r><w:t xml:space="preserve">{_x(line)}</w:t></w:r></w:p>')
            elif t == "hr":
                out.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="CBD5E1"/></w:pBdr></w:pPr></w:p>')
            elif t == "div" and n.attrs.get("class") == "pb":
                out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
            elif t == "div" and (n.attrs.get("class") or "").startswith(("cover", "callout")):
                out.extend(self.box(n))
            elif t == "div":
                out.extend(self.blocks(n.kids, lvl))
            elif t == "img":
                p = Node("p")
                p.kids = [n]
                out.append(self.para(p))
            elif t in ("ul", "ol"):
                out.extend(self.lst(n, 0))
            elif t == "table":
                out.append(self.table(n))
            elif t == "li":
                out.append(self.para(n, "ListParagraph"))
        flush()
        return out

    def lst(self, n, lvl, num=None):
        check = n.attrs.get("data-type") == "check"
        if num is None:
            self.nums.append("decimal" if n.tag == "ol" else "bullet")
            num = len(self.nums)
        out = []
        for li in [k for k in n.kids if k.tag == "li"]:
            head = Node("p", li.attrs)
            head.kids = [k for k in li.kids if k.tag not in ("ul", "ol")]
            if check:
                head.kids.insert(0, Node("#text", text=("☑ " if li.attrs.get("data-checked") == "true" else "☐ ")))
                out.append(self.para(head, "ListParagraph"))
            else:
                out.append(self.para(head, "ListParagraph", num, min(lvl, 8)))
            for sub in [k for k in li.kids if k.tag in ("ul", "ol")]:
                out.extend(self.lst(sub, lvl + 1, num if sub.tag == n.tag else None))
        return out

    def box(self, n):
        """A callout or the cover: a table of one cell with its colour"""
        from . import looks
        kind = n.attrs.get("class") or ""
        A = self.look["accent"] if self.look else ("#0f4c5c" if kind.startswith("cover") else "#3b82f6")
        cover, held = kind.startswith("cover"), self.base
        if cover:
            light = kind == "cover light"
            bg, line = (looks.mix(A, "#ffffff", .12) if light else A), A
            self.base = {} if light else {"color": "#ffffff" if looks.dark(bg) else "#111111"}
        else:
            bg, line = {"callout warn": ("#fffbeb", "#f59e0b"), "callout ok": ("#f0fdf4", "#22c55e")}.get(kind, (looks.mix(A, "#ffffff", .1), A) if self.look else ("#eff6ff", "#3b82f6"))
        inner = []
        for k in n.kids:
            if cover and k.tag == "h1":
                sz = (self.look["size"] if self.look else 11) * 3.4
                held2, self.base = self.base, {**self.base, "sz": sz, "b": not self.look or self.look["w"] >= 600, **({"font": self.look["head"]} if self.look else {})}
                inner.append(self.para(k))
                self.base = held2
            elif k.tag == "#text" and not k.text.strip():
                continue
            else:
                inner += self.blocks([k])
        self.base = held
        high = f'<w:trPr><w:trHeight w:val="{getattr(self, "tall", 12000)}" w:hRule="atLeast"/></w:trPr>' if cover else ""
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders><w:left w:val="single" w:sz="{0 if cover and kind == "cover" else 24}" w:space="0" w:color="{line[1:]}"/></w:tblBorders>'
               f'<w:tblCellMar><w:top w:w="100" w:type="dxa"/><w:left w:w="{500 if cover else 200}" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/><w:right w:w="{400 if cover else 160}" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid><w:gridCol w:w="9000"/></w:tblGrid>'
               f'<w:tr>{high}<w:tc><w:tcPr><w:tcW w:w="5000" w:type="pct"/><w:shd w:val="clear" w:color="auto" w:fill="{bg[1:].upper()}"/>{"<w:vAlign w:val=" + chr(34) + "center" + chr(34) + "/>" if cover else ""}</w:tcPr>{"".join(inner) or "<w:p/>"}</w:tc></w:tr></w:tbl>']
        out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>' if cover else '<w:p><w:pPr><w:spacing w:after="0" w:line="120" w:lineRule="exact"/></w:pPr></w:p>')
        return out

    def table(self, n):
        from . import looks
        rows = _rows(n)
        if not rows:
            return "<w:p/>"
        L = self.look
        A = L["accent"] if L else "#334155"
        how = (n.attrs.get("class") or "")[2:] or (L["table"] if L else "grid")
        free = how in ("plain", "cols", "stats", "sign")
        share = _shares(rows, free)
        cw = [int(9000 * x) for x in share]
        on = "#ffffff" if looks.dark(A) else "#111111"
        body = []
        for y, (is_head, r) in enumerate(rows):
            cells, x = [], 0
            for c in r:
                held = self.base
                if c.tag == "th":
                    self.base = {**held, "b": True, **({"color": on} if how == "band" else {"color": looks.readable(A)} if L and how in ("lines", "stripes") else {})}
                if how == "stats":
                    inner = []
                    for k in c.kids:
                        if k.tag in ("h1", "h2", "h3"):
                            self.base = {**held, "sz": (L["size"] if L else 11) * 2.2, "color": looks.readable(A), "b": not L or L["w"] >= 600, **({"font": L["head"]} if L else {})}
                            inner.append(self.para(k))
                        elif k.tag in BLOCKS or k.plain().strip():
                            self.base = held
                            inner += self.blocks([k])
                else:
                    inner = self.blocks(c.kids) if any(k.tag in BLOCKS for k in c.kids) else [self.para(c)]
                self.base = held
                if how == "stats":
                    inner = [p if "<w:jc " in p else p.replace("</w:pPr>", '<w:jc w:val="center"/></w:pPr>', 1) for p in inner]
                span, bg = _span(c), _color(c.style("background-color"))
                if not bg and is_head and how in ("grid", "band"):
                    bg = A if how == "band" else looks.mix(A, "#ffffff", .1) if L else "#f1f5f9"
                elif not bg and how == "stripes" and y % 2 == 0 and not is_head:
                    bg = looks.mix(A, "#ffffff", .08) if L else "#f8fafc"
                elif not bg and how == "stats":
                    bg = looks.mix(A, "#ffffff", .1) if L else "#f1f5f9"
                edge = ""
                if is_head and how in ("lines", "stripes"):
                    edge = f'<w:tcBorders><w:bottom w:val="single" w:sz="12" w:space="0" w:color="{A[1:].upper()}"/></w:tcBorders>'
                elif how == "sign" and c.plain().strip():
                    edge = '<w:tcBorders><w:top w:val="single" w:sz="6" w:space="0" w:color="475569"/></w:tcBorders>'
                tc = (f'<w:tcW w:w="{sum(cw[x:x + span])}" w:type="dxa"/>' + (f'<w:gridSpan w:val="{span}"/>' if span > 1 else "") + edge
                      + (f'<w:shd w:val="clear" w:color="auto" w:fill="{bg[1:].upper()}"/>' if bg else ""))
                if inner and inner[-1].startswith("<w:tbl>"):
                    inner.append("<w:p/>")
                cells.append(f"<w:tc><w:tcPr>{tc}</w:tcPr>{''.join(inner) or '<w:p/>'}</w:tc>")
                x += span
            body.append(f"<w:tr>{'<w:trPr><w:tblHeader/></w:trPr>' if is_head and y == 0 else ''}{''.join(cells)}</w:tr>")
        grid = "".join('<w:gridCol w:w="%d"/>' % w for w in cw)
        sides = {"grid": ("top", "left", "bottom", "right", "insideH", "insideV"), "band": ("top", "left", "bottom", "right", "insideH", "insideV"), "lines": ("bottom", "insideH")}.get(how, ())
        border = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' for s in sides)
        if how == "stats":
            border = '<w:insideV w:val="single" w:sz="48" w:space="0" w:color="FFFFFF"/>'
        return ("<w:p/><w:p/>" if how == "sign" else "") + (f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders>'
                f'<w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="20" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>'
                f'<w:tblGrid>{grid}</w:tblGrid>{"".join(body)}</w:tbl>') + '<w:p><w:pPr><w:spacing w:after="0" w:line="120" w:lineRule="exact"/></w:pPr></w:p>'


STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-GB"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="0F172A"/><w:sz w:val="40"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:color w:val="0F172A"/><w:sz w:val="30"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="160" w:after="60"/><w:outlineLvl w:val="2"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading4"><w:name w:val="heading 4"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:outlineLvl w:val="3"/></w:pPr><w:rPr><w:b/><w:sz w:val="23"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="CBD5E1"/></w:pBdr><w:ind w:left="360"/></w:pPr><w:rPr><w:i/><w:color w:val="4B5563"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Code"><w:name w:val="Code"/><w:basedOn w:val="Normal"/><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F3F4F6"/><w:spacing w:after="0"/></w:pPr><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:sz w:val="18"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="40"/><w:ind w:left="720"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Header"><w:name w:val="header"/><w:basedOn w:val="Normal"/><w:rPr><w:color w:val="6B7280"/><w:sz w:val="17"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Footer"><w:name w:val="footer"/><w:basedOn w:val="Normal"/><w:rPr><w:color w:val="6B7280"/><w:sz w:val="17"/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="0B5CAD"/><w:u w:val="single"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Lead"><w:name w:val="Lead"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="200"/></w:pPr><w:rPr><w:color w:val="475569"/><w:sz w:val="27"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Small"><w:name w:val="Small"/><w:basedOn w:val="Normal"/><w:qFormat/><w:rPr><w:color w:val="6B7280"/><w:sz w:val="18"/></w:rPr></w:style>
</w:styles>"""


def _styles_xml(look):
    """The styles of Word, wearing the look of the document"""
    if not look:
        return STYLES_XML
    from . import looks
    A, z = look["accent"], look["size"]
    on = "FFFFFF" if looks.dark(A) else "111111"

    def face(f):
        return f'<w:rFonts w:ascii="{_x(f)}" w:hAnsi="{_x(f)}" w:eastAsia="{_x(f)}" w:cs="{_x(f)}"/>'

    def head(i, size, before, how, color):
        border = ""
        if how in ("rule", "under"):
            border = f'<w:pBdr><w:bottom w:val="single" w:sz="{16 if how == "rule" else 6}" w:space="4" w:color="{A[1:].upper()}"/></w:pBdr>'
        elif how == "bar":
            border = f'<w:pBdr><w:left w:val="single" w:sz="36" w:space="8" w:color="{A[1:].upper()}"/></w:pBdr>'
        elif how == "band":
            border, color = f'<w:shd w:val="clear" w:color="auto" w:fill="{A[1:].upper()}"/>', on
        return (f'<w:style w:type="paragraph" w:styleId="Heading{i}"><w:name w:val="heading {i}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/>{border}'
                f'<w:spacing w:before="{before}" w:after="{int(z * 10)}" w:line="264" w:lineRule="auto"/>{"<w:jc w:val=" + chr(34) + "center" + chr(34) + "/>" if how == "center" else ""}<w:outlineLvl w:val="{i - 1}"/></w:pPr>'
                f'<w:rPr>{face(look["head"])}{"<w:b/>" if look["w"] >= 600 else ""}{"<w:caps/>" if how == "caps" else ""}<w:color w:val="{color}"/><w:sz w:val="{round(size * 2)}"/></w:rPr></w:style>')
    ink, tint = look["ink"][1:].upper(), A[1:].upper()
    heads = (head(1, z * (3.1 if look["title"] == "big" else 2.25), 120, look["title"], ink) + head(2, z * (1.18 if look["h2"] == "caps" else 1.5), int(z * 22), look["h2"], tint if look["h2"] in ("caps", "tag") else ink)
             + head(3, z * 1.22, int(z * 18), "plain", ink) + head(4, z * 1.05, int(z * 14), "plain", ink))
    out = re.sub(r'<w:style w:type="paragraph" w:styleId="Heading\d">.*?</w:style>\n?', "", STYLES_XML, flags=re.S)
    out = out.replace('<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/>',
                      f'{face(look["body"])}<w:color w:val="{look["text"][1:].upper()}"/><w:sz w:val="{round(z * 2)}"/><w:szCs w:val="{round(z * 2)}"/>', 1)
    out = out.replace('<w:spacing w:after="120" w:line="276" w:lineRule="auto"/>', f'<w:spacing w:after="{round(look["gap"] * 20)}" w:line="{round(look["line"] * 205)}" w:lineRule="auto"/>', 1)
    out = out.replace('w:sz="18" w:space="8" w:color="CBD5E1"', f'w:sz="18" w:space="8" w:color="{tint}"').replace('<w:sz w:val="27"/>', f'<w:sz w:val="{round(z * 2.44)}"/>')
    return out.replace('<w:style w:type="paragraph" w:styleId="Quote">', heads + '<w:style w:type="paragraph" w:styleId="Quote">', 1)


def _watermark(text, color):
    """A word across every page, the way Word keeps it: a shape behind the header"""
    return ('<w:p><w:pPr><w:pStyle w:val="Header"/></w:pPr><w:r><w:rPr><w:noProof/></w:rPr><w:pict xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">'
            '<v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" adj="10800" path="m@7,l@8,m@5,21600l@6,21600e"><v:formulas><v:f eqn="sum #0 0 10800"/><v:f eqn="prod #0 2 1"/><v:f eqn="sum 21600 0 @1"/><v:f eqn="sum 0 0 @2"/>'
            '<v:f eqn="sum 21600 0 @3"/><v:f eqn="if @0 @3 0"/><v:f eqn="if @0 21600 @1"/><v:f eqn="if @0 0 @2"/><v:f eqn="if @0 @4 21600"/></v:formulas><v:path textpathok="t" o:connecttype="rect"/><v:textpath on="t" fitshape="t"/></v:shapetype>'
            f'<v:shape id="EhsWaterMark" o:spid="_x0000_s2049" type="#_x0000_t136" style="position:absolute;margin-left:0;margin-top:0;width:{min(470, 60 + 46 * len(text))}pt;height:{max(60, min(150, 900 / max(1, len(text))))}pt;rotation:315;z-index:-251658752;'
            'mso-position-horizontal:center;mso-position-horizontal-relative:margin;mso-position-vertical:center;mso-position-vertical-relative:margin" o:allowincell="f" '
            f'fillcolor="{color}" stroked="f"><v:fill opacity=".13"/><v:textpath style="font-family:&quot;Arial&quot;;font-size:1pt" string="{_x(text)}"/></v:shape></w:pict></w:r></w:p>')


def _numbering(kinds):
    abstract, nums = [], []
    for i, kind in enumerate(kinds, start=1):
        lvls = []
        for lv in range(9):
            if kind == "bullet":
                ch = "•◦▪"[lv % 3]
                lvls.append(f'<w:lvl w:ilvl="{lv}"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="{ch}"/>'
                            f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{720 + lv * 360}" w:hanging="360"/></w:pPr></w:lvl>')
            else:
                fmt = ["decimal", "lowerLetter", "lowerRoman"][lv % 3]
                lvls.append(f'<w:lvl w:ilvl="{lv}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="%{lv + 1}."/>'
                            f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{720 + lv * 360}" w:hanging="360"/></w:pPr></w:lvl>')
        abstract.append(f'<w:abstractNum w:abstractNumId="{i}"><w:multiLevelType w:val="hybridMultilevel"/>{"".join(lvls)}</w:abstractNum>')
        nums.append(f'<w:num w:numId="{i}"><w:abstractNumId w:val="{i}"/></w:num>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' + "".join(abstract) + "".join(nums)
            + "</w:numbering>")


def to_docx(content, title=""):
    from . import looks
    look = looks.clean(content.get("look"))
    d = _Docx(look)
    root = tree(str(content.get("html") or ""))
    page = content.get("page") or {}
    w, h = (12240, 15840) if page.get("size") == "letter" else (11906, 16838)
    orient = ""
    if page.get("orient") == "landscape":
        w, h, orient = h, w, ' w:orient="landscape"'
    m = int(max(8, min(50, float(page.get("margin") or 20))) * 56.7)
    d.tall = h - 2 * m - 900
    body = "".join(d.blocks(root.kids)) or "<w:p/>"
    hdr, ftr, mark = (content.get("header") or "").strip(), (content.get("footer") or "").strip(), str(content.get("mark") or "").strip()[:40]
    bare = has_cover(root)
    parts = {}
    refs = ""
    if hdr or mark:
        rid = d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/header", "header1.xml")
        parts["word/header1.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {NS}><w:p><w:pPr>'
                                     f'<w:pStyle w:val="Header"/></w:pPr><w:r><w:t xml:space="preserve">{_x(hdr)}</w:t></w:r></w:p>{_watermark(mark, look["accent"] if look else "#64748b") if mark else ""}</w:hdr>')
        refs += f'<w:headerReference w:type="default" r:id="{rid}"/>'
    if ftr or content.get("numbers", True):
        rid = d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer", "footer1.xml")
        def field(x):
            return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {x} </w:instrText></w:r>'
                    '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
        num = ('<w:r><w:tab/></w:r><w:r><w:t xml:space="preserve">Page </w:t></w:r>' + field("PAGE") + '<w:r><w:t xml:space="preserve"> of </w:t></w:r>' + field("NUMPAGES")
               if content.get("numbers") == "of" else
               '<w:r><w:tab/></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
               '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
               if content.get("numbers", True) else "")
        parts["word/footer1.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {NS}><w:p><w:pPr>'
                                     f'<w:pStyle w:val="Footer"/><w:tabs><w:tab w:val="right" w:pos="{w - 2 * m}"/></w:tabs></w:pPr>'
                                     f'<w:r><w:t xml:space="preserve">{_x(ftr)}</w:t></w:r>{num}</w:p></w:ftr>')
        refs += f'<w:footerReference w:type="default" r:id="{rid}"/>'
    sect = (f'<w:sectPr>{refs}<w:pgSz w:w="{w}" w:h="{h}"{orient}/><w:pgMar w:top="{m}" w:right="{m}" w:bottom="{m}" '
            f'w:left="{m}" w:header="{m // 2}" w:footer="{m // 2}" w:gutter="0"/>{"<w:titlePg/>" if bare else ""}</w:sectPr>')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NS}><w:body>{body}{sect}'
                f'</w:body></w:document>')
    has_num = bool(d.nums)
    if has_num:
        d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering", "numbering.xml")
    d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "styles.xml")
    notes = ""
    if d.notes:
        d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes", "footnotes.xml")
        sep = "".join(f'<w:footnote w:type="{k}" w:id="{i}"><w:p><w:r><w:{t}/></w:r></w:p></w:footnote>' for k, i, t in (("separator", 0, "separator"), ("continuationSeparator", 1, "continuationSeparator")))
        notes = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {NS}>{sep}' + "".join(
            f'<w:footnote w:id="{i}"><w:p><w:pPr><w:pStyle w:val="Small"/></w:pPr><w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> {_x(t)}</w:t></w:r></w:p></w:footnote>'
            for i, t in enumerate(d.notes, 2)) + "</w:footnotes>")
    ext_mode = ' TargetMode="External"'
    rels = "".join(f'<Relationship Id="{rid}" Type="{typ}" Target="{_x(t)}"{ext_mode if ext else ""}/>'
                   for rid, typ, t, ext in d.rels)
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
             '<Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="gif" ContentType="image/gif"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             + ('<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>' if has_num else "")
             + ('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>' if "word/header1.xml" in parts else "")
             + ('<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>' if notes else "")
             + ('<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>' if "word/footer1.xml" in parts else "")
             + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + _x(title) + '</dc:title><dc:creator>EasyOffice</dc:creator></cp:coreProperties>')
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
        z.writestr("docProps/core.xml", core)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", _styles_xml(look))
        if notes:
            z.writestr("word/footnotes.xml", notes)
        if has_num:
            z.writestr("word/numbering.xml", _numbering(d.nums))
        for name, text in parts.items():
            z.writestr(name, text)
        z.writestr("word/_rels/document.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships '
                   f'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        for name, data in d.media:
            z.writestr(f"word/media/{name}", data)
    return b.getvalue()


# ─────────────────────────── text, Markdown, HTML ───────────────────────────
def to_text(content, title=""):
    root = tree(str(content.get("html") or ""))
    out = []

    def walk(n, depth=0):
        for k in n.kids:
            if k.tag in ("p", "h1", "h2", "h3", "h4", "blockquote", "pre"):
                out.append(k.plain().strip())
            elif k.tag in ("ul", "ol"):
                for i, li in enumerate([x for x in k.kids if x.tag == "li"], start=1):
                    head = "".join(x.plain() for x in li.kids if x.tag not in ("ul", "ol")).strip()
                    out.append("  " * depth + (f"{i}. " if k.tag == "ol" else "- ") + head)
                    sub = Node("x")
                    sub.kids = kids_of(li)
                    walk(sub, depth + 1)
            elif k.tag == "table":
                for tr in [x for s in k.kids for x in ([s] if s.tag == "tr" else s.kids) if x.tag == "tr"]:
                    out.append("\t".join(c.plain().strip() for c in tr.kids if c.tag in ("td", "th")))
            elif k.tag == "div":
                walk(k, depth)
            elif k.tag == "#text" and k.text.strip():
                out.append(k.text.strip())
    walk(root)
    return ("\n\n".join(x for x in out if x is not None) + "\n").encode()


def kids_of(li):
    return [x for x in li.kids if x.tag in ("ul", "ol")]


def _md_inline(n):
    if n.tag == "#text":
        return re.sub(r"([*_`\[\]])", r"\\\1", n.text)
    if n.tag == "br":
        return "  \n"
    inner = "".join(_md_inline(k) for k in n.kids)
    return {"strong": f"**{inner}**", "b": f"**{inner}**", "em": f"*{inner}*", "i": f"*{inner}*", "s": f"~~{inner}~~",
            "code": f"`{n.plain()}`"}.get(n.tag, f"[{inner}]({n.attrs.get('href', '')})" if n.tag == "a" else (
            f"![{n.attrs.get('alt', '')}]({n.attrs.get('src', '')})" if n.tag == "img" and not
            n.attrs.get("src", "").startswith("data:") else inner))


def to_markdown(content, title=""):
    root = tree(str(content.get("html") or ""))
    out = []

    def walk(nodes, depth=0):
        for k in nodes:
            t = k.tag
            if t in ("h1", "h2", "h3", "h4"):
                out.append("#" * int(t[1]) + " " + "".join(_md_inline(x) for x in k.kids).strip())
            elif t == "p":
                out.append("".join(_md_inline(x) for x in k.kids).strip())
            elif t == "blockquote":
                out.append("> " + k.plain().strip().replace("\n", "\n> "))
            elif t == "pre":
                out.append("```\n" + k.plain().rstrip() + "\n```")
            elif t == "hr":
                out.append("---")
            elif t in ("ul", "ol"):
                lines = []
                for i, li in enumerate([x for x in k.kids if x.tag == "li"], start=1):
                    mark = (f"{i}." if t == "ol" else "-")
                    if k.attrs.get("data-type") == "check":
                        mark = "- [x]" if li.attrs.get("data-checked") == "true" else "- [ ]"
                    lines.append("  " * depth + mark + " " + "".join(_md_inline(x) for x in li.kids if x.tag not in ("ul", "ol")).strip())
                out.append("\n".join(lines))
                for li in [x for x in k.kids if x.tag == "li"]:
                    walk(kids_of(li), depth + 1)
            elif t == "table":
                rows = [x for s in k.kids for x in ([s] if s.tag == "tr" else s.kids) if x.tag == "tr"]
                md = []
                for i, tr in enumerate(rows):
                    md.append("| " + " | ".join(c.plain().strip().replace("|", "\\|") for c in tr.kids if c.tag in ("td", "th")) + " |")
                    if i == 0:
                        md.append("|" + "---|" * len([c for c in tr.kids if c.tag in ("td", "th")]))
                out.append("\n".join(md))
            elif t == "div":
                walk(k.kids, depth)
    walk(root.kids)
    return ("\n\n".join(x for x in out if x.strip()) + "\n").encode()


def to_html_file(content, title=""):
    from . import looks
    body = sanitize(str(content.get("html") or ""))
    k = looks.clean(content.get("look")) or {**looks.named("office"), "body": "", "head": "", "accent": "#334155", "ink": "#0f172a", "text": "#1f2937", "title": "plain", "h2": "plain", "table": "grid"}
    face = {n: (f"'{k[n]}'," if k[n] else "") + "system-ui,sans-serif" for n in ("head", "body")}
    notes = re.findall(r'<sup data-note="([^"]*)"', body)
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{H.escape(title)}</title><style>'
            f'body{{font-family:{face["body"]};max-width:800px;margin:2rem auto;line-height:{k["line"]};color:{k["text"]};padding:0 1rem}}h1,h2,h3,h4{{font-family:{face["head"]};color:{k["ink"]};line-height:1.2}}'
            f'table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #cbd5e1;padding:.35rem .55rem;text-align:left;vertical-align:top}}th{{background:{looks.mix(k["accent"], "#ffffff", .1)}}}'
            'table.t-plain td,table.t-cols td,table.t-stats td,table.t-sign td{border:0}table.t-stats td{text-align:center}table.t-sign td{border-top:1px solid #475569}img{max-width:100%}'
            f'.callout{{background:{looks.mix(k["accent"], "#ffffff", .1)};border-left:4px solid {k["accent"]};padding:.6rem 1rem}}.cover{{background:{k["accent"]};color:{"#fff" if looks.dark(k["accent"]) else "#111"};padding:6rem 2rem;margin-bottom:2rem}}.cover h1{{color:inherit;font-size:3rem}}'
            '.cover.light{background:#f4f4f5;color:inherit}.lead{font-size:1.2em;opacity:.85}.small{font-size:.85em;color:#6b7280}'
            f'blockquote{{border-left:4px solid {k["accent"]};margin-left:0;padding-left:1rem;color:#4b5563}}</style></head>'
            f'<body>{body}{"<hr><ol class=" + chr(34) + "small" + chr(34) + ">" + "".join(f"<li>{n}</li>" for n in notes) + "</ol>" if notes else ""}</body></html>').encode()


# ─────────────────────────── in: Word, OpenDocument, Markdown, text, RTF, HTML ───────────────────────────
def blank_doc(html="<p></p>"):
    return {"v": 1, "html": html, "page": {"size": "A4", "orient": "portrait", "margin": 20}, "header": "", "footer": "",
            "numbers": True}


def import_doc(data, ext):
    ext = ext.lower()
    if ext == "docx":
        html = _from_docx(data)
    elif ext == "odt":
        html = _from_odt(data)
    elif ext == "md":
        html = markdown(_decode(data))
    elif ext == "html":
        html = _decode(data)
        m = re.search(r"<body[^>]*>(.*)</body>", html, re.S | re.I)
        html = m.group(1) if m else html
    elif ext == "rtf":
        from apps.files.peek import _rtf
        html = "".join(f"<p>{H.escape(p)}</p>" for p in _rtf(_decode(data)).split("\n"))
    else:
        html = "".join(f"<p>{H.escape(p)}</p>" for p in _decode(data).replace("\r", "").split("\n"))
    return blank_doc(sanitize(html) or "<p></p>")


def _decode(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RN = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A_ = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _from_docx(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    info = z.getinfo("word/document.xml")
    if info.file_size > 60 * 1024 * 1024:
        raise ValueError("This document is too large to open.")
    root = ET.fromstring(z.read(info))
    from . import looks
    rels, kinds, usual = {}, {}, ("", "22")
    if "word/styles.xml" in z.namelist() and z.getinfo("word/styles.xml").file_size < 8 * 1024 * 1024:
        rp = ET.fromstring(z.read("word/styles.xml")).find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
        if rp is not None:
            a, b = rp.find(W + "rFonts"), rp.find(W + "sz")
            usual = (looks.font(a.get(W + "ascii")) if a is not None else "", b.get(W + "val") if b is not None else "20")
    if "word/_rels/document.xml.rels" in z.namelist():
        for r in ET.fromstring(z.read("word/_rels/document.xml.rels")):
            rels[r.get("Id")] = r.get("Target", "")
    if "word/numbering.xml" in z.namelist():
        num = ET.fromstring(z.read("word/numbering.xml"))
        abstract = {}
        for an in num.findall(W + "abstractNum"):
            lvl = an.find(W + "lvl")
            fmt = lvl.find(W + "numFmt").get(W + "val") if lvl is not None and lvl.find(W + "numFmt") is not None else "bullet"
            abstract[an.get(W + "abstractNumId")] = fmt
        for n in num.findall(W + "num"):
            a = n.find(W + "abstractNumId")
            kinds[n.get(W + "numId")] = abstract.get(a.get(W + "val") if a is not None else "", "bullet")

    def run_html(r):
        pr = r.find(W + "rPr")
        text = []
        for el in r:
            if el.tag == W + "t":
                text.append(H.escape(el.text or "", quote=False))
            elif el.tag == W + "tab":
                text.append("&emsp;")
            elif el.tag in (W + "br", W + "cr"):
                text.append('<div class="pb"></div>' if el.get(W + "type") == "page" else "<br>")
            elif el.tag == W + "drawing":
                blip = el.find(f".//{A_}blip")
                if blip is not None:
                    tgt = rels.get(blip.get(RN + "embed"), "")
                    path = "word/" + tgt.lstrip("/") if not tgt.startswith("word/") else tgt
                    if path in z.namelist() and z.getinfo(path).file_size < 4 * 1024 * 1024:
                        ext = path.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
                        if ext in ("png", "jpeg", "gif"):
                            text.append(f'<img src="data:image/{ext};base64,{base64.b64encode(z.read(path)).decode()}">')
        s = "".join(text)
        if not s or pr is None:
            return s
        if pr.find(W + "b") is not None and pr.find(W + "b").get(W + "val") not in ("0", "false"):
            s = f"<strong>{s}</strong>"
        if pr.find(W + "i") is not None and pr.find(W + "i").get(W + "val") not in ("0", "false"):
            s = f"<em>{s}</em>"
        if pr.find(W + "u") is not None and pr.find(W + "u").get(W + "val") not in ("none", None):
            s = f"<u>{s}</u>"
        if pr.find(W + "strike") is not None:
            s = f"<s>{s}</s>"
        st = []
        rf, sz = pr.find(W + "rFonts"), pr.find(W + "sz")
        if rf is not None and looks.font(rf.get(W + "ascii")) and looks.font(rf.get(W + "ascii")) != usual[0]:
            st.append("font-family:" + looks.font(rf.get(W + "ascii")))
        if sz is not None and (sz.get(W + "val") or "").isdigit() and sz.get(W + "val") != usual[1]:
            st.append(f'font-size:{min(200, int(sz.get(W + "val"))) / 2:g}pt')
        if st:
            s = f'<span style="{";".join(st)}">{s}</span>'
        c = pr.find(W + "color")
        if c is not None and re.fullmatch(r"[0-9A-Fa-f]{6}", c.get(W + "val") or "") and c.get(W + "val").upper() != "000000":
            s = f'<span style="color:#{c.get(W + "val")}">{s}</span>'
        hl = pr.find(W + "highlight")
        if hl is not None and hl.get(W + "val") not in (None, "none"):
            s = f"<mark>{s}</mark>"
        return s

    def para(p):
        ppr = p.find(W + "pPr")
        style, numid, lvl, align = "", None, 0, ""
        if ppr is not None:
            ps = ppr.find(W + "pStyle")
            style = (ps.get(W + "val") or "").lower() if ps is not None else ""
            npr = ppr.find(W + "numPr")
            if npr is not None and npr.find(W + "numId") is not None:
                numid = npr.find(W + "numId").get(W + "val")
                il = npr.find(W + "ilvl")
                lvl = int(il.get(W + "val") or 0) if il is not None else 0
            jc = ppr.find(W + "jc")
            align = {"center": "center", "right": "right", "both": "justify", "end": "right"}.get(
                jc.get(W + "val") if jc is not None else "", "")
        parts = []
        for el in p:
            if el.tag == W + "r":
                parts.append(run_html(el))
            elif el.tag == W + "hyperlink":
                inner = "".join(run_html(r) for r in el.findall(W + "r"))
                href = rels.get(el.get(RN + "id"), "")
                parts.append(f'<a href="{H.escape(href, quote=True)}">{inner}</a>' if href else inner)
        text = "".join(parts)
        m = re.match(r"(?:heading|titre|überschrift)\s*(\d)", style)
        tag = "h1" if style in ("title", "titel") else (f"h{min(4, int(m.group(1)))}" if m else (
            "blockquote" if "quote" in style else "p"))
        st = f' style="text-align:{align}"' if align else ""
        return tag, text, st, numid, lvl

    out, open_list = [], None
    body = root.find(W + "body")
    for el in list(body if body is not None else []):
        if el.tag == W + "p":
            tag, text, st, numid, lvl = para(el)
            if numid and numid != "0":
                lt = "ol" if kinds.get(numid, "bullet") not in ("bullet", "none") else "ul"
                if open_list != lt:
                    if open_list:
                        out.append(f"</{open_list}>")
                    out.append(f"<{lt}>")
                    open_list = lt
                indent = ' style="margin-left:%dpx"' % (lvl * 24) if lvl and not st else ""
                out.append(f"<li{st}{indent}>{text}</li>")
                continue
            if open_list:
                out.append(f"</{open_list}>")
                open_list = None
            out.append(f"<{tag}{st}>{text}</{tag}>")
        elif el.tag == W + "tbl":
            if open_list:
                out.append(f"</{open_list}>")
                open_list = None
            rows = []
            for i, tr in enumerate(el.findall(W + "tr")):
                cells = []
                for tc in tr.findall(W + "tc"):
                    inner = "".join(f"<p>{para(p)[1]}</p>" if para(p)[1] else "" for p in tc.findall(W + "p"))
                    cells.append(f"<td>{inner}</td>")
                rows.append(f"<tr>{''.join(cells)}</tr>")
            out.append(f"<table><tbody>{''.join(rows)}</tbody></table>")
    if open_list:
        out.append(f"</{open_list}>")
    return "".join(out)


OT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
OTB = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OO = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def _from_odt(data):
    from apps.files.peek import _o_text
    z = zipfile.ZipFile(io.BytesIO(data))
    root = ET.fromstring(z.read("content.xml"))
    body = root.find(f"{OO}body/{OO}text")
    out = []

    def walk(n):
        for el in list(n):
            if el.tag == OT + "h":
                lv = min(4, int(el.get(OT + "outline-level", "1") or 1))
                out.append(f"<h{lv}>{H.escape(_o_text(el))}</h{lv}>")
            elif el.tag == OT + "p":
                out.append(f"<p>{H.escape(_o_text(el))}</p>")
            elif el.tag == OT + "list":
                out.append("<ul>")
                for it in el.findall(OT + "list-item"):
                    out.append(f"<li>{H.escape(' '.join(_o_text(p) for p in it.iter(OT + 'p')))}</li>")
                out.append("</ul>")
            elif el.tag == OTB + "table":
                rows = []
                for tr in el.iter(OTB + "table-row"):
                    rows.append("<tr>" + "".join(f"<td>{H.escape(' '.join(_o_text(p) for p in tc.iter(OT + 'p')))}</td>"
                                                 for tc in tr.findall(OTB + "table-cell")) + "</tr>")
                out.append(f"<table><tbody>{''.join(rows)}</tbody></table>")
            elif el.tag == OT + "section":
                walk(el)
    if body is not None:
        walk(body)
    return "".join(out)


def _md_in(s):
    s = H.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*", r"<em>\1</em>", s)
    s = re.sub(r"~~([^~]+)~~", r"<s>\1</s>", s)
    s = re.sub(r"\[([^\]]+)\]\(((?:https?:|mailto:)[^)\s]+)\)", r'<a href="\2">\1</a>', s)
    return s


def markdown(text):
    lines, out, i, lst = text.replace("\r", "").split("\n"), [], 0, None
    para = []

    def flush():
        if para:
            out.append(f"<p>{_md_in(' '.join(para))}</p>")
            para.clear()
    while i < len(lines):
        ln = lines[i]
        m = None
        if ln.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            out.append(f"<pre>{H.escape(chr(10).join(code))}</pre>")
        elif (m := re.match(r"^(#{1,4})\s+(.*)", ln)):
            flush()
            out.append(f"<h{len(m.group(1))}>{_md_in(m.group(2))}</h{len(m.group(1))}>")
        elif (m := re.match(r"^\s*([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?(.*)", ln)):
            flush()
            tag = "ol" if m.group(1)[0].isdigit() else "ul"
            check = bool(m.group(2))
            want = "check" if check else tag
            if lst != want:
                if lst:
                    out.append("</ol>" if lst == "ol" else "</ul>")
                out.append('<ul data-type="check">' if check else f"<{tag}>")
                lst = want
            out.append(f'<li data-checked="{"true" if check and "x" in m.group(2).lower() else "false"}">{_md_in(m.group(3))}</li>'
                       if check else f"<li>{_md_in(m.group(3))}</li>")
            i += 1
            continue
        elif ln.startswith(">"):
            flush()
            out.append(f"<blockquote><p>{_md_in(ln.lstrip('> '))}</p></blockquote>")
        elif re.match(r"^\s*(---|\*\*\*|___)\s*$", ln):
            flush()
            out.append("<hr>")
        elif re.match(r"^\|.*\|\s*$", ln):
            flush()
            rows = []
            while i < len(lines) and re.match(r"^\|.*\|\s*$", lines[i]):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    tag = "th" if not rows else "td"
                    rows.append("<tr>" + "".join(f"<{tag}>{_md_in(c)}</{tag}>" for c in cells) + "</tr>")
                i += 1
            out.append(f"<table><tbody>{''.join(rows)}</tbody></table>")
            continue
        elif not ln.strip():
            flush()
        else:
            para.append(ln.strip())
        if lst and not re.match(r"^\s*([-*+]|\d+[.)])\s+", ln):
            out.append("</ol>" if lst == "ol" else "</ul>")
            lst = None
        i += 1
    flush()
    if lst:
        out.append("</ol>" if lst == "ol" else "</ul>")
    return "".join(out)
