"""/files/easy/<file>/ — Easy beside the file that is open. Who may open the file may ask about it; who may change it may
let him change it. Other people do not see the talk.

GET  …/            the look at the file, who thinks, the talk so far
POST …/ask/        {"ask", "pick", "at", "where", "track", "with"}   → a turn
GET  …/turn/<id>/  the turn as it is written
POST …/turn/<id>/  {"a": "stop" | "apply" | "undo" | "new" | "save", …}
POST …/forget/     throws the talk away
POST /files/easy/formula/          {"ask", "columns", …} → {"job", "status", "formula"}: a formula from words (words.py), often at once; GET …/formula/<job>/ says how far it is

<file> may also be plan-<id>: a plan of the Planner (hands/plan.py).
"""
import json
import uuid

from django.core.cache import cache
from django.http import Http404
from django.urls import path
from django.utils import timezone

from apps.core.models import audit
from apps.files.access import can_write_file, file_level
from apps.files.api import api
from apps.files.models import File
from apps.files.services.ops import OpError, file_json
from apps.files.storage import StorageError

from . import glance, mind, work
from .hands import Cant, clip
from .models import Talk, Turn

ASK_MAX = 8000


def _file(request, fid):
    from apps.files import access
    if str(fid).startswith("plan-"):
        from .hands.plan import open_plan
        f = open_plan(request.fuser, str(fid)[5:])
        if f is None:
            raise Http404("That plan is gone (or not shared with you).")
        return f
    try:
        f = File.objects.select_related("blob__drive", "folder", "owner").filter(pk=uuid.UUID(str(fid)), trashed_at=None).first()
    except ValueError:
        f = None
    if f is None or not access.can(file_level(request.fuser, f), "view"):
        raise Http404("That file is gone (or not shared with you).")
    return f


def _talk(user, f):
    """How the talk of this person about this thing is found."""
    return {"user": user, "plan": f.plan} if f.kind == "plan" else {"user": user, "file": f}


def _json(f, user):
    if f.kind == "plan":
        return {"id": f.pk, "name": f.name, "kind": "plan", "version": 1}
    return file_json(f, user)


def _body(request):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _turn(t):
    b = t.body
    x = {"id": str(t.pk), "status": t.status, "ask": b.get("ask", ""), "at": b.get("at", ""), "pick": clip(b.get("pick"), 200), "where": t.where, "model": t.model, "tokens": t.tokens, "created": t.created.isoformat()}
    if t.status == "run":
        d = cache.get(f"beside:live:{t.pk}") or {"doing": "waits for the model"}
        return {**x, "live": d, "steps": d.get("steps") or []}
    res = b.get("res") or []
    return {**x, "answer": b.get("answer") or b.get("said") or "", "error": b.get("error", ""), "steps": b.get("steps") or [], "track": bool(b.get("track")), "changes": [{"i": i, "ok": r["ok"], "say": r["say"], "rows": r["rows"][:60], "more": r.get("more", 0) + max(0, len(r["rows"]) - 60), "why": r.get("why", "")} for i, r in enumerate(res[:400])],
            "n": len(res), "applied": b.get("applied", ""), "undone": bool(b.get("undone")), "picked": b.get("picked"), "new": [{"i": i, "kind": n["kind"], "name": n["name"], "text": n["text"][:6000], "saved": n.get("saved", "")} for i, n in enumerate(b.get("new") or [])],
            "made": b.get("made") or []}


@api("GET")
def home(request, fid):
    f = _file(request, fid)
    who, why = mind.engines()
    talk = Talk.objects.filter(**_talk(request.fuser, f)).first()
    try:
        look = glance.of(f)
    except StorageError as e:
        look = {"kind": "other", "facts": [], "finds": [], "chips": [], "why": str(e)}
    from apps.buddy.models import BuddyPerson, BuddySettings
    p = BuddyPerson.objects.filter(user=request.fuser).first() or BuddyPerson(user=request.fuser)
    ext = f.name.rsplit(".", 1)[-1].lower()
    return {"file": {"id": str(f.pk), "name": f.name, "kind": f.kind, "version": f.version_no}, "may": f.kind == "plan" or can_write_file(request.fuser, f), "look": look, "who": who, "why": why, "track": ext in ("docx", "docm"),
            "always_new": ext == "pdf", "easy": {"name": BuddySettings.get().name, "fur": p.fur, "wear": p.wear, "shape": p.shape}, "turns": [_turn(t) for t in list(talk.turns.order_by("-created")[:30])[::-1]] if talk else []}


