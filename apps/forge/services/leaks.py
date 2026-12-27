"""Passwords and keys in a project's code: found, moved into the project's own .env on the box, taken out of the code —
and only then out of GitHub.

The order is the point. fix(): the values are sealed on the box → the changed code is proven to do the same
(secretfix.py) → it is built and must answer on the box → the branches move → GitHub gets it. Anything that fails before
the branches move leaves everything as it was. The history of the project is a step of its own (secretpurge.py).

Values are read from Git when they are needed and kept sealed (Secret). They are never in Repo.leaks, a log or a page."""
import base64
import datetime
import hashlib
import hmac
import logging
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.devices.models import decrypt, encrypt

from ..models import Repo, Secret
from . import git as G
from . import secretfix as F
from . import secretscan as S

log = logging.getLogger("ehs.forge")
MAX_FILES, MAX_BLOBS, MAX_BYTES = 8000, 60000, 600 * 1024 * 1024


class LeakError(Exception):
    pass


def mark(value):
    """Tells two values apart without being one: keyed, so a short password can't be guessed from it."""
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()[:20]


def _id(f):
    return mark(f"{f['path']}|{f['env']}|{f['value']}|{f['what'] if not f['value'] else ''}")


# ─────────────────────────────── reading ───────────────────────────────

def blobs(repo, shas):
    """(sha, bytes) of many files at once."""
    import os
    import subprocess
    if not shas:
        return
    p = subprocess.Popen(["git", "--git-dir", str(G.path(repo)), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(G.base())})
    try:
        for sha in shas:
            p.stdin.write(sha.encode() + b"\n")
            p.stdin.flush()
            head = p.stdout.readline().split()
            if len(head) != 3:
                continue
            data = p.stdout.read(int(head[2]))
            p.stdout.read(1)
            yield sha, data
    finally:
        p.stdin.close()
        p.stdout.close()
        p.wait()


def files_at(repo, rev, only=None):
    """{path: (blob, size)} of a commit."""
    out = {}
    for item in G.git(repo, "ls-tree", "-r", "-l", "-z", "--full-tree", rev).split("\0"):
        if item:
            meta, path = item.split("\t", 1)
            mode, kind, sha, size = meta.split()
            if kind == "blob" and mode != "120000" and (only is None or path in only):
                out[path] = (sha, int(size))
    return out


def scan_rev(repo, rev, only=None):
    """The findings in the files of one commit, with their values. For this process only."""
    files = {p: v for p, v in list(files_at(repo, rev, only).items())[:MAX_FILES] if S.wanted(p) and v[1] <= 30 * 1024 * 1024}
    pkg = files_at(repo, rev, {"package.json"}).get("package.json")
    package = next((d.decode(errors="replace") for _s, d in blobs(repo, [pkg[0]])), "") if pkg else ""
    by_sha = {}
    for p, (sha, _n) in files.items():
        by_sha.setdefault(sha, []).append(p)
    out = []
    for sha, data in blobs(repo, list(by_sha)):
        for p in by_sha[sha]:
            try:
                got = S.scan_file(p, data, S.server_js(p, package))
            except Exception:                                 # noqa: BLE001 — one odd file never hides the others
                log.exception("scan %s", p)
                continue
            for f in got:
                f["id"], f["fp"] = _id(f), mark(f["value"] or f["path"])
                out.append(f)
    return out


def _forms(value):
    """The ways a value may be written elsewhere: as it is, and inside a web address."""
    return {value, quote(value, safe="")}


