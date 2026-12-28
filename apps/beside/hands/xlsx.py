"""Excel files, changed cell by cell in their own XML. Results of formulas are worked out here where this is possible, and
Excel is told to work everything out again when it opens the file."""
import copy
import posixpath
import re

from . import Cant
from .formula import Err, cut_sheet, moved, quote_sheet, shift_rows
from .formula import col_index, col_name
from .formula import rename_sheet as renamed
from .ooxml import OD, Package, el
from .table import Table

M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
N = f"{{{M}}}"
R = f"{{{OD}}}"
DR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
CH = "http://schemas.openxmlformats.org/drawingml/2006/chart"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
X14F = "{http://schemas.microsoft.com/office/excel/2006/main}f"
DAYS = {14, 15, 16, 17, 22, 27, 30, 36, 45, 46, 47, 50, 57}
BUILT = {"0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9, "0.00%": 10, "yyyy-mm-dd": None}


class Xlsx(Table):
    def __init__(self, data):
        self.p = Package(data)
        rel = next((t for k, t, _e in self.p.rels("").values() if k == "officeDocument"), "xl/workbook.xml")
        self.wbn = rel
        wb = self.p.tree(rel)
        if wb.tag != N + "workbook":
            raise Cant("This Excel file is in the “strict” format. Save it as a normal .xlsx once, then I can work on it.")
        rels = self.p.rels(rel)
        self.sheets, self.names = [], []
        for s in wb.find(N + "sheets"):
            kind, t, _x = rels.get(s.get(R + "id"), ("", "", False))
            if kind == "worksheet":
                self.sheets.append({"el": s, "part": t})
                self.names.append(s.get("name"))
        self.base = 1462 if (wb.find(N + "workbookPr") is not None and wb.find(N + "workbookPr").get("date1904") in ("1", "true")) else 0
        self.stringsn = next((t for k, t, _e in rels.values() if k == "sharedStrings"), None)
        self.stylesn = next((t for k, t, _e in rels.values() if k == "styles"), None)
        self._strings, self._fmt, self._styled, self._days = None, None, {}, {}
        self.ready()

    # -- a sheet, opened when somebody looks at it
    def sheet(self, si):
        s = self.sheets[si]
        if "rows" in s:
            return s
        t = self.p.tree(s["part"])
        data = t.find(N + "sheetData")
        rows, cells, shared, w, n = {}, {}, {}, 0, 0
        for r in data.iterchildren(N + "row"):
            n = int(r.get("r")) if r.get("r") else n + 1
            r.set("r", str(n))
            rows[n - 1] = r
            c = -1
            for x in r.iterchildren(N + "c"):
                ref = x.get("r")
                c = col_index(re.match(r"[A-Z]+", ref).group(0)) if ref else c + 1
                x.set("r", f"{col_name(c)}{n}")
                cells[(c, n - 1)] = x
                if len(x):
                    w = max(w, c + 1)
                    f = x.find(N + "f")
                    if f is not None and f.get("t") == "shared" and f.text:
                        shared[f.get("si")] = (f.text, c, n - 1)
        s.update(tree=t, data=data, rows=rows, cells=cells, shared=shared, w=w, h=max((r for (_c, r), x in cells.items() if len(x)), default=-1) + 1)
        return s

    def edit(self, si):
        s = self.sheet(si)
        if not s.get("open"):
            if s["tree"].find(N + "sheetProtection") is not None and s["tree"].find(N + "sheetProtection").get("sheet") in ("1", "true"):
                raise Cant(f"The sheet “{self.names[si]}” is protected in Excel. Take the protection away first.")
            self.p.touch(s["part"])
            for (c, r), x in s["cells"].items():                  # formulas written once for many cells: each gets its own
                f = x.find(N + "f")
                if f is not None and f.get("t") == "shared":
                    text = self.formula(si, c, r)
                    for a in ("t", "si", "ref"):
                        f.attrib.pop(a, None)
                    f.text = text[1:]
            s["shared"], s["open"] = {}, True
        return s

    def size(self, si):
        s = self.sheet(si)
        return s["w"], s["h"]

    def cells(self, si):
        return [k for k, x in self.sheet(si)["cells"].items() if len(x)]

    def merges(self, si):
        m = self.sheet(si)["tree"].find(N + "mergeCells")
        out = []
        for x in m if m is not None else ():
            a, _, b = x.get("ref").partition(":")
            (c1, r1), (c2, r2) = _cr(a), _cr(b or a)
            out.append((c1, r1, c2, r2))
        return out

    @property
    def strings(self):
        if self._strings is None:
            self._strings = []
            if self.stringsn:
                for si in self.p.tree(self.stringsn).iterchildren(N + "si"):
                    self._strings.append("".join(t.text or "" for t in si.iter(N + "t") if t.getparent().tag != N + "rPh"))
        return self._strings

    def raw(self, si, c, r):
        x = self.sheet(si)["cells"].get((c, r))
        if x is None:
            return None
        t, v = x.get("t"), x.find(N + "v")
        if t == "inlineStr":
            i = x.find(N + "is")
            return "".join(y.text or "" for y in i.iter(N + "t") if y.getparent().tag != N + "rPh") if i is not None else None
        if v is None or v.text is None:
            return None
        if t == "s":
            try:
                return self.strings[int(v.text)]
            except (IndexError, ValueError):
                return None
        if t == "b":
            return v.text == "1"
        if t == "e":
            return Err(v.text)
        if t == "str":
            return v.text
        if t == "d":
            from . import iso_day
            return iso_day(v.text.rstrip("Z")) or v.text
        try:
            f = float(v.text)
            return int(f) if f == int(f) and abs(f) < 1e15 else f
        except (ValueError, OverflowError):
            return v.text

    def formula(self, si, c, r):
        s = self.sheet(si)
        x = s["cells"].get((c, r))
        f = x.find(N + "f") if x is not None else None
        if f is None:
            return None
        if f.get("t") == "shared" and not f.text:
            m = s["shared"].get(f.get("si"))
            return "=" + moved(m[0], c - m[1], r - m[2]) if m else None
        if f.get("t") == "array":
            return "{=" + (f.text or "") + "}"                    # (the engine leaves these to Excel)
        return "=" + f.text if f.text else None

    def defined(self, name):
        d = self.p.tree(self.wbn).find(N + "definedNames")
        for x in d if d is not None else ():
            if x.get("name", "").lower() == name.lower():
                return "=" + (x.text or "")
        return None

    # -- writing
    def _cell(self, si, c, r):
        s = self.edit(si)
        x = s["cells"].get((c, r))
        if x is not None:
            return x
        rw = s["rows"].get(r)
        if rw is None:
            rw = el(N + "row", {"r": r + 1})
            after = max((k for k in s["rows"] if k < r), default=None) if s["rows"] and r <= max(s["rows"]) else (max(s["rows"]) if s["rows"] else None)
            if after is None:
                s["data"].insert(0, rw)
            else:
                s["rows"][after].addnext(rw)
            s["rows"][r] = rw
        rw.attrib.pop("spans", None)
        x = el(N + "c", {"r": f"{col_name(c)}{r + 1}"})
        col = s["tree"].find(N + "cols")
        style = rw.get("s") if rw.get("customFormat") in ("1", "true") else next((k.get("style") for k in (col if col is not None else ()) if int(k.get("min")) <= c + 1 <= int(k.get("max")) and k.get("style")), None)
        if style:
            x.set("s", style)
        before = None
        for y in rw.iterchildren(N + "c"):
            if _cr(y.get("r"))[0] > c:
                before = y
                break
        if before is None:
            rw.append(x)
        else:
            before.addprevious(x)
        s["cells"][(c, r)] = x
        return x

    def _clear(self, x):
        for k in list(x):
            x.remove(k)
        for a in ("t", "cm", "vm"):
            x.attrib.pop(a, None)

    def _array(self, si, c, r):
        for (cc, rr), x in self.sheet(si)["cells"].items():
            f = x.find(N + "f")
            if f is not None and f.get("t") in ("array", "dataTable") and f.get("ref"):
                a, _, b = f.get("ref").partition(":")
                (c1, r1), (c2, r2) = _cr(a), _cr(b or a)
                if c1 <= c <= c2 and r1 <= r <= r2:
                    raise Cant(f"{self.at(si, c, r)} belongs to a formula over many cells. Change it in Excel.")

    def put(self, si, c, r, v):
        s = self.edit(si)
        if s.get("arrays") is None:
            s["arrays"] = any(f.get("t") in ("array", "dataTable") for f in s["data"].iter(N + "f"))
        if s["arrays"]:
            self._array(si, c, r)
        x = self._cell(si, c, r)
        self._clear(x)
        self._fill(x, v)
        if len(x):
            s["w"], s["h"] = max(s["w"], c + 1), max(s["h"], r + 1)

    def _fill(self, x, v):
        if v is None:
            return
        if isinstance(v, str) and v.startswith("=") and len(v) > 1:
            x.append(el(N + "f", text=v[1:]))
        elif isinstance(v, bool):
            x.set("t", "b")
            x.append(el(N + "v", text="1" if v else "0"))
        elif isinstance(v, (int, float)):
            x.append(el(N + "v", text=repr(v)))
        else:
            x.set("t", "inlineStr")
            t = el(N + "t", text=str(v))
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            x.append(el(N + "is", {}, t))

    def take(self, si, c, r):
        self.edit(si)
        x = self._cell(si, c, r)
        return copy.deepcopy(x), self.formula(si, c, r)

    def give(self, si, c, r, rec, dr):
        s, x = self.edit(si), self._cell(si, c, r)
        for k in list(x):
            x.remove(k)
        x.attrib.clear()
        x.set("r", f"{col_name(c)}{r + 1}")
        if rec is None:
            return
        old, f = rec
        for k, v in old.attrib.items():
            if k != "r":
                x.set(k, v)
        for k in old:
            x.append(copy.deepcopy(k))
        if f and not f.startswith("{"):
            x.find(N + "f").text = moved(f, 0, dr)[1:]
        s["h"] = max(s["h"], r + 1)

    # -- the look
    @property
    def styles(self):
        if not self.stylesn:
            self.stylesn = "xl/styles.xml"
            self.p.add(self.stylesn, (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{M}"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill>'
                                      '<patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
                                      '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs></styleSheet>').encode(), "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml")
            self.p.relate(self.wbn, "styles", self.stylesn)
        return self.p.tree(self.stylesn)

    def _xf(self, i):
        x = self.styles.find(N + "cellXfs")
        return x[i] if 0 <= i < len(x) else x[0]

    def is_day(self, si, c, r):
        x = self.sheet(si)["cells"].get((c, r))
        if x is None or not self.stylesn:
            return False
        i = int(x.get("s") or 0)
        if i not in self._days:
            n = int(self._xf(i).get("numFmtId") or 0)
            if self._fmt is None:
                self._fmt = {int(f.get("numFmtId")): f.get("formatCode", "") for f in self.styles.iter(N + "numFmt")}
            code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", self._fmt.get(n, ""))
            self._days[i] = n in DAYS or bool(re.search(r"[dmyhs]", code, re.I)) and not re.search(r"[0#]", code.replace("s.0", ""))
        return self._days[i]

    def make_day(self, si, c, r, clock=False):
        self._cell(si, c, r)
        if not self.is_day(si, c, r):
            self.look(si, c, r, {"number": "yyyy-mm-dd hh:mm" if clock else "yyyy-mm-dd"})

    def same_look(self, si, c, r, c0, r0):
        x = self.sheet(si)["cells"].get((c0, r0))
        if x is not None and x.get("s"):
            self._cell(si, c, r).set("s", x.get("s"))

    def look(self, si, c, r, s):
        x = self._cell(si, c, r)
        i = int(x.get("s") or 0)
        k = (i, tuple(sorted(s.items())))
        if k not in self._styled:
            self._styled[k] = self._new_style(i, s)
        x.set("s", str(self._styled[k]))

    def _add(self, group, item):
        g = self.styles.find(N + group)
        g.append(item)
        g.set("count", str(len(g)))
        return len(g) - 1

    def _new_style(self, i, s):
        st = self.styles
        self.p.touch(self.stylesn)
        xf = copy.deepcopy(self._xf(i))
        fonts, fills = st.find(N + "fonts"), st.find(N + "fills")
        if {"bold", "italic", "color"} & set(s):
            f = copy.deepcopy(fonts[int(xf.get("fontId") or 0)])
            for key, tag in (("bold", "b"), ("italic", "i")):
                if key in s:
                    for o in f.findall(N + tag):
                        f.remove(o)
                    if s[key]:
                        f.insert(0 if key == "bold" else len(f.findall(N + "b")), el(N + tag))
            if "color" in s:
                old = f.find(N + "color")
                new = el(N + "color", {"rgb": "FF" + s["color"]})
                if old is not None:
                    f.replace(old, new)
                else:                                            # the order of the parts matters to Excel: … sz, u, vertAlign, scheme; it reads color anywhere before name
                    name = f.find(N + "name")
                    (name.addprevious(new) if name is not None else f.append(new))
            xf.set("fontId", str(self._add("fonts", f)))
            xf.set("applyFont", "1")
        if "fill" in s:
            xf.set("fillId", str(self._add("fills", el(N + "fill", {}, el(N + "patternFill", {"patternType": "solid"}, el(N + "fgColor", {"rgb": "FF" + s["fill"]}), el(N + "bgColor", {"indexed": "64"}))))))
            xf.set("applyFill", "1")
        if "number" in s:
            code = s["number"]
            n = BUILT.get(code)
            if n is None:
                nf = st.find(N + "numFmts")
                if nf is None:
                    nf = el(N + "numFmts", {"count": 0})
                    st.insert(0, nf)
                have = next((int(x.get("numFmtId")) for x in nf if x.get("formatCode") == code), None)
                n = have or max([163] + [int(x.get("numFmtId")) for x in nf]) + 1
                if not have:
                    nf.append(el(N + "numFmt", {"numFmtId": n, "formatCode": code}))
                    nf.set("count", str(len(nf)))
                self._fmt = None
            xf.set("numFmtId", str(n))
            xf.set("applyNumberFormat", "1")
        if "align" in s or "wrap" in s:
            a = xf.find(N + "alignment")
            if a is None:
                a = el(N + "alignment")
                xf.insert(0, a)
            if "align" in s:
                a.set("horizontal", s["align"])
            if "wrap" in s:
                a.set("wrapText", "1" if s["wrap"] else "0")
            xf.set("applyAlignment", "1")
        return self._add("cellXfs", xf)

    # -- sheets
    def new_sheet(self, name):
        wb = self.p.touch(self.wbn)
        part = self.p.free(posixpath.join(posixpath.dirname(self.wbn), "worksheets", "sheet{}.xml"))
        self.p.add(part, f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{M}" xmlns:r="{OD}"><sheetData/></worksheet>'.encode(),
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
        rid = self.p.relate(self.wbn, "worksheet", part)
        sh = wb.find(N + "sheets")
        e = el(N + "sheet", {"name": name, "sheetId": max(int(x.get("sheetId")) for x in sh) + 1})
        e.set(R + "id", rid)
        sh.append(e)
        self.sheets.append({"el": e, "part": part})
        self.names.append(name)
        return len(self.names) - 1

    def widths(self, si, chars):
        s = self.edit(si)
        cols = el(N + "cols")
        for i, n in enumerate(chars):
            cols.append(el(N + "col", {"min": i + 1, "max": i + 1, "width": min(60, max(9, n + 3)), "customWidth": 1}))
        s["data"].addprevious(cols)

    def _formulas(self, fn):
        """Run fn(formula, name of the sheet it is on) over every formula of the file: cells, names, charts, rules."""
        for si, name in enumerate(self.names):
            s = self.sheet(si)
            go = False
            for (c, r) in list(s["cells"]):
                f = self.formula(si, c, r)
                if f and not f.startswith("{") and fn(f, name) != f:
                    go = True
                    break
            rules = [x for x in s["tree"].iter(N + "formula", N + "formula1", N + "formula2", X14F) if x.text]
            if go or any(fn(x.text, name) != x.text for x in rules):
                was = s["tree"].find(N + "sheetProtection")
                if was is not None and not s.get("open"):
                    raise Cant(f"Formulas on the protected sheet “{name}” would have to change too. Take the protection away first.")
                self.edit(si)
                for k, x in s["cells"].items():
                    f = x.find(N + "f")
                    if f is not None and f.text:
                        f.text = fn(f.text, name)
                for x in rules:
                    x.text = fn(x.text, name)
        d = self.p.tree(self.wbn).find(N + "definedNames")
        for x in d if d is not None else ():
            i = x.get("localSheetId")
            new = fn(x.text or "", self.names[int(i)] if i and int(i) < len(self.names) else "")
            if new != x.text:
                self.p.touch(self.wbn)
                x.text = new
        for part in [n for n in set(self.p.names) | set(self.p.new) if re.search(r"/charts/chart[^/]*\.xml$", n) and self.p.has(n)]:
            for f in self.p.tree(part).iter(f"{{{CH}}}f"):
                new = fn(f.text or "", "")
                if new != f.text:
                    self.p.touch(part)
                    f.text = new

    def rename(self, si, new):
        old = self.names[si]
        self._formulas(lambda f, here: renamed(f, old, new))
        self.p.touch(self.wbn)
        self.sheets[si]["el"].set("name", new)
        self.names[si] = new

    def tables(self, si):
        part = self.sheet(si)["part"]
        return [t for k, t, _x in self.p.rels(part).values() if k == "table"]

    def shift(self, si, at, n):
        """n rows more (or fewer) from row ``at`` on: cells, merged areas, rules, tables, pictures and formulas follow."""
        name, part = self.names[si], self.sheet(si)["part"]
        kinds = {k for k, _t, _x in self.p.rels(part).values()}
        if kinds & {"comments", "vmlDrawing", "threadedComment", "pivotTable"}:
            raise Cant("This sheet has notes or a pivot table; rows can only be moved in Excel here.")
        s = self.edit(si)
        for x in s["data"].iter(N + "f"):
            if x.get("t") in ("array", "dataTable"):
                raise Cant("This sheet has formulas over many cells; rows can only be moved in Excel here.")
        mv = lambda ref: shift_rows(ref, name, name, at, n)      # noqa: E731
        self._formulas(lambda f, here: shift_rows(f, here, name, at, n))
        rows, cells = {}, {}
        for r in sorted(s["rows"]):
            x = s["rows"][r]
            if n < 0 and at <= r + 1 < at - n:
                s["data"].remove(x)
                continue
            new = r + n if r + 1 >= at else r
            x.set("r", str(new + 1))
            for y in x.iterchildren(N + "c"):
                c = _cr(y.get("r"))[0]
                y.set("r", f"{col_name(c)}{new + 1}")
                cells[(c, new)] = y
            rows[new] = x
        s["rows"], s["cells"] = rows, cells
        s["h"] = max((r for (_c, r), x in cells.items() if len(x)), default=-1) + 1
        self.touched[si] = {c: {(r + n if r + 1 >= at else r) for r in rs if not (n < 0 and at <= r + 1 < at - n)} for c, rs in self.touched.get(si, {}).items()}
        t = s["tree"]
        for tag, a in (("mergeCell", "ref"), ("hyperlink", "ref"), ("autoFilter", "ref"), ("sortState", "ref"), ("conditionalFormatting", "sqref"), ("dataValidation", "sqref"), ("selection", "sqref"), ("selection", "activeCell"),
                       ("protectedRange", "sqref"), ("ignoredError", "sqref")):
            for x in list(t.iter(N + tag)):
                v = [y for y in (mv(z) for z in (x.get(a) or "").split()) if "#REF!" not in y]
                if v and not (tag == "mergeCell" and len(set(v[0].split(":"))) == 1):
                    x.set(a, " ".join(v))
                elif x.get(a):
                    p = x.getparent()
                    if tag == "selection":
                        x.set(a, "A1")
                        continue
                    p.remove(x)
                    if p.tag in (N + "mergeCells", N + "hyperlinks", N + "dataValidations", N + "ignoredErrors") and not len(p):
                        p.getparent().remove(p)
                        continue
                    if p.get("count"):
                        p.set("count", str(len(p)))
        for tn in self.tables(si):
            tb = self.p.touch(tn)
            for x in (tb, tb.find(N + "autoFilter")):
                if x is not None:
                    v = mv(x.get("ref"))
                    a, _, b = v.partition(":")
                    if "#REF!" in v or n < 0 and at <= int(re.sub(r"\D", "", tb.get("ref").split(":")[0])) < at - n or _cr(b or a)[1] <= _cr(a)[1]:
                        raise Cant("That would take away the heading or all rows of a table.")
                    x.set("ref", v)
        for k, dn, _x in self.p.rels(part).values():
            if k == "drawing":
                for rw in self.p.touch(dn).iter(f"{{{DR}}}row"):
                    r = int(rw.text)
                    if r + 1 >= at:
                        rw.text = str(max(at - 1, r + n) if n < 0 else r + n)
        for col, rs in list(self.touched[si].items()):
            if not rs:
                self.touched[si].pop(col)
        if n < 0:
            self._closed(si, at)

    def grown(self, si, end, new_end):
        for tn in self.tables(si):
            tb = self.p.tree(tn)
            a, _, b = tb.get("ref").partition(":")
            (c1, _r1), (c2, r2) = _cr(a), _cr(b or a)
            if r2 == end and tb.get("totalsRowCount") in (None, "0"):
                self.p.touch(tn)
                for x in (tb, tb.find(N + "autoFilter")):
                    if x is not None:
                        x.set("ref", f"{a}:{col_name(c2)}{new_end + 1}")

    # -- charts
    def chart(self, si, src, kind, c1, r1, c2, r2, title, c, r):
        s = self.edit(si)
        ref = lambda a, b, x, y: f"{quote_sheet(self.names[src])}!${col_name(a)}${b + 1}" + ("" if (a, b) == (x, y) else f":${col_name(x)}${y + 1}")      # noqa: E731
        esc = lambda v: re.sub(r"[&<>]", lambda m: {"&": "&amp;", "<": "&lt;", ">": "&gt;"}[m.group(0)], str(v))      # noqa: E731

        def cache(x, tag):
            vals = [(i, self.value(src, x, rr)) for i, rr in enumerate(range(r1 + 1, r2 + 1))]
            pts = "".join(f'<c:pt idx="{i}"><c:v>{esc(v if tag == "numCache" else self.show(src, x, r1 + 1 + i))}</c:v></c:pt>' for i, v in vals if v not in (None, "") and (tag == "strCache" or isinstance(v, (int, float))))
            return f'<c:{tag}>{"<c:formatCode>General</c:formatCode>" if tag == "numCache" else ""}<c:ptCount val="{r2 - r1}"/>{pts}</c:{tag}>'
        pal, ser = ["0B7A4B", "F59E0B", "2563EB", "DB2777", "7C3AED", "0891B2", "DC2626", "65A30D"], ""
        for i, x in enumerate(range(c1 + 1, min(c2, c1 + (1 if kind == "pie" else 8)) + 1)):
            fill = f'<a:solidFill><a:srgbClr val="{pal[i % 8]}"/></a:solidFill>'
            look = "".join(f'<c:dPt><c:idx val="{j}"/><c:bubble3D val="0"/><c:spPr><a:solidFill><a:srgbClr val="{pal[j % 8]}"/></a:solidFill></c:spPr></c:dPt>' for j in range(min(r2 - r1, 24))) if kind == "pie" else ""
            sp = "" if kind == "pie" else f'<c:spPr>{fill}</c:spPr>' if kind == "bar" else f'<c:spPr><a:ln w="28575" cap="rnd">{fill}<a:round/></a:ln></c:spPr><c:marker><c:symbol val="none"/></c:marker>'
            ser += (f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>{esc(ref(x, r1, x, r1))}</c:f><c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{esc(self.show(src, x, r1))}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
                    f'{sp}{"<c:invertIfNegative val=" + chr(34) + "0" + chr(34) + "/>" if kind == "bar" else ""}{look}'
                    f'<c:cat><c:strRef><c:f>{esc(ref(c1, r1 + 1, c1, r2))}</c:f>{cache(c1, "strCache")}</c:strRef></c:cat><c:val><c:numRef><c:f>{esc(ref(x, r1 + 1, x, r2))}</c:f>{cache(x, "numCache")}</c:numRef></c:val>'
                    f'{"<c:smooth val=" + chr(34) + "0" + chr(34) + "/>" if kind == "line" else ""}</c:ser>')
        axes = ('<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/><c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/>'
                '<c:tickLblPos val="nextTo"/><c:crossAx val="222"/><c:crosses val="autoZero"/></c:catAx><c:valAx><c:axId val="222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
                '<c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill><a:srgbClr val="E5E7EB"/></a:solidFill></a:ln></c:spPr></c:majorGridlines><c:numFmt formatCode="General" sourceLinked="1"/><c:majorTickMark val="none"/>'
                '<c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="111"/><c:crosses val="autoZero"/></c:valAx>')
        ids = '<c:axId val="111"/><c:axId val="222"/>'
        plot = {"bar": f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>{ser}<c:gapWidth val="70"/>{ids}</c:barChart>{axes}',
                "line": f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{ser}<c:marker val="1"/>{ids}</c:lineChart>{axes}',
                "pie": f'<c:pieChart><c:varyColors val="1"/>{ser}<c:firstSliceAng val="0"/></c:pieChart>'}[kind]
        legend = '<c:legend><c:legendPos val="r"/><c:overlay val="0"/></c:legend>' if kind == "pie" or c2 - c1 > 1 else ""
        body = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><c:chartSpace xmlns:c="{CH}" xmlns:a="{A}" xmlns:r="{OD}"><c:roundedCorners val="0"/><c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr><a:defRPr sz="1300" b="1"/></a:pPr><a:r>'
                f'<a:rPr lang="en-GB" sz="1300" b="1"/><a:t>{esc(title)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/><c:plotArea><c:layout/>{plot}</c:plotArea>{legend}<c:plotVisOnly val="1"/>'
                '<c:dispBlanksAs val="gap"/></c:chart></c:chartSpace>').encode()
        root = posixpath.dirname(self.wbn)
        cn = self.p.free(posixpath.join(root, "charts", "chart{}.xml"))
        self.p.add(cn, body, "application/vnd.openxmlformats-officedocument.drawingml.chart+xml")
        dn = next((t for k, t, _x in self.p.rels(s["part"]).values() if k == "drawing"), None)
        if dn is None:
            dn = self.p.free(posixpath.join(root, "drawings", "drawing{}.xml"))
            self.p.add(dn, f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr xmlns:xdr="{DR}" xmlns:a="{A}"/>'.encode(), "application/vnd.openxmlformats-officedocument.drawing+xml")
            d = el(N + "drawing")
            d.set(R + "id", self.p.relate(s["part"], "drawing", dn))
            late = [N + x for x in ("legacyDrawing", "legacyDrawingHF", "drawingHF", "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst")]
            nxt = next((x for x in s["tree"] if x.tag in late), None)
            (s["tree"].append(d) if nxt is None else nxt.addprevious(d))
        rid = self.p.relate(dn, "chart", cn)
        t = self.p.touch(dn)
        from .ooxml import xml
        n = max([1] + [int(x.get("id")) for x in t.iter(f"{{{DR}}}cNvPr") if (x.get("id") or "").isdigit()]) + 1
        t.append(xml((f'<xdr:twoCellAnchor xmlns:xdr="{DR}" xmlns:a="{A}"><xdr:from><xdr:col>{c}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{r}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>{c + 8}</xdr:col>'
                      f'<xdr:colOff>0</xdr:colOff><xdr:row>{r + 17}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to><xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="{n}" name="Chart {n}" descr="{esc(title).replace(chr(34), "&quot;")}"/>'
                      f'<xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="{CH}"><c:chart xmlns:c="{CH}" xmlns:r="{OD}" r:id="{rid}"/></a:graphicData>'
                      '</a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>').encode()))

    # -- the end
    def settle(self):
        """Results of the formulas that hang on what changed."""
        if not self.touched:
            return
        for (si, c, r), v in self.recount().items():
            self._result(si, c, r, v)

    def _result(self, si, c, r, v):
        s = self.sheet(si)
        x = s["cells"].get((c, r))
        f = x.find(N + "f")
        if not s.get("open"):
            self.p.touch(s["part"])
        for o in x.findall(N + "v"):
            x.remove(o)
        x.attrib.pop("t", None)
        if v is None:
            return
        n = el(N + "v", text="1" if v is True else "0" if v is False else repr(v) if isinstance(v, (int, float)) else str(v))
        t = "b" if isinstance(v, bool) else "e" if isinstance(v, Err) else "str" if isinstance(v, str) else None
        if t:
            x.set("t", t)
        f.addnext(n)

    def save(self):
        self.settle()
        for si, s in enumerate(self.sheets):
            if not s.get("open"):
                continue
            d = s["tree"].find(N + "dimension")
            if d is not None and s["h"]:
                d.set("ref", f"A1:{col_name(max(0, s['w'] - 1))}{s['h']}")
            for tn in self.tables(si):                            # a table's headings must be the words in its first row
                tb = self.p.tree(tn)
                if tb.get("headerRowCount") == "0":
                    continue
                c1, r1 = _cr(tb.get("ref").split(":")[0])
                seen = set()
                for i, col in enumerate(tb.find(N + "tableColumns")):
                    have = self.show(si, c1 + i, r1) or f"Column{i + 1}"
                    name, k = have, 2
                    while name.lower() in seen:
                        name, k = f"{have}{k}", k + 1
                    seen.add(name.lower())
                    if name != have or self.raw(si, c1 + i, r1) is not None and not isinstance(self.raw(si, c1 + i, r1), str):
                        self.put(si, c1 + i, r1, name)
                    if col.get("name") != name and col.get("name", "").replace("_x000a_", "\n") != name:
                        self.p.touch(tn)
                        col.set("name", name)
        wb = self.p.touch(self.wbn)
        cp = wb.find(N + "calcPr")
        if cp is None:
            cp = el(N + "calcPr")
            late = [N + x for x in ("oleSize", "customWorkbookViews", "pivotCaches", "smartTagPr", "smartTagTypes", "webPublishing", "fileRecoveryPr", "webPublishObjects", "extLst")]
            nxt = next((x for x in wb if x.tag in late), None)
            (wb.append(cp) if nxt is None else nxt.addprevious(cp))
        cp.set("fullCalcOnLoad", "1")
        for rid, (k, t, _x) in list(self.p.rels(self.wbn).items()):
            if k == "calcChain":
                self.p.unrelate(self.wbn, rid)
                if self.p.has(t):
                    self.p.drop(t)
        return self.p.save()


def _cr(ref):
    m = re.fullmatch(r"\$?([A-Z]+)\$?(\d+)", ref)
    return col_index(m.group(1)), int(m.group(2)) - 1


__all__ = ["Xlsx", "cut_sheet"]
