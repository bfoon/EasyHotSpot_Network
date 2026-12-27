"""One look at a project: read its files from Git (nothing is run), let every finder look, compare with the last time,
and tell somebody about what is new and serious."""
import datetime
import hashlib
import logging
import re
import time

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.forge.services import git as G
from apps.forge.services import leaks
from apps.forge.services.secretscan import SKIP_DIR

from ..models import CodeScan, CodeSettings, Finding
from . import deps, pycode, rules, textcode, understand

log = logging.getLogger("ehs.codeintel")
MAX_FILES, MAX_SIZE, MAX_ALL = 6000, 700_000, 60_000_000
SKIP = re.compile(r"(\.min\.(js|css)|\.map|\.svg|\.po|\.mo|\.ipynb|\.csv|\.sum|\.snap|\.g\.dart|\.freezed\.dart|\.pb\.go|_pb2\.py|\.pdf|\.png|\.jpe?g|\.gif|\.webp|\.ico|\.woff2?|\.ttf|\.zip|\.gz|\.mp[34]|\.sqlite3?|\.db)$|"
                  r"(^|/)(bootstrap|jquery|vue|react|leaflet|chart|htmx|alpine)[\w.-]*\.js$", re.I)
STAGES = ("Reading the files", "Following your visitors' data", "Who may open what", "Pages, scripts and Docker", "Libraries with known holes", "Passwords in the code", "What it does, and why", "Comparing with last time")


# ------------------------------------------------------------------ progress, for the radar
def _key(repo):
    return f"codeintel:{repo.pk}"


def progress(repo):
    p = cache.get(_key(repo)) or {}
    if p.get("state") == "running" and time.time() - p.get("beat", 0) > 1900:
        p["state"] = "failed"
    return p


def busy(repo):
    return progress(repo).get("state") in ("running", "waiting")


class Steps:
    def __init__(self, repo, stages, title):
        self.repo, self.d = repo, {"state": "running", "title": title, "stages": list(stages), "at": 0, "files": 0, "blips": [], "note": "", "beat": time.time()}
        self.put()

    def put(self):
        self.d["beat"] = time.time()
        cache.set(_key(self.repo), self.d, 6 * 3600)

    def go(self, i, note=""):
        self.d.update(at=i, note=note)
        self.put()

    def saw(self, rows):
        self.d["blips"] += [{"level": r["level"], "title": r["title"], "path": r["path"], "area": r["area"]} for r in rows][:200]
        self.d["blips"] = self.d["blips"][:300]
        self.put()

    def end(self, state, text=""):
        self.d.update(state=state, note=text[:300], at=len(self.d["stages"]))
        self.put()


def waiting(repo, stages=STAGES, title="Waiting for its turn"):
    cache.set(_key(repo), {"state": "waiting", "title": title, "stages": list(stages), "at": -1, "files": 0, "blips": [], "note": "", "beat": time.time()}, 1800)


# ------------------------------------------------------------------ the files
MASK = re.compile(r"""((?:password|passwd|passwort|pwd|secret|token|api_?key|access_?key|private_?key|auth)\w*["']?\s*[\]:=]\s*=?\s*[rbf]?)(["'])(?:(?!\2).){4,}\2""", re.I)
URLPW = re.compile(r"(://[^:/\s@]+:)[^@\s]+(@)")


def mask(text):
    """Never show or keep a password that stands next to a finding."""
    return URLPW.sub(r"\1•••\2", MASK.sub(r"\1\2•••\2", text or ""))


def read(repo, sha):
    """→ ({path: text} of Python, {path: text} of the rest, {path: lines}, left out)"""
    want, total, left = {}, 0, 0
    for p, (blob, size) in leaks.files_at(repo, sha).items():
        if SKIP_DIR.search(p) and not deps.NAMES.search(p) or SKIP.search(p):
            continue
        big = size > (8_000_000 if deps.NAMES.search(p) else MAX_SIZE)
        if big or len(want) >= MAX_FILES or total + size > MAX_ALL:
            left += 1
            continue
        total += size
        want.setdefault(blob, []).append(p)
    py, tx, lines = {}, {}, {}
    for blob, data in leaks.blobs(repo, list(want)):
        if b"\0" in data[:4000]:
            continue
        try:
            t = data.decode()
        except UnicodeDecodeError:
            t = data.decode("latin-1")
        for p in want[blob]:
            lines[p] = t.count("\n") + 1
            (py if p.endswith(".py") else tx)[p] = t
    return py, tx, lines, left


