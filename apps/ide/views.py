"""/ide/ — EasyCode: the start page, the editor of a project, and its small API. For administrators and developers; each
person works on their own copy of the project."""
import json
import mimetypes
import re
from html import escape

from django.conf import settings as conf
from django.contrib import messages
from django.core import signing
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import path, re_path
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.core.models import audit, role_of
from apps.core.templatetags.ehs import asset
from apps.forge.githttp import WRITE_ROLES
from apps.forge.models import Repo
from apps.forge.services import git as G
from apps.forge.services import projscan, terminal, trust

from . import build as B
from . import files as F
from . import craft, desk, flow, gitty, live, mind, smart
from .models import ENGINES, Desk, IdeSettings, Skill, Snap, Stream, Turn

ADMIN = ("superadmin", "admin")
IDEAS = [("bi-shop", "A page for my shop", "A one-page website for a small shop: opening hours, products with prices, a map placeholder and a WhatsApp button."),
         ("bi-list-check", "A to-do list", "A to-do list that remembers its tasks in the browser, with a filter for open and done ones and a little celebration when all is done."),
         ("bi-controller", "A small game", "A snake game in one page, playable with the keyboard and by touch, with a high score."),
         ("bi-calculator", "A loan calculator", "A loan calculator: amount, interest and months, with the monthly payment and a table of all payments."),
         ("bi-people", "A guest list", "A guest list for an event: add names, mark who has arrived, count them, and export as CSV."),
         ("bi-graph-up", "A money dashboard", "A dashboard where I type my income and spending and see charts by month and by kind.")]


class Bad(Exception):
    pass


def _who(request):
    return request.user.get_full_name() or request.user.get_username()


def _need(request):
    if role_of(request.user) not in WRITE_ROLES:
        raise Http404()


def _desk(request, name):
    _need(request)
    return F.desk(get_object_or_404(Repo, name=name, is_config=False), request.user)


# ------------------------------------------------------------------ the start page
def home(request):
    _need(request)
    boss = role_of(request.user) in ADMIN
    st = IdeSettings.get()
    if request.method == "POST":
        if request.POST.get("a") == "settings":
            if not boss:
                return HttpResponseForbidden("Only an administrator can change this.")
            kinds = [k for k, _ in ENGINES]
            for f in ("engine", "typing"):
                if request.POST.get(f) in kinds:
                    setattr(st, f, request.POST[f])
            st.model, st.typing_model = (request.POST.get(f, "").strip()[:100] for f in ("model", "typing_model"))
            st.steps = max(5, min(int(request.POST.get("steps") or 30) if (request.POST.get("steps") or "30").isdigit() else 30, 100))
            st.save()
            audit(request, "ide.settings", st, engine=st.engine, typing=st.typing)
            messages.success(request, "Saved.")
            return redirect("/ide/")
        try:
            repo = _create(request, request.POST.get("name", ""), request.POST.get("wish", ""))
        except (Bad, G.GitError) as e:
            messages.error(request, str(e))
            return redirect("/ide/")
        wish = request.POST.get("wish", "").strip()
        if wish:
            d = F.desk(repo, request.user)
            if not d.ui.get("container"):                       # a page needs no container: it starts at once
                d.light = True
            d.ui = {**d.ui, "mode": "vibe"}
            d.save()
            try:
                B.start(d, wish)
            except F.FileError as e:
                messages.warning(request, f"The project is there, but Easy could not start: {e}")
        return redirect(f"/ide/{repo.name}/")
    desks = {d.ws.repo_id: d for d in Desk.objects.filter(ws__user=request.user).select_related("ws")}
    rows = [{"r": r, "d": desks.get(r.pk)} for r in Repo.objects.filter(is_config=False)]
    rows.sort(key=lambda x: (x["d"].seen if x["d"] else x["r"].updated).timestamp(), reverse=True)
    rows.sort(key=lambda x: x["d"] is None)
    _c, where, why = mind.engine()
    _c, t_where, t_why = mind.engine("typing")
    return render(request, "ide/home.html", {"title": "EasyCode", "rows": rows, "ideas": IDEAS, "where": where, "why": why, "t_where": t_where, "t_why": t_why, "boss": boss, "st": st, "engines": ENGINES,
                                             "docker": terminal.ready() == ""})