def scan_history(repo, known=()):
    """Values that old versions still have: {value: {"what", "env", "path"}} for sure ones, and the known ones found.
    `known`: values that are (or were) in the code now."""
    at, seen = {}, set()
    for ln in G.git(repo, "rev-list", "--objects", "--all", timeout=600).splitlines():
        sha, _, path = ln.partition(" ")
        if path and sha not in seen:
            seen.add(sha)
            if S.wanted(path):
                at[sha] = path
    if len(at) > MAX_BLOBS:
        raise LeakError(f"The history has {len(at)} files: too much to read here.")
    sizes = {}
    for ln in G.git(repo, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)", input="\n".join(at) + "\n", timeout=600).splitlines():
        sha, kind, size = (ln.split() + ["", ""])[:3]
        if kind == "blob" and int(size or 0) <= S.LIMIT:
            sizes[sha] = int(size)
    if sum(sizes.values()) > MAX_BYTES:
        raise LeakError("The history is too big to read here.")
    out, forms = {}, {f.encode(): v for v in known for f in _forms(v)}
    for sha, data in blobs(repo, list(sizes)):
        path = at[sha]
        for enc, v in forms.items():
            if enc in data and v not in out:
                out[v] = {"what": "", "env": "", "path": path}
        try:
            for f in S.scan_file(path, data, False):
                if f["value"] and f["sure"] and f["value"] not in out:
                    out[f["value"]] = {"what": f["what"], "env": f["env"], "path": path}
        except Exception:                                    # noqa: BLE001
            continue
    return out


def upstream_public(repo):
    """Can anybody read the linked project without a token?"""
    if repo.mirror_mode != "link" or not repo.mirror_url:
        return False
    key = f"forge:public:{hashlib.sha1(repo.mirror_url.encode()).hexdigest()}"
    got = cache.get(key)
    if got is None:
        try:
            G.remote_heads(repo.mirror_url, "")
            got = True
        except G.GitError:
            got = False
        cache.set(key, got, 6 * 3600)
    return got


def _there(repo, branch):
    """The findings GitHub has on this branch now (as the box last saw it): their fingerprints."""
    p = G.git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/upstream/{branch}", check=False)
    return {f["fp"] for f in scan_rev(repo, p.stdout.strip())} if p.returncode == 0 else set()


def look(repo, history=False, alert=False):
    """Look at every branch; keep what was found (no values) in repo.leaks. → repo.leaks"""
    heads = G.refs(repo)["heads"]
    order = sorted(heads, key=lambda b: (b != repo.default_branch, b))
    rows, tips, values = {}, {}, set()
    for b in order[:40]:
        tips.setdefault(heads[b], []).append(b)
    for sha, names in tips.items():
        for f in scan_rev(repo, sha):
            if f["sure"] and f["how"] != "hand":
                values.add(f["value"])
            row = rows.setdefault(f["id"], {k: f[k] for k in ("id", "fp", "path", "line", "what", "env", "sure", "how", "why")}
                                  | {"hint": S.hint(f["value"]) if f["value"] else "", "branches": []})
            row["branches"] = sorted(set(row["branches"]) | set(names), key=lambda b: (b != repo.default_branch, b))
    there = _there(repo, repo.default_branch) if repo.mirror_mode == "link" else set()
    old = repo.leaks or {}
    for r in rows.values():
        r["there"] = r["fp"] in there
    out = {"at": timezone.now().isoformat(), "rows": sorted(rows.values(), key=lambda r: (not r["sure"], r["path"], r["line"])),
           "public": upstream_public(repo), "history": old.get("history"), "history_at": old.get("history_at", ""), "dropped": old.get("dropped") or [],
           "more_branches": max(0, len(order) - 40)}
    if history:
        sealed = {decrypt(s.value_enc): s for s in Secret.objects.filter(repo=repo, in_env=True, path="", was_public=True)}
        got = scan_history(repo, {v for v in values | set(sealed) if v})
        out["history"] = [{"fp": mark(v), "what": i["what"] or (sealed[v].note if v in sealed else "") or "found in the code too",
                           "env": i["env"] or (sealed[v].name if v in sealed else ""), "path": i["path"], "hint": S.hint(v)}
                          for v, i in got.items() if F.everywhere(v)]
        out["history_at"] = out["at"]
    new = [r for r in out["rows"] if r["sure"] and r["fp"] not in repo.leaks_ok
           and r["id"] not in {x["id"] for x in old.get("rows") or []}]
    Repo.objects.filter(pk=repo.pk).update(leaks=out)
    repo.leaks = out
    if alert and new:
        try:
            from apps.monitoring.services import notify
            where = " — and anyone can read this project on the internet" if out["public"] else ""
            notify("critical" if out["public"] else "warning", "forge", f"Passwords or keys in the code of {repo.name}",
                   f"{', '.join(sorted({r['path'] for r in new})[:4])}{where}. Code & pipelines › {repo.name} › Secrets moves them out.", dedupe_minutes=60)
        except Exception:                                    # noqa: BLE001
            log.exception("notify")
    return out


