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


def commit_files(repo, branch, changes, message, author, email="", start=None, move=True):
    """Commit {path: bytes | None (delete)} onto a branch without a work tree.  Creates the branch if needed
    (from `start`, or empty).  Returns the new commit's sha, or None when nothing changed. move=False: the commit is
    made, the branch stays where it is."""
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
        if not move:
            return new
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


# ─────────────────────────── linked to GitHub (or GitLab, any Git host): safe both ways ───────────────────────────
GH = re.compile(r"^(?:https?://|ssh://)?(?:git@)?(?:www\.)?github\.com[/:]([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?"
                r"(?:/(?:tree|blob)/([^\s?#]+))?/?(?:[?#].*)?$")
SHORT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?$")


def remote_url(text):
    """What people paste → (an https clone address, the branch it named or ""). github.com/owner/repo, owner/repo,
    https://github.com/owner/repo/tree/dev, git@github.com:owner/repo.git, or any https:// Git address."""
    t = (text or "").strip()
    m = GH.match(t) or (None if "/" not in t or "://" in t or "@" in t else SHORT.match(t))
    if m:
        owner, name = m.group(1), m.group(2)
        branch = (m.group(3) or "").strip("/") if m.re is GH else ""     # may hold a folder too: pick_branch decides
        return f"https://github.com/{owner}/{name}.git", branch
    if re.match(r"^https://[^\s@/]+(:\d+)?/[^\s]+$", t):
        return t, ""
    raise GitError("Paste a GitHub address (github.com/owner/project) or an https:// Git address.")


def pick_branch(asked, heads, head=""):
    """The branch a pasted address or a person named (github.com/o/p/tree/feature/x/src → feature/x), else the
    remote's own default, else main / master."""
    asked = (asked or "").strip("/")
    while asked:
        if asked in heads:
            return asked
        asked = asked.rpartition("/")[0]
    for b in (head, "main", "master"):
        if b and b in heads:
            return b
    return sorted(heads)[0] if heads else ""


def _auth(url, secret):
    """Git settings through the environment (never on the command line, never in the address): the token as the
    password of a Basic login, the way GitHub, GitLab and Gitea all take it."""
    if not secret:
        return {}
    import base64
    user = "x-access-token" if "github.com" in url else "oauth2"
    b64 = base64.b64encode(f"{user}:{secret}".encode()).decode()
    m = re.match(r"^(https?://[^/@\s]+)/", url or "")
    key = f"http.{m.group(1)}/.extraHeader" if m else "http.extraHeader"     # only ever to that host, not a redirect
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": f"Authorization: Basic {b64}"}


