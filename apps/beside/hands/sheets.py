"""EasyOffice Sheets (.ehsheet) and CSV: the same work as in Excel, on their own simple formats."""
import copy
import csv
import io
import json

from . import Cant
from .formula import Err, col_name, moved, rename_sheet, shift_rows
from .more import HOW as MORE
from .more import More
from .table import HOW, Table


class EhSheet(More, Table):
    HOW = HOW.replace("\nPrefer formulas", MORE + "\nPrefer formulas")

    def __init__(self, data):
        try:
            self.book = json.loads(data or b"{}")
        except ValueError:
            raise Cant("This file is damaged.") from None
        if not isinstance(self.book.get("sheets"), list) or not self.book["sheets"]:
            from apps.office.xl import blank_book
            self.book = blank_book()
        self.ready()
        self._size = {}

    @property
    def names(self):
        return [s.get("name") or f"Sheet{i + 1}" for i, s in enumerate(self.book["sheets"])]

    def _c(self, si):
        return self.book["sheets"][si].setdefault("cells", {})

    def cells(self, si):
        from apps.office.xl import split_ref
        return [k for ref, x in self._c(si).items() if x.get("f") or x.get("v") not in (None, "") for k in [split_ref(ref)] if k[0] is not None]

    def size(self, si):
        if si not in self._size:
            k = self.cells(si)
            self._size[si] = (max((c for c, _r in k), default=-1) + 1, max((r for _c, r in k), default=-1) + 1)
        return self._size[si]

    def merges(self, si):
        from apps.office.xl import split_ref
        out = []
        for m in self.book["sheets"][si].get("merges") or []:
            try:
                a, b = str(m).split(":")
                out.append((*split_ref(a), *split_ref(b)))
            except (ValueError, TypeError):
                continue
        return out

    def raw(self, si, c, r):
        x = self._c(si).get(f"{col_name(c)}{r + 1}")
        if not x:
            return None
        v = x.get("r") if x.get("f") else x.get("v")
        return Err(v) if x.get("f") and isinstance(v, str) and v.startswith("#") else None if v == "" else v

    def formula(self, si, c, r):
        x = self._c(si).get(f"{col_name(c)}{r + 1}")
        f = x.get("f") if x else None
        return (f if f.startswith("=") else "=" + f) if f else None

    def defined(self, name):
        return None

    def _cell(self, si, c, r):
        return self._c(si).setdefault(f"{col_name(c)}{r + 1}", {})

    def put(self, si, c, r, v):
        x = self._cell(si, c, r)
        for k in ("v", "f", "r"):
            x.pop(k, None)
        if isinstance(v, str) and v.startswith("=") and len(v) > 1:
            x["f"] = v
        elif v is not None:
            x["v"] = v
        elif not x:
            self._c(si).pop(f"{col_name(c)}{r + 1}")
        self._size.pop(si, None)

    def take(self, si, c, r):
        return copy.deepcopy(self._c(si).get(f"{col_name(c)}{r + 1}") or {})

    def give(self, si, c, r, rec, dr):
        k = f"{col_name(c)}{r + 1}"
        if not rec:
            self._c(si).pop(k, None)
        else:
            x = copy.deepcopy(rec)
            if x.get("f"):
                x["f"] = moved(x["f"], 0, dr)
            self._c(si)[k] = x
        self._size.pop(si, None)

    def is_day(self, si, c, r):
        return ((self._c(si).get(f"{col_name(c)}{r + 1}") or {}).get("s") or {}).get("fmt") in ("date", "datetime")

    def make_day(self, si, c, r, clock=False):
        if not self.is_day(si, c, r):
            self._cell(si, c, r).setdefault("s", {})["fmt"] = "datetime" if clock else "date"

    def same_look(self, si, c, r, c0, r0):
        s = (self._c(si).get(f"{col_name(c0)}{r0 + 1}") or {}).get("s")
        if s:
            self._cell(si, c, r)["s"] = dict(s)

    def look(self, si, c, r, s):
        x = self._cell(si, c, r).setdefault("s", {})
        for a, b in (("bold", "b"), ("italic", "i"), ("wrap", "wrap")):
            if a in s:
                x[b] = 1 if s[a] else 0
        for a, b in (("fill", "bg"), ("color", "c")):
            if a in s:
                x[b] = "#" + s[a].lower()
        if "align" in s:
            x["al"] = s["align"]
        if "number" in s:
            n = s["number"]
            x["fmt"] = {"0%": "pct", "0.00%": "pct2", "@": "text"}.get(n) or (n if n in ("0", "0.00", "#,##0", "#,##0.00") else "date" if "y" in n.lower() else "cur:" + n.split("#")[0].strip(' "') if "#" in n and n[0] not in "#0" else "#,##0.00" if ".00" in n else "#,##0")

    def new_sheet(self, name):
        from apps.office.xl import blank_sheet
        s = blank_sheet(name)
        ids = {x.get("id") for x in self.book["sheets"]}
        i = len(ids) + 1
        while f"s{i}" in ids:
            i += 1
        s["id"] = f"s{i}"
        self.book["sheets"].append(s)
        return len(self.book["sheets"]) - 1

    def widths(self, si, chars):
        self.book["sheets"][si]["colw"] = {col_name(i): min(420, max(80, n * 8 + 24)) for i, n in enumerate(chars)}

    def _formulas(self, fn):
        for s, name in zip(self.book["sheets"], self.names):
            for x in s.get("cells", {}).values():
                if x.get("f"):
                    x["f"] = fn(x["f"], name)

    def rename(self, si, new):
        old = self.names[si]
        self._formulas(lambda f, here: rename_sheet(f, old, new))
        self.book["sheets"][si]["name"] = new

    def shift(self, si, at, n):
        from apps.office.xl import split_ref
        name, s = self.names[si], self.book["sheets"][si]
        self._formulas(lambda f, here: shift_rows(f, here, name, at, n))
        gone = lambda r: n < 0 and at <= r + 1 < at - n          # noqa: E731
        new = {}
        for ref, x in self._c(si).items():
            c, r = split_ref(ref)
            if c is not None and not gone(r):
                new[f"{col_name(c)}{(r + n if r + 1 >= at else r) + 1}"] = x
        s["cells"] = new
        mv = lambda ref: shift_rows(ref, name, name, at, n)      # noqa: E731
        s["merges"] = [m for m in (mv(str(m)) for m in s.get("merges") or []) if "#REF!" not in m and len(set(m.split(":"))) == 2]
        for ch in s.get("charts") or []:
            v = mv(str(ch.get("range") or ""))
            if "#REF!" not in v:
                ch["range"] = v
        s["rowh"] = {str(int(k) + n if int(k) >= at else int(k)): v for k, v in (s.get("rowh") or {}).items() if str(k).isdigit() and not gone(int(k) - 1)}
        s["cf"] = [{**x, "range": mv(str(x["range"]))} if x.get("range") else x for x in s.get("cf") or [] if "#REF!" not in mv(str(x.get("range") or ""))]
        val = s.get("validation")
        if isinstance(val, dict):
            s["validation"] = {k: v for k, v in ((mv(k), v) for k, v in val.items()) if "#REF!" not in k}
        self._size.pop(si, None)
        self.touched[si] = {c: {(r + n if r + 1 >= at else r) for r in rs if not gone(r)} for c, rs in self.touched.get(si, {}).items()}
        if n < 0:
            self._closed(si, at)

    def grown(self, si, end, new_end):
        pass

    def chart(self, si, src, kind, c1, r1, c2, r2, title, c, r):
        if src != si:
            raise Cant("In Sheets a chart stands on the sheet with its numbers.")
        s = self.book["sheets"][si]
        w = s.get("colw") or {}
        x = sum(int(w.get(col_name(i)) or 100) for i in range(c)) + 50
        import uuid
        s.setdefault("charts", []).append({"id": "c" + uuid.uuid4().hex[:8], "type": "column" if kind == "bar" else kind, "anchor": f"{col_name(c)}{r + 1}", "range": f"{col_name(c1)}{r1 + 1}:{col_name(c2)}{r2 + 1}", "title": title, "x": x, "y": r * 24, "w": 480, "h": 300})

    def settle(self):
        if self.touched:
            for (si, c, r), v in self.recount().items():
                x = self._c(si)[f"{col_name(c)}{r + 1}"]
                if v is None:
                    x.pop("r", None)
                else:
                    x["r"] = str(v) if isinstance(v, Err) else v

    def save(self):
        self.settle()
        return json.dumps(self.book, ensure_ascii=False, separators=(",", ":")).encode()