def look_now(repo):
    """Asked for on the page: every branch and every old version, with its steps."""
    st = Steps(repo, "Looking for passwords and keys")
    try:
        st.step("Reading every branch and every old version")
        out = look(repo, history=True)
        n, old = len(open_rows(repo)), len(out.get("history") or [])
        st.end(True, f"Found {n} in the code now and {old} in old versions." if n or old else "No passwords or keys found, in the code or in old versions.")
    except (G.GitError, LeakError) as e:
        st.end(False, str(e))


def open_rows(repo):
    """What still needs somebody: found, sure, and not waved off."""
    return [r for r in (repo.leaks or {}).get("rows") or [] if r["sure"] and r["fp"] not in (repo.leaks_ok or [])]


# ─────────────────────────────── the project's .env on the box ───────────────────────────────

def env_of(repo):
    """{NAME: value} of the project's .env, for its web apps and its docker-compose.yml."""
    if repo is None or not getattr(repo, "pk", None):
        return {}
    return {s.name: decrypt(s.value_enc) for s in Secret.objects.filter(repo=repo, in_env=True, path="")}


def put_files(repo, work):
    """Key files that were taken out of Git, back in their places for a build. A file the project has wins."""
    for s in Secret.objects.filter(repo=repo).exclude(path=""):
        to = (Path(work) / s.path)
        if ".." in Path(s.path).parts or to.exists() or not to.resolve().is_relative_to(Path(work).resolve()):
            continue
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(base64.b64decode(decrypt(s.value_enc)))
        to.chmod(0o640)


