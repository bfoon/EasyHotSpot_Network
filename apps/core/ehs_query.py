"""Questions in the terminal: filters, conditions, sorting, sums, actions on every row, if/then, saved views, rules.

Any command that shows a table can be asked a question, in plain words, straight after it:

    session list where data > 2GB and time > 10h sort data desc top 10
    plan list > 1.5                                  no column named: the one that fits is used, and said
    voucher list where status = unused count by plan
    session list | sum data
    session list where ip in 172.16.3.0/24 | show who, ip, data
    router Shop active where checked = router | kick      an action on every row (asked before it runs)
    session list where data > 5GB | each session kick {ip}
    if session list | count > 40 then alert "Busy evening: over 40 online"
    save heavy = session list where data > 3GB      then just: heavy | kick
    let big = 2GB                                    then: session list where data > $big
    every 10m heavy | kick                           a rule: the box runs it by itself (rules, rule off r1)
    session list where speed < 500k watch 5         again every 5 s until Ctrl+C

The words: where/only, not/except, sort/order by, top/first/last N [by COLUMN], show/hide COLUMNS, count [by],
sum/avg/min/max COLUMN, group by COLUMN, unique COLUMN, find TEXT, csv, json, cards, watch [SECONDS], each/do
COMMAND, and the verbs a list knows (session list: kick · voucher list: disable, enable · router … users: disable…).
Comparisons: = != > >= < <= (=> and =< too), ~ contains, !~, ^= starts with, $= ends with, in (a, b) / in CIDR /
in 10..20, between A and B, is empty, matches REGEX, and the words is, is not, contains, starts with, ends with,
like (with * wildcards). Values understand their units: 2GB, 500MB, 10h, 1d 2h, 30m, 500k, 2M, D120, 50%,
today, yesterday, 3d ago, 2026-12-20, 172.16.3.0/24.

`table()` in the ehs command hands its rows to this module while a question runs (capture()), so every list
command — and any new one — can be asked without knowing about it. A command that prints only text gives one
"line" per row (find works on it).
"""
from __future__ import annotations

import contextlib
import io
import ipaddress
import json
import re
import shlex
import sys
import threading
import time
from datetime import datetime, timedelta

G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = ""

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MAX_EACH = 200                  # rows one `each` acts on (a rule: RULE_EACH)
RULE_EACH = 50


class QueryError(ValueError):
    """What was typed can't be understood — the message says what to type instead."""


def strip_ansi(s):
    return ANSI.sub("", str(s if s is not None else ""))


# ═════════════════════════════════════════════ capturing a command's table

_cap = threading.local()


def capturing():
    """The list `table()` should put its rows in instead of printing them, or None (ehs.table)."""
    return getattr(_cap, "tables", None)


@contextlib.contextmanager
def capture():
    old = getattr(_cap, "tables", None)
    _cap.tables = []
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            yield _cap.tables, buf
    finally:
        _cap.tables = old


# ═════════════════════════════════════════════ values and their kinds

EMPTY = {"", "-", "—", "–", "none", "(none)", "null", "n/a"}
SIZE = {"b": 1, "byte": 1, "bytes": 1, "k": 1024, "kb": 1024, "kib": 1024, "m": 1024 ** 2, "mb": 1024 ** 2,
        "mib": 1024 ** 2, "g": 1024 ** 3, "gb": 1024 ** 3, "gib": 1024 ** 3, "t": 1024 ** 4, "tb": 1024 ** 4,
        "tib": 1024 ** 4}
DUR = {"w": 604800, "week": 604800, "weeks": 604800, "d": 86400, "day": 86400, "days": 86400, "h": 3600,
       "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "m": 60, "min": 60, "mins": 60, "minute": 60,
       "minutes": 60, "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1}
RATE = {"k": 1, "kbps": 1, "kb/s": 1, "m": 1000, "mbps": 1000, "mb/s": 1000, "g": 1000 ** 2, "gbps": 1000 ** 2}
BOOL = {"yes": True, "y": True, "on": True, "true": True, "✓": True, "ok": True, "up": True, "enabled": True,
        "no": False, "n": False, "off": False, "false": False, "✗": False, "down": False, "disabled": False}

NUM = r"[-+]?(?:\d[\d,]*\.?\d*|\.\d+)"
RE_SIZE = re.compile(rf"^({NUM})\s*(b|bytes?|[kmgt]i?b|[kmgt])$", re.I)
RE_SIZE_STRICT = re.compile(rf"^({NUM})\s*(b|bytes?|[kmgt]i?b)$", re.I)
RE_DUR_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(weeks?|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[wdhms])(?![a-z])", re.I)
RE_DUR = re.compile(r"^(?:\d+(?:\.\d+)?\s*(?:weeks?|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[wdhms])\s*)+$", re.I)
RE_CLOCK = re.compile(r"^(?:(\d+)d\s*)?(\d{1,3}):(\d{2})(?::(\d{2}))?$")
RE_RATE = re.compile(rf"^({NUM})\s*(k|m|g|kbps|mbps|gbps|kb/s|mb/s)$", re.I)
RE_MONEY = re.compile(rf"^(?:D|GMD|\$|USD|€|EUR|£|GBP|CFA|XOF|NGN|₦|GHS|KES|UGX)?\s?({NUM})\s?(?:D|GMD|%)?$", re.I)
RE_MAC = re.compile(r"^[0-9a-f]{2}([:-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}$", re.I)
RE_AGO = re.compile(r"^(.+?)\s+ago$", re.I)
DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d",
                "%d %b %Y %H:%M", "%d %b %Y", "%d %b %H:%M", "%d %b", "%b/%d/%Y %H:%M:%S", "%b/%d %H:%M:%S",
                "%d/%m/%Y %H:%M", "%d/%m/%Y", "%H:%M:%S", "%H:%M")
KIND_ORDER = ("ip", "mac", "date", "size", "duration", "rate", "number", "bool")


def _num(s):
    return float(str(s).replace(",", ""))


def _dur(s):
    s = str(s).strip()
    m = RE_CLOCK.match(s)
    if m:
        return int(m.group(1) or 0) * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60 + int(m.group(4) or 0)
    if not RE_DUR.match(s):
        return None
    return sum(float(n) * DUR[u.lower()] for n, u in RE_DUR_PART.findall(s))


def _date(s, now=None):
    s = str(s).strip()
    now = now or datetime.now()
    low = s.lower()
    if low in ("now",):
        return now
    if low == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if low == "yesterday":
        return now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    if low == "tomorrow":
        return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    m = RE_AGO.match(s)
    if m:
        secs = _dur(m.group(1))
        return now - timedelta(seconds=secs) if secs is not None else None
    s = s.replace("T", " ").split("+")[0].split(".")[0].strip()
    for f in DATE_FORMATS:
        try:
            d = datetime.strptime(s, f)
        except ValueError:
            continue
        if "%Y" not in f and "%y" not in f:
            if f.startswith("%H"):
                d = now.replace(hour=d.hour, minute=d.minute, second=d.second, microsecond=0)
            else:
                d = d.replace(year=now.year)
                if d > now + timedelta(days=31):               # "28 Dec" seen in January: last year
                    d = d.replace(year=now.year - 1)
        return d
    return None


def kinds_of(cell):
    """What a cell could be (a set): "2.8 GB" → size, "11h 5m" → duration, "500k" → rate, "D120" → number…"""
    s = strip_ansi(cell).strip()
    if s.lower() in EMPTY or s in ("∞",):
        return set()
    out = set()
    if RE_MAC.match(s):
        return {"mac"}
    try:
        ipaddress.ip_address(s)
        return {"ip"}
    except ValueError:
        pass
    if RE_SIZE_STRICT.match(s):
        return {"size"}
    if _dur(s) is not None and not re.fullmatch(NUM, s):
        out.add("duration")
    if RE_RATE.match(s):
        out.add("rate")
    if RE_MONEY.match(s):
        out.add("number")
    if not out and re.search(r"\d", s) and len(s) >= 5 and _date(s) is not None:
        out.add("date")
    if s.lower() in BOOL:
        out.add("bool")
    return out


def column_kind(values):
    votes, n = {}, 0
    for v in values[:400]:
        ks = kinds_of(v)
        s = strip_ansi(v).strip().lower()
        if s in EMPTY or s == "∞":
            continue
        n += 1
        for k in ks:
            votes[k] = votes.get(k, 0) + 1
    if not n:
        return "text"
    best = max(KIND_ORDER, key=lambda k: (votes.get(k, 0), -KIND_ORDER.index(k)))
    return best if votes.get(best, 0) >= max(1, 0.6 * n) else "text"


def unit_hint(kind, values):
    """The unit most cells of a column are shown in: a bare number typed against it means that unit."""
    counts = {}
    for v in values[:400]:
        s = strip_ansi(v).strip()
        if kind == "size":
            m = RE_SIZE.match(s)
            if m:
                u = m.group(2).lower().rstrip("b").rstrip("i") or "b"
                counts[u] = counts.get(u, 0) + 1
        elif kind == "duration":
            secs = _dur(s)
            if secs is not None:
                u = "h" if secs >= 3600 else "m"
                counts[u] = counts.get(u, 0) + 1
    if not counts:
        return {"size": "m", "duration": "m"}.get(kind)
    return max(counts, key=counts.get)


