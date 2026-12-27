"""Reading Python as Python does: where a visitor's data comes in, through which variables and functions it goes (also into
other files of the project), and whether it ends where it does harm. Text in, findings out; nothing is ever run.

Every value is either clean (None) or a Trace: the steps it took, and the parameters of the function it may stand for. First
each function is read with its parameters unknown, which says what it does with them (Summary); then calls use that."""
import ast
import functools
import re
import warnings

from .rules import found, lower

WEB = re.compile(r"^(GET|POST|body|data|args|form|json|values|query_params|FILES|files|cookies|COOKIES|headers|META|path_params|query_string|raw_post_data|stream)$")
CLEAN = re.compile(r"(^|\.)(int|float|bool|len|Decimal|UUID|escape|escapejs|conditional_escape|quote|quote_plus|urlencode|basename|secure_filename|slugify|get_valid_filename|"
                   r"url_has_allowed_host_and_scheme|is_safe_url|format_html|clean|bleach\.clean|nh3\.clean|strip_tags|sha256|sha1|md5|hexdigest|make_password|isdigit|count|exists|date|"
                   r"parse_date|parse_datetime|strptime|fromisoformat|authenticate|is_valid|check_password|compare_digest|index|find|startswith|endswith|hash|round|reverse|url_for|json_script|"
                   r"safe_join|render|get_object_or_404|get_list_or_404|filter|exclude|save|create|get_or_create|update_or_create|bulk_create|JsonResponse|Response|send_mail|isinstance|type|id)$")
TEXTISH = {"get", "getlist", "strip", "lstrip", "rstrip", "lower", "upper", "title", "replace", "format", "join", "split", "rsplit", "splitlines", "partition", "encode", "decode", "read",
           "pop", "items", "values", "keys", "copy", "dict", "loads", "str", "list", "tuple", "set", "sorted", "unquote", "b64decode", "Path", "joinpath", "get_json", "as_posix", "resolve", "dumps",
           "name", "next", "iter", "first", "urljoin", "strip_query", "bytes", "bytearray", "normpath", "abspath", "expanduser", "f", "casefold", "capitalize", "zfill", "removeprefix", "removesuffix"}
SQL = {"execute", "executemany", "executescript", "raw", "RawSQL", "extra", "mogrify", "read_sql", "read_sql_query"}
SQL_WORDS = re.compile(r"\b(select|insert\s+into|update|delete\s+from|drop|create|alter|where|order\s+by|from|pragma|truncate|grant)\b", re.I)
AUTH = re.compile(r"login|_required|auth|permission|perm_|_perm|staff|admin|role|superuser|member|owner|jwt|token|signed|signature|private|secure|protected|verify|api_key|require_(?!post|get|http|safe)|"
                  r"user_passes|access|restrict|only", re.I)
PUBLIC = re.compile(r"log_?in|log_?out|sign_?(in|up|out)|register|registr|forgot|reset|activate|verify|confirm|webhook|callback|hook|health|ping|status|public|contact|subscribe|unsubscribe|feedback|"
                    r"track|search|language|setlang|cookie|token|otp|csrf|manifest|robots|sitemap|favicon|landing|home|index|anonymous|guest|cart|checkout|portal|heartbeat|ingest|error|handler\d", re.I)
WRITES = {"save", "delete", "create", "update", "bulk_create", "bulk_update", "get_or_create", "update_or_create", "add", "remove", "set", "clear", "set_password", "commit"}
SECRETISH = re.compile(r"token|secret|passw|otp|pin$|^pin|_pin|api_?key|session_?id|nonce|salt|reset|verification|invite|activation|auth_?code|access_?code", re.I)
TESTY = re.compile(r"(^|/)(tests?|testing|fixtures|migrations|examples?|samples?|docs?|scripts?|benchmarks?)/|(^|/)(test_[^/]*|[^/]*_tests?|tests?|conftest|factories)\.py$", re.I)


# tests after which a text can do no harm
FINE = re.compile(r"url_has_allowed|is_safe_url|is_relative_to|isdigit|isalnum|isidentifier|startswith\([\"']/[\"']\).*(//|\\\\)|startswith\([\"'](/[\w-]|https?://[\w.-]+/)|\.fullmatch\(")


class Trace:
    __slots__ = ("steps", "params", "web", "checked", "head")

    def __init__(self, steps=(), params=(), web=False, checked=False, head=None):
        self.steps, self.params, self.web, self.checked, self.head = list(steps), frozenset(params), web, checked, head

    def more(self, path, line, text):
        steps = self.steps if self.steps and self.steps[-1]["line"] == line and self.steps[-1]["path"] == path else self.steps + [{"path": path, "line": line, "text": text}]
        return Trace(steps[-9:], self.params, self.web, self.checked, self.head)


def both(*ts):
    ts = [t for t in ts if t is not None]
    if not ts:
        return None
    best = next((t for t in ts if t.web), ts[0])
    return Trace(best.steps, frozenset().union(*(t.params for t in ts)), any(t.web for t in ts), all(t.checked for t in ts), best.head)


def dotted(n):
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        parts.append(n.id)
    elif isinstance(n, ast.Call):
        parts.append(dotted(n.func) + "()")
    else:
        parts.append("?")
    return ".".join(reversed(parts))


def a_const(call, value):
    return bool(call.args) and isinstance(call.args[0], ast.Constant) and call.args[0].value == value


