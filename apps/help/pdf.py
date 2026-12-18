"""The whole manual as one PDF, made on the box from the manual it runs.

A cover with the box's name and version and the "ways to use the box" drawing, a clickable table of contents and
PDF outline, What's new first (with what this box's own updates changed), then every chapter.  Tips that changed
in the last 30 days carry NEW / UPDATED.  The file is cached under the data folder and rebuilt when the manual, the
installed version, the box's name or its update history changes — so after an update the download includes it.
"""
import datetime
import hashlib
import io
import os
import re
import threading
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, ListFlowable,
                                ListItem, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Preformatted, Spacer,
                                Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

from . import changes as chg
from . import manual as man

INK, INK2, GREEN, GREEN2 = (colors.HexColor(c) for c in ("#0d1f17", "#15301f", "#0b7a4b", "#0e9a5e"))
BLUE, AMBER, RED, PAPER = (colors.HexColor(c) for c in ("#0c4da2", "#c98900", "#ce1126", "#f5f3ee"))
LINE, MUTED, ORANGE = (colors.HexColor(c) for c in ("#e6e2d8", "#5d625b", "#e07a3f"))
GREEN_SOFT, BLUE_SOFT, AMBER_SOFT = (colors.HexColor(c) for c in ("#e3f3ea", "#e5eefa", "#fff4d6"))

CACHE_DIR = Path(settings.DATA_DIR) / "cache" / "help"
_LOCK = threading.Lock()

# ---------------------------------------------------------------------- fonts
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/local/share/fonts"]
F = {"r": "Helvetica", "b": "Helvetica-Bold", "i": "Helvetica-Oblique", "bi": "Helvetica-BoldOblique", "m": "Courier"}
UNICODE = False
PLAIN = {"→": "->", "←": "<-", "≤": "<=", "≥": ">=", "✓": "v", "★": "*", "–": "-", "…": "..."}


def _fonts():
    global UNICODE
    if UNICODE:
        return
    names = {"r": "DejaVuSans.ttf", "b": "DejaVuSans-Bold.ttf", "i": "DejaVuSans-Oblique.ttf",
             "bi": "DejaVuSans-BoldOblique.ttf", "m": "DejaVuSansMono.ttf"}
    for d in FONT_DIRS:
        paths = {k: os.path.join(d, v) for k, v in names.items()}
        if all(os.path.exists(p) for p in paths.values()):
            try:
                for k, p in paths.items():
                    pdfmetrics.registerFont(TTFont(f"EHS-{k}", p))
                pdfmetrics.registerFontFamily("EHS-r", normal="EHS-r", bold="EHS-b", italic="EHS-i", boldItalic="EHS-bi")
                F.update({k: f"EHS-{k}" for k in names})
                UNICODE = True
            except Exception:
                pass
            return


def T(s):
    """Text the fonts can draw: DejaVu draws everything; Helvetica only Latin-1/Windows characters."""
    if UNICODE:
        return s
    for a, b in PLAIN.items():
        s = s.replace(a, b)
    return s.encode("cp1252", "replace").decode("cp1252")