def value(kind, text, hint=None, now=None):
    """``text`` as a comparable value of ``kind``, or None."""
    s = strip_ansi(text).strip()
    if s.lower() in EMPTY:
        return None
    try:
        if kind == "number":
            m = RE_MONEY.match(s)
            return _num(m.group(1)) if m else None
        if kind == "size":
            m = RE_SIZE.match(s)
            if m:
                u = m.group(2).lower()
                return _num(m.group(1)) * SIZE.get(u, SIZE.get(u.rstrip("b"), 1))
            if re.fullmatch(NUM, s):
                return _num(s) * SIZE.get(hint or "m", 1)
            return None
        if kind == "duration":
            if s == "∞":
                return float("inf")
            if re.fullmatch(NUM, s):
                return _num(s) * DUR.get(hint or "m", 60)
            return _dur(s)
        if kind == "rate":
            m = RE_RATE.match(s)
            if m:
                return _num(m.group(1)) * RATE[m.group(2).lower()]
            if re.fullmatch(NUM, s):
                return _num(s)
            return None
        if kind == "date":
            return _date(s, now)
        if kind == "ip":
            return int(ipaddress.ip_address(s))
        if kind == "mac":
            return s.lower().replace("-", ":")
        if kind == "bool":
            return BOOL.get(s.lower())
    except (ValueError, TypeError, OverflowError):
        return None
    return None


def fmt(kind, v):
    """A value worked out here (a sum, an average), shown the way the column shows its own."""
    if v is None:
        return "-"
    if kind == "size":
        n = float(v)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if abs(n) < 1024:
                return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
            n /= 1024
        return f"{n:.1f} PB"
    if kind == "duration":
        if v == float("inf"):
            return "∞"
        s = int(v)
        d, s = divmod(s, 86400)
        h, s = divmod(s, 3600)
        m, s = divmod(s, 60)
        out = (f"{d}d " if d else "") + (f"{h}h " if h or d else "") + f"{m}m"
        return out if (d or h or m) else f"{s}s"
    if kind == "rate":
        return f"{v / 1000:g}M" if v >= 1000 and v % 100 == 0 else f"{v:g}k"
    if kind == "date":
        return v.strftime("%Y-%m-%d %H:%M")
    if kind == "number":
        return f"{v:,.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"
    return str(v)


# ═════════════════════════════════════════════ tables

def norm(name):
    return re.sub(r"[^a-z0-9]", "", strip_ansi(name).lower())


ALIASES = {
    "who": ("who", "user", "code", "name", "login", "member", "plan", "device"),
    "user": ("user", "who", "code", "name", "login"),
    "code": ("code", "user", "who", "voucher"),
    "name": ("name", "who", "user", "plan", "device", "router"),
    "time": ("time", "uptime", "online", "duration", "left"),
    "uptime": ("uptime", "time", "online"),
    "online": ("online", "uptime", "time"),
    "data": ("data", "used", "total", "bytes", "down"),
    "used": ("used", "data", "total"),
    "bytes": ("bytes", "data", "used", "total"),
    "speed": ("speed", "rate", "limit", "maxlimit"),
    "rate": ("rate", "speed", "limit"),
    "limit": ("limit", "speed", "maxlimit"),
    "ip": ("ip", "address", "addr", "toaddress"),
    "address": ("address", "ip"),
    "addr": ("addr", "address", "ip"),
    "mac": ("mac", "macaddress", "device"),
    "price": ("price", "amount", "cost"),
    "amount": ("amount", "price", "total"),
    "state": ("state", "status"),
    "status": ("status", "state"),
    "checked": ("checked", "checkedby", "by", "radius"),
    "stock": ("instock", "stock"),
}


class Table:
    def __init__(self, headers, rows, title="", text=False):
        self.headers = [strip_ansi(h).strip() or f"col{i + 1}" for i, h in enumerate(headers)]
        width = len(self.headers)
        self.rows = [[strip_ansi(c) if c is not None else "" for c in list(r)[:width]] + [""] * (width - len(r))
                     for r in rows]
        self.title, self.text = title, text
        self._kinds, self._hints = {}, {}
        self.total = len(self.rows)
        self.notes = []
        self.kinds_override = {}
        self.agg = False

    def copy(self, rows=None, headers=None):
        t = Table.__new__(Table)
        t.headers = list(headers if headers is not None else self.headers)
        t.rows = rows if rows is not None else [list(r) for r in self.rows]
        t.title, t.text, t.total, t.notes = self.title, self.text, self.total, list(self.notes)
        t.agg = getattr(self, "agg", False)
        t._kinds, t._hints, t.kinds_override = ({}, {}, {}) if headers is not None else \
            (dict(self._kinds), dict(self._hints), dict(self.kinds_override))
        return t

    def kind(self, i):
        if i in self.kinds_override:
            return self.kinds_override[i]
        if i not in self._kinds:
            self._kinds[i] = column_kind([r[i] for r in self.rows])
        return self._kinds[i]

    def hint(self, i):
        if i not in self._hints:
            self._hints[i] = unit_hint(self.kind(i), [r[i] for r in self.rows])
        return self._hints[i]

    def col(self, name, need=True):
        """The column called (about) ``name``: exact, a known other name, the start of one, part of one."""
        n = norm(name)
        heads = [norm(h) for h in self.headers]
        if n in heads:
            return heads.index(n)
        for alt in ALIASES.get(n, ()):
            if alt in heads:
                return heads.index(alt)
        starts = [i for i, h in enumerate(heads) if h.startswith(n)] if n else []
        if len(starts) == 1:
            return starts[0]
        inside = [i for i, h in enumerate(heads) if n and n in h]
        if len(inside) == 1:
            return inside[0]
        if not need:
            return None
        many = starts or inside
        if many:
            raise QueryError(f"`{name}` could be {', '.join(self.headers[i] for i in many)} — which one?")
        raise QueryError(f"No column `{name}` here. The columns: {', '.join(self.headers)}.")

    def val(self, i, row):
        return value(self.kind(i), row[i], self.hint(i))


# ═════════════════════════════════════════════ words → tokens

OPS = (">=", "<=", "=>", "=<", "==", "!=", "<>", "!~", "^=", "$=", ">", "<", "=", "~", "(", ")", ",", "|")
OP_NAMES = {"=>": ">=", "=<": "<=", "==": "=", "<>": "!="}


def tokens(text):
    """[(kind, text, start, end)]: kind is 'op', 'str' (quoted) or 'word'."""
    out, i, n = [], 0, len(text)

    def op_at(j):
        o = next((o for o in OPS if text.startswith(o, j)), None)
        if o == "," and 0 < j < n - 1 and text[j - 1].isdigit() and text[j + 1].isdigit():
            return None                                   # 1,200
        return o
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "\"'":
            j, buf = i + 1, []
            while j < n and text[j] != ch:
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            if j >= n:
                raise QueryError("A quote is not closed.")
            out.append(("str", "".join(buf), i, j + 1))
            i = j + 1
            continue
        if ch == "/" and out and out[-1][0] == "word" and out[-1][1].lower() == "matches":   # matches /regex/
            j = text.find("/", i + 1)
            if j > i:
                out.append(("str", text[i + 1:j], i, j + 1))
                i = j + 1
                continue
        o = op_at(i)
        if o:
            out.append(("op", OP_NAMES.get(o, o), i, i + len(o)))
            i += len(o)
            continue
        j = i
        while j < n and not text[j].isspace() and text[j] not in "\"'" and not op_at(j):
            j += 1
        out.append(("word", text[i:j], i, j))
        i = j
    return out


def split_top(line, sep="|"):
    """``line`` cut at ``sep`` outside quotes."""
    parts, buf, q = [], [], None
    for ch in line:
        if q:
            buf.append(ch)
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            buf.append(ch)
        elif ch == sep:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def words_with_places(line):
    """Shell-like words (quotes kept together) and where each starts: [(word, start, quoted)]."""
    out, i, n = [], 0, len(line)
    while i < n:
        if line[i].isspace():
            i += 1
            continue
        start, buf, quoted = i, [], False
        while i < n and not line[i].isspace():
            ch = line[i]
            if ch in "\"'":
                quoted = True
                j = line.find(ch, i + 1)
                if j < 0:
                    raise QueryError("A quote is not closed.")
                buf.append(line[i + 1:j])
                i = j + 1
                continue
            buf.append(ch)
            i += 1
        out.append(("".join(buf), start, quoted))
    return out


# ═════════════════════════════════════════════ conditions

STAGES = {"where", "only", "with", "filter", "not", "except", "without", "sort", "order", "top", "first", "head",
          "last", "tail", "bottom", "limit", "show", "cols", "columns", "pick", "hide", "count", "sum", "total",
          "avg", "average", "mean", "min", "max", "stats", "group", "unique", "distinct", "find", "grep", "search",
          "csv", "json", "cards", "watch", "each", "do", "and"}
CONNECT = {"and", "or", "&&", "||"}
WORD_OPS = {"is": "=", "equals": "=", "eq": "=", "isnt": "!=", "ne": "!=", "contains": "~", "has": "~",
            "includes": "~", "like": "like", "gt": ">", "ge": ">=", "lt": "<", "le": "<=", "above": ">",
            "over": ">", "more": ">", "below": "<", "under": "<", "less": "<", "matches": "matches", "in": "in",
            "between": "between", "starts": "^=", "begins": "^=", "ends": "$="}
CMP_OPS = {"=", "!=", ">", ">=", "<", "<=", "~", "!~", "^=", "$=", "like", "matches", "in", "between", "empty",
           "!like", "!matches", "!in", "!between", "!empty", "!^=", "!$="}