def words(node, src):
    """The source of a node on one line. (ast.get_source_segment splits the whole file each time: far too slow here.)"""
    if node is None or getattr(node, "end_lineno", None) is None:
        return ""
    rows = list(_rows(src)[node.lineno - 1:min(node.end_lineno, node.lineno + 7)])
    if not rows:
        return ""
    if node.end_lineno <= node.lineno + 7:
        rows[-1] = rows[-1].encode()[:node.end_col_offset].decode(errors="ignore")
    rows[0] = rows[0].encode()[node.col_offset:].decode(errors="ignore")
    return re.sub(r"\s+", " ", " ".join(rows))[:140]


@functools.lru_cache(maxsize=64)
def _rows(src):
    return tuple(re.split(r"\r\n|\n|\r", src))


class Summary:
    """What a function does with its parameters: {param: [(rule, sink path, line, code, steps)]}, and which ones come back."""
    def __init__(self):
        self.sinks, self.back, self.web_back = {}, set(), None


class Module:
    def __init__(self, path, text):
        self.path, self.text, self.lines = path, text, text.split("\n")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")                  # a project's own odd escapes are its business
            self.tree = ast.parse(text)
        self.funcs, self.classes, self.imports, self.consts = {}, {}, {}, set()
        for n in self.tree.body:
            self._top(n)

    def _top(self, n):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.funcs[n.name] = n
        elif isinstance(n, ast.ClassDef):
            self.classes[n.name] = n
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.funcs[f"{n.name}.{m.name}"] = m
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                self.imports[a.asname or a.name] = (("." * n.level) + (n.module or ""), a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                self.imports[a.asname or a.name.split(".")[0]] = (a.name, "")
        elif isinstance(n, (ast.If, ast.Try)):
            for m in n.body + getattr(n, "orelse", []):
                self._top(m)
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant):
            self.consts |= {t.id for t in n.targets if isinstance(t, ast.Name)}


class Project:
    """All Python files together, so a value can be followed from one into another."""
    def __init__(self, files):
        self.mods, self.broken = {}, []
        for path, text in files.items():
            try:
                self.mods[path] = Module(path, text)
            except (SyntaxError, ValueError, RecursionError):
                self.broken.append(path)
        self.sums, self.rows, self.seen = {}, [], set()
        self.by_name, self._known = {}, {}
        for m in self.mods.values():
            dot = m.path[:-3].replace("/", ".")
            self.by_name[dot[:-9] if dot.endswith(".__init__") else dot] = m

    def target(self, mod, name):
        """The function a call means: (module, qualified name) or None."""
        if name in mod.funcs:
            return mod, name
        head, _, rest = name.partition(".")
        if head in mod.imports:
            src, what = mod.imports[head]
            base = src
            if src.startswith("."):
                up = len(src) - len(src.lstrip("."))
                pk = mod.path.split("/")[:-1]
                pk = pk[:len(pk) - (up - 1)] if up > 1 else pk
                base = ".".join(pk + ([src.lstrip(".")] if src.lstrip(".") else []))
            for full, fn in ((f"{base}.{what}" if what else base, rest), (base, what + ("." + rest if rest else ""))):
                m = self._mod(full)
                if m is not None and fn and fn in m.funcs:
                    return m, fn
        return None

    def _mod(self, dot):
        if dot not in self._known:
            self._known[dot] = self._find(dot)
        return self._known[dot]

    def _find(self, dot):
        m = self.by_name.get(dot)
        if m is None and dot:                                    # the project may lie in a folder of the repository
            hits = [v for k, v in self.by_name.items() if k.endswith("." + dot)]
            m = hits[0] if len(hits) == 1 else None
        return m

    def run(self):
        for _ in range(3):                                       # what a function does may depend on another: a few rounds
            for m in self.mods.values():
                for q, fn in m.funcs.items():
                    self.sums[(m.path, q)] = Reader(self, m, q, fn, dry=True).go()
        for m in self.mods.values():
            for q, fn in m.funcs.items():
                Reader(self, m, q, fn).go()
            Reader(self, m, "", None).go()
        worse = {"sql-built": "sql", "shell": "cmd", "eval": "code", "pickle": "deserial"}      # one line, one finding: the sure one
        have = {(r["rule"], r["path"], r["line"]) for r in self.rows}
        self.rows = [r for r in self.rows if (worse.get(r["rule"]), r["path"], r["line"]) not in have]
        return self.rows

    def add(self, row):
        key = (row["rule"], row["path"], row["line"])
        if key not in self.seen:
            self.seen.add(key)
            self.rows.append(row)


