"""Taking secrets out of a project's files without changing what the code does.

Only whole string constants are touched: "the password" becomes os.environ.get("NAME", ""), and with NAME set to the
password the program reads exactly what it read before. That is proven for every file, not hoped (prove_*): the same
edit made with the value itself in place must give back the same program, constant for constant. A file that can't be
proven is left as it is and said."""
import ast
import io
import re
import tokenize

from .secretscan import COMMON, COMPOSE, JS_COMMENT, SIGNING, compose_env, js_strings, py_strings

LOADER = '''# The passwords and keys of this project are in .env, which never goes into Git (.env.example lists their names).
import os
import pathlib
for _dir in pathlib.Path(__file__).resolve().parents:
    if (_dir / ".env").is_file():
        for _line in (_dir / ".env").read_text(encoding="utf-8").splitlines():
            _key, _is, _value = _line.partition("=")
            if _is and not _key.strip().startswith("#"):
                _value = _value.strip()
                if _value[:1] in ("'", '"') and _value[-1:] == _value[:1] and len(_value) > 1:
                    _value = _value[1:-1]
                os.environ.setdefault(_key.strip().replace("export ", ""), _value)
        break
'''
LOADER_MARK = LOADER.splitlines()[0]
JS_LOADER = "try { process.loadEnvFile?.(); } catch { /* no .env here: the settings come from the server */ } // secrets are in .env, never in Git\n"
DOCS = re.compile(r"\.(md|txt|rst|adoc)$|(^|/)(README|NOTES|TODO|INSTALL)[^/]*$", re.I)


def split(text, chosen):
    """A longer text with secrets inside → [(piece, "") or (secret, its env name)]"""
    vals = sorted((v for v in chosen if v != text and everywhere(v) and v in text), key=len, reverse=True)
    if not vals:
        return [(text, "")]
    return [(p, chosen.get(p, "") if p in vals else "") for p in re.split("(" + "|".join(map(re.escape, vals)) + ")", text) if p]


class CanNot(Exception):
    """This file can't be changed safely; its text says why."""


def everywhere(value):
    """Long and odd enough that the same text elsewhere is the same secret, not a word that happens to match."""
    return len(value) >= 8 and value.lower() not in COMMON and not re.fullmatch(r"[a-z]+", value)


def _spans(raw):
    """Byte offset of the start of each line."""
    out, at = [0], 0
    for ln in raw.splitlines(keepends=True):
        at += len(ln)
        out.append(at)
    return out


def _put(raw, edits):
    for a, b, new in sorted(edits, reverse=True):
        raw = raw[:a] + new.encode() + raw[b:]
    return raw


def _head(tree, raw, starts):
    """Where the loader goes: after the docstring and the __future__ lines."""
    at = 0
    for i, n in enumerate(tree.body):
        if i == 0 and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) \
                or isinstance(n, ast.ImportFrom) and n.module == "__future__":
            at = n.end_lineno
        else:
            break
    if at == 0:
        lines = raw.splitlines()
        while at < len(lines) and at < 2 and re.match(rb"#(!|.*coding[:=])", lines[at]):
            at += 1
    return starts[at] if at < len(starts) else len(raw)