class Cmp:
    def __init__(self, field, op, val=None, vals=None):
        self.field, self.op, self.val, self.vals = field, op, val, vals or []

    def __repr__(self):
        return f"Cmp({self.field!r} {self.op} {self.val!r}{self.vals or ''})"


class Bool:
    def __init__(self, kind, parts):
        self.kind, self.parts = kind, parts


class Cursor:
    def __init__(self, toks, src=""):
        self.t, self.i, self.src = toks, 0, src

    def peek(self, k=0):
        j = self.i + k
        return self.t[j][:2] if j < len(self.t) else (None, None)

    def rest(self):
        """The text from the cursor to the end, as typed."""
        return self.src[self.t[self.i][2]:].strip() if self.i < len(self.t) else ""

    def to_end(self):
        self.i = len(self.t)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def done(self):
        return self.i >= len(self.t)

    def word(self, k=0):
        kind, text = self.peek(k)
        return text.lower() if kind == "word" else None


def parse_cond(cur):
    left = _and(cur)
    parts = [left]
    while cur.word() in ("or", "||"):
        cur.take()
        parts.append(_and(cur))
    return parts[0] if len(parts) == 1 else Bool("or", parts)


def _and(cur):
    parts = [_not(cur)]
    while True:
        w = cur.word()
        if w in ("and", "&&") and not _stage_after_and(cur):
            cur.take()
            parts.append(_not(cur))
        else:
            break
    return parts[0] if len(parts) == 1 else Bool("and", parts)


def _stage_after_and(cur):
    """`… and sort data` — "and" joining two stages, not two conditions."""
    w = cur.word(1)
    return w in STAGES - {"not", "where", "only", "with", "and"}


def _not(cur):
    if cur.word() in ("not", "!"):
        cur.take()
        return Bool("not", [_not(cur)])
    if cur.peek() == ("op", "("):
        cur.take()
        c = parse_cond(cur)
        if cur.peek() != ("op", ")"):
            raise QueryError("A `(` is not closed with `)`.")
        cur.take()
        return c
    return _cmp(cur)


def _value_words(cur, stop_and=True):
    """The value of a comparison: one quoted string, or the words up to and/or/)/the next stage."""
    kind, text = cur.peek()
    if kind == "str":
        cur.take()
        return text
    out = []
    while not cur.done():
        kind, text = cur.peek()
        low = text.lower() if kind == "word" else None
        if kind == "op" and text in (")", ","):
            break
        if kind == "op":
            break
        if low in CONNECT and stop_and:
            break
        if low in STAGES and out:
            break
        if low in ("then", "else"):
            break
        out.append(text)
        cur.take()
    return " ".join(out)


def _op(cur):
    """The comparison at the cursor, in its short form ('>=', '~', '!in' …), or None."""
    kind, text = cur.peek()
    if kind == "op" and text in ("=", "!=", ">", ">=", "<", "<=", "~", "!~", "^=", "$="):
        cur.take()
        return text
    w = cur.word()
    if w is None:
        return None
    neg = False
    if w == "is" and cur.word(1) == "not":
        cur.take()
        cur.take()
        neg = True
        w = cur.word()
        if w in ("empty", "blank"):
            cur.take()
            return "!empty"
        return "!="
    if w in ("is", "isnt") and cur.word(1) in ("empty", "blank"):
        cur.take()
        cur.take()
        return "!empty" if w == "isnt" else "empty"
    if w in ("does", "doesnt", "doesn't") and cur.word(1) in ("not",) and cur.word(2) in ("contain", "have"):
        for _ in range(3):
            cur.take()
        return "!~"
    if w in ("doesnt", "doesn't") and cur.word(1) in ("contain", "have"):
        cur.take()
        cur.take()
        return "!~"
    if w == "not" and cur.word(1) in WORD_OPS:
        cur.take()
        neg = True
        w = cur.word()
    if w in WORD_OPS:
        cur.take()
        op = WORD_OPS[w]
        if op in ("^=", "$=") and cur.word() == "with":
            cur.take()
        if w in ("more", "less") and cur.word() == "than":
            cur.take()
        if w in ("is",) and cur.word() in WORD_OPS and WORD_OPS[cur.word()] not in ("=",):
            op = WORD_OPS[cur.take()[1].lower()]
            if cur.word() == "than":
                cur.take()
        if neg:
            op = {"=": "!=", "~": "!~"}.get(op, "!" + op)
        return op
    return None


def _cmp(cur):
    kind, text = cur.peek()
    if kind is None:
        raise QueryError("A condition is missing after `where`.")
    field = None
    if not (kind == "op" and text in ("=", "!=", ">", ">=", "<", "<=", "~", "!~", "^=", "$=")):
        if kind == "op":
            raise QueryError(f"`{text}` can't start a condition.")
        cur.take()
        field = text
        while True:                                  # "time left > 1h", "in stock > 0": a column of two words
            w = cur.word()
            if w is None or w in WORD_OPS or w in CONNECT or w in STAGES or \
                    w in ("not", "does", "doesnt", "doesn't", "isnt", "then", "else"):
                break
            nk, nt = cur.peek(1)
            if (nk == "op" and nt in ("=", "!=", ">", ">=", "<", "<=", "~", "!~", "^=", "$=")) or \
                    (nk == "word" and nt.lower() in WORD_OPS):
                field += " " + cur.take()[1]
            else:
                break
    op = _op(cur)
    if op is None:                                   # a bare word: any cell is that word (`where unused`)
        return Cmp(None, "any", field)
    base = op.lstrip("!")
    if base in ("empty",):
        return Cmp(field, op)
    if base == "in":
        vals = []
        if cur.peek() == ("op", "("):
            cur.take()
            while not cur.done() and cur.peek() != ("op", ")"):
                if cur.peek() == ("op", ","):
                    cur.take()
                    continue
                vals.append(_value_words(cur))
            cur.take()
        else:
            vals.append(_value_words(cur))
            while cur.peek() == ("op", ","):
                cur.take()
                vals.append(_value_words(cur))
        return Cmp(field, op, vals=[v for v in vals if v != ""])
    if base == "between":
        a = _value_words(cur)
        if cur.word() not in ("and", "to", "-", "&&"):
            raise QueryError("between A and B")
        cur.take()
        b = _value_words(cur)
        return Cmp(field, op, vals=[a, b])
    v = _value_words(cur)
    if v == "":
        raise QueryError(f"A value is missing after `{op.lstrip('!')}`" + (f" ({field})" if field else "") + ".")
    return Cmp(field, op, v)


# ── a condition against a table ──

def _cells_kind(t, i, raw):
    return t.kind(i)


def bind(t, c, notes):
    """A predicate for the rows of ``t``. Notes say how values were read ("data > 2.0 GB")."""
    if isinstance(c, Bool):
        fs = [bind(t, p, notes) for p in c.parts]
        if c.kind == "and":
            return lambda r: all(f(r) for f in fs)
        if c.kind == "or":
            return lambda r: any(f(r) for f in fs)
        return lambda r: not fs[0](r)
    if c.op == "any":
        w = str(c.val).lower()
        return lambda r: any(strip_ansi(x).strip().lower() == w for x in r)
    i = t.col(c.field) if c.field else _guess_col(t, c)
    kind = t.kind(i)
    op = c.op
    neg = op.startswith("!") and op not in ("!=", "!~")
    base = op[1:] if neg else op
    f = _pred(t, i, kind, base, c, notes)
    if not c.field and notes:
        notes[-1] += f" ({t.headers[i]}: the column that fits)"
    return (lambda r: not f(r)) if neg else f


def _guess_col(t, c):
    raw = c.val if c.val is not None else (c.vals[0] if c.vals else "")
    ks = kinds_of(raw)
    numeric = [i for i in range(len(t.headers)) if t.kind(i) in ("number", "size", "duration", "rate", "date", "ip")]
    for k in ("size", "duration", "rate", "date", "ip"):
        if k in ks:
            hit = [i for i in numeric if t.kind(i) == k]
            if hit:
                return hit[0]
    if re.fullmatch(NUM, str(raw).strip()) or "number" in ks:
        hit = [i for i in numeric if t.kind(i) == "number"] or numeric
        if hit:
            return hit[0]
    texts = [i for i in range(len(t.headers)) if t.kind(i) == "text"]
    if texts and c.op in ("=", "!=", "~", "!~", "^=", "$=", "like"):
        return texts[0]
    raise QueryError(f"Which column? The columns: {', '.join(t.headers)} — e.g. `where {t.headers[-1]} "
                     f"{c.op} {raw}`.")


def _like(pattern):
    return re.compile("^" + ".*".join(re.escape(p) for p in pattern.lower().split("*")) + "$")


