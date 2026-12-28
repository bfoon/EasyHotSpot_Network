"""Code & pipelines API — /api/v1/forge/…  Administrators and developers (role "Developer") change things;
read-only accounts look.  Box-configuration history, the runner and secrets are for administrators."""
import base64
import functools
import json
import re

from django.core.cache import cache
from django.http import Http404, HttpResponse, JsonResponse
from django.urls import path, re_path
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of
from apps.devices.models import encrypt

from .githttp import READ_ROLES, WRITE_ROLES
from .models import (AccessToken, Comment, Deployment, ForgeSettings, MergeRequest, Pipeline, PJob, Repo, Schedule,
                     Secret)
from .services import boxconfig, ci, sshgit, trust
from .services.linked import import_into
from .services import git as G

ADMIN = ("superadmin", "admin")
R = r"(?P<name>[a-z0-9][a-z0-9._-]{0,59})"


class ApiError(Exception):
    pass


def body(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        raise ApiError("bad JSON") from None


def api(*methods, admin=False):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            from apps.files.api import _authenticate
            if request.method not in methods:
                return JsonResponse({"error": "method not allowed"}, status=405)
            user, err = _authenticate(request)
            if user is None:
                return JsonResponse({"error": err}, status=401)
            role = role_of(user)
            if role not in READ_ROLES or (admin and role not in ADMIN) or (request.method != "GET" and role not in WRITE_ROLES):
                return JsonResponse({"error": "Your account may not do that."}, status=403)
            request.fuser, request.fname = user, user.get_username()
            if "name" in kw:
                repo = Repo.objects.filter(name=kw.pop("name")).first()
                if repo is None:
                    return JsonResponse({"error": "No such repository."}, status=404)
                if repo.is_config and role not in ADMIN:
                    return JsonResponse({"error": "Only administrators see the box's configuration."}, status=403)
                a = (repo,) + a
            try:
                out = fn(request, *a, **kw)
            except (ApiError, G.GitError, ci.CiError, ValueError, KeyError, TypeError) as e:
                return JsonResponse({"error": str(e) or e.__class__.__name__}, status=400)
            except (Pipeline.DoesNotExist, PJob.DoesNotExist, MergeRequest.DoesNotExist, Secret.DoesNotExist,
                    AccessToken.DoesNotExist, Schedule.DoesNotExist, Http404):
                return JsonResponse({"error": "Not found."}, status=404)
            return out if isinstance(out, HttpResponse) else JsonResponse(out)
        return view
    return deco


def repo_json(r, full=False):
    last = r.pipelines.first()
    out = {"name": r.name, "description": r.description, "default_branch": r.default_branch, "public": r.public,
           "is_config": r.is_config, "last_push": r.last_push.isoformat() if r.last_push else None,
           "pipeline": last.status if last else None, "open_mrs": r.mrs.filter(status="open").count(),
           "mirror_mode": r.mirror_mode}
    if full:
        out.update({"protected": r.protected, "require_green": r.require_green, "approvals": r.approvals,
                    "mirror_url": r.mirror_url, "mirror_note": r.mirror_note,
                    "mirrored": r.mirrored.isoformat() if r.mirrored else None, "size": G.size(r),
                    "empty": not G.refs(r)["heads"], "mirror_has_secret": bool(r.mirror_secret_enc),
                    "on_secret": r.on_secret, "held": r.held or {}, "leaks_public": bool((r.leaks or {}).get("public")),
                    "link_push_auto": r.link_push_auto, "link_state": r.link_state, "link_web": link_web(r.mirror_url)})
    return out


def link_web(url):
    """The page of the linked project on its host (https://github.com/owner/project), for a link."""
    m = re.match(r"^https://([^/@\s]+)/(.+?)(?:\.git)?/?$", url or "")
    return f"https://{m.group(1)}/{m.group(2)}" if m else ""


def pipe_json(p, jobs=False):
    out = {"id": p.pk, "number": p.number, "repo": p.repo.name, "ref": p.ref, "sha": p.sha, "message": p.message,
           "author": p.author, "trigger": p.trigger, "status": p.status, "error": p.error, "stages": p.stages,
           "created": p.created.isoformat(), "started": p.started.isoformat() if p.started else None,
           "finished": p.finished.isoformat() if p.finished else None}
    if jobs:
        out["jobs"] = [{"id": j.pk, "name": j.name, "stage": j.stage, "status": j.status, "note": j.note,
                        "when": j.spec.get("when"), "environment": j.spec.get("environment", ""), "artifacts": j.artifacts,
                        "seconds": (j.finished - j.started).total_seconds() if j.finished and j.started else None}
                       for j in p.jobs.all()]
    return out


def mr_json(m, repo=None, full=False):
    out = {"number": m.number, "title": m.title, "source": m.source, "target": m.target, "author": m.author,
           "status": m.status, "created": m.created.isoformat(), "approved_by": m.approved_by,
           "comments": m.comments.count(), "merged_by": m.merged_by}
    if full:
        repo = repo or m.repo
        head = G.resolve(repo, m.source) if m.status == "open" else None
        out.update({"description": m.description, "pipeline": ci.status_for(repo, head) if head else None, "head": head,
                    "thread": [{"id": c.pk, "author": c.author, "body": c.body, "path": c.path, "line": c.line,
                                "created": c.created.isoformat(), "resolved": c.resolved} for c in m.comments.all()]})
        if m.status == "open" and head and G.resolve(repo, m.target):
            out["ahead"], out["behind"] = G.ahead_behind(repo, m.source, m.target)
            out["diff"] = G.diff(repo, m.target, m.source, three_dot=True)
            out["commits"] = G.log(repo, None, 100, rng=f"{m.target}..{m.source}")
            ok, why = can_merge(repo, m)
            out["can_merge"], out["why_not"] = ok, why
    return out


def can_merge(repo, m):
    head = G.resolve(repo, m.source)
    if not head:
        return False, "The source branch is gone."
    if repo.approvals and len(m.approved_by) < repo.approvals:
        return False, f"Needs {repo.approvals} approval{'s' if repo.approvals != 1 else ''} ({len(m.approved_by)} so far)."
    if repo.require_green:
        st = ci.status_for(repo, head)
        if st in ("pending", "running"):
            return False, "The pipeline is still running."
        if st in ("failed", "canceled"):
            return False, "The pipeline failed."
    if m.comments.filter(resolved=False).exclude(path="").exists():
        return False, "There are open review comments on lines."
    return True, ""


@api("POST")
def peek(request):
    """What a pasted GitHub address holds, before anything is made: its clone address, branches, the default one, and
    a name for the box's copy. Read access is checked with the token when one is given."""
    b = body(request)
    url, asked = G.remote_url(str(b.get("url", ""))[:400])
    h = G.remote_heads(url, str(b.get("secret", "")).strip())
    name = slugify(url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1])[:60] or "project"
    free = name
    for i in range(2, 50):
        if not Repo.objects.filter(name=free).exists() and free != boxconfig.NAME:
            break
        free = f"{name}-{i}"
    return {"url": url, "web": link_web(url), "branch": G.pick_branch(asked, h["heads"], h["head"]),
            "head": h["head"], "branches": sorted(h["heads"]), "empty": not h["heads"], "name": free}


