"""Is this code whole? What the live stream asks before it sends: nothing half typed, nothing broken that was not broken
before, no password on the way. It only reads; nothing of the project is run here."""
import re

from apps.forge.services import leaks
from apps.forge.services import secretscan as S

from . import files as F
from . import gitty, mind, smart

JUNK = re.compile(r"(^|/)(node_modules|\.venv|venv|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.idea|\.gradle|\.dart_tool)/|\.(py[co]|log|sqlite3?|db|sqlite3?-(wal|shm|journal)|tmp|swp|bak)$|(^|/)(\.DS_Store|Thumbs\.db)$", re.I)
BIG = 5_000_000
CLASH = re.compile(r"^<{7} .+$[\s\S]*?^={7}$[\s\S]*?^>{7} .+$", re.M)
BRACKETS = re.compile(r"\.([mc]?[jt]s|[jt]sx|css|scss)$", re.I)
PAIR = {")": "(", "]": "[", "}": "{"}
TAGS = "if for block with autoescape filter spaceless ifchanged cache blocktrans blocktranslate verbatim comment".split()


def pick(d, st):
    """The changes that go along, and the ones that stay here with the reason."""
    take, left = [], []
    for f in st["files"]:
        p, why = f["path"], ""
        if f["s"] != "D":
            if mind.secret(p):
                why = "holds passwords"
            elif JUNK.search(p):
                why = "is made by a program"
            else:
                try:
                    if F.local(d, p).stat().st_size > BIG:
                        why = "is larger than 5 MB"
                except (OSError, F.FileError):
                    if p in (F._index(d) or {}):               # too large for the copy on the box
                        why = "is very large"
        if why:
            left.append({"path": p, "why": why})
        else:
            take.append(f)
    return take, left


def brackets(text, css=False, slashes=True):
    """→ (line, what is wrong) or None. Strings, comments, templates and patterns are stepped over."""
    stack, i, n, line, last = [], 0, len(text), 1, ""
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        two = text[i:i + 2]
        if two == "/*":
            j = text.find("*/", i + 2)
            if j < 0:
                return line, "This comment is not closed"
            line += text.count("\n", i, j)
            i = j + 2
            continue
        if two == "//" and slashes and (not css or text[i - 1:i] != ":"):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                if text[j] == "\\":
                    if text[j + 1:j + 2] == "\n":
                        line += 1
                    j += 1
                j += 1
            i = j + 1 if j < n and text[j] == c else j          # an apostrophe in words ends with its line
            last = c
            continue
        if c == "`" and not css:
            stack.append(("`", line))
            i, line = _words(text, i + 1, line)
            if i >= n:
                return stack[-1][1], "This text in ` ` is not closed"
            if text[i] == "`":
                stack.pop()
                i, last = i + 1, "`"
            else:
                stack.append(("${", line))
                i, last = i + 2, "{"
            continue
        if c == "/" and not css and (last in "(,=:[!&|?{};+-*%<>~^" or not last or re.search(r"\b(return|typeof|case|in|of|do|else)\s*$", text[max(0, i - 12):i])):
            j, inside = i + 1, False
            while j < n and text[j] != "\n" and (inside or text[j] != "/"):
                if text[j] == "\\":
                    j += 1
                elif text[j] == "[":
                    inside = True
                elif text[j] == "]":
                    inside = False
                j += 1
            if j < n and text[j] == "/":
                i, last = j + 1, "/r"
                continue
        if c in "([{":
            stack.append((c, line))
        elif c in ")]}":
            if stack and stack[-1][0] == "${" and c == "}":      # back in the text of a template
                stack.pop()
                i, line = _words(text, i + 1, line)
                if i >= n:
                    return stack[-1][1], "This text in ` ` is not closed"
                if text[i] == "`":
                    stack.pop()
                    i, last = i + 1, "`"
                else:
                    stack.append(("${", line))
                    i, last = i + 2, "{"
                continue
            if not stack or stack[-1][0] != PAIR[c]:
                return line, f"There is a {c} too many here" if not stack else f"{c} does not fit to the {stack[-1][0]} of line {stack[-1][1]}"
            stack.pop()
        if not c.isspace():
            last = c
        i += 1
    if stack:
        return stack[-1][1], f"The {stack[-1][0]} of this line is not closed"
    return None


