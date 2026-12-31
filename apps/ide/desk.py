"""EasyCode as a program (desktop/ehs-code): the list of projects, the editor's own scripts for the time without the box, and the
files of a desk in one go, so that a folder on the computer can stay the same as the desk. What a file is, who may change it, and
every earlier version of it stay the business of files.py."""
import base64
import json
import os

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from apps.core.models import ApplianceSettings, role_of
from apps.forge.models import Repo
from apps.forge.services import git as G

from . import files as F
from . import gitty, smart
from .models import Desk

MOST = 5_000_000                                                # a larger file stays in the box
KEPT = ("ide", "vault", "buddy", "vendor/bootstrap", "vendor/bootstrap-icons", "vendor/xterm", "vendor/monaco")


def _need(request):
    from .views import _need as need
    need(request)


@require_GET
def data(request):
    """What the first page of the program shows."""
    _need(request)
    from . import mind
    desks = {d.ws.repo_id: d for d in Desk.objects.filter(ws__user=request.user).select_related("ws")}
    rows = []
    for r in Repo.objects.filter(is_config=False):
        d = desks.get(r.pk)
        rows.append({"name": r.name, "about": r.description, "opened": d.seen.isoformat() if d else "", "changed": r.updated.isoformat(), "branch": (d.branch if d else "") or r.default_branch, "box": bool(d and not d.light)})
    rows.sort(key=lambda x: (x["opened"] or "", x["changed"]), reverse=True)
    _c, where, why = mind.engine()
    s = ApplianceSettings.get()
    return JsonResponse({"me": {"user": request.user.get_username(), "name": request.user.get_full_name() or request.user.get_username(), "boss": role_of(request.user) in ("admin", "superadmin")},
                         "box": s.business_name or s.hostname or "", "projects": rows, "ai": {"where": where, "why": why}})


@require_POST
def new(request):
    """A project from the program: a name, and what it should become."""
    _need(request)
    from . import build as B
    from .views import Bad, _create
    wish = request.POST.get("wish", "").strip()
    try:
        repo = _create(request, request.POST.get("name", ""), wish)
        d = F.desk(repo, request.user)
        d.light, d.ui = True, {**d.ui, "mode": "vibe" if wish else "code"}
        d.save()
        note = ""
        if wish:
            try:
                B.start(d, wish)
            except F.FileError as e:
                note = f"The project is there, but Easy could not start: {e}"
        return JsonResponse({"name": repo.name, "note": note})
    except (Bad, G.GitError) as e:
        return JsonResponse({"error": str(e)}, status=400)


@require_GET
def kit(request):
    _need(request)
    from apps.core.desktop import kept
    return JsonResponse({"static": kept("ide", KEPT), "names": smart.NAMES, "same": smart.SAME, "skip": sorted(F.SKIP)})


# ------------------------------------------------------------------ the files of a desk in one go
def _shas(d, now):
    """{path: [sha1, size]}; what did not change since the last time is not read again."""
    keep = F.home(d) / "shas.json"
    try:
        old = json.loads(keep.read_text())
    except (OSError, ValueError):
        old = {}
    out, new, big = {}, {}, []
    for p, (at, size) in now.items():
        if size > MOST:
            big.append(p)
            continue
        was = old.get(p)
        if was and was[0] == at and was[1] == size:
            h = was[2]
        else:
            try:
                h = F.sha(F.local(d, p).read_bytes())
            except (OSError, F.FileError):                      # a link, or too large for the copy of a container's files
                big.append(p)
                continue
        new[p], out[p] = [at, size, h], [h, size]
    if new != old:
        tmp = F.home(d) / ".shas.new"
        tmp.write_text(json.dumps(new))
        os.replace(tmp, keep)
    return out, big


def g_have(request, d, b):
    """All files with their marks, and where Git stands: the texts as they were committed, for the files changed since."""
    r = F.sync(d)
    with F.alone(d):
        files, big = _shas(d, r["files"])
    out = {"files": files, "large": big[:500], "full": bool(r.get("full")), "light": d.light, "main": d.ws.repo.default_branch}
    try:
        st = gitty.status(d)
    except F.FileError as e:
        return {**out, "git": None, "why": str(e)[:200]}
    texts, total = {}, 0
    for f in st["files"]:
        if f["s"] in ("M", "D") and total < 2_000_000 and len(texts) < 200:
            texts[f["path"]] = gitty.original(d, f["path"])
            total += len(texts[f["path"]])
    return {**out, "git": st, "texts": texts, "log": gitty.history(d, 30)}


def p_bring(request, d, b):
    """Files, as many as fit into one answer."""
    out, total, left = {}, 0, []
    for p in b["paths"][:2000]:
        try:
            f = F.local(d, p)
            n = f.stat().st_size
            if total and total + n > 6_000_000:
                left.append(p)
                continue
            out[p] = base64.b64encode(f.read_bytes()).decode()
            total += n
        except (OSError, F.FileError):
            out[p] = None
    return {"files": out, "left": left}


def p_put(request, d, b):
    """Files from the computer. Each says on what it stands: a file that is another one by now is left alone, and told."""
    done, other, bad = {}, {}, {}
    for f in b.get("files", [])[:2000]:
        p = str(f["path"])
        try:
            done[p] = F.write(d, p, base64.b64decode(f["data"]), base=str(f["base"]))
        except F.Changed as e:
            other[p] = e.sha
        except F.FileError as e:
            bad[p] = str(e)[:300]
        except OSError:
            bad[p] = "A folder and a file have the same name."
    for f in b.get("gone", [])[:2000]:
        p = str(f["path"])
        try:
            x = F.local(d, p)
            now = F.sha(x.read_bytes()) if x.is_file() else ""
            if now and now != f["base"]:
                other[p] = now
                continue
            if now:
                F.remove(d, p)
            done[p] = ""
        except (F.FileError, OSError) as e:
            bad[p] = str(e)[:300]
    return {"done": done, "other": other, "bad": bad}