# ------------------------------------------------------------------ repositories
@api("GET", "POST")
def repos(request):
    if request.method == "GET":
        qs = Repo.objects.all() if role_of(request.fuser) in ADMIN else Repo.objects.filter(is_config=False)
        return {"repos": [repo_json(r) for r in qs], "base": request.build_absolute_uri("/git/")}
    b = body(request)
    name = slugify(b.get("name", ""))[:60]
    if not name or Repo.objects.filter(name=name).exists() or name == boxconfig.NAME:
        raise ApiError("Choose a name that is free (letters, digits, dashes).")
    r = Repo(name=name, description=str(b.get("description", ""))[:200], default_branch=G.ref_ok(b.get("default_branch") or "main"))
    G.init(r)
    r.save()
    if b.get("readme", True) and not b.get("import_url"):
        files = {"README.md": f"# {name}\n\n{r.description}\n".encode()}
        if b.get("pipeline"):
            files[ci.FILE] = (b"stages: [test]\n\nhello:\n  stage: test\n  script:\n    - echo \"It works: $CI_COMMIT_SHORT_SHA on $CI_COMMIT_REF_NAME\"\n")
        G.commit_files(r, r.default_branch, files, "First commit", request.fname)
    if b.get("import_url"):
        try:
            import_into(r, b["import_url"], b.get("import_secret", ""), link=bool(b.get("link")),
                        push_auto=bool(b.get("link_push_auto")))
        except G.GitError:                               # nothing came: the name is free again
            G.delete(r)
            r.delete()
            raise
    audit(request, "forge-repo-add", r)
    return {"repo": repo_json(r, True)}