def x(s):
    return T(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------------- styles
def styles():
    base = dict(fontName=F["r"], fontSize=9.6, leading=13.6, textColor=colors.HexColor("#1b1f1c"))
    return {
        "body": ParagraphStyle("body", **base, spaceAfter=5),
        "small": ParagraphStyle("small", **{**base, "fontSize": 8.2, "leading": 11, "textColor": MUTED}),
        "chapter": ParagraphStyle("chapter", fontName=F["b"], fontSize=23, leading=27, textColor=INK, spaceAfter=4),
        "summary": ParagraphStyle("summary", **{**base, "fontSize": 11, "leading": 15, "textColor": MUTED}, spaceAfter=12),
        "tip": ParagraphStyle("tip", fontName=F["b"], fontSize=13, leading=17, textColor=INK, spaceBefore=12, spaceAfter=5),
        "h3": ParagraphStyle("h3", fontName=F["b"], fontSize=10.5, leading=14, textColor=INK2, spaceBefore=6, spaceAfter=3),
        "code": ParagraphStyle("code", fontName=F["m"], fontSize=7.7, leading=10.2, textColor=INK2),
        "cell": ParagraphStyle("cell", **{**base, "fontSize": 8.6, "leading": 11.4}),
        "cellh": ParagraphStyle("cellh", **{**base, "fontName": F["b"], "fontSize": 8.6, "leading": 11.4, "textColor": INK}),
        "toc0": ParagraphStyle("toc0", fontName=F["b"], fontSize=10.5, leading=15, textColor=INK, spaceBefore=5),
        "toc1": ParagraphStyle("toc1", fontName=F["r"], fontSize=8.8, leading=11.6, leftIndent=14, textColor=colors.HexColor("#3c423e")),
    }


# ---------------------------------------------------------------------- inline markup → reportlab
def inline(t, m):
    return man.protect_code(t, lambda c: f'<font face="{F["m"]}" color="#15301f">{x(c)}</font>', lambda s: _fmt(x(s), m))


def _fmt(t, m):
    def menu(mm_):
        parts, _, _ = m.resolve_menu(mm_.group(1))
        return f'<font color="#0b7a4b"><b>{x(man.SEP.join(parts))}</b></font>'

    def link(mm_):
        href = mm_.group(2).replace("&amp;", "&")
        if href.startswith("help:") and m.section(href[5:]):
            return f'<a href="#{href[5:]}" color="#0b7a4b">{mm_.group(1)}</a>'
        if href.startswith(("http://", "https://")):
            return f'<a href="{x(href)}" color="#0b7a4b">{mm_.group(1)}</a>'
        return f'<font color="#0b7a4b">{mm_.group(1)}</font>'

    t = man.MENU_PATH.sub(menu, t)
    t = man.LINK.sub(link, t)
    t = man.BOLD.sub(r"<b>\1</b>", t)
    return man.ITALIC.sub(r"<i>\1</i>", t)


# ---------------------------------------------------------------------- drawings
class Ways(Flowable):
    """The four ways to use the box, drawn: a card each, with its little network."""
    CARDS = [
        ("The box is the gateway", "No router needed", GREEN, GREEN_SOFT,
         ["Internet", "EHS box", "Wi-Fi APs", "Phones"], 1,
         "Router, firewall, captive portal and voucher shop for the whole site."),
        ("The brain of your MikroTiks", "Hotspot brain", BLUE, BLUE_SOFT,
         ["Phones", "MikroTik", "Internet"], None,
         "The routers run the hotspot; the box decides every login (RADIUS) and keeps the books."),
        ("The box watches your MikroTiks", "Watch only", MUTED, colors.HexColor("#efeee9"),
         ["MikroTik", "EHS box", "You"], 1,
         "Health and people online, read only. Nothing changes on the router."),
        ("TapTap on top", "Any of them", ORANGE, colors.HexColor("#fdeee4"),
         ["TapTap", "EHS box", "MikroTiks"], 1,
         "Batches, Portal Studio pages and voucher designs, over TapTap Link and its tunnel."),
    ]

    def __init__(self, width, height=None):
        super().__init__()
        self.width, self.height = width, height or 280

    def wrap(self, aw, ah):
        return self.width, self.height

    def draw(self):
        c = self.canv
        gap = 10
        cw, ch = (self.width - gap) / 2, (self.height - gap) / 2
        for k, (title, tag, col, soft, nodes, hi, desc) in enumerate(self.CARDS):
            x0 = (k % 2) * (cw + gap)
            y0 = self.height - (k // 2 + 1) * ch - (k // 2) * gap
            c.setFillColor(colors.white); c.setStrokeColor(LINE); c.setLineWidth(.8)
            c.roundRect(x0, y0, cw, ch, 8, stroke=1, fill=1)
            c.setFillColor(col); c.roundRect(x0, y0 + ch - 4, cw, 4, 2, stroke=0, fill=1)
            c.setFont(F["b"], 6.6); c.setFillColor(col); c.drawString(x0 + 10, y0 + ch - 16, T(tag.upper()))
            c.setFont(F["b"], 10.5); c.setFillColor(INK); c.drawString(x0 + 10, y0 + ch - 30, T(title))
            # the little network
            n = len(nodes)
            fy = y0 + ch - 62
            span = cw - 40
            step = span / (n - 1)
            for i, label in enumerate(nodes):
                cx = x0 + 20 + i * step
                if i:
                    c.setStrokeColor(colors.HexColor("#9aa39c")); c.setLineWidth(1.1)
                    c.line(cx - step + 13, fy, cx - 13, fy)
                    c.setFillColor(colors.HexColor("#9aa39c"))
                    p = c.beginPath(); p.moveTo(cx - 13, fy); p.lineTo(cx - 17, fy + 2.6); p.lineTo(cx - 17, fy - 2.6); p.close()
                    c.drawPath(p, stroke=0, fill=1)
                box = label in ("EHS box",)
                mk = label in ("MikroTik", "MikroTiks")
                fill = GREEN if box else (BLUE if mk else (ORANGE if label == "TapTap" else soft))
                c.setFillColor(fill); c.setStrokeColor(fill if (box or mk or label == "TapTap") else LINE)
                c.roundRect(cx - 11, fy - 11, 22, 22, 5, stroke=1, fill=1)
                c.setFillColor(colors.white if (box or mk or label == "TapTap") else INK)
                c.setFont(F["b"], 7); c.drawCentredString(cx, fy - 2.5, T(label[:1]))
                c.setFillColor(INK); c.setFont(F["r"], 6.6); c.drawCentredString(cx, fy - 20, T(label))
            if k == 1:      # the box under the MikroTik, joined by RADIUS
                mx = x0 + 20 + step
                c.setStrokeColor(BLUE); c.setDash(2, 2); c.line(mx, fy - 24, mx, fy - 34); c.setDash()
                c.setFont(F["r"], 5.8); c.setFillColor(BLUE); c.drawString(mx + 5, fy - 31, "RADIUS")
                c.setFillColor(GREEN); c.roundRect(mx - 26, fy - 45, 52, 11, 3, stroke=0, fill=1)
                c.setFillColor(colors.white); c.setFont(F["b"], 6.4); c.drawCentredString(mx, fy - 42, "EHS box")
            # description
            st = ParagraphStyle("w", fontName=F["r"], fontSize=7.4, leading=9.6, textColor=MUTED)
            para = Paragraph(x(desc), st)
            _, h = para.wrap(cw - 20, 40)
            para.drawOn(c, x0 + 10, y0 + 8)


class Marker(Flowable):
    """Invisible: tells the page header which chapter we are in, and feeds the contents and the outline."""

    def __init__(self, chapter=None, toc=None):
        super().__init__()
        self.chapter, self.toc = chapter, toc

    def wrap(self, aw, ah):
        return 0, 0

    def draw(self):
        pass


class Doc(BaseDocTemplate):
    def __init__(self, buf, meta, **kw):
        super().__init__(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=22 * mm,
                         bottomMargin=18 * mm, title="EasyHotSpot manual", author="EasyHotSpot",
                         subject=f"Manual for {meta['hostname']}", **kw)
        self.meta, self.current = meta, ""
        full = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        cover = Frame(self.leftMargin, self.bottomMargin, self.width, self.height - 92 * mm, id="c")
        self.addPageTemplates([PageTemplate("cover", [cover], onPage=self._cover),
                               PageTemplate("page", [full], onPageEnd=self._page)])

    def beforeDocument(self):
        self.current = ""            # multiBuild runs the story more than once

    def afterFlowable(self, f):
        if isinstance(f, Marker):
            if f.chapter is not None:
                self.current = f.chapter
            if f.toc:
                level, text, key = f.toc
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(T(text), key, level=level, closed=level == 0)
                self.notify("TOCEntry", (level, x(text), self.page, key))

    def _cover(self, c, doc):
        w, h = A4
        c.saveState()
        c.setFillColor(INK); c.rect(0, h - 92 * mm, w, 92 * mm, stroke=0, fill=1)
        c.setFillColor(INK2)
        for i in range(7):      # faint Wi-Fi arcs
            c.setStrokeColor(colors.Color(1, 1, 1, alpha=.05)); c.setLineWidth(10)
            c.circle(w - 30 * mm, h - 20 * mm, 20 * mm + i * 14 * mm, stroke=1, fill=0)
        c.setFillColor(GREEN2); c.roundRect(18 * mm, h - 34 * mm, 14 * mm, 14 * mm, 3.5 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white); c.setFont(F["b"], 20); c.drawCentredString(25 * mm, h - 29.6 * mm, "E")
        c.setFont(F["b"], 30); c.drawString(18 * mm, h - 52 * mm, "The EasyHotSpot manual")
        c.setFont(F["r"], 12.5); c.setFillColor(colors.HexColor("#cfe0d6"))
        c.drawString(18 * mm, h - 61 * mm, T("Set up the box and do anything on it — step by step."))
        m = self.meta
        c.setFont(F["r"], 9); c.setFillColor(colors.HexColor("#9fc0ae"))
        c.drawString(18 * mm, h - 76 * mm, T(f"Made on {m['hostname']} · {m['business']} · version {m['version']}"
                                              f"{(' · ' + m['sha']) if m['sha'] else ''} · {m['date']}"))
        c.drawString(18 * mm, h - 82 * mm, T("This copy matches the box it came from. After an update, download it again "
                                              "for the newest."))
        c.restoreState()
        self._footer(c, doc)

    def _page(self, c, doc):
        w, h = A4
        c.saveState()
        c.setStrokeColor(LINE); c.setLineWidth(.6)
        c.line(18 * mm, h - 14 * mm, w - 18 * mm, h - 14 * mm)
        c.setFillColor(GREEN); c.roundRect(18 * mm, h - 12.2 * mm, 4.2 * mm, 4.2 * mm, 1.1 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white); c.setFont(F["b"], 7); c.drawCentredString(20.1 * mm, h - 11.1 * mm, "E")
        c.setFillColor(INK); c.setFont(F["b"], 8); c.drawString(24 * mm, h - 11.1 * mm, "EasyHotSpot manual")
        c.setFillColor(MUTED); c.setFont(F["r"], 8); c.drawRightString(w - 18 * mm, h - 11.1 * mm, T(self.current))
        c.restoreState()
        self._footer(c, doc)

    def _footer(self, c, doc):
        w, _ = A4
        c.saveState()
        c.setFont(F["r"], 7.6); c.setFillColor(MUTED)
        c.drawString(18 * mm, 10 * mm, T(f"{self.meta['hostname']} · version {self.meta['version']}"))
        c.drawRightString(w - 18 * mm, 10 * mm, f"{doc.page}")
        c.restoreState()


# ---------------------------------------------------------------------- blocks → flowables
def flow(blocks, m, st, width):
    out = []
    for b in blocks:
        k = b[0]
        if k == "p":
            out.append(Paragraph(inline(b[1], m), st["body"]))
        elif k == "h3":
            out.append(Paragraph(inline(b[1], m), st["h3"]))
        elif k == "code":
            mll = int(width / 4.7)
            chunks, cur, rows = [], [], 0
            for line in T(b[2]).split("\n"):            # a long script: boxes of at most 40 printed rows (a page)
                n = max(1, -(-len(line) // mll))
                if cur and rows + n > 40:
                    chunks.append(cur)
                    cur, rows = [], 0
                cur.append(line)
                rows += n
            chunks.append(cur)
            for part in chunks:
                pre = Preformatted("\n".join(part), st["code"], maxLineLength=mll, newLineChars="  ")
                t = Table([[pre]], colWidths=[width])
                t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f1efe8")),
                                       ("BOX", (0, 0), (-1, -1), .5, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                                       ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
                out.append(t)
            out.append(Spacer(1, 6))
        elif k == "callout":
            col, soft = {"tip": (GREEN, GREEN_SOFT), "careful": (RED, colors.HexColor("#fde8ea"))}.get(b[1], (BLUE, BLUE_SOFT))
            p = Paragraph(f'<b>{man.CALLOUTS.get(b[1], "Note")}</b>  {inline(b[2], m)}', st["body"])
            t = Table([["", p]], colWidths=[3, width - 3])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), col), ("BACKGROUND", (1, 0), (1, 0), soft),
                                   ("LEFTPADDING", (1, 0), (1, 0), 9), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("LEFTPADDING", (0, 0), (0, 0), 0),
                                   ("RIGHTPADDING", (0, 0), (0, 0), 0)]))
            out += [t, Spacer(1, 6)]
        elif k in ("ul", "ol"):
            out += [_list(b, m, st), Spacer(1, 4)]
        elif k == "table":
            out += [_table(b, m, st, width), Spacer(1, 6)]
        elif k == "ways":
            out += [Ways(width), Spacer(1, 8)]
    return out