class Reader(ast.NodeVisitor):
    def __init__(self, proj, mod, qual, fn, dry=False):
        self.p, self.m, self.q, self.fn, self.dry = proj, mod, qual, fn, dry
        self.env, self.kinds, self.sum, self.plainly = {}, {}, Summary(), set()      # plainly: names that hold a number or one of a list
        self.cls = qual.split(".")[0] if "." in qual else ""

    # ------------------------------------------------------------ one function, top to bottom (twice, for loops)
    def go(self):
        if self.fn is None:
            body = [n for n in self.m.tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        else:
            body = self.fn.body
            a = self.fn.args
            names = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs] + [x.arg for x in (a.vararg, a.kwarg) if x]
            route = self._route()
            for i, n in enumerate(names):
                if n in ("self", "cls", "request", "req", "db", "session", "conn", "cursor", "cur"):
                    continue
                hint = next((x.annotation for x in a.args + a.kwonlyargs if x.arg == n), None)
                kind = dotted(hint) if isinstance(hint, (ast.Name, ast.Attribute)) else ""
                if kind in ("int", "float", "bool", "UUID", "uuid.UUID", "date", "datetime"):
                    continue
                if route is not None:
                    if n not in route and not kind.endswith(("Session", "User", "Request")):
                        self.env[n] = Trace([{"path": self.m.path, "line": self.fn.lineno, "text": f"{n}, from the address or the request"}], web=True)
                elif self.dry:
                    self.env[n] = Trace([{"path": self.m.path, "line": self.fn.lineno, "text": f"{self.fn.name}({n})"}], params=[n])
            self.names = names
        for _ in range(2):
            self.block(body)
        return self.sum

    def _route(self):
        """Flask and FastAPI: the function's own parameters come from outside. → the names that are numbers, or None"""
        for d in self.fn.decorator_list:
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("route", "get", "post", "put", "delete", "patch", "websocket", "api_route") and d.args \
                    and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str) and d.args[0].value.startswith("/"):
                return set(re.findall(r"<(?:int|float|uuid):(\w+)>", d.args[0].value))
        return None

    def block(self, body):
        for n in body or []:
            self.stmt(n)

    def stmt(self, n):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for x in n.body:
                self.stmt(x)
        elif isinstance(n, ast.ClassDef):
            return
        elif isinstance(n, ast.Assign):
            if len(n.targets) == 1 and isinstance(n.targets[0], ast.Tuple) and isinstance(n.value, ast.Tuple) and len(n.targets[0].elts) == len(n.value.elts) and \
                    not any(isinstance(x, ast.Starred) for x in n.value.elts + n.targets[0].elts):
                for tg, v in list(zip(n.targets[0].elts, [self.val(v) for v in n.value.elts])):      # a, b = 1, 2
                    self.put(tg, v, n)
                return
            t = self.val(n.value)
            for tg in n.targets:
                self.put(tg, t, n)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
            t = self.val(n.value) if n.value else None
            if isinstance(n, ast.AugAssign):
                t = both(t, self.val(n.target))
            self.put(n.target, t, n)
        elif isinstance(n, ast.Return):
            t = self.val(n.value) if n.value else None
            if t is not None:
                self.sum.back |= set(t.params)
                if t.web:
                    self.sum.web_back = t
        elif isinstance(n, ast.If):
            self.val(n.test)
            ends = n.body and isinstance(n.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))
            names = {x.id for x in ast.walk(n.test) if isinstance(x, ast.Name)}
            choice = any(isinstance(x, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)) for o in x.ops) for x in ast.walk(n.test)) or \
                re.search(r"match|allowed|valid|safe|check|isdigit|isalnum|startswith|is_relative_to", words(n.test, self.m.text))
            if choice and not (isinstance(n.test, ast.UnaryOp) and isinstance(n.test.operand, ast.Name)):
                hit = {x for x in names if x in self.env}
                text = words(n.test, self.m.text)
                # "if x not in LIST: return", "if safe(x): use(x)": there the value is one of ours. Any other look at it counts half.
                neg = isinstance(n.test, ast.UnaryOp) or any(isinstance(x, ast.Compare) and any(isinstance(o, (ast.NotIn, ast.NotEq)) for o in x.ops) for x in ast.walk(n.test))
                sure = {x.left.id for x in ast.walk(n.test) if isinstance(x, ast.Compare) and isinstance(x.left, ast.Name) and any(isinstance(o, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)) for o in x.ops)
                        and not (isinstance(x.comparators[0], ast.Constant) and not x.comparators[0].value)} & hit
                if FINE.search(text):
                    sure = set(hit)
                keep = {x: self.env[x] for x in hit}
                self._checked(hit)
                self.plainly |= {x.left.id for x in ast.walk(n.test) if isinstance(x, ast.Compare) and isinstance(x.left, ast.Name) and any(isinstance(o, (ast.In, ast.NotIn)) for o in x.ops)}
                if not neg:
                    for x in sure:
                        self.env.pop(x, None)
                self.block(n.body)
                self.env.update(keep)
                if neg:                                          # "if not ok(x): x = "/" " — after it x is fine either way
                    for a in n.body:
                        for tg in a.targets if isinstance(a, ast.Assign) else ():
                            if isinstance(tg, ast.Name) and tg.id in sure and self.val(a.value) is None:
                                self.env.pop(tg.id, None)
                if ends:
                    self._checked(hit)
                    if neg:
                        for x in sure:
                            self.env.pop(x, None)
                return self.block(n.orelse)
            self.block(n.body)
            self.block(n.orelse)
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            self.put(n.target, self.val(n.iter), n)
            self.block(n.body)
            self.block(n.orelse)
        elif isinstance(n, ast.While):
            self.val(n.test)
            self.block(n.body)
            self.block(n.orelse)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for i in n.items:
                t = self.val(i.context_expr)
                if i.optional_vars is not None:
                    self.put(i.optional_vars, t, n)
            self.block(n.body)
        elif isinstance(n, ast.Try) or n.__class__.__name__ == "TryStar":
            self.block(n.body)
            for h in n.handlers:
                self.block(h.body)
            self.block(n.orelse)
            self.block(n.finalbody)
        elif isinstance(n, ast.Match):
            self.val(n.subject)
            for c in n.cases:
                self.block(c.body)
        else:
            for x in ast.iter_child_nodes(n):
                if isinstance(x, ast.expr):
                    self.val(x)

    def _checked(self, names):
        for x in names:
            t = self.env[x]
            self.env[x] = Trace(t.steps, t.params, t.web, True, t.head)

    def put(self, target, t, n):
        if isinstance(target, ast.Name):
            if t is None:
                self.env.pop(target.id, None)
            else:
                self.env[target.id] = t.more(self.m.path, n.lineno, words(n, self.m.text).split("\n")[0])
            v = getattr(n, "value", None)
            if isinstance(v, ast.Call) and re.search(r"(^|\.)(int|float|len|bool|Decimal|UUID)$", dotted(v.func)):
                self.plainly.add(target.id)
            self.kinds[target.id] = self._glued(v) if isinstance(n, (ast.Assign, ast.AnnAssign)) and v is not None else self.kinds.get(target.id)
            self._weak(target.id, v, n)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for x in target.elts:
                self.put(x, t, n)
        elif isinstance(target, ast.Starred):
            self.put(target.value, t, n)
        elif isinstance(target, ast.Attribute):
            self._weak(target.attr, getattr(n, "value", None), n)

    # ------------------------------------------------------------ values
    def val(self, n):
        if n is None or isinstance(n, ast.Constant):
            return None
        if isinstance(n, ast.Name):
            return self.env.get(n.id)
        if isinstance(n, ast.Attribute):
            d = dotted(n)
            if re.search(r"(^|\.)request\.", d + ".") and WEB.match(n.attr) and re.search(r"(^|\.)request$", d.rsplit(".", 1)[0]):
                return self._web(n)
            return self.val(n.value)
        if isinstance(n, ast.Subscript):
            self.val(n.slice)
            return self.val(n.value)
        if isinstance(n, ast.Call):
            return self.call(n)
        if isinstance(n, ast.JoinedStr):
            t = both(*(self.val(v.value) for v in n.values if isinstance(v, ast.FormattedValue)))
            return self._head(t, n.values[0].value if n.values and isinstance(n.values[0], ast.Constant) else "")
        if isinstance(n, ast.BinOp):
            left = self.val(n.left)
            t = both(left, self.val(n.right))
            first = n.left
            while isinstance(first, ast.BinOp):
                first = first.left
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and isinstance(n.op, (ast.Add, ast.Mod)):
                return self._head(t, first.value.split("%")[0] if isinstance(n.op, ast.Mod) else first.value)
            if isinstance(first, ast.JoinedStr) or left is None and t is not None and not isinstance(n.op, ast.Mod):
                return self._head(t, "const")
            return t
        if isinstance(n, ast.Compare):
            for x in [n.left, *n.comparators]:
                self.val(x)
            return None
        if isinstance(n, ast.UnaryOp):
            t = self.val(n.operand)
            return None if isinstance(n.op, ast.Not) else t
        if isinstance(n, ast.IfExp):
            self.val(n.test)
            a, b = self.val(n.body), self.val(n.orelse)
            if a is not None and not isinstance(n.test, ast.UnaryOp) and (FINE.search(words(n.test, self.m.text)) or any(isinstance(x, ast.Compare) and isinstance(x.ops[0], ast.In) and ast.dump(x.left) == ast.dump(n.body) for x in ast.walk(n.test))):
                a = None                                         # x if x in LIST else …
            t = both(a, b)
            if t is not None and any(isinstance(x, ast.Compare) for x in ast.walk(n.test)):
                t = Trace(t.steps, t.params, t.web, True, t.head)
            return t
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            for g in n.generators:
                self.put(g.target, self.val(g.iter), g.iter)
            return both(*(self.val(x) for x in ([n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt])))
        if isinstance(n, ast.Lambda):
            self.val(n.body)
            return None
        if isinstance(n, ast.NamedExpr):
            t = self.val(n.value)
            self.put(n.target, t, n)
            return t
        if isinstance(n, ast.Dict):
            return both(*(self.val(x) for x in [*n.keys, *n.values] if x is not None))
        kids = [self.val(x) for x in ast.iter_child_nodes(n) if isinstance(x, ast.expr)]
        return both(*kids)

    def _web(self, n):
        return Trace([{"path": self.m.path, "line": n.lineno, "text": words(n, self.m.text) + ": sent by the visitor"}], web=True)

    @staticmethod
    def _head(t, head):
        return None if t is None else Trace(t.steps, t.params, t.web, t.checked, head or t.head)

    def call(self, n):
        name = dotted(n.func)
        last = name.rsplit(".", 1)[-1]
        args = [self.val(a) for a in n.args]
        kws = {k.arg: both(*(self.val(x) for x in k.value.keys if x is not None)) if k.arg is None and isinstance(k.value, ast.Dict) else self.val(k.value) for k in n.keywords}
        base = self.val(n.func.value) if isinstance(n.func, ast.Attribute) else None
        if name in ("input",):
            return None
        self.sink(n, name, last, args, kws)
        hit = self.p.target(self.m, name) or (self.p.target(self.m, f"{self.cls}.{name[5:]}") if self.cls and name.startswith("self.") else None)
        if hit:
            m, q = hit
            s = self.p.sums.get((m.path, q))
            fn = m.funcs[q]
            names = [x.arg for x in fn.args.posonlyargs + fn.args.args]
            if names and names[0] in ("self", "cls"):
                names = names[1:]
            given = {**dict(zip(names, args)), **{k: v for k, v in kws.items() if k}}
            back = None
            if s:
                for p, t in given.items():
                    if t is None:
                        continue
                    for rule, path, line, code, steps, qn in s.sinks.get(p, ()):
                        self.report(rule, path, line, code, Trace(t.more(self.m.path, n.lineno, words(n, self.m.text)).steps, t.params, t.web, t.checked), steps, qn)
                    if p in s.back:
                        back = both(back, t)
                if s.web_back is not None:
                    back = both(back, s.web_back)
            # _safe_next(…), clean_name(…): the name says that what comes back is harmless
            return None if re.search(r"(^|_)(safe|clean|sanitiz\w*|local|checked|allowed)(_|$)", q.rsplit(".", 1)[-1]) else back
        if re.search(r"(^|\.)request\.get_json$|^(await )?request\.(json|form|body)$", name):
            return self._web(n)
        if CLEAN.search(name) or ".objects." in name or re.search(r"(^|\.)objects\(", name) or last == "replace" and a_const(n, "<"):
            return None
        if last in TEXTISH or name.startswith(("os.path.", "json.", "urllib.parse.", "base64.")):
            t = both(base, *args, *kws.values())
            if last == "format" and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Constant):
                return self._head(t, str(n.func.value.value).split("{")[0])
            if last == "join" and name.startswith("os.path.") and args and args[0] is None and t is not None:
                return self._head(t, None)
            return t
        return None                                              # an unknown function: what it gives back is its own

    # ------------------------------------------------------------ where it does harm
    def sink(self, n, name, last, args, kws):
        first, a0 = (args[0] if args else None), (n.args[0] if n.args else None)
        line, code = n.lineno, words(n, self.m.text)
        kw = {k.arg: k.value for k in n.keywords}
        if last in SQL and (a0 is not None) and not name.startswith(("sys.", "loop", "executor", "self.runner")):
            glued = self._glued(a0) or (isinstance(a0, ast.Name) and self.kinds.get(a0.id))
            const = " ".join(x.value for x in ast.walk(a0) if isinstance(x, ast.Constant) and isinstance(x.value, str)) or (glued if isinstance(glued, str) else "")
            if first is not None and (SQL_WORDS.search(const) or last in ("raw", "RawSQL", "executescript") or not const and name.split(".")[0] in ("cursor", "cur", "conn", "connection", "db", "c")):
                self.report("sql", self.m.path, line, code, first, maybe=not const)
            elif glued and SQL_WORDS.search(const) and not self.dry:
                self.plain("sql-built", line, code, "maybe")
        elif name in ("os.system", "os.popen", "commands.getoutput") or name.startswith("subprocess.") and last in ("run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput"):
            shell = last in ("system", "popen", "getoutput", "getstatusoutput") or isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True
            if shell and first is not None:
                self.report("cmd", self.m.path, line, code, first)
            elif shell and a0 is not None and (self._glued(a0) or isinstance(a0, ast.Name) and self.kinds.get(a0.id)) and not self.dry:
                self.plain("shell", line, code, "maybe")
        elif name in ("eval", "exec", "builtins.eval", "builtins.exec"):
            if first is not None:
                self.report("code", self.m.path, line, code, first)
            elif a0 is not None and not isinstance(a0, ast.Constant) and not self.dry:
                self.plain("eval", line, code, "maybe")
        elif name in ("pickle.loads", "pickle.load", "cPickle.loads", "dill.loads", "dill.load", "marshal.loads", "jsonpickle.decode", "joblib.load", "shelve.open"):
            if first is not None:
                self.report("deserial", self.m.path, line, code, first)
            elif not self.dry:
                self.plain("pickle", line, code, "maybe")
        elif name in ("yaml.load", "yaml.load_all", "yaml.unsafe_load", "yaml.full_load"):
            if last in ("unsafe_load",) or last in ("load", "load_all") and "Safe" not in words(kw.get("Loader") or (n.args[1] if len(n.args) > 1 else None), self.m.text) if (kw.get("Loader") or len(n.args) > 1 or last != "full_load") else False:
                self.plain("yaml", line, code, "sure" if first is not None else "likely")
        elif name in ("open", "io.open", "os.remove", "os.unlink", "os.rename", "shutil.rmtree", "shutil.copy", "shutil.copyfile", "shutil.move", "send_file", "FileResponse", "os.listdir", "os.makedirs", "send_from_directory") or \
                last in ("read_text", "read_bytes", "write_text", "write_bytes", "unlink") and isinstance(n.func, ast.Attribute):
            t = first if name in ("open", "io.open") or not isinstance(n.func, ast.Attribute) or name.startswith(("os.", "shutil.")) else self.val(n.func.value)
            if name == "send_from_directory":
                t = None
            if t is not None and not self._upload(t):
                self.report("path", self.m.path, line, code, t)
        elif re.match(r"^(requests|httpx|session|client|aiohttp|urllib\.request|urllib2)\b", name) and last in ("get", "post", "put", "patch", "delete", "head", "request", "urlopen", "stream", "urlretrieve"):
            t = (args[1] if len(args) > 1 else None) if last in ("request", "stream") else first
            t = t if t is not None else kws.get("url")
            if t is not None and not re.match(r"^\s*(https?://[^/{%]+/|const)", t.head or ""):
                self.report("ssrf", self.m.path, line, code, t)
        elif last in ("redirect", "HttpResponseRedirect", "HttpResponsePermanentRedirect", "RedirectResponse") and first is not None:
            if not (t := first).head or not re.match(r"^(/[^/{%\\]|https?://[^/{%]+/|const|\?|#)", t.head):
                self.report("redirect", self.m.path, line, code, first) if "REFERER" not in code + first.steps[-1]["text"] else None
        elif last in ("mark_safe", "Markup", "SafeString") and first is not None:
            self.report("xss", self.m.path, line, code, first)
        elif last in ("HttpResponse", "HTMLResponse", "make_response") and first is not None:
            ct = words(kw.get("content_type") or kw.get("mimetype") or kw.get("media_type"), self.m.text)
            if not ct or "html" in ct:
                self.report("xss", self.m.path, line, code, first)
        elif last in ("render_template_string", "from_string") or name == "Template" and first is not None:
            if first is not None:
                self.report("ssti", self.m.path, line, code, first)
        elif name == "setattr" and len(args) > 1 and args[1] is not None:
            if self._any_name(args[1], ""):
                self.report("mass", self.m.path, line, code, args[1])
        elif last in ("create", "update", "update_or_create", "filter") and kws.get(None) is not None and last != "filter":
            if self._any_name(kws[None], code):
                self.report("mass", self.m.path, line, code, kws[None])
        if self.dry:
            return
        if isinstance(kw.get("verify"), ast.Constant) and kw["verify"].value is False and re.match(r"^(requests|httpx|session|s|client|self\.\w+)\b", name):
            self.plain("tls", line, code, "maybe" if TESTY.search(self.m.path) or re.search(r"127\.0\.0\.1|localhost", code) else "sure")
        if name in ("ssl._create_unverified_context", "urllib3.disable_warnings") and last != "disable_warnings":
            self.plain("tls", line, code, "likely")
        if last == "decode" and re.search(r"(^|\.)jwt\.decode$", name) and re.search(r"verify(_signature)?[\"']?\s*[:=]\s*False", code):
            self.plain("jwt", line, code, "sure")
        if last == "extractall" and "filter" not in kw and re.search(r"tar|\btf\b", (name + self.m.text[:4000] if "tarfile" in self.m.text else name), re.I) and "zip" not in name.lower():
            self.plain("tar", line, code, "maybe")
        if name in ("tempfile.mktemp", "mktemp"):
            self.plain("mktemp", line, code, "sure")
        if name.endswith(("hashlib.md5", "hashlib.sha1")) and (re.search(r"passw|pwd", code, re.I) or self.fn is not None and re.search(r"passw|pwd", self.fn.name, re.I)):
            self.plain("hash", line, code, "likely")
        if re.fullmatch(r"\w*app\.run", name) and isinstance(kw.get("debug"), ast.Constant) and kw["debug"].value is True:
            self.plain("debug", line, code, "likely")
        if last == "add_middleware" and re.search(r"allow_origins\s*=\s*\[\s*[\"']\*", code):
            self.plain("cors", line, code, "sure" if re.search(r"allow_credentials\s*=\s*True", code) else "likely")

    @staticmethod
    def _any_name(t, code):
        """Do the names of the fields come from outside too, not just their values?"""
        rx = r"request\.(POST|GET|data|json|form|body|query_params)\b(?!\.get)(?!\[)|get_json\(|json\.loads\(|\.dict\(\)"
        texts = [s["text"] for s in t.steps] + [code]
        at = [i for i, x in enumerate(texts) if re.search(rx, x)]
        return bool(at) and not any("{" in x.split("**{")[0] or " if " in x for x in texts[at[-1]:]) and not any(re.search(r"\.get\([\"']", x) for x in texts[at[-1] + 1:])

    @staticmethod
    def _upload(t):
        """request.FILES["x"] itself is a file object, no name of one."""
        return bool(re.search(r"\.(FILES|files)\b(?!.*\.(name|filename)\b)", t.steps[0]["text"])) if t.steps else False

    def _glued(self, n):
        """A text made of pieces that are not all fixed? → its fixed words"""
        if isinstance(n, ast.JoinedStr):
            loose = [v.value for v in n.values if isinstance(v, ast.FormattedValue)]
            fixed = " ".join(str(v.value) for v in n.values if isinstance(v, ast.Constant))
        elif isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mod)):
            leaves = [x for x in ast.walk(n) if isinstance(x, (ast.Name, ast.Call, ast.Attribute, ast.Subscript))]
            fixed = " ".join(x.value for x in ast.walk(n) if isinstance(x, ast.Constant) and isinstance(x.value, str))
            loose = leaves if fixed else []
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format" and isinstance(n.func.value, ast.Constant):
            loose, fixed = list(n.args) + [k.value for k in n.keywords], str(n.func.value.value)
        else:
            return ""
        def tame(x):
            d = dotted(x) if isinstance(x, (ast.Name, ast.Attribute)) else ""
            return isinstance(x, ast.Constant) or d in self.plainly or d.isupper() or d in self.m.consts or re.search(r"(^|\.)(_meta\.\w+|db_table|table_name|quote_name|column|pk|placeholders?|marks|qs|holes)$", d) or \
                isinstance(x, ast.Call) and re.search(r"(^|\.)(int|len|quote_name|join|quote|str|mogrify|Identifier|range|float)$", dotted(x.func))
        return fixed if any(not tame(x) for x in loose) else ""

    def _weak(self, name, v, n):
        if self.dry or not isinstance(v, ast.AST) or not SECRETISH.search(name):
            return
        for c in ast.walk(v):
            if isinstance(c, ast.Call) and re.match(r"^random\.(choice|choices|randint|random|randrange|sample|getrandbits)$", dotted(c.func)):
                return self.plain("random", n.lineno, words(n, self.m.text), "likely")

    def plain(self, rule, line, code, sure):
        testy = TESTY.search(self.m.path)
        row = found(rule, self.m.path, line, code, "maybe" if testy else sure, fn=self.q)
        if testy:
            row["level"] = "low"
        self.p.add(row)

    def report(self, rule, path, line, code, t, tail=(), qn=None, maybe=False):
        here = {"path": path, "line": line, "text": code}
        steps = list(t.steps)
        for s in [*tail, here]:
            if not steps or (steps[-1]["path"], steps[-1]["line"]) != (s["path"], s["line"]):
                steps.append(s)
        for p in t.params:
            rows = self.sum.sinks.setdefault(p, [])
            if len(rows) < 12 and not any(r[0] == rule and r[1] == path and r[2] == line for r in rows):
                rows.append((rule, path, line, code, steps, qn or self.q))
        if self.dry or not t.web:
            return
        testy = TESTY.search(path)
        row = found(rule, path, line, code, "maybe" if maybe or t.checked or testy else "sure" if len(steps) <= 4 else "likely", flow=steps[-8:], fn=qn or self.q)
        if t.checked or testy:                                   # somebody looked at the value on the way: maybe enough
            row["level"] = lower(row["level"])
            if t.checked:
                row["why"] += " The code checks the value on the way: see whether that check is enough."
        if rule == "redirect" and re.search(r"request\.POST\b", steps[0]["text"]):
            row.update(level="low", sure="maybe", why=row["why"] + " Here it comes from a form of your own page, which a link from elsewhere cannot fill in: tidy it when you are there anyway.")
        self.p.add(row)


