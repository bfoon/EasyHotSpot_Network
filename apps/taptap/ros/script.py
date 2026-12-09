"""
RouterOS script engine — runs the RouterOS scripts TapTap Network sends over
TapTap Link (voucher batches, profile changes, kicks, bindings, table uploads…)
against EasyHotSpot's own data, through the same menus the RouterOS API uses.

Supported language (what TapTap and typical hotspot tooling use):
  statements   ;  newlines  { blocks }  [ sub-commands ]  ( expressions )
  commands     /menu path verb args   (spaces or slashes; relative `find`, `get`… inside [ ])
  verbs        add set remove get find print(as-value|count-only|where) enable disable reset-counters
               run save fetch reboot shutdown export
  :local :global :set (incl. ($a->k) / ($a->[:len $a])) :if/else :do/on-error :foreach x / k,v
  :for from/to/step :while :error :log :put :delay :return :nothing
  :len :pick :typeof :find :tostr :tonum :totime :toarray :tobool :parse :resolve :timestamp
  $function args (do={...} values, :parse results)   arrays {a;b} {k=v;k2=v2}   -> indexing
  operators    . + - * / = != < > <= >= ~ ! && || and or not
Safety: /tool fetch only reaches the TapTap server the box is linked to; scripts
have a step and time budget; port, firewall and routing writes are refused by the
menus (an honest error the script's on-error branch sees).
"""
import logging
import re
import time
from collections import OrderedDict

from .menus import Ctx, menu_for
from .protocol import Trap
from .values import fmt_duration, parse_duration

log = logging.getLogger("ehs.rosscript")

VERBS = {"add", "set", "remove", "print", "find", "get", "enable", "disable", "reset-counters", "run", "save", "fetch",
         "reboot", "shutdown", "export", "move", "unset", "edit", "monitor", "comment", "reset", "flush", "import",
         "release", "renew", "make-static", "check-for-updates", "install", "upgrade", "ping", "cancel", "reset-html"}
TIME_FIELDS = {"uptime", "limit-uptime", "session-time-left", "idle-time", "keepalive-timeout", "idle-timeout",
               "session-timeout", "mac-cookie-timeout", "expires-in", "expires-after", "interval", "http-cookie-lifetime",
               "lease-time", "last-seen", "timeout", "time", "last-link-up-time", "last-link-down-time"}
LIST_FIELDS = {"login-by"}


class ScriptError(Exception):
    pass


class _Return(Exception):
    def __init__(self, value):
        self.value = value


# ------------------------------------------------------------------ values
class Time:
    __slots__ = ("s", "raw")

    def __init__(self, s, raw=None):
        self.s = int(s)
        self.raw = raw

    def __repr__(self):
        return fmt_duration(self.s)

    def __eq__(self, o):
        return isinstance(o, Time) and o.s == self.s

    def __hash__(self):
        return hash(self.s)


class Id(str):
    pass


class Code:
    def __init__(self, ast, src=""):
        self.ast, self.src = ast, src


NOTHING = type("Nothing", (), {"__repr__": lambda s: "", "__bool__": lambda s: False})()

_TIME_RE = re.compile(r"^(\d+w)?(\d+d)?(\d+h)?(\d+m(?!s))?(\d+s)?(\d+ms)?$|^(\d+[wd])?\d+:\d{1,2}:\d{1,2}$")


def as_time(v):
    if isinstance(v, Time):
        return v
    if isinstance(v, int) and not isinstance(v, bool):
        return Time(v)
    if isinstance(v, str) and v and _TIME_RE.match(v.strip().lower()):
        return Time(parse_duration(v) or 0, v)
    return None


def tostr(v):
    if v is None or v is NOTHING:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Time):
        return v.raw if v.raw is not None else fmt_duration(v.s)
    if isinstance(v, (list, tuple)):
        return ";".join(tostr(x) for x in v)
    if isinstance(v, dict):
        return ";".join(f"{k}={tostr(x)}" for k, x in v.items())
    if isinstance(v, Code):
        return v.src
    return str(v)