def _create(request, name, wish):
    r = create(name, wish, _who(request), request.user.email)
    audit(request, "forge-create", r, by="EasyCode")
    return r


def create(name, wish, who, email=""):
    """A new project with a first page about itself."""
    name = slugify(name)[:60]
    if not name and wish:
        words = [w for w in slugify(wish).split("-") if w not in ("a", "an", "the", "for", "my", "that", "with", "and", "of", "to", "in", "one", "page", "make", "build", "me", "please", "i", "want")]
        base = "-".join(words[:3])[:40] or "project"
        name, n = base, 2
        while Repo.objects.filter(name=name).exists():
            name, n = f"{base}-{n}", n + 1
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,59}", name or ""):
        raise Bad("Give the project a name.")
    if Repo.objects.filter(name=name).exists():
        raise Bad("There is a project with this name.")
    r = Repo(name=name, description=wish.strip().split("\n")[0][:200], default_branch="main")
    G.init(r)
    r.save()
    G.commit_files(r, "main", {"README.md": f"# {name}\n\n{r.description}\n".encode()}, "First commit", who, email)
    return r


# ------------------------------------------------------------------ the editor
def _scan(d):
    try:
        s = projscan.scan(d.ws.repo, d.branch or None)
    except (G.GitError, F.FileError):
        s = {"tool": "", "groups": [], "scripts": [], "wants": []}
    return s


def _ai(d=None):
    _c, where, why = mind.engine()
    cfg, tw, twhy = mind.engine("typing")
    crew = [_c] + (_c.get("relay") or []) if _c and _c.get("id") else []
    return {"crew": sorted(({"id": c["id"], "name": c["name"]} for c in crew), key=lambda c: c["name"]), "where": where, "why": why, "model": (_c or {}).get("name") or (_c or {}).get("model", ""), "typing": tw, "typing_why": twhy}


def page(request, name):
    d = _desk(request, name)
    if not d.light and not d.ui.get("met") and terminal.ready():
        d.light = True                                          # no Docker here: the files are on the box
    d.ui = {**d.ui, "met": True}
    d.save()
    ws, scan, boxed = d.ws, _scan(d), not d.light
    return render(request, "ide/ide.html", {"repo": d.ws.repo, "boot": {
        "name": d.ws.repo.name, "outside": getattr(request, "outside", False), "app": "EHS-Code/" in request.META.get("HTTP_USER_AGENT", ""), "light": d.light, "docker": terminal.ready(), "ui": d.ui, "free": d.free, "ai": _ai(), "me": request.user.get_username(),
        "live": _live(request, d), "stream": flow.show(d), "skills": craft.proposals(d.ws.repo).count(), "boss": role_of(request.user) in ADMIN, "scan": scan, "tool": scan["tool"] or ws.tool or "linux", "tools": terminal.tools() if boxed and not terminal.ready() else [],
        "tabs": terminal.tabs(ws, request.user) if boxed else [], "host": trust.here(request)[0], "vs": static("vendor/monaco/vs"),
        "site": f"/ide/site/{_site_key(d, request)}/" if d.light else "", "branch": d.branch or d.ws.repo.default_branch, "main": d.ws.repo.default_branch}})


def _live(request, d):
    """What the page beside the code can show at once: the project as it is deployed."""
    try:
        return live.rows(request.user, d.ws.repo)
    except Exception:  # noqa: BLE001 — the editor opens without it
        return {"apps": [], "others": []}


def _site_key(d, request=None):
    """From outside it also names the door key it was made with: the page has no cookies, and the door lets it in by this."""
    out = getattr(request, "outside_key", "")
    return signing.dumps([str(d.pk), str(out)] if out else str(d.pk), salt="ide.site").replace(":", "~")


def _body(request):
    try:
        b = json.loads(request.body or b"{}")
        return b if isinstance(b, dict) else {}
    except ValueError:
        return {}