# ------------------------------------------------------------------ settings, and who may open what
def settings(mod):
    rows, t = [], mod.text
    if not re.search(r"(^|/)(settings|config|conf|base|prod|production|local|dev\w*)[^/]*\.py$|/settings/", mod.path):
        return rows
    dev = re.search(r"dev|local|test", mod.path.rsplit("/", 1)[-1])
    names = {}
    for n in mod.tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            names[n.targets[0].id] = n

    def true(k):
        return k in names and isinstance(names[k].value, ast.Constant) and names[k].value.value is True

    def add(rule, n, sure="sure", **kw):
        rows.append(found(rule, mod.path, n.lineno, words(n, t), sure, **kw))
    if true("DEBUG"):
        add("debug", names["DEBUG"], "maybe" if dev else "sure", **({"level": "low"} if dev else {}))
    elif "DEBUG" in names and re.search(r"(get|getenv|config|env\w*)\(.{0,40}(,\s*(default\s*=\s*)?[\"']?(True|1|true)[\"']?\s*\))", words(names["DEBUG"], t)):
        add("debug", names["DEBUG"], "likely", title="Debug mode is on unless you switch it off", level="medium")
    n = names.get("ALLOWED_HOSTS")
    if n is not None and isinstance(n.value, ast.List) and any(isinstance(x, ast.Constant) and x.value == "*" for x in n.value.elts):
        add("hosts", n)
    for k in ("CORS_ALLOW_ALL_ORIGINS", "CORS_ORIGIN_ALLOW_ALL"):
        if true(k):
            add("cors", names[k], "sure" if true("CORS_ALLOW_CREDENTIALS") else "likely", **({"level": "high"} if true("CORS_ALLOW_CREDENTIALS") else {}))
    if "INSTALLED_APPS" in names:
        apps, mid = words_all(names["INSTALLED_APPS"]), words_all(names["MIDDLEWARE"]) if "MIDDLEWARE" in names else None
        if mid is not None and not any("csrf" in x.lower() for x in mid):
            add("csrf", names["MIDDLEWARE"], "sure", title="Protection against forged forms is off for the whole app", level="high", how="Put django.middleware.csrf.CsrfViewMiddleware back into MIDDLEWARE.")
        if "rest_framework" in apps and "DEFAULT_PERMISSION_CLASSES" not in t:
            add("api-open", names.get("REST_FRAMEWORK") or names["INSTALLED_APPS"], "likely")
    return rows


