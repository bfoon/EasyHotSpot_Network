"""Git, through the git program on bare repositories (DATA_DIR/forge/repos/<name>.git).  Nothing here checks a work
tree out: web edits and merges are made with plumbing (a private index, merge-tree), so they are safe while people
push."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings

REF = re.compile(r"^(?!-)(?!.*(\.\.|//|@\{|\\|\s|[~^:?*\[]))[A-Za-z0-9._/+\-]{1,180}(?<!\.lock)(?<!/)(?<!\.)$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
HOOK = """#!/bin/sh
# EasyHotSpot: protected branches change only through merge requests (the box sets EHS_FORGE_MERGE itself)
[ -n "$EHS_FORGE_MERGE" ] && exit 0
[ -f "$GIT_DIR/ehs-protected" ] || exit 0
while read old new ref; do
  b="${ref#refs/heads/}"
  while IFS= read -r pat; do
    [ -z "$pat" ] && continue
    case "$b" in $pat) echo "EasyHotSpot: '$b' is protected - push a branch and open a merge request." >&2; exit 1;; esac
  done < "$GIT_DIR/ehs-protected"
done
exit 0
"""


class GitError(Exception):
    pass


def base():
    p = Path(settings.DATA_DIR) / "forge" / "repos"
    p.mkdir(parents=True, exist_ok=True)
    return p


def path(repo):
    name = repo if isinstance(repo, str) else repo.name
    if not re.match(r"^[a-z0-9][a-z0-9._-]{0,59}$", name):
        raise GitError("bad repository name")
    return base() / f"{name}.git"


def git(repo, *args, input=None, env=None, check=True, text=True, timeout=120):
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(base()), "GIT_CONFIG_NOSYSTEM": "1",
         "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", **(env or {})}
    try:
        # shared by the ehs group: the web pages (user ehs) and the box's console (user ehsconsole) both write here
        p = subprocess.run(["git", "-c", "core.sharedRepository=group", "--git-dir", str(path(repo)), *args],
                           input=input, capture_output=True, env=e, timeout=timeout, text=text,
                           errors="replace" if text else None)
    except FileNotFoundError:
        raise GitError("git is not installed on the box (apt install git)") from None
    except subprocess.TimeoutExpired:
        raise GitError("git took too long") from None
    if check and p.returncode != 0:
        err = (p.stderr if text else p.stderr.decode(errors="replace")).strip()[-400:] or "git failed"
        if "insufficient permission" in err or "Permission denied" in err:
            _ask_repair()
            raise GitError("The repository's files belong to another user of the box — the box puts that right by "
                           "itself in a minute; try again then.")
        raise GitError(err)
    return p.stdout if check else p


def _ask_repair():
    """The root agent gives the repositories back to the ehs group (agent/webguard.py, owners)."""
    try:
        from agent.client import call
        call("web_fix_owners", timeout=60)
    except Exception:                                   # noqa: BLE001 — the web guardian does it on its round anyway
        pass


def ref_ok(name):
    if not REF.match(name or ""):
        raise GitError(f"bad branch or tag name: {name!r}")
    return name


def rev_ok(rev):
    if not (SHA.match(rev or "") or REF.match(rev or "")):
        raise GitError("bad revision")
    return rev


def init(repo):
    p = path(repo)
    if p.exists():
        raise GitError("it exists already")
    subprocess.run(["git", "init", "--bare", "--quiet", "--shared=group", f"--initial-branch={repo.default_branch}",
                    str(p)], check=True, capture_output=True)
    git(repo, "config", "http.receivepack", "true")
    git(repo, "config", "receive.denyNonFastForwards", "false")
    git(repo, "config", "gc.auto", "200")
    write_hooks(repo)
    return p


def write_hooks(repo):
    p = path(repo)
    (p / "hooks").mkdir(exist_ok=True)
    hook = p / "hooks" / "pre-receive"
    hook.write_text(HOOK)
    hook.chmod(0o755)
    (p / "ehs-protected").write_text("\n".join(repo.protected or []) + "\n")


def delete(repo):
    shutil.rmtree(path(repo), ignore_errors=True)


def resolve(repo, rev):
    p = git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", rev_ok(rev) + "^{commit}", check=False)
    return p.stdout.strip() if p.returncode == 0 else None


def refs(repo):
    """{"heads": {name: sha}, "tags": {name: sha}}"""
    out = {"heads": {}, "tags": {}}
    for ln in git(repo, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/tags").splitlines():
        sha, ref = ln.split(" ", 1)
        kind, name = ref.split("/", 2)[1:]
        out[kind][name] = sha
    return out


def branches(repo):
    fmt = "%(refname:short)%00%(objectname)%00%(committerdate:unix)%00%(authorname)%00%(subject)"
    out = []
    for ln in git(repo, "for-each-ref", "--sort=-committerdate", f"--format={fmt}", "refs/heads").splitlines():
        n, sha, ts, au, sub = (ln.split("\0") + [""] * 5)[:5]
        out.append({"name": n, "sha": sha, "time": int(ts or 0), "author": au, "subject": sub})
    return out


def tags(repo):
    fmt = "%(refname:short)%00%(objectname)%00%(creatordate:unix)%00%(subject)"
    return [dict(zip(("name", "sha", "time", "subject"), ln.split("\0")))
            for ln in git(repo, "for-each-ref", "--sort=-creatordate", f"--format={fmt}", "refs/tags").splitlines()]


LOGFMT = "%H%x00%P%x00%an%x00%ae%x00%at%x00%s%x00%b%x1e"


def _commits(text):
    out = []
    for rec in text.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        h, parents, an, ae, at, s, b = (rec.split("\0") + [""] * 7)[:7]
        out.append({"sha": h, "parents": parents.split(), "author": an, "email": ae, "time": int(at or 0), "subject": s,
                    "body": b.strip()})
    return out


def log(repo, rev, n=40, skip=0, file=None, rng=None):
    args = ["log", f"--format={LOGFMT}", f"-n{int(n)}", f"--skip={int(skip)}", "--end-of-options", rng or rev_ok(rev)]
    if file:
        args += ["--", file]
    p = git(repo, *args, check=False)
    return _commits(p.stdout) if p.returncode == 0 else []


def tree(repo, rev, sub=""):
    sub = sub.strip("/")
    spec = f"{rev_ok(rev)}:{sub}" if sub else rev_ok(rev)
    p = git(repo, "ls-tree", "-l", "-z", "--end-of-options", spec, check=False)
    if p.returncode != 0:
        raise GitError("no such folder")
    out = []
    for item in p.stdout.split("\0"):
        if not item:
            continue
        meta, name = item.split("\t", 1)
        mode, typ, sha, size = meta.split()
        out.append({"name": name, "path": f"{sub}/{name}".strip("/"), "type": "dir" if typ == "tree" else "file"
                    if typ == "blob" else "module", "size": 0 if size == "-" else int(size), "sha": sha})
    out.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
    return out


def blob(repo, rev, file, limit=2 * 1024 * 1024):
    p = git(repo, "cat-file", "blob", "--end-of-options", f"{rev_ok(rev)}:{file.strip('/')}", check=False, text=False)
    if p.returncode != 0:
        raise GitError("no such file")
    data = p.stdout
    return data if limit is None else data[:limit], len(data)


def diff(repo, a, b, three_dot=False, limit=600000):
    rng = f"{rev_ok(a)}{'...' if three_dot else '..'}{rev_ok(b)}"
    stat = git(repo, "diff", "--numstat", "--end-of-options", rng)
    patch = git(repo, "diff", "--patch", "--no-color", "-M", "--end-of-options", rng)
    files = []
    for ln in stat.splitlines():
        add, rem, name = ln.split("\t", 2)
        files.append({"path": name, "added": 0 if add == "-" else int(add), "removed": 0 if rem == "-" else int(rem)})
    return {"files": files, "patch": patch[:limit], "cut": len(patch) > limit}


def show(repo, sha):
    c = log(repo, sha, 1)
    if not c:
        raise GitError("no such commit")
    c = c[0]
    if c["parents"]:
        d = diff(repo, c["parents"][0], c["sha"])
    else:
        empty = git(repo, "hash-object", "-t", "tree", "/dev/null").strip()
        stat = git(repo, "diff", "--numstat", empty, c["sha"])
        patch = git(repo, "diff", "--patch", "--no-color", empty, c["sha"])
        d = {"files": [{"path": x.split("\t", 2)[2], "added": int(x.split("\t")[0]) if x.split("\t")[0] != "-" else 0,
                        "removed": 0} for x in stat.splitlines()], "patch": patch[:600000], "cut": len(patch) > 600000}
    return {**c, **d}


def ahead_behind(repo, a, b):
    p = git(repo, "rev-list", "--left-right", "--count", "--end-of-options", f"{rev_ok(a)}...{rev_ok(b)}", check=False)
    if p.returncode != 0:
        return 0, 0
    x, y = p.stdout.split()
    return int(x), int(y)


def _ident(author, email=""):
    name = re.sub(r"[<>\n]", "", author or "EasyHotSpot")[:80] or "EasyHotSpot"
    mail = re.sub(r"[<>\s]", "", email or f"{name.lower().replace(' ', '.')}@easyhotspot.local")[:120]
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": mail, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": mail}


def commit_files(repo, branch, changes, message, author, email="", start=None):
    """Commit {path: bytes | None (delete)} onto a branch without a work tree.  Creates the branch if needed
    (from `start`, or empty).  Returns the new commit's sha, or None when nothing changed."""
    ref_ok(branch)
    parent = resolve(repo, branch) or (resolve(repo, start) if start else None)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index"), "EHS_FORGE_MERGE": "1", **_ident(author, email)}
        if parent:
            git(repo, "read-tree", parent, env=env)
        for file, data in changes.items():
            file = file.strip("/")
            if not file or ".." in file.split("/") or file.startswith(".git/"):
                raise GitError(f"bad path: {file}")
            if data is None:                     # (--force-remove needs a work tree; --index-info does not)
                git(repo, "update-index", "--index-info", input=f"0 {'0' * 40}\t{file}\n", env=env)
            else:
                sha = git(repo, "hash-object", "-w", "--stdin", input=data, env=env, text=False).decode().strip()
                git(repo, "update-index", "--add", "--cacheinfo", f"100644,{sha},{file}", env=env)
        tree_sha = git(repo, "write-tree", env=env).strip()
        if parent and git(repo, "rev-parse", f"{parent}^{{tree}}").strip() == tree_sha:
            return None
        args = ["commit-tree", tree_sha, "-m", message or "Update"] + (["-p", parent] if parent else [])
        new = git(repo, *args, env=env).strip()
        old = resolve(repo, branch)
        git(repo, "update-ref", f"refs/heads/{branch}", new, *([old] if old else []), env=env)
        return new


