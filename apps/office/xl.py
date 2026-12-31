"""Spreadsheets (Sheets): in from Excel, OpenDocument and CSV; out to Excel (with formulas, formatting and charts),
CSV and PDF.

A sheet is {"cells": {"B3": {"v": 12, "f": "=SUM(B1:B2)", "r": 12, "s": {…}}}, "colw": {…}, "freeze": {…}, "merges":
[…], "charts": […]} — v what was typed, f a formula, r its last result (the browser's formula engine fills it in, so
PDF and CSV need no engine here), s the look (b i u, c colour, bg fill, al align, fmt number format, wrap).
"""
import csv
import datetime
import io
import math
import re

EPOCH = datetime.datetime(1899, 12, 30)
FMTS = {"0": "0", "0.00": "0.00", "#,##0": "#,##0", "#,##0.00": "#,##0.00", "pct": "0%", "pct2": "0.00%",
        "date": "dd mmm yyyy", "time": "hh:mm", "datetime": "dd mmm yyyy hh:mm", "text": "@"}


def col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(name):
    n = 0
    for ch in name:
        n = n * 26 + ord(ch) - 64
    return n - 1


def split_ref(ref):
    m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
    return (col_index(m.group(1)), int(m.group(2)) - 1) if m else (None, None)


def blank_sheet(name="Sheet1"):
    return {"id": "s1", "name": name, "cells": {}, "colw": {}, "rowh": {}, "freeze": {"r": 0, "c": 0}, "merges": [],
            "charts": [], "cf": [], "validation": {}}


def blank_book():
    return {"v": 1, "sheets": [blank_sheet()], "active": 0}


def value(cell):
    """What a cell shows (its formula's last result, else what was typed)."""
    if not cell:
        return None
    if cell.get("f"):
        return cell.get("r")
    return cell.get("v")


def fmt_value(v, fmt=""):
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        f = fmt or "general"
        try:
            if f == "0":
                return f"{v:.0f}"
            if f == "0.00":
                return f"{v:.2f}"
            if f == "#,##0":
                return f"{v:,.0f}"
            if f == "#,##0.00":
                return f"{v:,.2f}"
            if f == "pct":
                return f"{v * 100:.0f}%"
            if f == "pct2":
                return f"{v * 100:.2f}%"
            if f.startswith("cur:"):
                return f"{f[4:]} {v:,.2f}".strip()
            if f in ("date", "datetime", "time"):
                d = EPOCH + datetime.timedelta(days=float(v))
                return d.strftime({"date": "%d %b %Y", "time": "%H:%M", "datetime": "%d %b %Y %H:%M"}[f])
        except (ValueError, OverflowError):
            pass
        if isinstance(v, float):
            if v == int(v) and abs(v) < 1e15:
                return str(int(v))
            return f"{v:.10g}"
        return str(v)
    return str(v)


def used(sheet):
    cells = sheet.get("cells") or {}
    mc = mr = -1
    for ref, c in cells.items():
        ci, ri = split_ref(ref)
        if ci is None or (value(c) in (None, "") and not c.get("s")):
            continue
        mc, mr = max(mc, ci), max(mr, ri)
    return mc + 1, mr + 1


def grid(sheet, formatted=True):
    cols, rows = used(sheet)
    cells = sheet.get("cells") or {}
    out = []
    for r in range(rows):
        line = []
        for c in range(cols):
            cell = cells.get(f"{col_name(c)}{r + 1}")
            v = value(cell)
            line.append(fmt_value(v, (cell or {}).get("s", {}).get("fmt", "")) if formatted else v)
        out.append(line)
    return out


# ─────────────────────────── CSV ───────────────────────────
def to_csv(content, index=None):
    sheets = content.get("sheets") or [blank_sheet()]
    sh = sheets[index if index is not None and 0 <= index < len(sheets) else int(content.get("active") or 0) % len(sheets)]
    b = io.StringIO()
    w = csv.writer(b)
    for row in grid(sh):
        w.writerow(row)
    return b.getvalue().encode("utf-8-sig")


def _number(s):
    t = s.strip().replace(",", "")
    if re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", t):
        f = float(t)
        return int(f) if f.is_integer() and "." not in t and "e" not in t.lower() else f
    m = re.fullmatch(r"(-?\d+(\.\d+)?)%", t)
    if m:
        return float(m.group(1)) / 100
    return None


