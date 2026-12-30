"""/files/flows/… — my tasks and requests, the studio where workflows are drawn, and the administrators' board."""
import datetime
import json
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.core.models import audit
from apps.files import access, parts

from . import engine, graph, mind, people, ready
from .engine import FlowError
from .models import Case, Colleague, Flow, Seat, Step


def _base(request):
    from apps.files.api import _public_base
    return _public_base(request)


def _id(v):
    try:
        return uuid.UUID(str(v))
    except ValueError:
        raise Http404 from None


def can_edit(u, flow):
    return bool(access.is_admin(u) or flow.owner_id == u.pk or flow.editors.filter(pk=u.pk).exists())


def _flow(request, pk):
    f = Flow.objects.select_related("form", "policy", "owner").filter(pk=_id(pk)).first()
    if f is None or not can_edit(request.user, f):
        raise Http404
    return f


def _case(request, pk):
    c = Case.objects.select_related("flow", "version", "starter", "flow__owner").filter(pk=_id(pk)).first()
    u = request.user
    if c is None or not (c.starter_id == u.pk or can_edit(u, c.flow) or c.steps.filter(Q(people=u) | Q(by=u) | Q(votes__has_key=str(u.pk))).exists()):
        raise Http404
    return c


def _page(view):
    @login_required
    def wrapped(request, *a, **k):
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "Workflows"}, status=403)
        return view(request, *a, **k)
    wrapped.__name__ = view.__name__
    return wrapped


# ─────────────────────────────── what the pages get ───────────────────────────────
def iso(d):
    return d.isoformat() if d else ""


def step_json(s, me=None):
    from apps.easysign import service
    out = {"id": str(s.pk), "case": str(s.case_id), "node": s.node, "kind": s.kind, "title": s.title, "state": s.state, "port": s.port, "note": s.note, "by": access.display_name(s.by) if s.by_id else "", "due": iso(s.due), "late": bool(s.state == "open" and s.due and s.due < timezone.now()),
           "at": iso(s.created), "ended": iso(s.ended), "people": [access.display_name(u) for u in s.people.all()], "votes": list(s.votes.values()), "mine": bool(me and s.state == "open" and any(u.pk == me.pk for u in s.people.all()))}
    if s.kind == "sign" and s.envelope_id:
        out["ref"] = s.envelope.ref
        x = next((x for x in s.envelope.signers.all() if me and x.user_id == me.pk), None)
        if x is not None:
            out["signed"] = x.status == "signed"
            out["turn"] = x.status in ("sent", "viewed")
            if out["turn"] and s.state == "open":
                out["sign"] = f"/f/sign/{x.token}/"
        out["signers"] = [{"name": x.name, "status": x.status, "word": x.get_status_display()} for x in s.envelope.signers.all()]
        out["envelope"] = f"/files/sign/{s.envelope_id}/" if me and service.level_for(s.envelope, me) else ""
    return out


def case_row(c, me=None):
    now = [s for s in c.steps.all() if s.state == "open"]
    return {"id": str(c.pk), "n": c.number, "title": c.title, "flow": c.flow.title, "icon": c.flow.icon, "color": c.flow.color, "status": c.status, "word": c.get_status_display(), "at": iso(c.created), "ended": iso(c.ended), "who": c.starter_name, "result": c.result,
            "warnings": len(c.flags), "now": [{"title": s.title, "kind": s.kind, "with": [access.display_name(u) for u in s.people.all()], "due": iso(s.due), "late": bool(s.due and s.due < timezone.now())} for s in now[:4]]}


ROWS = ("steps", "steps__people")


def my_steps(u):
    q = Step.objects.filter(state="open", people=u, case__status__in=("running", "stuck")).select_related("case", "case__flow", "envelope").prefetch_related("people", "envelope__signers").order_by("due", "created")
    out = []
    for s in q[:200]:
        d = step_json(s, u)
        if s.kind == "sign" and not d.get("sign"):       # signed already, or not yet their turn
            continue
        out.append({**d, "row": case_row(s.case)})
    return out