@api("GET", "POST", "DELETE")
def repo(request, r):
    if request.method == "DELETE":
        if role_of(request.fuser) not in ADMIN or r.is_config:
            raise ApiError("Only an administrator can delete a repository (and never the box's configuration).")
        if body(request).get("confirm") != r.name:
            raise ApiError("Type the repository's name to confirm.")
        audit(request, "forge-repo-delete", r)
        from .services import terminal
        terminal.leaving(r)
        G.delete(r)
        r.delete()
        return {"ok": True}
    if request.method == "POST":
        b = body(request)
        for k in ("description", "mirror_url"):
            if k in b:
                setattr(r, k, str(b[k])[:300 if k == "mirror_url" else 200])
        if b.get("mirror_mode") == "link" and r.mirror_url:
            r.mirror_url = G.remote_url(r.mirror_url)[0]       # github.com/owner/project and the like → https://….git
        if "link_push_auto" in b:
            r.link_push_auto = bool(b["link_push_auto"])
        if b.get("on_secret") in ("fix", "ask", "hold", "push") and b["on_secret"] != r.on_secret:
            if b["on_secret"] == "push" and role_of(request.fuser) not in ADMIN:
                raise ApiError("Only an administrator can switch off this protection for good.")
            r.on_secret = b["on_secret"]
            audit(request, "forge-on-secret", r, choice=r.on_secret)
        if b.get("forget_secret"):
            r.mirror_secret_enc, r.link_push_auto = "", False
        for k in ("public", "require_green"):
            if k in b:
                setattr(r, k, bool(b[k]))
        if "approvals" in b:
            r.approvals = max(int(b["approvals"] or 0), 0)
        if "protected" in b:
            r.protected = [str(x).strip()[:100] for x in b["protected"] if str(x).strip()][:20]
        if b.get("mirror_mode") in ("none", "pull", "push", "link"):
            r.mirror_mode = b["mirror_mode"]
        if b.get("mirror_secret"):
            r.mirror_secret_enc = encrypt(b["mirror_secret"])
        if b.get("default_branch") and G.resolve(r, b["default_branch"]):
            r.default_branch = b["default_branch"]
            G.git(r, "symbolic-ref", "HEAD", f"refs/heads/{r.default_branch}")
        r.save()
        G.write_hooks(r)
        if b.get("mirror_secret") and r.mirror_mode == "link" and r.mirror_url and not b.get("action"):
            r.mirror_note = G.may_push(r, r.mirror_url, b["mirror_secret"])[:300]
            r.save(update_fields=["mirror_note"])
        if b.get("action") == "release":
            release(request, r, b)
        elif b.get("action") in ("pull_now", "push_now") or b.get("action") == "mirror_now" and r.mirror_mode == "link":
            from .tasks import link_sync
            if r.mirror_mode != "link" or not r.mirror_url:
                raise ApiError("Link it to a GitHub project first.")
            if b["action"] == "push_now" and not r.mirror_secret_enc:
                raise ApiError("Pushing needs a token with write access: add one first.")
            names = [str(x) for x in b.get("branches") or []][:50] or None
            res = link_sync(r, push=b["action"] == "push_now", branches=names)
            audit(request, "forge-repo-" + ("push" if b["action"] == "push_now" else "pull"), r)
            r.refresh_from_db()
            if res.get("note") and not res["pulled"] and not res["pushed"]:
                raise ApiError(res["note"])
            request.link_result = res
        elif b.get("action") == "mirror_now":
            from apps.devices.models import decrypt
            before = G.refs(r)
            G.mirror(r, r.mirror_url, r.mirror_mode, decrypt(r.mirror_secret_enc))
            r.mirrored, r.mirror_note = timezone.now(), ""
            r.save()
            if r.mirror_mode == "pull":
                ci.after_push(r, before, G.refs(r), "mirror")
    clone = request.build_absolute_uri(f"/git/{r.name}.git")
    fs = ForgeSettings.get()
    clone_ssh = ""
    if fs.ssh_enabled:
        port = fs.ssh_public_port or (sshgit.status().get("ports") or [22])[0]
        clone_ssh = sshgit.ssh_url(r.name, request.get_host().rsplit(":", 1)[0].strip("[]"), fs.ssh_user, port)
    has_key = bool(clone_ssh) and request.fuser.git_keys.exists()
    return {"repo": repo_json(r, True), "branches": G.branches(r), "tags": G.tags(r)[:50],
            "clone": clone, "trust": trust.commands(request.get_host().rsplit(":", 1)[0].strip("[]")) if clone.startswith("https:") else [], "clone_ssh": clone_ssh, "prefer_ssh": has_key,
            "editors": sshgit.open_in(clone_ssh if has_key else clone),
            "tokens": [{"id": t.pk, "name": t.name, "write": t.write, "last_used": t.last_used.isoformat() if t.last_used else None}
                       for t in r.tokens.all()],
            "schedules": [{"id": s.pk, "ref": s.ref, "schedule": s.schedule, "note": s.note,
                           "next": s.next_run.isoformat() if s.next_run else None} for s in r.schedules.all()],
            "environments": environments(r), "link_result": getattr(request, "link_result", None)}


