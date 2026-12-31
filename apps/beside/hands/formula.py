"""A small formula engine for the server: what a changed Excel file shows before Excel has opened it again.

It knows the functions people really use. A formula with anything else raises ``Unknown``: the caller then leaves the
result out (Excel works it out when it opens the file) — a wrong number is never written.
"""
import datetime
import math
import re
import statistics

EPOCH = datetime.datetime(1899, 12, 30)


class Unknown(Exception):
    """Not something this engine can work out."""


class Err(str):
    """An Excel error value: #DIV/0!, #N/A …"""


DIV, NA, VALUE, REF, NAME, NUM = (Err(x) for x in ("#DIV/0!", "#N/A", "#VALUE!", "#REF!", "#NAME?", "#NUM!"))


class Stop(Exception):
    def __init__(self, err):
        self.err = err


class Rng:
    __slots__ = ("si", "c1", "r1", "c2", "r2")

    def __init__(self, si, c1, r1, c2, r2):
        self.si, self.c1, self.r1, self.c2, self.r2 = si, min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)


def col_index(s):
    n = 0
    for ch in s.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def col_name(i):
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ------------------------------------------------------------------ the words of a formula
SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_\u00c0-\uffff][\w.\u00c0-\uffff]*)!"
TOKEN = re.compile(rf"""\s*(?:
  (?P<str>"(?:[^"]|"")*")|
  (?P<err>\#(?:DIV/0!|N/A|VALUE!|REF!|NAME\?|NUM!|NULL!))|
  (?P<area>(?:{SHEET})?\$?[A-Za-z]{{1,3}}\$?\d+:\$?[A-Za-z]{{1,3}}\$?\d+(?![\w(]))|
  (?P<cols>(?:{SHEET})?\$?[A-Za-z]{{1,3}}:\$?[A-Za-z]{{1,3}}(?![\w(]))|
  (?P<rows>(?:{SHEET})?\$?\d+:\$?\d+(?![\w(.]))|
  (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)|
  (?P<cell>(?:{SHEET})?\$?[A-Za-z]{{1,3}}\$?\d+(?![\w(.!:]))|
  (?P<func>(?:_xlfn\.|_xlws\.)*[A-Za-z][\w.]*)\(|
  (?P<name>[A-Za-z_\\][\w.]*)|
  (?P<op><>|<=|>=|[-+*/^&=<>%(),;{{}}])
)""", re.X)


def tokens(f):
    out, i = [], 0
    f = f.lstrip("=").rstrip()
    while i < len(f):
        m = TOKEN.match(f, i)
        if not m or m.end() == i:
            raise Unknown(f"cannot read “{f[i:i + 12]}”")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        i = m.end()
    return out


def cut_sheet(ref):
    """'My sheet'!A1 → ("My sheet", "A1")"""
    if "!" not in ref:
        return None, ref
    s, r = ref.rsplit("!", 1)
    return (s[1:-1].replace("''", "'") if s.startswith("'") else s), r


def quote_sheet(name):
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]*", name) and not re.fullmatch(r"[A-Za-z]{1,3}\d+", name) else "'" + name.replace("'", "''") + "'"


def parse(f):
    """→ a tree of tuples"""
    ts, pos = tokens(f), 0
    LEVEL = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 6}

    def peek():
        return ts[pos] if pos < len(ts) else (None, None)

    def take(want=None):
        nonlocal pos
        t = peek()
        if want and t[1] != want:
            raise Unknown(f"“{want}” is missing")
        pos += 1
        return t

    def atom():
        kind, v = take()
        if kind == "num":
            x = float(v)
            return ("v", int(x) if x == int(x) and abs(x) < 1e15 else x)
        if kind == "str":
            return ("v", v[1:-1].replace('""', '"'))
        if kind == "err":
            return ("v", Err(v))
        if kind in ("cell", "area", "cols", "rows"):
            return (kind, v)
        if kind == "name":
            if v.upper() in ("TRUE", "FALSE"):
                return ("v", v.upper() == "TRUE")
            return ("name", v)
        if kind == "func":
            args = []
            if peek()[1] == ")":
                take()
                return ("f", v.split(".")[-1].upper() if v.lower().startswith("_xl") else v.upper(), args)
            while True:
                args.append(("v", None) if peek()[1] in (",", ";", ")") else expr(0))
                t = take()
                if t[1] == ")":
                    return ("f", re.sub(r"^(_XLFN\.|_XLWS\.)+", "", v.upper()), args)
                if t[1] not in (",", ";"):
                    raise Unknown("the brackets do not match")
        if v == "(":
            e = expr(0)
            take(")")
            return e
        if v == "-":
            return ("neg", expr(7))                          # in Excel -2^2 is 4
        if v == "+":
            return expr(7)
        raise Unknown(f"cannot read “{v}”")

    def expr(level):
        left = atom()
        while True:
            _k, v = peek()
            if v == "%":
                take()
                left = ("pct", left)
                continue
            n = LEVEL.get(v) if _k == "op" else None
            if n is None or n <= level:
                return left
            take()
            left = ("op", v, left, expr(n))
    tree = expr(0)
    if pos != len(ts):
        raise Unknown("something is left over")
    return tree