def _date(s):
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            d = datetime.datetime.strptime(s.strip(), f)
            return (d - EPOCH).total_seconds() / 86400, "datetime" if "%H" in f else "date"
        except ValueError:
            continue
    return None, None


def typed(text):
    """A cell from what was typed in a CSV: a number, a date, or text."""
    if text is None or text == "":
        return None
    n = _number(text)
    if n is not None:
        return {"v": n, "s": {"fmt": "pct"}} if text.strip().endswith("%") else {"v": n}
    d, f = _date(text)
    if d is not None:
        return {"v": round(d, 6), "s": {"fmt": f}}
    return {"v": text[:5000]}


def import_sheet(data, ext):
    ext = ext.lower()
    if ext in ("csv", "tsv", "txt"):
        from apps.files.peek import _csv
        text = data.decode("utf-8-sig", "replace")
        rows = _csv(text, "tsv" if ext == "tsv" else "csv", False)["sheets"][0]["rows"] if text.strip() else []
        sh = blank_sheet("Sheet1")
        for r, row in enumerate(rows[:20000]):
            for c, val in enumerate(row[:200]):
                cell = typed(val)
                if cell:
                    sh["cells"][f"{col_name(c)}{r + 1}"] = cell
        if rows:
            sh["freeze"] = {"r": 1, "c": 0}
            for c in range(len(rows[0])):
                sh["cells"].setdefault(f"{col_name(c)}1", {"v": ""}).setdefault("s", {})["b"] = 1
        return {"v": 1, "sheets": [sh], "active": 0}
    if ext == "ods":
        return _from_rows(_reader("_ods", data))
    try:
        return _from_xlsx(data)
    except ValueError:
        raise
    except Exception:                     # a workbook openpyxl will not read: take its values the way the preview does
        return _from_rows(_reader("_xlsx", data))


def _reader(name, data):
    import zipfile
    from apps.files import peek
    try:
        return getattr(peek, name)(zipfile.ZipFile(io.BytesIO(data)))["sheets"]
    except Exception as e:
        raise ValueError("This spreadsheet could not be read.") from e


def _from_rows(found):
    sheets = []
    for i, s in enumerate(found):
        sh = blank_sheet(s["name"] or f"Sheet{i + 1}")
        sh["id"] = f"s{i + 1}"
        for r, row in enumerate(s["rows"]):
            for c, val in enumerate(row):
                cell = typed(val)
                if cell:
                    sh["cells"][f"{col_name(c)}{r + 1}"] = cell
        sheets.append(sh)
    return {"v": 1, "sheets": sheets or [blank_sheet()], "active": 0}


def _hex(color):
    try:
        rgb = color.rgb if color is not None and color.type == "rgb" else None
    except AttributeError:
        rgb = None
    if isinstance(rgb, str) and re.fullmatch(r"[0-9A-Fa-f]{8}", rgb) and rgb[2:].upper() not in ("000000",):
        return "#" + rgb[2:].lower()
    return ""


def _fmt_from(nf):
    nf = (nf or "General").lower()
    if nf in ("general", "@"):
        return "" if nf == "general" else "text"
    if "%" in nf:
        return "pct2" if "0.0" in nf else "pct"
    if any(x in nf for x in ("yy", "dd", "mmm")):
        return "datetime" if "h" in nf else "date"
    if "h:mm" in nf:
        return "time"
    if "#,##0.00" in nf:
        return "#,##0.00"
    if "#,##0" in nf:
        return "#,##0"
    if "0.00" in nf:
        return "0.00"
    return ""