def _tree(d):
    r = F.sync(d)
    files = {p: v[1] for p, v in r["files"].items()}
    return {"files": files, "dirs": r["dirs"], "full": bool(r.get("full")), "at": {p: v[0] for p, v in r["files"].items()} if len(files) <= 6000 else {}}


def _turn(t, short=False):
    return {"id": str(t.pk), "mode": t.mode, "prompt": t.prompt, "status": t.status if t.status != "run" or B.alive(t) else "failed", "steps": t.steps, "todo": t.todo if t.status == "wait" else [],
            "error": t.error or ("It was interrupted. Press Go on." if t.status == "run" and not B.alive(t) else ""), "tokens": t.tokens, "undone": t.undone, "at": t.created.isoformat(),
            "by": t.context.get("by", {}), "files": sorted(set(t.snaps.values_list("path", flat=True))) if not short else [], "spot": bool(t.context.get("spot"))}


def _strs(x, n=2000):
    return [str(p) for p in x][:n] if isinstance(x, list) else []


def act(request, name, op):
    d = _desk(request, name)
    b = _body(request) if request.method == "POST" else request.GET.dict()
    fn = POST.get(op) if request.method == "POST" else GET.get(op)
    if fn is None:
        raise Http404()
    try:
        if d.light and not F.root(d).is_dir():
            F.sync(d)                                           # the first visit
        return JsonResponse(fn(request, d, b))
    except F.Changed as e:
        return JsonResponse({"error": str(e), "changed": True, "text": e.text, "sha": e.sha}, status=409)
    except (F.FileError, G.GitError, terminal.TerminalError, Bad) as e:
        return JsonResponse({"error": str(e)[:700]}, status=400)
    except (KeyError, ValueError, TypeError) as e:
        if conf.DEBUG:
            raise
        return JsonResponse({"error": f"The box did not understand this ({type(e).__name__})."}, status=400)


# -- reading
def g_tree(request, d, b):
    return _tree(d)


def g_file(request, d, b):
    r = F.read(d, b.get("path", ""))
    if r["kind"] == "image":
        import base64
        ext = b["path"].rsplit(".", 1)[-1].lower()
        r["url"] = f"data:{F.IMAGES[ext]};base64," + base64.b64encode(F.local(d, b["path"]).read_bytes()).decode()
    return r


def g_texts(request, d, b):
    """JavaScript and TypeScript of the project, so the editor knows what is where."""
    out, total = {}, 0
    for p, v in (F._index(d) or F._walk(d)["files"]).items():
        if re.search(r"\.([mc]?[jt]sx?)$|(^|/)(ts|js)config\.json$", p) and v[1] < 120_000 and not re.search(r"\.min\.js$|(^|/)(vendor|dist|build)/", p):
            total += v[1]
            if total > 2_500_000 or len(out) >= 300:
                break
            out[p] = smart._text(d, p)
    return {"files": out}


def g_git(request, d, b):
    return gitty.status(d)


def g_original(request, d, b):
    return {"text": gitty.original(d, b["path"])}


def g_branches(request, d, b):
    return {"branches": gitty.branches(d), "main": d.ws.repo.default_branch}


def g_log(request, d, b):
    return {"commits": gitty.history(d)}


def g_versions(request, d, b):
    """The time machine of one file, or of the whole project."""
    qs = d.snaps.select_related("turn")
    qs = qs.filter(path=F.clean(b["path"])) if b.get("path") else qs.exclude(by="before")
    return {"rows": [{"id": s.pk, "path": s.path, "sha": s.sha, "size": s.size, "by": s.by, "at": s.created.isoformat(), "what": s.turn.prompt[:120] if s.turn else ""} for s in qs[:300]]}


def g_version(request, d, b):
    s = get_object_or_404(Snap, desk=d, pk=int(b["id"]))
    x = F.version(d, s.sha)
    return {"text": x.decode(errors="replace") if x is not None and b"\0" not in x[:8000] else "", "gone": s.sha == "", "path": s.path}


def g_symbols(request, d, b):
    return {"rows": smart.symbols(d, b.get("q", ""))}


def g_turns(request, d, b):
    return {"turns": [_turn(t, True) for t in d.turns.all()[:20]][::-1]}


