"""One door to every web app and project: what may be done (OPS), and who may do it (AppAccess).

The same operations serve three callers, so a rule holds for all of them:
* programs with a key — /gw/<app>/… (apps/docker/gateway.py);
* AIs elsewhere, with a key — /gw/<app>/mcp (the Model Context Protocol);
* the box's own assistant (apps/ai/builder.py).

Every call checks the row again: the big switch (DockerSettings.access_stopped), the row's own switch, its date, its
scopes. So "stop" means now."""
import hashlib
import ipaddress
import re
import secrets
import time

from django.core.cache import cache
from django.db.models import F, Q
from django.utils import timezone

from ..models import AccessCall, AppAccess, DockerSettings, WebApp
from . import appdb
from .engine import DockerError, call

SCOPES = [
    ("site", "Call the app itself", "Its own pages and API, through the box", "bi-window"),
    ("view", "See how it is doing", "State, versions and logs", "bi-activity"),
    ("data", "Read its database", "Only the tables you tick", "bi-table"),
    ("data_write", "Change its database", "Add, change and delete rows of those tables", "bi-pencil-square"),
    ("code", "Read its code", "Files, search, history", "bi-code-slash"),
    ("commit", "Commit code", "To the box's own Git", "bi-git"),
    ("control", "Deploy and restart it", "Deploy, restart, start, stop", "bi-rocket-takeoff"),
]
SCOPE_KEYS = [s[0] for s in SCOPES]
KEEP_CALLS = 2000
HIDDEN = re.compile(r"(^|/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|jks|keystore)|id_(rsa|ed25519|ecdsa)|\.git-credentials|\.npmrc|"
                    r"\.pypirc|secrets?\.(json|ya?ml|toml))$", re.I)


class AccessError(DockerError):
    def __init__(self, msg, status=403):
        super().__init__(msg)
        self.status = status


# ─────────────────────────────── keys ───────────────────────────────
def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def new_key(row):
    """A new secret for the row (the old one stops): shown once, only its hash is kept."""
    key = "ehk_" + secrets.token_urlsafe(32)
    row.key_hash, row.key_hint = hash_key(key), key[:8] + "…" + key[-4:]
    return key


def by_key(key, name, ip=""):
    """The row of a key for this app or project, or an AccessError."""
    row = AppAccess.objects.select_related("app", "repo").filter(kind="key", key_hash=hash_key(key or "")).first() \
        if (key or "").startswith("ehk_") else None
    if not key:
        raise AccessError("This address is for programs, and each call needs a key. On the box: the app's page › API & access › Give access. "
                          "Then send the header “Authorization: Bearer ehk_…”. To see the app itself, open its own address instead.", 401)
    if row is None or row.target != name:
        raise AccessError("This key is not known for this app: it was deleted or renewed, or it belongs to another app.", 401)
    check(row)
    nets = [x.strip() for x in row.only_from.replace(",", "\n").splitlines() if x.strip()]
    if nets:
        try:
            ok = any(ipaddress.ip_address(ip) in ipaddress.ip_network(n, strict=False) for n in nets)
        except ValueError:
            ok = False
        if not ok:
            raise AccessError("This key may not be used from this address.")
    slot = f"gw:rate:{row.pk}:{int(time.time() // 60)}"
    cache.add(slot, 0, 90)
    try:
        n = cache.incr(slot)
    except ValueError:
        n = 1
    if row.rate and n > row.rate:
        raise AccessError(f"Too many calls: this key may make {row.rate} a minute.", 429)
    return row


def stopped():
    return DockerSettings.get().access_stopped


def check(row, scope=None):
    if stopped():
        raise AccessError("All access is stopped on this box.")
    if not row.enabled:
        raise AccessError("This access is switched off.")
    if row.expired:
        raise AccessError("This access has ended.")
    if scope and scope not in (row.scopes or []):
        label = next((s[1] for s in SCOPES if s[0] == scope), scope)
        raise AccessError(f"This access does not include “{label}”.")


def used(row, what, ok=True, note="", ms=0, ip=""):
    AppAccess.objects.filter(pk=row.pk).update(calls=F("calls") + 1, last_used=timezone.now(), last_ip=(ip or "")[:45])
    c = AccessCall.objects.create(access=row, what=what[:200], ok=ok, note=str(note)[:200], ms=ms, ip=(ip or "")[:45])
    if c.pk % 200 == 0:
        AccessCall.objects.filter(pk__lte=c.pk - KEEP_CALLS).delete()
    if row.app_id:
        touch(row.app.name)