def _from_xlsx(data):
    import openpyxl
    if len(data) > 60 * 1024 * 1024:
        raise ValueError("This workbook is too large to open here.")
    wf = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    wv = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    sheets = []
    for i, ws in enumerate(wf.worksheets[:30]):
        vs = wv[ws.title]
        sh = blank_sheet(ws.title[:60])
        sh["id"] = f"s{i + 1}"
        n = 0
        for row in ws.iter_rows(max_row=min(ws.max_row, 20000), max_col=min(ws.max_column, 200)):
            for c in row:
                v = c.value
                cached = vs[c.coordinate].value
                st = {}
                f = c.font
                if f is not None:
                    if f.b:
                        st["b"] = 1
                    if f.i:
                        st["i"] = 1
                    if f.u:
                        st["u"] = 1
                    col = _hex(f.color)
                    if col:
                        st["c"] = col
                if c.fill is not None and c.fill.fill_type == "solid":
                    bg = _hex(c.fill.fgColor)
                    if bg and bg != "#ffffff":
                        st["bg"] = bg
                if c.alignment is not None and c.alignment.horizontal in ("left", "center", "right"):
                    st["al"] = c.alignment.horizontal
                if c.alignment is not None and c.alignment.wrap_text:
                    st["wrap"] = 1
                fm = _fmt_from(c.number_format)
                if fm:
                    st["fmt"] = fm
                if v is None and not st:
                    continue
                cell = {}
                if isinstance(v, str) and v.startswith("="):
                    cell["f"] = v
                    cell["r"] = _plain(cached)
                elif v is not None:
                    pv = _plain(v)
                    if isinstance(v, (datetime.datetime, datetime.date)) and "fmt" not in st:
                        st["fmt"] = "date" if not isinstance(v, datetime.datetime) or not (v.hour or v.minute) else "datetime"
                    cell["v"] = pv
                if st:
                    cell["s"] = st
                if cell:
                    sh["cells"][c.coordinate] = cell
                    n += 1
        for key, dim in ws.column_dimensions.items():
            if dim.width and re.fullmatch(r"[A-Z]+", key):
                sh["colw"][key] = int(dim.width * 7 + 5)
        sh["merges"] = [str(m) for m in ws.merged_cells.ranges][:500]
        if ws.freeze_panes:
            ci, ri = split_ref(ws.freeze_panes)
            if ci is not None:
                sh["freeze"] = {"r": ri, "c": ci}
        sheets.append(sh)
    return {"v": 1, "sheets": sheets or [blank_sheet()], "active": 0}


def _plain(v):
    if isinstance(v, datetime.datetime):
        return round((v - EPOCH).total_seconds() / 86400, 6)
    if isinstance(v, datetime.date):
        return (datetime.datetime(v.year, v.month, v.day) - EPOCH).days
    if isinstance(v, datetime.time):
        return round((v.hour * 3600 + v.minute * 60 + v.second) / 86400, 6)
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)


# ─────────────────────────── Excel out ───────────────────────────
def _rule(ws, x):
    """A colour rule as Excel keeps it."""
    from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule
    from openpyxl.styles import Font, PatternFill
    rng, st = _range(str(x.get("range") or "")), x.get("style") if isinstance(x.get("style"), dict) else {}
    if not rng:
        return
    at = f"{col_name(rng[0])}{rng[1] + 1}:{col_name(rng[2])}{rng[3] + 1}"
    hexa = lambda v: v[1:].upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", str(v or "")) else None      # noqa: E731
    look = {k: v for k, v in (("fill", PatternFill(bgColor=hexa(st.get("bg"))) if hexa(st.get("bg")) else None), ("font", Font(bold=bool(st.get("b")) or None, color=hexa(st.get("c"))) if st.get("b") or hexa(st.get("c")) else None)) if v}

    def lit(v):
        try:
            return f"{float(v):g}"
        except (TypeError, ValueError):
            return '"' + str(v).replace('"', '""') + '"'
    kind, a, b = x.get("type"), x.get("value"), x.get("value2")
    first = at.split(":")[0]
    fixed = re.sub(r"([A-Z]+)(\d+)", r"$\1$\2", at)
    if kind in ("gt", "lt", "eq", "between"):
        rule = CellIsRule(operator={"gt": "greaterThan", "lt": "lessThan", "eq": "equal", "between": "between"}[kind], formula=[lit(a)] + ([lit(b)] if kind == "between" else []), **look)
    elif kind == "scale":
        c = ["F87171", "FDE047", "4ADE80"][::-1 if st.get("reverse") else 1]
        rule = ColorScaleRule(start_type="min", start_color=c[0], mid_type="percentile", mid_value=50, mid_color=c[1], end_type="max", end_color=c[2])
    elif kind == "bar":
        rule = DataBarRule(start_type="min", end_type="max", color=hexa(st.get("bg")) or "257DE0")
    else:
        try:
            n = max(1, int(float(a or 10)))
        except (TypeError, ValueError):
            n = 10
        f = {"text": f"ISNUMBER(SEARCH({lit(str(a or ''))},{first}))", "dup": f"COUNTIF({fixed},{first})>1", "blank": f"LEN({first})=0", "above": f"{first}>AVERAGE({fixed})", "below": f"{first}<AVERAGE({fixed})",
             "top": f"{first}>=LARGE({fixed},MIN({n},COUNT({fixed})))", "bottom": f"{first}<=SMALL({fixed},MIN({n},COUNT({fixed})))"}.get(kind)
        if not f:
            return
        rule = FormulaRule(formula=[f], **look)
    ws.conditional_formatting.add(at, rule)


