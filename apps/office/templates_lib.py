"""Ready-made starts: a letter, an invoice, a budget with formulas, a sales tracker, a pitch deck…"""
import datetime
import html as H

from . import starts
from .deck import blank_deck
from .html import blank_doc
from .xl import blank_book

GALLERY = {
    "doc": [("blank", "Blank document", "bi-file-earmark"), *((k, v[0], v[1]) for k, v in starts.DOCS.items())],
    "sheet": [("blank", "Blank spreadsheet", "bi-grid-3x3"), ("budget", "Monthly budget", "bi-wallet2"),
              ("sales", "Sales tracker", "bi-graph-up-arrow"), ("invoice", "Invoice with totals", "bi-receipt-cutoff"),
              ("loan", "Loan calculator", "bi-bank"), ("attendance", "Attendance", "bi-calendar-check")],
    "slides": [("blank", "Blank presentation", "bi-easel"), *((k, v[0], v[1]) for k, v in starts.DECKS.items())],
}


def gallery():
    of = {"doc": starts.DOCS, "slides": starts.DECKS}
    return {k: [{"key": a, "name": b, "icon": c, "group": of[k][a][2] if a in of.get(k, {}) else ""} for a, b, c in v] for k, v in GALLERY.items()}


def _me(u):
    return (u.get_full_name() or u.username) if u else ""


def make(kind, key, user=None):
    """→ (content, suggested name)"""
    me = _me(user)
    if kind == "doc":
        if key in starts.DOCS:
            return starts.document(key, H.escape(me, quote=False)), starts.DOCS[key][0]
        return blank_doc("<h1></h1><p></p>"), "Document"
    if kind == "sheet":
        return _sheet(key), {k: n for k, n, _i in GALLERY["sheet"]}.get(key, "Spreadsheet") if key != "blank" else "Spreadsheet"
    if key in starts.DECKS:
        return starts.deck(key, me), starts.DECKS[key][0]
    return blank_deck(), "Presentation"


def _put(sh, ref, v=None, f=None, **s):
    c = {}
    if f:
        c["f"] = f
    elif v is not None:
        c["v"] = v
    if s:
        c["s"] = s
    sh["cells"][ref] = c