def flow_row(f, u):
    return {"id": str(f.pk), "title": f.title, "about": f.about, "icon": f.icon, "color": f.color, "status": f.status, "word": f.get_status_display(), "form": f"/f/form/{f.form.token}/" if f.form_id else "", "count": f.count, "owner": access.display_name(f.owner) if f.owner_id else "", "mine": can_edit(u, f)}


def fields_json(flow):
    return [{k: q[k] for k in ("id", "type", "title", "required", "options", "min", "max") if k in q} for q in engine.fields_of(flow.form)]


def flow_json(f, u):
    g = graph.clean(f.graph)
    now = {}
    for s in Step.objects.filter(case__flow=f, state="open", case__status__in=("running", "stuck")).values("node").annotate(n=Count("pk")):
        now[s["node"]] = s["n"]
    v = f.versions.first()
    return {**flow_row(f, u), "graph": g, "rev": f.rev, "fields": fields_json(f), "formId": str(f.form_id or ""), "formTitle": f.form.title if f.form_id else "", "policy": {"id": str(f.policy_id or ""), "name": f.policy_name}, "rules": f.rules, "talk": f.talk, "ai": f.ai,
            "weekdays": f.weekdays, "problems": engine.problems(f), "now": now, "version": v.no if v else 0, "changed": bool(v and (v.graph != g or v.fields != engine.fields_of(f.form))), "editors": [x.pk for x in f.editors.all()]}


def house(u):
    """People and seats, to choose from."""
    who = [u, *access.people(u)]
    more = {m.user_id: m for m in Colleague.objects.all()}
    adm = access.is_admin(u)
    return {"people": [{"id": x.pk, "name": access.display_name(x), "boss": more[x.pk].boss_id if x.pk in more else None, "deputy": more[x.pk].deputy_id if x.pk in more else None, "away": iso(more[x.pk].away_until) if x.pk in more else ""} for x in who],
            "seats": [{"id": str(s.pk), "name": s.name, "users": [x.pk for x in s.users.all()], "mine": adm or s.by_id == u.pk} for s in Seat.objects.prefetch_related("users")], "admin": adm, "me": u.pk}


# ─────────────────────────────── pages ───────────────────────────────
@_page
def home(request):
    return render(request, "flows/home.html", {"title": "Workflows", "is_admin": access.is_admin(request.user), "boot": {"page": "home", "admin": access.is_admin(request.user), "ready": [{"key": k, "icon": v[0], "color": v[1], "title": v[2]["title"], "about": v[2]["about"]} for k, v in ready.READY.items()], "ai": mind.ready()}})


@_page
def studio(request, pk):
    f = _flow(request, pk)
    return render(request, "flows/studio.html", {"title": f.title, "flow": f, "boot": {"page": "studio", "flow": flow_json(f, request.user), "house": house(request.user), "ai": mind.ready(), "ops": graph.OPS, "extra": graph.EXTRA, "kinds": graph.KINDS, "ways": graph.WAYS, "sign": parts.on("sign")}})


@_page
def case_page(request, pk):
    c = _case(request, pk)
    return render(request, "flows/case.html", {"title": c.title, "case": c, "boot": {"page": "case", "id": str(c.pk)}})


@_page
def board(request):
    if not access.is_admin(request.user):
        return render(request, "files/no_access.html", {"title": "Workflows"}, status=403)
    return render(request, "flows/board.html", {"title": "Workflows and signatures", "boot": {"page": "board"}})


@xframe_options_sameorigin
@_page
def doc(request, pk, fid):
    """A document of a request, for the people who have to do with it."""
    from apps.files import media, storage
    from apps.files.models import File
    c = _case(request, pk)
    ok = any(d["id"] == str(fid) for d in c.docs) or any(isinstance(v, dict) and v.get("id") == str(fid) for v in c.data.values())
    f = File.objects.filter(pk=_id(fid), trashed_at=None).select_related("blob").first() if ok else None
    if f is None:
        raise Http404
    return _send(f, media, storage, request.GET.get("dl") == "1")