def as_zip(repo):
    """The .env and the key files, for the developer's own computer."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(".env", F.env_text(env_of(repo)))
        for s in Secret.objects.filter(repo=repo).exclude(path=""):
            z.writestr(s.path, base64.b64decode(decrypt(s.value_enc)))
    return buf.getvalue()


def apps_of(repo):
    from apps.docker.models import WebApp
    return list(WebApp.objects.filter(repo=repo))


def inside(repo, name):
    """Is it only used between the parts of the app on the box (its own database)? Then a new value here alone would
    lock the app out of it."""
    for a in apps_of(repo):
        parts = {k: v for k, v in (a.spec.get("services") or {}).items() if k != a.main}
        if any(name in (p.get("env") or {}) for p in parts.values()):
            return True
        value = env_of(repo).get(name, "")
        if any(re.search(rf"@{re.escape(k)}(:|/|$)", value) for k in parts):
            return True
    return False


def new_key(repo, name):
    """A key only this project uses to sign things: the box can make the new one itself."""
    import secrets
    if not F.SIGNING.search(name):
        raise LeakError(f"{name} comes from somewhere else: make the new one there.")
    set_value(repo, name, secrets.token_urlsafe(50))


def set_value(repo, name, value):
    """A new value (made where it comes from, because the old one was public): sealed, and the apps start again."""
    s = Secret.objects.filter(repo=repo, in_env=True, path="", name=name).first()
    if s is None:
        raise LeakError(f"There is no {name} here.")
    if not value or len(value) > 4000 or "\x00" in value:
        raise LeakError("Paste the new value.")
    if inside(repo, name):
        raise LeakError(f"{name} belongs to the app's own database on the box: it must change there and here together.")
    s.value_enc, s.was_public = encrypt(value), False
    s.save(update_fields=["value_enc", "was_public", "updated"])
    from apps.docker.models import WebApp
    from apps.docker.tasks import app_start
    for a in apps_of(repo):
        env = (a.spec.get("services", {}).get(a.main) or {}).get("env") or {}
        if name in env:                                      # the app's own setting would win over the new one
            env[name] = value
            WebApp.objects.filter(pk=a.pk).update(spec=a.spec)
        if a.status == "running":
            app_start.delay(str(a.pk))


# ─────────────────────────────── the steps, as the page shows them ───────────────────────────────

def when(text):
    from django.utils.dateparse import parse_datetime
    return parse_datetime(text) if text else None


def _key(repo):
    return f"forge:leaks:{repo.pk}"


def progress(repo):
    return cache.get(_key(repo)) or {}


class Steps:
    def __init__(self, repo, title):
        self.repo, self.st = repo, {"title": title, "state": "running", "steps": [], "at": timezone.now().isoformat()}
        self._put()

    def _put(self):
        cache.set(_key(self.repo), self.st, 24 * 3600)

    def step(self, text):
        for s in self.st["steps"]:
            if s["state"] == "run":
                s["state"] = "ok"
        self.st["steps"].append({"text": text, "state": "run", "note": ""})
        self._put()

    def note(self, text):
        self.st["steps"][-1]["note"] = text[:400]
        self._put()

    def warn(self, text):
        self.st["steps"][-1].update(state="warn", note=text[:400])
        self._put()

    def end(self, ok, text):
        for s in self.st["steps"]:
            if s["state"] == "run":
                s["state"] = "ok" if ok else "bad"
        self.st.update(state="done" if ok else "failed", text=text[:600])
        self._put()


def busy(repo):
    p = progress(repo)
    return p.get("state") == "running" and p.get("at", "") > (timezone.now() - datetime.timedelta(hours=2)).isoformat()


# ─────────────────────────────── out of the code ───────────────────────────────

def _names(repo, picked):
    """{value: env name}, one name for one value, never one the box already has with another value."""
    taken = dict(env_of(repo))
    for a in apps_of(repo):
        for k, v in ((a.spec.get("services", {}).get(a.main) or {}).get("env") or {}).items():
            taken.setdefault(k, str(v))
    for s in Secret.objects.filter(repo=repo, in_env=False):
        taken.setdefault(s.name, decrypt(s.value_enc))
    out = {}
    for f in sorted(picked, key=lambda f: (f["how"] != "compose", f["path"])):
        v = f["value"]
        if not v or v in out:
            continue
        name, n = f["env"] or "SECRET", 2
        while taken.get(name, v) != v:
            name, n = f"{f['env'] or 'SECRET'}_{n}", n + 1
        out[v] = name
        taken[name] = v
    return out


def plan(repo, rev, picked):
    """The commit that takes the picked findings out of this version. → (changes {path: bytes | None}, need {NAME: value},
    files {path: bytes}, left [(path, why)]). Every changed file is proven first; one that can't be stays and is said."""
    files = files_at(repo, rev)
    here = [f for f in picked if f["path"] in files]
    values = {v: n for v, n in _names(repo, picked).items()}
    changes, need, sealed, left = {}, {}, {}, []

    def read(p):
        return G.blob(repo, rev, p, None)[0]
    for f in here:
        if f["how"] == "env":
            rows = S.parse_env(read(f["path"]).decode(errors="replace"))
            for k, v in rows.items():
                if need.setdefault(k, v) != v:
                    left.append((f["path"], f"{k} has another value in the code"))
            changes[f["path"]] = None
        elif f["how"] == "file":
            sealed[f["path"]] = read(f["path"])
            changes[f["path"]] = None
        elif f["how"] == "db":
            changes[f["path"]] = None
    if values:
        by_sha = {sha: p for p, (sha, n) in files.items() if S.wanted(p) and n <= S.LIMIT and p not in changes}
        forms = [x.encode() for v in values for x in _forms(v)]
        paths = {p for p, (sha, _n) in files.items() if sha in by_sha and p not in changes}
        for sha, data in blobs(repo, list(by_sha)):
            if not any(x in data for x in forms):
                continue
            for p in [q for q in paths if files[q][0] == sha]:
                fix = F.fixer(p)
                if fix is None:
                    if any(v.encode() in data for v in values if F.everywhere(v)):
                        left.append((p, "the box can't rewrite this kind of file safely"))
                    continue
                try:
                    new, wants = fix(data, values)
                    if any(need.get(k, v) != v for k, v in wants.items()):
                        raise F.CanNot("a name in it already stands for something else")
                except (F.CanNot, UnicodeDecodeError, RecursionError) as e:
                    left.append((p, str(e)))
                    continue
                need.update(wants)
                if new != data:
                    changes[p] = new
                if any(v.encode() in new for v in values if F.everywhere(v)):
                    left.append((p, "it is still inside a longer text there: take it out by hand"))
    if changes:
        ex = F.example(read(".env.example") if ".env.example" in files else None, need)
        ig = F.gitignore(read(".gitignore") if ".gitignore" in files else None, [p for p, d in changes.items() if d is None])
        for p, d in ((".env.example", ex), (".gitignore", ig)):
            if d is not None and (p not in files or d != read(p)):
                changes[p] = d
    return changes, need, sealed, left


