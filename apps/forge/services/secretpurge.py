"""Taking secrets out of a project's old versions, here and on GitHub.

Git keeps every version, so a password removed today is still in yesterday's commit. This makes every commit again
without it (git fast-export → the values replaced → git fast-import, in a repository of its own), checks that the code
of today is the same to the byte, and only then replaces GitHub's branches and tags — all of them or none
(push --atomic, with a lease: not if somebody pushed in between). A bundle of everything as it was stays on the box.

Commit ids change from the first commit that had a secret on, so every other copy of the project must be fetched again."""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from django.conf import settings

from apps.devices.models import decrypt

from ..models import Deployment, MergeRequest, Pipeline, Secret
from . import git as G
from . import secretfix as F
from . import secretscan as S
from .leaks import LeakError, Steps, _forms, files_at, look, mark, scan_history

GONE = b"REMOVED-SECRET"
KEEP_DAYS = 30


def folder():
    p = Path(settings.DATA_DIR) / "forge" / "before-cleaning"
    p.mkdir(parents=True, exist_ok=True)
    os.chmod(p, 0o700)
    return p


def backups(repo):
    return [{"name": f.name, "at": f.stat().st_mtime, "size": f.stat().st_size} for f in sorted(folder().glob(f"{repo.name}--*.bundle"), reverse=True)]


def keep_copy(repo):
    """Everything as it is now, in one file on the box."""
    copy = folder() / f"{repo.name}--{time.strftime('%Y%m%d-%H%M%S')}.bundle"
    old_mask = os.umask(0o077)
    try:
        G.git(repo, "bundle", "create", str(copy), "--branches", "--tags", timeout=900)
    finally:
        os.umask(old_mask)
    copy.chmod(0o600)                                        # git's shared repositories would let the group read it
    return copy


def cleanup():
    for f in folder().glob("*.bundle"):
        if f.stat().st_mtime < time.time() - KEEP_DAYS * 86400:
            f.unlink()


def _env():
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(G.base()), "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C.UTF-8"}


def _path(raw):
    """A path of the stream, unquoted."""
    if raw.startswith(b'"') and raw.endswith(b'"'):
        return re.sub(rb'\\([0-7]{3}|.)', lambda m: bytes([int(m.group(1), 8)]) if len(m.group(1)) == 3 else
                      {b"n": b"\n", b"t": b"\t"}.get(m.group(1), m.group(1)), raw[1:-1])
    return raw


def rewrite_stream(src, dst, forms, drop):
    """git fast-export's stream with the values replaced and the dropped files left out. → {mark: old commit id}"""
    marks, cur = {}, b""
    while True:
        ln = src.readline()
        if not ln:
            break
        if ln.startswith(b"data "):
            n = int(ln[5:])
            data = src.read(n)
            for v in forms:
                if v in data:
                    data = data.replace(v, GONE)
            dst.write(b"data %d\n" % len(data))
            dst.write(data)
            continue
        if ln.startswith(b"mark "):
            cur = ln[5:].strip()
        elif ln.startswith(b"original-oid "):
            if cur:                                          # a tag has an id and no mark: it must not take the last commit's
                marks[cur] = ln[13:].strip().decode()
            cur = b""
            continue
        elif ln.startswith(b"M ") and drop:
            if _path(ln.rstrip(b"\n").split(b" ", 3)[3]) in drop:
                continue
        elif ln.startswith((b"D ", b"R ", b"C ")) and drop and ln.startswith(b"D ") and _path(ln[2:].rstrip(b"\n")) in drop:
            continue
        dst.write(ln)
    return marks