def analyse(py, tx, lines, history=(), online=True, st=None):
    """The whole look, on texts. → (findings, data, the parts that were looked at)"""
    def step(i, note=""):
        if st:
            st.go(i, note)

    def saw(new):
        if st:
            st.saw(new)
        return new
    step(1, f"{len(py)} Python files")
    proj = pycode.Project(py)
    rows = saw(proj.run())
    step(2)
    text = "\n".join(m.text for p, m in proj.mods.items() if "settings" in p or "MIDDLEWARE" in m.text)
    mids = re.findall(r"[\"']([\w.]+Middleware)[\"']", text)
    # an own middleware that sends everybody to the sign-in page guards every address
    gate = any(re.search(r"class \w*Middleware.*", m.text) and re.search(r"is_authenticated", m.text) and re.search(r"redirect|LOGIN_URL|401|403", m.text)
               and any(x.rsplit(".", 1)[-1] in m.classes for x in mids) for m in proj.mods.values())
    gate = gate or any("LoginRequired" in x for x in mids)
    api = bool(re.search(r"DEFAULT_PERMISSION_CLASSES[^\]]*(IsAuthenticated|IsAdmin|DjangoModel)", text))
    more = []
    for m in proj.mods.values():
        more += pycode.settings(m) + pycode.classes(m)
    data, _routes = understand.look(proj, tx, lines, list(history), lambda routes: more.extend(pycode.doors(proj, routes, gate, api)))
    data["gate"] = gate
    rows += saw(more)
    step(3, f"{len(tx)} other files")
    more = []
    for p, t in tx.items():
        try:
            more += textcode.look(p, t, data["django"])
        except RecursionError:
            log.warning("too deep: %s", p)
    rows += saw(more)
    looked = {"code"}
    step(4)
    found, info = deps.look({p: t for p, t in {**tx}.items() if deps.NAMES.search(p)}, online)
    if found is not None and online:
        rows += saw(found)
        looked.add("library")
    data["libs"] = info
    step(6)
    langs = {}
    for p, n in lines.items():
        la = understand.LANG.get(p.rsplit(".", 1)[-1].lower()) if "." in p else None
        if la:
            langs[la] = langs.get(la, 0) + n
    data["langs"] = sorted(langs.items(), key=lambda x: -x[1])[:8]
    code = {p: n for p, n in lines.items() if "." in p and p.rsplit(".", 1)[-1].lower() in understand.LANG}
    says = {}
    for p in sorted(code, key=lambda p: -code[p])[:400]:
        says[p] = understand.says(p, proj.mods.get(p), tx.get(p, "")[:600])
    data["files"] = [{"path": p, "lines": code[p], "says": says[p]} for p in says]
    data.update(total_lines=sum(code.values()), total_files=len(lines), broken=proj.broken[:20])
    seen, out = set(), []
    for r in rows:
        k = (r["rule"], r["path"], r["line"], r["title"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out, data, looked


def fingerprints(rows):
    """Its rule, file and code, not its line: the same weakness is known again when code above it grows."""
    n = {}
    for r in rows:
        base = f"{r['source']}|{r['rule']}|{r['path']}|{re.sub(r'\s+', '', r['code'])}|{r['title'] if r['source'] == 'library' else ''}"
        n[base] = n.get(base, 0) + 1
        r["fp"] = hashlib.sha256(f"{base}|{n[base]}".encode()).hexdigest()[:40]
    return rows


def secret_rows(repo):
    """What the project's Secrets page knows already: named here, repaired there."""
    out = []
    for r in leaks.open_rows(repo):
        out.append(rules.found("secret", r["path"], r.get("line", 0), f"{r.get('env') or r.get('what') or 'secret'} = •••", "sure", source="secret", title=f"A {r.get('what') or 'password'} in the code",
                               links=[{"id": "Secrets", "url": f"/forge/r/{repo.name}/secrets/"}]))
    return out


def blame(repo, sha, path, line):
    """The commit that wrote this line."""
    if not line:
        return {}
    try:
        t = G.git(repo, "blame", "-L", f"{line},{line}", "--porcelain", sha, "--", path, timeout=20)
    except G.GitError:
        return {}
    g = {k: v for k, _s, v in (x.partition(" ") for x in t.split("\n")[1:])}
    try:
        when = datetime.datetime.fromtimestamp(int(g.get("author-time", 0)), datetime.timezone.utc).date().isoformat()
    except ValueError:
        when = ""
    return {"sha": t[:10], "who": g.get("author", "")[:80], "when": when, "text": g.get("summary", "")[:160]}


def keep(repo, rows, looked, scan):
    """Compare with what is known. → (new rows, how many are repaired)"""
    now = timezone.now()
    fingerprints(rows)
    known = {f.fp: f for f in Finding.objects.filter(repo=repo)}
    new, here = [], set()
    for r in rows:
        here.add(r["fp"])
        f = known.get(r["fp"])
        if f is None:
            f = Finding(repo=repo, fp=r["fp"])
            new.append(f)
        elif f.status == "fixed":                                # it came back
            f.status, f.closed = "open", None
            new.append(f)
        for k in ("source", "rule", "level", "sure", "area", "cwe", "line", "flow"):
            setattr(f, k, r[k])
        f.title, f.path, f.fn, f.why, f.how = r["title"][:200], r["path"][:500], (r["fn"] or "")[:160], r["why"][:2000], r["how"][:2000]
        f.code, f.links, f.seen = mask(r["code"])[:400], r.get("links", []), now
        f.flow = [{**s, "text": mask(s["text"])[:200]} for s in r["flow"]]
        known[r["fp"]] = f
    for i, f in enumerate(f for f in new if f.source == "code" and not f.since):
        if i < 80 and scan.sha:
            f.since = blame(repo, scan.sha, f.path, f.line)
    with transaction.atomic():
        for fp in here:
            known[fp].save()
        gone = Finding.objects.filter(repo=repo, status="open", source__in=looked).exclude(fp__in=here)
        fixed = gone.update(status="fixed", closed=now)
        Finding.objects.filter(repo=repo, status="fixed", closed__lt=now - datetime.timedelta(days=365)).delete()
    return [f for f in new if f.status == "open"], fixed


def tally(repo):
    """The score of a project now. → (score, grade, counts)"""
    rows = list(Finding.objects.filter(repo=repo, status="open").values("level", "sure"))
    counts = {k: 0 for k in rules.LEVELS}
    for r in rows:
        counts[r["level"]] += 1
    return (*rules.score(rows), counts)


def run(repo, sha="", trigger="hand", by=""):
    s = CodeSettings.get()
    branch = repo.default_branch
    sha = sha or G.resolve(repo, branch)
    if not sha:
        cache.delete(_key(repo))
        return None
    sc = CodeScan.objects.create(repo=repo, sha=sha, branch=branch, trigger=trigger, by=by, status="running")
    st = Steps(repo, STAGES, "Looking at your code")
    try:
        first = not CodeScan.objects.filter(repo=repo, kind="code", status="done").exists()
        py, tx, lines, left = read(repo, sha)
        st.d["files"] = len(lines)
        try:
            history = understand.history(G.git(repo, "log", "-n", "1500", "--no-merges", "--format=%x01%H%x02%cs%x02%s", "--name-only", sha, timeout=120))
        except G.GitError:
            history = []
        rows, data, looked = analyse(py, tx, lines, history, s.online, st)
        data["left_out"] = left
        data["story"] = understand.story(repo.name, data, data["langs"])
        data["busy_days"] = _days(history)
        st.go(5)
        if (repo.leaks or {}).get("at"):
            sec = secret_rows(repo)
            st.saw(sec)
            rows += sec
            looked.add("secret")
        st.go(7)
        new, fixed = keep(repo, rows, looked, sc)
        CodeScan.objects.filter(repo=repo, kind="code").exclude(pk=sc.pk).exclude(data={}).update(data={})      # the picture of the newest only
        sc.score, sc.grade, sc.counts = tally(repo)
        sc.new, sc.fixed, sc.data, sc.status, sc.finished = len(new), fixed, data, "done", timezone.now()
        sc.save()
        old = CodeScan.objects.filter(repo=repo, kind="code").values_list("pk", flat=True)[120:]
        CodeScan.objects.filter(pk__in=list(old)).delete()
        st.end("done", f"{sum(sc.counts.values())} open · grade {sc.grade}")
        tell(repo, sc, new, first, s)
        return sc
    except Exception as e:
        if not isinstance(e, G.GitError):
            log.exception("code security %s", repo.name)
        sc.status, sc.error, sc.finished = "failed", (str(e) if isinstance(e, G.GitError) else f"{type(e).__name__}: the look stopped half way")[:300], timezone.now()
        sc.save()
        st.end("failed", sc.error)
        if isinstance(e, G.GitError):
            return sc
        raise


def _days(history):
    out = {}
    for c in history:
        out[c["when"][:7]] = out.get(c["when"][:7], 0) + 1
    return sorted(out.items())[-24:]


def tell(repo, sc, new, first, s, live=False):
    if s.tell == "off":
        return
    line = rules.RANK[s.tell]
    bad = sorted((f for f in new if rules.RANK[f.level] <= line and f.sure != "maybe" and f.source != "secret"), key=lambda f: rules.RANK[f.level])   # secrets have their own alert
    if not bad:
        return
    from apps.monitoring.services import notify
    worst = bad[0].level
    what = "The first look at" if first else "New in"
    title = f"{what} {repo.name}: {len(bad)} weak spot{'s' if len(bad) > 1 else ''} to look at" + (" in the running app" if live else "")
    lines = [f"• {f.title} ({f.path}{':' + str(f.line) if f.line else ''})" + (f", came with “{f.since['text']}”, {f.since['who']}" if f.since.get("text") and not first else "") for f in bad[:8]]
    more = f"\n… and {len(bad) - 8} more" if len(bad) > 8 else ""
    notify("critical" if worst == "critical" else "warning", "codesec", title[:160], "\n".join(lines) + more + f"\nGrade now: {sc.grade}. Open: /codesec/{repo.name}/", dedupe_minutes=5)
