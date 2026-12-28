"""Git in EasyCode, in the words of the page: what is changed, commit, send, fetch, branches. With a container it is the
real git in there; without one the box's own Git does it, from the files on the desk."""
import re
import shlex

from apps.forge.services import ci, leaks
from apps.forge.services import git as G

from . import files as F

Q = shlex.quote
NAME = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,100}(?<!/)(?<!\.lock)$")


class GitProblem(F.FileError):
    pass


def _git(d, line, seconds=60, ok=(0,), limit=400_000):
    r = F.run(d, "git " + line, seconds, limit)
    if ok is not None and r["rc"] not in ok:
        raise GitProblem((r["out"].strip() or "git did not answer").replace("remote: ", "")[-600:])
    return r["out"]


def status(d):
    """{"branch", "ahead", "behind", "files": [{"path", "s": M A D R U ?, "from"}], "clash": bool, "protected"}"""
    if F.boxed(d):
        t = _git(d, "-c core.quotepath=off status --porcelain=v1 -b -z -uall")
        parts, files = t.split("\0"), []
        m = re.match(r"## (?:No commits yet on )?(.+?)(?:\.\.\.\S+)?(?: \[(.*)\])?$", parts[0]) if parts else None
        extra = m.group(2) or "" if m else ""
        i = 1
        while i < len(parts):
            x = parts[i]
            i += 1
            if len(x) < 4:
                continue
            xy, path, was = x[:2], x[3:], ""
            if "R" in xy or "C" in xy:
                was = parts[i] if i < len(parts) else ""
                i += 1
            s = "U" if "U" in xy or xy in ("AA", "DD") else "?" if xy == "??" else "R" if "R" in xy else "D" if "D" in xy else "A" if "A" in xy else "M"
            files.append({"path": path, "s": s, "from": was})
        num = {k: int(v) for k, v in re.findall(r"(ahead|behind) (\d+)", extra)}
        b = m.group(1) if m else ""
        return {"branch": b, "ahead": num.get("ahead", 0), "behind": num.get("behind", 0), "files": files[:2000], "clash": any(f["s"] == "U" for f in files), "protected": ci.is_protected(d.ws.repo, b), "light": False}
    have = F._walk(d)["files"]
    r = d.ws.repo
    head = G.resolve(r, d.branch or r.default_branch)
    base = leaks.files_at(r, d.base) if d.base else {}
    files = []
    for p in sorted(set(have) | set(base)):
        if p not in have:
            files.append({"path": p, "s": "D", "from": ""})
        elif p not in base:
            files.append({"path": p, "s": "?", "from": ""})
        elif have[p][1] != base[p][1] or _blob_sha(F.local(d, p).read_bytes()) != base[p][0]:
            files.append({"path": p, "s": "M", "from": ""})
    behind = 0
    if head and head != d.base:
        behind = G.ahead_behind(r, d.base, head)[1] if d.base else 1
    return {"branch": d.branch, "ahead": 0, "behind": behind, "files": files[:2000], "clash": False, "protected": ci.is_protected(r, d.branch), "light": True}


def _blob_sha(data):
    import hashlib
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def original(d, path):
    """The file as it was committed last ("" when it is new)."""
    path = F.clean(path)
    if F.boxed(d):
        r = F.run(d, f"git show {Q('HEAD:./' + path)}", 30, 1_900_000)
        return r["out"] if r["rc"] == 0 else ""
    try:
        return G.blob(d.ws.repo, d.base, path)[0].decode() if d.base else ""
    except (G.GitError, UnicodeDecodeError):
        return ""


def diff(d, paths=(), limit=60_000):
    """The changes as text, for a commit message by the AI."""
    if F.boxed(d):
        ps = " ".join(Q(F.clean(p)) for p in paths)
        new = f"git add -N -- {ps or '.'}; "
        return F.run(d, f"{new}git -c core.quotepath=off diff HEAD -- {ps or '.'}", 40, limit)["out"]
    import difflib
    out = []
    for f in status(d)["files"]:
        if paths and f["path"] not in paths:
            continue
        a = original(d, f["path"]) if f["s"] != "?" else ""
        try:
            b = F.text_of(d, f["path"]) if f["s"] != "D" else ""
        except F.FileError:
            continue
        out.append("\n".join(difflib.unified_diff(a.split("\n"), b.split("\n"), "a/" + f["path"], "b/" + f["path"], lineterm="", n=2)))
        if sum(map(len, out)) > limit:
            break
    return "\n".join(out)[:limit]


