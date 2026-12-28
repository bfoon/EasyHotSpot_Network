"""What EasyCode knows about code without any AI: mistakes, weak spots (the finders of Code security), names, where
something is defined and used, and search. It reads the copy of the files; nothing of the project is run."""
import ast
import json
import re
import subprocess
import warnings

from . import files as F

SEV = {"critical": "error", "high": "warning", "medium": "warning", "low": "info"}


def check(d, path, text):
    """→ [{"line", "col", "end", "sev": error warning info, "msg", "src", "how"}]"""
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    out = []

    def add(line, col, sev, msg, src, end=0, how=""):
        out.append({"line": max(1, int(line or 1)), "col": max(1, int(col or 1)), "end": end, "sev": sev, "msg": msg[:400], "src": src, "how": how[:400]})
    if len(text) > 600_000:
        return out
    if ext == "py":
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(text)
        except SyntaxError as e:
            add(e.lineno, e.offset, "error", e.msg[:1].upper() + e.msg[1:], "Python", (e.end_offset or 0) if e.end_lineno == e.lineno else 0)
            return out
        except (ValueError, RecursionError):
            return out
        try:
            from pyflakes import checker, messages
            bad = (messages.UndefinedName, messages.UndefinedLocal, messages.UndefinedExport, messages.ReturnOutsideFunction, messages.DuplicateArgument)
            for m in checker.Checker(tree, path).messages:
                if path.endswith("__init__.py") and isinstance(m, messages.UnusedImport):
                    continue
                add(m.lineno, m.col + 1, "error" if isinstance(m, bad) else "hint" if isinstance(m, (messages.UnusedImport, messages.UnusedVariable)) else "warning", m.message % m.message_args, "Python")
        except ImportError:
            pass
        except Exception:                                      # noqa: BLE001 — a checker that trips over odd code says nothing
            return out
    elif ext == "json" and not path.endswith(("tsconfig.json", "jsconfig.json", ".vscode/settings.json")):
        try:
            json.loads(text or "null")
        except ValueError as e:
            add(getattr(e, "lineno", 1), getattr(e, "colno", 1), "error", getattr(e, "msg", str(e)), "JSON")
    elif ext in ("yml", "yaml"):
        import yaml
        try:
            for _ in yaml.parse(text, Loader=yaml.SafeLoader):
                pass
        except yaml.YAMLError as e:
            m = getattr(e, "problem_mark", None)
            add(m.line + 1 if m else 1, m.column + 1 if m else 1, "error", str(getattr(e, "problem", "") or "This is not YAML"), "YAML")
    out += weak(path, text, ext)
    return out[:300]


def weak(path, text, ext):
    from apps.codeintel.services import pycode, textcode
    rows = []
    try:
        if ext == "py":
            p = pycode.Project({path: text})
            rows = p.run()
            for m in p.mods.values():
                rows = rows + pycode.settings(m) + pycode.classes(m)
        else:
            rows = textcode.look(path, text, "{%" in text)
    except (RecursionError, re.error, ValueError):
        return []
    return [{"line": r["line"], "col": 1, "end": 0, "sev": SEV.get(r["level"], "info"), "msg": r["title"] + ". " + r["why"], "src": "Security", "how": r["how"]} for r in rows if r["level"] in ("critical", "high", "medium") and (r["sure"] != "maybe" or r["level"] == "critical")]