def touch(name):
    """Someone used the app just now (it does not fall asleep: apps/core/resources.py)."""
    cache.set(f"app:hit:{name}", time.time(), 90 * 86400)


# ─────────────────────────────── the operations ───────────────────────────────
class Op:
    def __init__(self, name, scope, about, params, fn, required=(), acts=False):
        self.name, self.scope, self.about, self.fn, self.acts = name, scope, about, fn, acts
        self.params, self.required = params, list(required)

    def schema(self):
        return {"type": "object", "properties": self.params, **({"required": self.required} if self.required else {})}


OPS = {}


def op(name, scope, about, params=None, required=(), acts=False):
    def deco(fn):
        OPS[name] = Op(name, scope, about, params or {}, fn, required, acts)
        return fn
    return deco


def allowed(row):
    """The operations this row may use (and its app or project has)."""
    out = []
    for o in OPS.values():
        if o.scope not in (row.scopes or []):
            continue
        if o.scope in ("code", "commit") and _repo(row) is None:
            continue
        if o.scope in ("site", "view", "control", "data", "data_write") and not row.app_id:
            continue
        if o.scope in ("data", "data_write") and not (row.tables and appdb.part(row.app)[0]):
            continue
        out.append(o)
    return out


def run(row, name, args=None, who="", ip=""):
    """One operation for one row: checked, done, written down. → a JSON-able answer"""
    row = AppAccess.objects.select_related("app", "app__repo", "repo").get(pk=row.pk)       # as it is now, not as it was
    o = OPS.get(name)
    if o is None:
        raise AccessError(f"There is no operation “{str(name)[:40]}”.", 404)
    try:
        check(row, o.scope)
    except AccessError as e:
        used(row, name, ok=False, note=e, ip=ip)                # its owner sees what was tried
        raise
    args = args if isinstance(args, dict) else {}
    unknown = [k for k in args if k not in o.params]
    missing = [k for k in o.required if args.get(k) in (None, "")]
    if unknown or missing:
        raise AccessError(f"{name}: " + "; ".join(filter(None, [
            f"unknown: {', '.join(map(str, unknown))[:100]}" if unknown else "", f"missing: {', '.join(missing)}" if missing else ""])), 400)
    t0 = time.monotonic()
    try:
        out = o.fn(row, who or row.name, **args)
    except Exception as e:
        from apps.forge.services.git import GitError
        used(row, _said(name, args), ok=False, note=e, ms=int((time.monotonic() - t0) * 1000), ip=ip)
        if isinstance(e, AccessError):
            raise
        if isinstance(e, (DockerError, GitError, ValueError, TypeError)):
            raise AccessError(str(e)[:400], 400) from None
        raise
    used(row, _said(name, args), ms=int((time.monotonic() - t0) * 1000), ip=ip)
    return out


def _said(name, args):
    hint = args.get("table") or args.get("path") or args.get("message") or args.get("text") or ""
    return f"{name} {hint}".strip()


# ─── the app itself
def _app(row):
    if not row.app_id:
        raise AccessError("This project is not a web app.", 400)
    return row.app


def local_request(app, method, path, params=None, body=None, headers=None, timeout=30, **kw):
    """Ask the app on the box itself (127.0.0.1:<its port>): never anywhere else, redirects are not followed."""
    import requests

    from . import webapps
    path = "/" + str(path or "/").lstrip("/")
    touch(app.name)
    if WebApp.objects.filter(pk=app.pk, status="sleeping").exists():
        webapps.wake(app, wait=40)
    try:
        return requests.request(method, f"http://127.0.0.1:{app.host_port}{path}", params=params, timeout=(5, timeout),
                                allow_redirects=False, headers={"Host": app.host(webapps.domain()), **(headers or {})},
                                **({"json": body} if body is not None else {}), **kw)
    except requests.RequestException as e:
        raise AccessError(f"{app.title} did not answer ({e.__class__.__name__}).", 502) from None


@op("request", "site", "Call the app's own page or API on the box and get its answer.",
    {"path": {"type": "string", "description": "e.g. /api/orders/?day=today"},
     "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
     "body": {"type": "object", "description": "JSON to send"}}, required=("path",), acts=True)