def _pred(t, i, kind, op, c, notes):
    num_kind = kind in ("number", "size", "duration", "rate", "date", "ip")
    label = t.headers[i]
    if op == "empty":
        notes.append(f"{label} is empty")
        return lambda r: strip_ansi(r[i]).strip().lower() in EMPTY
    if op in ("~", "!~"):
        w = str(c.val).lower()
        notes.append(f"{label} {'contains' if op == '~' else 'does not contain'} {c.val!r}")
        if op == "~":
            return lambda r: w in strip_ansi(r[i]).lower()
        return lambda r: w not in strip_ansi(r[i]).lower()
    if op in ("^=", "$="):
        w = str(c.val).lower()
        notes.append(f"{label} {'starts' if op == '^=' else 'ends'} with {c.val!r}")
        if op == "^=":
            return lambda r: strip_ansi(r[i]).strip().lower().startswith(w)
        return lambda r: strip_ansi(r[i]).strip().lower().endswith(w)
    if op == "like":
        rx = _like(str(c.val))
        notes.append(f"{label} like {c.val!r}")
        return lambda r: bool(rx.match(strip_ansi(r[i]).strip().lower()))
    if op == "matches":
        try:
            rx = re.compile(str(c.val), re.I)
        except re.error as e:
            raise QueryError(f"That pattern doesn't work: {e}")
        notes.append(f"{label} matches /{c.val}/")
        return lambda r: bool(rx.search(strip_ansi(r[i])))
    if op == "in":
        nets, values, texts, ranges = [], [], [], []
        for v in c.vals:
            if kind == "ip" and "/" in v:
                try:
                    nets.append(ipaddress.ip_network(v.strip(), strict=False))
                    continue
                except ValueError:
                    pass
            if ".." in v and num_kind:
                a, b = v.split("..", 1)
                va, vb = value(kind, a, t.hint(i)), value(kind, b, t.hint(i))
                if va is not None and vb is not None:
                    ranges.append((va, vb))
                    continue
            vv = value(kind, v, t.hint(i)) if num_kind else None
            if vv is not None:
                values.append(vv)
            else:
                texts.append(v.strip().lower())
        notes.append(f"{label} in {', '.join(c.vals)}")

        def f(r):
            cell = strip_ansi(r[i]).strip()
            if nets:
                try:
                    a = ipaddress.ip_address(cell)
                    if any(a in n for n in nets):
                        return True
                except ValueError:
                    pass
            if values or ranges:
                cv = t.val(i, r)
                if cv is not None and (cv in values or any(lo <= cv <= hi for lo, hi in ranges)):
                    return True
            return cell.lower() in texts
        return f
    if op == "between":
        a, b = (value(kind, v, t.hint(i)) for v in c.vals) if num_kind else (None, None)
        if a is None or b is None:
            lo, hi = sorted(v.lower() for v in c.vals)
            notes.append(f"{label} between {c.vals[0]} and {c.vals[1]}")
            return lambda r: lo <= strip_ansi(r[i]).strip().lower() <= hi
        lo, hi = min(a, b), max(a, b)
        notes.append(f"{label} between {fmt(kind, lo) if kind != 'ip' else c.vals[0]} and "
                     f"{fmt(kind, hi) if kind != 'ip' else c.vals[1]}")

        def fb(r):
            cv = t.val(i, r)
            return cv is not None and lo <= cv <= hi
        return fb
    # = != > >= < <=
    want = value(kind, c.val, t.hint(i)) if num_kind or kind in ("bool", "mac") else None
    cmp = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b,
           ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}[op]
    if want is not None:
        shown = c.val if kind in ("ip", "mac", "bool") else fmt(kind, want)
        if kind == "date" and isinstance(want, datetime) and want.hour == want.minute == 0 and op in (">", "<="):
            pass
        notes.append(f"{label} {op} {shown}")

        def fn(r):
            cv = t.val(i, r)
            if cv is None:
                return op == "!="
            try:
                return cmp(cv, want)
            except TypeError:
                return False
        return fn
    if num_kind and op in (">", ">=", "<", "<="):
        raise QueryError(f"`{c.val}` is not a {kind} — {label} holds values like {_example(t, i)}.")
    w = str(c.val).strip().lower()
    if op in ("=", "!=") and "*" in w:
        rx = _like(w)
        notes.append(f"{label} {'like' if op == '=' else 'not like'} {c.val!r}")
        return (lambda r: bool(rx.match(strip_ansi(r[i]).strip().lower()))) if op == "=" else \
            (lambda r: not rx.match(strip_ansi(r[i]).strip().lower()))
    notes.append(f"{label} {op} {c.val!r}")
    return lambda r: cmp(strip_ansi(r[i]).strip().lower(), w)


def _example(t, i):
    for r in t.rows:
        if strip_ansi(r[i]).strip().lower() not in EMPTY:
            return f"{strip_ansi(r[i]).strip()!r}"
    return "nothing yet"


# ═════════════════════════════════════════════ stages

class Stage:
    def __init__(self, kind, **kw):
        self.kind = kind
        self.__dict__.update(kw)

    def __repr__(self):
        return f"Stage({self.kind}, {', '.join(f'{k}={v!r}' for k, v in self.__dict__.items() if k != 'kind')})"


def _cols(cur):
    names = []
    while not cur.done():
        kind, text = cur.peek()
        low = text.lower() if kind == "word" else None
        if kind == "op" and text == ",":
            cur.take()
            continue
        if kind == "op" or (low in STAGES and names) or low in ("then", "else", "desc", "asc", "by"):
            break
        names.append(text)
        cur.take()
    return names


def _int(cur, default=None):
    kind, text = cur.peek()
    if kind == "word" and re.fullmatch(r"\d+", text):
        cur.take()
        return int(text)
    return default


def parse_stages(text, verbs=()):
    """'where data > 2GB sort data desc top 10' → [Stage, …]."""
    cur = Cursor(tokens(text), text)
    out = []
    while not cur.done():
        kind, text_ = cur.peek()
        if kind == "op" and text_ == "|":
            cur.take()
            continue
        if kind == "op" and text_ in ("=", "!=", ">", ">=", "<", "<=", "~", "!~", "^=", "$="):
            out.append(Stage("where", cond=parse_cond(cur)))             # `plan list > 1.5`
            continue
        w = cur.word()
        if w is None:
            raise QueryError(f"`{text_}`: I don't know what to do with this. Try `where …`, `sort …`, `top 10`.")
        cur.take()
        if w == "and" and cur.word() in STAGES - {"not", "where", "only", "with", "and"}:
            continue                                     # "… and sort data"
        if w in ("where", "only", "with", "filter", "and"):
            out.append(Stage("where", cond=parse_cond(cur)))
        elif w in ("not", "except", "without"):
            out.append(Stage("where", cond=Bool("not", [parse_cond(cur)])))
        elif w in ("sort", "order"):
            if cur.word() == "by":
                cur.take()
            keys = []
            while not cur.done():
                kind2, t2 = cur.peek()
                if kind2 == "op" and t2 == ",":
                    cur.take()
                    continue
                low = t2.lower() if kind2 == "word" else None
                if low in STAGES or kind2 == "op":
                    break
                cur.take()
                desc = t2.startswith("-")
                name = t2.lstrip("-+")
                if cur.word() in ("desc", "down", "biggest", "highest", "newest", "most", "↓"):
                    cur.take()
                    desc = True
                elif cur.word() in ("asc", "up", "smallest", "lowest", "oldest", "least", "↑"):
                    cur.take()
                    desc = False
                keys.append((name, desc))
            if not keys:
                raise QueryError("sort COLUMN [desc] — e.g. `sort data desc`.")
            out.append(Stage("sort", keys=keys))
        elif w in ("top", "first", "head", "limit", "last", "tail", "bottom"):
            n = _int(cur, 10)
            by = None
            if cur.word() == "by":
                cur.take()
                kind2, t2 = cur.take()
                by = t2
            out.append(Stage("take", n=n, end=w in ("last", "tail"), by=by, desc=w != "bottom"))
        elif w in ("show", "cols", "columns", "pick"):
            out.append(Stage("show", names=_cols(cur)))
        elif w == "hide":
            out.append(Stage("hide", names=_cols(cur)))
        elif w == "count":
            by = None
            if cur.word() == "by":
                cur.take()
                by = _cols(cur)
            st = Stage("count", by=by)
            out.append(st)
            if cur.peek()[0] == "op" and cur.peek()[1] in ("=", "!=", ">", ">=", "<", "<="):   # count > 40
                op = cur.take()[1]
                v = _value_words(cur)
                out.append(Stage("where", cond=Cmp("count", op, v)))
        elif w in ("sum", "total", "avg", "average", "mean", "min", "max", "stats"):
            fn = {"total": "sum", "average": "avg", "mean": "avg"}.get(w, w)
            by = None
            names = _cols(cur)
            if cur.word() == "by":
                cur.take()
                by = _cols(cur)
            out.append(Stage("agg", fn=fn, names=names, by=by))
        elif w == "group":
            if cur.word() == "by":
                cur.take()
            out.append(Stage("group", by=_cols(cur)))
        elif w in ("unique", "distinct"):
            out.append(Stage("unique", names=_cols(cur)))
        elif w in ("find", "grep", "search"):
            kind2, t2 = cur.peek()
            if kind2 == "str":
                cur.take()
                found = t2
            else:
                start = cur.i
                while not cur.done():
                    kind3, t3 = cur.peek()
                    if (kind3 == "word" and t3.lower() in STAGES and cur.i > start) or (kind3, t3) == ("op", "|"):
                        break
                    cur.take()
                found = cur.src[cur.t[start][2]:cur.t[cur.i - 1][3]] if cur.i > start else ""
            if not found:
                raise QueryError("find TEXT — e.g. `find jallow`.")
            out.append(Stage("find", text=found))
        elif w in ("csv", "json", "cards"):
            out.append(Stage("format", fmt=w))
        elif w == "watch":
            secs = 5
            kind2, t2 = cur.peek()
            if kind2 == "word":
                d = _dur(t2) if not re.fullmatch(r"\d+", t2) else int(t2)
                if d:
                    cur.take()
                    secs = max(2, min(3600, int(d)))
            out.append(Stage("watch", secs=secs))
        elif w in ("each", "do"):
            rest = cur.rest()
            cur.to_end()
            if not rest:
                raise QueryError("each COMMAND — e.g. `each session kick {ip}`.")
            out.append(Stage("each", line=rest))
        elif w in verbs:
            out.append(Stage("each", line=verbs[w], verb=w))
        else:
            near = sorted(s for s in STAGES | set(verbs) if s[:2] == w[:2])
            raise QueryError(f"`{w}`: not a word I know here." + (f" Did you mean {', '.join(near)}?" if near else
                             " Try where, sort, top, show, count, sum, find."))
    return out