def _list(b, m, st):
    items = []
    for it in b[1]:
        parts = [Paragraph(inline(it["text"], m), st["body"])] + [_list(s, m, st) for s in it["sub"]]
        items.append(ListItem(parts if len(parts) > 1 else parts[0]))
    if b[0] == "ol":
        return ListFlowable(items, bulletType="1", bulletFontName=F["b"], bulletFontSize=8.6, bulletColor=GREEN,
                            leftIndent=15, bulletDedent=15)
    return ListFlowable(items, bulletType="bullet", start="•", bulletFontName=F["r"], bulletFontSize=9, bulletColor=GREEN, leftIndent=12,
                        bulletDedent=10)


def _table(b, m, st, width):
    head, rows = b[1], b[2]
    ncol = max(len(head), max((len(r) for r in rows), default=0))
    lens = [max([len(man.inline_text(head[i] if i < len(head) else ""))] +
                [len(man.inline_text(r[i])) if i < len(r) else 0 for r in rows]) for i in range(ncol)]
    lens = [min(max(n, 6), 60) for n in lens]
    tot = sum(lens)
    cols = [width * n / tot for n in lens]
    data = [[Paragraph(inline(c, m), st["cellh"]) for c in head]] + \
           [[Paragraph(inline(c, m), st["cell"]) for c in r] + [""] * (ncol - len(r)) for r in rows]
    t = Table(data, colWidths=cols, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), GREEN_SOFT), ("LINEBELOW", (0, 0), (-1, -1), .4, LINE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]))
    return t