def o_request(row, who, path, method="GET", body=None):
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise AccessError("Use GET, POST, PUT, PATCH or DELETE.", 400)
    r = local_request(_app(row), method, path, body=body)
    try:
        data = r.json()
    except ValueError:
        data = r.text[:20000]
    return {"status": r.status_code, "answer": data}


@op("status", "view", "How the app is: running or not, its health, what version runs, its last error.")
def o_status(row, who):
    a = _app(row)
    live = a.deploys.filter(status="live").first()
    return {"app": a.name, "title": a.title, "status": a.status, "health": a.health, "answer_ms": a.health_ms, "error": a.last_error,
            "version": {"commit": live.sha[:10], "message": live.message, "at": live.created.isoformat()} if live else None,
            "branch": a.branch if a.repo_id else "", "public": a.share_url if a.shared != "off" else ""}


@op("logs", "view", "The last lines of the app's log (part “build”: its latest build).",
    {"lines": {"type": "integer", "description": "default 100, at most 500"},
     "part": {"type": "string", "description": "web, db, build…"}})
def o_logs(row, who, lines=100, part=""):
    a, n = _app(row), max(1, min(int(lines or 100), 500))
    if part == "build":
        from . import webapps
        info = webapps.build_info(a)
        return {"build": info["state"], "note": info["note"], "log": info["tail"]} if info else {"build": "nothing to report"}
    part = part or a.main
    if part not in (a.spec.get("services") or {}):
        raise AccessError(f"Its parts: {', '.join(a.spec.get('services') or {})}.", 400)
    return {"log": (call("docker_logs", name=f"ehs-{a.name}-{part}", tail=n, timeout=40).get("text") or "")[-40000:]}


@op("deploy", "control", "Build the newest commit of the app's branch and run it (rolled back if it does not answer).", acts=True)
def o_deploy(row, who):
    from . import pipeline
    a = _app(row)
    if not a.repo_id:
        raise AccessError("This app is not built from a repository.", 400)
    p = pipeline.deploy_pipeline(a, who=who)
    return {"pipeline": p.number, "note": "It builds now: ask for status or logs (part build) in a minute."}


@op("restart", "control", "Restart, start or stop the app.",
    {"action": {"type": "string", "enum": ["restart", "start", "stop"]}}, acts=True)
def o_restart(row, who, action="restart"):
    from . import webapps
    if action not in ("restart", "start", "stop"):
        raise AccessError("Use restart, start or stop.", 400)
    webapps.action(_app(row), action)
    return {"done": action}


# ─── its database
@op("tables", "data", "The tables this access may use, with their columns.")
def o_tables(row, who):
    return {t: {"columns": v["columns"], "key": v["key"], "about_rows": v["rows"]}
            for t, v in appdb.tables(_app(row)).items() if t in (row.tables or [])}


@op("rows", "data", "Rows of a table.",
    {"table": {"type": "string"},
     "where": {"type": "object", "description": '{"status": "paid", "total": {"gt": 100}} — eq ne lt lte gt gte like in'},
     "columns": {"type": "array", "items": {"type": "string"}}, "order": {"type": "string", "description": "column, or -column"},
     "limit": {"type": "integer", "description": "at most 500"}, "offset": {"type": "integer"}}, required=("table",))
def o_rows(row, who, table, **kw):
    return appdb.rows(_app(row), row.tables, table, **kw)


@op("row_add", "data_write", "Add a row.", {"table": {"type": "string"}, "values": {"type": "object"}},
    required=("table", "values"), acts=True)
def o_add(row, who, table, values):
    return appdb.add(_app(row), row.tables, table, values)


@op("row_change", "data_write", "Change one row, by its primary key.",
    {"table": {"type": "string"}, "id": {"type": "string"}, "values": {"type": "object"}}, required=("table", "id", "values"), acts=True)
def o_change(row, who, table, id, values):
    return appdb.change(_app(row), row.tables, table, id, values)


@op("row_delete", "data_write", "Delete one row, by its primary key.",
    {"table": {"type": "string"}, "id": {"type": "string"}}, required=("table", "id"), acts=True)
def o_delete(row, who, table, id):
    return appdb.delete(_app(row), row.tables, table, id)


# ─── its code
def _repo(row):
    return row.app.repo if row.app_id else row.repo


