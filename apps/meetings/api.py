"""/api/v1/pocket/meet/… what the screens of Meeting Notes ask the box for: in the browser, in EHS Business Apps and in the phone app."""
import base64
import re

from django.core.cache import cache
from django.db import transaction
from django.http import Http404, HttpResponse
from django.urls import path
from django.utils import timezone

from apps.files import access, suite
from apps.files.access import display_name
from apps.files.api import Denied, _data, _uuid
from apps.files.api import api as signed
from apps.files.models import Folder
from apps.files.services.ops import OpError

from . import draft, ears, learn, paper, room
from . import write as pen
from .models import EarSettings, Lesson, Meeting
from .tasks import get_ears


def api(*methods, **k):
    def deco(fn):
        def view(request, *a, **kw):
            try:
                return fn(request, *a, **kw)
            except PermissionError as e:
                raise Denied(str(e)) from None
        view.__name__, view.__doc__ = fn.__name__, fn.__doc__
        return signed(*methods, **k)(view)
    return deco


def _whole(u, m, lv):
    return {**room.live(m, u, lv, 0), "m": room.head(m, u, lv), "ear": _ear(m)}


def _ear(m, dev=""):
    d = {"bad": cache.get("meet:ears:bad") or ""} if m.state in ("live", "pause") else {}
    if dev:
        d["n"] = cache.get(f"meet:ear:{m.pk}:{dev}") or 0
    return d


@api("GET")
def boot(request):
    u = request.fuser
    rows = list(room.mine(u).prefetch_related("people", "promises").order_by("-created")[:300])
    return {"now": timezone.now().isoformat(), "rows": [room.row(m, u) for m in rows], "promised": room.promised(u), "ears": _ears(u), **_who(), "kinds": [{"key": k, "name": n, "agenda": a} for k, (n, a) in room.KINDS.items()], "styles": room.STYLES}


@api("POST")
def new(request):
    u = request.fuser
    m = room.new(u, _data(request))
    return _whole(u, m, "own")


@api("GET")
def one(request, mid):
    m, lv = room.get(request.fuser, _uuid(mid))
    return _whole(request.fuser, m, lv)


@api("GET")
def live(request, mid):
    """?rev= what the screen has; ?dev= how far the ears are with what this phone sent"""
    g = request.GET
    m, lv = room.get(request.fuser, _uuid(mid))
    if m.state == "live":
        room.nudge(m.pk)
    if g.get("open"):
        suite.used(request.fuser, "meeting", str(m.pk))
    return {**room.live(m, request.fuser, lv, int(room.num(g.get("rev"), 0, 1e9))), "ear": _ear(m, room.words(g.get("dev"), 24))}


@api("POST")
def do(request, mid):
    u, p = request.fuser, _data(request)
    r = room.do(u, _uuid(mid), p) or {}
    m = Meeting.objects.filter(pk=mid).first()
    lv = room.level(u, m) if m else ""
    return {**r, **(room.live(m, u, lv, int(room.num(p.get("rev"), 0, 1e9))) if lv else {"over": True})}


@api("POST")
def say(request, mid):
    u, p = request.fuser, _data(request)
    m, lv = room.get(u, _uuid(mid), "edit")
    room.say(u, mid, p)
    m.refresh_from_db()
    return room.live(m, u, lv, int(room.num(p.get("rev"), 0, 1e9)))


@api("PUT", "POST")
def hear(request, mid):
    """A piece of sound → 202 at once. ?dev=&n=&at=&loud=&mine=&fmt=small|pcm. It is handed to the ears, and is not kept."""
    from .server import PIECE, hand
    u, g = request.fuser, request.GET
    m, _ = room.get(u, _uuid(mid), "edit")
    if m.state != "live":
        raise OpError("Nobody listens now: the meeting is not going on.")
    dev = re.sub(r"[^A-Za-z0-9-]", "", g.get("dev", ""))[:24]
    if not dev:
        raise OpError("That was not complete.")
    if int(room.num(request.headers.get("Content-Length"), 0, 1e12)) > PIECE:
        raise OpError("That piece is too long.")
    body = request.read(PIECE + 1)
    if not 8 < len(body) <= PIECE:
        raise OpError("That piece is too long.")
    s = EarSettings.get()
    ok, d = hand({"m": str(m.pk), "dev": dev, "n": int(room.num(g.get("n"), 0, 1e8)), "at": room.num(g.get("at"), 0, 1e6), "loud": int(room.num(g.get("loud"), 0, 32768)), "mine": g.get("mine") == "1", "u": u.pk, "lang": re.sub(r"[^a-z]", "", m.lang.lower())[:3], "voices": s.voices, "fmt": g.get("fmt", "pcm")}, body)
    if not ok:
        r = HttpResponse('{"error": "The ears of the box are not ready. What you say waits here."}', content_type="application/json", status=503)
        r["Retry-After"] = "5"
        return r
    return {"ok": True, "behind": (d.get("behind") or {}).get(str(m.pk), 0)}