def _send(f, media, storage, dl=False):
    from urllib.parse import quote
    show = not dl and (f.mime == "application/pdf" or (f.kind == "image" and media.inline_ok(f.mime)))
    r = HttpResponse(storage.read_bytes(f.blob), content_type=f.mime if show else "application/octet-stream")
    r["Content-Disposition"] = f"{'inline' if show else 'attachment'}; filename*=UTF-8''{quote(f.name)}"
    r["X-Content-Type-Options"], r["Cache-Control"] = "nosniff", "private, max-age=60"
    return r


@xframe_options_sameorigin
@_page
def record(request, pk):
    from .paper import record as make
    c = _case(request, pk)
    r = HttpResponse(make(c), content_type="application/pdf")
    r["Content-Disposition"] = f'inline; filename="request-{c.number}.pdf"'
    return r


@xframe_options_sameorigin
@_page
def sheet(request, pk):
    """The document of a signature step, as a PDF, to put the places to sign on it."""
    from apps.files.models import File

    from .paper import as_pdf
    _flow(request, pk)
    f = File.objects.filter(pk=_id(request.GET.get("file", "")), trashed_at=None).select_related("blob", "folder").first()
    if f is None or not access.can(access.file_level(request.user, f), "view"):
        raise Http404
    try:
        return HttpResponse(as_pdf(f), content_type="application/pdf")
    except Exception as e:                               # noqa: BLE001
        return JsonResponse({"error": f"This file cannot be made into a PDF: {e}"[:300]}, status=400)


# ─────────────────────────────── asking ───────────────────────────────
def g_home(request, d):
    u = request.user
    mine = Case.objects.filter(starter=u).select_related("flow").prefetch_related(*ROWS)[:60]
    done = Case.objects.filter(steps__by=u).exclude(starter=u).distinct().select_related("flow").prefetch_related(*ROWS).order_by("-updated")[:30]
    flows = Flow.objects.select_related("form", "owner").prefetch_related("editors")
    live = [flow_row(f, u) for f in flows.filter(status="live", form__isnull=False)]
    made = [flow_row(f, u) for f in (flows if access.is_admin(u) else flows.filter(Q(owner=u) | Q(editors=u)).distinct())]
    me = Colleague.objects.filter(user=u).select_related("deputy").first()
    return {"todo": my_steps(u), "mine": [case_row(c) for c in mine], "done": [case_row(c) for c in done], "start": live, "flows": made, "away": {"until": iso(me.away_until) if me and me.away_until and me.away_until >= timezone.localdate() else "", "deputy": me.deputy_id if me else None}, "house": house(u)}


def g_flow(request, d):
    return {"flow": flow_json(_flow(request, d.get("id")), request.user), "house": house(request.user)}


def g_cases(request, d):
    f = _flow(request, d.get("id"))
    q = f.cases.select_related("flow").prefetch_related(*ROWS)
    if d.get("node"):
        q = q.filter(steps__node=d["node"], steps__state="open", status__in=("running", "stuck")).distinct()
    elif d.get("status") in dict(Case.STATUS):
        q = q.filter(status=d["status"])
    return {"cases": [case_row(c) for c in q[:120]]}


def g_files(request, d):
    from apps.files.services import ops
    q = str(d.get("q") or "")[:80]
    if q:
        fs = ops.search(request.user, q)[1]
    else:
        from apps.files.models import File
        fs = File.objects.filter(owner=request.user, trashed_at=None).order_by("-updated")[:40]
    return {"files": [{"id": str(f.pk), "name": f.name, "kind": f.kind} for f in fs[:40]]}


def g_forms(request, d):
    from apps.office.forms import forms_for
    return {"forms": [{"id": str(f.pk), "title": f.title, "n": len(engine.fields_of(f))} for f in forms_for(request.user)[:200]]}