def _seal(repo, need, sealed, what):
    """The values onto the box, before anything else changes. → the rows made now (taken back if a later step fails)"""
    made = []
    for k, v in need.items():
        s = Secret.objects.filter(repo=repo, name=k).first()
        if s is None:
            made.append(Secret.objects.create(repo=repo, name=k, value_enc=encrypt(v), in_env=True, note=what.get(k, "")[:100],
                                              was_public=bool(what.get(k)) and not what[k].endswith(" id")))
        elif not s.in_env:
            Secret.objects.filter(pk=s.pk).update(in_env=True)
    for p, d in sealed.items():
        name = ("FILE_" + S.upper(p))[:52] + "_" + mark(p)[:6].upper()
        s, new = Secret.objects.get_or_create(repo=repo, name=name, defaults={
            "value_enc": encrypt(base64.b64encode(d).decode()), "path": p, "in_env": False, "was_public": True, "note": "file"})
        if new:
            made.append(s)
    return made


def fix(repo, ids, by="", email="", push=True):
    """Take the chosen findings out of every branch. See the top of this file for the order."""
    st = Steps(repo, "Moving secrets into .env")
    made = []
    try:
        st.step("Reading the code of every branch")
        heads = G.refs(repo)["heads"]
        ids, picked, found = set(ids), {}, {}
        for b, sha in heads.items():
            found[b] = scan_rev(repo, sha)
            for f in found[b]:
                if f["id"] in ids and f["how"] in ("code", "compose", "env", "file", "db"):
                    picked.setdefault(b, []).append(f)
        if not picked:
            raise LeakError("Nothing to do: the code changed since. Look again.")
        chosen = [f for rows in picked.values() for f in rows]
        st.step("Writing the new code, and proving that it does the same")
        plans, need, sealed, left, what = {}, {}, {}, [], {}
        for f in chosen:
            if f["value"]:
                what[_names(repo, chosen).get(f["value"], f["env"])] = f["what"]
        for b in sorted(heads, key=lambda b: (b != repo.default_branch, b)):
            ch, nd, sl, lf = plan(repo, heads[b], chosen)
            clash = [k for k, v in nd.items() if need.get(k, v) != v]
            if clash:
                left += [(f"{b}: {', '.join(clash)}", "another branch has another value under this name: this branch stays as it is")]
                continue
            need.update(nd)
            sealed.update(sl)
            left += [(f"{p}" + (f" ({b})" if b != repo.default_branch else ""), w) for p, w in lf]
            if ch:
                plans[b] = ch
        if not plans:
            raise LeakError("Nothing could be changed safely. " + "; ".join(f"{p}: {w}" for p, w in left[:4]))
        for k, v in need.items():
            if k not in what and (got := S.judge(k, v, ".env")):
                what[k] = got[0]
        n = len({p for ch in plans.values() for p in ch} - {".env.example", ".gitignore"})
        st.note(f"{n} file{'s' if n != 1 else ''}, {len(plans)} branch{'es' if len(plans) != 1 else ''}"
                + (". Left for you: " + "; ".join(f"{p} — {w}" for p, w in left[:5]) if left else ""))
        st.step("Keeping the values in the project's .env on the box")
        made = _seal(repo, need, sealed, what)
        st.note(", ".join(sorted(need) + sorted(sealed)))
        msg = "Take passwords and keys out of the code\n\nThey are read from .env now, which is not in Git. See .env.example for the names."
        new = {b: G.commit_files(repo, b, ch, msg, by or "EasyHotSpot", email, move=False) for b, ch in plans.items()}
        new = {b: s for b, s in new.items() if s}
        _try_on_the_box(repo, new, by, st)
        st.step("Moving the branches to the new code")
        for b, sha in new.items():
            G.git(repo, "update-ref", f"refs/heads/{G.ref_ok(b)}", sha, heads[b], env={"EHS_FORGE_MERGE": "1"})
    except (LeakError, G.GitError) as e:
        for s in made:
            s.delete()
        st.end(False, f"{e} Nothing was changed, here or on GitHub.")
        return False
    except Exception as e:                                   # noqa: BLE001
        log.exception("secrets of %s", repo.name)
        for s in made:
            s.delete()
        st.end(False, f"{type(e).__name__}: {str(e)[:200]}. Look again to see where it stands.")
        return False
    gone = sorted(set((repo.leaks or {}).get("dropped") or []) | {f["path"] for f in chosen if f["how"] == "db"})
    repo.leaks = {**(repo.leaks or {}), "dropped": gone}      # the old versions lose these files too, when they are cleaned
    Repo.objects.filter(pk=repo.pk).update(leaks=repo.leaks)
    again = {}
    if repo.mirror_mode == "link":
        st.step("Taking them out of the commits GitHub does not have yet")
        try:
            again = clean_waiting(repo, list(heads), st)
        except (LeakError, G.GitError) as e:
            st.warn(str(e))
    said = _after(repo, heads, by, st, push)
    if again:
        said += AGAIN.format(repo.default_branch)
    look(repo, history=True)
    more = len(repo.leaks.get("history") or [])
    hand = len(open_rows(repo))
    st.end(True, ("The code has no passwords any more" if not hand else f"Moved. {hand} {'is' if hand == 1 else 'are'} left for you to take out by hand")
           + (", and the app runs with its .env." if apps_of(repo) else ".") + said
           + (" Old versions still have them: see “Old versions” below." if more else "")
           + " What was public must be made new where it comes from.")
    return True