def run_stages(t, stages, now=None):
    """The stages that shape a table (not each/watch/format) → the new table."""
    for st in stages:
        if st.kind == "where":
            notes = []
            f = bind(t, st.cond, notes)
            if st.cond.__class__ is Bool and st.cond.kind == "not":
                notes = ["not (" + " and ".join(notes) + ")"]
            rows = [r for r in t.rows if f(r)]
            t = t.copy(rows)
            t.notes.append(" and ".join(notes))
        elif st.kind == "sort":
            for name, desc in reversed(st.keys):
                i = t.col(name)
                t = t.copy(_sorted(t, i, desc))
                t.notes.append(f"sorted by {t.headers[i]} {'↓' if desc else '↑'}")
        elif st.kind == "take":
            rows = t.rows
            if st.by:
                i = t.col(st.by)
                rows = _sorted(t, i, st.desc)
            rows = rows[-st.n:] if st.end else rows[:st.n]
            t = t.copy(rows)
            t.notes.append(("last " if st.end else ("bottom " if st.by and not st.desc else "top ")) + str(st.n)
                           + (f" by {t.headers[t.col(st.by)]}" if st.by else ""))
        elif st.kind == "show":
            idx = [t.col(n) for n in st.names] if st.names else list(range(len(t.headers)))
            t = _project(t, idx)
        elif st.kind == "hide":
            drop = {t.col(n) for n in st.names}
            t = _project(t, [i for i in range(len(t.headers)) if i not in drop])
        elif st.kind == "find":
            w = st.text.lower()
            t = t.copy([r for r in t.rows if any(w in strip_ansi(c).lower() for c in r)])
            t.notes.append(f"with {st.text!r}")
        elif st.kind == "unique":
            idx = [t.col(n) for n in st.names] if st.names else list(range(len(t.headers)))
            seen, rows = set(), []
            for r in t.rows:
                k = tuple(strip_ansi(r[i]).strip().lower() for i in idx)
                if k not in seen:
                    seen.add(k)
                    rows.append([r[i] for i in idx])
            t2 = t.copy(rows, [t.headers[i] for i in idx])
            t2.notes.append("each once")
            t = t2
        elif st.kind == "count":
            t = _count(t, st.by)
        elif st.kind == "group":
            t = _group(t, st.by)
        elif st.kind == "agg":
            t = _agg(t, st.fn, st.names, st.by)
    return t


def _sorted(t, i, desc):
    kind = t.kind(i)
    num = kind in ("number", "size", "duration", "rate", "date", "ip")

    def key(r):
        v = t.val(i, r) if num else strip_ansi(r[i]).strip().lower()
        if v is None or v == "":
            return (1, 0) if not desc else (0, 0)
        if kind == "date":
            v = v.timestamp()
        return (0, v) if not desc else (1, v)
    rows = sorted(t.rows, key=key, reverse=desc)
    return rows


def _project(t, idx):
    t2 = t.copy([[r[i] for i in idx] for r in t.rows], [t.headers[i] for i in idx])
    t2.kinds_override = {n: t.kind(i) for n, i in enumerate(idx)}
    t2._hints = {n: t.hint(i) for n, i in enumerate(idx)}
    return t2


def _keyed(t, by):
    idx = [t.col(n) for n in by]
    groups = {}
    for r in t.rows:
        k = tuple(strip_ansi(r[i]).strip() for i in idx)
        groups.setdefault(k, []).append(r)
    return idx, groups


def _count(t, by):
    if not by:
        t2 = Table(["count"], [[str(len(t.rows))]])
        t2.total, t2.notes, t2.agg = t.total, t.notes + ["counted"], True
        t2.kinds_override = {0: "number"}
        return t2
    idx, groups = _keyed(t, by)
    rows = sorted(([*k, str(len(v))] for k, v in groups.items()), key=lambda r: -int(r[-1]))
    t2 = Table([t.headers[i] for i in idx] + ["count"], rows)
    t2.kinds_override = {len(idx): "number"}
    t2.total, t2.notes, t2.agg = t.total, t.notes + [f"counted by {', '.join(t.headers[i] for i in idx)}"], True
    return t2


def _numeric_cols(t, skip=()):
    return [i for i in range(len(t.headers)) if i not in skip and t.kind(i) in ("number", "size", "duration", "rate")]


def _agg_of(t, i, rows, fn):
    vals = [v for v in (t.val(i, r) for r in rows) if v is not None and v != float("inf")]
    if not vals:
        return None
    return {"sum": sum(vals), "avg": sum(vals) / len(vals), "min": min(vals), "max": max(vals)}[fn]


def _group(t, by):
    if not by:
        raise QueryError("group by COLUMN — e.g. `group by plan`.")
    idx, groups = _keyed(t, by)
    nums = _numeric_cols(t, skip=idx)
    heads = [t.headers[i] for i in idx] + ["count"] + [f"{t.headers[i]} (sum)" for i in nums]
    rows = []
    for k, rs in groups.items():
        rows.append([*k, str(len(rs))] + [fmt(t.kind(i), _agg_of(t, i, rs, "sum")) for i in nums])
    rows.sort(key=lambda r: -int(r[len(idx)]))
    t2 = Table(heads, rows)
    t2.kinds_override = {len(idx): "number", **{len(idx) + 1 + n: t.kind(i) for n, i in enumerate(nums)}}
    t2.total, t2.notes, t2.agg = t.total, t.notes + [f"grouped by {', '.join(t.headers[i] for i in idx)}"], True
    return t2


def _agg(t, fn, names, by):
    if names:
        cols = [t.col(n) for n in names]
    else:
        cols = _numeric_cols(t)
        if not cols:
            raise QueryError(f"{fn} of which column? The columns: {', '.join(t.headers)}.")
    for i in cols:
        if t.kind(i) not in ("number", "size", "duration", "rate", "date"):
            raise QueryError(f"{t.headers[i]} holds words, not numbers — try `count by {t.headers[i]}`.")
    fns = ("sum", "avg", "min", "max") if fn == "stats" else (fn,)
    if by:
        idx, groups = _keyed(t, by)
        heads = [t.headers[i] for i in idx] + ["count"] + [f"{t.headers[i]} ({f})" for i in cols for f in fns]
        rows = [[*k, str(len(rs))] + [fmt(t.kind(i), _agg_of(t, i, rs, f)) for i in cols for f in fns]
                for k, rs in groups.items()]
        rows.sort(key=lambda r: -int(r[len(idx)]))
        t2 = Table(heads, rows)
        t2.kinds_override = {len(idx): "number", **{len(idx) + 1 + n: t.kind(i)
                                                  for n, (i, _f) in enumerate((i, f) for i in cols for f in fns)}}
        t2.total, t2.notes, t2.agg = t.total, t.notes + [f"{fn} by {', '.join(t.headers[i] for i in idx)}"], True
        return t2
    heads, row, kinds = ["rows"], [str(len(t.rows))], {0: "number"}
    for i in cols:
        for f in fns:
            heads.append(f"{f} {t.headers[i]}")
            row.append(fmt(t.kind(i), _agg_of(t, i, t.rows, f)))
            kinds[len(heads) - 1] = t.kind(i)
    t2 = Table(heads, [row])
    t2.kinds_override = kinds
    t2.total, t2.notes, t2.agg = t.total, t.notes + [fn], True
    return t2


# ═════════════════════════════════════════════ printing