def words_all(n):
    return [x.value for x in ast.walk(n) if isinstance(x, ast.Constant) and isinstance(x.value, str)]


ASKS = re.compile(r"is_authenticated|request\.user\b|\bhas_perm|get_object_or_404\([^)]*user=|compare_digest|hmac\.|HTTP_AUTHORIZATION|Authorization|verify_\w+\(request|"
                  r"_(require|check)\w*\(request|role_of\(|session\.get\(|session\[|X-[\w-]*(Key|Token|Secret)|HTTP_X_\w*(KEY|TOKEN|SECRET)", re.I)


def helper_asks(proj, m, fn, depth=0):
    """_auth(request), _box(request)…: does a function this view hands the request to ask who is there? Or one of its @wrappers?"""
    for d in getattr(fn, "decorator_list", []) if depth < 3 else []:
        hit = proj.target(m, dotted(d.func if isinstance(d, ast.Call) else d))
        if hit and "csrf" not in hit[1] and hit[0].funcs[hit[1]] is not fn and (ASKS.search(ast.unparse(hit[0].funcs[hit[1]])) or helper_asks(proj, hit[0], hit[0].funcs[hit[1]], depth + 1)):
            return True
    for c in ast.walk(fn):
        if isinstance(c, ast.Call) and any(isinstance(a, ast.Name) and a.id in ("request", "req", "self") or isinstance(a, ast.Attribute) and a.attr == "request" for a in c.args):
            hit = proj.target(m, dotted(c.func))
            if hit and hit[0].funcs[hit[1]] is not fn:
                f = hit[0].funcs[hit[1]]
                if ASKS.search(ast.unparse(f)) or depth < 2 and helper_asks(proj, hit[0], f, depth + 1):
                    return True
    return False