def _try_on_the_box(repo, new, by, st):
    """Build and run it before anybody else gets it. The app goes back to its last version by itself when it doesn't answer."""
    from . import ci
    for a in apps_of(repo):
        if a.branch not in new:
            continue
        st.step(f"Trying it on the box: {a.name} is built and must answer")
        if a.status != "running" or not a.image_tag:
            st.warn(f"{a.name} is not running, so this could not be tried. The change itself is proven.")
            continue
        from apps.docker.services import pipeline as dp
        p = dp.deploy_pipeline(a, sha=new[a.branch], who=by, trigger="secrets", start=False)
        p = ci.run_pipeline(p)
        if p.status != "success":
            job = p.jobs.first()
            raise LeakError(f"{a.name} did not work with the new code ({(job.note if job else '') or p.error or p.status}), so it runs its last "
                            f"version again. Pipeline #{p.number} has the log.")
        st.note(f"{a.name} answers with the new code.")


def _after(repo, heads, by, st, push):
    """Pipelines for the new commits, then GitHub."""
    from ..tasks import link_sync
    from . import ci
    before = {"heads": dict(heads), "tags": G.refs(repo)["tags"]}
    ci.after_push(repo, before, G.refs(repo), by or "secrets")
    if repo.mirror_mode != "link":
        return ""
    st.step("Sending the clean code to GitHub")
    if not push or not repo.mirror_secret_enc:
        st.warn("GitHub still has the old code: add a token to the project (Contents: Read and write), then press Push.")
        return " GitHub still has the old code."
    r = link_sync(repo, push=True, fix=False)
    if r.get("note"):
        st.warn(r["note"])
        return " GitHub did not take it yet: " + r["note"]
    repo.refresh_from_db()
    st.note("GitHub has the clean code.")
    return " GitHub has it too."


# ─────────────────────────────── nothing new goes out ───────────────────────────────

def _waiting(repo, branch):
    """The commits of this branch that GitHub does not have, oldest first."""
    ref = f"refs/remotes/upstream/{branch}"
    has = G.git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0
    rng = [f"{ref}..refs/heads/{branch}"] if has else [f"refs/heads/{branch}", "--not", "--remotes=upstream"]
    return G.git(repo, "rev-list", "--reverse", "--topo-order", *rng).split(), has


