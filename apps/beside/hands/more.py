"""What Easy can do in EasyOffice Sheets beyond any table: looks (borders, sizes, underline), columns, merging, colour
rules, drop-down lists, notes, freezing, widths — and functions of one's own."""
import re

from . import Cant, clip, colour, row, words
from .formula import ONE, REFS, col_index, col_name, cut_sheet

HOW = """
"format" also takes "underline", "strike", "size" (8–40), "border" (true or false), and "clear": true takes every look away. "number" may be "GMD #,##0.00", "0%", "yyyy-mm-dd".
{"op":"highlight","at":"Sales!C2:C90","rule":"gt","value":500,"fill":"#dcfce7","color":"#166534"}  colours that follow the numbers. rule: gt, lt, eq, between (with "value2"), text, dup, top, bottom, above, below, blank, scale, bar; "rule":"none" takes them away
{"op":"insert_cols","sheet":"Sales","at":"C","count":1}   {"op":"delete_cols","sheet":"Sales","cols":["C"]}
{"op":"merge","at":"Sales!A1:D1"}   {"op":"unmerge","at":"Sales!A1:D1"}
{"op":"width","at":"Sales!A:C","to":"fit"}  or a number of pixels
{"op":"freeze","sheet":"Sales","rows":1,"cols":0}
{"op":"filter","at":"Sales!A1:F90"}  buttons to filter in the first row; "off": true takes them away
{"op":"list","at":"Sales!E2:E90","items":["Paid","Open"]}  a drop-down list
{"op":"note","at":"Sales!B2","text":"Checked with the bank"}
{"op":"function","name":"PROFIT","args":["price","cost"],"formula":"=price-cost","help":"What is left"}  a function of its own for this file; then use =PROFIT(B2,C2). In the formula only the names of the inputs, never cells"""

RULES = ("gt", "lt", "eq", "between", "text", "dup", "top", "bottom", "above", "below", "blank", "scale", "bar")


def shift_cols(f, here, sheet, at, n):
    """Columns were put in (n > 0) or taken out (n < 0) at column ``at`` (0-based) of ``sheet``."""
    def col(c, end):
        if c < at:
            return c
        if n > 0 or c >= at - n:
            return c + n
        return None if end is None else (at - 1 if end else at)

    def sub(m):
        if m.group(0).startswith('"') or m.group("ra") or (m.start() and re.match(r"[\w.$]", m.string[m.start() - 1])):
            return m.group(0)
        s = m.group("s") or m.group("sc") or ""
        if (cut_sheet(s + "A1")[0] or here) != sheet:
            return m.group(0)
        if m.group("ca"):
            a, b = m.group("ca"), m.group("cb")
            x, y = col(col_index(a.strip("$")), False), col(col_index(b.strip("$")), True)
            return f"{s}#REF!" if y < x else f"{s}{'$' * (a[0] == '$')}{col_name(x)}:{'$' * (b[0] == '$')}{col_name(y)}"
        d1, c1, e1, r1 = ONE.fullmatch(m.group("a")).groups()
        if not m.group("b"):
            x = col(col_index(c1), None)
            return f"{s}#REF!" if x is None else f"{s}{d1}{col_name(x)}{e1}{r1}"
        d2, c2, e2, r2 = ONE.fullmatch(m.group("b")).groups()
        x, y = col(col_index(c1), False), col(col_index(c2), True)
        return f"{s}#REF!" if y < x else f"{s}{d1}{col_name(x)}{e1}{r1}:{d2}{col_name(y)}{e2}{r2}"
    return REFS.sub(sub, f)


def _area(op, h):
    from .table import area
    return area(op.get("at") or op.get("sheet") or h.names[0], h)