# ------------------------------------------------------------------ moving a formula, and rows under it
REFS = re.compile(rf'"(?:[^"]|"")*"|(?P<s>{SHEET})?(?P<a>\$?[A-Za-z]{{1,3}}\$?\d+)(?::(?P<b>\$?[A-Za-z]{{1,3}}\$?\d+))?(?![\w(.!])|(?P<sr>{SHEET})?(?P<ra>\$?\d+):(?P<rb>\$?\d+)(?![\w(.])|(?P<sc>{SHEET})?(?P<ca>\$?[A-Za-z]{{1,3}}):(?P<cb>\$?[A-Za-z]{{1,3}})(?![\w(.])')
ONE = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)(\d+)")


def moved(f, dc, dr):
    """The same formula, dc columns and dr rows further (what Excel does when a cell is copied)."""
    def one(r):
        a, c, b, n = ONE.fullmatch(r).groups()
        cc, rr = (col_index(c) if a else col_index(c) + dc), (int(n) if b else int(n) + dr)
        return "#REF!" if cc < 0 or rr < 1 else f"{a}{col_name(cc)}{b}{rr}"

    def sub(m):
        if m.start() and re.match(r"[\w.$]", m.string[m.start() - 1]):
            return m.group(0)
        if m.group("ca"):
            two = [x if x[0] == "$" else col_index(x) + dc for x in (m.group("ca"), m.group("cb"))]
            return "#REF!" if any(isinstance(x, int) and x < 0 for x in two) else (m.group("sc") or "") + ":".join(col_name(x) if isinstance(x, int) else x for x in two)
        if not m.group("a"):
            return m.group(0)
        return (m.group("s") or "") + one(m.group("a")) + (":" + one(m.group("b")) if m.group("b") else "")
    return REFS.sub(sub, f)


def shift_rows(f, here, sheet, at, n):
    """Rows were put in (n > 0) or taken out (n < 0) at row ``at`` (1-based) of ``sheet``: every reference follows.
    ``here`` is the sheet the formula stands on."""
    def row(r, end):
        if r < at:
            return r
        if n > 0:
            return r + n
        if r >= at - n:
            return r + n
        return None if end is None else (at - 1 if end else at)          # inside what was taken out

    def sub(m):
        if m.group(0).startswith('"') or m.group("ca") or (m.start() and re.match(r"[\w.$]", m.string[m.start() - 1])):
            return m.group(0)
        s = m.group("s") or m.group("sr") or ""
        if (cut_sheet(s + "A1")[0] or here) != sheet:
            return m.group(0)
        if m.group("ra"):
            a, b = m.group("ra"), m.group("rb")
            x, y = row(int(a.strip("$")), False), row(int(b.strip("$")), True)
            return f"{s}#REF!" if y < x else f"{s}{'$' if a[0] == '$' else ''}{x}:{'$' if b[0] == '$' else ''}{y}"
        d1, c1, e1, r1 = ONE.fullmatch(m.group("a")).groups()
        if not m.group("b"):
            x = row(int(r1), None)
            return f"{s}#REF!" if x is None else f"{s}{d1}{c1}{e1}{x}"
        d2, c2, e2, r2 = ONE.fullmatch(m.group("b")).groups()
        x, y = row(int(r1), False), row(int(r2), True)
        return f"{s}#REF!" if y < x else f"{s}{d1}{c1}{e1}{x}:{d2}{c2}{e2}{y}"
    return REFS.sub(sub, f)


def rename_sheet(f, old, new):
    def sub(m):
        s = m.group("s") or m.group("sr") or m.group("sc")
        if not s or (cut_sheet(s + "A1")[0] or "").lower() != old.lower():
            return m.group(0)
        return quote_sheet(new) + "!" + m.group(0)[len(s):]
    return REFS.sub(sub, f)


# ------------------------------------------------------------------ values
def num(v):
    if isinstance(v, Err):
        raise Stop(v)
    if v is None or v == "":
        if v == "":
            raise Stop(VALUE)
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        raise Stop(VALUE) from None


def text(v):
    if isinstance(v, Err):
        raise Stop(v)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.15g}"
    return str(v)


def truth(v):
    if isinstance(v, Err):
        raise Stop(v)
    if isinstance(v, str):
        if v.upper() in ("TRUE", "FALSE"):
            return v.upper() == "TRUE"
        raise Stop(VALUE)
    return bool(v)


def tidy(v):
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return NUM
        if v == int(v) and abs(v) < 1e15:
            return int(v)
    return v


def day(v):
    try:
        return EPOCH + datetime.timedelta(days=float(num(v)))
    except OverflowError:
        raise Stop(NUM) from None


def serial(d):
    x = d - EPOCH
    return tidy(x.days + x.seconds / 86400)


