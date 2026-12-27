"""The report about one project as a PDF (for the owner, a customer, an auditor) or as a table (CSV)."""
import csv
import io
import math

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Preformatted, Spacer, Table, TableStyle

from apps.help import pdf as P
from apps.help.pdf import F, GREEN, GREEN2, INK, LINE, MUTED, PAPER, T, x

from ..models import CodeScan, Finding
from .rules import AREAS, LEVELS, RANK

COL = {"critical": colors.HexColor("#8f0d1e"), "high": colors.HexColor("#d9480f"), "medium": colors.HexColor("#b07800"), "low": colors.HexColor("#0c4da2"), "info": MUTED}
GRADE = {"A": GREEN2, "B": colors.HexColor("#4d8a1f"), "C": colors.HexColor("#b07800"), "D": colors.HexColor("#d9480f"), "F": colors.HexColor("#8f0d1e")}
SAYS = {"A": "In good shape.", "B": "Good, with a few things to tidy.", "C": "Needs work: something serious is open.", "D": "Several serious weak spots. Plan the repairs now.", "F": "Open to attack. Repair the critical ones before anything else."}
SOURCE = {"code": "Code", "library": "Library", "secret": "Secret", "live": "Running app"}


class Gauge(Flowable):
    def __init__(self, score, grade, size=46 * mm):
        super().__init__()
        self.score, self.grade, self.width, self.height = score, grade, size, size

    def wrap(self, *a):
        return self.width, self.height

    def draw(self):
        c, r = self.canv, self.width / 2 - 5
        cx = cy = self.width / 2
        c.setLineCap(1)
        c.setLineWidth(8)
        c.setStrokeColor(LINE)
        c.arc(cx - r, cy - r, cx + r, cy + r, -45, 270)
        if self.score:
            c.setStrokeColor(GRADE[self.grade])
            c.arc(cx - r, cy - r, cx + r, cy + r, 225, -270 * self.score / 100)
        c.setFillColor(INK)
        c.setFont(F["b"], 34)
        c.drawCentredString(cx, cy - 6, self.grade)
        c.setFont(F["r"], 9)
        c.setFillColor(MUTED)
        c.drawCentredString(cx, cy - 21, f"{self.score} of 100")


class Bars(Flowable):
    """Level by level: a label, a bar, a number."""
    def __init__(self, rows, width):
        super().__init__()
        self.rows, self.width, self.height = rows, width, 17 * len(rows)

    def wrap(self, *a):
        return self.width, self.height

    def draw(self):
        c, top = self.canv, max([n for _l, n, _c in self.rows] + [1])
        room = self.width - 128 - 24
        for i, (label, n, col) in enumerate(self.rows):
            y = self.height - 17 * (i + 1) + 4
            c.setFont(F["r"], 8.6)
            c.setFillColor(INK)
            c.drawString(0, y + 1, T(label))
            c.setFillColor(PAPER)
            c.roundRect(124, y - 1, room, 9, 3, stroke=0, fill=1)
            if n:
                c.setFillColor(col)
                c.roundRect(124, y - 1, max(6, room * n / top), 9, 3, stroke=0, fill=1)
            c.setFillColor(INK)
            c.setFont(F["b"], 8.6)
            c.drawRightString(self.width, y + 1, str(n))


class Trend(Flowable):
    def __init__(self, points, width, height=80):
        super().__init__()
        self.p, self.width, self.height = points, width, height

    def wrap(self, *a):
        return self.width, self.height

    def draw(self):
        c, w, h = self.canv, self.width - 26, self.height - 16
        for v in (0, 50, 100):
            y = 12 + h * v / 100
            c.setStrokeColor(LINE)
            c.setLineWidth(.6)
            c.line(24, y, 24 + w, y)
            c.setFont(F["r"], 7)
            c.setFillColor(MUTED)
            c.drawRightString(20, y - 2, str(v))
        n = max(1, len(self.p) - 1)
        pts = [(24 + w * i / n, 12 + h * s / 100) for i, (_d, s) in enumerate(self.p)]
        c.setStrokeColor(GREEN)
        c.setLineWidth(1.6)
        for a, b in zip(pts, pts[1:]):
            c.line(*a, *b)
        c.setFillColor(GREEN)
        c.circle(*pts[-1], 2.8, stroke=0, fill=1)
        c.setFillColor(MUTED)
        c.drawString(24, 0, T(self.p[0][0]))
        c.drawRightString(24 + w, 0, T(self.p[-1][0]))