def g_turn(request, d, b):
    from django.core.cache import cache
    t = get_object_or_404(Turn, desk=d, pk=b["id"])
    x = cache.get(B._live(t)) or {}
    return {**_turn(t), "live": B.live(t) if t.status == "run" else [], "running": x.get("run", ""), "look": x.get("look", ""), "voices": x.get("voices", []) if t.status == "run" else []}


def g_job(request, d, b):
    j = mind.read(request.user, b.get("id"))
    if j is None:
        raise Bad("This took too long. Try again.")
    return {"state": j["state"], "text": j["text"]}


def g_diff(request, d, b):
    """What a turn did to a file: before and after."""
    t = get_object_or_404(Turn, desk=d, pk=b["turn"])
    p = F.clean(b["path"])
    mine = list(t.snaps.filter(path=p).order_by("id"))
    if not mine:
        raise Bad("Nothing to show.")
    was = Snap.objects.filter(desk=d, path=p, id__lt=mine[0].id).order_by("-id").first()
    show = lambda h: (F.version(d, h) or b"").decode(errors="replace")  # noqa: E731
    return {"before": show(was.sha) if was else "", "after": show(mine[-1].sha)}


def g_scan(request, d, b):
    return {"scan": _scan(d)}


def g_live(request, d, b):
    return live.rows(request.user, d.ws.repo)


def g_tick(request, d, b):
    return live.tick(d.ws.repo)


def g_flow(request, d, b):
    """The live stream and the news about skills, asked every second or so while something moves."""
    from django.core.cache import cache
    s = Stream.objects.filter(desk=d).first()
    if s is not None and s.on:
        flow.nudge(s)
        s.refresh_from_db()
    r = {"stream": flow.show(d, s), "skills": craft.proposals(d.ws.repo).count(), "learning": cache.get(craft._busy(d)) == "run"}
    if b.get("all"):
        r["apps"] = flow.apps(d, d.branch or d.ws.repo.default_branch if d.light else str(b.get("branch") or ""))
        r["tests"] = [i["line"] for g in _scan(d)["groups"] for i in g["items"] if re.search(r"test|check|lint", i["label"], re.I)][:6] if not d.light else []
    return r


def g_skills(request, d, b):
    from django.core.cache import cache
    note = cache.get(craft._busy(d)) or ""
    rows = Skill.objects.filter(repo=d.ws.repo).select_related("betters")
    return {"rows": [craft.show(k) for k in rows], "learn": d.learn, "learning": note == "run", "note": "" if note == "run" else note}


# -- writing
def p_flow(request, d, b):
    """The live stream: on, off, how, now, all the same, and back."""
    s, do = flow.of(d), b["do"]
    if do == "on":
        st = gitty.status(d)
        if st["protected"]:
            raise Bad(f"“{st['branch']}” is protected. Make a branch first: then the stream goes there.")
        s.on, s.state, s.why, s.kind, s.marks = True, "idle", "", "", []
        s.save()
        flow.touch(d)                                           # what is there already goes first
        audit(request, "ide-stream", d.ws.repo, on=True, branch=st["branch"])
    elif do == "off":
        Stream.objects.filter(pk=s.pk).update(on=False, due=None, state="idle", why="", kind="", marks=[])
        audit(request, "ide-stream", d.ws.repo, on=False)
    elif do == "set":
        if "wait" in b:
            s.wait = max(3, min(int(b["wait"]), 600))
        if "words" in b:
            s.words = bool(b["words"])
        if "gate" in b:
            s.gate = re.sub(r"\s+", " ", str(b["gate"])).strip()[:300]
        s.save(update_fields=["wait", "words", "gate", "updated"])
    elif do in ("now", "force"):
        if do == "force" and s.kind not in ("broken", "test", "many"):
            raise Bad("That cannot be sent.")                   # a password never goes this way
        Stream.objects.filter(pk=s.pk).update(due=timezone.now(), force=do == "force", state="wait")
        s.refresh_from_db()
        if conf.CELERY_TASK_ALWAYS_EAGER or not s.on:
            flow.go(s, now=True)
        else:
            from django.core.cache import cache
            cache.delete(flow._asked(s.pk))
            flow.call(s.pk, 0)
    elif do == "back":
        flow.back(d, s, _who(request), request.user.email)
        audit(request, "ide-stream-back", d.ws.repo)
    else:
        raise Bad("Unknown.")
    return {"stream": flow.show(d)}