def on_the_way(repo, branch):
    """The sure secrets GitHub does not have yet, in this branch's files or in a commit on the way. With their values, for
    this process only; "now": still in today's code (else only in a commit before it)."""
    commits, has = _waiting(repo, branch)
    ok, there, out = set(repo.leaks_ok or []), None, {}
    for sha in commits[:200]:
        parent = G.git(repo, "rev-parse", "--verify", "--quiet", f"{sha}^1", check=False).stdout.strip()
        names = set(filter(None, G.git(repo, "diff-tree", "-r", "-z", "--name-only", "--no-commit-id", "--root", "--diff-filter=AM",
                                       *([parent, sha] if parent else [sha])).split("\0")))
        if not names:
            continue
        for f in scan_rev(repo, sha, names):
            if f["sure"] and f["fp"] not in ok:
                there = there if there is not None else (_there(repo, branch) if has else set())
                if f["fp"] not in there:
                    out[f["id"]] = {**f, "sha": sha, "now": False}
    if out:
        for f in scan_rev(repo, G.refs(repo)["heads"][branch], {f["path"] for f in out.values()}):
            if f["id"] in out:
                out[f["id"]].update(line=f["line"], now=True)
    return list(out.values())


def held_rows(found):
    """The same for a page: no values."""
    return [{**{k: f[k] for k in ("id", "fp", "path", "line", "what", "env", "how", "why", "now")}, "sha": f["sha"][:8],
             "hint": S.hint(f["value"]) if f["value"] else ""} for f in found]


def reason(rows):
    f = rows[0]
    more = f", and {len(rows) - 1} more" if len(rows) > 1 else ""
    return f"{f['path']} has a {f['what']}{' (' + f['env'] + ')' if f['env'] else ''} that GitHub does not have yet{more}"


def holds(repo, branch):
    """Why this branch should not go to GitHub now; "" when it may go."""
    rows = held_rows(on_the_way(repo, branch))
    return reason(rows) if rows else ""


def clean_waiting(repo, branches, st=None):
    """The secrets out of the commits GitHub does not have yet (they left today's code, but every commit on the way still
    has them). Only those commits are made again, and today's code stays the same to the byte. What GitHub has is not
    touched. → {old commit: new commit}"""
    from . import secretpurge as P
    heads, new, moves = G.refs(repo)["heads"], {}, {}
    for b in branches:
        if b not in heads:
            continue
        found = [f for f in on_the_way(repo, b) if not f["now"]]
        values = {f["value"] for f in found if f["value"] and F.everywhere(f["value"])}
        drop = {f["path"] for f in found if f["how"] in ("env", "file", "db")} - set(files_at(repo, heads[b]))
        tip = b"".join(d for _s, d in blobs(repo, [v[0] for v in files_at(repo, heads[b]).values() if v[1] <= S.LIMIT]))
        forms = sorted({x.encode() for v in values for x in _forms(v)}, key=len, reverse=True)
        forms = [x for x in forms if x not in tip]            # today's code must not change
        if not forms and not drop:
            continue
        for sha in _waiting(repo, b)[0]:
            if sha not in new:
                new[sha] = _again(repo, sha, new, forms, drop)
        moves[b] = new.get(heads[b], heads[b])
    moves = {b: s for b, s in moves.items() if s != heads[b]}
    if not moves:
        return {}
    for b, sha in moves.items():
        if G.git(repo, "rev-parse", f"{sha}^{{tree}}") != G.git(repo, "rev-parse", f"{heads[b]}^{{tree}}"):
            raise LeakError(f"The code of {b} would have changed, so its commits stay as they are.")
    P.keep_copy(repo)
    for b, sha in moves.items():
        G.git(repo, "update-ref", f"refs/heads/{G.ref_ok(b)}", sha, heads[b], env={"EHS_FORGE_MERGE": "1"})
    P._follow(repo, new)
    if st:
        n = sum(1 for a, c in new.items() if a != c)
        st.note(f"{n} commit{'s' if n != 1 else ''} made again. A copy of before stays on the box for {P.KEEP_DAYS} days.")
    return new