# ------------------------------------------------------------------ Python, by jedi (it reads, and never runs, the code)
def python(d, op, path, text, line, col):
    try:
        import jedi
    except ImportError:
        return {"off": True}
    jedi.settings.cache_directory = str(F.home(d).parent / ".jedi")
    top = F.root(d)
    if len(text) > 400_000:
        return {}
    s = jedi.Script(code=text, path=F.local(d, path), project=jedi.Project(top, smart_sys_path=True), environment=jedi.InterpreterEnvironment())
    rows = text.split("\n")
    line = max(1, min(int(line), len(rows)))
    col = max(0, min(int(col), len(rows[line - 1])))

    def place(n):
        p = n.module_path
        try:
            rel = str(p.relative_to(top)) if p else ""
        except ValueError:
            return None
        return {"path": rel, "line": n.line or 1, "col": (n.column or 0) + 1, "len": len(n.name), "text": n.get_line_code().strip()[:200]} if rel and n.line else None
    try:
        if op == "complete":
            return {"items": [{"label": c.name, "kind": c.type, "add": c.name_with_symbols} for c in s.complete(line, col)[:120]]}
        if op == "hover":
            for n in s.help(line, col)[:1]:
                sig = "\n".join(x.to_string() for x in n.get_signatures()[:3])
                return {"title": sig or f"{n.type} {n.full_name or n.name}", "doc": n.docstring(raw=True)[:1200]}
            return {}
        if op == "signature":
            return {"items": [{"label": x.to_string(), "params": [p.to_string() for p in x.params], "at": x.index, "doc": x.docstring(raw=True)[:400]} for x in s.get_signatures(line, col)[:3]]}
        if op == "def":
            return {"places": [x for x in (place(n) for n in s.goto(line, col, follow_imports=True, follow_builtin_imports=False) or s.infer(line, col)) if x]}
        if op == "refs":
            return {"places": [x for x in (place(n) for n in s.get_references(line, col, include_builtins=False)[:300]) if x]}
    except Exception as e:                                     # noqa: BLE001 — half-written code: no help this time
        return {"note": type(e).__name__}
    return {}


# ------------------------------------------------------------------ names, search
NAMES = {
    "py": r"^(?P<i>\s*)(?:async\s+)?(?P<k>def|class)\s+(?P<n>\w+)", "js": r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:(?P<k>function|class)\s*\*?\s+(?P<n>[\w$]+)|(?:const|let|var)\s+(?P<m>[\w$]+)\s*=\s*(?:async\s*)?(?:\(|function|[\w$]+\s*=>))",
    "php": r"^\s*(?:(?:public|private|protected|static|abstract|final)\s+)*(?P<k>function|class|interface|trait)\s+(?P<n>\w+)", "go": r"^(?P<k>func|type)\s+(?:\([^)]*\)\s*)?(?P<n>\w+)",
    "java": r"^\s*(?:(?:public|private|protected|static|final|abstract|override|suspend|data|open)\s+)+(?:(?P<k>class|interface|enum|fun)\s+(?P<n>\w+)|[\w<>\[\], ?]+\s+(?P<m>\w+)\s*\()", "rb": r"^\s*(?P<k>def|class|module)\s+(?P<n>[\w.?!:]+)",
    "rs": r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?P<k>fn|struct|enum|trait|mod)\s+(?P<n>\w+)", "dart": r"^\s*(?:abstract\s+)?(?:(?P<k>class|mixin|enum|extension)\s+(?P<n>\w+)|(?:static\s+)?[\w<>?,\[\] ]+\s+(?P<m>\w+)\s*\([^;]*\)\s*(?:async\s*)?\{)",
    "css": r"^\s*(?P<k>)(?P<n>[.#][\w-]+)[^;{]*\{", "html": r"(?P<k>)\bid=[\"'](?P<n>[\w-]+)[\"']", "sql": r"(?i)^\s*create\s+(?:or\s+replace\s+)?(?P<k>table|view|function|index)\s+(?:if\s+not\s+exists\s+)?(?P<n>[\w.\"]+)", "sh": r"^\s*(?P<k>)(?P<n>[\w-]+)\s*\(\)\s*\{", "md": r"^(?P<k>#+)\s+(?P<n>.+)"}
SAME = {"jsx": "js", "ts": "js", "tsx": "js", "mjs": "js", "cjs": "js", "vue": "js", "svelte": "js", "kt": "java", "cs": "java", "scss": "css", "htm": "html", "bash": "sh"}