def map_json(c):
    """The drawing for who looks at a request: what each block is, not how it is set up."""
    out = []
    for n in c.version.graph["nodes"]:
        k, x = n["kind"], n["cfg"]
        s = {"start": "The form is sent", "join": "until all are here", "keep": "as a PDF in Files", "ai": "Easy reads it", "wait": "for a while", "check": ""}.get(k)
        if s is None:
            s = ", ".join(people.name_of(w) for w in x["who"]) if k in graph.PEOPLE else engine.fill(x.get("text"), c) if c.result or "{reason}" not in x.get("text", "") else ""
        cfg = {"branches": [{"id": b["id"], "label": b["label"]} for b in x["branches"]]} if k == "check" else {q: x[q] for q in ("result", "level") if q in x}
        out.append({**{q: n[q] for q in ("id", "kind", "title", "x", "y")}, "cfg": cfg, "sum": s})
    return {"nodes": out, "edges": c.version.graph["edges"]}


def case_json(c, u):
    g = c.version.graph
    steps = list(c.steps.select_related("by", "envelope").prefetch_related("people", "envelope__signers"))
    fields = []
    for q in c.version.fields:
        a = c.data.get(q["id"])
        if a in (None, "", [], {}):
            continue
        fields.append({"id": q["id"], "title": q.get("title"), "type": q["type"], "text": engine.show(q, a), **({"file": a["id"]} if q["type"] == "signature" and isinstance(a, dict) else {})})
    fix = next((s for s in steps if s.kind == "fix" and s.state == "open"), None)
    edit = can_edit(u, c.flow)
    return {**case_row(c), "flowId": str(c.flow_id) if edit else "", "number": c.number, "fields": fields, "docs": [{**d, "url": f"/files/flows/case/{c.pk}/doc/{d['id']}/"} for d in c.docs], "flags": c.flags, "trail": c.trail, "graph": map_json(c), "version": c.version.no, "steps": [step_json(s, u) for s in steps], "auto": c.auto,
            "events": [{"at": iso(e.at), "kind": e.kind, "text": e.text, "who": e.who} for e in c.events.all()], "manage": edit, "own": c.starter_id == u.pk, "cfg": {n["id"]: {"say": engine.fill(n["cfg"].get("say") or "", c), "back": n["cfg"].get("back"), "upload": n["cfg"].get("upload"), "mode": n["cfg"].get("mode")} for n in g["nodes"] if n["kind"] in ("approve", "task", "sign")},
            "fix": fix_json(c, fix) if fix and c.starter_id == u.pk else None, "people": [{"id": x.pk, "name": access.display_name(x)} for x in access.people(u)[:300]]}


EASY = ("short", "long", "email", "phone", "number", "date", "time", "choice", "dropdown", "yesno")


def fix_json(c, s):
    return {"id": str(s.pk), "note": s.note, "fields": [{"id": q["id"], "type": q["type"], "title": q.get("title"), "options": q.get("options", []), "v": c.data.get(q["id"], "")} for q in c.version.fields if q["type"] in EASY]}


def g_case(request, d):
    return {"case": case_json(_case(request, d.get("id")), request.user)}


def g_board(request, d):
    from .figures import board as figures
    if not access.is_admin(request.user):
        raise PermissionError
    return figures(d.get("days"), request.user)


# ─────────────────────────────── doing ───────────────────────────────
def p_new(request, d):
    u, key = request.user, d.get("ready")
    if key:
        if key not in ready.READY:
            raise FlowError("What?")
        f = ready.make(key, u)
    else:
        wish = str(d.get("wish") or "").strip()[:8000]
        f = Flow.objects.create(title=str(d.get("title") or "").strip()[:120] or "New workflow", owner=u, graph=graph.clean({}))
        fid = d.get("file")
        if fid:
            _policy(request, f, fid)
        if wish or fid:
            _draw(f, wish)
    audit(request, "flows.new", f)
    return {"id": str(f.pk), "url": f"/files/flows/{f.pk}/"}


def _policy(request, f, fid):
    from apps.ai.knowledge import READABLE
    from apps.files import media
    from apps.files.models import File
    x = File.objects.filter(pk=_id(fid), trashed_at=None).select_related("folder").first()
    if x is None or not access.can(access.file_level(request.user, x), "view"):
        raise FlowError("You cannot open that file.")
    if media.ext_of(x.name) not in READABLE:
        raise FlowError("I can read Word, PDF, Excel and text files.")
    f.policy, f.policy_name = x, x.name[:200]
    f.save(update_fields=["policy", "policy_name", "updated"])