def release(request, r, b):
    """What to do with a push that is held back: fix it, say it is no secret, or push it as it is (this once)."""
    from . import tasks
    from .services import leaks
    how = b.get("how")
    if r.mirror_mode != "link" or not r.mirror_secret_enc:
        raise ApiError("Pushing needs a linked project and a token with write access.")
    if leaks.busy(r):
        raise ApiError("The box is still working on it.")
    if how == "fix":
        leaks.Steps(r, "Fixing what holds back the push")
        tasks.release_held.delay(str(r.pk), request.fname, request.fuser.email)
        audit(request, "forge-held-fix", r)
        return
    if how == "ok":
        fps = [str(x)[:40] for x in b.get("fps") or []][:200]
        r.leaks_ok = list(dict.fromkeys((r.leaks_ok or []) + fps))[-2000:]
        r.save(update_fields=["leaks_ok"])
    elif how != "push":
        raise ApiError("Unknown.")
    res = tasks.link_sync(r, push=True, anyway=how == "push")
    audit(request, f"forge-held-{how}", r, what=[f"{x['path']}:{x['line']}" for rows in (r.held or {}).values() for x in rows][:20])
    request.link_result = res


def environments(r):
    out, seen = [], set()
    for d in r.deployments.all()[:200]:
        if d.environment in seen:
            continue
        seen.add(d.environment)
        hist = [{"sha": x.sha, "ref": x.ref, "at": x.created.isoformat(), "by": x.by, "pipeline": x.pipeline.number if x.pipeline else None}
                for x in r.deployments.filter(environment=d.environment)[:8]]
        out.append({"name": d.environment, "url": d.url, "current": hist[0], "history": hist})
    return out


@api("GET")
def tree(request, r):
    rev, sub = request.GET.get("rev") or r.default_branch, request.GET.get("path", "")
    if not G.resolve(r, rev):
        return {"items": [], "empty": True, "rev": rev}
    items = G.tree(r, rev, sub)
    readme = next((i for i in items if i["name"].lower() in ("readme.md", "readme", "readme.txt")), None)
    out = {"items": items, "rev": rev, "path": sub, "last": (G.log(r, rev, 1, file=sub or None) or [None])[0]}
    if readme:
        out["readme"] = G.blob(r, rev, readme["path"], 60000)[0].decode(errors="replace")
    return out


@api("GET", "POST")
def blob(request, r):
    if request.method == "POST":                                  # edit / create / delete a file from the browser
        b = body(request)
        branch = G.ref_ok(b.get("branch") or r.default_branch)
        if ci.is_protected(r, branch) and not b.get("new_branch"):
            raise ApiError(f"“{branch}” is protected — save to a new branch and open a merge request.")
        target = G.ref_ok(b["new_branch"]) if b.get("new_branch") else branch
        content = None if b.get("delete") else (base64.b64decode(b["content_b64"]) if "content_b64" in b
                                                else str(b.get("content", "")).encode())
        before = G.refs(r)
        sha = G.commit_files(r, target, {b["path"]: content}, str(b.get("message") or f"Update {b['path']}")[:500],
                             request.fname, request.fuser.email, start=branch)
        if not sha:
            raise ApiError("Nothing changed.")
        ci.after_push(r, before, G.refs(r), request.fname)
        return {"sha": sha, "branch": target}
    rev, file = request.GET.get("rev") or r.default_branch, request.GET.get("path", "")
    data, size = G.blob(r, rev, file, None if request.GET.get("raw") else 400000)
    if request.GET.get("raw"):
        resp = HttpResponse(data, content_type="application/octet-stream")
        resp["Content-Disposition"] = f'attachment; filename="{file.rsplit("/", 1)[-1]}"'
        return resp
    binary = b"\0" in data[:8000]
    return {"path": file, "size": size, "binary": binary, "cut": size > len(data),
            "text": "" if binary else data.decode(errors="replace"), "history": G.log(r, rev, 8, file=file)}