class More:
    """Mixed into EhSheet."""

    @property
    def fns(self):
        return self.book.get("fns") or {}

    def _flat(self, si, c1, r1, c2, r2):
        return f"{col_name(c1)}{r1 + 1}:{col_name(c2)}{r2 + 1}"

    def _said(self, say, at, before, after):
        return {"say": say, "rows": [row(at, before, after, not before)], "more": 0}

    def do_format(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        extra, said = {}, []
        for k, b in (("underline", "u"), ("strike", "st"), ("border", "bd")):
            if k in op:
                extra[b] = 1 if op[k] else None
                said.append(k if op[k] else f"no {k}")
        if op.get("size"):
            try:
                extra["fs"] = max(8, min(40, round(float(op["size"]))))
            except (TypeError, ValueError):
                raise Cant("The size has to be a number.") from None
            said.append(f"size {extra['fs']}")
        if op.get("clear"):
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    x = self._c(si).get(f"{col_name(c)}{r + 1}")
                    if x:
                        x.pop("s", None)
            said.append("plain")
        plain = any(op.get(k) for k in ("fill", "color", "align", "number")) or any(k in op for k in ("bold", "italic", "wrap"))
        res = super().do_format(op) if plain or not (extra or op.get("clear")) else None
        if extra:
            self._many((c2 - c1 + 1) * (r2 - r1 + 1))
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    s = self._cell(si, c, r).setdefault("s", {})
                    for k, v in extra.items():
                        s[k] = v
                        if v is None:
                            s.pop(k)
        if res is None:
            at = self.ref(si, c1, r1, c2, r2)
            return self._said(f"Format {at}", at, "", ", ".join(said))
        res["rows"][0]["after"] = ", ".join([res["rows"][0]["after"], *said])
        return res

    def do_highlight(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        at, s = self.ref(si, c1, r1, c2, r2), self.book["sheets"][si]
        rule = str(op.get("rule") or "").lower()
        if rule in ("none", "off", "clear"):
            from .table import area
            old = s.get("cf") or []

            def meets(x):
                try:
                    _s, a, b, c, d = area(str(x.get("range")), self, si)
                except Cant:
                    return False
                return not (a > c2 or c < c1 or b > r2 or d < r1)
            s["cf"] = [x for x in old if not meets(x)]
            if len(s["cf"]) == len(old):
                raise Cant("There are no colour rules there.")
            return self._said(f"Take the colour rules away from {at}", at, "", "no colour rules")
        if rule not in RULES:
            raise Cant(f"I do not know the colour rule “{clip(op.get('rule'), 30)}”.")
        if rule in ("gt", "lt", "eq", "between", "text") and op.get("value") in (None, "") or rule == "between" and op.get("value2") in (None, ""):
            raise Cant("The value to compare with is missing.")
        look = {"bg": "#257de0"} if rule == "bar" else {} if rule == "scale" else {"bg": "#dcfce7", "c": "#166534"}
        if op.get("fill"):
            look["bg"] = "#" + colour(op["fill"]).lower()
        if op.get("color"):
            look["c"] = "#" + colour(op["color"]).lower()
        if op.get("bold"):
            look["b"] = 1
        if rule == "scale" and op.get("reverse"):
            look["reverse"] = 1
        s.setdefault("cf", []).append({"range": self._flat(si, c1, r1, c2, r2), "type": rule, "value": op.get("value", ""), "value2": op.get("value2", ""), "style": look})
        name = {"gt": "above", "lt": "below", "eq": "equal to", "between": "between", "text": "with the words", "dup": "twice in there", "top": "the largest", "bottom": "the smallest", "above": "above the average", "below": "below the average", "blank": "empty", "scale": "a colour scale", "bar": "bars in the cells"}[rule]
        return self._said(f"Colour {at} by itself", at, "", " ".join(str(x) for x in (name, op.get("value"), "and" if rule == "between" else "", op.get("value2")) if x not in (None, "")))

    def _shift_cols(self, si, at, n):
        name, s = self.names[si], self.book["sheets"][si]
        mv = lambda ref: shift_cols(ref, name, name, at, n)      # noqa: E731
        from apps.office.xl import split_ref
        self._formulas(lambda f, here: shift_cols(f, here, name, at, n))
        gone, new = (lambda c: n < 0 and at <= c < at - n), {}
        for ref, x in self._c(si).items():
            c, r = split_ref(ref)
            if c is not None and not gone(c):
                new[f"{col_name(c + n if c >= at else c)}{r + 1}"] = x
        s["cells"] = new
        s["merges"] = [m for m in (mv(str(m)) for m in s.get("merges") or []) if "#REF!" not in m and len(set(m.split(":"))) == 2]
        for ch in s.get("charts") or []:
            v = mv(str(ch.get("range") or ""))
            ch["range"] = v if "#REF!" not in v else ch["range"]
        s["colw"] = {col_name(c + n if c >= at else c): v for c, v in ((col_index(k), v) for k, v in (s.get("colw") or {}).items()) if not gone(c)}
        s["cf"] = [{**x, "range": mv(str(x.get("range") or ""))} for x in s.get("cf") or [] if "#REF!" not in mv(str(x.get("range") or ""))]
        s["validation"] = {k: v for k, v in ((mv(k), v) for k, v in (s.get("validation") or {}).items()) if "#REF!" not in k}
        if isinstance(s.get("filter"), dict):
            v = mv(str(s["filter"].get("range") or ""))
            s["filter"] = {"range": v, "cols": {}} if "#REF!" not in v else None
            if s["filter"] is None:
                s.pop("filter")
        self._size.pop(si, None)
        self.touched.pop(si, None)
        self.answers = {}
        for i in range(len(self.names)):                          # every result is worked out again
            for c, r in self.cells(i):
                if self.formula(i, c, r) is not None:
                    self.touched.setdefault(i, {}).setdefault(c, set()).add(r)

    def do_insert_cols(self, op):
        si = _area({"sheet": op.get("sheet")}, self)[0]
        m = re.fullmatch(r"\s*([A-Za-z]{1,3})\s*", str(op.get("at") or ""))
        try:
            n = int(op.get("count") or 1)
        except (TypeError, ValueError):
            n = 0
        if not m or not 1 <= n <= 100:
            raise Cant("Where the columns go in is not clear.")
        self._shift_cols(si, col_index(m[1]), n)
        return self._said(f"Put {n} empty column{'s' * (n != 1)} in before column {m[1].upper()} of “{self.names[si]}”", f"column {m[1].upper()}", "", f"{n} new")

    def do_delete_cols(self, op):
        si = _area({"sheet": op.get("sheet")}, self)[0]
        want = op.get("cols") if isinstance(op.get("cols"), list) else [op.get("cols") or op.get("at")]
        gone = set()
        for x in want:
            m = re.fullmatch(r"\s*([A-Za-z]{1,3})(?:\s*[-:]\s*([A-Za-z]{1,3}))?\s*", str(x or ""))
            if not m:
                raise Cant("Which columns should go is not clear.")
            gone |= set(range(col_index(m[1]), col_index(m[2] or m[1]) + 1))
        w, h = self.size(si)
        gone = sorted(c for c in gone if c < w)
        if not gone:
            raise Cant("Those columns are empty.")
        name = self.names[si]
        for i, here in enumerate(self.names):
            for c, r in self.cells(i):
                f = self.formula(i, c, r) if i != si or c not in gone else None
                if f and any(shift_cols(f, here, name, x, -1).count("#REF!") > f.count("#REF!") for x in gone):
                    raise Cant(f"The formula in {self.at(i, c, r)} ({clip(f, 60)}) needs one of these columns. It would show an error.")
        rows = [row(f"column {col_name(c)}", " | ".join(x for x in (self.show(si, c, r) for r in range(min(h, 12))) if x), "(taken out)") for c in gone[:60]]
        for c in reversed(gone):
            self._shift_cols(si, c, -1)
        return {"say": f"Take out {len(gone)} column{'s' * (len(gone) != 1)} of “{name}”", "rows": rows, "more": 0}

    def do_merge(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        if (c1, r1) == (c2, r2):
            raise Cant("One cell cannot be merged.")
        full = [(c, r) for r in range(r1, min(r2, r1 + 2000) + 1) for c in range(c1, c2 + 1) if self.show(si, c, r)]
        if [x for x in full if x != (c1, r1)]:
            raise Cant(f"There is something in {self.at(si, *next(x for x in full if x != (c1, r1)))}. Merging would hide it.")
        s = self.book["sheets"][si]
        for a, b, c, d in self.merges(si):
            if not (a > c2 or c < c1 or b > r2 or d < r1):
                raise Cant("Some of these cells are merged already.")
        s.setdefault("merges", []).append(self._flat(si, c1, r1, c2, r2))
        self._cell(si, c1, r1).setdefault("s", {}).setdefault("al", "center")
        return self._said(f"Merge {self.ref(si, c1, r1, c2, r2)}", self.ref(si, c1, r1, c2, r2), "", "one cell")

    def do_unmerge(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        s, old = self.book["sheets"][si], self.merges(si)
        keep = [f"{col_name(a)}{b + 1}:{col_name(c)}{d + 1}" for a, b, c, d in old if a > c2 or c < c1 or b > r2 or d < r1]
        if len(keep) == len(old):
            raise Cant("Nothing is merged there.")
        s["merges"] = keep
        return self._said(f"Take the merging away in {self.ref(si, c1, r1, c2, r2)}", self.ref(si, c1, r1, c2, r2), "", "single cells again")

    def do_width(self, op):
        si, c1, _r1, c2, _r2 = _area(op, self)
        s, to = self.book["sheets"][si], op.get("to")
        for c in range(c1, min(c2, c1 + 200) + 1):
            if str(to).lower() in ("fit", "auto", "none", ""):
                n = max((len(line) for r in range(min(self.size(si)[1], 2000)) for line in self.show(si, c, r).split("\n")), default=4)
                w = min(460, max(50, n * 8 + 22))
            else:
                try:
                    w = max(24, min(800, round(float(to))))
                except (TypeError, ValueError):
                    raise Cant("The width is a number or “fit”.") from None
            s.setdefault("colw", {})[col_name(c)] = w
        at = f"{col_name(c1)}:{col_name(c2)}"
        return self._said(f"Width of {at}", at, "", "as wide as the words" if not isinstance(to, (int, float)) else f"{to} pixels")

    def do_freeze(self, op):
        si = _area({"sheet": op.get("sheet")}, self)[0]
        try:
            f = {"r": max(0, min(50, int(op.get("rows") or 0))), "c": max(0, min(20, int(op.get("cols") or 0)))}
        except (TypeError, ValueError):
            raise Cant("How much stays in place is a number.") from None
        self.book["sheets"][si]["freeze"] = f
        return self._said(f"{'Freeze' if any(f.values()) else 'Unfreeze'} “{self.names[si]}”", self.names[si], "", f"{f['r']} rows and {f['c']} columns stay in view" if any(f.values()) else "everything moves")

    def do_filter(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        s = self.book["sheets"][si]
        if op.get("off"):
            if not s.pop("filter", None):
                raise Cant("There is no filter.")
            return self._said(f"Take the filter away from “{self.names[si]}”", self.names[si], "", "no filter")
        r2 = min(r2, self.size(si)[1] - 1)
        if r2 <= r1:
            raise Cant("A filter needs a table with a heading.")
        s["filter"] = {"range": self._flat(si, c1, r1, c2, r2), "cols": {}}
        return self._said(f"Filter buttons on {self.ref(si, c1, r1, c2, r1)}", self.ref(si, c1, r1, c2, r2), "", "filter buttons")

    def do_list(self, op):
        si, c1, r1, c2, r2 = _area(op, self)
        items = [words(x, 100).strip() for x in op.get("items") or [] if str(x).strip()][:200] if isinstance(op.get("items"), list) else []
        if not items:
            raise Cant("The choices of the list are missing.")
        self.book["sheets"][si].setdefault("validation", {})[self._flat(si, c1, r1, c2, r2) if (c1, r1) != (c2, r2) else f"{col_name(c1)}{r1 + 1}"] = {"list": items}
        return self._said(f"A drop-down list in {self.ref(si, c1, r1, c2, r2)}", self.ref(si, c1, r1, c2, r2), "", ", ".join(items))

    def do_note(self, op):
        si, c, r, _c, _r = _area(op, self)
        x, t = self._cell(si, c, r), words(op.get("text", op.get("to")), 1000).strip()
        old = str(x.get("n") or "")
        if t:
            x["n"] = t
        else:
            x.pop("n", None)
        return {"say": f"Note on {self.at(si, c, r)}", "rows": [row(self.at(si, c, r), old, t)], "more": 0}

    def do_function(self, op):
        from apps.office.functions import Bad, clean
        try:
            d = clean({"name": op.get("name"), "args": op.get("args"), "f": op.get("formula") or op.get("f"), "h": op.get("help")})
        except Bad as e:
            raise Cant(str(e)) from None
        self.book.setdefault("fns", {})[d["name"]] = d
        self.answers = {}
        return self._said(f"A new function {d['name']}({', '.join(a['n'] for a in d['args'])})", d["name"], "", d["f"] + (f"  ·  {d['h']}" if d["h"] else ""))