def _sheet(key):
    book = blank_book()
    sh = book["sheets"][0]
    head = {"b": 1, "bg": "#0b7a4b", "c": "#ffffff"}
    if key == "budget":
        sh["name"] = "Budget"
        for i, h in enumerate(["Item", "Planned (GMD)", "Actual (GMD)", "Difference"]):
            _put(sh, "ABCD"[i] + "1", h, **head)
        rows = [("Rent", 6000, 6000), ("Electricity (NAWEC)", 2500, 2875), ("Internet backhaul", 4000, 4000),
                ("Wages", 9000, 9000), ("Transport", 1200, 980), ("Vouchers printing", 300, 450)]
        for r, (a, b, c) in enumerate(rows, start=2):
            _put(sh, f"A{r}", a)
            _put(sh, f"B{r}", b, fmt="#,##0")
            _put(sh, f"C{r}", c, fmt="#,##0")
            _put(sh, f"D{r}", f=f"=B{r}-C{r}", fmt="#,##0")
        n = len(rows) + 2
        _put(sh, f"A{n}", "Total", b=1)
        for col in "BCD":
            _put(sh, f"{col}{n}", f=f"=SUM({col}2:{col}{n - 1})", b=1, fmt="#,##0")
        sh["colw"] = {"A": 190, "B": 120, "C": 120, "D": 110}
        sh["freeze"] = {"r": 1, "c": 0}
        sh["cf"] = [{"range": f"D2:D{n - 1}", "type": "lt", "value": 0, "style": {"c": "#dc2626", "b": 1}}]
        sh["charts"] = [{"id": "c1", "type": "column", "range": f"A1:C{n - 1}", "title": "Planned and actual", "x": 570,
                         "y": 34, "w": 460, "h": 280}]
    elif key == "sales":
        sh["name"] = "Sales"
        for i, h in enumerate(["Date", "Plan", "Vouchers", "Price", "Total"]):
            _put(sh, "ABCDE"[i] + "1", h, **head)
        plans = [("1 hour", 10), ("1 day", 25), ("1 week", 120)]
        base = (datetime.date.today().replace(day=1) - datetime.date(1899, 12, 30)).days
        for r in range(2, 32):
            p, price = plans[r % 3]
            _put(sh, f"A{r}", base + (r - 2) // 3, fmt="date")
            _put(sh, f"B{r}", p)
            _put(sh, f"C{r}", 5 + (r * 7) % 23)
            _put(sh, f"D{r}", price, fmt="#,##0")
            _put(sh, f"E{r}", f=f"=C{r}*D{r}", fmt="#,##0")
        _put(sh, "G1", "Summary", b=1)
        _put(sh, "G2", "Total sales")
        _put(sh, "H2", f="=SUM(E2:E31)", fmt="cur:GMD", b=1)
        _put(sh, "G3", "Best day")
        _put(sh, "H3", f="=MAX(E2:E31)", fmt="#,##0")
        _put(sh, "G4", "1 day plans sold")
        _put(sh, "H4", f='=SUMIF(B2:B31,"1 day",C2:C31)')
        sh["colw"] = {"A": 110, "G": 140, "H": 120}
        sh["freeze"] = {"r": 1, "c": 0}
    elif key == "invoice":
        sh["name"] = "Invoice"
        _put(sh, "A1", "INVOICE", b=1, c="#0b7a4b")
        _put(sh, "A3", "Customer")
        _put(sh, "B3", "")
        for i, h in enumerate(["Item", "Qty", "Unit price", "Amount"]):
            _put(sh, "ABCD"[i] + "5", h, **head)
        for r in range(6, 11):
            _put(sh, f"D{r}", f=f'=IF(B{r}="","",B{r}*C{r})', fmt="#,##0.00")
        _put(sh, "A6", "Router")
        _put(sh, "B6", 1)
        _put(sh, "C6", 3500, fmt="#,##0.00")
        _put(sh, "C12", "Subtotal", b=1)
        _put(sh, "D12", f="=SUM(D6:D10)", fmt="#,##0.00")
        _put(sh, "C13", "VAT 15%")
        _put(sh, "D13", f="=ROUND(D12*15%,2)", fmt="#,##0.00")
        _put(sh, "C14", "Total", b=1)
        _put(sh, "D14", f="=D12+D13", fmt="cur:GMD", b=1)
        sh["colw"] = {"A": 220, "C": 110, "D": 130}
    elif key == "loan":
        sh["name"] = "Loan"
        for r, (a, v, fmt) in enumerate([("Amount", 100000, "#,##0"), ("Yearly interest", 0.18, "pct"),
                                          ("Years", 3, "0")], start=1):
            _put(sh, f"A{r}", a, b=1)
            _put(sh, f"B{r}", v, fmt=fmt)
        _put(sh, "A5", "Monthly payment", b=1)
        _put(sh, "B5", f="=PMT(B2/12,B3*12,-B1)", fmt="#,##0.00", b=1, bg="#dcfce7")
        _put(sh, "A6", "Total paid")
        _put(sh, "B6", f="=B5*B3*12", fmt="#,##0")
        _put(sh, "A7", "Interest paid")
        _put(sh, "B7", f="=B6-B1", fmt="#,##0", c="#dc2626")
        sh["colw"] = {"A": 160, "B": 130}
    elif key == "attendance":
        sh["name"] = "Attendance"
        _put(sh, "A1", "Name", **head)
        for i in range(1, 8):
            _put(sh, f"{'BCDEFGH'[i - 1]}1", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][i - 1], **head)
        _put(sh, "I1", "Days", **head)
        for r, n in enumerate(["Awa", "Lamin", "Fatou", "Musa"], start=2):
            _put(sh, f"A{r}", n)
            for c in "BCDEF":
                _put(sh, f"{c}{r}", "✓")
            _put(sh, f"I{r}", f=f'=COUNTIF(B{r}:H{r},"✓")')
        sh["validation"] = {"B2:H50": {"list": ["✓", "✗", "late"]}}
        sh["freeze"] = {"r": 1, "c": 1}
    return book


def _bullets(sid, title, items):
    return {"id": sid, "layout": "content", "bg": "", "notes": "", "els": [
        {"id": "t", "type": "text", "x": 60, "y": 40, "w": 840, "h": 80, "html": f"<p>{H.escape(title)}</p>",
         "style": {"size": 38, "bold": 1, "role": "title"}},
        {"id": "b", "type": "text", "x": 80, "y": 140, "w": 800, "h": 340,
         "html": "<ul>" + "".join(f"<li>{H.escape(i)}</li>" for i in items) + "</ul>", "style": {"size": 26}},
        {"id": "bar", "type": "shape", "shape": "rect", "x": 60, "y": 118, "w": 90, "h": 6, "fill": ""}]}