def _words(text, i, line):
    """The words of a `template` from i on: stops at ` or ${."""
    while i < len(text):
        if text[i] == "\\":
            i += 1
        elif text[i] == "`" or text.startswith("${", i):
            break
        if text[i:i + 1] == "\n":
            line += 1
        i += 1
    return i, line


def template(text):
    """Pages: {% if %} without its end, a script or a comment that is not closed."""
    x = re.sub(r"\{%-?\s*(comment|verbatim)\b.*?%\}.*?\{%-?\s*end\1\s*-?%\}", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
    stack = []
    for m in re.finditer(r"\{%-?\s*(\w+)[^%]*?-?%\}", x):
        k, line = m.group(1), x.count("\n", 0, m.start()) + 1
        if k in TAGS:
            stack.append((k, line))
        elif k.startswith("end") and k[3:] in TAGS:
            if not stack or stack[-1][0] != k[3:]:
                return line, f"{{% {k} %}} has no beginning here" if not stack else f"{{% {stack[-1][0]} %}} of line {stack[-1][1]} is still open here"
            stack.pop()
    if stack:
        return stack[-1][1], f"{{% {stack[-1][0]} %}} has no {{% end{stack[-1][0]} %}}"
    for name in ("script", "style"):
        opened = [m.start() for m in re.finditer(rf"<{name}\b", x, re.I)]
        if len(opened) > len(re.findall(rf"</{name}\s*>", x, re.I)):
            return x.count("\n", 0, opened[-1]) + 1, f"This <{name}> is not closed"
    at = x.rfind("<!--")
    if at >= 0 and "-->" not in x[at:]:
        return x.count("\n", 0, at) + 1, "This comment is not closed"
    return None


def shape(path, text):
    m = CLASH.search(text)
    if m and not path.endswith((".md", ".rst", ".txt")):
        return text.count("\n", 0, m.start()) + 1, "Two versions of these lines are still here"
    if len(text) > 600_000 or re.search(r"\.min\.(js|css)$", path):
        return None
    if BRACKETS.search(path):
        css = path.lower().endswith(("css",))
        return brackets(text, css, not path.lower().endswith(".css"))
    if path.lower().endswith((".html", ".htm", ".jinja", ".j2", ".vue", ".svelte")):
        return template(text)
    return None


def broken(d, paths):
    """The mistakes that are new since the last commit. What was wrong before does not stop anybody."""
    out = []
    for p in paths:
        try:
            text = F.text_of(d, p)
        except F.FileError:
            continue
        rows = [{"path": p, "line": m["line"], "msg": m["msg"]} for m in smart.check(d, p, text) if m["sev"] == "error" and m["src"] != "Security"]
        got = shape(p, text)
        if got:
            rows.append({"path": p, "line": got[0], "msg": got[1]})
        if not rows:
            continue
        old = gitty.original(d, p)
        if old:
            before = {m["msg"] for m in smart.check(d, p, old) if m["sev"] == "error"}
            if shape(p, old):
                before |= {got[1]} if got else set()             # odd, but it was so before
            rows = [r for r in rows if r["msg"] not in before]
        out += rows[:5]
    return out[:20]


def secrets(d, paths):
    """Passwords and keys that would leave with these files. No values, only where they are."""
    ok, out = set(d.ws.repo.leaks_ok or []), []
    try:
        package = F.text_of(d, "package.json")
    except F.FileError:
        package = ""
    for p in paths:
        if not S.wanted(p):
            continue
        try:
            data = F.local(d, p).read_bytes()
        except (OSError, F.FileError):
            continue
        rows = [f for f in S.scan_file(p, data, S.server_js(p, package)) if f["sure"]]
        if not rows:
            continue
        there = {f["value"] or f["path"] for f in S.scan_file(p, gitty.original(d, p).encode(), S.server_js(p, package))}
        out += [{"path": p, "line": f["line"], "msg": f"A {f['what']}" + (f" ({f['env']})" if f["env"] else "")} for f in rows
                if (f["value"] or f["path"]) not in there and leaks.mark(f["value"] or f["path"]) not in ok]
    return out[:20]