def live_branch(row):
    return row.app.branch if row.app_id else _repo(row).default_branch


def own_branch(row):
    """The branch this access commits to when its owner merges: ai/<its name>."""
    slug = re.sub(r"[^a-z0-9]+", "-", row.name.lower()).strip("-")[:30] or "work"
    return f"ai/{slug}"


def _code(row, branch=""):
    """(repo, the branch to read): the one asked for, else its own work if there is any, else the live one."""
    from apps.forge.services import git as G
    r = _repo(row)
    if r is None:
        raise AccessError("There is no code for this app on the box.", 400)
    mine = own_branch(row)
    b = str(branch or "").strip() or (mine if row.commit_to == "branch" and G.resolve(r, mine) else live_branch(row))
    if not G.resolve(r, G.ref_ok(b)):
        raise AccessError(f"There is no branch “{b[:60]}” with code.", 404)
    return r, b


BRANCH = {"type": "string", "description": "empty: your own branch if you have one, else the live one"}


@op("files", "code", "List the project's files (all paths, or those under a folder).",
    {"folder": {"type": "string"}, "branch": BRANCH})
def o_files(row, who, folder="", branch=""):
    from apps.forge.services import git as G
    r, b = _code(row, branch)
    pre = str(folder or "").strip("/")
    out = [f for f in G.git(r, "ls-tree", "-r", "--name-only", "-z", b).split("\0") if f and (not pre or f.startswith(pre + "/"))]
    return {"branch": b, "files": out[:1500], "cut": len(out) > 1500}


@op("read_file", "code", "Read a file.", {"path": {"type": "string"}, "branch": BRANCH,
                                         "from_line": {"type": "integer"}, "lines": {"type": "integer", "description": "default 400"}},
    required=("path",))
def o_read(row, who, path, branch="", from_line=1, lines=400):
    from apps.forge.services import git as G
    r, b = _code(row, branch)
    if HIDDEN.search(str(path)):
        raise AccessError("Files with keys and passwords are not shown.")
    data, size = G.blob(r, b, str(path), limit=1024 * 1024)
    if b"\0" in data[:4000]:
        return {"path": path, "bytes": size, "note": "not a text file"}
    ls = data.decode("utf-8", "replace").splitlines()
    a, n = max(1, int(from_line or 1)), max(1, min(int(lines or 400), 2000))
    return {"path": path, "branch": b, "lines": len(ls), "from": a, "text": "\n".join(ls[a - 1:a - 1 + n])}


@op("search_code", "code", "Find text in the project's files.", {"text": {"type": "string"}, "branch": BRANCH}, required=("text",))
def o_search(row, who, text, branch=""):
    from apps.forge.services import git as G
    r, b = _code(row, branch)
    p = G.git(r, "grep", "-n", "-I", "-i", "-F", "--max-count=20", "-e", str(text)[:200], b, "--", check=False)
    hits = []
    for ln in p.stdout.splitlines()[:400]:
        f, _, rest = ln.removeprefix(b + ":").partition(":")
        n, _, t = rest.partition(":")
        if not HIDDEN.search(f):
            hits.append({"path": f, "line": int(n) if n.isdigit() else 0, "text": t[:200]})
    return {"branch": b, "hits": hits[:120], "cut": len(hits) > 120}


@op("history", "code", "The last commits, or what one commit changed.",
    {"commit": {"type": "string"}, "branch": BRANCH, "limit": {"type": "integer"}})
def o_history(row, who, commit="", branch="", limit=20):
    from apps.forge.services import git as G
    r, b = _code(row, branch)
    if commit:
        d = G.show(r, G.rev_ok(str(commit)))
        if any(HIDDEN.search(f.get("path", "")) for f in d.get("files", [])):
            d["patch"] = "(not shown: it touches a file with keys or passwords)"
        return {**d, "patch": str(d.get("patch", ""))[:30000]}
    return {"branch": b, "commits": G.log(r, b, max(1, min(int(limit or 20), 100)))}