def _draw(f, wish):
    from .tasks import draw
    why = mind.ready()
    if why:
        f.ai = {"state": "failed", "error": why, "at": timezone.now().isoformat()}
        f.save(update_fields=["ai", "updated"])
        return
    since = f.ai.get("at") if f.ai.get("state") == "busy" else None
    if since and (timezone.now() - datetime.datetime.fromisoformat(since)).total_seconds() < 900:
        raise FlowError("I am still drawing. One moment.")
    f.talk = (f.talk + [{"who": "you", "text": wish or f"Read “{f.policy_name}” and draw it."}])[-40:]
    f.ai = {"state": "busy", "say": "I begin…", "at": timezone.now().isoformat()}
    f.save(update_fields=["talk", "ai", "updated"])
    draw.delay(str(f.pk), wish)


def p_ask(request, d):
    f = _flow(request, d.get("id"))
    wish = str(d.get("wish") or "").strip()[:8000]
    if d.get("file"):
        _policy(request, f, d["file"])
    if not wish and not d.get("file"):
        raise FlowError("Say what should change.")
    _draw(f, wish)
    f.refresh_from_db()
    return {"flow": flow_json(f, request.user)}


def p_save(request, d):
    from apps.office.models import Form
    f = _flow(request, d.get("id"))
    if d.get("rev") is not None and int(d["rev"]) != f.rev:
        raise FlowError("Somebody else changed this workflow. Load the page again to see it.")
    if f.ai.get("state") == "busy" and "graph" in d:
        raise FlowError("Easy is drawing. One moment.")
    fs = ["rev", "updated"]
    if "graph" in d:
        new = graph.clean(d["graph"])
        for n in new["nodes"]:                           # only documents this person may see
            if n["kind"] == "sign" and n["cfg"]["file"] and n["cfg"]["file"] not in {x["cfg"].get("file") for x in graph.clean(f.graph)["nodes"]}:
                _seen(request.user, n["cfg"]["file"])
        f.graph = new
        fs.append("graph")
    for k, n in (("title", 120), ("about", 300)):
        if k in d:
            setattr(f, k, str(d[k] or "").strip()[:n] or ("Workflow" if k == "title" else ""))
            fs.append(k)
    if d.get("color") and len(str(d["color"])) == 7 and str(d["color"])[0] == "#" and all(ch in "0123456789abcdefABCDEF" for ch in d["color"][1:]):
        f.color = d["color"]
        fs.append("color")
    if "weekdays" in d:
        f.weekdays = bool(d["weekdays"])
        fs.append("weekdays")
    if "form" in d:
        from apps.office.forms import forms_for
        if d["form"] == "new":
            f.form = Form.objects.create(title=f.title, description=f.about, owner=request.user, questions=[{"id": "q1", "type": "short", "title": "What is it about?", "help": "", "required": True}], settings={"progress": True, "login": True, "color": f.color})
        else:
            f.form = next((x for x in forms_for(request.user) if str(x.pk) == str(d["form"])), None)
        fs.append("form")
    if "editors" in d and (f.owner_id == request.user.pk or access.is_admin(request.user)):
        ok = {u.pk: u for u in access.people(request.user)}
        f.editors.set([ok[int(i)] for i in d["editors"] if str(i).isdigit() and int(i) in ok])
    f.rev += 1
    f.save(update_fields=fs)
    return {"flow": flow_json(f, request.user)} if d.get("full") else {"rev": f.rev, "problems": engine.problems(f)}


def _seen(u, fid):
    from apps.files.models import File
    x = File.objects.filter(pk=_id(fid), trashed_at=None).select_related("folder").first()
    if x is None or not access.can(access.file_level(u, x), "view"):
        raise FlowError("You cannot open that document.")
    return x


def p_arrange(request, d):
    return {"graph": graph.arrange(graph.clean(d.get("graph")))}