def to_xlsx(content, title=""):
    import openpyxl
    from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart, Series
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from .functions import expand
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sh in content.get("sheets") or [blank_sheet()]:
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", sh.get("name") or "Sheet")[:31])
        for ref, cell in (sh.get("cells") or {}).items():
            if split_ref(ref)[0] is None:
                continue
            c = ws[ref]
            f = cell.get("f")
            if f:
                c.value = expand(f if f.startswith("=") else "=" + f, content.get("fns"))      # Excel does not know our own functions
            else:
                c.value = cell.get("v")
            st = cell.get("s") or {}
            if any(st.get(k) for k in ("b", "i", "u", "c", "st", "fs")):
                c.font = Font(bold=bool(st.get("b")), italic=bool(st.get("i")), underline="single" if st.get("u") else None, strike=bool(st.get("st")),
                              size=round(float(st["fs"]) * .75, 1) if str(st.get("fs") or "").replace(".", "", 1).isdigit() else 11,
                              color=st["c"][1:].upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("c", "")) else None)
            if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("bg", "")):
                c.fill = PatternFill("solid", fgColor=st["bg"][1:].upper())
            if st.get("bd"):
                line = Side(style="thin", color="FF9CA3AF")
                c.border = Border(left=line, right=line, top=line, bottom=line)
            if st.get("al") or st.get("wrap"):
                c.alignment = Alignment(horizontal=st.get("al") or None, wrap_text=bool(st.get("wrap")))
            fm = st.get("fmt", "")
            if fm.startswith("cur:"):
                c.number_format = f'"{fm[4:]} "#,##0.00'
            elif fm in FMTS:
                c.number_format = FMTS[fm]
        for col, w in (sh.get("colw") or {}).items():
            if re.fullmatch(r"[A-Z]+", col):
                ws.column_dimensions[col].width = max(3, (float(w) - 5) / 7)
        for m in sh.get("merges") or []:
            try:
                ws.merge_cells(m)
            except ValueError:
                pass
        for x in (sh.get("cf") or [])[:60]:
            _rule(ws, x)
        fz = sh.get("freeze") or {}
        if fz.get("r") or fz.get("c"):
            ws.freeze_panes = f"{col_name(int(fz.get('c') or 0))}{int(fz.get('r') or 0) + 1}"
        for ch in (sh.get("charts") or [])[:20]:
            rng = _range(ch.get("range", ""))
            if not rng:
                continue
            c1, r1, c2, r2 = rng
            kind = ch.get("type", "bar")
            chart = {"bar": BarChart, "column": BarChart, "line": LineChart, "area": AreaChart, "pie": PieChart,
                     "doughnut": PieChart, "scatter": ScatterChart}.get(kind, BarChart)()
            if kind == "bar":
                chart.type = "bar"
            elif kind == "column":
                chart.type = "col"
            chart.title = (ch.get("title") or "")[:80] or None
            cats = Reference(ws, min_col=c1 + 1, min_row=r1 + 2, max_row=r2 + 1)
            if kind == "scatter":
                for k in range(c1 + 1, c2 + 1):
                    s = Series(Reference(ws, min_col=k + 1, min_row=r1 + 1, max_row=r2 + 1), cats, title_from_data=True)
                    chart.series.append(s)
            else:
                data = Reference(ws, min_col=c1 + 2, max_col=max(c1 + 2, c2 + 1), min_row=r1 + 1, max_row=r2 + 1)
                chart.add_data(data, titles_from_data=True)
                chart.set_categories(cats)
            anchor = ch.get("anchor") or f"{col_name(c2 + 2)}{r1 + 1}"
            ws.add_chart(chart, anchor if re.fullmatch(r"[A-Z]+\d+", anchor) else "H2")
    if not wb.worksheets:
        wb.create_sheet("Sheet1")
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _range(spec):
    m = re.fullmatch(r"\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)", (spec or "").upper().replace(" ", ""))
    if not m:
        return None
    c1, r1, c2, r2 = col_index(m.group(1)), int(m.group(2)) - 1, col_index(m.group(3)), int(m.group(4)) - 1
    return min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)