# ---------------------------------------------------------------------- the document
def _meta():
    from apps.core.models import ApplianceSettings
    try:
        s = ApplianceSettings.get()
        host, business = s.hostname, s.business_name
    except Exception:
        host, business = "easyhotspot", "EasyHotSpot"
    return {"hostname": host, "business": business, "version": settings.VERSION, "sha": chg._installed_sha()[:8],
            "date": timezone.localdate().strftime("%d %b %Y")}


def build(m=None, meta=None):
    _fonts()
    m = m or man.get()
    meta = meta or _meta()
    badges = chg.badges()
    news = chg.whats_new(m)
    buf = io.BytesIO()
    doc = Doc(buf, meta)
    st = styles()
    width = doc.width
    story = [Spacer(1, 4), Paragraph("The ways you can use the box", st["tip"]), Ways(width), Spacer(1, 10),
             Paragraph(x("How to read this manual: each chapter is a part of the box, each heading a task. "
                         "Menu paths look like ") + '<font color="#0b7a4b"><b>' + x("Hotspot business › Vouchers") +
                       "</b></font>" + x(" — in the box they are buttons that open the page. On the box, press ? on "
                                         "any page for the tips about it."), st["body"]),
             NextPageTemplate("page"), PageBreak()]
    toc = TableOfContents()
    toc.levelStyles = [st["toc0"], st["toc1"]]
    story += [Paragraph("Contents", st["chapter"]), Spacer(1, 6), toc, PageBreak()]
    for c in m.chapters:
        story += [Marker(chapter=c.title, toc=(0, c.title, f"o-ch-{c.slug}")),
                  Paragraph(f'<a name="ch-{c.slug}"/>{x(c.title)}', st["chapter"])]
        if c.summary:
            story.append(Paragraph(x(c.summary), st["summary"]))
        story += flow(c.intro, m, st, width)
        if c.slug == man.CHANGES_SLUG:
            story += _box_changes(news, st, width)
        for s in c.sections:
            badge = badges.get(s.id)
            tag = (f'  <font size="7" color="{"#0b7a4b" if badge == "new" else "#c98900"}"><b>{badge.upper()}</b></font>'
                   if badge else "")
            head = [CondPageBreak(42 * mm), Marker(toc=(1, s.title, f"o-{s.id}")),
                    Paragraph(f'<a name="{s.id}"/>{x(s.title)}{tag}', st["tip"])]
            body = flow(s.blocks, m, st, width)
            story += [KeepTogether(head + body[:1])] + body[1:]
        story.append(PageBreak())
    doc.multiBuild(story)
    return buf.getvalue()