def p_state(request, d):
    f = _flow(request, d.get("id"))
    do = d.get("do")
    if do == "on":
        engine.publish(f, request.user)
    elif do == "pause":
        Flow.objects.filter(pk=f.pk).update(status="paused")
    elif do == "delete":
        if not (f.owner_id == request.user.pk or access.is_admin(request.user)):
            raise PermissionError
        if f.cases.exists():
            raise FlowError("It has requests, and those are kept. Pause it instead.")
        f.delete()
        audit(request, "flows.delete", None, flow=f.title)
        return {"gone": True}
    else:
        raise FlowError("What?")
    audit(request, f"flows.{do}", f)
    f.refresh_from_db()
    return {"flow": flow_json(f, request.user)}


def p_try(request, d):
    """A pretend request: from this block on, until somebody would have to do something."""
    f = _flow(request, d.get("id"))
    g, data = graph.clean(d.get("graph") or f.graph), d.get("data") if isinstance(d.get("data"), dict) else {}
    by, at, way, out = graph.index(g), d.get("at"), d.get("way"), []
    extra = {"_times30": 1, "_warnings": int(d.get("warnings") or 0), "_weekday": timezone.localtime().strftime("%A")}
    todo, names, n = [(at, way)] if at in by and way else [(graph.start_of(g)["id"], "out")], {q["id"]: q["title"] for q in fields_json(f)}, 0
    while todo and n < 200:
        a, p = todo.pop(0)
        for b in graph.nexts(g, a, p):
            n, x = n + 1, by[b]
            e = {"from": a, "p": p, "to": b, "kind": x["kind"], "title": x["title"]}
            if x["kind"] == "check":
                w = graph.branch(x, data, extra, timezone.localdate())
                br = next((z for z in x["cfg"]["branches"] if z["id"] == w), None)
                e.update(way=w, why=(" and " if br["match"] == "all" else " or ").join(graph.words(c, names) for c in br["if"]) if br else "none of the conditions")
                todo.append((b, w))
            elif x["kind"] == "warn":
                extra["_warnings"] += 1
                e["why"] = x["cfg"]["text"]
                todo.append((b, "out"))
            elif x["kind"] in ("tell", "wait", "keep", "join"):
                e["why"] = x["cfg"].get("text", "")
                todo.append((b, "out"))
            elif x["kind"] == "end":
                e.update(result=x["cfg"]["result"], why=x["cfg"]["text"])
            else:
                e.update(stop=True, who=[people.name_of(w) for w in x["cfg"].get("who", [])], ways=graph.ways(x))
            out.append(e)
            if x["kind"] == "end":
                todo = []
                break
    return {"walk": out, "warnings": extra["_warnings"]}


def p_house(request, d):
    """Seats, who reports to whom, and who is away."""
    u, do = request.user, d.get("do")
    adm = access.is_admin(u)
    ok = {x.pk: x for x in [u, *access.people(u)]}
    pick = lambda v: ok.get(int(v)) if str(v or "").isdigit() else None   # noqa: E731
    if do == "seat":
        s = Seat.objects.filter(pk=_id(d["id"])).first() if d.get("id") else None
        if s is not None and not (adm or s.by_id == u.pk):
            raise FlowError("An administrator says who sits there.")
        name = " ".join(str(d.get("name") or (s.name if s else "")).split())[:80]
        if not name:
            raise FlowError("Give the seat a name.")
        if Seat.objects.filter(name__iexact=name).exclude(pk=s.pk if s else None).exists():
            raise FlowError("There is a seat with that name already.")
        s = s or Seat(by=u)
        s.name = name
        s.save()
        if "users" in d:
            s.users.set([x for x in map(pick, d["users"]) if x])
        audit(request, "flows.seat", s, users=[x.username for x in s.users.all()])
        return {"house": house(u), "id": str(s.pk)}
    if do == "unseat":
        s = Seat.objects.filter(pk=_id(d.get("id"))).first()
        if s is None or not (adm or s.by_id == u.pk):
            raise FlowError("An administrator does that.")
        used = [f.title for f in Flow.objects.all() if f"seat:{s.pk}" in json.dumps(f.graph)] + list(Case.objects.filter(status__in=("running", "stuck"), version__graph__icontains=str(s.pk)).values_list("title", flat=True)[:3])
        if used:
            raise FlowError(f"It is still used in: {', '.join(used[:3])}.")
        s.delete()
    elif do == "boss":
        if not adm:
            raise FlowError("An administrator says who reports to whom.")
        x, b = pick(d.get("user")), pick(d.get("boss"))
        if x is None or (b and b.pk == x.pk):
            raise FlowError("Choose two different people.")
        Colleague.objects.update_or_create(user=x, defaults={"boss": b})
        audit(request, "flows.boss", x, boss=b.username if b else "")
    elif do == "away":
        x = pick(d.get("user")) if adm and d.get("user") else u
        until, dep = graph._date(d.get("until")), pick(d.get("deputy"))
        if until and (dep is None or dep.pk == x.pk):
            raise FlowError("Say who stands in for you.")
        Colleague.objects.update_or_create(user=x, defaults={"away_until": until, "deputy": dep})
        audit(request, "flows.away", x, until=str(until or ""), deputy=dep.username if dep else "")
    else:
        raise FlowError("What?")
    return {"house": house(u)}