# ─────────────────────────── PDF ───────────────────────────
def to_pdf(content, title=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from .html import _fonts
    sheets = content.get("sheets") or [blank_sheet()]
    every = " ".join(str(value(c)) for sh in sheets for c in (sh.get("cells") or {}).values())
    F = _fonts(bool(re.search(r"[^\x00-\xff]", every)))
    widest = max((used(sh)[0] for sh in sheets), default=1)
    size = landscape(A4) if widest > 6 else A4
    margin = 12 * mm
    usable = size[0] - 2 * margin
    story = []
    hstyle = ParagraphStyle("h", fontName=F["b"], fontSize=13, leading=16, spaceAfter=6, textColor="#0f172a")
    for si, sh in enumerate(sheets):
        cols, rows = used(sh)
        if si:
            story.append(PageBreak())
        if len(sheets) > 1 or title:
            story.append(Paragraph(_esc(sh.get("name") or f"Sheet {si + 1}"), hstyle))
        if not rows:
            story.append(Paragraph("This sheet is empty.", ParagraphStyle("e", fontName=F["n"], fontSize=9)))
            continue
        cells = sh.get("cells") or {}
        colw = sh.get("colw") or {}
        widths = [float(colw.get(col_name(c), 88)) for c in range(cols)]
        groups, cur, tot = [], [], 0
        scale = min(1.0, usable / max(1, sum(widths) * 0.75))
        fsize = max(6.5, 9 * scale) if scale < 1 else 9
        if scale * 9 < 6.5:                              # too wide even at 6.5 pt: split the columns across pages
            scale = 6.5 / 9
            for c, w in enumerate(widths):
                if cur and tot + w * 0.75 * scale > usable:
                    groups.append(cur)
                    cur, tot = [], 0
                cur.append(c)
                tot += w * 0.75 * scale
            groups.append(cur)
        else:
            groups = [list(range(cols))]
        freeze = int((sh.get("freeze") or {}).get("r") or 0)
        for gi, group in enumerate(groups):
            if gi:
                story.append(PageBreak())
            data, style = [], [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5dbe1")),
                               ("FONT", (0, 0), (-1, -1), F["n"], fsize), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
            for r in range(rows):
                line = []
                for j, c in enumerate(group):
                    cell = cells.get(f"{col_name(c)}{r + 1}") or {}
                    st = cell.get("s") or {}
                    v = value(cell)
                    text = fmt_value(v, st.get("fmt", ""))
                    if st.get("wrap") and len(text) > 20:
                        line.append(Paragraph(_esc(text), ParagraphStyle(f"w{r}{c}", fontName=F["b"] if st.get("b") else F["n"],
                                                                        fontSize=fsize, leading=fsize * 1.2)))
                    else:
                        line.append(text[:400])
                    if st.get("b") and st.get("i"):
                        style.append(("FONT", (j, r), (j, r), F["bi"], fsize))
                    elif st.get("b"):
                        style.append(("FONT", (j, r), (j, r), F["b"], fsize))
                    elif st.get("i"):
                        style.append(("FONT", (j, r), (j, r), F["i"], fsize))
                    if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("c", "")):
                        style.append(("TEXTCOLOR", (j, r), (j, r), colors.HexColor(st["c"])))
                    if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("bg", "")):
                        style.append(("BACKGROUND", (j, r), (j, r), colors.HexColor(st["bg"])))
                    al = st.get("al") or ("RIGHT" if isinstance(v, (int, float)) and not isinstance(v, bool) else "")
                    if al:
                        style.append(("ALIGN", (j, r), (j, r), al.upper()))
                data.append(line)
            t = Table(data, colWidths=[widths[c] * 0.75 * scale for c in group], repeatRows=freeze or 0)
            t.setStyle(TableStyle(style))
            story.append(t)
        for ch in (sh.get("charts") or [])[:12]:
            d = chart_drawing(sh, ch, F, min(usable, 480))
            if d is not None:
                story.append(Spacer(1, 10))
                story.append(d)
    buf = io.BytesIO()

    def deco(c, doc):
        c.saveState()
        c.setFont(F["n"], 7.5)
        c.setFillGray(0.45)
        c.drawString(margin, 7 * mm, (title or "")[:120])
        c.drawRightString(size[0] - margin, 7 * mm, f"{doc.page}")
        c.restoreState()
    SimpleDocTemplate(buf, pagesize=size, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                      title=title or "Spreadsheet", author="EasyOffice").build(story, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


def _esc(s):
    import html
    return html.escape(str(s), quote=False)


PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def chart_series(sheet, ch):
    """(categories, [(name, [numbers])]) from a chart's range: first column = categories, first row = names."""
    rng = _range(ch.get("range", ""))
    if not rng:
        return None
    c1, r1, c2, r2 = rng
    cells = sheet.get("cells") or {}

    def v(c, r):
        return value(cells.get(f"{col_name(c)}{r + 1}"))
    cats = [fmt_value(v(c1, r)) for r in range(r1 + 1, r2 + 1)]
    series = []
    for c in range(c1 + 1, c2 + 1):
        nums = []
        for r in range(r1 + 1, r2 + 1):
            x = v(c, r)
            nums.append(float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0)
        series.append((fmt_value(v(c, r1)) or col_name(c), nums))
    return cats, series


def chart_drawing(sheet, ch, F, width):
    from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
    from reportlab.graphics.charts.legends import Legend
    from reportlab.graphics.charts.linecharts import HorizontalLineChart
    from reportlab.graphics.charts.piecharts import Pie
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors
    got = chart_series(sheet, ch)
    if not got or not got[1] or not got[0]:
        return None
    cats, series = got
    kind = ch.get("type", "column")
    h = width * 0.55
    d = Drawing(width, h)
    if ch.get("title"):
        d.add(String(width / 2, h - 12, str(ch["title"])[:80], fontName=F["b"], fontSize=10, textAnchor="middle"))
    pal = [colors.HexColor(c) for c in PALETTE]
    if kind in ("pie", "doughnut"):
        p = Pie()
        p.x, p.y, p.width, p.height = 20, 20, h - 50, h - 50
        p.data = [max(0, x) for x in series[0][1]] or [1]
        p.labels = None
        for i in range(len(p.data)):
            p.slices[i].fillColor = pal[i % len(pal)]
            p.slices[i].strokeColor = colors.white
        if kind == "doughnut":
            p.innerRadiusFraction = 0.5
        d.add(p)
        lg = Legend()
        lg.x, lg.y = h - 10, h - 40
        lg.fontName, lg.fontSize = F["n"], 7.5
        lg.colorNamePairs = [(pal[i % len(pal)], f"{c} ({series[0][1][i]:g})") for i, c in enumerate(cats[:16])]
        d.add(lg)
        return d
    if kind == "line" or kind == "area":
        c = HorizontalLineChart()
    elif kind == "bar":
        c = HorizontalBarChart()
    else:
        c = VerticalBarChart()
    c.x, c.y, c.width, c.height = 45, 40, width - 150, h - 70
    c.data = [s[1] for s in series][:8]
    c.categoryAxis.categoryNames = [x[:14] for x in cats]
    c.categoryAxis.labels.fontName = F["n"]
    c.categoryAxis.labels.fontSize = 7
    c.valueAxis.labels.fontName = F["n"]
    c.valueAxis.labels.fontSize = 7
    if len(cats) > 8 and kind not in ("bar",):
        c.categoryAxis.labels.angle = 30
        c.categoryAxis.labels.boxAnchor = "ne"
    allv = [x for s in c.data for x in s]
    c.valueAxis.valueMin = min(0, min(allv)) if allv else 0
    for i in range(len(c.data)):
        if hasattr(c, "bars"):
            c.bars[i].fillColor = pal[i % len(pal)]
            c.bars[i].strokeColor = None
        else:
            c.lines[i].strokeColor = pal[i % len(pal)]
            c.lines[i].strokeWidth = 2
    d.add(c)
    lg = Legend()
    lg.x, lg.y = width - 95, h - 40
    lg.fontName, lg.fontSize = F["n"], 7.5
    lg.colorNamePairs = [(pal[i % len(pal)], s[0][:18]) for i, s in enumerate(series[:8])]
    d.add(lg)
    return d