def attr_str(v):
    """Value as handed to a menu attribute (RouterOS style)."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (list, tuple)):
        return ",".join(tostr(x) for x in v)
    return tostr(v)


def typeof(v):
    if v is NOTHING:
        return "nothing"
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, Time):
        return "time"
    if isinstance(v, int):
        return "num"
    if isinstance(v, Id):
        return "id"
    if isinstance(v, (list, dict)):
        return "array"
    if isinstance(v, Code):
        return "code"
    if isinstance(v, str) and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", v):
        return "ip"
    return "str"


def lit(word):
    """Bare word -> typed value."""
    w = word
    if re.fullmatch(r"-?\d+", w):
        return int(w)
    if w in ("true", "yes"):
        return True if w == "true" else "yes"
    if w == "false":
        return False
    if w.startswith("*") and re.fullmatch(r"\*[0-9A-Fa-f]+", w):
        return Id(w)
    t = as_time(w) if re.search(r"[wdhms:]", w) and not re.search(r"[a-ce-gi-lnoq-vx-z]", w.lower()) else None
    return t if t is not None else w


# ------------------------------------------------------------------- lexer
TOK = re.compile(r"""
    (?P<ws>[ \t\r]+|\\\n)
  | (?P<nl>\n)
  | (?P<comment>\#[^\n]*)
  | (?P<str>"(?:[^"\\]|\\.)*")
  | (?P<var>\$[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*|\$"(?:[^"\\]|\\.)*")
  | (?P<op>->|!=|<=|>=|&&|\|\||[=~<>!])
  | (?P<punct>[;\[\]\(\)\{\}])
  | (?P<word>[^\s;\[\]\(\)\{\}"=~<>!$]+)
""", re.X | re.S)


def _unescape(body):
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            n = body[i + 1]
            if re.fullmatch(r"[0-9A-F]{2}", body[i + 1:i + 3]):
                out.append(chr(int(body[i + 1:i + 3], 16)))
                i += 3
                continue
            out.append({"n": "\n", "r": "\r", "t": "\t", "_": " ", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


_INTERP = re.compile(r"(?<!\\)((?:\\\\)*)\$([A-Za-z_][A-Za-z0-9_\-]*)")


def _string_parts(raw):
    """A quoted string; unescaped $name inside it is a variable (RouterOS interpolation)."""
    if "$" not in raw:
        return _unescape(raw)
    parts, pos = [], 0
    for m in _INTERP.finditer(raw):
        parts.append(_unescape(raw[pos:m.start()] + m.group(1)))
        parts.append(("var", m.group(2)))
        pos = m.end()
    if not any(isinstance(p, tuple) for p in parts):
        return _unescape(raw)
    parts.append(_unescape(raw[pos:]))
    return parts


class Tok:
    __slots__ = ("kind", "val", "sp")

    def __init__(self, kind, val, sp):
        self.kind, self.val, self.sp = kind, val, sp

    def __repr__(self):
        return f"{self.kind}:{self.val!r}"


def tokenize(src):
    toks, pos, sp = [], 0, True
    while pos < len(src):
        m = TOK.match(src, pos)
        if not m:
            raise ScriptError(f"syntax error near: {src[pos:pos + 30]!r}")
        pos = m.end()
        k = m.lastgroup
        v = m.group(k)
        if k in ("ws", "comment"):
            sp = True
            continue
        if k == "nl":
            toks.append(Tok("sep", "\n", True))
            sp = True
            continue
        if k == "str":
            v = _string_parts(v[1:-1])
        elif k == "var":
            v = _unescape(v[2:-1]) if v.startswith('$"') else v[1:]
        elif k == "punct" and v == ";":
            k = "sep"
        toks.append(Tok(k, v, sp))
        sp = False
    return toks


# -------------------------------------------------------------------- AST
# Nodes are tuples: ("block", [stmts]) ("cmd", path, verb, args) ("colon", name, args) ("call", varname, args)
# ("valstmt", expr, args)   args = list of ("pos", node) / ("named", name, node) / ("where", expr)
# expressions: ("str", s) ("lit", v) ("var", n) ("sub", stmt) ("code", block) ("array", items) ("bin", op, a, b)
#              ("not", a) ("neg", a) ("idx", a, key) ("field", name)

class Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    def at(self, kind, val=None):
        tok = self.peek()
        return tok is not None and tok.kind == kind and (val is None or tok.val == val)

    def expect(self, kind, val=None):
        tok = self.next()
        if tok is None or tok.kind != kind or (val is not None and tok.val != val):
            raise ScriptError(f"expected {val or kind}, got {tok.val if tok else 'end of script'}")
        return tok

    # script / blocks ------------------------------------------------------
    def script(self, end=None):
        stmts = []
        while True:
            while self.at("sep"):
                self.next()
            tok = self.peek()
            if tok is None or (end and tok.kind == "punct" and tok.val == end):
                break
            stmts.append(self.statement(end))
        return ("block", stmts)

    def block(self):
        self.expect("punct", "{")
        b = self.script("}")
        self.expect("punct", "}")
        return b

    def _stmt_end(self, end):
        tok = self.peek()
        return tok is None or tok.kind == "sep" or (tok.kind == "punct" and tok.val in ("]", "}", ")") and
                                                    (end is None or tok.val in (end, "]", "}", ")")))

    def statement(self, end=None):
        tok = self.peek()
        if tok.kind == "word" and tok.val.startswith(":"):
            self.next()
            name = tok.val[1:]
            return ("colon", name, self.args(end, colon=name))
        if tok.kind == "word" and tok.val.startswith("/"):
            self.next()
            words = [w for w in tok.val.split("/") if w]
            verb = None
            if words and words[-1] in VERBS and len(words) > 1:
                verb = words.pop()
            while verb is None and self.at("word"):
                w = self.peek().val
                nxt = self.peek(1)
                if w.startswith((":", "/")) or (nxt is not None and nxt.kind == "op" and nxt.val in ("=", "~", "!=") and not nxt.sp):
                    break
                self.next()
                if w in VERBS:
                    verb = w
                    break
                words.extend(x for x in w.split("/") if x)
            return ("cmd", "/" + "/".join(words), verb, self.args(end))
        if tok.kind == "word" and tok.val in VERBS:
            self.next()
            return ("cmd", None, tok.val, self.args(end))
        if tok.kind == "var":
            self.next()
            return ("call", tok.val, self.args(end))
        if tok.kind == "punct" and tok.val == "{":
            return self.block()
        expr = self.term()
        return ("valstmt", expr, self.args(end))

    def args(self, end, colon=None):
        out = []
        while not self._stmt_end(end):
            tok = self.peek()
            if tok.kind == "word" and tok.val == "where":
                self.next()
                out.append(("where", self.expr(where=True)))
                continue
            if tok.kind == "word" and self.peek(1) and self.peek(1).kind == "op" and self.peek(1).val in ("=", "~", "!=") \
                    and not self.peek(1).sp:
                name = tok.val
                self.next()
                op = self.next().val
                val = self.term(code_ctx=name in ("do", "on-error", "else", "on-event", "source"))
                out.append(("named", name, val, op))
                continue
            out.append(("pos", self.term(code_ctx=colon in ("do", "if"))))
        return out

    # expressions ------------------------------------------------------------
    def term(self, code_ctx=False):
        tok = self.peek()
        if tok is None:
            raise ScriptError("unexpected end of script")
        if tok.kind == "str":
            self.next()
            if isinstance(tok.val, list):
                return self._postfix(("interp", [p if isinstance(p, str) else ("var", p[1]) for p in tok.val]))
            return self._postfix(("str", tok.val))
        if tok.kind == "var":
            self.next()
            return self._postfix(("var", tok.val))
        if tok.kind == "punct" and tok.val == "[":
            self.next()
            st = self.statement("]") if not self.at("punct", "]") else ("block", [])
            while self.at("sep"):
                self.next()
                if not self.at("punct", "]"):
                    st = ("block", [st, self.statement("]")])
            self.expect("punct", "]")
            return self._postfix(("sub", st))
        if tok.kind == "punct" and tok.val == "(":
            self.next()
            e = self.expr()
            self.expect("punct", ")")
            return self._postfix(e)
        if tok.kind == "punct" and tok.val == "{":
            return self.brace(code_ctx)
        if tok.kind == "op" and tok.val == "!":
            self.next()
            return ("not", self.term())
        if tok.kind == "word":
            self.next()
            w = tok.val
            # glue a bare word continued without spaces: e.g.  10.0.0.1/32  or  "a"."b" are separate already
            return self._postfix(("lit", lit(w)) if w not in ("-",) else ("lit", w))
        if tok.kind == "op":
            self.next()
            return ("lit", tok.val)
        raise ScriptError(f"unexpected {tok.val!r}")

    def _postfix(self, node):
        while self.at("op", "->"):
            self.next()
            key = self.term()
            node = ("idx", node, key)
        return node

    def brace(self, code_ctx):
        # code block or array literal: decide by content
        start = self.i
        if code_ctx:
            return ("code", self.block())
        self.expect("punct", "{")
        items, is_code = [], False
        try:
            while True:
                while self.at("sep"):
                    self.next()
                if self.at("punct", "}"):
                    self.next()
                    break
                tok = self.peek()
                if tok.kind == "word" and (tok.val.startswith((":", "/")) and len(tok.val) > 1):
                    is_code = True
                    break
                if tok.kind == "word" and self.peek(1) and self.peek(1).kind == "op" and self.peek(1).val == "=" and not self.peek(1).sp:
                    k = self.next().val
                    self.next()
                    items.append((k, self.term()))
                else:
                    items.append((None, self.term()))
                if not (self.at("sep") or self.at("punct", "}")):
                    is_code = True
                    break
        except ScriptError:
            is_code = True
        if is_code:
            self.i = start
            return ("code", self.block())
        return ("array", items)

    PREC = [("||", "or"), ("&&", "and"), ("=", "!=", "<", ">", "<=", ">=", "~", "in"), (".", "+", "-"), ("*", "/", "%")]

    def expr(self, where=False, level=0):
        if level == len(self.PREC):
            return self.unary(where)
        left = self.expr(where, level + 1)
        while True:
            tok = self.peek()
            if tok is None:
                break
            op = tok.val if tok.kind in ("op", "word") else None
            if tok.kind == "word" and tok.val in (".", "+", "-", "*", "/", "%", "and", "or", "in"):
                op = tok.val
            if op not in self.PREC[level]:
                break
            if tok.kind == "word" and op in ("-", "+", "*", "/", "%", ".") and not tok.sp:
                break
            self.next()
            right = self.expr(where, level + 1)
            if where and level == 2 and left[0] == "lit":
                left = ("field", tostr(left[1]) if not isinstance(left[1], str) else left[1])
            left = ("bin", {"and": "&&", "or": "||"}.get(op, op), left, right)
        if where and level == 0 and left[0] == "lit" and isinstance(left[1], str):
            left = ("field", left[1])   # a bare boolean field: `where dynamic`
        return left

    def unary(self, where):
        if self.at("op", "!") or self.at("word", "not"):
            self.next()
            inner = self.unary(where)
            if where and inner[0] == "lit" and isinstance(inner[1], str):
                inner = ("field", inner[1])
            return ("not", inner)
        if self.at("word", "-"):
            self.next()
            return ("neg", self.unary(where))
        if self._stmt_end(None) or self.at("punct", ")"):
            return ("lit", NOTHING)
        return self.term()


def parse(src):
    p = Parser(tokenize(src))
    b = p.script()
    if p.peek() is not None:
        raise ScriptError(f"syntax error near {p.peek().val!r}")
    return b


# ------------------------------------------------------------- interpreter
class Interp:
    def __init__(self, user, peer="taptap-link", fetch=None, max_steps=400000, max_seconds=240, on_log=None):
        self.ctx = Ctx(user, peer)
        self.globals = {}
        self.fetch_fn = fetch
        self.steps, self.max_steps = 0, max_steps
        self.deadline = time.time() + max_seconds
        self.logs = []
        self.on_log = on_log
        self.after = []   # actions to run once the script ends (reboot …)

    # entry
    def run(self, src):
        ast = parse(src) if isinstance(src, str) else src
        try:
            return self.exec_block(ast, [{}])
        except _Return as r:
            return r.value

    def _tick(self):
        self.steps += 1
        if self.steps > self.max_steps or time.time() > self.deadline:
            raise ScriptError("script took too long")

    def log(self, level, msg):
        self.logs.append((level, msg))
        if self.on_log:
            self.on_log(level, msg)
        (log.warning if level in ("warning", "error") else log.info)("ros script: %s", msg)

    # scopes
    def lookup(self, name, scopes):
        for s in reversed(scopes):
            if name in s:
                return s[name]
        if name in self.globals:
            return self.globals[name]
        return NOTHING

    def assign(self, name, value, scopes):
        for s in reversed(scopes):
            if name in s:
                s[name] = value
                return
        if name in self.globals:
            self.globals[name] = value
            return
        scopes[-1][name] = value

    # statements
    def exec_block(self, block, scopes, new_scope=True):
        if new_scope:
            scopes = scopes + [{}]
        result = NOTHING
        for st in block[1]:
            result = self.exec_stmt(st, scopes)
        return result

    def exec_stmt(self, st, scopes, ctx_path=None):
        self._tick()
        kind = st[0]
        if kind == "block":
            return self.exec_block(st, scopes)
        if kind == "colon":
            return self.colon(st[1], st[2], scopes)
        if kind == "cmd":
            path = st[1] or ctx_path
            return self.menu_cmd(path, st[2], st[3], scopes)
        if kind == "call":
            fn = self.lookup(st[1], scopes)
            return self.call(fn, st[2], scopes)
        if kind == "valstmt":
            v = self.eval(st[1], scopes)
            if isinstance(v, Code):
                return self.call(v, st[2], scopes)
            return v
        raise ScriptError(f"cannot run {kind}")

    def call(self, fn, args, scopes):
        if not isinstance(fn, Code):
            if fn is NOTHING or fn is None:
                raise ScriptError("calling an undefined function")
            return fn
        local = {}
        n = 1
        for a in args:
            if a[0] == "named":
                local[a[1]] = self.eval(a[2], scopes)
            elif a[0] == "pos":
                local[str(n)] = self.eval(a[1], scopes)
                n += 1
        try:
            return self.exec_block(fn.ast, [local], new_scope=False)
        except _Return as r:
            return r.value

    def _named(self, args, scopes, code_names=("do", "on-error", "else", "on-event")):
        named, pos = {}, []
        for a in args:
            if a[0] == "named":
                named[a[1]] = a[2] if a[1] in code_names else self.eval(a[2], scopes)
            elif a[0] == "pos":
                pos.append(a[1])
        return named, pos

    def _run_code(self, node, scopes):
        if node is None:
            return NOTHING
        if node[0] == "code":
            return self.exec_block(node[1], scopes)
        v = self.eval(node, scopes)
        if isinstance(v, Code):
            return self.exec_block(v.ast, scopes)
        return v

    def colon(self, name, args, scopes):
        if name in ("local", "global"):
            pos = [a for a in args if a[0] == "pos"]
            named = [a for a in args if a[0] == "named"]
            if not pos:
                raise ScriptError(f":{name} needs a name")
            var = tostr(self.eval(pos[0][1], scopes)) if pos[0][1][0] != "lit" else tostr(pos[0][1][1])
            if named and named[0][1] == "do":
                value = Code(named[0][2][1] if named[0][2][0] == "code" else ("block", []))
            elif len(pos) > 1:
                value = self.eval(pos[1][1], scopes)
            else:
                value = None if name == "global" else NOTHING
            if name == "local":
                scopes[-1][var] = value
            else:
                if value is not None or var not in self.globals:
                    self.globals[var] = NOTHING if value is None else value
            return NOTHING
        if name == "set":
            target = args[0][1] if args and args[0][0] == "pos" else None
            if target is None:
                raise ScriptError(":set needs a name")
            value = self.eval(args[1][1], scopes) if len(args) > 1 and args[1][0] == "pos" else NOTHING
            if len(args) > 1 and args[1][0] == "named" and args[1][1] == "do":
                value = Code(args[1][2][1])
            if target[0] == "idx":
                arr = self.eval(target[1], scopes)
                key = self.eval(target[2], scopes)
                self._set_index(arr, key, value)
            else:
                var = target[1] if target[0] in ("lit", "var") else tostr(self.eval(target, scopes))
                self.assign(tostr(var), value, scopes)
            return NOTHING
        if name == "if":
            named, pos = self._named(args, scopes)
            cond = self.eval(pos[0], scopes) if pos else False
            if self.truthy(cond):
                return self._run_code(named.get("do"), scopes)
            return self._run_code(named.get("else"), scopes)
        if name == "do":
            named, pos = self._named(args, scopes)
            body = named.get("do") or (pos[0] if pos else None)
            if "while" in named:
                while True:
                    self._run_code(body, scopes)
                    if not self.truthy(named["while"]):
                        break
                return NOTHING
            try:
                return self._run_code(body, scopes)
            except (ScriptError, Trap) as e:
                if "on-error" in named:
                    return self._run_code(named["on-error"], scopes)
                raise ScriptError(getattr(e, "message", str(e)))
        if name == "foreach":
            pos = [a for a in args if a[0] == "pos"]
            named, _ = self._named(args, scopes)
            names = tostr(pos[0][1][1]).split(",") if pos else ["x"]
            coll = named.get("in", [])
            items = coll.items() if isinstance(coll, dict) else enumerate(coll if isinstance(coll, (list, tuple)) else
                                                                          ([] if coll in (NOTHING, None) else [coll]))
            for k, v in list(items):
                self._tick()
                sc = scopes + [{}]
                if len(names) == 2:
                    sc[-1][names[0]], sc[-1][names[1]] = k, v
                else:
                    sc[-1][names[0]] = v
                self._run_code(named.get("do"), sc)
            return NOTHING
        if name == "for":
            pos = [a for a in args if a[0] == "pos"]
            named, _ = self._named(args, scopes)
            var = tostr(pos[0][1][1])
            a, b, step = int(named.get("from", 0)), int(named.get("to", 0)), int(named.get("step", 1) or 1)
            i = a
            while (i <= b) if step > 0 else (i >= b):
                self._tick()
                sc = scopes + [{var: i}]
                self._run_code(named.get("do"), sc)
                i += step
            return NOTHING
        if name == "while":
            named, pos = self._named(args, scopes)
            while self.truthy(self.eval(pos[0], scopes)):
                self._tick()
                self._run_code(named.get("do"), scopes)
            return NOTHING
        if name == "error":
            raise ScriptError(tostr(self.eval(args[0][1], scopes)) if args else "error")
        if name == "return":
            raise _Return(self.eval(args[0][1], scopes) if args else NOTHING)
        if name in ("log", "put"):
            vals = [self.eval(a[1], scopes) for a in args if a[0] == "pos"]
            level = "info"
            if name == "log" and len(vals) >= 2:
                level, vals = tostr(vals[0]), vals[1:]
            self.log(level, " ".join(tostr(v) for v in vals))
            return NOTHING
        if name == "delay":
            t = as_time(self.eval(args[0][1], scopes)) if args else Time(1)
            time.sleep(min(3, (t.s if t else 1)))
            return NOTHING
        if name in ("nothing", "beep", "execute"):
            if name == "execute":
                raise ScriptError(":execute is not available")
            return NOTHING
        # :len and friends used as statements inside [ ]
        return self.builtin(name, args, scopes)

    def builtin(self, name, args, scopes):
        vals = [self.eval(a[1], scopes) for a in args if a[0] == "pos"]
        named = {a[1]: self.eval(a[2], scopes) for a in args if a[0] == "named"}
        v = vals[0] if vals else NOTHING
        if name == "len":
            if isinstance(v, (list, dict, str)):
                return len(v)
            return 0 if v in (NOTHING, None) else len(tostr(v))
        if name == "pick":
            a = int(vals[1]) if len(vals) > 1 else 0
            b = int(vals[2]) if len(vals) > 2 else None
            seq = list(v.values()) if isinstance(v, dict) else v
            if isinstance(seq, (list, str)):
                if b is None:
                    return seq[a] if a < len(seq) else NOTHING
                return seq[a:b]
            return NOTHING
        if name == "typeof":
            return typeof(v)
        if name == "find":
            hay, needle = v, vals[1] if len(vals) > 1 else ""
            start = int(vals[2]) + 1 if len(vals) > 2 else 0
            if isinstance(hay, (list, dict)):
                seq = list(hay.values()) if isinstance(hay, dict) else hay
                for i, x in enumerate(seq):
                    if i >= start and tostr(x) == tostr(needle):
                        return i
                return None
            i = tostr(hay).find(tostr(needle), start)
            return None if i < 0 else i
        if name == "tostr":
            return tostr(v)
        if name == "tonum":
            try:
                return int(tostr(v))
            except ValueError:
                return None
        if name == "totime":
            return as_time(tostr(v)) or Time(0)
        if name == "tobool":
            return tostr(v) in ("true", "yes")
        if name == "toarray":
            if isinstance(v, (list, dict)):
                return v
            s = tostr(v)
            return [lit(x) for x in s.split(",")] if s else []
        if name == "toip":
            return tostr(v)
        if name == "parse":
            return Code(parse(tostr(v)), tostr(v))
        if name == "resolve":
            import socket
            try:
                return socket.gethostbyname(tostr(v))
            except OSError:
                raise ScriptError("failure: dns name does not exist")
        if name == "timestamp":
            return Time(int(time.time()))
        if name == "serialize":
            import json
            return json.dumps(v, default=tostr)
        if name == "convert":
            return tostr(v)
        raise ScriptError(f"bad command name :{name}")

    def truthy(self, v):
        if isinstance(v, bool):
            return v
        if v in (NOTHING, None):
            return False
        if isinstance(v, str):
            return v in ("true", "yes")
        return bool(v)

    def _set_index(self, arr, key, value):
        if isinstance(arr, list):
            if isinstance(key, int):
                if key == len(arr):
                    arr.append(value)
                elif 0 <= key < len(arr):
                    arr[key] = value
                return
            raise ScriptError("array key must be a number")
        if isinstance(arr, dict):
            arr[tostr(key)] = value
            return
        raise ScriptError("not an array")

    # expressions
    def eval(self, node, scopes, row=None):
        k = node[0]
        if k == "str":
            return node[1]
        if k == "lit":
            return node[1]
        if k == "interp":
            return "".join(p if isinstance(p, str) else tostr(self.lookup(p[1], scopes)) for p in node[1])
        if k == "var":
            return self.lookup(node[1], scopes)
        if k == "sub":
            self._in_sub = getattr(self, "_in_sub", 0) + 1
            try:
                return self._eval_sub(node[1], scopes)
            finally:
                self._in_sub -= 1
        return self._eval_rest(node, scopes, row)

    def _eval_sub(self, st, scopes):
        if st[0] == "block":
            r = NOTHING
            for s in st[1]:
                r = self.exec_stmt(s, scopes, ctx_path=getattr(self, "_path", None))
            return r
        return self.exec_stmt(st, scopes, ctx_path=getattr(self, "_path", None))

    def _eval_rest(self, node, scopes, row):
        k = node[0]
        if k == "code":
            return Code(node[1])
        if k == "array":
            if any(key is not None for key, _ in node[1]):
                return OrderedDict((key if key is not None else str(i), self.eval(v, scopes)) for i, (key, v) in enumerate(node[1]))
            return [self.eval(v, scopes) for _, v in node[1]]
        if k == "idx":
            arr = self.eval(node[1], scopes, row)
            key = self.eval(node[2], scopes, row)
            if isinstance(arr, list):
                try:
                    return arr[int(key)]
                except (ValueError, IndexError, TypeError):
                    return NOTHING
            if isinstance(arr, dict):
                return arr.get(tostr(key), NOTHING)
            return NOTHING
        if k == "field":
            return row.get(node[1], NOTHING) if row is not None else node[1]
        if k == "not":
            return not self.truthy(self.eval(node[1], scopes, row))
        if k == "neg":
            v = self.eval(node[1], scopes, row)
            return Time(-v.s) if isinstance(v, Time) else -int(v)
        if k == "bin":
            return self.binop(node[1], node[2], node[3], scopes, row)
        raise ScriptError(f"bad expression {k}")

    def binop(self, op, a_n, b_n, scopes, row):
        if op == "&&":
            return self.truthy(self.eval(a_n, scopes, row)) and self.truthy(self.eval(b_n, scopes, row))
        if op == "||":
            return self.truthy(self.eval(a_n, scopes, row)) or self.truthy(self.eval(b_n, scopes, row))
        a = self.eval(a_n, scopes, row)
        b = self.eval(b_n, scopes, row)
        if row is not None and a_n[0] == "field":
            a = typed_field(a_n[1], a)
        if op == ".":
            if isinstance(a, list):
                return a + (b if isinstance(b, list) else [b])
            return tostr(a) + tostr(b)
        if op in ("+", "-", "*", "/", "%"):
            fn = {"+": lambda x, y: x + y, "-": lambda x, y: x - y, "*": lambda x, y: x * y,
                  "/": lambda x, y: x // (y or 1), "%": lambda x, y: x % (y or 1)}[op]
            if isinstance(a, Time) or isinstance(b, Time):
                ta, tb = as_time(a), as_time(b)
                if op in ("*", "/") and (isinstance(a, int) or isinstance(b, int)) and not (ta and tb and
                                                                                       isinstance(a, Time) and isinstance(b, Time)):
                    x = a.s if isinstance(a, Time) else int(a)
                    y = b.s if isinstance(b, Time) else int(b)
                    return Time(fn(x, y))
                if ta is None or tb is None:
                    raise ScriptError(f"cannot compute {tostr(a)} {op} {tostr(b)}")
                return Time(fn(ta.s, tb.s))
            try:
                return fn(int(tostr(a) or 0), int(tostr(b) or 0))
            except (TypeError, ValueError):
                ta, tb = as_time(a), as_time(b)
                if ta is not None and tb is not None:
                    return Time(fn(ta.s, tb.s))
                raise ScriptError(f"cannot compute {tostr(a)} {op} {tostr(b)}")
        if op == "~":
            try:
                return re.search(tostr(b), tostr(a)) is not None
            except re.error:
                return False
        if op == "in":
            return tostr(a) in [tostr(x) for x in (b if isinstance(b, (list, tuple)) else [b])]
        return compare(op, a, b)

    # menu commands --------------------------------------------------------
    def menu_cmd(self, path, verb, args, scopes):
        if path is None:
            raise ScriptError(f"{verb}: no menu")
        prev, self._path = getattr(self, "_path", None), path
        try:
            return self._menu_cmd(path, verb, args, scopes)
        except Trap as t:
            raise ScriptError(t.message)
        finally:
            self._path = prev

    def _menu_cmd(self, path, verb, args, scopes):
        if path in ("/tool",) and verb == "fetch":
            return self.fetch(args, scopes)
        if path == "/system" and verb in ("reboot", "shutdown"):
            self.after.append(verb)
            return NOTHING
        if path == "/" and verb == "export":
            return NOTHING
        if path == "/system/backup" and verb == "save":
            from apps.backup.services import create_backup
            create_backup(note="Requested by TapTap Network")
            return NOTHING
        if path == "/system/script" and verb == "run":
            if self._script_name(args, scopes) == "taptap-link":
                self.after.append("poll")      # TapTap's "turbo": check in again right away
                return NOTHING
            src = self._script_source(args, scopes)
            return self.call(Code(parse(src), src), [], scopes)
        if verb is None:
            return NOTHING   # bare menu change (`/ip hotspot user`) — nothing to do
        menu = menu_for(path)
        where, filters, regex, ids, named = None, {}, {}, [], OrderedDict()
        flags = set()
        for a in args:
            if a[0] == "where":
                where = a[1]
            elif a[0] == "named":
                val = self.eval(a[2], scopes)
                if a[3] == "~":
                    regex[a[1]] = tostr(val)
                elif a[3] == "!=":
                    filters["!" + a[1]] = val
                else:
                    named[a[1]] = val
            else:
                v = self.eval(a[1], scopes)
                if isinstance(v, (list, tuple)):
                    ids.extend(v)
                elif v is NOTHING or v is None:
                    pass
                elif isinstance(v, (Id, int)) or (isinstance(v, str) and v.startswith("*")):
                    ids.append(v)
                else:
                    flags.add(tostr(v))
        if verb in ("find", "print"):
            rows = self._rows(menu, named if verb == "find" else {}, path)
            out = []
            for r in rows:
                if not self._row_matches(r, named if verb == "find" else {}, filters, regex, where, scopes):
                    continue
                out.append(r)
            if verb == "find":
                return [Id(r[".id"]) for r in out if ".id" in r]
            if "count-only" in flags or "count-only" in named:
                if not getattr(self, "_in_sub", 0):
                    self.log("info", str(len(out)))      # typed at the prompt: RouterOS prints the number
                return len(out)
            if "as-value" in flags or "as-value" in named:
                return [OrderedDict((k, typed_field(k, v)) for k, v in r.items()) for r in out]
            for r in out:
                self.log("info", " ".join(f"{k}={v}" for k, v in r.items()))
            return NOTHING
        if verb == "get":
            rows = self._rows(menu, {}, path)
            pos_fields = [f for f in flags]
            target = ids[0] if ids else None
            if target is None and rows and ".id" not in rows[0]:
                row = rows[0]
            else:
                row = next((r for r in rows if r.get(".id") == tostr(target) or r.get("name") == tostr(target)), None)
                if row is None:
                    raise ScriptError("no such item")
            if pos_fields:
                f = pos_fields[0]
                if f == "value-name":
                    f = tostr(named.get("value-name"))
                return typed_field(f, row.get(f, NOTHING))
            if "value-name" in named:
                f = tostr(named["value-name"])
                return typed_field(f, row.get(f, NOTHING))
            return OrderedDict((k, typed_field(k, v)) for k, v in row.items())
        attrs = OrderedDict((k, attr_str(v)) for k, v in named.items() if k not in ("numbers",))
        if "numbers" in named:
            ids.extend(tostr(named["numbers"]).split(","))
        if verb == "add":
            return Id(menu.add(self.ctx, attrs))
        if verb in ("set", "enable", "disable", "unset"):
            if verb == "enable":
                attrs["disabled"] = "no"
            elif verb == "disable":
                attrs["disabled"] = "yes"
            elif verb == "unset":
                attrs = OrderedDict((tostr(n), "") for n in named.get("value-name", "").split(",") if n) or attrs
            if not ids:
                if args and any(a[0] == "pos" for a in args):
                    return NOTHING   # [find …] matched nothing: RouterOS does nothing
                menu.verb(self.ctx, "set", attrs)   # singleton menu (/ip dns set …)
                return NOTHING
            for i in ids:
                menu.set(self.ctx, tostr(i), attrs)
            return NOTHING
        if verb == "remove":
            for i in ids:
                menu.remove(self.ctx, tostr(i))
            return NOTHING
        if verb == "move":
            return NOTHING   # order is meaningless for EasyHotSpot's own queues / rules
        if verb == "reset-counters":
            menu.verb(self.ctx, "reset-counters", {".id": ",".join(tostr(i) for i in ids)})
            return NOTHING
        ret = menu.verb(self.ctx, verb, attrs)
        return NOTHING if ret is None else ret

    def _rows(self, menu, named, path):
        # fast path: exact name / user filters on the big hotspot tables
        filt = {}
        if path == "/ip/hotspot/user" and "name" in named:
            filt["name"] = tostr(named["name"])
        try:
            return menu.rows(self.ctx, filters=filt) if filt else menu.rows(self.ctx)
        except TypeError:
            return menu.rows(self.ctx)

    def _row_matches(self, r, named, filters, regex, where, scopes):
        for k, v in named.items():
            if k in ("as-value", "count-only", "detail", "without-paging", "stats"):
                continue
            if not compare("=", typed_field(k, r.get(k, "")), v):
                return False
        for k, v in filters.items():
            if compare("=", typed_field(k[1:], r.get(k[1:], "")), v):
                return False
        for k, pat in regex.items():
            try:
                if not re.search(pat, tostr(r.get(k, ""))):
                    return False
            except re.error:
                return False
        if where is not None:
            return self.truthy(self.eval(where, scopes, row=r))
        return True

    def _script_name(self, args, scopes):
        name = ""
        for a in args:
            if a[0] == "where":
                continue
            v = self.eval(a[2] if a[0] == "named" else a[1], scopes)
            name = tostr(v[0] if isinstance(v, list) and v else v)
        if name.startswith("*"):
            from ..models import RosIdMap, RosObject
            key = RosIdMap.key_for("gen:/system/script", name)
            obj = RosObject.objects.filter(pk=key).first() if key else None
            name = obj.data.get("name", "") if obj else name
        return name

    def _script_source(self, args, scopes):
        from ..models import RosObject
        name = self._script_name(args, scopes)
        obj = RosObject.objects.filter(path="/system/script", data__name=name).first()
        if not obj:
            raise ScriptError(f"no such script: {name}")
        return obj.data.get("source", "")

    def fetch(self, args, scopes):
        named = OrderedDict()
        flags = set()
        for a in args:
            if a[0] == "named":
                named[a[1]] = self.eval(a[2], scopes)
            elif a[0] == "pos":
                flags.add(tostr(self.eval(a[1], scopes)))
        if not self.fetch_fn:
            raise ScriptError("fetch is not allowed here")
        url = tostr(named.get("url", ""))
        method = tostr(named.get("http-method", "get")).lower()
        data = named.get("http-data")
        headers = {}
        for h in tostr(named.get("http-header-field", "")).split(","):
            if ":" in h:
                k, v = h.split(":", 1)
                headers[k.strip()] = v.strip()
        status, body = self.fetch_fn(url, method, tostr(data) if data not in (None, NOTHING) else None, headers)
        if status >= 400 or status == 0:
            raise ScriptError(f"failure: closing connection: <{status}>")
        dst = tostr(named.get("dst-path", "")) if named.get("dst-path") not in (None, NOTHING) else ""
        if dst:
            # a file downloaded into the "router's" storage: the hotspot folder (TapTap Portal Studio pages) and
            # TapTap's voucher designs are kept by the box (apps/hotspot/designs.py); anything else is not stored
            from apps.hotspot import designs
            try:
                if not designs.flash_write(dst, body or ""):
                    self.log("info", f"fetch: {dst} not kept (only the hotspot folder is stored on EasyHotSpot)")
            except designs.DesignError as e:
                raise ScriptError(f"failure: {e}")
            return NOTHING
        if "as-value" in flags or tostr(named.get("output", "")) == "user":
            return OrderedDict([("status", "finished"), ("downloaded", len(body or "") // 1024), ("data", body or "")])
        return NOTHING


def typed_field(name, v):
    if not isinstance(v, str):
        return v
    if name in TIME_FIELDS:
        t = as_time(v)
        return t if t is not None else v
    if name in LIST_FIELDS:
        return [x for x in v.split(",") if x]
    if name == ".id" and v.startswith("*"):
        return Id(v)
    if v in ("true", "false"):
        return v == "true"
    if re.fullmatch(r"-?\d+", v) and name not in ("name", "comment", "password", "user"):
        return int(v)
    return v


def compare(op, a, b):
    if isinstance(a, Time) or isinstance(b, Time):
        ta, tb = as_time(a) if not isinstance(a, Time) else a, as_time(b) if not isinstance(b, Time) else b
        if ta is not None and tb is not None:
            a, b = ta.s, tb.s
    elif isinstance(a, bool) or isinstance(b, bool):
        a = a if isinstance(a, bool) else tostr(a) in ("true", "yes")
        b = b if isinstance(b, bool) else tostr(b) in ("true", "yes")
    elif isinstance(a, int) and not isinstance(b, int):
        try:
            b = int(tostr(b))
        except ValueError:
            a = tostr(a)
    elif isinstance(b, int) and not isinstance(a, int):
        try:
            a = int(tostr(a))
        except ValueError:
            b = tostr(b)
    if a in (NOTHING, None) or b in (NOTHING, None):
        a, b = ("" if a in (NOTHING, None) else tostr(a)), ("" if b in (NOTHING, None) else tostr(b))
    if not isinstance(a, int) and not isinstance(b, int) and not isinstance(a, bool):
        a, b = tostr(a), tostr(b)
        if op in ("=", "!=") and re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", a.lower() or "x") and \
                re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", b.lower() or "x"):
            a, b = a.lower(), b.lower()
    try:
        return {"=": a == b, "!=": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
    except TypeError:
        return False