@api("POST")
def join(request):
    u = request.fuser
    day = f"meet:join:{u.pk}"
    cache.add(day, 0, 600)
    if cache.incr(day) > 30:
        raise OpError("Too many tries. Wait ten minutes.")
    m = room.join(u, _data(request).get("code"))
    return _whole(u, m, room.level(u, m))


# ─────────────────────────────── what comes out of it ───────────────────────────────
def _folder(u):
    root = access.personal_root(u)
    return Folder.objects.filter(parent=root, name="Meeting notes", trashed_at=None).first() or Folder.objects.create(parent=root, name="Meeting notes", space=root.space, owner=u, icon="bi-journal-text")


def _pdf(m):
    from apps.office import html as doc
    return doc.to_pdf(doc.blank_doc(paper.html(m)), m.title)


@api("GET")
def sheet(request, mid, fmt):
    """The minutes as a file: pdf, docx, txt (all that was said), ics. ?plain=1: inside JSON, for the phone app"""
    from apps.office import html as doc
    m, _ = room.get(request.fuser, _uuid(mid))
    if fmt == "pdf":
        b, t = _pdf(m), "application/pdf"
    elif fmt == "docx":
        b, t = doc.to_docx(doc.blank_doc(paper.html(m)), m.title), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif fmt == "txt":
        b, t = paper.said(m).encode(), "text/plain; charset=utf-8"
    elif fmt == "ics":
        b, t = paper.ics(m).encode(), "text/calendar; charset=utf-8"
    else:
        raise Http404("Not found.")
    n = f"{paper.name(m)}.{fmt}"
    if request.GET.get("plain"):
        return {"name": n, "data": base64.b64encode(b).decode()}
    r = HttpResponse(b, content_type=t)
    r["Content-Disposition"] = f'attachment; filename="{n.encode("ascii", "ignore").decode()}"'
    r["X-Content-Type-Options"] = "nosniff"
    return r


@api("GET")
def text(request, mid):
    return {"text": paper.text(room.get(request.fuser, _uuid(mid))[0])}


@api("POST")
def make(request, mid):
    """{what: doc | sign | plan | chat}"""
    from apps.files import parts
    from apps.office import html as doc
    from apps.office import store
    u, p = request.fuser, _data(request)
    what = p.get("what")
    m, _ = room.get(u, _uuid(mid), "edit")
    need = {"doc": "office", "sign": "sign", "plan": "planner", "chat": "chat"}.get(what)
    if not need:
        raise OpError("What?")
    if not parts.open_to(need, u):
        raise OpError(f"{parts.BY_KEY[need]['label']} is switched off for you.")
    try:
        if what == "doc":
            body, f = doc.blank_doc(paper.html(m)), m.file
            if f and not f.trashed_at and access.can(access.file_level(u, f), "edit"):
                f, _ = store.save(f, u, body, note="from the meeting")
            else:
                f = store.new_office(u, _folder(u), "doc", paper.name(m), body)
                with room.change(m.pk) as x:
                    x.file = f
            return {"url": store.editor_url(f), "file": str(f.pk), "name": f.name}
        if what == "sign":
            f = store.create(u, _folder(u), paper.name(m) + ".pdf", _pdf(m), "application/pdf", via="meetings")
            return {"url": f"/files/sign/new/?file={f.pk}", "file": str(f.pk)}
        if what == "plan":
            return _plan(u, m)
        return _chat(u, m)
    except store.OfficeError as e:
        raise OpError(str(e)) from None