class Report(BaseDocTemplate):
    def __init__(self, buf, name, sha):
        super().__init__(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm, bottomMargin=18 * mm, title=f"Code security: {name}", author="EasyHotSpot")
        self.name, self.sha = name, sha
        self.addPageTemplates([PageTemplate("cover", [Frame(self.leftMargin, self.bottomMargin, self.width, self.height - 42 * mm, id="c", leftPadding=0, rightPadding=0)], onPage=self._cover),
                               PageTemplate("page", [Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="p", leftPadding=0, rightPadding=0)], onPage=self._page)])

    def _cover(self, c, _d):
        w, h = A4
        c.setFillColor(INK)
        c.rect(0, h - 56 * mm, w, 56 * mm, stroke=0, fill=1)
        c.setStrokeColor(colors.Color(1, 1, 1, alpha=.07))
        c.setLineWidth(1)
        for i in range(1, 7):                                    # a quiet radar
            c.circle(w - 32 * mm, h - 28 * mm, i * 9 * mm, stroke=1, fill=0)
        c.line(w - 32 * mm, h - 28 * mm, w - 32 * mm + 54 * mm * math.cos(2.2), h - 28 * mm + 54 * mm * math.sin(2.2))
        c.setFillColor(colors.white)
        c.setFont(F["r"], 11)
        c.drawString(18 * mm, h - 22 * mm, T("Code security report"))
        size = 27
        while c.stringWidth(T(self.name), F["b"], size) > w - 70 * mm and size > 12:
            size -= 1
        c.setFont(F["b"], size)
        c.drawString(18 * mm, h - 34 * mm, T(self.name))
        c.setFont(F["r"], 9)
        c.setFillColor(colors.HexColor("#cfe0d6"))
        c.drawString(18 * mm, h - 45 * mm, T(f"Version {self.sha[:10]} · {timezone.localtime().strftime('%d %B %Y, %H:%M')}"))
        self._foot(c)

    def _page(self, c, _d):
        c.setFont(F["b"], 8)
        c.setFillColor(INK)
        c.drawString(18 * mm, A4[1] - 13 * mm, T(self.name))
        self._foot(c)

    def _foot(self, c):
        c.setFont(F["r"], 7.6)
        c.setFillColor(MUTED)
        c.drawString(18 * mm, 10 * mm, "Made by EasyHotSpot. Keep it private: it says where the weak spots are.")
        c.drawRightString(A4[0] - 18 * mm, 10 * mm, str(self.page))


def rows_of(repo):
    return sorted(Finding.objects.filter(repo=repo).exclude(status="fixed"), key=lambda f: (f.status != "open", RANK[f.level], ("sure", "likely", "maybe").index(f.sure), f.path, f.line))