def p_skill(request, d, b):
    """Skills of the project: yes, no, other words, one of your own."""
    do = str(b["do"])
    if do == "learn":
        craft.ask(d)
        return {"ok": True}
    if do == "auto":
        d.learn = bool(b["on"])
        d.save(update_fields=["learn", "updated"])
        return {"ok": True}
    if do == "make":
        k = craft.words(Skill(repo=d.ws.repo, source="you", status="on", by=_who(request)), str(b["title"]), str(b["when"]), str(b["text"]))
        return {"skill": craft.show(k)}
    k = get_object_or_404(Skill, repo=d.ws.repo, pk=b["id"])
    if do == "words":
        return {"skill": craft.show(craft.words(k, str(b["title"]), str(b["when"]), str(b["text"])))}
    if do == "file":
        p, text = craft.as_file(k)
        F.write(d, p, text)
        return {"path": p}
    if do == "box":
        if role_of(request.user) not in ADMIN:
            raise Bad("An administrator teaches the box's assistant.")
        from apps.ai.models import AiSkill
        slug = slugify(f"{d.ws.repo.name}-{k.slug}")[:40].strip("-")
        AiSkill.objects.update_or_create(slug=slug, defaults={"title": f"{d.ws.repo.name}: {k.title}"[:80], "when": f"In the project {d.ws.repo.name}: {k.when}"[:240], "instructions": f"This is about the project {d.ws.repo.name}.\n\n{k.text}",
                                                              "tools": ["project_list", "project_files", "project_read_file", "project_search_code"], "enabled": True, "created_by": request.user.get_username()})
        audit(request, "ai_skill", d.ws.repo, name=slug)
        return {"slug": slug}
    k2 = craft.decide(k, do, _who(request))
    audit(request, "ide-skill", d.ws.repo, skill=k.slug, do=do)
    return {"skill": craft.show(k2) if k2 else None}


def p_live(request, d, b):
    r = live.act(request.user, d.ws.repo, str(b["do"]), str(b["app"])[:40])
    if b["do"] == "deploy":
        audit(request, "ide-deploy", d.ws.repo, app=str(b["app"])[:40])
    elif b["do"] == "share":
        audit(request, "ide-app-public", d.ws.repo, app=str(b["app"])[:40], hours=24)
    return r


def p_save(request, d, b):
    return {"sha": F.write(d, b["path"], str(b["text"]), base=b.get("base"))}


def p_new(request, d, b):
    p = F.clean(b["path"])
    if b.get("dir"):
        F.folder(d, p)
        return {"ok": True}
    if F.local(d, p).exists():
        raise Bad(f"{p} exists already.")
    return {"sha": F.write(d, p, str(b.get("text", "")), base="")}


def p_upload(request, d, b):
    import base64
    p = F.clean(b["path"])
    data = base64.b64decode(b["data"])
    if len(data) > 5_000_000:
        raise Bad("Files up to 5 MB can be dropped here.")
    F.write(d, p, data)
    return {"ok": True}


def p_move(request, d, b):
    F.move(d, b["from"], b["to"])
    return {"ok": True}


def p_delete(request, d, b):
    F.remove(d, b["path"])
    return {"ok": True}


def p_check(request, d, b):
    return {"marks": smart.check(d, F.clean(b["path"]), str(b["text"]))}


def p_python(request, d, b):
    return smart.python(d, b["op"], F.clean(b["path"]), str(b["text"]), b["line"], b["col"])


def p_outline(request, d, b):
    return {"rows": smart.names(str(b["text"])[:600_000], str(b["path"]))}


def p_search(request, d, b):
    return smart.search(d, str(b["q"]), bool(b.get("regex")), bool(b.get("case")), bool(b.get("word")), str(b.get("where") or ""))