def guarded(fn, cls=None, wrap=""):
    """Does this view ask who is there? (decorators, mixins, permission classes, or a look at request.user inside)"""
    if AUTH.search(wrap):
        return True
    for d in fn.decorator_list if fn is not None else []:
        if AUTH.search(ast.unparse(d)) and "csrf" not in ast.unparse(d):
            return True
    if cls is not None:
        if any(AUTH.search(ast.unparse(b)) for b in cls.bases) or any(AUTH.search(ast.unparse(d)) for d in cls.decorator_list):
            return True
        for x in cls.body:
            if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ("permission_classes", "authentication_classes") for t in x.targets):
                return "AllowAny" not in ast.unparse(x.value) and ast.unparse(x.value) not in ("[]", "()")
    body = ast.unparse(fn) if fn is not None else ast.unparse(cls)
    return bool(ASKS.search(body))


def writes(fn):
    """A name of what it changes, or ''. Forms and serializers count: form.save()."""
    for c in ast.walk(fn):
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in WRITES:
            d = dotted(c.func)
            if c.func.attr in ("save", "delete", "create", "bulk_create", "bulk_update", "get_or_create", "update_or_create") or ".objects." in d or c.func.attr == "commit":
                if c.func.attr == "update" and c.keywords and not c.args and all(re.search(r"\bF\(|now\(", ast.unparse(k.value)) for k in c.keywords):
                    continue                                     # counts a visit
                if not re.match(r"^(cache|messages|logger|log|self\.stdout|request\.session|os|shutil|session|wb|workbook|book|doc|document|img|image|im|pil\w*|thumb\w*|qr\w*|canvas|buf\w*|fig|plt|writer|pdf|default_storage|fs|storage)\b", d):
                    return d
    return ""