def _plain(secret, err):
    """git's answer → what a person can act on (the token never in it)."""
    msg = str(err)
    low = msg.lower()
    if "repository not found" in low:
        return ("Not found: check the address — or the token may not read this project." if secret else
                "Not found: check the address — or it is private: add a token that may read it.")
    if "could not read username" in low or "authentication failed" in low or "invalid username or" in low:
        return ("GitHub did not take the token (wrong or expired), or the project is not there." if secret else
                "Not found on GitHub — or it is private: add a token that may read it.")
    # what GitHub answers to a push, most telling first: its reason comes long before git's own last line
    if "gh013" in low and "secret" in low or "push cannot contain secrets" in low or "secret-scanning" in low:
        places = ", ".join(dict.fromkeys(re.findall(r"path:\s*(\S+)", msg)))
        return ("GitHub found a password or key in the commits" + (f" ({places[:90]})" if places else "") + " and stopped the push. "
                "Take it out on the project's Secrets page, clean the old versions there, then push again.")
    if "gh007" in low or "private email" in low:
        return ("Your GitHub account hides your e-mail address, and these commits have it. On GitHub › Settings › Emails, "
                "untick “Block command line pushes that expose my email”, then push again.")
    if "workflow" in low and "scope" in low or "without `workflow" in low or "without `workflows" in low:
        return "The commits change .github/workflows, and the token may not: give it Workflows: Read and write too (classic token: the workflow box)."
    if "gh006" in low or "gh013" in low or "protected branch" in low or "rule violations" in low:
        why = re.findall(r"(?m)^remote:\s*-\s*(.+?)\s*$", msg)
        return ("GitHub protects this branch" + (f" ({'; '.join(why)[:110]})" if why else "") + ". On GitHub › the project › Settings › Rules "
                "or Branches, let your account push to it, then push again.")
    if "gh001" in low or "exceeds github's file size limit" in low:
        return "A file in the commits is bigger than GitHub takes (100 MB)."
    if "archived" in low and "read-only" in low:
        return "This project is archived on GitHub: nobody can push to it until it is unarchived."
    if "permission to" in low and "denied" in low or "error: 403" in low or "write access to repository not granted" in low:
        if secret.startswith("github_pat_"):
            return ("The token is good but may only read. On GitHub › Settings › Developer settings › Fine-grained tokens › this token: "
                    "choose this project under Repository access, and set Contents to Read and write.")
        if secret.startswith("ghp_"):
            return ("The token is good but may only read. On GitHub › Settings › Developer settings › Tokens (classic) › this token: tick "
                    "“repo”. It must be the token of an account that may push to this project.")
        return "The token may not push here: it needs Contents: Read and write for this project."
    if "non-fast-forward" in low or "fetch first" in low or "stale info" in low:
        return "It changed on GitHub a moment ago: press Pull now, then push again."
    if "could not resolve host" in low or "failed to connect" in low or "timed out" in low:
        return "The box could not reach it: is the internet up?"
    if secret:
        msg = msg.replace(secret, "••••")
    said = [ln[7:].strip() for ln in msg.splitlines() if ln.startswith("remote:") and re.search(r"\w", ln[7:])]
    why = re.findall(r"\[(?:remote )?rejected\]\s*(?:\S+ -> \S+ )?\(([^)]+)\)", msg)
    if said or why:
        return " · ".join(dict.fromkeys(said[:4] + why))[:300]
    return msg[-300:]


def may_push(repo, url, secret):
    """Would the remote let this token write? Asked for real, with nothing sent (push --dry-run). → "" or what is wrong"""
    heads = refs(repo)["heads"]
    if not secret or not heads:
        return ""
    b = repo.default_branch if repo.default_branch in heads else sorted(heads)[0]
    try:
        p = git(repo, "push", "--dry-run", "--porcelain", url, f"refs/heads/{ref_ok(b)}:refs/heads/easyhotspot-token-check",
                timeout=60, env=_auth(url, secret), check=False)
    except GitError as e:
        return str(e)
    return "" if p.returncode == 0 else _plain(secret, p.stderr + "\n" + p.stdout)


def remote_heads(url, secret=""):
    """{"head": default branch, "heads": {name: sha}} of a remote, without fetching anything."""
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(base()), "GIT_CONFIG_NOSYSTEM": "1",
         "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", **_auth(url, secret)}
    try:
        p = subprocess.run(["git", "ls-remote", "--symref", url, "HEAD", "refs/heads/*"], capture_output=True, text=True,
                           env=e, timeout=60)
    except FileNotFoundError:
        raise GitError("git is not installed on the box (apt install git)") from None
    except subprocess.TimeoutExpired:
        raise GitError("The host did not answer within a minute.") from None
    if p.returncode != 0:
        raise GitError(_plain(secret, p.stderr.strip() or "git ls-remote failed"))
    head, heads = "", {}
    for ln in p.stdout.splitlines():
        if ln.startswith("ref: ") and ln.endswith("\tHEAD"):
            head = ln[5:].split("\t")[0].removeprefix("refs/heads/")
        elif "\trefs/heads/" in ln:
            sha, ref = ln.split("\t", 1)
            heads[ref.removeprefix("refs/heads/")] = sha
    return {"head": head, "heads": heads}


def _ancestor(repo, a, b):
    return git(repo, "merge-base", "--is-ancestor", a, b, check=False).returncode == 0


WAS_THERE = ("same", "ahead", "behind", "diverged", "theirs", "gone")