def _box_changes(news, st, width):
    out = []
    if news["changes"]:
        out.append(Paragraph("Changed in this box's updates", st["tip"]))
        for ch in news["changes"]:
            when = timezone.localtime(ch["at"]).strftime("%d %b %Y")
            bits = []
            if ch["added"]:
                bits.append("<b>New:</b> " + ", ".join(f'<a href="#{s.id}" color="#0b7a4b">{x(s.title)}</a>' for s in ch["added"]))
            if ch["changed"]:
                bits.append("<b>Updated:</b> " + ", ".join(f'<a href="#{s.id}" color="#0b7a4b">{x(s.title)}</a>' for s in ch["changed"]))
            if ch["removed"]:
                bits.append("<b>Removed:</b> " + x(", ".join(ch["removed"])))
            out.append(Paragraph(f'<b>{x(when)}</b>{(" · update " + ch["sha"]) if ch["sha"] else ""} — ' + "; ".join(bits),
                                 st["body"]))
    if news["releases"]:
        out.append(Paragraph("Updates installed on this box", st["tip"]))
        for r in news["releases"]:
            when = timezone.localtime(r["at"]).strftime("%d %b %Y") if r["at"] else ""
            out.append(Paragraph(f'<b>{x(when)}</b> · {x(r["sha"])} — {x(r["title"])}', st["body"]))
            for cm in r["commits"][:6]:
                out.append(Paragraph(f'• {x(cm.get("msg", ""))}', st["small"]))
    return out