def p_replace(request, d, b):
    n, k = smart.replace(d, str(b["q"]), str(b["new"]), bool(b.get("regex")), bool(b.get("case")), bool(b.get("word")), _strs(b["paths"], 500))
    return {"n": n, "files": k}


def p_commit(request, d, b):
    sha = gitty.commit(d, str(b.get("message", "")), _strs(b.get("paths")), _who(request), request.user.email)
    audit(request, "ide-commit", d.ws.repo, sha=sha)
    return {"sha": sha}


def p_git(request, d, b):
    a = b["do"]
    if a == "send":
        audit(request, "ide-push", d.ws.repo)
        return {"note": gitty.send(d)}
    if a == "fetch":
        return {"note": gitty.fetch(d)}
    if a == "discard":
        gitty.discard(d, _strs(b["paths"]))
        return {"ok": True}
    if a in ("switch", "branch"):
        gitty.switch(d, str(b["name"]), new=a == "branch")
        return {"ok": True}
    raise Bad("Unknown.")


def p_restore(request, d, b):
    s = get_object_or_404(Snap, desk=d, pk=int(b["id"]))
    x = F.version(d, s.sha)
    if x is None:
        raise Bad("In this version the file was not there.")
    return {"sha": F.write(d, s.path, x), "path": s.path}


def p_ui(request, d, b):
    ui = b.get("ui")
    if isinstance(ui, dict) and len(json.dumps(ui)) < 20_000:
        d.ui = {**d.ui, **ui}
        d.save(update_fields=["ui", "seen", "updated"])
    if "free" in b:
        d.free = bool(b["free"])
        d.save(update_fields=["free", "updated"])
    return {"ok": True}


def p_place(request, d, b):
    """With a container, or without."""
    light = bool(b["light"])
    if light == d.light:
        return {"ok": True}
    if not light and terminal.ready():
        raise Bad("Containers need Docker on this box (Docker apps & build tools).")
    if d.turns.filter(status__in=("run", "wait")).exists():
        raise Bad("Easy is working. Stop it first.")
    if d.light and gitty.status(d)["files"]:
        raise Bad("Commit your changes first, so the container gets them.")
    if not d.light and F._index(d):
        try:
            st = gitty.status(d)
        except F.FileError:
            raise Bad("The container is not running, so nobody knows what is not committed there. Open its terminal first.") from None
        if st["files"] or st["ahead"]:
            raise Bad("Commit and send your changes first.")
    import shutil
    with F.alone(d):
        shutil.rmtree(F.root(d), ignore_errors=True)
        (F.home(d) / "index.json").unlink(missing_ok=True)
        d.light, d.branch, d.base = light, "", ""
        d.save()
    return {"ok": True}


# -- the AI
def p_complete(request, d, b):
    return mind.complete(request.user, d, F.clean(b["path"]), str(b["before"]), str(b["after"]))


def p_ask(request, d, b):
    c = b.get("context") if isinstance(b.get("context"), dict) else {}
    ctx = {k: str(c[k])[:40_000] for k in ("open", "selection", "problems", "terminal", "console", "spot") if c.get(k)}
    ctx["files"] = _strs(c.get("files") or [], 8)
    ctx.update({"who": str(b.get("who") or "")[:40]} if b.get("who") not in ("", "all", None) else {}, **({"all": True} if b.get("who") == "all" else {}), **({"second": True} if b.get("second") else {}))
    if not str(b.get("text", "")).strip():
        raise Bad("Say what you would like.")
    t = B.start(d, str(b["text"]), b.get("mode", "build"), ctx)
    t.refresh_from_db()
    return _turn(t)


def p_turn(request, d, b):
    t = get_object_or_404(Turn, desk=d, pk=b["id"])
    a = b["do"]
    if a == "stop":
        B.stop(t)
    elif a in ("yes", "no", "always"):
        B.answer(t, a != "no", always=a == "always")
    elif a == "again":
        B.again(t)
    elif a == "undo":
        if t.status in ("run", "wait"):
            raise Bad("It is still working.")
        back, left = F.undo(d, t)
        t.undone = True
        t.save(update_fields=["undone", "updated"])
        return {"back": back, "left": left}
    elif a == "clear":
        d.turns.exclude(status__in=("run", "wait")).delete()
        return {"ok": True}
    t.refresh_from_db()
    return _turn(t)