def show(t, how="table", out=None):
    out = out or sys.stdout
    if how == "csv":
        import csv
        w = csv.writer(out)
        w.writerow(t.headers)
        for r in t.rows:
            w.writerow([strip_ansi(c) for c in r])
        return
    if how == "json":
        keys = [norm(h) or f"col{i}" for i, h in enumerate(t.headers)]
        print(json.dumps([dict(zip(keys, (strip_ansi(c) for c in r))) for r in t.rows], indent=2,
                         ensure_ascii=False), file=out)
        return
    if how == "cards":
        wide = max((len(h) for h in t.headers), default=4)
        for n, r in enumerate(t.rows, 1):
            print(f"  {B}#{n}{X}", file=out)
            for h, c in zip(t.headers, r):
                print(f"    {D}{h:<{wide}}{X}  {c}", file=out)
        if not t.rows:
            print(f"  {D}(none){X}", file=out)
        return
    rows = [[("" if c is None else str(c)) for c in r] for r in t.rows]
    w = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(t.headers)]
    print(D + "  ".join(h.upper().ljust(w[i]) for i, h in enumerate(t.headers)) + X, file=out)
    for r in rows:
        print("  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip(), file=out)
    if not rows:
        print(D + "(none)" + X, file=out)


def summary(t):
    bits = [n for n in t.notes if n]
    if not bits:
        return ""
    if getattr(t, "agg", False):
        shown = f"from {t.total} row{'s' if t.total != 1 else ''}"
    else:
        shown = f"{len(t.rows)} of {t.total}"
    return "  " + D + " · ".join([shown] + bits) + X


def said(results):
    """A question's answer in a few words (a rule's log): "count 8", "3 rows", "3 done"."""
    if not results:
        return ""
    if isinstance(results, list) and len(results) == 2 and all(isinstance(x, int) for x in results):
        return f"{results[0]} done" + (f", {results[1]} failed" if results[1] else "")
    t = results[0]
    if not isinstance(t, Table):
        return ""
    if len(t.rows) == 1 and len(t.headers) <= 6 and getattr(t, "agg", False):
        return " · ".join(f"{h} {v}" for h, v in zip(t.headers, t.rows[0]))
    return f"{len(t.rows)} row{'s' if len(t.rows) != 1 else ''}" + (f" of {t.total}" if t.total != len(t.rows) else "")


# ═════════════════════════════════════════════ a line: statements, pipelines

FREE_TEXT = {"help", "ai", "sos", "linux", "root", "ros", "git", "print", "passwd", "lab", "q"}
INLINE = {"where", "sort", "order", "top", "first", "last", "head", "tail", "limit", "bottom", "show", "hide", "cols",
          "columns", "pick", "count", "sum", "total", "avg", "average", "mean", "min", "max", "stats", "group",
          "unique", "distinct", "find", "grep", "search", "csv", "json", "cards", "watch", "each", "do"}
STATEMENTS = ("if", "every", "save", "views", "forget", "let", "vars", "say", "echo", "alert", "rules", "rule",
              "explain")
RULE_SOURCES_OK = {"list", "show", "status", "active", "hosts", "users", "leases", "queues", "log", "versions",
                   "events", "check", "info", "report"}
RULE_ACTIONS_OK = {"session", "voucher", "router", "fw", "tplink", "say", "echo", "alert"}


def rule_may(args):
    """What a rule may do by itself: log people out, switch vouchers and router users off and on, block an address."""
    w = [str(a).lower() for a in args]
    if not w:
        return False
    if w[0] in ("say", "echo", "alert"):
        return True
    if w[:2] in (["session", "kick"], ["voucher", "disable"], ["voucher", "enable"], ["fw", "block"], ["fw", "unblock"],
                 ["tplink", "reboot"], ["tplink", "refresh"], ["tplink", "wifi"]):
        return True
    return len(w) >= 3 and w[0] == "router" and w[2] in ("kick", "disable", "enable")
INTERACTIVE = {"shell", "menu", "top", "setup", "root", "linux", "ros", "mikrotik", "console", "lab"}


def verbs_for(cmd_words):
    """The actions a list knows: `session list where … | kick`."""
    w = [x.lower() for x in cmd_words]
    if w[:2] == ["session", "list"] or w[:1] == ["session"] and len(w) == 1:
        return {"kick": "session kick {ip}"}
    if w[:2] == ["voucher", "list"]:
        return {"disable": "voucher disable {code}", "enable": "voucher enable {code}"}
    if w[:2] == ["tplink", "list"] or w == ["tplink"]:
        return {"reboot": "tplink reboot {mac}", "refresh": "tplink refresh {mac}", "reach": "tplink reach {mac}"}
    if len(w) >= 3 and w[0] == "router":
        name = shlex.quote(cmd_words[1])
        what = w[2]
        if what == "active":
            return {"kick": f"router {name} kick {{ip}}"}
        if what == "hosts":
            return {"kick": f"router {name} kick {{mac}}"}
        if what == "users":
            return {"disable": f"router {name} disable {{name}}", "enable": f"router {name} enable {{name}}"}
    return {}


class Session:
    """One terminal: its variables and how it runs a command (the shell's own rules for the web)."""

    def __init__(self, runner, known, user="", interactive=True, rule=None, ask=None, out=None, subs=None,
                 choices=None, takes=None, allow_act=False):
        self.runner = runner                  # runner(args) runs one ehs command (prints)
        self.known = set(known)               # the command names
        self.subs = subs or {}                # {command: its sub-commands} — `voucher show` is not `show`
        self.choices = choices or {}          # {command: the words its arguments may be} — `net router X top`
        self.takes = set(takes or ())         # the commands that take words of their own (`security tail`)
        self.allow_act = allow_act            # not asked (ehs q --yes): act anyway
        self.user = user or ""
        self.interactive = interactive
        self.rule = rule                      # the rule being run (no questions, limits)
        self.ask = ask or input
        self.out = out
        self.vars = {}
        self.headers = {}                     # the last columns seen per command (Tab completes them)

    # ── when is a line a question? ──
    def is_query(self, line):
        """Does this line need this module (statements, pipes, where …), or is it a plain command?"""
        s = line.strip()
        if s[:4].lower() == "ehs ":
            s = s[4:].strip()
        if not s:
            return False
        try:
            first = words_with_places(s)
        except QueryError:
            return False
        if not first:
            return False
        head = first[0][0].lower()
        if head in STATEMENTS or head.startswith("@") or (head in self.saved() and head not in self.known):
            return True
        if "$" in s and self.vars and re.search(r"\$\w+", s):
            return True
        if head in FREE_TEXT:
            return len(split_top(s)) > 1
        if len(split_top(s)) > 1:
            return True
        return self._stage_start(first) is not None

    def _stage_start(self, words):
        """Where the question starts in a command's words (`session list where …` → 2), or None."""
        if not words:
            return None
        cmd0 = words[0][0].lower()
        for n, (w, _start, quoted) in enumerate(words):
            if n == 0 or quoted:
                continue
            low = w.lower()
            if n == 1 and (low in self.subs.get(cmd0, ()) or (cmd0 in self.takes and low != "where")):
                continue                                  # `voucher show CODE`, `net top`, `security tail`: its own word
            if n >= 2 and low in self.choices.get(cmd0, ()):
                continue                                  # `net router Shop top`: one of its own choices
            prev = words[n - 1][0]
            if prev.startswith("--") and "=" not in prev and not words[n - 1][2]:
                continue                                  # an option's value: --name first
            if low in INLINE:
                return n
            if re.match(r"^(>=|<=|=>|=<|==|!=|<>|>|<|=|~|!~|\^=|\$=)", w):
                return n
        return None

    # ── saved views ──
    def _store(self, name):
        from django.conf import settings
        d = settings.DATA_DIR / "term"
        d.mkdir(parents=True, exist_ok=True)
        return d / name

    def saved(self):
        try:
            data = json.loads(self._store("views.json").read_text())
        except (OSError, ValueError):
            data = {}
        return data.get(self.user or "console", {})

    def _save_views(self, views):
        p = self._store("views.json")
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            data = {}
        data[self.user or "console"] = views
        p.write_text(json.dumps(data, indent=1))

    # ── running ──
    def run(self, line, depth=0):
        """Run one line (a statement, a question or a plain command)."""
        if depth > 6:
            raise QueryError("That goes round in circles (a saved view that calls itself?).")
        line = self._vars(line.strip())
        if line[:4].lower() == "ehs ":
            line = line[4:].strip()
        if not line:
            return None
        words = words_with_places(line)
        head = words[0][0].lower()
        rest = line[words[1][1]:].strip() if len(words) > 1 else ""
        if head == "explain":
            return self.explain(rest)
        if head == "if":
            return self._if(rest, depth)
        if head == "every":
            return self._every(rest)
        if head == "save":
            return self._save(rest)
        if head == "views":
            return self._views()
        if head == "forget":
            return self._forget(rest)
        if head == "let":
            return self._let(rest)
        if head == "vars":
            for k, v in sorted(self.vars.items()):
                self.p(f"  {G}${k}{X} = {v}")
            if not self.vars:
                self.p(f"  {D}No variables yet: let big = 2GB{X}")
            return None
        if head in ("say", "echo"):
            self.p("  " + self._text(rest))
            return None
        if head == "alert":
            return self._alert(rest)
        if head in ("rules", "rule"):
            return self._rules(rest if head == "rule" else "list")
        view = head[1:] if head.startswith("@") else head
        views = self.saved()
        if view in views and (head.startswith("@") or view not in self.known):
            more = line[len(words[0][0]):].strip()
            joined = views[view] + ((" | " + more.lstrip("|").strip()) if more else "")
            return self.run(joined, depth + 1)
        return self.pipeline(line)

    def p(self, text=""):
        print(text, file=self.out or sys.stdout)

    def _vars(self, line):
        if not self.vars or "$" not in line:
            return line

        def sub(m):
            name = m.group(1)
            return self.vars.get(name, m.group(0))
        return re.sub(r"\$(\w+)", sub, line)

    @staticmethod
    def _text(s):
        s = s.strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
            s = s[1:-1]
        return s

    # ── the pipeline ──
    def split(self, line):
        """(command words, stage text, verbs)"""
        parts = split_top(line, "|")
        first = parts[0]
        words = words_with_places(first)
        n = self._stage_start(words) if words and words[0][0].lower() not in FREE_TEXT else None
        if n is None:
            cmd = [w for w, _, _ in words]
            inline = ""
        else:
            cmd = [w for w, _, _ in words[:n]]
            inline = first[words[n][1]:]
        stages = " | ".join(x.strip() for x in [inline] + parts[1:] if x.strip())
        return cmd, stages, verbs_for(cmd)

    def table_of(self, cmd):
        """Run the command and catch what it shows: [Table]."""
        if not cmd:
            raise QueryError("Which list? e.g. `session list where data > 1GB`.")
        if cmd[0].lower() == "ehs":
            cmd = cmd[1:]
        if self.rule is not None:
            ok = len(cmd) == 1 or (len(cmd) > 1 and cmd[-1].lower() in RULE_SOURCES_OK) or \
                (len(cmd) > 2 and cmd[0].lower() == "router" and cmd[2].lower() in RULE_SOURCES_OK)
            if cmd[0].lower() in INTERACTIVE or not ok:
                raise QueryError(f"A rule only reads lists (list, show, status, active…): `{' '.join(cmd)}` is not one.")
        with capture() as (tables, buf):
            self.runner(cmd)
        if tables:
            return [Table(h, r) for r, h in tables]
        lines = [strip_ansi(x).rstrip() for x in buf.getvalue().splitlines()]
        lines = [x for x in lines if x.strip()]
        return [Table(["line"], [[x.strip()] for x in lines], text=True)]

    def pipeline(self, line, quiet=False):
        cmd, stage_text, verbs = self.split(line)
        if not stage_text:
            if self.rule is not None and not rule_may(cmd):
                raise QueryError(f"A rule can't run `{' '.join(cmd)}` — it may log people out, switch vouchers or "
                                 "router users off and on, block an address, say and alert.")
            self.runner(cmd)
            return None
        stages = parse_stages(stage_text, verbs)
        tail = [s for s in stages if s.kind in ("each", "watch", "format")]
        body = [s for s in stages if s.kind not in ("each", "watch", "format")]
        watch = next((s for s in tail if s.kind == "watch"), None)
        each = next((s for s in tail if s.kind == "each"), None)
        how = next((s.fmt for s in tail if s.kind == "format"), "table")
        if watch:
            if each:
                raise QueryError("watch and each don't go together — `every 5m …` makes a rule that acts.")
            if self.rule is not None:
                raise QueryError("A rule can't watch: it already runs again by itself.")
            return self._watch(cmd, body, how, watch.secs)
        tables = self.table_of(cmd)
        results = self._shape(tables, body)
        key = " ".join(cmd[:2]).lower()
        if tables:
            self.headers[key] = tables[0].headers
        if each:
            return self._each(results, each, cmd)
        if not quiet:
            for n, t in enumerate(results):
                if n:
                    self.p()
                show(t, how, out=self.out)
                if how == "table":
                    s = summary(t)
                    if s:
                        self.p(s)
        return results

    def _shape(self, tables, body):
        results, errors = [], []
        for t in tables:
            try:
                results.append(run_stages(t, body))
            except QueryError as e:
                errors.append(e)
        if not results:
            raise errors[0]
        return results

    def _watch(self, cmd, body, how, secs):
        out = self.out or sys.stdout
        try:
            while True:
                tables = self.table_of(cmd)
                results = self._shape(tables, body)
                print("\033[H\033[2J", end="", file=out)
                print(f"  {G}{' '.join(cmd)}{X}  {D}every {secs} s · {datetime.now():%H:%M:%S} · Ctrl+C stops{X}\n",
                      file=out)
                for t in results:
                    show(t, how, out=out)
                    s = summary(t)
                    if s and how == "table":
                        print(s, file=out)
                out.flush()
                time.sleep(secs)
        except KeyboardInterrupt:
            print(f"\n  {D}stopped watching{X}", file=out)
        return None

    def _each(self, results, each, cmd):
        rows, t = [], None
        for t0 in results:
            t = t0
            rows += [(t0, r) for r in t0.rows]
        limit = RULE_EACH if self.rule is not None else MAX_EACH
        if not rows:
            self.p(f"  {D}Nothing matches — nothing to do.{X}" + (("  " + summary(t).strip()) if t else ""))
            return []
        lines = [fill(each.line, t0, r) for t0, r in rows]
        heads = {shlex.split(x)[0].lower() for x in lines if x.strip()}
        bad = [h for h in heads if h not in self.known and h not in ("say", "echo", "alert")]
        if bad:
            raise QueryError(f"`{bad[0]}` is not a command. After each comes a command, e.g. `each session kick {{ip}}`.")
        if heads & INTERACTIVE:
            raise QueryError(f"`each` can't run {', '.join(sorted(heads & INTERACTIVE))}: it waits for typing.")
        if self.rule is not None:
            bad = [x for x in lines if not rule_may(shlex.split(x))]
            if bad:
                raise QueryError(f"A rule can't run `{bad[0]}` on each row — it may log people out (kick), switch "
                                 "vouchers or router users off and on, block an address, say and alert.")
        if not self.interactive and self.rule is None and not self.allow_act:
            raise QueryError(f"This would run {len(lines)} command(s) — add --yes to do it without being asked.")
        if len(lines) > limit:
            self.p(f"  {Y}{len(lines)} rows — only the first {limit} are done.{X}")
            lines = lines[:limit]
        if self.interactive and self.rule is None:
            self.p(f"  {B}This runs {len(lines)} command{'s' if len(lines) != 1 else ''}:{X}")
            for x in lines[:8]:
                self.p(f"    {x}")
            if len(lines) > 8:
                self.p(f"    {D}… and {len(lines) - 8} more{X}")
            try:
                ans = self.ask("  Go ahead? (yes/no) ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = ""
            if ans not in ("y", "yes"):
                self.p(f"  {D}Nothing was done.{X}")
                return []
        done = failed = 0
        for x in lines:
            self.p(f"  {D}→ {x}{X}")
            try:
                self.run(x, depth=1) if x.split()[0].lower() in ("say", "echo", "alert") else self.runner(shlex.split(x))
                done += 1
            except Exception as e:                    # noqa: BLE001 — one row failing must not stop the rest
                failed += 1
                self.p(f"    {R}{e}{X}")
        self.p(f"  {G}{done} done{X}" + (f", {R}{failed} failed{X}" if failed else ""))
        return [done, failed]

    # ── statements ──
    def _if(self, rest, depth):
        parts = _split_words(rest, ("then", "else"))
        cond = parts.get("", "").strip()
        then = parts.get("then", "").strip()
        other = parts.get("else", "").strip()
        if not cond or not then:
            raise QueryError('if LIST … then COMMAND [else COMMAND] — e.g. `if session list | count > 40 then '
                             'alert "busy"`.')
        cmd, stage_text, _v = self.split(cond)
        if not stage_text:
            raise QueryError("After `if` comes a question: a list with where/count, e.g. "
                             "`if session list where data > 5GB then …`.")
        results = self.pipeline(cond, quiet=True) or []
        hit = any(t.rows for t in results)
        if results and results[0].headers == ["count"]:
            hit = bool(results[0].rows)
        n = sum(len(t.rows) for t in results)
        if self.interactive:
            self.p(f"  {D}{'yes' if hit else 'no'} — {summary(results[0]).strip() if results else ''}{X}")
        if hit:
            return self.run(then, depth + 1)
        if other:
            return self.run(other, depth + 1)
        return n

    def _save(self, rest):
        m = re.match(r"^([A-Za-z][\w-]{0,30})\s*(?:=|as)?\s*(.+)$", rest.strip())
        if not m:
            raise QueryError("save NAME = QUESTION — e.g. `save heavy = session list where data > 3GB`.")
        name, line = m.group(1).lower(), m.group(2).strip()
        if name in self.known or name in STATEMENTS or name in STAGES:
            raise QueryError(f"`{name}` is already a word here — pick another name.")
        self.split(line)                        # it must at least read
        views = self.saved()
        views[name] = line
        self._save_views(views)
        self.p(f"  {G}Saved{X} {name}: {line}\n  {D}Type `{name}` to run it, add more after it (`{name} | count`), "
               f"`views` lists them.{X}")

    def _views(self):
        views = self.saved()
        if not views:
            self.p(f"  {D}Nothing saved yet: save heavy = session list where data > 3GB{X}")
        for k, v in sorted(views.items()):
            self.p(f"  {G}{k:<14}{X} {v}")

    def _forget(self, rest):
        name = rest.strip().lstrip("@").lower()
        views = self.saved()
        if name not in views:
            raise QueryError(f"No saved view {name!r}.")
        views.pop(name)
        self._save_views(views)
        self.p(f"  {D}Forgot {name}.{X}")

    def _let(self, rest):
        m = re.match(r"^([A-Za-z_]\w{0,30})\s*=\s*(.+)$", rest.strip())
        if not m:
            raise QueryError("let NAME = VALUE — e.g. `let big = 2GB`, then `where data > $big`.")
        self.vars[m.group(1)] = self._text(m.group(2))
        self.p(f"  {D}${m.group(1)} = {self.vars[m.group(1)]}{X}")

    def _alert(self, rest):
        text = self._text(rest) or "Terminal alert"
        try:
            from apps.monitoring.services import notify
            notify("warning", "terminal", text[:160], f"From the terminal{' rule ' + self.rule['id'] if self.rule else ''}"
                   f"{' (' + self.user + ')' if self.user else ''}.", dedupe_minutes=10)
            self.p(f"  {Y}Alert sent:{X} {text}")
        except Exception as e:                       # noqa: BLE001
            self.p(f"  {R}The alert could not go out: {e}{X}")

    def _every(self, rest):
        from . import ehs_rules
        rule = ehs_rules.parse_every(rest)
        rule["line"] = self._vars(rule["line"])
        out = io.StringIO()                       # a dry run: does it read, and what would it do now?
        sess = Session(self.runner, self.known, self.user, interactive=False, rule={"id": "dry"}, out=out,
                       subs=self.subs, choices=self.choices, takes=self.takes)
        with contextlib.redirect_stdout(out):
            dry = sess.preview(rule["line"])
        if self.interactive:
            self.p(f"  {B}Every {rule['every_text']}{X}: {rule['line']}")
            self.p(f"  {D}Right now it would {dry}.{X}")
            try:
                ans = self.ask("  Make it a rule the box runs by itself? (yes/no) ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = ""
            if ans not in ("y", "yes"):
                self.p(f"  {D}No rule made.{X}")
                return None
        r = ehs_rules.add(rule, self.user)
        self.p(f"  {G}Rule {r['id']}{X} made: every {r['every_text']} — {r['line']}\n"
               f"  {D}`rules` lists them · `rule off {r['id']}` pauses it · `rule log {r['id']}` shows what it did{X}")
        return r

    def preview(self, line):
        """What a rule's line would do now, in words — nothing is changed."""
        line = self._vars(line)
        words = words_with_places(line)
        head = words[0][0].lower() if words else ""
        if head == "if":
            parts = _split_words(line[len(words[0][0]):], ("then", "else"))
            results = self.pipeline(parts.get("", ""), quiet=True) or []
            hit = any(t.rows for t in results)
            return (f"find {'a match' if hit else 'no match'}, so it would run: "
                    f"{parts.get('then') if hit else (parts.get('else') or 'nothing')}").strip()
        views = self.saved()
        view = head.lstrip("@")
        if view in views and view not in self.known:
            more = line[len(words[0][0]):].strip()
            line = views[view] + ((" | " + more.lstrip("|").strip()) if more else "")
        cmd, stage_text, verbs = self.split(line)
        if not stage_text:
            return f"run {' '.join(cmd)}"
        stages = parse_stages(stage_text, verbs)
        each = next((s for s in stages if s.kind == "each"), None)
        body = [s for s in stages if s.kind not in ("each", "watch", "format")]
        results = self._shape(self.table_of(cmd), body)
        n = sum(len(t.rows) for t in results)
        if each:
            first = [fill(each.line, t, r) for t in results for r in t.rows][:3]
            return f"run {n} command{'s' if n != 1 else ''}" + (f" ({'; '.join(first)}{' …' if n > 3 else ''})" if n else "")
        return f"find {n} row{'s' if n != 1 else ''}"

    def _rules(self, rest):
        from . import ehs_rules
        words = rest.split()
        what = words[0].lower() if words else "list"
        if what == "list":
            rules = ehs_rules.load()
            if not rules:
                self.p(f"  {D}No rules yet. Make one: every 10m session list where data > 5GB | kick{X}")
            for r in rules:
                state = f"{G}on {X}" if r.get("on") else f"{D}off{X}"
                last = r.get("last") or {}
                when = last.get("at", "never")[:16].replace("T", " ")
                res = (last.get("said") or "")[:60]
                self.p(f"  {B}{r['id']:<4}{X} {state} every {r['every_text']:<12} {r['line']}")
                self.p(f"       {D}last: {when} {('· ' + res) if res else ''} · {r.get('runs', 0)} runs · by "
                       f"{r.get('by') or 'console'}{X}")
            return None
        if len(words) < 2:
            raise QueryError("rule on|off|del|run|log ID  (rules lists them)")
        rid = words[1]
        if what in ("on", "off"):
            r = ehs_rules.set_on(rid, what == "on")
            self.p(f"  Rule {r['id']} is {what}.")
        elif what in ("del", "delete", "remove"):
            ehs_rules.delete(rid)
            self.p(f"  Rule {rid} deleted.")
        elif what == "run":
            r = ehs_rules.get(rid)
            res = ehs_rules.run_one(r, self.runner, self.known, out=self.out)
            self.p(f"  {D}{res.get('said', '')}{X}")
        elif what == "log":
            r = ehs_rules.get(rid)
            for e in r.get("log", [])[-15:]:
                self.p(f"  {D}{e['at'][:16].replace('T', ' ')}{X}  {'' if e.get('ok') else R + 'failed ' + X}{e.get('said', '')}")
            if not r.get("log"):
                self.p(f"  {D}It hasn't run yet.{X}")
        else:
            raise QueryError("rule on|off|del|run|log ID")
        return None

    def explain(self, line):
        cmd, stage_text, verbs = self.split(line)
        self.p(f"  {B}From:{X} {' '.join(cmd) or '?'}")
        if not stage_text:
            self.p(f"  {D}No question — it just runs the command.{X}")
            return None
        for st in parse_stages(stage_text, verbs):
            self.p("  " + _say_stage(st))
        return None


def _say_stage(st):
    if st.kind == "where":
        return f"{G}keep{X} rows where {_say_cond(st.cond)}"
    if st.kind == "sort":
        return f"{G}sort{X} by " + ", then ".join(f"{n} {'biggest first' if d else 'smallest first'}" for n, d in st.keys)
    if st.kind == "take":
        return f"{G}keep{X} the {'last' if st.end else 'first'} {st.n}" + (f" by {st.by}" if st.by else "")
    if st.kind == "show":
        return f"{G}show{X} only " + ", ".join(st.names)
    if st.kind == "hide":
        return f"{G}hide{X} " + ", ".join(st.names)
    if st.kind == "count":
        return f"{G}count{X} the rows" + (f" for each {', '.join(st.by)}" if st.by else "")
    if st.kind == "agg":
        return f"{G}{st.fn}{X} of " + (", ".join(st.names) or "every number column") + (f" for each {', '.join(st.by)}" if st.by else "")
    if st.kind == "group":
        return f"{G}group{X} by " + ", ".join(st.by)
    if st.kind == "unique":
        return f"{G}each{X} {', '.join(st.names) or 'row'} once"
    if st.kind == "find":
        return f"{G}keep{X} rows with {st.text!r} anywhere"
    if st.kind == "format":
        return f"{G}print{X} as {st.fmt}"
    if st.kind == "watch":
        return f"{G}again{X} every {st.secs} s until Ctrl+C"
    if st.kind == "each":
        return f"{G}for each row run{X} {st.line}  {D}(asked first){X}"
    return repr(st)


def _say_cond(c):
    if isinstance(c, Bool):
        if c.kind == "not":
            return "not (" + _say_cond(c.parts[0]) + ")"
        return f" {c.kind} ".join(_say_cond(p) for p in c.parts)
    if c.op == "any":
        return f"any column is {c.val!r}"
    field = c.field or "(the column that fits)"
    if c.op.lstrip("!") == "between" and len(c.vals) == 2:
        return f"{field} {'not ' if c.op.startswith('!') else ''}between {c.vals[0]} and {c.vals[1]}"
    if c.vals:
        return f"{field} {c.op} {', '.join(c.vals)}"
    return f"{field} {c.op} {c.val}" if c.val is not None else f"{field} {c.op}"


def _split_words(text, keys):
    """'A then B else C' → {'': A, 'then': B, 'else': C} (outside quotes)."""
    out, cur, buf = {}, "", []
    for w, _s, quoted in words_with_places(text):
        low = w.lower()
        if not quoted and low in keys and low not in out:
            out[cur] = " ".join(buf)
            cur, buf = low, []
            continue
        buf.append(shlex.quote(w) if quoted or " " in w else w)
    out[cur] = " ".join(buf)
    return out


def fill(template, t, row):
    """'session kick {ip}' with this row's values (quoted for the shell)."""
    def sub(m):
        name = m.group(1).strip()
        if not name:
            return shlex.quote(strip_ansi(row[0]).strip())
        i = t.col(name)
        return shlex.quote(strip_ansi(row[i]).strip())
    return re.sub(r"\{([^{}]*)\}", sub, template)


CHEATSHEET = f"""
  {B}Ask any list a question{X} — straight after it, in plain words:

   {G}session list where data > 2GB{X}                 sizes, times, speeds and money understand their units
   {G}session list where time > 10h and ip in 172.16.3.0/24{X}
   {G}plan list > 1.5{X}                               no column? the one that fits is used (and said)
   {G}voucher list where status = unused count by plan{X}
   {G}session list sort data desc top 10{X}           or: top 10 by data
   {G}session list | sum data{X}                       sum, avg, min, max, stats — and `by COLUMN`
   {G}session list | show who, data | csv{X}           show/hide columns · csv, json, cards
   {G}session list find jallow{X}                      any column · find works on any command's text too
   {G}session list where speed < 500k watch 5{X}       again every 5 s until Ctrl+C

  {B}Compare{X}   = != > >= < <=  ~ contains  !~  ^= starts  $= ends  in (a, b)  in 10..20  between A and B
            is empty · matches REGEX · like A3* · words: is, is not, contains, starts with, over, under, and, or, not
  {B}Values{X}    2GB 500MB · 10h 1d 2h 30m · 500k 2M · D120 · 50% · today yesterday 3d ago 2026-12-20

  {B}Act on every row{X} (shown first, asked before it runs):
   {G}session list where data > 5GB | kick{X}          the verbs a list knows: kick, disable, enable
   {G}voucher list where status = unused | each voucher disable {{code}}{X}

  {B}Statements{X}
   {G}if session list | count > 40 then alert "Busy evening" else say quiet{X}
   {G}let big = 2GB{X}   then  {G}session list where data > $big{X}      {G}vars{X} lists them
   {G}save heavy = session list where data > 3GB{X}   then  {G}heavy{X}, {G}heavy | kick{X}   ({G}views{X}, {G}forget heavy{X})
   {G}every 10m heavy | kick{X}                        a rule the box runs by itself — also: every day at 21:00 …
   {G}rules{X} · {G}rule off r1{X} · {G}rule on r1{X} · {G}rule run r1{X} · {G}rule log r1{X} · {G}rule del r1{X}
   {G}explain session list where data > 2GB top 5{X}   how a line is understood, without running it

  {B}Routers{X}  {G}router list{X} · {G}router NAME active|hosts|users|leases|queues|log{X} · kick/disable/enable
   {G}router Shop active where checked = router | kick{X}
   {G}router Shop log find "login failed" last 20{X}
"""