def _again(repo, sha, new, forms, drop):
    """One commit with the values replaced. The same commit when nothing in it, or before it, changed."""
    import os
    import tempfile
    raw = G.git(repo, "cat-file", "commit", sha, text=False)
    head, _, msg = raw.partition(b"\n\n")
    lines, parents, tree, skip = [], [], "", False
    for ln in head.split(b"\n"):
        if ln.startswith(b" "):                               # the rest of a header of several lines (a signature)
            if not skip:
                lines.append(ln)
            continue
        skip = False
        if ln.startswith(b"tree "):
            tree = ln[5:].decode()
        elif ln.startswith(b"parent "):
            parents.append(ln[7:].decode())
        else:
            lines.append(ln)
    changed = {}
    for path, (blob_sha, size) in files_at(repo, sha).items():
        if path in drop:
            changed[path] = None
        elif size <= S.LIMIT:
            changed[path] = blob_sha
    todo, same = {}, {}
    for p, s in changed.items():
        same.setdefault(s, []).append(p)
    todo.update({p: None for p in same.pop(None, [])})
    for s, data in blobs(repo, list(same)):
        if any(x in data for x in forms):
            for x in forms:
                data = data.replace(x, b"REMOVED-SECRET")
            for p in same[s]:
                todo[p] = data
    if todo:
        fd, index = tempfile.mkstemp(dir=G.base().parent, prefix="index-")
        os.close(fd)
        os.unlink(index)
        try:
            env = {"GIT_INDEX_FILE": index}
            G.git(repo, "read-tree", tree, env=env)
            modes = {ln.split("\t", 1)[1]: ln.split()[0] for ln in G.git(repo, "ls-files", "-s", "-z", env=env).split("\0") if ln}
            feed = ""
            for p, data in todo.items():
                if data is None:
                    feed += f"0 {'0' * 40}\t{p}\0"
                else:
                    oid = G.git(repo, "hash-object", "-w", "--stdin", input=data, text=False).decode().strip()
                    feed += f"{modes[p]} {oid}\t{p}\0"
            G.git(repo, "update-index", "-z", "--index-info", input=feed, env=env)
            tree = G.git(repo, "write-tree", env=env).strip()
        finally:
            if os.path.exists(index):
                os.unlink(index)
    clean = msg
    for x in forms:
        clean = clean.replace(x, b"REMOVED-SECRET")
    now = [new.get(p, p) for p in parents]
    if not todo and clean == msg and now == parents:
        return sha
    out, drop_sig = [], False
    for ln in lines:                                          # a signature is for the commit as it was
        if ln.startswith(b" "):
            if not drop_sig:
                out.append(ln)
            continue
        drop_sig = ln.startswith(b"gpgsig")
        if not drop_sig:
            out.append(ln)
    data = b"\n".join([b"tree " + tree.encode()] + [b"parent " + p.encode() for p in now] + out) + b"\n\n" + clean
    return G.git(repo, "hash-object", "-t", "commit", "-w", "--stdin", input=data, text=False).decode().strip()


def release(repo, by="", email=""):
    """Fix what holds back a push, then push: out of the code into .env (proven, tried on the box), out of the commits on
    the way, and to GitHub."""
    from ..tasks import link_sync
    held = {b: on_the_way(repo, b) for b in (repo.held or {}) if b in G.refs(repo)["heads"]}
    ids = [f["id"] for rows in held.values() for f in rows if f["now"] and f["how"] != "hand"]
    if ids:
        return fix(repo, ids, by, email)                      # (cleans the commits on the way and pushes)
    st = Steps(repo, "Fixing what holds back the push")
    try:
        if any(f["now"] for rows in held.values() for f in rows):
            f = next(f for rows in held.values() for f in rows if f["now"])
            raise LeakError(f"{f['path']}, line {f['line']}: the box can't change this safely ({f['why'] or 'by hand'}). Change it yourself, or say it is no secret.")
        st.step("Taking it out of the commits on the way")
        clean_waiting(repo, list(held), st)
        st.step("Sending the clean code to GitHub")
        r = link_sync(repo, push=True, fix=False)
        if r.get("note"):
            raise LeakError(r["note"])
    except (LeakError, G.GitError) as e:
        st.end(False, str(e))
        return False
    st.end(True, "Fixed and pushed." + AGAIN.format(repo.default_branch))
    return True


AGAIN = " The commits on the way were made again: on a computer that has them, git fetch, then git reset --hard origin/{} (save open work first)."