def make_clean(repo, tmp, values, drop):
    """A new bare repository with every branch and tag of this one, without the values. → {old commit: new commit}"""
    subprocess.run(["git", "init", "--bare", "--quiet", str(tmp)], check=True, capture_output=True, env=_env())
    marks_file = tmp / "ehs-marks"
    forms = sorted({x.encode() for v in values for x in _forms(v)}, key=len, reverse=True)
    out = subprocess.Popen(["git", "--git-dir", str(G.path(repo)), "fast-export", "--branches", "--tags", "--show-original-ids", "--signed-tags=strip",
                            "--tag-of-filtered-object=rewrite", "--reencode=no", "--full-tree"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env())
    into = subprocess.Popen(["git", "--git-dir", str(tmp), "fast-import", "--quiet", "--force", f"--export-marks={marks_file}"],
                            stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=_env())
    try:
        marks = rewrite_stream(out.stdout, into.stdin, forms, {p.encode() for p in drop})
    except BrokenPipeError:
        marks = {}
    try:
        into.stdin.close()
    except BrokenPipeError:
        pass
    err = into.stderr.read().decode(errors="replace") + out.stderr.read().decode(errors="replace")
    if out.wait() or into.wait() or not marks_file.exists():
        raise LeakError(f"The history could not be made again: {err.strip()[-200:]}")
    new = {}
    for ln in marks_file.read_text().splitlines():
        m, sha = ln.split()
        if m.encode() in marks:
            new[marks[m.encode()]] = sha
    return new


def _in_tips(repo, values):
    """{value: where today's code (any branch) still has it}"""
    out = {}
    from .leaks import blobs
    for b, sha in G.refs(repo)["heads"].items():
        files = {s: p for p, (s, n) in files_at(repo, sha).items() if n <= 30 * 1024 * 1024}
        for s, data in blobs(repo, list(files)):
            for v in values:
                if v not in out and any(x.encode() in data for x in _forms(v)):
                    out[v] = f"{files[s]} ({b})"
    return out


def purge(repo, by=""):
    """Every old version without the secrets that are not in today's code any more."""
    st = Steps(repo, "Cleaning the old versions")
    secret = decrypt(repo.mirror_secret_enc) if repo.mirror_secret_enc else ""
    linked = repo.mirror_mode == "link" and bool(repo.mirror_url)
    tmp = None
    try:
        st.step("Looking where things stand")
        if linked:
            if not secret:
                raise LeakError("Add a GitHub token first (Contents: Read and write).")
            from ..tasks import link_sync
            r = link_sync(repo)
            repo.refresh_from_db()
            bad = [b for b, v in (repo.link_state or {}).items() if v == "diverged"]
            if r.get("note") or bad:
                raise LeakError(r.get("note") or f"Changed on both sides, merge first: {', '.join(bad)}.")
        sealed = list(Secret.objects.filter(repo=repo))
        known = {decrypt(s.value_enc) for s in sealed if s.in_env and s.note and not s.path}
        found = scan_history(repo, known)
        ok = set(repo.leaks_ok or [])
        values = {v for v in found if F.everywhere(v) and mark(v) not in ok}
        drop = {s.path for s in sealed if s.path} | _env_files(repo) | set((repo.leaks or {}).get("dropped") or [])
        tips = set()
        for sha in G.refs(repo)["heads"].values():
            tips |= set(files_at(repo, sha))
        drop -= tips
        still = _in_tips(repo, values)                       # today's code must stay the same: what is in it stays in the old ones
        values -= set(still)
        if not values and not drop:
            raise LeakError(f"Today's code still has them: {', '.join(sorted(set(still.values()))[:6])}. Move them out first (above)." if still else
                            "The old versions have none of them.")
        st.note((f"{len(still)} still in today's code stay. " if still else "") +f"{len(values)} value{'s' if len(values) != 1 else ''}" + (f", {len(drop)} file{'s' if len(drop) != 1 else ''}" if drop else ""))
        st.step("Keeping a copy of everything as it is, on the box only")
        keep_copy(repo)
        st.step("Making every version again without them")
        before = G.refs(repo)
        tmp = Path(tempfile.mkdtemp(dir=G.base().parent, prefix="clean-"))
        clean = tmp / "clean.git"
        new = make_clean(repo, clean, values, drop)

        def in_clean(*a):
            return subprocess.run(["git", "--git-dir", str(clean), *a], capture_output=True, text=True, env=_env(), check=True).stdout
        after = {"heads": {}, "tags": {}}
        for ln in in_clean("for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/tags").splitlines():
            sha, ref = ln.split(" ", 1)
            kind, name = ref.split("/", 2)[1:]
            after[kind][name] = sha
        st.step("Checking that today's code is the same, to the byte")
        if set(after["heads"]) != set(before["heads"]) or set(after["tags"]) != set(before["tags"]):
            raise LeakError("A branch or tag was missing afterwards.")
        for b, sha in before["heads"].items():
            if G.git(repo, "rev-parse", f"{sha}^{{tree}}").strip() != in_clean("rev-parse", f"{after['heads'][b]}^{{tree}}").strip():
                raise LeakError(f"The branch {b} would have changed.")
            if G.git(repo, "rev-list", "--count", sha).strip() != in_clean("rev-list", "--count", after["heads"][b]).strip():
                raise LeakError(f"The branch {b} would have lost commits.")
        if _still(clean, values):
            raise LeakError("A value was still there afterwards.")
        moved = {b for b in before["heads"] if before["heads"][b] != after["heads"][b]}
        st.note(f"{sum(1 for a, b in new.items() if a != b)} commits made again, {len(before['heads'])} branches the same as before.")
        if linked:
            st.step("Replacing the old versions on GitHub")
            _push(repo, clean, secret, before, after, st)
        st.step("Replacing them on the box")
        G.git(repo, "fetch", "--quiet", "--force", "--no-tags", str(clean), "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*",
              timeout=900, env={"EHS_FORGE_MERGE": "1"})
        if linked:
            for ln in G.git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes/upstream").splitlines():
                b = ln.removeprefix("refs/remotes/upstream/")
                if b in after["heads"]:
                    G.git(repo, "update-ref", ln, after["heads"][b])
                else:
                    G.git(repo, "update-ref", "-d", ln)
        _follow(repo, new)
        G.git(repo, "reflog", "expire", "--expire=now", "--all", check=False)
        G.git(repo, "gc", "--quiet", "--prune=now", timeout=1800, check=False)
        if linked:
            repo.link_state = G.link_state(repo)
            repo.save(update_fields=["link_state"])
    except (LeakError, G.GitError, subprocess.CalledProcessError, OSError) as e:
        st.end(False, f"{e} The project is as it was.")
        return False
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    look(repo, history=True)
    st.end(True, "Old versions have no passwords any more" + (", here and on GitHub" if linked else "") + "."
           + (f" On other computers: git fetch, then git reset --hard origin/{repo.default_branch} (save open work first)." if moved else ""))
    return True


def _env_files(repo):
    """.env files old versions had (samples stay)."""
    out = set()
    for ln in G.git(repo, "rev-list", "--objects", "--all", timeout=600).splitlines():
        p = ln.partition(" ")[2]
        if p and S.ENV_FILE.search(p) and not S.ENV_SAMPLE.search(p):
            out.add(p)
    return out


def _still(clean, values):
    forms = [x.encode() for v in values for x in _forms(v)]
    p = subprocess.Popen(["git", "--git-dir", str(clean), "cat-file", "--batch-all-objects", "--batch"], stdout=subprocess.PIPE, env=_env())
    try:
        while True:
            head = p.stdout.readline().split()
            if len(head) != 3:
                return False
            data = p.stdout.read(int(head[2]) + 1)
            if any(f in data for f in forms):
                return True
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def _push(repo, clean, secret, before, after, st):
    """All or nothing, and only over what we last saw there."""
    there = G.remote_heads(repo.mirror_url, secret)["heads"]
    specs, leases = [], []
    for b, sha in there.items():
        seen = G.git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/upstream/{b}", check=False).stdout.strip()
        if seen != sha:
            raise LeakError(f"Somebody pushed to {b} a moment ago: try again.")
        if b in after["heads"]:
            specs.append(f"+refs/heads/{b}:refs/heads/{b}")
            leases.append(f"--force-with-lease=refs/heads/{b}:{sha}")
        else:
            st.warn(f"The branch {b} is only on GitHub: it was left.")
    tags = subprocess.run(["git", "ls-remote", "--tags", repo.mirror_url], capture_output=True, text=True, timeout=120,
                          env={**_env(), "GIT_TERMINAL_PROMPT": "0", **G._auth(repo.mirror_url, secret)}).stdout
    for ln in tags.splitlines():
        ref = ln.split("\t")[1] if "\t" in ln else ""
        t = ref.removeprefix("refs/tags/")
        if ref and not ref.endswith("^{}") and after["tags"].get(t) and after["tags"][t] != before["tags"].get(t):
            specs.append(f"+refs/tags/{t}:refs/tags/{t}")
    p = subprocess.run(["git", "--git-dir", str(clean), "push", "--porcelain", "--atomic", *leases, repo.mirror_url, *specs],
                       capture_output=True, text=True, timeout=1800, env={**_env(), "GIT_TERMINAL_PROMPT": "0", **G._auth(repo.mirror_url, secret)})
    if p.returncode:
        said = p.stderr + p.stdout
        if re.search(r"protected branch|GH006|GH013|rule violations", said):
            raise LeakError("GitHub protects a branch against this. Allow force pushes for it for a moment (Settings › Branches or Rules on GitHub), then try again.")
        raise LeakError("GitHub did not take it: " + G._plain(secret, said.strip()))


def _follow(repo, new):
    """What the box remembers by commit id, on the new ids."""
    from apps.docker.models import AppDeploy
    for q, field in ((Pipeline.objects.filter(repo=repo), "sha"), (Deployment.objects.filter(repo=repo), "sha"),
                     (MergeRequest.objects.filter(repo=repo), "merged_sha"), (AppDeploy.objects.filter(app__repo=repo), "sha")):
        for pk, sha in list(q.exclude(**{field: ""}).values_list("pk", field)):
            if new.get(sha, sha) != sha:
                q.model.objects.filter(pk=pk).update(**{field: new[sha]})