def _after(request, c):
    """What comes back after a decision: the case, and the document when the same person signs next."""
    c = Case.objects.select_related("flow", "version", "starter", "flow__owner").get(pk=c.pk)
    out = {"case": case_json(c, request.user)}
    s = next((s for s in out["case"]["steps"] if s.get("sign")), None)
    if s:
        out["sign"] = s["sign"]
    return out


def p_decide(request, d):
    c = _case(request, d.get("id"))
    engine.decide(c.pk, _id(d.get("step")), request.user, d.get("what"), d.get("note"))
    audit(request, f"flows.{d.get('what')}", c)
    return _after(request, c)


def p_pass(request, d):
    c = _case(request, d.get("id"))
    to = get_user_model().objects.filter(pk=int(d["to"]) if str(d.get("to") or "").isdigit() else 0, is_active=True).first()
    if to is None:
        raise FlowError("To whom?")
    engine.pass_on(c.pk, _id(d.get("step")), request.user, to, force=bool(d.get("force")) and can_edit(request.user, c.flow))
    audit(request, "flows.pass", c, to=to.username)
    try:
        return _after(request, _case(request, c.pk))
    except Http404:                                      # it is not theirs any more
        return {"gone": True}


def p_answer(request, d):
    c = _case(request, d.get("id"))
    engine.answer(c.pk, _id(d.get("step")), answers(c, d.get("data")), access.display_name(request.user), request.user)
    return _after(request, c)


def answers(c, raw):
    """What was corrected, checked like the form checks it."""
    from apps.office.forms import _value
    raw, out = raw if isinstance(raw, dict) else {}, {"_note": raw.get("_note", "") if isinstance(raw, dict) else ""}
    for q in c.version.fields:
        if q["type"] in EASY and q["id"] in raw:
            v = raw[q["id"]]
            if v in (None, ""):
                if q.get("required"):
                    raise FlowError(f"Please fill in “{q.get('title')}”.")
                out[q["id"]] = ""
                continue
            try:
                out[q["id"]] = _value(q, v)
            except ValueError as e:
                raise FlowError(f"{q.get('title')}: {e}") from e
    return out


def p_withdraw(request, d):
    c = _case(request, d.get("id"))
    if not (c.starter_id == request.user.pk or can_edit(request.user, c.flow)):
        raise PermissionError
    engine.withdraw(c.pk, request.user, d.get("why"))
    audit(request, "flows.withdraw", c)
    return _after(request, c)


def p_again(request, d):
    c = _case(request, d.get("id"))
    if not can_edit(request.user, c.flow):
        raise PermissionError
    engine.again(c.pk, request.user)
    return _after(request, c)