def doors(proj, routes, middleware_guard=False, api_guard=False):
    """The addresses that change something for people nobody asked for a name; and those that never ask whose record it is."""
    rows = []
    for r in routes:
        m = proj.mods.get(r.get("path") or "")
        if m is None or not r.get("fn"):
            continue
        fn, cls = m.funcs.get(r["fn"]), m.classes.get(r["fn"])
        if fn is None and cls is None:
            continue
        r["guarded"] = guarded(fn, cls, r.get("wrap", "")) or middleware_guard or (api_guard and _drf(fn, cls)) or \
            any(helper_asks(proj, m, f) for f in ([fn] if fn is not None else [m.funcs[q] for q in m.funcs if q.startswith(r["fn"] + ".")]))
        funcs = [fn] if fn is not None else [m.funcs[q] for q in m.funcs if q.startswith(r["fn"] + ".") and q.split(".")[1] in ("post", "put", "patch", "delete", "form_valid", "perform_create", "perform_update", "create", "update", "destroy")]
        for f in funcs:
            what = writes(f)
            r["writes"] = r.get("writes") or bool(what)
            if not what or TESTY.search(m.path):
                continue
            exempt = fn is not None and any("csrf_exempt" in ast.unparse(d) for d in fn.decorator_list)
            line = f.lineno
            if not r["guarded"]:
                if not PUBLIC.search(r["fn"] + " " + r["url"]):
                    only_new = what.endswith(".create")           # adds a record, touches none of the others
                    rows.append(found("open-write", m.path, line, f"{r['url']} → {r['fn']}() → {what}()", "maybe" if only_new else "likely", fn=r["fn"], **({"level": "medium"} if only_new else {}), flow=[
                        {"path": r["at"], "line": r["line"], "text": f"address {r['url']}"}, {"path": m.path, "line": line, "text": f"{r['fn']}: asks for no sign-in"}, {"path": m.path, "line": line, "text": f"{what}()"}]))
            elif re.search(r"<(\w+:)?\w*(id|pk)>|<pk>", r["url"]) and fn is not None and "user" not in re.sub(r"@.*", "", ast.unparse(ast.Module(fn.body, []))).lower() \
                    and not re.search(r"staff|admin|perm|role|superuser|manager|owner", " ".join(ast.unparse(d) for d in fn.decorator_list) + r["fn"] + r["url"], re.I):
                rows.append(found("owner", m.path, line, f"{r['url']} → {r['fn']}() → {what}()", "maybe", fn=r["fn"]))
            if exempt and not helper_asks(proj, m, fn) and not re.search(r"hmac|signature|compare_digest|Authorization|token|api_key", ast.unparse(fn), re.I):
                rows.append(found("csrf", m.path, line, f"@csrf_exempt · {r['fn']}()", "likely", fn=r["fn"]))
    return rows


