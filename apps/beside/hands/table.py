"""What Easy can do with any table (Excel, EasyOffice Sheets, CSV): the work itself, the same for all three. The books
(xlsx.py, sheets.py) only know how to read and write one cell of their format."""
import re

from . import Cant, clip, colour, iso_day, row, words
from .formula import (ONE, Calc, Err, Unknown, as_text, col_index, col_name, cut_sheet, moved, quote_sheet, text, uses)

SHOW = 300                    # rows of before and after that are kept for the page
MAX_CELLS = 200000

HOW = """Changes you can make in this spreadsheet (cells are written Sheet!B2; quote names with spaces: 'My sheet'!B2):
{"op":"set","at":"Sales!B2","to":1200}  a number, a text, a date "2026-12-28", null to empty it, or a formula "=SUM(B2:B9)"
{"op":"set","at":"Sales!A2","rows":[["Awa",12],["Ebrima",9]]}  a block, starting at that cell
{"op":"fill","at":"Sales!E2:E90","formula":"=C2*D2"}  the formula of the first cell; it is adapted to every other cell
{"op":"replace","find":"Bnajul","to":"Banjul","at":"Sales!C:C"}  in every text of that range ("at" may be left out)
{"op":"sort","at":"Sales!A1:F90","by":"C","desc":true}  the first row of the range is the heading
{"op":"dedupe","at":"Sales!A1:F90","by":["A","B"]}  keeps the first of each
{"op":"clean","at":"Sales!B2:B90","how":"trim"}  how: trim, numbers (text that is a number), upper, lower, title
{"op":"append","sheet":"Sales","rows":[["Awa",12]]}  new rows under the last one
{"op":"insert_rows","sheet":"Sales","at":5,"count":2}   {"op":"delete_rows","sheet":"Sales","rows":[7,12]}
{"op":"format","at":"Sales!A1:F1","bold":true,"italic":false,"fill":"#dcfce7","color":"#14532d","align":"center","number":"#,##0.00"}
{"op":"sheet","name":"Summary","rows":[["Town","Total"],["Banjul","=SUMIF(Sales!C:C,A2,Sales!D:D)"]]}  a new sheet
{"op":"rename_sheet","sheet":"Sheet1","to":"Sales"}
{"op":"chart","sheet":"Sales","type":"bar","range":"A1:B12","title":"Sales by town","at":"H2"}  type: bar, line, pie; the first column holds the names, the first row the headings
Prefer formulas to fixed results, so the sheet keeps working when the numbers change."""


def area(ref, book, cur=0):
    """'Sales!B2:C9', 'B:B', 'Sales' → (si, c1, r1, c2, r2), kept inside what is used."""
    ref = str(ref or "").strip()
    s, r = cut_sheet(ref)
    if s is None and ref.lower() in book.index:
        s, r = ref, ""
    si = cur if s is None else book.index.get(s.lower())
    if si is None:
        raise Cant(f"There is no sheet “{s}”.")
    w, h = book.size(si)
    r = r.replace("$", "").upper()
    if not r:
        return si, 0, 0, max(0, w - 1), max(0, h - 1)
    m = re.fullmatch(r"([A-Z]{1,3})?(\d+)?(?::([A-Z]{1,3})?(\d+)?)?", r)
    if not m or not (m.group(1) or m.group(2)) or ":" in r and not (m.group(3) or m.group(4)):
        raise Cant(f"“{clip(ref, 40)}” is not a cell or a range.")
    a, b, c, d = m.groups()
    if ":" not in r:
        if not (a and b):
            c, d = a, b
        else:
            c, d = a, b
    c1, r1 = col_index(a) if a else 0, int(b) - 1 if b else 0
    c2, r2 = col_index(c) if c else max(0, w - 1), int(d) - 1 if d else max(0, h - 1)
    c1, c2, r1, r2 = min(c1, c2), max(c1, c2), min(r1, r2), max(r1, r2)
    if r1 < 0 or c2 >= 16384 or r2 >= 1048576:
        raise Cant(f"“{clip(ref, 40)}” is outside the sheet.")
    return si, c1, r1, c2, r2