def link_state(repo, known=None):
    """Per branch, the box against the last look at the remote: same / ahead (work here) / behind (work there) /
    diverged (work on both sides) / new (made here) / theirs (made there) / gone (deleted there, kept here).
    known: the last answer, so that a branch deleted there is not taken for one made here and pushed back."""
    known = known or {}
    mine = refs(repo)["heads"]
    theirs = {}
    for ln in git(repo, "for-each-ref", "--format=%(objectname) %(refname)", "refs/remotes/upstream").splitlines():
        sha, ref = ln.split(" ", 1)
        theirs[ref.removeprefix("refs/remotes/upstream/")] = sha
    out = {}
    for b in sorted(set(mine) | set(theirs)):
        m, t = mine.get(b), theirs.get(b)
        if m and not t:
            out[b] = "gone" if known.get(b) in WAS_THERE else "new"
        elif t and not m:
            out[b] = "theirs"
        elif m == t:
            out[b] = "same"
        elif _ancestor(repo, m, t):
            out[b] = "behind"
        elif _ancestor(repo, t, m):
            out[b] = "ahead"
        else:
            out[b] = "diverged"
    return out


def _merged_there(repo, sha):
    return bool(git(repo, "for-each-ref", "--contains", sha, "--format=%(refname)", "refs/remotes/upstream").strip())


def link_pull(repo, url, secret="", known=None, keep=()):
    """The remote → the box, never losing work done here: new branches arrive, branches that only moved on there move
    here too (fast-forward). A branch changed on both sides stays as it is here, and says so. A branch deleted there
    goes here too when everything in it is already there (merged); with work of its own it stays. keep: branches never
    deleted (the default one). → {branch: what happened}"""
    known = known or {}
    try:
        git(repo, "fetch", "--prune", "--no-tags", url, "+refs/heads/*:refs/remotes/upstream/*", timeout=900,
            env=_auth(url, secret))
        git(repo, "fetch", "--no-prune", url, "refs/tags/*:refs/tags/*", timeout=900, env=_auth(url, secret), check=False)
    except GitError as e:
        raise GitError(_plain(secret, e)) from None
    done = {}
    mine = refs(repo)["heads"]
    for b, st in link_state(repo, known).items():
        if st in ("theirs", "behind"):
            new = git(repo, "rev-parse", f"refs/remotes/upstream/{b}").strip()
            git(repo, "update-ref", f"refs/heads/{ref_ok(b)}", new, mine.get(b, "0" * 40), env={"EHS_FORGE_MERGE": "1"})
            done[b] = "arrived" if st == "theirs" else "pulled"
        elif st == "gone" and b not in keep and _merged_there(repo, mine[b]):
            git(repo, "update-ref", "-d", f"refs/heads/{ref_ok(b)}", mine[b], env={"EHS_FORGE_MERGE": "1"})
            done[b] = "deleted (it was deleted there, merged)"
        else:
            done[b] = st
    return done


def link_push(repo, url, secret, branches=None, known=None):
    """The box → the remote: the branches with work done here (ahead, or new here; one deleted there only when named).
    Never a forced push and never a deletion: a branch that also changed there is left for a person to merge.
    → {branch: what happened}"""
    if not secret:
        raise GitError("Add a token first: pushing needs one with write access.")
    out = {}
    for b, st in link_state(repo, known).items():
        if branches and b not in branches:
            continue
        if st in ("ahead", "new") or st == "gone" and branches:
            p = git(repo, "push", "--porcelain", url, f"refs/heads/{ref_ok(b)}:refs/heads/{b}", timeout=900,
                    env=_auth(url, secret), check=False)
            if p.returncode == 0:
                git(repo, "update-ref", f"refs/remotes/upstream/{b}", refs(repo)["heads"][b])
                out[b] = "pushed"
            else:
                out[b] = "refused: " + _plain(secret, p.stderr + "\n" + p.stdout)
        elif st == "diverged":
            out[b] = "changed on both sides: merge first"
        elif st == "gone":
            out[b] = "deleted there: push it by name to bring it back"
        else:
            out[b] = st
    return out
