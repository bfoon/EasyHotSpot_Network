"""Repairs the box can write itself: small, known ones. Each is tried on a copy of the file first — it must still be a valid
file, and the finder must no longer find it. They come as a merge request: a person reads them, and merges."""
import ast
import re

from django.db import transaction
from django.utils import timezone

from apps.forge.models import MergeRequest, Repo
from apps.forge.services import git as G

from . import pycode, textcode


def _env_debug(text, ln):
    new = re.sub(r"^(\s*DEBUG\s*(?::\s*bool\s*)?=\s*)True\b", r'\1os.environ.get("DEBUG", "") == "1"', ln)
    if new != ln and not re.search(r"(?m)^import os\b", text):
        return new, "import os"
    return new, ""


def _tls(text, ln):
    new = re.sub(r",\s*verify\s*=\s*False\b", "", ln)
    return re.sub(r"\bverify\s*=\s*False\s*,\s*", "", new), ""


FIX = {
    "yaml": (lambda t, ln: (re.sub(r"\byaml\.(unsafe_load|full_load|load)\((.+?)(,\s*(Loader\s*=\s*)?yaml\.\w*Loader)?\)", r"yaml.safe_load(\2)", ln, count=1), ""), "Reads YAML in the safe way"),
    "tar": (lambda t, ln: (re.sub(r"\.extractall\(\s*\)", '.extractall(filter="data")', re.sub(r"\.extractall\(([^()]+)\)", r'.extractall(\1, filter="data")', ln, count=1)), ""), "Archives can no longer write outside their folder"),
    "tls": (_tls, "Checks the other side's certificate"),
    "debug": (_env_debug, "Debug is on only where DEBUG=1 is set"),
}


def can(f):
    """May the box write this repair? (The finding itself decides; whether it really works is tried in make().)"""
    if f.status != "open" or f.source != "code":
        return False
    if f.rule == "csrf-form":
        return True
    if f.rule == "debug":
        return bool(re.match(r"DEBUG\s*(:\s*bool\s*)?=\s*True\b", f.code))
    return f.rule in ("yaml", "tar", "tls") and f.path.endswith(".py")


def one(path, text, rule, line):
    """→ the new text, or None when it did not work out"""
    rows = text.split("\n")
    if not 0 < line <= len(rows):
        return None
    if rule == "csrf-form":
        pos = sum(len(r) + 1 for r in rows[:line - 1])
        m = re.compile(r"<form\b[^>]*method\s*=\s*[\"']?post[^>]*>", re.I | re.S).search(text, pos)
        if not m:
            return None
        new = text[:m.end()] + "{% csrf_token %}" + text[m.end():]
        left = [r for r in textcode.template(path, new) if r["rule"] == rule]
        return new if len(left) < len([r for r in textcode.template(path, text) if r["rule"] == rule]) else None
    before = _count(path, text, rule)
    for i in range(line - 1, min(line + 8, len(rows))):           # a call may go over several lines
        got, need = FIX[rule][0](text, rows[i])
        if got == rows[i]:
            continue
        new = "\n".join(rows[:i] + [got] + rows[i + 1:])
        if need:
            new = _import(new, need)
        try:
            ast.parse(new)
        except (SyntaxError, ValueError):
            return None
        return new if _count(path, new, rule) < before else None
    return None


def _count(path, text, rule):
    p = pycode.Project({path: text})
    rows = p.run()
    for m in p.mods.values():
        rows = rows + pycode.settings(m)
    return sum(1 for r in rows if r["rule"] == rule)


def _import(text, line):
    """After the docstring and __future__ lines."""
    at = 0
    for n in ast.parse(text).body:
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) or isinstance(n, ast.ImportFrom) and n.module == "__future__":
            at = n.end_lineno
            continue
        break
    rows = text.split("\n")
    return "\n".join(rows[:at] + [line] + rows[at:])


def make(repo, findings, by="", email=""):
    """A branch with the repairs and a merge request for it. → (the merge request or None, done, not done)"""
    head = G.resolve(repo, repo.default_branch)
    texts, done, not_done = {}, [], []
    # from the bottom of each file up: the lines above keep their numbers
    for f in sorted((f for f in findings if can(f)), key=lambda f: (f.path, -f.line)):
        if f.path not in texts:
            try:
                data, size = G.blob(repo, head, f.path)
                texts[f.path] = data.decode() if len(data) == size else None
            except (G.GitError, UnicodeDecodeError):
                texts[f.path] = None
        new = one(f.path, texts[f.path], f.rule, f.line) if texts[f.path] is not None else None
        if new is None:
            not_done.append(f)
        else:
            texts[f.path] = new
            done.append(f)
    if not done:
        return None, done, not_done
    paths = {f.path for f in done}
    branch = "security/" + timezone.now().strftime("%Y%m%d-%H%M%S")
    lines = [f"- `{f.path}`: {FIX[f.rule][1] if f.rule in FIX else 'The form has its security token'}" for f in reversed(done)]
    G.commit_files(repo, branch, {p: texts[p].encode() for p in paths}, "Repair " + ("a weak spot" if len(done) == 1 else f"{len(done)} weak spots") + " found by Code security", by or "EasyHotSpot", email, start=repo.default_branch)
    notes = "\n\nThe box checked that the files are still valid and that it no longer finds these. It did not start your app: read the change, and let your tests run, before you merge."
    if any(f.rule == "debug" for f in done):
        notes += "\n\nDEBUG: on your own computer set DEBUG=1 in .env to see error pages as before."
    if any(f.rule == "tls" for f in done):
        notes += "\n\nCertificates: if the other server has a self-signed one, the connection is now refused. Then give that certificate with verify=\"/path/ca.pem\"."
    with transaction.atomic():
        r = Repo.objects.select_for_update().get(pk=repo.pk)
        number, r.next_mr = r.next_mr, r.next_mr + 1
        r.save(update_fields=["next_mr"])
        mr = MergeRequest.objects.create(repo=repo, number=number, title=f"Security: {len(done)} repair{'s' if len(done) > 1 else ''}", source=branch, target=repo.default_branch,
                                         description="\n".join(lines) + notes, author=by or "EasyHotSpot")
    return mr, done, not_done