def _plan(u, m):
    """Every promise becomes a task for the one who made it. Done there is done here."""
    from apps.office.models import Bucket, Plan, Task
    rows = list(m.promises.filter(task=None).select_related("user"))
    if not rows and not m.plan_id:
        raise OpError("Nobody promised anything in this meeting.")
    with transaction.atomic():
        plan = m.plan or next((x.plan for x in room.chain(m) if x.plan_id and not x.plan.archived), None)
        if plan is None:
            plan = Plan.objects.create(name=m.title[:120], owner=u, icon="bi-journal-check", color="#5f7d0c")
            for i, n in enumerate(("To do", "Doing", "Done")):
                Bucket.objects.create(plan=plan, name=n, position=i, done=n == "Done")
        todo = plan.buckets.filter(done=False).order_by("position").first()
        over = plan.buckets.filter(done=True).first()
        for x in rows:
            t = x.text
            x.task = Task.objects.create(plan=plan, bucket=over if x.done and over else todo, title=t[:200], notes=(t if len(t) > 200 else "") + f"\nFrom the meeting “{m.title}”" + (f", for {x.who}" if x.who and not x.user_id else ""), due=x.due, created_by=u, done_at=x.done)
            if x.user_id:
                x.task.assignees.add(x.user)
                if x.user_id != plan.owner_id:
                    plan.members.add(x.user)
            x.save()
        with room.change(m.pk) as y:
            y.plan = plan
    return {"url": f"/files/planner/{plan.pk}/", "n": len(rows)}


def _chat(u, m):
    from apps.files.services import chat
    from apps.office import store
    who = [p.user for p in m.people.exclude(user=None).exclude(user=u).select_related("user")]
    who = [x for x in who if access.can_chat(x)]
    if not who or not access.can_chat(u):
        raise OpError("Nobody else of this meeting is in the chat of this box.")
    k = m.data.get("chat")
    from apps.files.models import Conversation
    c = Conversation.objects.filter(pk=k).first() if k else None
    if c is None or not chat.membership(u, c):
        c = chat.direct(u, who[0]) if len(who) == 1 else chat.group(u, m.title, who)
        with room.change(m.pk, light=True) as x:
            x.d["chat"] = str(c.pk)
    f = store.create(u, _folder(u), paper.name(m) + ".pdf", _pdf(m), "application/pdf", via="meetings")
    chat.send(u, c, paper.text(m)[:6000], [f])
    return {"url": f"/files/chat/?c={c.pk}", "n": len(who)}


@api("POST")
def promise(request, pid):
    """From the first page: done, or another day, in whatever meeting it was made"""
    from .models import Promise
    u, p = request.fuser, _data(request)
    x = Promise.objects.filter(pk=_uuid(pid)).select_related("task", "meeting").first()
    if x is None or x.user_id != u.pk and room.level(u, x.meeting) not in ("own", "edit"):
        raise Http404("That promise is gone.")
    if p.get("do") not in ("done", "due"):
        raise OpError("What?")
    room.settle(x, p["do"], p)
    with room.change(x.meeting_id):
        pass
    return {"promised": room.promised(u)}


@api("GET")
def find(request):
    return {"rows": pen.find(request.fuser, request.GET.get("q"))}


@api("POST")
def ask(request):
    u, p = request.fuser, _data(request)
    m = room.get(u, _uuid(p["m"]))[0] if p.get("m") else None
    return {"id": pen.ask(u, m, p.get("q"))}


@api("POST")
def write_(request, mid):
    """The AI pen: {what: summary | english | notes | actions | all | one, how, base, text} → {id}"""
    u = request.fuser
    return {"id": draft.begin(u, room.get(u, _uuid(mid), "edit")[0], _data(request))}


@api("GET", "POST")
def written(request, mid, tid):
    """GET: how far the draft is. POST {pick, text}: it goes into the minutes"""
    u = request.fuser
    m, lv = room.get(u, _uuid(mid), "edit")
    if request.method == "GET":
        return draft.told(u, m, tid)
    p = _data(request)
    n = draft.keep(u, m, tid, p)
    m.refresh_from_db()
    return {"n": n, **room.live(m, u, lv, int(room.num(p.get("rev"), 0, 1e9)))}