def compare(a, b, op):
    for x in (a, b):
        if isinstance(x, Err):
            raise Stop(x)
    if a is None:
        a = "" if isinstance(b, str) else 0
    if b is None:
        b = "" if isinstance(a, str) else 0
    rank = lambda x: 2 if isinstance(x, bool) else 1 if isinstance(x, str) else 0      # noqa: E731 - numbers < text < TRUE
    ka, kb = (rank(a), a.lower() if isinstance(a, str) else a), (rank(b), b.lower() if isinstance(b, str) else b)
    return {"=": ka == kb, "<>": ka != kb, "<": ka < kb, ">": ka > kb, "<=": ka <= kb, ">=": ka >= kb}[op]


def matcher(crit):
    """The test in SUMIF, COUNTIF…: 5, ">10", "Banjul*", "<>paid" """
    if isinstance(crit, Err):
        raise Stop(crit)
    op, rest = "=", crit
    if isinstance(crit, str):
        m = re.match(r"(<>|<=|>=|=|<|>)(.*)$", crit, re.S)
        if m:
            op, rest = m.groups()
        try:
            rest = float(rest.replace(",", ""))
        except ValueError:
            pass
    if crit is None:
        rest = 0
    if isinstance(rest, str):
        if rest == "":
            return (lambda v: v not in (None, "")) if op == "<>" else (lambda v: v in (None, ""))
        if op in ("=", "<>"):
            rx = re.compile("".join(".*" if x == "*" else "." if x == "?" else re.escape(x[-1]) for x in re.findall(r"~[*?~]|.", rest, re.S)), re.I | re.S)
            hit = lambda v: isinstance(v, str) and not isinstance(v, Err) and bool(rx.fullmatch(v))      # noqa: E731
            return hit if op == "=" else (lambda v: not hit(v))
        return lambda v: isinstance(v, str) and not isinstance(v, Err) and compare(v, rest, op)

    def test(v):
        if isinstance(v, str) and not isinstance(v, Err) and op == "=":
            try:
                return float(v) == rest
            except ValueError:
                return False
        ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        return (not ok or v != rest) if op == "<>" else ok and compare(v, rest, op)
    return test


def as_text(v, fmt):
    """TEXT(): the shapes people use."""
    if isinstance(v, str) and not isinstance(v, Err):
        return v
    f = fmt.strip()
    m = re.fullmatch(r"([^0#,.\[\]dmyhs]*)([#,0]*0)(?:\.(0+))?(%?)([^0#]*)", f, re.I)
    if m:
        x = num(v) * (100 if m.group(4) else 1)
        s = f"{abs(x):{',' if ',' in m.group(2) else ''}.{len(m.group(3) or '')}f}"
        width = len(m.group(2).replace(",", "").replace("#", ""))
        if width > 1 and "," not in m.group(2):
            a, _, b = s.partition(".")
            s = a.zfill(width) + ("." + b if b else "")
        return ("-" if x < 0 and float(s.replace(",", "")) else "") + m.group(1).replace('"', "") + s + m.group(4) + m.group(5).replace('"', "")
    if re.fullmatch(r"[dmyhs :/,.\-]+", f, re.I):
        d, out = day(v), ""
        for t in re.findall(r"d+|m+|y+|h+|s+|[^dmyhs]", f.lower()):
            mins = t[0] == "m" and out[-1:] == ":"
            out += {"d": d.strftime("%A") if len(t) > 3 else d.strftime("%a") if len(t) == 3 else f"{d.day:0{len(t)}d}",
                    "m": f"{d.minute:02d}" if mins else d.strftime("%B") if len(t) > 3 else d.strftime("%b") if len(t) == 3 else f"{d.month:0{len(t)}d}",
                    "y": f"{d.year}" if len(t) > 2 else f"{d.year % 100:02d}", "h": f"{d.hour:0{len(t)}d}", "s": f"{d.second:0{len(t)}d}"}.get(t[0], t)
        return out
    raise Unknown("TEXT with this format")


def _round(x, n, how):
    k = 10 ** int(n)
    y = abs(x) * k
    y = math.floor(y + .5 + 1e-9) if how == "r" else math.ceil(y - 1e-9) if how == "u" else math.floor(y + 1e-9)
    return math.copysign(y / k, x) if y else 0