@op("commit", "commit", "Change files and commit them to the box's Git. Prefer edits (find → replace) for small changes; files "
    "for new or rewritten ones (content null deletes). Goes to your own branch as a merge request, unless its owner lets "
    "you commit onto the live branch.",
    {"message": {"type": "string", "description": "what changed and why"},
     "edits": {"type": "array", "items": {"type": "object", "properties": {
         "path": {"type": "string"}, "find": {"type": "string", "description": "exact text, once in the file"},
         "replace": {"type": "string"}}, "required": ["path", "find", "replace"]}},
     "files": {"type": "array", "items": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": ["string", "null"]}}, "required": ["path"]}}},
    required=("message",), acts=True)
def o_commit(row, who, message, edits=None, files=None):
    from apps.forge.models import Repo
    from apps.forge.services import ci
    from apps.forge.services import git as G
    r = _repo(row)
    if r is None:
        raise AccessError("There is no code for this app on the box.", 400)
    live = live_branch(row)
    target = live if row.commit_to == "live" else own_branch(row)
    if not edits and not files:
        raise AccessError("Nothing to commit: give edits or files.", 400)
    if len(edits or []) + len(files or []) > 100:
        raise AccessError("At most 100 changes in one commit.", 400)
    lock = f"gw:commit:{r.pk}"
    if not cache.add(lock, 1, 60):
        raise AccessError("Another commit to this project is being written: try again in a moment.", 409)
    try:
        base = target if G.resolve(r, target) else live
        changes = {}
        for f in files or []:
            path = _path(f.get("path"))
            c = f.get("content")
            changes[path] = None if c is None else str(c).encode()
        for e in edits or []:
            path = _path(e.get("path"))
            old = changes.get(path)
            if old is None:
                old = G.blob(r, base, path, limit=None)[0]
            text, find = old.decode("utf-8"), str(e.get("find") or "")
            n = text.count(find) if find else 0
            if n != 1:
                raise AccessError(f"{path}: the text to find is there {n} times; it must be there exactly once. Read the file again.", 400)
            changes[path] = text.replace(find, str(e.get("replace") or "")).encode()
        if sum(len(v or b"") for v in changes.values()) > 5 * 1024 * 1024:
            raise AccessError("At most 5 MB in one commit.", 400)
        before = G.refs(r)
        sha = G.commit_files(r, target, changes, str(message)[:2000], who[:60] or "AI", "ai@box.local", start=live)
    finally:
        cache.delete(lock)
    if sha is None:
        return {"note": "Nothing changed: the files are like that already."}
    out = {"commit": sha[:10], "branch": target, "files": sorted(changes)}
    if row.commit_to == "live":
        made = ci.after_push(r, before, G.refs(r), who[:60] or "AI")
        out["note"] = f"On {live}" + (f"; pipeline #{made[-1].number} builds it now." if made else ".")
    else:
        # its own branch: no pipeline runs what nobody has read yet (a pipeline may use the project's secrets)
        Repo.objects.filter(pk=r.pk).update(last_push=timezone.now())
        mr = _merge_request(r, target, live, str(message), who)
        out["merge_request"] = mr.number
        out["note"] = f"Waiting for its owner in merge request !{mr.number}: nothing on {live} changed."
        out["review"] = f"/forge/r/{r.name}/#tab=mrs&n={mr.number}"
    return out


def _path(p):
    p = str(p or "").strip().lstrip("/")
    if not p or len(p) > 300 or HIDDEN.search(p) or any(x in ("", "..", ".", ".git") for x in p.split("/")) or re.search(r"[\0\n\t]", p):
        raise AccessError(f"This path can't be written: {p[:80] or '(empty)'}", 400)
    return p


def _merge_request(r, source, target, message, who):
    from django.db import transaction

    from apps.forge.models import MergeRequest, Repo
    mr = MergeRequest.objects.filter(repo=r, source=source, target=target, status="open").first()
    if mr:
        return mr
    with transaction.atomic():
        rr = Repo.objects.select_for_update().get(pk=r.pk)
        number, rr.next_mr = rr.next_mr, rr.next_mr + 1
        rr.save(update_fields=["next_mr"])
        return MergeRequest.objects.create(repo=r, number=number, title=message.splitlines()[0][:200], source=source, target=target,
                                           description=f"Made by {who} through API & access. Read the changes, then merge.",
                                           author=(who or "AI")[:100])


# ─────────────────────────────── the box's own AI ───────────────────────────────
def ai_rows():
    if stopped():
        return []
    return list(AppAccess.objects.select_related("app", "app__repo", "repo").filter(kind="ai", enabled=True)
                .filter(Q(expires=None) | Q(expires__gt=timezone.now())))