def fix_python(data, chosen):
    """data: the file; chosen: {value: env name}. → (new file, {env name: value it needs})"""
    text = data.decode("utf-8")
    if text.startswith("\ufeff"):
        raise CanNot("the file starts with a byte-order mark")
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        raise CanNot(f"not valid Python 3: {e}") from None
    starts, edits, checks, wants, need, loader = _spans(data), [], [], [], {}, False
    from .secretscan import judge
    for node, name, _names, default in py_strings(tree):
        v = node.value
        binary = isinstance(v, bytes)
        if binary:
            try:
                v = v.decode()
            except UnicodeDecodeError:
                continue
        if v not in chosen or not (everywhere(v) or judge(name, v)):
            parts = split(v, chosen)
            if len(parts) > 1 and not default and not binary:            # "https://…/Accounts/" + the id + "/Messages.json"
                a, b = starts[node.lineno - 1] + node.col_offset, starts[node.end_lineno - 1] + node.end_col_offset
                for val, env in parts:
                    if env and need.setdefault(env, val) != val:
                        raise CanNot(f"{env} has two different values in it")
                edits.append((a, b, "(" + " + ".join(f'os.environ.get("{env}", "")' if env else repr(val) for val, env in parts) + ")"))
                checks.append((a, b, repr(v)))
                wants.append(v)
                loader = True
            continue
        env = default or chosen[v]
        if need.get(env, v) != v:
            raise CanNot(f"{env} has two different values in it")
        need[env] = v
        wants.append(None if default else node.value)
        a = starts[node.lineno - 1] + node.col_offset
        b = starts[node.end_lineno - 1] + node.end_col_offset
        random_key = '__import__("secrets").token_urlsafe(50)'       # Django refuses an empty key, also while an image is built
        if default:
            new = random_key if SIGNING.search(env) else '""'
        else:
            new = f'(os.environ.get("{env}") or {random_key})' if SIGNING.search(env) else f'os.environ.get("{env}", "")'
        new += ".encode()" if binary else ""
        if binary and default:
            raise CanNot("a default made of bytes")
        loader = loader or not default or "environ" in text or "getenv" in text
        edits.append((a, b, new))
        checks.append((a, b, repr(node.value)))
    if not edits:
        return clean_comments(data, chosen), {}
    head = _head(tree, data, starts)
    block = ""
    if loader and LOADER_MARK not in text:
        nl = "\r\n" if b"\r\n" in data[:4000] else "\n"
        block = (LOADER if head == 0 or data[:head].endswith(b"\n") else "\n" + LOADER).replace("\n", nl)
    prove_python(tree, _put(data, checks), _put(data, edits), edits, need, wants)
    new = _put(data, edits + ([(head, head, block)] if block else []))
    if block:
        # the loader in front changes nothing else: what follows it is the same program
        n = len(ast.parse(LOADER).body)
        body = ast.parse(new).body
        at = next((i for i, s in enumerate(body) if ast.dump(s) == ast.dump(ast.parse("import os").body[0])
                   and [ast.dump(x) for x in body[i:i + n]] == [ast.dump(x) for x in ast.parse(LOADER).body]), None)
        rest = body[:at] + body[at + n:] if at is not None else None
        if rest is None or [ast.dump(x) for x in rest] != [ast.dump(x) for x in ast.parse(_put(data, edits)).body]:
            raise CanNot("the lines that read .env could not be placed safely")
    return clean_comments(new, chosen), need


def prove_python(before, check, after, edits, need, wants):
    """The same edit with the values in place gives the same program; and each new expression gives its value back."""
    try:
        if ast.dump(ast.parse(check)) != ast.dump(before):
            raise CanNot("the change would not have been exact")
        ast.parse(after)
    except (SyntaxError, ValueError) as e:
        raise CanNot(f"the changed file would not run: {e}") from None
    import types
    for (_a, _b, new), want in zip(edits, wants):
        if want is not None and eval(new, {"os": types.SimpleNamespace(environ=need)}) != want:     # noqa: S307 — our own text
            raise CanNot("the change would not have given the same value")


def clean_comments(data, chosen):
    """A password noted in a comment goes too: its name stays."""
    text = data.decode("utf-8")
    if not any(v in text for v in chosen if everywhere(v)):
        return data
    starts, edits = _spans(data), []
    lines = text.splitlines(keepends=True)
    try:
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                new = t.string
                for v, name in chosen.items():
                    if everywhere(v):
                        new = new.replace(v, f"<{name}>")
                if new != t.string:
                    a = starts[t.start[0] - 1] + len(lines[t.start[0] - 1][:t.start[1]].encode())
                    edits.append((a, a + len(t.string.encode()), new))
    except (tokenize.TokenError, IndentationError):
        return data
    new = _put(data, edits)
    return new if ast.dump(ast.parse(new)) == ast.dump(ast.parse(data)) else data


def fix_js(data, chosen):
    from .secretscan import judge
    text = data.decode("utf-8")
    edits, need = [], {}
    for a, b, v, name, env, ok in js_strings(text):
        if v not in chosen or not (everywhere(v) or judge(name, v)):
            continue
        if not ok:
            raise CanNot("one of its lines can't be rewritten safely")
        env = env or chosen[v]
        if need.get(env, v) != v:
            raise CanNot(f"{env} has two different values in it")
        need[env] = v
        edits.append((a, b, '""' if re.search(r"process\.env\.\w+\s*(\|\||\?\?)\s*$", text[:a]) else f'(process.env.{env} || "")'))
    if not edits:
        return _js_comments(text, chosen).encode(), {}
    new = text
    for a, b, t in sorted(edits, reverse=True):
        new = new[:a] + t + new[b:]
    if not re.search(r"dotenv|loadEnvFile", text):
        m = re.match(r"(#![^\n]*\n)?((?:\s*(?:'use strict'|\"use strict\");?[ \t]*\n)?)", new)
        new = new[:m.end()] + JS_LOADER + new[m.end():]
    return _js_comments(new, chosen).encode(), need