def names(text, path):
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    rx = NAMES.get(SAME.get(ext, ext))
    if not rx:
        return []
    c, out = re.compile(rx), []
    for i, ln in enumerate(text.split("\n")[:20000], 1):
        m = c.search(ln[:400])
        if m:
            g = m.groupdict()
            n = g.get("n") or g.get("m")
            if n and n not in ("if", "for", "while", "switch", "return", "catch"):
                out.append({"n": n[:120], "k": g.get("k") or "", "line": i, "deep": len(g.get("i") or "") // 4})
    return out


def symbols(d, q, limit=80):
    """Names in the whole project that fit (Ctrl+T)."""
    q, hit = q.lower(), []
    for p in _texts(d):
        ext = p.rsplit(".", 1)[-1].lower() if "." in p else ""
        if SAME.get(ext, ext) not in NAMES or ext in ("md", "css", "scss", "html"):
            continue
        for n in names(_text(d, p), p):
            low = n["n"].lower()
            if q in low:
                hit.append((low != q, not low.startswith(q), len(low), p.count("/"), {**n, "path": p}))
    return [h[4] for h in sorted(hit, key=lambda h: h[:4])[:limit]]


def _texts(d, most=4000):
    out = []
    for p, v in (F._index(d) or F._walk(d)["files"]).items():
        if v[1] < 400_000 and not re.search(r"\.(min\.(js|css)|map|lock|svg|png|jpe?g|gif|webp|ico|woff2?|ttf|pdf|zip|gz|mp[34]|sqlite3?|db|po|mo)$|(^|/)(vendor|dist|build)/", p):
            out.append(p)
            if len(out) >= most:
                break
    return out


def _text(d, p):
    try:
        return F.local(d, p).read_text(errors="replace")
    except OSError:
        return ""


def search(d, q, regex=False, case=False, word=False, where="", most=2000):
    """→ {"files": [{"path", "hits": [[line, text, col]]}], "n", "more"}"""
    if not q:
        return {"files": [], "n": 0, "more": False}
    args = ["git", "grep", "--no-index", "-n", "-I", "--column", "-z", "--no-color", "-P" if regex else "-F", "--max-count=200"]
    args += ([] if case else ["-i"]) + (["-w"] if word else []) + ["-e", q[:500], "--"]
    args += [x if any(c in x for c in "*?[") else f"{x.strip('/')}" for x in re.split(r"[,\s]+", where) if x and not x.startswith(("-", ":", "/")) and ".." not in x] or ["."]
    args += [f":(exclude,glob)**/{x}/**" for x in sorted(F.SKIP)] + [":(exclude)*.min.js", ":(exclude)*.map", ":(exclude)package-lock.json"]
    try:
        r = subprocess.run(args, cwd=F.root(d), capture_output=True, timeout=12, env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent", "GIT_CEILING_DIRECTORIES": str(F.home(d))})
    except subprocess.TimeoutExpired:
        raise F.FileError("That takes too long: search for something more exact.") from None
    if r.returncode > 1:
        raise F.FileError("This pattern cannot be searched: " + r.stderr.decode(errors="replace").strip()[-160:])
    by, n = {}, 0
    for ln in r.stdout.decode(errors="replace").split("\n"):
        p = ln.split("\0")
        if len(p) < 4:
            continue
        n += 1
        if n <= most:
            by.setdefault(p[0], []).append([int(p[1]), p[3][:400], int(p[2])])
    return {"files": [{"path": k, "hits": v} for k, v in by.items()], "n": n, "more": n > most}


def replace(d, q, new, regex=False, case=False, word=False, paths=()):
    """In these files, everywhere. → how many places in how many files"""
    try:
        rx = re.compile((r"\b" if word else "") + (q if regex else re.escape(q)) + (r"\b" if word else ""), (0 if case else re.I) | re.M)
        n = k = 0
        for p in paths[:500]:
            t = F.text_of(d, p)
            t2, m = rx.subn(new if regex else lambda _m: new, t)
            if m:
                F.write(d, p, t2)
                n, k = n + m, k + 1
        return n, k
    except re.error as e:
        raise F.FileError(f"This pattern does not work: {e}") from None