def merge(repo, source, target, message, author, email="", squash=False):
    """Merge source into target (no work tree).  Returns (sha, None) or (None, [conflicting files])."""
    s, t = resolve(repo, ref_ok(source)), resolve(repo, ref_ok(target))
    if not s or not t:
        raise GitError("a branch is gone")
    env = {"EHS_FORGE_MERGE": "1", **_ident(author, email)}
    if not squash and git(repo, "merge-base", "--is-ancestor", t, s, check=False).returncode == 0:
        git(repo, "update-ref", f"refs/heads/{target}", s, t, env=env)          # fast-forward
        return s, None
    p = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", t, s, check=False)
    lines = p.stdout.splitlines()
    if p.returncode != 0:
        if p.returncode == 1 and lines:
            return None, [x for x in lines[1:] if x]
        raise GitError(p.stderr.strip()[-300:] or "the merge could not be computed (git 2.38 or newer is needed)")
    parents = ["-p", t] + ([] if squash else ["-p", s])
    new = git(repo, "commit-tree", lines[0], *parents, "-m", message, env=env).strip()
    git(repo, "update-ref", f"refs/heads/{target}", new, t, env=env)
    return new, None


def create_branch(repo, name, start):
    sha = resolve(repo, start)
    if not sha:
        raise GitError("no such starting point")
    if resolve(repo, f"refs/heads/{ref_ok(name)}"):
        raise GitError("that branch exists")
    git(repo, "update-ref", f"refs/heads/{name}", sha, env={"EHS_FORGE_MERGE": "1"})
    return sha