class Csv(Table):
    """One table without looks and formulas; the sign between the columns and the letters stay as they were."""
    HOW = "\n".join(x for x in HOW.splitlines() if not any(f'"op":"{o}"' in x for o in ("fill", "format", "sheet", "rename_sheet", "chart"))).replace("Prefer formulas to fixed results, so the sheet keeps working when the numbers change.",
                    "This is a CSV file: it holds values only, no formulas, colours or charts. Its one sheet is called Table.").replace(', or a formula "=SUM(B2:B9)"', "").replace("Sales!", "Table!").replace('"Sales"', '"Table"')

    def __init__(self, data, ext="csv"):
        self.bom = data.startswith(b"\xef\xbb\xbf")
        self.enc = "utf-8"
        try:
            t = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            self.enc = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252"
            t = data.decode(self.enc, "replace")
        self.nl = "\r\n" if "\r\n" in t else "\n"
        self.sep = "\t" if ext == "tsv" else max(",;\t|", key=lambda s: t[:5000].split("\n", 1)[0].count(s)) if t else ","
        csv.field_size_limit(10_000_000)
        try:
            self.lines = [list(x) for x in csv.reader(io.StringIO(t, newline=""), delimiter=self.sep)]
        except csv.Error:
            raise Cant("This table cannot be read.") from None
        self.names = ["Table"]
        self.typed = {}
        self.ready()

    def size(self, si):
        return max(map(len, self.lines), default=0), len(self.lines)

    def cells(self, si):
        return [(c, r) for r, x in enumerate(self.lines) for c, v in enumerate(x) if v != ""]

    def merges(self, si):
        return []

    def raw(self, si, c, r):
        import re
        if not (0 <= r < len(self.lines) and 0 <= c < len(self.lines[r])):
            return None
        v = self.lines[r][c]
        if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", v.strip()):            # 0077… stays what it is
            x = float(v)
            return int(x) if x == int(x) and "." not in v else x
        return v if v != "" else None

    def show(self, si, c, r):
        v = self.raw(si, c, r)
        return "" if v is None else self.lines[r][c]

    def formula(self, si, c, r):
        return None

    def defined(self, name):
        return None

    def put(self, si, c, r, v):
        if isinstance(v, str) and v.startswith("="):
            from .formula import Calc, Unknown
            from .table import _Live
            try:
                v = Calc(_Live(self)).run(v, si, c, r)               # a CSV keeps no formulas: the result goes in
            except Unknown:
                raise Cant("A CSV file cannot hold formulas, and I could not work this one out.") from None
        while len(self.lines) <= r:
            self.lines.append([])
        while len(self.lines[r]) <= c:
            self.lines[r].append("")
        self.lines[r][c] = "" if v is None else f"{v:.15g}" if isinstance(v, float) else str(v)

    def _put(self, si, c, r, v, rows, like=None):
        from . import iso_day
        if isinstance(v, str) and iso_day(v) is not None:                  # a day stays the text it is
            before = self.show(si, c, r)
            self.put(si, c, r, v)
            rows.append([si, c, r, before])
            return
        super()._put(si, c, r, v, rows)

    def take(self, si, c, r):
        return self.show(si, c, r)

    def give(self, si, c, r, rec, dr):
        self.put(si, c, r, rec or None)

    def is_day(self, si, c, r):
        return False

    def make_day(self, *a):
        pass

    def same_look(self, *a):
        pass

    def grown(self, *a):
        pass

    def shift(self, si, at, n):
        if n > 0:
            self.lines[at - 1:at - 1] = [[] for _ in range(n)]
        else:
            del self.lines[at - 1:at - 1 - n]

    def _no(self, op):
        raise Cant("A CSV file holds values only. Save it as Excel for this.")

    do_format = do_sheet = do_chart = do_rename_sheet = _no

    def settle(self):
        pass

    def save(self):
        while self.lines and not any(self.lines[-1]):
            self.lines.pop()
        out = io.StringIO()
        csv.writer(out, delimiter=self.sep, lineterminator=self.nl).writerows(self.lines)
        return out.getvalue().encode("utf-8-sig" if self.bom else self.enc, "replace")
