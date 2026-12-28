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
         "li": {"data-checked"}, "ul": {"data-type"}, "ol": {"start"}, "div": {"class"}}
STYLES = {"text-align": r"(left|center|right|justify)", "color": r"(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\))",
          "background-color": r"(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|transparent)",
          "font-size": r"\d{1,3}(\.\d{1,2})?(pt|px)", "margin-left": r"\d{1,3}(px|em)",
          "font-family": r"[\"']?[\w \-]{1,60}[\"']?(\s*,\s*[\"']?[\w \-]{1,60}[\"']?){0,6}",
          "font-weight": r"(bold|normal|[1-9]00)", "font-style": r"(italic|normal)", "letter-spacing": r"-?\d{1,2}(\.\d{1,2})?px",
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
        k, val = (x.strip().lower() for x in part.split(":", 1))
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
                if k == "class" and v not in ("pb", "callout", "callout warn", "callout ok"):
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


def _inline(n, F):
    """A node's content in reportlab's paragraph markup."""
    if n.tag == "#text":
        return H.escape(n.text, quote=False)
    if n.tag == "br":
        return "<br/>"
    if n.tag == "img":
        return ""
    inner = "".join(_inline(k, F) for k in n.kids)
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
        return f"<super>{inner}</super>"
    if t == "code":
        return f'<font face="{F["mono"]}">{inner}</font>'
    if t == "a":
        href = H.escape(n.attrs.get("href", ""), quote=True)
        return f'<a href="{href}" color="#0b5cad"><u>{inner}</u></a>' if href.startswith(("http", "mailto")) else inner
    if t in ("span", "mark"):
        c, bg, fs = _color(n.style("color")), _color(n.style("background-color")), n.style("font-size")
        if t == "mark" and not bg:
            bg = "#fef08a"
        attrs = ""
        if c:
            attrs += f' color="{c}"'
        if fs:
            size = float(re.match(r"[\d.]+", fs).group(0)) * (0.75 if fs.endswith("px") else 1)
            attrs += f' size="{max(5, min(48, size)):.1f}"'
        if bg:
            attrs += f' backColor="{bg}"'
        return f"<font{attrs}>{inner}</font>" if attrs else inner
    return inner


def to_pdf(content, title=""):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, Image, ListFlowable, ListItem, PageBreak, Paragraph, Preformatted,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)
    html = str(content.get("html") or "")
    root = tree(html)
    F = _fonts(bool(re.search(r"[^\x00-\xff]", root.plain() + (content.get("header") or "") + (content.get("footer") or ""))))
    page = content.get("page") or {}
    size = letter if page.get("size") == "letter" else A4
    if page.get("orient") == "landscape":
        size = landscape(size)
    margin = max(8, min(50, float(page.get("margin") or 20))) * mm
    base = ParagraphStyle("n", fontName=F["n"], fontSize=11, leading=15.5, spaceAfter=6, textColor="#1f2937")
    S = {"p": base,
         "h1": ParagraphStyle("h1", parent=base, fontName=F["b"], fontSize=22, leading=27, spaceBefore=10, spaceAfter=8,
                              textColor="#0f172a"),
         "h2": ParagraphStyle("h2", parent=base, fontName=F["b"], fontSize=16, leading=21, spaceBefore=10, spaceAfter=6,
                              textColor="#0f172a"),
         "h3": ParagraphStyle("h3", parent=base, fontName=F["b"], fontSize=13, leading=17, spaceBefore=8, spaceAfter=4),
         "h4": ParagraphStyle("h4", parent=base, fontName=F["b"], fontSize=11.5, leading=15, spaceBefore=6),
         "blockquote": ParagraphStyle("q", parent=base, leftIndent=14, textColor="#4b5563", borderPadding=(2, 0, 2, 8),
                                      borderColor="#d1d5db", borderWidth=0, fontName=F["i"]),
         "pre": ParagraphStyle("pre", parent=base, fontName=F["mono"], fontSize=9, leading=12, backColor="#f3f4f6",
                               borderPadding=6, spaceBefore=4, spaceAfter=8),
         "cell": ParagraphStyle("cell", parent=base, fontSize=9.5, leading=12.5, spaceAfter=0)}
    width = size[0] - 2 * margin
    align = {"center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY, "left": TA_LEFT}

    def para(n, style):
        st = style
        a, ml = n.style("text-align"), n.style("margin-left")
        if a or ml:
            st = ParagraphStyle(f"x{id(n)}", parent=style, alignment=align.get(a, style.alignment),
                                leftIndent=style.leftIndent + (float(re.match(r"\d+", ml).group(0)) * (0.75 if ml.endswith("px") else 11) if ml else 0))
        text = "".join(_inline(k, F) for k in n.kids).strip() or "&nbsp;"
        try:
            return Paragraph(text, st)
        except ValueError:                              # markup reportlab will not take: the words alone
            return Paragraph(H.escape(n.plain()), st)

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

    def blocks(nodes, maxw):
        out, inline = [], []

        def flush():
            if inline:
                holder = Node("p", {})
                holder.kids = inline[:]
                if holder.plain().strip():
                    out.append(para(holder, base))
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
                    out.append(para(n, S[t]))
                for k in imgs:
                    im = image(k, maxw)
                    if im:
                        out.append(im)
            elif t == "blockquote":
                inner = blocks(n.kids, maxw - 14) or [para(n, S["blockquote"])]
                tbl = Table([[inner]], colWidths=[maxw])
                tbl.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, 0), 2.5, colors.HexColor("#cbd5e1")),
                                         ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
                out.append(tbl)
            elif t == "div" and n.attrs.get("class") == "pb":
                out.append(PageBreak())
            elif t == "div" and (n.attrs.get("class") or "").startswith("callout"):
                bg, line = {"callout warn": ("#fffbeb", "#f59e0b"), "callout ok": ("#f0fdf4", "#22c55e")}.get(
                    n.attrs.get("class"), ("#eff6ff", "#3b82f6"))
                inner = blocks(n.kids, maxw - 26) or [para(n, base)]
                tbl = Table([[inner]], colWidths=[maxw])
                tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)),
                                         ("LINEBEFORE", (0, 0), (0, 0), 3, colors.HexColor(line)),
                                         ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                                         ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
                out.append(tbl)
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
            flows = [para(head, base)] + [lst(s, maxw - 18) for s in sub]
            items.append(ListItem(flows, leftIndent=18, value=None))
        if check:
            return ListFlowable(items, bulletType="bullet", start="", leftIndent=14)
        if n.tag == "ol":
            return ListFlowable(items, bulletType="1", start=int(n.attrs.get("start") or 1), leftIndent=18,
                                bulletFontName=F["n"], bulletFontSize=10.5)
        return ListFlowable(items, bulletType="bullet", start="•", leftIndent=16, bulletFontSize=9)

    def table(n, maxw):
        rows, heads = [], []
        for tr in [x for sec in n.kids for x in ([sec] if sec.tag == "tr" else sec.kids) if x.tag == "tr"]:
            cells = [c for c in tr.kids if c.tag in ("td", "th")]
            heads.append(all(c.tag == "th" for c in cells) and bool(cells))
            rows.append(cells)
        if not rows:
            return None
        cols = max(len(r) for r in rows)
        cw = maxw / max(1, cols)
        data = []
        for r in rows:
            line = []
            for c in r:
                fl = blocks(c.kids, cw - 8) if any(k.tag in BLOCKS for k in c.kids) else [para(c, S["cell"])]
                for fx in fl:
                    if isinstance(fx, Paragraph):
                        fx.style = ParagraphStyle(f"c{id(fx)}", parent=fx.style, fontSize=9.5, leading=12.5,
                                                  spaceAfter=2, fontName=F["b"] if c.tag == "th" else fx.style.fontName)
                line.append(fl)
            line += [""] * (cols - len(line))
            data.append(line)
        tb = Table(data, colWidths=[cw] * cols, repeatRows=1 if heads and heads[0] else 0)
        st = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        for i, h in enumerate(heads):
            if h:
                st.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f1f5f9")))
        tb.setStyle(TableStyle(st))
        return tb

    story = blocks(root.kids, width) or [Paragraph("&nbsp;", base)]
    buf = io.BytesIO()
    header, footer, numbers = (content.get("header") or "").strip(), (content.get("footer") or "").strip(), \
        content.get("numbers", True)

    def deco(c, doc):
        c.saveState()
        c.setFont(F["n"], 8.5)
        c.setFillGray(0.4)
        if header:
            c.drawString(margin, size[1] - margin / 2 - 3, header[:150])
        if footer:
            c.drawString(margin, margin / 2 - 3, footer[:150])
        if numbers:
            c.drawRightString(size[0] - margin, margin / 2 - 3, f"{doc.page}")
        c.restoreState()
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=margin, rightMargin=margin, topMargin=margin,
                            bottomMargin=margin, title=title or "Document", author="EasyOffice")
    doc.build(story, onFirstPage=deco, onLaterPages=deco)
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
    def __init__(self):
        self.rels, self.media, self.nums, self.pic = [], [], [], 0

    def rel(self, typ, target, external=False):
        rid = f"rId{len(self.rels) + 10}"
        self.rels.append((rid, typ, target, external))
        return rid

    def runs(self, n, fmt=None):
        fmt = dict(fmt or {})
        t = n.tag
        if t == "#text":
            text = n.text
            if not text:
                return ""
            pr = ""
            if fmt.get("b"):
                pr += "<w:b/>"
            if fmt.get("i"):
                pr += "<w:i/>"
            if fmt.get("u"):
                pr += '<w:u w:val="single"/>'
            if fmt.get("s"):
                pr += "<w:strike/>"
            if fmt.get("mono"):
                pr += '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/>'
            if fmt.get("color"):
                pr += f'<w:color w:val="{fmt["color"][1:]}"/>'
            if fmt.get("sz"):
                pr += f'<w:sz w:val="{int(fmt["sz"] * 2)}"/>'
            if fmt.get("bg"):
                pr += f'<w:shd w:val="clear" w:color="auto" w:fill="{fmt["bg"][1:]}"/>'
            if fmt.get("va"):
                pr += f'<w:vertAlign w:val="{fmt["va"]}"/>'
            if fmt.get("link"):
                pr += '<w:rStyle w:val="Hyperlink"/>'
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
            fmt["va"] = "superscript"
        elif t in ("span", "mark"):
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
        a = {"center": "center", "right": "right", "justify": "both"}.get(n.style("text-align"))
        ml = n.style("margin-left")
        pr = f'<w:pStyle w:val="{style}"/>' if style else ""
        if num is not None:
            pr += f'<w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="{num}"/></w:numPr>'
        if a:
            pr += f'<w:jc w:val="{a}"/>'
        if ml and num is None:
            px = float(re.match(r"\d+", ml).group(0)) * (1 if ml.endswith("px") else 16)
            pr += f'<w:ind w:left="{int(px * 15)}"/>'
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

    def table(self, n):
        rows = [x for sec in n.kids for x in ([sec] if sec.tag == "tr" else sec.kids) if x.tag == "tr"]
        cols = max((len([c for c in r.kids if c.tag in ("td", "th")]) for r in rows), default=1)
        w = int(9000 / max(1, cols))
        body = []
        for r in rows:
            cells = []
            for c in [c for c in r.kids if c.tag in ("td", "th")]:
                inner = self.blocks(c.kids) if any(k.tag in BLOCKS for k in c.kids) else [self.para(c)]
                if c.tag == "th":
                    inner = [x.replace("<w:rPr>", "<w:rPr><w:b/>") for x in inner]
                span = c.attrs.get("colspan", "")
                tc = (f'<w:tcW w:w="{w}" w:type="dxa"/>' + (f'<w:gridSpan w:val="{span}"/>' if span.isdigit() and int(span) > 1 else "")
                      + ('<w:shd w:val="clear" w:color="auto" w:fill="F1F5F9"/>' if c.tag == "th" else ""))
                cells.append(f"<w:tc><w:tcPr>{tc}</w:tcPr>{''.join(inner) or '<w:p/>'}</w:tc>")
            body.append(f"<w:tr>{''.join(cells)}</w:tr>")
        grid = "".join('<w:gridCol w:w="%d"/>' % w for _ in range(cols))
        border = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
                         for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        return (f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders>'
                f'<w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr>'
                f'<w:tblGrid>{grid}</w:tblGrid>{"".join(body)}</w:tbl>')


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
</w:styles>"""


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
    d = _Docx()
    root = tree(str(content.get("html") or ""))
    body = "".join(d.blocks(root.kids)) or "<w:p/>"
    page = content.get("page") or {}
    w, h = (12240, 15840) if page.get("size") == "letter" else (11906, 16838)
    orient = ""
    if page.get("orient") == "landscape":
        w, h, orient = h, w, ' w:orient="landscape"'
    m = int(max(8, min(50, float(page.get("margin") or 20))) * 56.7)
    hdr, ftr = (content.get("header") or "").strip(), (content.get("footer") or "").strip()
    parts = {}
    refs = ""
    if hdr:
        rid = d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/header", "header1.xml")
        parts["word/header1.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {NS}><w:p><w:pPr>'
                                     f'<w:pStyle w:val="Header"/></w:pPr><w:r><w:t xml:space="preserve">{_x(hdr)}</w:t></w:r></w:p></w:hdr>')
        refs += f'<w:headerReference w:type="default" r:id="{rid}"/>'
    if ftr or content.get("numbers", True):
        rid = d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer", "footer1.xml")
        num = ('<w:r><w:tab/></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
               '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
               if content.get("numbers", True) else "")
        parts["word/footer1.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {NS}><w:p><w:pPr>'
                                     f'<w:pStyle w:val="Footer"/><w:tabs><w:tab w:val="right" w:pos="{w - 2 * m}"/></w:tabs></w:pPr>'
                                     f'<w:r><w:t xml:space="preserve">{_x(ftr)}</w:t></w:r>{num}</w:p></w:ftr>')
        refs += f'<w:footerReference w:type="default" r:id="{rid}"/>'
    sect = (f'<w:sectPr>{refs}<w:pgSz w:w="{w}" w:h="{h}"{orient}/><w:pgMar w:top="{m}" w:right="{m}" w:bottom="{m}" '
            f'w:left="{m}" w:header="{m // 2}" w:footer="{m // 2}" w:gutter="0"/></w:sectPr>')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NS}><w:body>{body}{sect}'
                f'</w:body></w:document>')
    has_num = bool(d.nums)
    if has_num:
        d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering", "numbering.xml")
    d.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "styles.xml")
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
             + ('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>' if hdr else "")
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
        z.writestr("word/styles.xml", STYLES_XML)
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
    body = sanitize(str(content.get("html") or ""))
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{H.escape(title)}</title><style>'
            'body{font-family:system-ui,sans-serif;max-width:800px;margin:2rem auto;line-height:1.6;color:#1f2937;padding:0 1rem}'
            'table{border-collapse:collapse}td,th{border:1px solid #cbd5e1;padding:.3rem .5rem}img{max-width:100%}'
            'blockquote{border-left:4px solid #cbd5e1;margin-left:0;padding-left:1rem;color:#4b5563}</style></head>'
            f'<body>{body}</body></html>').encode()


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
    rels, kinds = {}, {}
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