def commit(d, message, paths, who, email=""):
    message = (message or "").strip()[:4000]
    if not message:
        raise GitProblem("Say in a few words what you changed.")
    paths = [F.clean(p) for p in paths][:2000]
    if not paths:
        raise GitProblem("Choose the files that belong to it.")
    if F.boxed(d):
        ps = " ".join(Q(p) for p in paths)
        _git(d, f"add -A -- {ps}")
        merging = F.run(d, "git rev-parse -q --verify MERGE_HEAD", 20)["rc"] == 0       # finishing a merge takes everything
        _git(d, f"commit -q -m {Q(message)}" + ("" if merging else f" -- {ps}"))
        return _git(d, "rev-parse --short HEAD").strip()
    r, branch = d.ws.repo, d.branch or d.ws.repo.default_branch
    if ci.is_protected(r, branch):
        raise GitProblem(f"“{branch}” is protected: make a new branch first, then a merge request.")
    with F.alone(d):
        if (G.resolve(r, branch) or "") != d.base:
            raise GitProblem("Somebody else committed meanwhile. Press Fetch first.")
        before = G.refs(r)
        data = {p: (f.read_bytes() if (f := F.local(d, p)).is_file() else None) for p in paths}
        if not d.base:
            data = {p: v for p, v in data.items() if v is not None}
        new = G.commit_files(r, branch, data, message, who, email)
        if new:
            d.base = new
            d.save(update_fields=["base", "updated"])
            ci.after_push(r, before, G.refs(r), who)
        return (new or d.base)[:8]


def send(d):
    if F.boxed(d):
        return _git(d, "push -u origin HEAD", 100).strip()[-600:]
    return "Your commits are in the box's Git already."


def fetch(d):
    """Bring what others did."""
    if F.boxed(d):
        _git(d, "-c pull.rebase=false pull --no-edit --autostash", 100)
        F.sync(d)
        return "Up to date."
    r = d.ws.repo
    with F.alone(d):
        head = G.resolve(r, d.branch or r.default_branch)
        if not head or head == d.base:
            return "Up to date."
        mine = {f["path"] for f in status(d)["files"]}
        a, b = leaks.files_at(r, d.base) if d.base else {}, leaks.files_at(r, head)
        theirs = {p for p in set(a) | set(b) if a.get(p) != b.get(p)}
        both = sorted(p for p in mine & theirs if not (p in b and F.local(d, p).is_file() and _blob_sha(F.local(d, p).read_bytes()) == b[p][0]))
        if both:
            raise GitProblem("You and somebody else changed the same files: " + ", ".join(both[:6]) + ". Commit yours to a new branch and make a merge request, or take back your changes there.")
        blobs = {}
        for p in theirs - mine:
            if p in b:
                blobs.setdefault(b[p][0], []).append(p)
            else:
                F._drop(d, p)
        for h, data in leaks.blobs(r, list(blobs)):
            for p in blobs[h]:
                F._put(F.local(d, p), data)
        d.base = head
        d.save(update_fields=["base", "updated"])
        return f"{len(theirs)} file{'s' if len(theirs) != 1 else ''} came."


def discard(d, paths):
    st = {f["path"]: f for f in status(d)["files"]}
    for p in [F.clean(p) for p in paths]:
        f = st.get(p)
        if f is None:
            continue
        if f["s"] in ("?", "A"):
            F.remove(d, p)
            if f["s"] == "A" and F.boxed(d):
                _git(d, f"rm -q --cached --ignore-unmatch -- {Q(p)}", ok=None)
        elif F.boxed(d):
            _git(d, f"checkout HEAD -- {Q(p)}")
        else:
            F.write(d, p, G.blob(d.ws.repo, d.base, p, 6_000_000)[0])
    F.sync(d)


def branches(d):
    r = d.ws.repo
    if F.boxed(d):
        t = _git(d, "for-each-ref --format='%(refname)' refs/heads refs/remotes/origin").split("\n")
        here = [x[11:] for x in t if x.startswith("refs/heads/")]
        there = [x[20:] for x in t if x.startswith("refs/remotes/origin/") and not x.endswith("/HEAD")]
        return sorted(dict.fromkeys(here + there))
    return sorted(set(G.refs(r)["heads"]) | {d.branch or r.default_branch})


def switch(d, name, new=False):
    if not NAME.match(name or ""):
        raise GitProblem("That is no name for a branch.")
    if F.boxed(d):
        _git(d, f"switch {'-c ' if new else ''}{Q(name)}")
        F.sync(d)
        return
    r = d.ws.repo
    if new:
        if G.resolve(r, name):
            raise GitProblem("There is a branch with this name.")
        if d.base:
            G.create_branch(r, name, d.base)                     # your changes come along
        d.branch = name
        d.save(update_fields=["branch", "updated"])
        return
    if status(d)["files"]:
        raise GitProblem("Commit your changes first, or take them back.")
    if not G.resolve(r, name):
        raise GitProblem("There is no such branch.")
    with F.alone(d):
        F.checkout(d, name)


def history(d, n=60):
    if F.boxed(d):
        t = _git(d, f"log -n {int(n)} --format=%h%x02%an%x02%cI%x02%s", ok=(0, 128))
        return [dict(zip(("sha", "who", "at", "text"), x.split("\x02"))) for x in t.split("\n") if x.count("\x02") == 3]
    from datetime import datetime, timezone
    return [{"sha": c["sha"][:8], "who": c["author"], "at": datetime.fromtimestamp(c["time"], timezone.utc).isoformat(), "text": c["subject"]} for c in (G.log(d.ws.repo, d.base, n) if d.base else [])]