class Calc:
    """``book`` gives: names (the sheets), size(si) → (columns, rows), raw(si, c, r) → a value, formula(si, c, r) → text
    or None, defined(name) → a formula or None."""

    def __init__(self, book):
        self.book, self.done, self.now, self.trees = book, {}, set(), {}
        self.index = {n.lower(): i for i, n in enumerate(book.names)}

    def cell(self, si, c, r):
        k = (si, c, r)
        if k in self.done:
            v = self.done[k]
            if isinstance(v, Unknown):
                raise v
            return v
        f = self.book.formula(si, c, r)
        if f is None:
            return self.book.raw(si, c, r)
        if k in self.now or len(self.now) > 150:
            raise Unknown("the cells go round in a circle")
        self.now.add(k)
        try:
            v = self.run(f, si, c, r)
        except Unknown as e:
            self.done[k] = e
            raise
        finally:
            self.now.discard(k)
        self.done[k] = v
        return v

    def run(self, f, si, c=0, r=0):
        """The value of a formula standing in this cell."""
        t = self.trees.get(f)
        if t is None:
            from apps.office.functions import expand
            t = self.trees[f] = parse(expand(f, getattr(self.book, "fns", None)))
        try:
            v = self.ev(t, (si, c, r))
            if isinstance(v, Rng):
                if v.c1 != v.c2 or v.r1 != v.r2:
                    raise Unknown("a result of many cells")
                v = self.cell(v.si, v.c1, v.r1)
            if isinstance(v, list):
                raise Unknown("a result of many cells")
            return 0 if v is None else tidy(v)
        except Stop as e:
            return e.err
        except (RecursionError, OverflowError, MemoryError):
            raise Unknown("too deep") from None

    # -- places
    def place(self, kind, ref, at):
        s, r = cut_sheet(ref)
        si = at[0] if s is None else self.index.get(s.lower())
        if si is None:
            raise Stop(REF)
        r = r.replace("$", "").upper()
        if kind == "cell":
            c, n = re.fullmatch(r"([A-Z]+)(\d+)", r).groups()
            return Rng(si, col_index(c), int(n) - 1, col_index(c), int(n) - 1)
        a, b = r.split(":")
        w, h = self.book.size(si)
        if kind == "cols":
            return Rng(si, col_index(a), 0, col_index(b), max(0, h - 1))
        if kind == "rows":
            return Rng(si, 0, int(a) - 1, max(0, w - 1), int(b) - 1)
        x, y = ONE.fullmatch(a), ONE.fullmatch(b)
        return Rng(si, col_index(x[2]), int(x[4]) - 1, col_index(y[2]), int(y[4]) - 1)

    def grid(self, v):
        if isinstance(v, Rng):
            w, h = self.book.size(v.si)
            r2 = min(v.r2, max(h - 1, v.r1))
            if (r2 - v.r1 + 1) * (v.c2 - v.c1 + 1) > 400000:
                raise Unknown("too many cells")
            return [[self.cell(v.si, c, r) for c in range(v.c1, v.c2 + 1)] for r in range(v.r1, r2 + 1)]
        return v if isinstance(v, list) else [[v]]

    def one(self, v, at=None):
        if isinstance(v, Rng):
            if v.c1 == v.c2 and v.r1 == v.r2:
                return self.cell(v.si, v.c1, v.r1)
            raise Unknown("many cells where one is expected")
        if isinstance(v, list):
            if len(v) == 1 and len(v[0]) == 1:
                return v[0][0]
            raise Unknown("many cells where one is expected")
        return v

    def flat(self, v):
        return [x for row in self.grid(v) for x in row]

    def numbers(self, vals):
        out = []
        for v in vals:
            if isinstance(v, (Rng, list)):
                for x in self.flat(v):
                    if isinstance(x, Err):
                        raise Stop(x)
                    if isinstance(x, (int, float)) and not isinstance(x, bool):
                        out.append(x)
            elif v is not None:
                out.append(num(v))
        return out

    # -- working out
    def ev(self, t, at):
        k = t[0]
        if k == "v":
            return t[1]
        if k in ("cell", "area", "cols", "rows"):
            return self.place(k, t[1], at)
        if k == "name":
            f = self.book.defined(t[1])
            if not f:
                raise Unknown(f"the name {t[1]}")
            return self.ev(parse(f), at)
        if k == "neg":
            return self.each(self.ev(t[1], at), lambda x: -num(x))
        if k == "pct":
            return self.each(self.ev(t[1], at), lambda x: num(x) / 100)
        if k == "op":
            return self.both(self.ev(t[2], at), self.ev(t[3], at), t[1])
        name, args = t[1], t[2]
        lazy = getattr(self, "z_" + name, None)
        if lazy:
            return lazy(args, at)
        fn = getattr(self, "f_" + name.replace(".", "_"), None)
        if not fn:
            raise Unknown(name)
        vals = [self.ev(a, at) for a in args]
        try:
            return fn(*vals)
        except TypeError:
            raise Unknown(f"{name} with these values") from None

    def each(self, v, fn):
        if isinstance(v, list) or isinstance(v, Rng) and (v.c1 != v.c2 or v.r1 != v.r2):
            return [[fn(x) for x in row] for row in self.grid(v)]
        return fn(self.one(v))

    def both(self, a, b, op):
        many = [isinstance(x, list) or isinstance(x, Rng) and (x.c1 != x.c2 or x.r1 != x.r2) for x in (a, b)]
        if not any(many):
            return self.op(self.one(a), self.one(b), op)
        A, B = self.grid(a), self.grid(b)
        h, w = max(len(A), len(B)), max(len(A[0]), len(B[0]))
        at = lambda G, r, c: G[r if len(G) > 1 else 0][c if len(G[0]) > 1 else 0]      # noqa: E731
        try:
            return [[self.op(at(A, r, c), at(B, r, c), op) for c in range(w)] for r in range(h)]
        except IndexError:
            raise Stop(NA) from None

    def op(self, a, b, op):
        if op == "&":
            return text(a) + text(b)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            return compare(a, b, op)
        x, y = num(a), num(b)
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            if y == 0:
                raise Stop(DIV)
            return x / y
        try:
            v = x ** y
        except (ZeroDivisionError, OverflowError):
            raise Stop(NUM) from None
        if isinstance(v, complex):
            raise Stop(NUM)
        return v

    # -- functions that look before they leap
    def z_IF(self, a, at):
        if truth(self.one(self.ev(a[0], at))):
            return self.ev(a[1], at) if len(a) > 1 else True
        return self.ev(a[2], at) if len(a) > 2 else False

    def z_IFS(self, a, at):
        for i in range(0, len(a) - 1, 2):
            if truth(self.one(self.ev(a[i], at))):
                return self.ev(a[i + 1], at)
        raise Stop(NA)

    def z_IFERROR(self, a, at, only=None):
        try:
            v = self.one(self.ev(a[0], at))
        except Stop as e:
            v = e.err
        return self.ev(a[1], at) if isinstance(v, Err) and (only is None or v == only) else v

    def z_IFNA(self, a, at):
        return self.z_IFERROR(a, at, NA)

    def z_ISERROR(self, a, at):
        try:
            return isinstance(self.one(self.ev(a[0], at)), Err)
        except Stop:
            return True

    def z_ISNA(self, a, at):
        try:
            return self.one(self.ev(a[0], at)) == NA
        except Stop as e:
            return e.err == NA

    def z_ISERR(self, a, at):
        return self.z_ISERROR(a, at) and not self.z_ISNA(a, at)

    def z_ROW(self, a, at):
        return self.ev(a[0], at).r1 + 1 if a else at[2] + 1

    def z_COLUMN(self, a, at):
        return self.ev(a[0], at).c1 + 1 if a else at[1] + 1

    def z_CHOOSE(self, a, at):
        i = int(num(self.one(self.ev(a[0], at))))
        if not 1 <= i < len(a):
            raise Stop(VALUE)
        return self.ev(a[i], at)

    def z_SWITCH(self, a, at):
        v = self.one(self.ev(a[0], at))
        i = 1
        while i + 1 < len(a):
            if compare(v, self.one(self.ev(a[i], at)), "="):
                return self.ev(a[i + 1], at)
            i += 2
        if i < len(a):
            return self.ev(a[i], at)
        raise Stop(NA)

    # -- adding up
    def f_SUM(self, *a):
        return math.fsum(self.numbers(a))

    def f_PRODUCT(self, *a):
        n = self.numbers(a)
        return math.prod(n) if n else 0

    def f_AVERAGE(self, *a):
        n = self.numbers(a)
        if not n:
            raise Stop(DIV)
        return math.fsum(n) / len(n)

    def f_MIN(self, *a):
        return min(self.numbers(a), default=0)

    def f_MAX(self, *a):
        return max(self.numbers(a), default=0)

    def f_COUNT(self, *a):
        return sum(1 for v in a for x in self.flat(v) if isinstance(x, (int, float)) and not isinstance(x, bool))

    def f_COUNTA(self, *a):
        return sum(1 for v in a for x in self.flat(v) if x is not None)

    def f_COUNTBLANK(self, a):
        blank = (a.r2 - a.r1 + 1) * (a.c2 - a.c1 + 1) if isinstance(a, Rng) else len(self.flat(a))
        return blank - sum(1 for x in self.flat(a) if x not in (None, ""))

    def _stat(self, fn, a, least):
        n = self.numbers(a)
        if len(n) < least:
            raise Stop(NUM if fn is statistics.median else DIV)
        return fn(n)

    def f_MEDIAN(self, *a):
        return self._stat(statistics.median, a, 1)

    def f_STDEV(self, *a):
        return self._stat(statistics.stdev, a, 2)

    def f_STDEV_P(self, *a):
        return self._stat(statistics.pstdev, a, 1)

    def f_VAR(self, *a):
        return self._stat(statistics.variance, a, 2)

    f_STDEV_S, f_STDEVP, f_VAR_S = f_STDEV, f_STDEV_P, f_VAR

    def f_LARGE(self, a, k):
        n = sorted(self.numbers([a]), reverse=True)
        k = int(num(self.one(k)))
        if not 1 <= k <= len(n):
            raise Stop(NUM)
        return n[k - 1]

    def f_SMALL(self, a, k):
        n = sorted(self.numbers([a]))
        k = int(num(self.one(k)))
        if not 1 <= k <= len(n):
            raise Stop(NUM)
        return n[k - 1]

    def f_RANK(self, x, a, up=0):
        n, x = self.numbers([a]), num(self.one(x))
        if x not in n:
            raise Stop(NA)
        return 1 + sum(1 for y in n if (y < x if num(self.one(up)) else y > x))

    f_RANK_EQ = f_RANK

    def f_SUBTOTAL(self, how, *a):
        fn = {1: self.f_AVERAGE, 2: self.f_COUNT, 3: self.f_COUNTA, 4: self.f_MAX, 5: self.f_MIN, 6: self.f_PRODUCT, 9: self.f_SUM}.get(int(num(self.one(how))))
        if not fn:
            raise Unknown("SUBTOTAL")
        for v in a:                                              # it leaves other subtotals and hidden rows out: not known here
            for r in range(v.r1, min(v.r2, self.book.size(v.si)[1] - 1) + 1):
                for c in range(v.c1, v.c2 + 1):
                    if "SUBTOTAL" in (self.book.formula(v.si, c, r) or "").upper():
                        raise Unknown("SUBTOTAL of subtotals")
        return fn(*a)

    def f_SUMPRODUCT(self, *a):
        G = [self.flat(v) for v in a]
        if len({len(g) for g in G}) > 1:
            raise Stop(VALUE)
        total = []
        for row in zip(*G):
            p = 1
            for x in row:
                if isinstance(x, Err):
                    raise Stop(x)
                p *= x if isinstance(x, (int, float)) and not isinstance(x, bool) else 0
            total.append(p)
        return math.fsum(total)

    def _where(self, pairs, size):
        keep = [True] * size
        for i in range(0, len(pairs), 2):
            vals, ok = self.flat(pairs[i]), matcher(self.one(pairs[i + 1]))
            vals += [None] * (size - len(vals))
            keep = [k and ok(v) for k, v in zip(keep, vals)]
        return keep

    def _size(self, r):
        return (r.r2 - r.r1 + 1) * (r.c2 - r.c1 + 1) if isinstance(r, Rng) else len(self.flat(r))

    def _picked(self, area, pairs):
        n = max(len(self.flat(p)) for p in pairs[::2])
        first = pairs[0]
        if isinstance(area, Rng) and isinstance(first, Rng):                   # the area takes the shape of the test
            area = Rng(area.si, area.c1, area.r1, area.c1 + first.c2 - first.c1, area.r1 + first.r2 - first.r1)
        vals = self.flat(area)
        vals += [None] * (n - len(vals))
        out = []
        for v, k in zip(vals, self._where(pairs, n)):
            if k and isinstance(v, Err):
                raise Stop(v)
            if k and isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(v)
        return out

    def f_COUNTIFS(self, *p):
        blank = self._where(p, max(self._size(x) for x in p[::2])) if self._size(p[0]) < 400000 else self._where(p, max(len(self.flat(x)) for x in p[::2]))
        return sum(blank)

    f_COUNTIF = f_COUNTIFS

    def f_SUMIFS(self, area, *p):
        return math.fsum(self._picked(area, p))

    def f_SUMIF(self, r, crit, area=None):
        return self.f_SUMIFS(r if area is None else area, r, crit)

    def f_AVERAGEIFS(self, area, *p):
        n = self._picked(area, p)
        if not n:
            raise Stop(DIV)
        return math.fsum(n) / len(n)

    def f_AVERAGEIF(self, r, crit, area=None):
        return self.f_AVERAGEIFS(r if area is None else area, r, crit)

    def f_MINIFS(self, area, *p):
        return min(self._picked(area, p), default=0)

    def f_MAXIFS(self, area, *p):
        return max(self._picked(area, p), default=0)

    # -- numbers
    def _n(self, v):
        return num(self.one(v))

    def f_ROUND(self, x, n=0):
        return _round(self._n(x), self._n(n), "r")

    def f_ROUNDUP(self, x, n=0):
        return _round(self._n(x), self._n(n), "u")

    def f_ROUNDDOWN(self, x, n=0):
        return _round(self._n(x), self._n(n), "d")

    f_TRUNC = f_ROUNDDOWN

    def f_INT(self, x):
        return math.floor(self._n(x) + 1e-12)

    def f_ABS(self, x):
        return self.each(x, lambda v: abs(num(v)))

    def f_SIGN(self, x):
        x = self._n(x)
        return (x > 0) - (x < 0)

    def f_SQRT(self, x):
        x = self._n(x)
        if x < 0:
            raise Stop(NUM)
        return math.sqrt(x)

    def f_POWER(self, x, y):
        return self.op(self.one(x), self.one(y), "^")

    def f_MOD(self, x, y):
        x, y = self._n(x), self._n(y)
        if not y:
            raise Stop(DIV)
        return x - y * math.floor(x / y)

    def f_CEILING(self, x, s=1):
        x, s = self._n(x), self._n(s)
        return math.ceil(x / s - 1e-9) * s if s else 0

    def f_FLOOR(self, x, s=1):
        x, s = self._n(x), self._n(s)
        if not s:
            raise Stop(DIV)
        return math.floor(x / s + 1e-9) * s

    def f_EXP(self, x):
        return math.exp(self._n(x))

    def f_LN(self, x):
        return self.f_LOG(x, math.e)

    def f_LOG(self, x, b=10):
        x, b = self._n(x), self._n(b)
        if x <= 0 or b <= 0:
            raise Stop(NUM)
        if b == 1:
            raise Stop(DIV)
        return math.log10(x) if b == 10 else math.log(x) / math.log(b)

    def f_LOG10(self, x):
        return self.f_LOG(x, 10)

    def f_PI(self):
        return math.pi

    def f_PMT(self, rate, n, pv, fv=0, due=0):
        r, n, pv, fv, due = (self._n(v) for v in (rate, n, pv, fv, due))
        if not n:
            raise Stop(NUM)
        if not r:
            return -(pv + fv) / n
        k = (1 + r) ** n
        return -(pv * k + fv) * r / (k - 1) / (1 + r * (1 if due else 0))

    # -- yes and no
    def _all(self, a):
        out = []
        for v in a:
            many = isinstance(v, list) or isinstance(v, Rng)
            for x in self.flat(v):
                if isinstance(x, Err):
                    raise Stop(x)
                if many and (x is None or isinstance(x, str)):
                    continue
                out.append(truth(x))
        if not out:
            raise Stop(VALUE)
        return out

    def f_AND(self, *a):
        return all(self._all(a))

    def f_OR(self, *a):
        return any(self._all(a))

    def f_XOR(self, *a):
        return sum(self._all(a)) % 2 == 1

    def f_NOT(self, x):
        return not truth(self.one(x))

    def f_TRUE(self):
        return True

    def f_FALSE(self):
        return False

    def f_NA(self):
        raise Stop(NA)

    def f_ISBLANK(self, x):
        return self.one(x) is None

    def f_ISNUMBER(self, x):
        x = self.one(x)
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    def f_ISTEXT(self, x):
        x = self.one(x)
        return isinstance(x, str) and not isinstance(x, Err)

    # -- finding
    def _find(self, x, col, how):
        """The place of x in a list. how: 0 exact, 1 the last that is not larger, -1 the last that is not smaller."""
        if isinstance(x, Err):
            raise Stop(x)
        if how == 0:
            ok = matcher(x) if isinstance(x, str) and re.search(r"[*?]", x) else lambda v: v is not None and not isinstance(v, Err) and isinstance(v, str) == isinstance(x, str) and compare(v, x, "=")
            for i, v in enumerate(col):
                if ok(v):
                    return i
            raise Stop(NA)
        best = None
        for i, v in enumerate(col):
            if v is None or isinstance(v, Err) or isinstance(v, str) != isinstance(x, str):
                continue
            if compare(v, x, "<=" if how > 0 else ">="):
                best = i
            else:
                break
        if best is None:
            raise Stop(NA)
        return best

    def f_MATCH(self, x, area, how=1):
        return self._find(self.one(x), self.flat(area), int(self._n(how))) + 1

    def _table(self, x, area, i, near, turn):
        g = self.grid(area)
        if turn:
            g = [list(z) for z in zip(*g)]
        i = int(self._n(i))
        if i < 1:
            raise Stop(VALUE)
        if i > len(g[0]):
            raise Stop(REF)
        v = g[self._find(self.one(x), [row[0] for row in g], 1 if truth(self.one(near)) else 0)][i - 1]
        if isinstance(v, Err):
            raise Stop(v)
        return v

    def f_VLOOKUP(self, x, area, i, near=True):
        return self._table(x, area, i, near, False)

    def f_HLOOKUP(self, x, area, i, near=True):
        return self._table(x, area, i, near, True)

    def f_XLOOKUP(self, x, look, give, other=None, how=0, _way=1):
        if self._n(how):
            raise Unknown("XLOOKUP in this way")
        try:
            return self.flat(give)[self._find(self.one(x), self.flat(look), 0)]
        except Stop as e:
            if e.err == NA and other is not None:
                return other
            raise

    def f_INDEX(self, area, r, c=None):
        r = int(self._n(r))
        if not isinstance(area, Rng):
            raise Unknown("INDEX of a list")
        if c is None:
            r, c = (1, r) if area.r1 == area.r2 else (r, 1)
        else:
            c = int(self._n(c))
        if r < 1 or c < 1:
            raise Unknown("INDEX of a whole row or column")
        if area.r1 + r - 1 > area.r2 or area.c1 + c - 1 > area.c2:
            raise Stop(REF)
        return Rng(area.si, area.c1 + c - 1, area.r1 + r - 1, area.c1 + c - 1, area.r1 + r - 1)

    def f_ROWS(self, a):
        return a.r2 - a.r1 + 1 if isinstance(a, Rng) else len(a)

    def f_COLUMNS(self, a):
        return a.c2 - a.c1 + 1 if isinstance(a, Rng) else len(a[0])

    # -- words
    def _t(self, v):
        return text(self.one(v))

    def f_LEFT(self, s, n=1):
        return self._t(s)[:max(0, int(self._n(n)))]

    def f_RIGHT(self, s, n=1):
        n = int(self._n(n))
        return self._t(s)[-n:] if n > 0 else ""

    def f_MID(self, s, a, n):
        a = int(self._n(a))
        return self._t(s)[a - 1:a - 1 + int(self._n(n))]

    def f_LEN(self, s):
        return len(self._t(s))

    def f_TRIM(self, s):
        return re.sub(" +", " ", self._t(s)).strip(" ")

    def f_UPPER(self, s):
        return self._t(s).upper()

    def f_LOWER(self, s):
        return self._t(s).lower()

    def f_PROPER(self, s):
        return re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), self._t(s))

    def f_CONCAT(self, *a):
        return "".join(text(x) for v in a for x in self.flat(v))

    f_CONCATENATE = f_CONCAT

    def f_TEXTJOIN(self, sep, skip, *a):
        w = [text(x) for v in a for x in self.flat(v)]
        return self._t(sep).join(x for x in w if x or not truth(self.one(skip)))

    def f_SUBSTITUTE(self, s, old, new, which=None):
        s, old, new = self._t(s), self._t(old), self._t(new)
        if which is None or not old:
            return s.replace(old, new) if old else s
        parts, n = s.split(old), int(self._n(which))
        return s if n < 1 or n >= len(parts) else old.join(parts[:n]) + new + old.join(parts[n:])

    def f_REPLACE(self, s, a, n, new):
        s, a, n = self._t(s), int(self._n(a)), int(self._n(n))
        return s[:a - 1] + self._t(new) + s[a - 1 + n:]

    def f_FIND(self, x, s, a=1):
        i = self._t(s).find(self._t(x), int(self._n(a)) - 1)
        if i < 0:
            raise Stop(VALUE)
        return i + 1

    def f_SEARCH(self, x, s, a=1):
        x = self._t(x)
        if re.search(r"[*?~]", x):
            raise Unknown("SEARCH with signs")
        i = self._t(s).lower().find(x.lower(), int(self._n(a)) - 1)
        if i < 0:
            raise Stop(VALUE)
        return i + 1

    def f_REPT(self, s, n):
        return (self._t(s) * int(self._n(n)))[:32767]

    def f_EXACT(self, a, b):
        return self._t(a) == self._t(b)

    def f_VALUE(self, s):
        return self._n(s)

    def f_TEXT(self, v, f):
        return as_text(self.one(v), self._t(f))

    # -- days
    def f_TODAY(self):
        from django.utils import timezone
        return serial(datetime.datetime.combine(timezone.localdate(), datetime.time()))

    def f_NOW(self):
        from django.utils import timezone
        return serial(timezone.localtime().replace(tzinfo=None, microsecond=0))

    def f_DATE(self, y, m, d):
        y, m, d = (int(self._n(v)) for v in (y, m, d))
        y += 1900 if y < 1900 else 0
        try:
            return serial(datetime.datetime(y + (m - 1) // 12, (m - 1) % 12 + 1, 1) + datetime.timedelta(days=d - 1))
        except (ValueError, OverflowError):
            raise Stop(NUM) from None

    def f_YEAR(self, d):
        return day(self.one(d)).year

    def f_MONTH(self, d):
        return day(self.one(d)).month

    def f_DAY(self, d):
        return day(self.one(d)).day

    def f_WEEKDAY(self, d, how=1):
        w, how = day(self.one(d)).isoweekday(), int(self._n(how))
        if how not in (1, 2, 3):
            raise Unknown("WEEKDAY in this way")
        return w % 7 + 1 if how == 1 else w if how == 2 else w - 1

    def f_DAYS(self, a, b):
        return int(self._n(a)) - int(self._n(b))

    def f_EDATE(self, d, n):
        x, n = day(self.one(d)), int(self._n(n))
        y, m = divmod(x.year * 12 + x.month - 1 + n, 12)
        last = (datetime.datetime(y + (m + 1) // 12, (m + 1) % 12 + 1, 1) - datetime.timedelta(days=1)).day
        return serial(datetime.datetime(y, m + 1, min(x.day, last)))

    def f_EOMONTH(self, d, n):
        x = day(self.f_EDATE(serial(day(self.one(d)).replace(day=1)), n))
        return self.f_EDATE(serial(x), 1) - 1

    def f_DATEDIF(self, a, b, how):
        x, y, how = day(self.one(a)), day(self.one(b)), self._t(how).upper()
        if y < x:
            raise Stop(NUM)
        months = (y.year - x.year) * 12 + y.month - x.month - (y.day < x.day)
        if how not in ("D", "M", "Y"):
            raise Unknown("DATEDIF in this way")
        return {"D": (y - x).days, "M": months, "Y": months // 12}[how]


def uses(f, si, index, size):
    """The places a formula looks at: [(si, c1, r1, c2, r2)]"""
    out = []
    for kind, v in tokens(f):
        if kind not in ("cell", "area", "cols", "rows"):
            continue
        s, r = cut_sheet(v)
        i = si if s is None else index.get(s.lower())
        if i is None:
            continue
        r = r.replace("$", "").upper()
        a, _, b = r.partition(":")
        b = b or a
        if kind == "cols":
            out.append((i, col_index(a), 0, col_index(b), 1 << 21))
        elif kind == "rows":
            out.append((i, 0, int(a) - 1, 1 << 14, int(b) - 1))
        else:
            x, y = ONE.fullmatch(a), ONE.fullmatch(b)
            out.append((i, col_index(x[2]), int(x[4]) - 1, col_index(y[2]), int(y[4]) - 1))
    return out