# ---------------------------------------------------------------------- cached file
def cache_key(m=None):
    m = m or man.get()
    meta = _meta()
    stamp = chg.latest_stamp()
    try:
        from apps.updates.models import Release
        rel = Release.objects.filter(status="installed").order_by("-installed_at").values_list("sha", flat=True).first() or ""
    except Exception:
        rel = ""
    raw = f"{m.fingerprint}|{meta['version']}|{meta['sha']}|{meta['hostname']}|{meta['business']}|{stamp}|{rel}|" \
          f"{timezone.localdate()}|v3"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def path(m=None):
    """The PDF for the manual as it is now — built once, then served from the cache folder."""
    m = m or man.get()
    key = cache_key(m)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out = CACHE_DIR / f"manual-{key}.pdf"
    if out.exists():
        return out
    with _LOCK:
        if out.exists():
            return out
        data = build(m)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        for old in CACHE_DIR.glob("manual-*.pdf"):
            if old != out:
                try:
                    old.unlink()
                except OSError:
                    pass
    return out


def filename():
    meta = _meta()
    host = re.sub(r"[^A-Za-z0-9-]+", "-", meta["hostname"]).strip("-") or "box"
    return f"EasyHotSpot-manual-{host}-{datetime.date.today():%Y-%m-%d}.pdf"