def _drf(fn, cls):
    t = " ".join(ast.unparse(d) for d in fn.decorator_list) if fn is not None else " ".join(ast.unparse(b) for b in cls.bases)
    return bool(re.search(r"api_view|APIView|ViewSet|generics", t)) and "AllowAny" not in (ast.unparse(cls) if cls is not None else t)


def classes(mod):
    """Serializers and forms that take every field; API views open to all."""
    rows = []
    if TESTY.search(mod.path):
        return rows
    for c in mod.classes.values():
        for x in c.body:
            if isinstance(x, ast.ClassDef) and x.name == "Meta":
                d = {t.id: s for s in x.body if isinstance(s, ast.Assign) for t in s.targets if isinstance(t, ast.Name)}
                if "fields" in d and isinstance(d["fields"].value, ast.Constant) and d["fields"].value.value == "__all__" and re.search(r"Serializer|Form", " ".join(ast.unparse(b) for b in c.bases)):
                    user = re.search(r"\b(User|Account|Profile|CustomUser)\b|get_user_model", ast.unparse(d["model"].value)) if "model" in d else None
                    rows.append(found("all-user" if user else "all-fields", mod.path, d["fields"].lineno, f"{c.name}: fields = \"__all__\"", "likely", fn=c.name))
            if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "permission_classes" for t in x.targets) and "AllowAny" in ast.unparse(x.value) and not PUBLIC.search(c.name):
                rows.append(found("api-any", mod.path, x.lineno, f"{c.name}: AllowAny", "maybe", fn=c.name))
    return rows