@api("GET")
def told(request, tid):
    return pen.told(request.fuser, tid)


# ─────────────────────────────── the ears, for admins ───────────────────────────────
@api("GET", "POST", admin=True)
def hearing(request):
    u = request.fuser
    if request.method == "POST":
        p, s = _data(request), EarSettings.get()
        what = p.get("do")
        if what == "get":
            if p.get("model") not in ears.MODELS:
                raise OpError("Choose one of them.")
            d = cache.get(ears.DOING)
            if not d or d.get("bad") or d.get("done"):
                cache.set(ears.DOING, {"text": "Begins", "p": 0, "model": p["model"]}, 600)
                get_ears.delay(p["model"])
        elif what == "off":
            s.mode = "off"
            s.save()
            ears.watch()
        elif what == "ai":
            from apps.ai import way
            from apps.ai.models import AiSettings
            if p.get("on") and way.of(AiSettings.get(), "docs") == "only":
                raise OpError("Documents and meetings are closed to the box's own AI. An administrator opens them under AI assistant › The door.")
            if p.get("on") and draft.reader()["who"] == "":
                raise OpError("There is no outside AI that could read along. Look in AI settings.")
            s.outside_ai = bool(p.get("on"))
            s.save()
        elif what == "learn":
            s.learn = bool(p.get("on"))
            s.save()
            if not s.learn:                                            # off means off: what it knew goes, too
                from apps.ai.models import KnowledgeDoc
                Lesson.objects.all().delete()
                KnowledgeDoc.objects.filter(source="meetings").delete()
        elif what == "voices":
            s.voices = bool(p.get("on"))
            s.save()
        elif what == "outside":
            url = ears.OUTSIDE.get(p.get("maker"), ("", "", ""))[1] or str(p.get("url") or "").strip().rstrip("/")
            if not re.match(r"^https?://[^\s/]+", url):
                raise OpError("The address of the service is missing.")
            name = room.words(p.get("name"), 100) or ears.OUTSIDE.get(p.get("maker"), ("", "", ""))[2]
            if p.get("key"):
                s.set_key(str(p["key"])[:400])
            elif url != s.url:                                         # a key goes only to the service it was given for
                s.set_key(_known(url))
            if not s.key_enc and not re.match(r"^https?://(127\.|localhost|10\.|192\.168\.)", url):
                raise OpError("The key of the service is missing.")
            s.mode, s.url, s.name = "outside", url, name
            s.save()
            ears.watch(True)
        else:
            raise OpError("What?")
        from apps.core.models import audit
        audit(request, "meetings.ears", None, what=what)
    return {"ears": _ears(u), **_who()}


@api("GET", "POST")
def learned(request):
    """What the box learned from the meetings of this person; {id}: forget it"""
    if request.method == "POST":
        learn.forget(request.fuser, _data(request).get("id"))
    return learn.listing(request.fuser)


def _ears(u):
    return {**ears.state(access.is_admin(u)), **({"reader": draft.reader()} if access.is_admin(u) else {})}


def _who():
    return {"ai": pen.engine()[1], "noai": draft.why()}


def _known(url):
    """The key that AI settings have already for the same service"""
    from apps.ai.models import AiSettings
    s = AiSettings.get()
    return s.get_key() if s.has_key and s.endpoint == url else ""


@api("GET")
def people(request):
    from django.contrib.auth import get_user_model
    u = request.fuser
    return {"people": [{"id": x.pk, "name": display_name(x)} for x in get_user_model().objects.filter(is_active=True).exclude(pk=u.pk)[:500] if access.can_use(x)]}


M = "m/<str:mid>"
urlpatterns = [path("boot", boot), path("new", new), path("join", join), path("find", find), path("ask", ask), path("ask/<str:tid>", told), path("ears", hearing), path("learned", learned), path("people", people), path("promise/<str:pid>", promise), path(M, one), path(M + "/live", live), path(M + "/do", do),
               path(M + "/say", say), path(M + "/hear", hear), path(M + "/pen", write_), path(M + "/pen/<str:tid>", written), path(M + "/text", text), path(M + "/make", make), path(M + "/paper.<str:fmt>", sheet)]