def delete_branch(repo, name):
    git(repo, "update-ref", "-d", f"refs/heads/{ref_ok(name)}", env={"EHS_FORGE_MERGE": "1"})


def tag(repo, name, rev, message, author):
    sha = resolve(repo, rev)
    if not sha:
        raise GitError("no such commit")
    git(repo, "tag", "-a", "-m", message or name, ref_ok(name), sha, env=_ident(author))
    return sha


def export(repo, sha, dest):
    """The files of a commit into a folder (no .git)."""
    os.makedirs(dest, exist_ok=True)
    a = subprocess.Popen(["git", "--git-dir", str(path(repo)), "archive", "--format=tar", sha], stdout=subprocess.PIPE)
    b = subprocess.run(["tar", "-x", "-C", str(dest)], stdin=a.stdout, capture_output=True)
    a.wait()
    if a.returncode or b.returncode:
        raise GitError("could not check the code out")


def size(repo):
    total = 0
    for d, _dirs, files in os.walk(path(repo)):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def mirror(repo, url, mode, secret=""):
    """pull: fetch everything from url (branches and tags, pruned); push: send everything to it."""
    if not re.match(r"^(https?|ssh|git)://[^\s]+$", url or ""):
        raise GitError("the mirror address must start with https:// (or ssh:// git://)")
    if secret and url.startswith("http"):
        url = re.sub(r"^(https?://)", lambda m: f"{m.group(1)}oauth2:{secret}@", url)
    if mode == "pull":
        git(repo, "fetch", "--prune", "--force", url, "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*",
            timeout=900, env={"EHS_FORGE_MERGE": "1"})
    else:
        git(repo, "push", "--mirror", url, timeout=900)