@api("GET")
def commits(request, r):
    rev = request.GET.get("rev") or r.default_branch
    cs = G.log(r, rev, 40, int(request.GET.get("skip") or 0), request.GET.get("path") or None)
    st = {p.sha: p.status for p in Pipeline.objects.filter(repo=r, sha__in=[c["sha"] for c in cs])}
    for c in cs:
        c["pipeline"] = st.get(c["sha"])
    return {"commits": cs}


@api("GET")
def commit(request, r, sha):
    return {"commit": G.show(r, sha), "pipeline": ci.status_for(r, G.resolve(r, sha) or "")}


@api("GET")
def compare(request, r):
    a, b = request.GET.get("from"), request.GET.get("to")
    return {"diff": G.diff(r, a, b, three_dot=request.GET.get("dots") == "3"), "commits": G.log(r, None, 100, rng=f"{G.rev_ok(a)}..{G.rev_ok(b)}")}


@api("POST")
def branch(request, r):
    b = body(request)
    before = G.refs(r)
    if b.get("action") == "delete":
        if b["name"] == r.default_branch or ci.is_protected(r, b["name"]):
            raise ApiError("That branch is protected.")
        G.delete_branch(r, b["name"])
    elif b.get("action") == "tag":
        G.tag(r, b["name"], b.get("from") or r.default_branch, str(b.get("message", ""))[:300], request.fname)
    else:
        G.create_branch(r, b["name"], b.get("from") or r.default_branch)
    ci.after_push(r, before, G.refs(r), request.fname)
    return {"branches": G.branches(r), "tags": G.tags(r)[:50]}


# ------------------------------------------------------------------ merge requests
def open_mr(r, source, target, title, description, author):
    src, dst = G.ref_ok(source), G.ref_ok(target or r.default_branch)
    if src == dst or not G.resolve(r, src) or not G.resolve(r, dst):
        raise ApiError("Choose two different branches that exist.")
    if r.mrs.filter(source=src, target=dst, status="open").exists():
        raise ApiError("There is an open merge request for these branches already.")
    if G.ahead_behind(r, src, dst)[0] == 0:
        raise ApiError("That branch has nothing new.")
    from django.db import transaction
    with transaction.atomic():
        rr = Repo.objects.select_for_update().get(pk=r.pk)
        number, rr.next_mr = rr.next_mr, rr.next_mr + 1
        rr.save(update_fields=["next_mr"])
    m = MergeRequest.objects.create(repo=r, number=number, title=str(title or src)[:200], source=src, target=dst,
                                    description=str(description)[:10000], author=author)
    return m


@api("GET", "POST")
def mrs(request, r):
    if request.method == "GET":
        qs = r.mrs.all()
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return {"mrs": [mr_json(m) for m in qs[:100]]}
    b = body(request)
    m = open_mr(r, b["source"], b.get("target"), b.get("title"), b.get("description", ""), request.fname)
    return {"mr": mr_json(m, r, True)}


@api("GET", "POST")
def mr(request, r, number):
    m = MergeRequest.objects.get(repo=r, number=number)
    if request.method == "POST":
        b = body(request)
        act = b.get("action")
        if act == "comment":
            if not str(b.get("body", "")).strip():
                raise ApiError("Write something.")
            Comment.objects.create(mr=m, author=request.fname, body=str(b["body"])[:10000], path=str(b.get("path", ""))[:300],
                                   line=b.get("line"))
        elif act == "resolve":
            Comment.objects.filter(mr=m, pk=b.get("comment")).update(resolved=bool(b.get("resolved", True)))
        elif act == "approve":
            if m.author == request.fname:
                raise ApiError("Someone else must approve your merge request.")
            if request.fname not in m.approved_by:
                m.approved_by = m.approved_by + [request.fname]
                m.save()
        elif act == "close" and m.status == "open":
            m.status, m.closed = "closed", timezone.now()
            m.save()
        elif act == "reopen" and m.status == "closed" and G.resolve(r, m.source):
            m.status, m.closed = "open", None
            m.save()
        elif act == "merge" and m.status == "open":
            ok, why = can_merge(r, m)
            if not ok:
                raise ApiError(why)
            before = G.refs(r)
            sha, conflicts = G.merge(r, m.source, m.target, f"Merge “{m.title}” (!{m.number})\n\n{m.source} → {m.target}",
                                     request.fname, request.fuser.email, squash=bool(b.get("squash")))
            if conflicts:
                raise ApiError("These files conflict — merge the target branch into yours, fix them, push: " + ", ".join(conflicts[:8]))
            m.status, m.merged_sha, m.merged_by, m.closed = "merged", sha, request.fname, timezone.now()
            m.save()
            if b.get("delete_branch") and m.source != r.default_branch and not ci.is_protected(r, m.source):
                G.delete_branch(r, m.source)
            ci.after_push(r, before, G.refs(r), request.fname)
            audit(request, "forge-merge", r, mr=m.number)
    return {"mr": mr_json(m, r, True)}