class Table:
    """A book of sheets. Below: names, size, raw, formula, defined, put, look, take, give, shift, new_sheet, … by format."""
    HOW = HOW
    unit = "cell"
    fns = None                                         # functions people built themselves (apps/office/functions.py)

    def ready(self):
        self.touched = {}                              # cells whose value changed: {si: {c: {r}}}
        self.answers = {}

    @property
    def index(self):
        return {n.lower(): i for i, n in enumerate(self.names)}

    def at(self, si, c, r):
        return f"{quote_sheet(self.names[si])}!{col_name(c)}{r + 1}"

    def ref(self, si, c1, r1, c2, r2):
        return self.at(si, c1, r1) + ("" if (c1, r1) == (c2, r2) else f":{col_name(c2)}{r2 + 1}")

    # -- values, worked out where the file has none
    def value(self, si, c, r):
        k = (si, c, r)
        if k in self.answers:
            return self.answers[k]
        if self.formula(si, c, r) is not None and self.raw(si, c, r) is None:
            self.answers[k] = self._work(k)
            return self.answers[k]
        return self.raw(si, c, r)

    def _work(self, k):
        try:
            if "calc" not in self.answers:                         # one engine until something changes: it remembers
                self.answers["calc"] = Calc(_Live(self))
            return self.answers["calc"].cell(*k)
        except Unknown:
            return None

    def show(self, si, c, r):
        v = self.value(si, c, r)
        if v is None:
            return "(not worked out)" if self.formula(si, c, r) else ""
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if self.is_day(si, c, r):
                try:
                    return as_text(v, "yyyy-mm-dd" if v == int(v) else "yyyy-mm-dd hh:mm")
                except Exception:                                # noqa: BLE001 - a number that is no day
                    pass
            return f"{round(v, 6):.15g}" if isinstance(v, float) else str(v)
        return text(v) if not isinstance(v, Err) else str(v)

    def said(self, si, c, r):
        """For before and after: the formula with its result."""
        f, v = self.formula(si, c, r), self.show(si, c, r)
        return f"{f}  →  {v}" if f else v

    # -- the work
    def do(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a spreadsheet.")
        return fn(op)

    def _put(self, si, c, r, v, rows, like=None):
        if isinstance(v, (dict, list)):
            raise Cant("A cell holds one value.")
        before, was_text = self.said(si, c, r), isinstance(self.raw(si, c, r), str) and self.formula(si, c, r) is None
        if isinstance(v, str):
            v = words(v, 32000)
            if v.startswith("=") and len(v) > 1:
                self._check(v)
            elif v == "":
                v = None
            else:
                d = iso_day(v)
                if d is not None:
                    v = d
                    self.make_day(si, c, r, d != int(d))
        self.put(si, c, r, v)
        self.touched.setdefault(si, {}).setdefault(c, set()).add(r)
        self.answers = {}
        if len(rows) < SHOW:
            rows.append([si, c, r, before + (" (text)" if was_text and isinstance(v, (int, float)) and re.fullmatch(r"\s*[-\d.,]+\s*", before) else "")])

    def _check(self, f):
        if re.search(r"\b(WEBSERVICE|IMPORT\w+|HYPERLINK|DDE|CALL|EXEC|REGISTER)\s*\(|\[[^\]]+\][^!]*!|\|", f, re.I):
            raise Cant("That formula reaches outside this file. I do not write such formulas.")
        depth, inside = 0, False
        for ch in f:
            if ch == '"':
                inside = not inside
            elif not inside:
                depth += (ch == "(") - (ch == ")")
        if depth or inside:
            raise Cant(f"The formula {clip(f, 60)} is not complete.")
        for m in re.finditer(r"(?:'((?:[^']|'')+)'|([A-Za-z_][\w.]*))!", re.sub(r'"[^"]*"', '""', f)):
            s = (m.group(1) or "").replace("''", "'") or m.group(2)
            if s.lower() not in self.index:
                raise Cant(f"The formula looks at a sheet “{s}” that is not in this file.")

    def _out(self, say, rows, more=0):
        """The rows get their 'after' in run(), when the formulas are worked out."""
        return {"say": say, "cells": rows, "rows": [], "more": more}

    def _settled(self):
        if self.touched:
            self.settle()
            self.touched, self.answers = {}, {}

    def run(self, op):
        """One change, with the results that follow from it — and what every cell shows now."""
        plain = op.get("op") == "set" and "to" in op and not isinstance(op["to"], (list, dict)) and not str(op["to"]).startswith("=")
        if not plain:                                            # hundreds of single cells: the formulas are worked out once, after them
            self._settled()
        x = self.do(op)
        if not plain:
            self._settled()
        for si, c, r, before in x.pop("cells", []):
            a = self.said(si, c, r)
            if a != before:
                x["rows"].append(row(self.at(si, c, r), before, a))
        return x

    def _many(self, n):
        if n > MAX_CELLS:
            raise Cant("That is too many cells at once.")

    def do_set(self, op):
        si, c1, r1, c2, r2 = area(op.get("at"), self)
        rows, block = [], op.get("rows")
        if block is None and isinstance(op.get("to"), list):
            block = op["to"] if op["to"] and isinstance(op["to"][0], list) else [op["to"]]
        if block is not None:
            if not isinstance(block, list):
                raise Cant("“rows” has to be a list of rows.")
            block = [b if isinstance(b, list) else [b] for b in block]
            self._many(sum(map(len, block)))
            for i, line in enumerate(block):
                for j, v in enumerate(line):
                    self._put(si, c1 + j, r1 + i, v, rows)
            return self._out(f"Write {sum(map(len, block))} cells from {self.at(si, c1, r1)}", rows)
        if "to" not in op:
            raise Cant("What should be in the cell is missing.")
        if isinstance(op["to"], str) and op["to"].startswith("=") and (c1, r1) != (c2, r2):
            return self.do_fill({**op, "formula": op["to"]})
        self._many((c2 - c1 + 1) * (r2 - r1 + 1))
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                self._put(si, c, r, op["to"], rows)
        return self._out(f"Change {self.ref(si, c1, r1, c2, r2)}", rows)

    def do_fill(self, op):
        si, c1, r1, c2, r2 = area(op.get("at"), self)
        f = str(op.get("formula") or op.get("to") or "")
        if not f.startswith("="):
            raise Cant("A formula begins with “=”.")
        self._many((c2 - c1 + 1) * (r2 - r1 + 1))
        rows = []
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                self._put(si, c, r, moved(f, c - c1, r - r1), rows)
        return self._out(f"Fill {self.ref(si, c1, r1, c2, r2)} with {clip(f, 80)}", rows)

    def do_replace(self, op):
        find, to = words(op.get("find")), words(op.get("to"))
        if not find:
            raise Cant("The words to look for are missing.")
        places = [area(op["at"], self)] if op.get("at") else [area(quote_sheet(n) + "!", self) for n in self.names]
        rx, rows, n = re.compile(re.escape(find), 0 if op.get("case", True) else re.I), [], 0
        for si, c1, r1, c2, r2 in places:
            for c, r in self.cells(si):
                if c1 <= c <= c2 and r1 <= r <= r2 and self.formula(si, c, r) is None:
                    v = self.raw(si, c, r)
                    if isinstance(v, str) and rx.search(v):
                        new = to if op.get("whole") and rx.fullmatch(v) else v if op.get("whole") else rx.sub(lambda m: to, v)
                        if new != v:
                            self._put(si, c, r, new, rows)
                            n += 1
        if not n:
            raise Cant(f"“{clip(find, 60)}” is not in there.")
        return self._out(f"Replace “{clip(find, 40)}” with “{clip(to, 40)}” in {n} cell{'s' * (n != 1)}", rows, max(0, n - SHOW))

    def do_clean(self, op):
        si, c1, r1, c2, r2 = area(op.get("at"), self)
        how, rows, n = str(op.get("how") or "trim"), [], 0
        if how not in ("trim", "numbers", "upper", "lower", "title"):
            raise Cant(f"I do not know the cleaning “{clip(how, 30)}”.")
        for c, r in self.cells(si):
            if not (c1 <= c <= c2 and r1 <= r <= r2) or self.formula(si, c, r) is not None:
                continue
            v = self.raw(si, c, r)
            if not isinstance(v, str) or isinstance(v, Err):
                continue
            s = re.sub(r"[\s\u00a0]+", " ", v).strip()
            new = s
            if how == "numbers":
                m = re.fullmatch(r"\(?(?:[A-Z]{1,3}|[$€£])?\s*(-?[\d,. ]+?)\s*(%?)\)?", s)
                if not m or not re.search(r"\d", s) or re.match(r"0\d", s) or s.startswith("+"):          # 0077… is a phone number
                    continue
                x = m.group(1).replace(" ", "")
                x = x.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})*(\.\d+)?|-?\d+(\.\d+)?", x) else x.replace(".", "").replace(",", ".") if re.fullmatch(r"-?\d{1,3}(\.\d{3})*,\d+|-?\d+,\d{1,2}", x) else ""
                if not x:
                    continue
                new = float(x) / (100 if m.group(2) else 1) * (-1 if s.startswith("(") else 1)
                new = int(new) if new == int(new) else new
            elif how in ("upper", "lower"):
                new = getattr(s, how)()
            elif how == "title":
                new = re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), s)
            if new != v:
                self._put(si, c, r, new, rows)
                n += 1
        if not n:
            raise Cant("There is nothing to clean there.")
        return self._out(f"Clean {n} cell{'s' * (n != 1)} in {self.ref(si, c1, r1, c2, r2)} ({how})", rows, max(0, n - SHOW))

    def _own_row(self, si, c1, r1, c2, r2, what):
        """Rows may only change places when their formulas look at their own row (or at fixed cells) — and nobody outside
        looks at single cells of them."""
        for c, r in self.cells(si):
            f = self.formula(si, c, r)
            if f is None or not (c1 <= c <= c2 and r1 <= r <= r2):
                continue
            try:
                for i, _a, x, _b, y in uses(f, si, self.index, self.size):
                    if i == si and (x, y) != (r, r) and not (y < r1 or x > r2):
                        raise Cant(f"{self.at(si, c, r)} has a formula that looks at other rows ({clip(f, 60)}). I do not {what} here: the results would become wrong.")
            except Unknown:
                raise Cant(f"I cannot read the formula in {self.at(si, c, r)}, so I do not {what} here.") from None
        for a, b, c, d in self.merges(si):
            if not (d < r1 or b > r2 or c < c1 or a > c2):
                raise Cant("There are merged cells in this range. Take the merging away first.")

    def _col(self, by, si, c1, r1, c2):
        s = str(by or "").strip()
        for c in range(c1, c2 + 1):
            if self.show(si, c, r1).strip().lower() == s.lower() and s:
                return c
        if re.fullmatch(r"[A-Za-z]{1,3}", s) and c1 <= col_index(s) <= c2:
            return col_index(s)
        raise Cant(f"There is no column “{clip(s, 40)}” in this range.")

    def _rewrite(self, si, c1, c2, r1, old, new, rows):
        """Lines ``old`` (row numbers now) shall stand in the order ``new`` from r1 on; None = an empty line."""
        recs = {r: [self.take(si, c, r) for c in range(c1, c2 + 1)] for r in new if r is not None}
        before = {(c, r): self.said(si, c, r) for r in old[:SHOW] for c in range(c1, c2 + 1)}
        for i, src in enumerate(new):
            r = r1 + i
            if src == r:
                continue
            for j, c in enumerate(range(c1, c2 + 1)):
                self.give(si, c, r, recs[src][j] if src is not None else None, r - (src if src is not None else r))
                self.touched.setdefault(si, {}).setdefault(c, set()).add(r)
        self.answers = {}
        rows += [[si, c, r, b] for (c, r), b in before.items()][:SHOW]

    def do_sort(self, op):
        si, c1, r1, c2, r2 = area(op.get("at") or op.get("sheet"), self)
        r2 = min(r2, self.size(si)[1] - 1)
        while r2 > r1 and all(self.show(si, c, r2) == "" for c in range(c1, c2 + 1)):
            r2 -= 1
        head = 0 if op.get("heading") is False else 1
        if r2 - r1 - head < 1:
            raise Cant("There is nothing to sort.")
        by = op.get("by") if isinstance(op.get("by"), list) else [op.get("by")]
        cols = [self._col(b, si, c1, r1, c2) for b in by]
        self._own_row(si, c1, r1 + head, c2, r2, "sort")
        old = list(range(r1 + head, r2 + 1))
        new = old[:]
        down = bool(op.get("desc"))
        for c in reversed(cols):
            def key(r, c=c):
                v = self.value(si, c, r)
                return (0, v, "") if isinstance(v, (int, float)) and not isinstance(v, bool) else (1, 0, text(v).lower() if not isinstance(v, Err) else str(v))
            full = [r for r in new if self.value(si, c, r) not in (None, "")]
            empty = [r for r in new if self.value(si, c, r) in (None, "")]           # empty ones stay at the end
            new = sorted(full, key=key, reverse=down) + empty
        if new == old:
            raise Cant("It is already in this order.")
        rows = []
        self._rewrite(si, c1, c2, r1 + head, old, new, rows)
        return self._out(f"Sort {self.ref(si, c1, r1, c2, r2)} by {' and '.join(self.show(si, c, r1) or col_name(c) for c in cols)}{', largest first' if down else ''}", rows)

    def do_dedupe(self, op):
        si, c1, r1, c2, r2 = area(op.get("at") or op.get("sheet"), self)
        r2 = min(r2, self.size(si)[1] - 1)
        by = op.get("by") or []
        cols = [self._col(b, si, c1, r1, c2) for b in (by if isinstance(by, list) else [by])] or list(range(c1, c2 + 1))
        self._own_row(si, c1, r1 + 1, c2, r2, "remove rows")
        seen, keep, gone = set(), [], []
        for r in range(r1 + 1, r2 + 1):
            k = tuple(re.sub(r"\s+", " ", self.show(si, c, r)).strip().lower() for c in cols)
            if any(k) and k in seen:
                gone.append(r)
            else:
                seen.add(k)
                keep.append(r)
        if not gone:
            raise Cant("There are no doubles.")
        rows, lost = [], [f"{r + 1}: " + " | ".join(self.show(si, c, r) for c in range(c1, c2 + 1)) for r in gone[:12]]
        self._rewrite(si, c1, c2, r1 + 1, gone, keep + [None] * len(gone), [])
        for line in lost:
            rows.append(row("row " + line.split(":")[0], line.split(": ", 1)[1], "(taken out)"))
        return {"say": f"Take out {len(gone)} double row{'s' * (len(gone) != 1)} from {self.ref(si, c1, r1, c2, r2)}", "rows": rows, "more": max(0, len(gone) - 12)}

    def last(self, si):
        w, h = self.size(si)
        r = h - 1
        while r >= 0 and all(self.raw(si, c, r) is None and self.formula(si, c, r) is None for c in range(w)):
            r -= 1
        return r

    def do_append(self, op):
        si = area(op.get("sheet") or op.get("at") or self.names[0], self)[0]
        block = op.get("rows")
        if not isinstance(block, list) or not block:
            raise Cant("The new rows are missing.")
        block = [b if isinstance(b, list) else [b] for b in block]
        self._many(sum(map(len, block)))
        end = self.last(si)
        start = next((c for c in range(self.size(si)[0]) if end >= 0 and (self.raw(si, c, end) is not None or self.formula(si, c, end))), 0)
        rows = []
        for i, line in enumerate(block):
            for j, v in enumerate(line):
                if end > 0:
                    self.same_look(si, start + j, end + 1 + i, start + j, end)
                self._put(si, start + j, end + 1 + i, v, rows)
        self.grown(si, end, end + len(block))
        return self._out(f"Add {len(block)} row{'s' * (len(block) != 1)} to “{self.names[si]}”", rows)

    def do_insert_rows(self, op):
        si = area(op.get("sheet") or self.names[0], self)[0]
        at, n = int(op.get("at") or 0), int(op.get("count") or 1)
        if not 1 <= at <= 1000000 or not 1 <= n <= 5000:
            raise Cant("Where the rows go in is not clear.")
        self.shift(si, at, n)
        self.answers = {}
        return {"say": f"Put {n} empty row{'s' * (n != 1)} in above row {at} of “{self.names[si]}”", "rows": [row(f"row {at}", "", f"{n} new")], "more": 0}

    @staticmethod
    def _near(f, gone):
        """Those of the rows whose number stands in the formula (0: none of them)."""
        n = {int(x) for x in re.findall(r"\d{1,7}", f)}
        return n & set(gone) or {1 << 21}

    def do_delete_rows(self, op):
        si = area(op.get("sheet") or self.names[0], self)[0]
        want = op.get("rows") if isinstance(op.get("rows"), list) else [op.get("rows")]
        gone = set()
        for x in want:
            m = re.fullmatch(r"\s*(\d+)(?:\s*[-:]\s*(\d+))?\s*", str(x))
            if not m:
                raise Cant("Which rows should go is not clear.")
            gone |= set(range(int(m.group(1)), min(int(m.group(2) or m.group(1)), int(m.group(1)) + 100000) + 1))
        w, h = self.size(si)
        gone = sorted(r for r in gone if 1 <= r <= h)
        if not gone:
            raise Cant("Those rows are empty.")
        from .formula import shift_rows
        name = self.names[si]
        for i, here in enumerate(self.names):                    # a formula elsewhere that needs one of these rows would break
            for c, r in self.cells(i):
                f = self.formula(i, c, r) if i != si or r + 1 not in gone else None
                if f and f.count("#REF!") < max(shift_rows(f, here, name, x, -1).count("#REF!") for x in self._near(f, gone)):
                    raise Cant(f"The formula in {self.at(i, c, r)} ({clip(f, 60)}) needs one of these rows. It would show an error.")
        rows = [row(f"row {r}", " | ".join(self.show(si, c, r - 1) for c in range(min(w, 30))).rstrip(" |"), "(taken out)") for r in gone[:SHOW]]
        while gone:                                              # from below, in one go for rows that stand together
            b = gone.pop()
            a = b
            while gone and gone[-1] == a - 1:
                a = gone.pop()
            self.shift(si, a, a - b - 1)
        self.answers = {}
        return {"say": f"Take out {len(rows)} row{'s' * (len(rows) != 1)} of “{self.names[si]}”", "rows": rows, "more": 0}

    def do_format(self, op):
        si, c1, r1, c2, r2 = area(op.get("at"), self)
        s = {}
        for k in ("bold", "italic", "wrap"):
            if k in op:
                s[k] = bool(op[k])
        for k in ("fill", "color"):
            if op.get(k):
                s[k] = colour(op[k])
        if op.get("align") in ("left", "center", "right"):
            s["align"] = op["align"]
        if op.get("number"):
            nf = str(op["number"])[:60]
            if not re.fullmatch(r"""[-#0,.%?\sA-Za-z$€£"/:;()\[\]_*@\\]+""", nf):
                raise Cant("I do not know that number format.")
            s["number"] = nf
        if not s:
            raise Cant("How it should look is missing.")
        r2 = min(r2, max(r1, self.size(si)[1] - 1)) if r2 > 200000 else r2
        self._many((c2 - c1 + 1) * (r2 - r1 + 1))
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                self.look(si, c, r, s)
        said = [w for w, on in (("bold", s.get("bold")), ("not bold", s.get("bold") is False), ("italic", s.get("italic")), ("wrapped", s.get("wrap")), (f"fill #{s.get('fill')}", "fill" in s), (f"colour #{s.get('color')}", "color" in s),
                                (s.get("align"), "align" in s), (f"shown as {s.get('number')}", "number" in s)) if on]
        return {"say": f"Format {self.ref(si, c1, r1, c2, r2)}", "rows": [row(self.ref(si, c1, r1, c2, r2), "", ", ".join(said))], "more": 0}

    def _closed(self, si, at):
        """Rows were taken out: what adds up over that place has a new result."""
        for c in range(self.size(si)[0] + 1):
            self.touched.setdefault(si, {}).setdefault(c, set()).update({at - 1, max(0, at - 2)})

    def _name(self, name):
        name = re.sub(r"[\[\]:*?/\\]", " ", words(name, 60)).strip(" '")[:31] or "Sheet"
        base, n = name, 2
        while name.lower() in self.index:
            name = f"{base[:27]} {n}"
            n += 1
        return name

    def do_sheet(self, op):
        block = op.get("rows") or []
        if not isinstance(block, list):
            raise Cant("“rows” has to be a list of rows.")
        name = self._name(op.get("name") or "New")
        si = self.new_sheet(name)
        self.answers, rows = {}, []
        for i, line in enumerate(block):
            for j, v in enumerate(line if isinstance(line, list) else [line]):
                if v is not None:
                    self._put(si, j, i, v, rows)
        if len(block) > 1 and isinstance(block[0], list) and op.get("heading") is not False:
            for j in range(len(block[0])):
                self.look(si, j, 0, {"bold": True, "fill": "E7F5EE"})
            self.widths(si, [max((len(str(b[j])) for b in block[:200] if isinstance(b, list) and j < len(b) and not str(b[j]).startswith("=")), default=8) for j in range(len(block[0]))])
        return self._out(f"Make a new sheet “{name}”", rows)

    def do_rename_sheet(self, op):
        si = area(op.get("sheet"), self)[0]
        old, new = self.names[si], self._name(op.get("to"))
        self.rename(si, new)
        self.answers = {}
        return {"say": f"Rename the sheet “{old}” to “{new}”", "rows": [row("sheet", old, new)], "more": 0}

    def do_chart(self, op):
        si = area(op.get("sheet") or op.get("range") or self.names[0], self)[0]
        rng = str(op.get("range") or "")
        _s, c1, r1, c2, r2 = area(rng if "!" in rng else quote_sheet(self.names[si]) + "!" + rng, self)
        if "!" in rng:
            src = _s
        else:
            src = si
        kind = str(op.get("type") or "bar").lower()
        kind = {"column": "bar", "columns": "bar", "bars": "bar", "lines": "line", "donut": "pie", "doughnut": "pie"}.get(kind, kind)
        if kind not in ("bar", "line", "pie"):
            raise Cant("I can draw bars, lines and pies.")
        if c2 == c1 or r2 == r1:
            raise Cant("A chart needs a column with names, a column with numbers, and a row with headings.")
        m = ONE.fullmatch(str(op.get("at") or "").split("!")[-1].strip())
        c, r = (col_index(m[2]), int(m[4]) - 1) if m else (self.size(si)[0] + 1, 1)
        title = words(op.get("title") or self.show(src, c1 + 1, r1), 120)
        self.chart(si, src, kind, c1, r1, c2, r2, title, c, r)
        return {"say": f"Draw a {kind} chart “{title}” on “{self.names[si]}”", "rows": [row(self.at(si, c, r), "", f"{kind} chart of {self.ref(src, c1, r1, c2, r2)}")], "more": 0}

    # -- results after the work
    def recount(self):
        """Work out again what hangs on changed cells. → {place: value or None (nobody here can say)}"""
        import bisect
        formulas = [(si, c, r) for si in range(len(self.names)) for c, r in sorted(self.cells(si), key=lambda x: (x[1], x[0])) if self.formula(si, c, r) is not None]
        hot = {(si, c): sorted(rs) for si, cols in self.touched.items() for c, rs in cols.items()}
        looks, dirty, order = {}, set(), []
        for k in formulas:
            try:
                looks[k] = uses(self.formula(*k), k[0], self.index, self.size)
            except Unknown:
                looks[k] = None
        again = True
        while again:
            again = False
            for k in formulas:
                if k in dirty:
                    continue
                si, c, r = k
                u = looks[k]
                hit = r in self.touched.get(si, {}).get(c, ()) or self.raw(si, c, r) is None or "#REF!" in self.formula(si, c, r)
                if not hit and u is None:
                    hit = bool(hot)
                for i, a, x, b, y in (() if hit else u or ()):
                    span = range(a, min(b, 16383) + 1) if b - a < 200 else [cc for (ii, cc) in hot if ii == i and a <= cc <= b]
                    for cc in span:
                        rs = hot.get((i, cc))
                        if rs:
                            j = bisect.bisect_left(rs, x)
                            if j < len(rs) and rs[j] <= y:
                                hit = True
                                break
                    if hit:
                        break
                if hit:
                    dirty.add(k)
                    order.append(k)
                    bisect.insort(hot.setdefault((si, c), []), r)
                    again = True
        calc, out = Calc(_Live(self, dirty)), {}
        for k in order:
            try:
                out[k] = calc.cell(*k)
            except Unknown:
                out[k] = None
        self.answers = {k: v for k, v in out.items()}
        return out

    # -- what the model reads
    def profile(self, si):
        """The columns of a sheet: heading, what is in them. → (row of the headings, [column])"""
        w, h = self.size(si)
        w = min(w, 60)
        head = 0
        for r in range(min(h, 12)):
            row_ = [self.value(si, c, r) for c in range(w)]
            full = [v for v in row_ if v not in (None, "")]
            if len(full) >= max(2, sum(1 for c in range(w) if any(self.raw(si, c, x) is not None for x in range(r, min(h, r + 8)))) * .6) and all(isinstance(v, str) for v in full):
                head = r
                break
        cols = []
        for c in range(w):
            vals = [(r, self.value(si, c, r)) for r in range(head + 1, min(h, 20000))]
            full = [(r, v) for r, v in vals if v not in (None, "")]
            nums = [v for _r, v in full if isinstance(v, (int, float)) and not isinstance(v, bool)]
            name = self.show(si, c, head).strip() or f"column {col_name(c)}"
            if not full and self.raw(si, c, head) is None:
                continue
            kind = "empty" if not full else "date" if nums and len(nums) > len(full) / 2 and self.is_day(si, c, full[0][0]) else "number" if len(nums) > len(full) / 2 else "text"
            cols.append({"c": c, "name": name, "kind": kind, "full": len(full), "empty": len(vals) - len(full), "nums": nums, "different": len({str(v).strip().lower() for _r, v in full}),
                         "sample": list(dict.fromkeys(self.show(si, c, r).strip() for r, _v in full[:40]))[:3], "formula": next((self.formula(si, c, r) for r, _v in full[:3] if self.formula(si, c, r)), None)})
        return head, cols

    def outline(self):
        out = []
        for si, name in enumerate(self.names[:30]):
            w, h = self.size(si)
            if not h:
                out.append(f"Sheet “{name}”: empty")
                continue
            head, cols = self.profile(si)
            out.append(f"Sheet “{name}”: A1:{col_name(w - 1)}{h}, headings in row {head + 1}")
            for k in cols[:40]:
                x = f"  {col_name(k['c'])} “{clip(k['name'], 50)}” ({k['kind']}, {k['full']} filled{', ' + str(k['empty']) + ' empty' if k['empty'] else ''}"
                if k["kind"] == "number":
                    x += f", {min(k['nums']):g} to {max(k['nums']):g}"
                elif k["kind"] == "text":
                    x += f", {k['different']} different, like {clip('; '.join(k['sample']), 90)}"
                elif k["kind"] == "date":
                    x += f", {self._day(min(k['nums']))} to {self._day(max(k['nums']))}"
                out.append(x + ")" + (f" formula {clip(k['formula'], 80)}" if k["formula"] else ""))
        return "\n".join(out)

    def _day(self, v):
        try:
            return as_text(v, "yyyy-mm-dd")
        except Exception:                                        # noqa: BLE001
            return str(v)

    def parts(self, step=20):
        """Rows in blocks: (Sheet!A2:F21, "2 | a | b")"""
        out = []
        for si in range(len(self.names)):
            w, h = self.size(si)
            w = min(w, 40)
            lines, start = [], None
            for r in range(min(h, 20000)):
                line = [self.show(si, c, r).replace("\n", " ") for c in range(w)]
                if any(line):
                    start = r if start is None else start
                    lines.append(f"{r + 1} | " + " | ".join(clip(x, 160) for x in line).rstrip(" |"))
                if lines and (len(lines) == step or r == min(h, 20000) - 1):
                    out.append((self.ref(si, 0, start, w - 1, r), "\n".join(lines)))
                    lines, start = [], None
            if lines:
                out.append((self.ref(si, 0, start, w - 1, h - 1), "\n".join(lines)))
        return out

    def pieces(self):
        """For “do this with every text”: (cell, its text)"""
        return [(self.at(si, c, r), v) for si in range(len(self.names)) for c, r in sorted(self.cells(si), key=lambda x: (x[1], x[0]))
                if self.formula(si, c, r) is None and isinstance(v := self.raw(si, c, r), str) and re.search(r"[^\W\d_]{2}", v)]

    def rewrite(self, ref, new):
        return {"op": "set", "at": ref, "to": new}

    def look_at(self, ref):
        si, c1, r1, c2, r2 = area(ref, self)
        c2, r2 = min(c2, c1 + 39), min(r2, r1 + 119)
        out = []
        for r in range(r1, r2 + 1):
            out.append(f"{r + 1} | " + " | ".join(clip(self.said(si, c, r), 120) for c in range(c1, c2 + 1)))
        return f"{self.ref(si, c1, r1, c2, r2)}\n" + "\n".join(out)

    # -- counting, so that no number is guessed
    def count(self, q):
        """{"formula": "=SUM(B2:B9)"} or {"sum": "Amount", "where": [["Town","=","Banjul"]], "by": "Customer", "top": 5, "sheet": "Sales"}"""
        if q.get("formula"):
            si = area(q.get("sheet") or self.names[0], self)[0]
            f = str(q["formula"])
            try:
                v = Calc(_Live(self)).run(f if f.startswith("=") else "=" + f, si)
            except Unknown as e:
                raise Cant(f"I cannot work that formula out ({e}).") from None
            return f"{f} = {v}"
        how = next((k for k in ("sum", "average", "avg", "min", "max", "count", "list", "median") if k in q), None)
        if not how:
            raise Cant("Say what to count: sum, average, min, max, median, count or list.")
        si = area(q.get("sheet") or self.names[0], self)[0]
        head, cols = self.profile(si)
        _w, h = self.size(si)
        find = lambda n: self._col(n, si, 0, head, max(self.size(si)[0] - 1, 0))      # noqa: E731
        keep = range(head + 1, h)
        tests = q.get("where") or []
        if tests and not isinstance(tests[0], list):
            tests = [tests]
        for t in tests:
            if len(t) != 3:
                raise Cant("A condition is [column, sign, value].")
            c, sign, want = find(t[0]), str(t[1]).lower(), t[2]
            keep = [r for r in keep if self._fits(self.value(si, c, r), sign, want, self.is_day(si, c, r))]
        target = q[how]
        whole = target in (None, "", "*", "rows", True)
        c = None if whole or how == "list" else find(target)
        name = "rows" if c is None else self.show(si, c, head) or col_name(c)

        def work(rs):
            if how == "count":
                return len(rs) if c is None else sum(1 for r in rs if self.value(si, c, r) not in (None, ""))
            n = [v for r in rs if isinstance(v := self.value(si, c, r), (int, float)) and not isinstance(v, bool)]
            if not n:
                return None
            n.sort()
            v = {"sum": sum(n), "average": sum(n) / len(n), "avg": sum(n) / len(n), "min": n[0], "max": n[-1], "median": (n[(len(n) - 1) // 2] + n[len(n) // 2]) / 2}[how]
            v = round(v, 6)
            return self._day(v) if how in ("min", "max", "median") and self.is_day(si, c, next(iter(rs))) else int(v) if v == int(v) else v
        top = max(1, min(int(q.get("top") or 40), 200))
        words_ = f" where {'; '.join(' '.join(map(str, t)) for t in tests)}" if tests else ""
        if how == "list":
            order = q.get("by")
            rs = list(keep)
            if order:
                oc = find(order)
                rs.sort(key=lambda r: (isinstance(self.value(si, oc, r), str), self.value(si, oc, r) or 0) if not isinstance(self.value(si, oc, r), str) else (True, 0), reverse=q.get("desc", True) is not False)
            pick = [find(x) for x in target] if isinstance(target, list) else [k["c"] for k in cols]
            body = "\n".join(f"{r + 1} | " + " | ".join(clip(self.show(si, x, r), 100) for x in pick) for r in rs[:top])
            return f"“{self.names[si]}”{words_}: {len(rs)} rows. Row | {' | '.join(self.show(si, x, head) for x in pick)}\n{body}"
        if q.get("by"):
            b, groups = find(q["by"]), {}
            for r in keep:
                groups.setdefault(self.show(si, b, r).strip() or "(empty)", []).append(r)
            res = [(g, work(rs), len(rs)) for g, rs in groups.items()]
            res.sort(key=lambda x: (x[1] is not None and not isinstance(x[1], str), x[1] if isinstance(x[1], (int, float)) else 0), reverse=q.get("desc", True) is not False)
            return f"{how} of {name} by {self.show(si, b, head)}{words_} in “{self.names[si]}” ({len(groups)} groups):\n" + "\n".join(f"{g}: {v} ({n} rows)" for g, v, n in res[:top])
        rs = list(keep)
        return f"{how} of {name}{words_} in “{self.names[si]}” = {work(rs) if rs else 0 if how in ('sum', 'count') else None} ({len(rs)} rows)"

    def _fits(self, v, sign, want, is_day):
        if is_day and isinstance(want, str) and iso_day(want) is not None:
            want = iso_day(want)
        if sign in ("contains", "has", "like"):
            return str(want).lower() in text(v).lower() if not isinstance(v, Err) else False
        if sign in ("empty", "is empty"):
            return v in (None, "")
        if isinstance(want, str) and isinstance(v, (int, float)):
            try:
                want = float(want.replace(",", ""))
            except ValueError:
                return sign in ("!=", "<>")
        if isinstance(v, str) or isinstance(want, str):
            v, want = re.sub(r"\s+", " ", text(v) if not isinstance(v, Err) else str(v)).strip().lower(), str(want).strip().lower()
        elif v is None:
            return sign in ("!=", "<>")
        try:
            return {"=": v == want, "==": v == want, "!=": v != want, "<>": v != want, ">": v > want, "<": v < want, ">=": v >= want, "<=": v <= want}[sign]
        except KeyError:
            raise Cant(f"I do not know the sign “{clip(sign, 10)}”.") from None
        except TypeError:
            return False


class _Live:
    """The book as the formula engine sees it. With ``dirty``: every other formula keeps the result it has."""

    def __init__(self, book, dirty=None):
        self.b, self.names, self.dirty, self.fns = book, book.names, dirty, getattr(book, "fns", None)

    def size(self, si):
        return self.b.size(si)

    def raw(self, si, c, r):
        return self.b.raw(si, c, r)

    def formula(self, si, c, r):
        f = self.b.formula(si, c, r)
        if f is None:
            return None
        if self.dirty is None:
            return None if self.b.raw(si, c, r) is not None else f
        return f if (si, c, r) in self.dirty else None

    def defined(self, name):
        return self.b.defined(name)