def p_quick(request, d, b):
    kind = b["kind"]
    if kind == "edit":
        x = {k: str(b.get(k, ""))[:60_000] for k in ("path", "before", "part", "after", "ask")}
        x["path"] = F.clean(x["path"])
        if not x["ask"].strip():
            raise Bad("Say what to change.")
    elif kind == "commit":
        x = {"paths": _strs(b.get("paths"))}
    else:
        raise Bad("Unknown.")
    return {"id": mind.job(request.user, d, kind, x)}


GET = {k[2:]: v for k, v in list(globals().items()) if k.startswith("g_")} | {"have": desk.g_have}
POST = {k[2:]: v for k, v in list(globals().items()) if k.startswith("p_")} | {"bring": desk.p_bring, "put": desk.p_put}


# ------------------------------------------------------------------ a project's pages, without a container
@xframe_options_sameorigin
def site(request, key, rest=""):
    """Static pages of a project as a browser would get them. The address holds a signed key instead of a sign-in: the
    page runs shut away from the box (sandbox), so it has no cookie to show."""
    try:
        pk = signing.loads(key.replace("~", ":"), salt="ide.site", max_age=24 * 3600)
        pk = pk[0] if isinstance(pk, list) else pk
        d = Desk.objects.select_related("ws__repo", "ws__user").get(pk=pk, light=True, ws__user__is_active=True)
    except (signing.BadSignature, Desk.DoesNotExist, ValueError):
        raise Http404() from None
    rest = rest.strip("/")
    data = None
    for p in ([rest] if rest else []) + [f"{rest}/index.html".lstrip("/")] + ([f"{rest}.html"] if rest else []) + [f"{x}/{rest or 'index.html'}" for x in ("public", "dist", "www", "docs")]:
        try:
            f = F.local(d, p)
            if f.is_file() and not mind.secret(p) and not p.startswith(".git"):
                data, rest = f.read_bytes(), p
                break
        except F.FileError:
            continue
    if data is None:
        body = f"<!doctype html><meta charset=utf-8><style>body{{font:16px system-ui;display:grid;place-items:center;min-height:90vh;color:#567;background:#f6faf8}}</style><p>There is no page <b>{escape(rest or 'index.html')}</b> in this project yet.</p><script src=\"{asset('ide/inspect.js')}\"></script>"
        r = HttpResponse(body, status=404)
    else:
        kind = mimetypes.guess_type(rest)[0] or "application/octet-stream"
        if rest.endswith((".js", ".mjs")):
            kind = "text/javascript"
        if kind == "text/html":
            tag = b'<script src="' + asset("ide/inspect.js").encode() + b'"></script>'
            at = re.search(rb"<head[^>]*>|<html[^>]*>|<!doctype[^>]*>", data, re.I)
            at = at.end() if at else 0
            data = data[:at] + tag + data[at:]
            # a shut-away page counts as foreign: without this an error in its own script says only "Script error"
            data = re.sub(rb"<script(?=[^>]*\ssrc\s*=\s*[\"'](?!https?:|//|/static/ide/))(?![^>]*\scrossorigin)", b'<script crossorigin="anonymous"', data, flags=re.I)
        r = HttpResponse(data, content_type=kind + ("; charset=utf-8" if kind.startswith("text/") or kind.endswith("json") else ""))
    r["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-modals allow-popups"
    r["Access-Control-Allow-Origin"], r["Cache-Control"], r["X-Content-Type-Options"], r["Referrer-Policy"] = "*", "no-store", "nosniff", "no-referrer"
    return r


N = r"(?P<name>[a-z0-9][a-z0-9._-]{0,59})"
urlpatterns = [path("", home), path("-/data/", desk.data), path("-/new/", desk.new), path("-/kit/", desk.kit), re_path(r"^site/(?P<key>[A-Za-z0-9_~-]{10,200})/(?P<rest>.*)$", site),
               re_path(rf"^{N}/$", page), re_path(rf"^{N}/api/(?P<op>[a-z]{{2,12}})/$", act)]