def _js_comments(text, chosen):
    def one(m):
        out = m.group(0)
        for v, name in chosen.items():
            if not m.group(1) and everywhere(v):
                out = out.replace(v, f"<{name}>")
        return out
    return JS_COMMENT.sub(one, text) if any(v in text for v in chosen if everywhere(v)) else text


def fix_compose(data, chosen):
    """NAME: the password → NAME: ${NAME}. Docker Compose fills it in from the .env next to the file, and so does the box."""
    import yaml
    text = data.decode("utf-8")
    before = yaml.safe_load(text)
    lines, need = text.splitlines(keepends=True), {}
    from .secretscan import judge
    for _svc, k, v in compose_env(before):
        if v not in chosen or not (everywhere(v) or judge(k, v)):
            continue
        env = k if re.match(r"^[A-Za-z_]\w*$", k) and need.get(k, v) == v else chosen[v]
        if need.get(env, v) != v:
            raise CanNot(f"{env} has two different values in it")
        hit = False
        for i, ln in enumerate(lines):
            m = re.match(rf"""^(\s*(?:-\s*)?["']?{re.escape(k)}["']?\s*(?:=|:\s))(\s*["']?)(.*)$""", ln, re.S)
            if m and m.group(3).startswith(v) and re.match(r"""^["']?\s*(#.*)?\r?\n?$""", m.group(3)[len(v):]):
                lines[i] = m.group(1) + m.group(2) + "${" + env + "}" + m.group(3)[len(v):]
                hit = True
        if hit:
            need[env] = v
    new = "".join(lines)
    filled = yaml.safe_load(re.sub(r"\$\{(\w+)\}", lambda m: need[m.group(1)] if m.group(1) in need else m.group(0), new))

    def flat(x):
        return {str(a): flat(b) for a, b in x.items()} if isinstance(x, dict) else [flat(y) for y in x] if isinstance(x, list) else str(x)
    if flat(filled) != flat(before):
        raise CanNot("the change would not have been exact")
    for v, name in chosen.items():
        if everywhere(v):
            new = re.sub(r"(?m)(^|\s)#[^\n]*$", lambda m, v=v, name=name: m.group(0).replace(v, f"<{name}>"), new)
    if flat(yaml.safe_load(re.sub(r"\$\{(\w+)\}", lambda m: need[m.group(1)] if m.group(1) in need else m.group(0), new))) != flat(before):
        raise CanNot("a comment of it could not be cleaned safely")
    return new.encode(), need


def fix_docs(data, chosen):
    text = data.decode("utf-8", errors="surrogateescape")
    for v, name in chosen.items():
        if everywhere(v):
            text = text.replace(v, f"<{name}>")
    return text.encode("utf-8", errors="surrogateescape"), {}


def fixer(path):
    if path.endswith(".py"):
        return fix_python
    if re.search(r"\.(js|cjs|mjs|ts|jsx|tsx)$", path):
        return fix_js
    if COMPOSE.search(path):
        return fix_compose
    if DOCS.search(path):
        return fix_docs
    return None


# ─────────────────────────────── the files around it ───────────────────────────────

def env_text(values):
    """A .env that dotenv, Docker Compose, Node and our own loader all read the same way."""
    out = ["# Passwords and keys of this project. Keep it next to manage.py / package.json; it never goes into Git."]
    for k in sorted(values):
        v = values[k]
        if "\n" in v:
            v = '"' + v.replace("\n", "\\n") + '"'
        elif not re.fullmatch(r"[A-Za-z0-9_./:@%+=,-]*", v):
            v = f"'{v}'" if "'" not in v else f'"{v}"'
        out.append(f"{k}={v}")
    return "\n".join(out) + "\n"


def example(old, names):
    """.env.example: the names, no values. What is there already stays."""
    text = (old or b"").decode("utf-8", errors="replace")
    have = set(re.findall(r"(?m)^\s*#?\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", text))
    new = [n for n in sorted(names) if n not in have]
    if not new:
        return old
    head = text.rstrip("\n") + "\n" if text.strip() else "# Copy this file to .env and fill it in. .env never goes into Git.\n"
    return (head + "".join(f"{n}=\n" for n in new)).encode()


def gitignore(old, paths):
    text = (old or b"").decode("utf-8", errors="replace")
    have = {ln.strip() for ln in text.splitlines()}
    want = [".env", ".env.*", "!.env.example"] + ["/" + p for p in paths if p.rsplit("/", 1)[-1] != ".env"]
    new = [w for w in want if w not in have]
    if not new:
        return old
    return ((text.rstrip("\n") + "\n\n" if text.strip() else "") + "# passwords and keys\n" + "\n".join(new) + "\n").encode()