# ------------------------------------------------------------------ pipelines
@api("GET", "POST")
def pipelines(request):
    if request.method == "POST":
        b = body(request)
        r = Repo.objects.get(name=b["repo"])
        ref = b.get("ref") or r.default_branch
        p = ci.create(r, ref, trigger="manual", author=request.fname,
                      variables={str(k): str(v) for k, v in (b.get("variables") or {}).items()},
                      is_tag=ref in G.refs(r)["tags"])
        if p is None:
            raise ApiError(f"That commit has no {ci.FILE} (or none of its steps is for this branch).")
        return {"pipeline": pipe_json(p, True)}
    qs = Pipeline.objects.select_related("repo")
    if role_of(request.fuser) not in ADMIN:
        qs = qs.filter(repo__is_config=False)
    if request.GET.get("repo"):
        qs = qs.filter(repo__name=request.GET["repo"])
    return {"pipelines": [pipe_json(p) for p in qs[:60]], "runner": ForgeSettings.get().runner_enabled}


@api("GET", "POST")
def pipeline(request, pk):
    p = Pipeline.objects.select_related("repo").get(pk=pk)
    if request.method == "POST":
        b = body(request)
        if b.get("action") == "cancel" and p.status in ("pending", "running"):
            cache.set(f"forge:cancel:{p.pk}", 1, 3600)
            if p.status == "pending":
                p.status, p.finished = "canceled", timezone.now()
                p.save()
        elif b.get("action") == "retry":
            np = ci.create(p.repo, p.ref, p.sha, "retry", request.fname, p.variables, is_tag=p.ref in G.refs(p.repo)["tags"])
            return {"pipeline": pipe_json(np, True)}
        elif b.get("action") == "play":
            j = p.jobs.get(pk=b["job"])
            if j.spec.get("environment") and ci.is_protected(p.repo, p.ref) and role_of(request.fuser) not in ADMIN + ("dev",):
                raise ApiError("You may not deploy.")
            from .tasks import play_job
            PJob.objects.filter(pk=j.pk).update(status="pending")
            play_job.delay(j.pk)
            audit(request, "forge-play", p.repo, job=j.name)
    return {"pipeline": pipe_json(Pipeline.objects.select_related("repo").get(pk=pk), True)}


@api("GET")
def job_log(request, pk):
    j = PJob.objects.select_related("pipeline", "pipeline__repo").get(pk=pk)
    text, off = ci.read_log(j, int(request.GET.get("offset") or 0))
    return {"text": text, "offset": off, "status": j.status, "note": j.note}


@api("POST")
def rollback(request, r):
    """Deploy again the commit an environment ran before: a new pipeline for that commit."""
    b = body(request)
    d = Deployment.objects.filter(repo=r, environment=b["environment"], sha=b["sha"]).first()
    if not d:
        raise ApiError("That commit was never deployed there.")
    p = ci.create(r, d.ref, d.sha, "rollback", request.fname, {"CI_ROLLBACK": "1"})
    if p is None:
        raise ApiError("That commit has no pipeline file.")
    audit(request, "forge-rollback", r, env=d.environment, sha=d.sha)
    return {"pipeline": pipe_json(p, True)}