def pdf(repo):
    P._fonts()
    S = P.styles()
    sc = CodeScan.objects.filter(repo=repo, kind="code", status="done").first()
    live = CodeScan.objects.filter(repo=repo, kind="live", status="done").first()
    last = CodeScan.objects.filter(repo=repo, status="done").first()
    rows = rows_of(repo)
    opened = [f for f in rows if f.status == "open"]
    d = sc.data or {}
    buf = io.BytesIO()
    doc = Report(buf, repo.name, sc.sha)
    W = doc.width
    counts = {k: sum(1 for f in opened if f.level == k) for k in LEVELS}
    out = [Spacer(1, 4 * mm), Table([[Gauge(last.score, last.grade), [Paragraph(x(SAYS[last.grade]), S["chapter"]), Bars([(k.capitalize(), counts[k], COL[k]) for k in LEVELS[:4]], W - 62 * mm)]]], colWidths=[56 * mm, W - 56 * mm],
                                          style=TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])), Spacer(1, 5 * mm)]
    out += [Paragraph("What this program does", S["tip"])] + [Paragraph(x(s), S["body"]) for s in d.get("story") or []]
    pts = [(timezone.localtime(s.created).strftime("%d.%m.%y"), s.score) for s in reversed(list(CodeScan.objects.filter(repo=repo, status="done").only("created", "score")[:40]))]
    if len(pts) > 1:
        out += [KeepTogether([Paragraph("The score over time", S["tip"]), Trend(pts, W)])]
    area = [(f"{k} {v}", sum(1 for f in opened if f.area == k)) for k, v in AREAS.items()]
    out += [KeepTogether([Paragraph("Where they are (OWASP Top 10)", S["tip"]), Bars([(a, n, GREEN) for a, n in area if n] or [("Nothing open", 0, GREEN)], W)])]
    out += [NextPageTemplate("page"), PageBreak(), Paragraph("What to repair, worst first", S["chapter"])]
    if not opened:
        out.append(Paragraph("Nothing is open.", S["body"]))
    for f in opened[:250]:
        tag = f'<font color="{COL[f.level].hexval().replace("0x", "#")}"><b>{f.level.upper()}</b></font>'
        bits = [Paragraph(f"{tag} &nbsp; {x(f.title)}", S["tip"]),
                Paragraph(x(f"{f.path}{':' + str(f.line) if f.line else ''} · {SOURCE.get(f.source, '')} · {f.area} {AREAS.get(f.area, '')}" + (f" · CWE-{f.cwe}" if f.cwe else "") + {"sure": " · sure", "likely": " · likely", "maybe": " · please check"}[f.sure]), S["small"])]
        if f.code and f.source != "secret":
            bits.append(Preformatted(T("\n".join(f.code[i:i + 105] for i in range(0, min(len(f.code), 315), 105))), S["code"]))
        bits += [Paragraph(f"<b>Why:</b> {x(f.why)}", S["body"]), Paragraph(f"<b>Repair:</b> {x(f.how)}", S["body"])]
        if f.since.get("text"):
            bits.append(Paragraph(x(f"Came with “{f.since['text']}”, {f.since.get('who', '')}, {f.since.get('when', '')}"), S["small"]))
        out.append(KeepTogether(bits))
    if len(opened) > 250:
        out.append(Paragraph(f"… and {len(opened) - 250} more. The table (CSV) has them all.", S["body"]))
    waved = [f for f in rows if f.status == "ignored"]
    if waved:
        out += [Paragraph("Accepted on purpose", S["tip"])] + [Paragraph(x(f"{f.title} ({f.path}:{f.line}): “{f.reason}”, {f.decided_by}"), S["body"]) for f in waved[:80]]
    if live:
        out.append(Paragraph(x(f"The careful break-in on {live.data.get('app', '')}, {timezone.localtime(live.created).strftime('%d.%m.%Y')}"), S["tip"]))
        out.append(Table([[Paragraph(x(t["name"]), S["cell"]), Paragraph("held" if t["ok"] else "<b>open</b>", S["cell"]), Paragraph(x(t["note"]), S["cell"])] for t in live.data.get("tests") or []], colWidths=[W * .45, W * .13, W * .42],
                         style=TableStyle([("LINEBELOW", (0, 0), (-1, -1), .5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP")])))
    lib = d.get("libs") or {}
    how = [f"{d.get('total_files', 0)} files with {d.get('total_lines', 0)} lines were read" + (f", {d['left_out']} were too large" if d.get("left_out") else "") + ".",
           f"{lib.get('libs', 0)} libraries were " + ("compared with OSV.dev" if not lib.get("say") else f"not compared with OSV.dev ({lib['say']})") + (f"; {lib['open']} have no fixed version, so nothing can be said about them" if lib.get("open") else "") + ".",
           "The code was read, not run. A program can have weak spots that no reader finds: this report does not replace a test by a person for something that handles money or health."]
    if d.get("broken"):
        how.insert(1, "Could not be read as Python: " + ", ".join(d["broken"][:6]) + ".")
    out += [KeepTogether([Paragraph("How it was looked at", S["tip"])] + [Paragraph(x(h), S["body"]) for h in how])]
    doc.build(out)
    return buf.getvalue()


def table(repo):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Level", "How sure", "State", "What", "File", "Line", "Kind", "OWASP", "CWE", "Why", "Repair", "Came with", "Who", "When", "Reason"])
    for f in rows_of(repo):
        row = [f.level, f.sure, f.get_status_display(), f.title, f.path, f.line or "", SOURCE.get(f.source, f.source), f"{f.area} {AREAS.get(f.area, '')}", f.cwe or "", f.why, f.how, f.since.get("text", ""), f.since.get("who", ""), f.since.get("when", ""), f.reason]
        w.writerow([("'" + c) if isinstance(c, str) and c[:1] in "=+-@\t" else c for c in row])          # Excel would run them as formulas
    return "\ufeff" + buf.getvalue()