def p_nudge(request, d):
    """The board's button: remind whoever a request or a signature waits for."""
    from django.core.cache import cache

    from apps.easysign import service
    from apps.easysign.models import Envelope
    if not access.is_admin(request.user):
        raise PermissionError
    key = str(_id(d.get("step") or d.get("envelope")))
    if not cache.add(f"flows:nudge:{key}", 1, 1800):
        raise FlowError("They were reminded a moment ago.")
    if d.get("envelope"):
        env = Envelope.objects.filter(pk=key, status="sent").first()
        who = [x for x in env.signers.filter(status__in=("sent", "viewed"))] if env else []
        for x in who:
            service.invite(x)
        return {"told": [x.name for x in who]}
    s = Step.objects.filter(pk=key, state="open").select_related("case").first()
    who = list(s.people.all()) if s else []
    for u in who:
        engine.tell(u, f"Please have a look: {s.case.title}", f"“{s.title}” waits for you.", s.case.base + engine.url(s.case))
    return {"told": [access.display_name(u) for u in who]}


@_page
def upload(request):
    """A document into a request, or the policy / the paper to sign of a workflow. → the file"""
    from apps.files import media
    from apps.files.models import Folder
    from apps.files.services import ops
    from apps.office import store
    if request.method != "POST":
        return JsonResponse({"error": "POST"}, status=405)
    try:
        up = request.FILES.get("file")
        if up is None and not request.POST.get("pick"):
            raise FlowError("Choose a file.")
        if up is not None and up.size > 40 * 1024 * 1024:
            raise FlowError("That file is larger than 40 MB.")
        c = _case(request, request.POST["case"]) if request.POST.get("case") else None
        if c is not None and c.status not in ("running", "stuck"):
            raise FlowError("This request is finished already.")
        if up is None:
            f = _seen(request.user, request.POST["pick"])
        else:
            u = c.flow.owner if c is not None and c.flow.owner_id else request.user
            root = access.personal_root(u)
            top = Folder.objects.filter(parent=root, name="Workflows", trashed_at=None).first() or ops.make_folder(root, "Workflows", u, unique=False)
            f = store.create(u, top, up.name, up.read(), media.mime_of(up.name), via="flows")
        if c is not None:
            with engine._locked(c.pk) as cc:
                cc.docs = cc.docs + [{"id": str(f.pk), "name": f.name, "by": access.display_name(request.user), "at": timezone.now().isoformat(), "what": "Added later", "step": str(request.POST.get("step") or "")[:36]}]
                cc.save(update_fields=["docs", "updated"])
                engine.event(cc, "doc", f"{access.display_name(request.user)} added {f.name}", who=access.display_name(request.user))
        return JsonResponse({"file": {"id": str(f.pk), "name": f.name}})
    except (FlowError, store.OfficeError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    except Exception as e:                               # noqa: BLE001 — a full drive, a name that cannot be
        if isinstance(e, Http404):
            raise
        import logging
        logging.getLogger("ehs.flows").exception("upload")
        return JsonResponse({"error": "The file could not be saved."}, status=400)


GET = {k[2:]: v for k, v in list(globals().items()) if k.startswith("g_")}
POST = {k[2:]: v for k, v in list(globals().items()) if k.startswith("p_")}


@login_required
def api(request, what):
    if not access.can_use(request.user):
        return JsonResponse({"error": "You cannot use the file server."}, status=403)
    f = (GET if request.method == "GET" else POST if request.method == "POST" else {}).get(what)
    if f is None:
        raise Http404
    try:
        d = request.GET.dict() if request.method == "GET" else json.loads(request.body or b"{}")
        if not isinstance(d, dict):
            raise FlowError("What?")
        return JsonResponse(f(request, d))
    except FlowError as e:
        return JsonResponse({"error": str(e)}, status=400)
    except PermissionError:
        return JsonResponse({"error": "That is for who runs this workflow."}, status=403)
    except Http404:
        return JsonResponse({"error": "It is not there any more, or not for you."}, status=404)
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"error": "That was not complete. Try again."}, status=400)


urlpatterns = [
    path("", home), path("board/", board), path("upload/", upload), path("api/<str:what>/", api),
    path("case/<str:pk>/", case_page), path("case/<str:pk>/record/", record), path("case/<str:pk>/doc/<str:fid>/", doc),
    path("<str:pk>/", studio), path("<str:pk>/sheet/", sheet),
]