# ------------------------------------------------------------------ secrets, tokens, schedules, settings
@api("GET", "POST", admin=True)
def secrets(request):
    if request.method == "POST":
        b = body(request)
        if b.get("delete"):
            Secret.objects.filter(pk=b["delete"]).delete()
        else:
            if not ci.NAME.match(b.get("name", "")):
                raise ApiError("A secret's name is like DEPLOY_KEY: letters, digits, underscores.")
            r = Repo.objects.filter(name=b.get("repo") or "").first()
            Secret.objects.update_or_create(repo=r, name=b["name"], defaults={"value_enc": encrypt(str(b.get("value", ""))),
                                                                              "protected_only": bool(b.get("protected_only"))})
    s = ForgeSettings.get()
    return {"secrets": [{"id": x.pk, "name": x.name, "repo": x.repo.name if x.repo_id else "", "protected_only": x.protected_only}
                        for x in Secret.objects.select_related("repo")],
            "settings": {k: getattr(s, k) for k in ("runner_enabled", "job_timeout", "memory_mb", "cpu_percent",
                                                    "allow_network", "config_history", "keep_pipelines")},
            "repos": list(Repo.objects.values_list("name", flat=True))}


@api("POST", admin=True)
def settings_view(request):
    s, b = ForgeSettings.get(), body(request)
    for k in ("runner_enabled", "allow_network", "config_history"):
        if k in b:
            setattr(s, k, bool(b[k]))
    for k in ("job_timeout", "memory_mb", "cpu_percent", "keep_pipelines"):
        if str(b.get(k, "")).strip() != "":
            setattr(s, k, max(int(b[k]), 1))
    s.save()
    return {"ok": True}


@api("POST")
def token(request, r):
    b = body(request)
    if b.get("delete"):
        r.tokens.filter(pk=b["delete"]).delete()
        return {"ok": True}
    tok, h = AccessToken.make()
    AccessToken.objects.create(repo=r, name=str(b.get("name") or "token")[:60], token_hash=h, write=bool(b.get("write")))
    return {"token": tok}


@api("POST")
def schedule(request, r):
    from apps.vault.services.jobs import next_run
    b = body(request)
    if b.get("delete"):
        r.schedules.filter(pk=b["delete"]).delete()
        return {"ok": True}
    s = b.get("schedule") or {"every": "daily", "at": "02:00"}
    Schedule.objects.create(repo=r, ref=G.ref_ok(b.get("ref") or r.default_branch), schedule=s, next_run=next_run(s),
                            note=str(b.get("note", ""))[:100])
    return {"ok": True}


# ------------------------------------------------------------------ the box's configuration
@api("GET", "POST", admin=True)
def config(request):
    r = boxconfig.repo()
    if request.method == "POST":
        b = body(request)
        if b.get("action") == "snapshot":
            sha = boxconfig.snapshot(str(b.get("message") or "Snapshot by hand")[:150], request.fname)
            return {"sha": sha, "note": "" if sha else "Nothing changed since the last commit."}
        if b.get("action") == "restore":
            if b.get("confirm") != "ROLLBACK":
                raise ApiError("Type ROLLBACK to confirm.")
            n = boxconfig.restore(b["sha"], request.fname)
            audit(request, "forge-config-restore", r, sha=b["sha"])
            return {"rows": n, "note": "The settings are back. Review them, then press Apply."}
    cs = G.log(r, r.default_branch, 80) if G.resolve(r, r.default_branch) else []
    return {"commits": cs, "repo": r.name, "enabled": ForgeSettings.get().config_history}


urlpatterns = [
    path("repos/", repos), path("peek/", peek), re_path(rf"^repos/{R}/$", repo), re_path(rf"^repos/{R}/tree/$", tree),
    re_path(rf"^repos/{R}/blob/$", blob), re_path(rf"^repos/{R}/commits/$", commits),
    re_path(rf"^repos/{R}/commits/(?P<sha>[0-9a-f]{{7,40}})/$", commit), re_path(rf"^repos/{R}/compare/$", compare),
    re_path(rf"^repos/{R}/branch/$", branch), re_path(rf"^repos/{R}/mrs/$", mrs),
    re_path(rf"^repos/{R}/mrs/(?P<number>\d+)/$", mr), re_path(rf"^repos/{R}/rollback/$", rollback),
    re_path(rf"^repos/{R}/token/$", token), re_path(rf"^repos/{R}/schedule/$", schedule),
    path("pipelines/", pipelines), path("pipelines/<str:pk>/", pipeline), path("jobs/<str:pk>/log/", job_log),
    path("secrets/", secrets), path("settings/", settings_view), path("config/", config),
]