@api("POST")
def ask(request, fid):
    f, d = _file(request, fid), _body(request)
    text = str(d.get("ask") or "").strip()[:ASK_MAX]
    if not text:
        raise OpError("Ask me something first.")
    who, why = mind.engines()
    if not who:
        raise OpError(why)
    talk, _new = Talk.objects.get_or_create(**_talk(request.fuser, f))
    if talk.turns.filter(status="run").exists():
        raise OpError("I am still busy with your last question. Stop it first, or wait a moment.")
    Talk.objects.filter(pk=talk.pk).update(updated=timezone.now())
    t = Turn(talk=talk)
    others = [str(x) for x in d.get("with") or [] if str(x) != str(f.pk)][:1] if isinstance(d.get("with"), list) else []
    for x in others:
        _file(request, x)
    t.keep(ask=text, pick=str(d.get("pick") or "")[:20000], at=str(d.get("at") or "")[:200], where=str(d.get("where") or "")[:8], track=bool(d.get("track")), **({"with": others} if others else {}))
    from .tasks import think
    try:
        think.delay(str(t.pk))
    except Exception:                                            # noqa: BLE001 - no queue: said at once, not left hanging
        t.status = "fail"
        t.keep(error="The box's AI worker is not running.")
    t = Turn.objects.get(pk=t.pk)
    return {"turn": _turn(t)}


@api("GET", "POST")
def turn(request, fid, tid):
    f = _file(request, fid)
    t = Turn.objects.select_related("talk__user", "talk__plan", "talk__file__blob__drive", "talk__file__folder").filter(pk=tid, **{f"talk__{k}": v for k, v in _talk(request.fuser, f).items()}).first()
    if t is None:
        raise Http404("That question is gone.")
    if request.method == "GET":
        return {"turn": _turn(t)}
    d, a = _body(request), ""
    a = d.get("a")
    out = {}
    if a == "stop":
        cache.set(f"beside:stop:{t.pk}", 1, 3600)
        if t.status == "run" and not cache.get(f"beside:live:{t.pk}"):      # it has not begun yet
            t.status = "stop"
            t.keep()
        return {"turn": _turn(t)}
    if t.status == "run":
        raise OpError("I am not finished yet.")
    try:
        if a == "apply":
            only = {int(i) for i in d["only"]} if isinstance(d.get("only"), list) else None
            r = work.apply(t, only, "copy" if d.get("how") == "copy" else "file")
            audit(request, "file.easy", r["file"] if f.kind != "plan" else f.plan, copy=r["copy"])
            out = {"file": _json(r["file"], request.fuser), "copy": r["copy"], "skipped": r["skipped"]}
        elif a == "undo":
            out = {"file": _json(work.undo(t), request.fuser)}
        elif a == "new":
            out = {"file": _json(work.save_new(t, d.get("i")), request.fuser), "copy": True}
        elif a == "save":
            out = {"file": _json(work.answer_as_file(t, d.get("kind") or "document"), request.fuser), "copy": True}
        else:
            raise OpError("I do not know that.")
    except (Cant, ValueError) as e:
        if isinstance(e, OpError):
            raise
        raise OpError(str(e)) from None
    return {**out, "turn": _turn(Turn.objects.get(pk=t.pk))}


@api("GET")
def place(request, fid):
    """The words at a place (P12, S3.2, L40 …), so that the page can find and show it."""
    f, at = _file(request, fid), request.GET.get("at", "")[:120]
    try:
        h = mind.hand(f)
        if h is None:
            raise Cant("There are no places in this file.")
        for r, t in h.pieces():
            if r == at:
                return {"text": t[:2000]}
        t = h.look_at(at)
    except Cant as e:
        raise Http404(str(e)) from None
    import re
    return {"text": re.sub(r"^[^\s|]{1,12} \| ", "", t.split("\n")[0])[:2000]}


@api("POST")
def forget(request, fid):
    f = _file(request, fid)
    for t in Turn.objects.filter(status="run", **{f"talk__{k}": v for k, v in _talk(request.fuser, f).items()}):
        cache.set(f"beside:stop:{t.pk}", 1, 3600)
    Talk.objects.filter(**_talk(request.fuser, f)).delete()
    return {"ok": True}


@api("GET", "POST")
def formula(request, job=""):
    from . import words
    try:
        if request.method == "POST":
            d = _body(request)
            if d.get("warm"):
                words.warm(request.fuser)
                return {"ok": True}
            return words.start(request.fuser, d)
        return words.state(request.fuser, job)
    except Cant as e:
        raise OpError(str(e)) from None


urlpatterns = [path("formula/", formula), path("formula/<str:job>/", formula), path("<str:fid>/", home), path("<str:fid>/ask/", ask), path("<str:fid>/forget/", forget), path("<str:fid>/place/", place), path("<str:fid>/turn/<uuid:tid>/", turn)]
