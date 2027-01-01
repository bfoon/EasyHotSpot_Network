"""/api/v1/pocket/chat/… what EHS Chat asks the box for. Files go through /api/v1/files/, and the open line is line.py."""
import datetime

from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.urls import path
from django.utils import timezone

from apps.files import access, storage
from apps.files.access import display_name
from apps.files.api import Denied, _conv, _data, _file, _user, _uuid, serve_blob
from apps.files.api import api as signed
from apps.files.models import ChatMember, Conversation, Message
from apps.files.services import chat as base
from apps.files.services import ops
from apps.files.services.ops import OpError

from . import line, talk
from .models import Call, Glance, Later, Me, Moment, More, Seat, Star
from .signals import members

PAGE = 60


def api(*methods):
    def deco(fn):
        def view(request, *a, **kw):
            if not access.can_chat(request.fuser):
                raise Denied("Chat is switched off for you.")
            return fn(request, *a, **kw)
        view.__name__, view.__doc__ = fn.__name__, fn.__doc__
        return signed(*methods)(view)
    return deco


def _time(v):
    try:
        t = datetime.datetime.fromisoformat(str(v).replace(" ", "+"))
        return t if timezone.is_aware(t) else timezone.make_aware(t)
    except ValueError:
        raise OpError("That is not a date.") from None


def _msg(request, mid):
    m = Message.objects.filter(pk=_uuid(mid)).select_related("conversation", *talk.SELECT).first()
    if m is None or not base.membership(request.fuser, m.conversation):
        raise Http404("That message is gone.")
    return m


def _later(x):
    d = x.data
    return {"id": str(x.pk), "c": str(x.chat_id), "at": x.at.isoformat(), "text": d.get("text", ""), "k": (d.get("more") or {}).get("k", ""), "files": len(d.get("files") or []), "note": x.note, "m": str(x.message_id or "")}


@api("GET")
def boot(request):
    """Everything the app wants to know at its start."""
    from apps.pocket.looks import engine
    u = request.fuser
    m = talk.me(u)
    Me.objects.filter(pk=m.pk).update(got=timezone.now())
    mems = {x.conversation_id: x for x in ChatMember.objects.filter(user=u, left_at=None)}
    _cfg, ai = engine()
    return {"now": timezone.now().isoformat(), "line": line.PATH, "ticket": line.ticket(u, not m.shown), "me": {**talk.person(u, m), "receipts": m.receipts, "shown": m.shown, "only": m.only, "never": m.never},
            "people": talk.everybody(u), "chats": [talk.chat_json(u, c, mems.get(c.pk)) for c in base.mine(u)], "moments": talk.moments(u), "later": [_later(x) for x in Later.objects.filter(user=u, done=None).select_related("message")] + [_later(x) for x in Later.objects.filter(user=u, message=None).exclude(done=None).exclude(note="")],
            "ai": ai, "stickers": talk.STICKERS}


@api("GET")
def ticket(request):
    u = request.fuser
    return {"ticket": line.ticket(u, not talk.me(u).shown), "u": u.pk}


@api("POST")
def new(request):
    """{users, group, title, sign} → the conversation"""
    u, p = request.fuser, _data(request)
    who = [_user(x) for x in (p.get("users") or [])[:200]]
    if not p.get("group"):
        if len(who) != 1:
            raise OpError("Choose one person.")
        c = base.direct(u, who[0])
        Seat.objects.filter(chat=c, user=u).update(aside=False)
    else:
        with transaction.atomic():
            c = base.group(u, p.get("title") or "", who)
            r = talk.room(c)
            r.sign, r.about, r.quiet = str(p.get("sign") or "")[:16], talk.words(p.get("about"), 300), bool(p.get("quiet"))
            r.save()
    return {"chat": talk.chat_json(u, c)}


@api("GET")
def one(request, cid):
    """?after=: what changed since; ?before=: older ones; ?around=: a message that was searched for"""
    c, u, g = _conv(request, cid), request.fuser, request.GET
    q = c.messages.select_related(*talk.SELECT).prefetch_related("files__blob")
    s = Seat.objects.filter(chat=c, user=u).first()
    if s and s.cleared:
        q = q.filter(created__gt=s.cleared)
    now, more = timezone.now(), False
    if g.get("after"):
        ms = list(q.filter(Q(updated__gt=_time(g["after"]) - datetime.timedelta(seconds=2))).order_by("created")[:400])
        more = len(ms) == 400
    elif g.get("around"):
        m = _msg(request, g["around"])
        ms = list(q.filter(created__lte=m.created).order_by("-created")[:PAGE // 2])[::-1] + list(q.filter(created__gt=m.created).order_by("created")[:PAGE // 2])
        more = True
    else:
        if g.get("before"):
            q = q.filter(created__lt=_time(g["before"]))
        ms = list(q.order_by("-created")[:PAGE + 1])
        more, ms = len(ms) > PAGE, ms[:PAGE][::-1]
    return {"now": now.isoformat(), "chat": talk.chat_json(u, c), "rows": talk.say(u, ms), "more": more, "reads": talk.reads(u, c), "typing": [m.user_id for m in c.members.filter(left_at=None).exclude(user=u) if _typing(c, m.user_id)]}


def _typing(c, uid):
    from django.core.cache import cache
    return bool(cache.get(f"ehs:files:typing:{c.pk}:{uid}"))


@api("POST")
def send(request, cid):
    """{cid, text, files, reply, more, silent, at: [people named], when: later}"""
    c, u, p = _conv(request, cid), request.fuser, _data(request)
    files = [_file(request, f)[0] for f in (p.get("files") or [])[:30]]
    mark = "".join(x for x in str(p.get("cid") or "") if x.isalnum() or x in "-_")[:40]
    if p.get("when"):
        more = p.get("more")
        if more and more.get("k") in ("once", "voice"):
            raise OpError("That can only go at once.")
        if more:
            talk.clean(u, c, more)
        text = str(p.get("text") or "").strip()[:20000]
        if not text and not files and not more:
            raise OpError("Nothing to send.")
        x = Later(user=u, chat=c, at=talk.when(p["when"], 20))
        x.data = {"text": text, "files": [str(f.pk) for f in files], "reply": _uuid(p["reply"]) if p.get("reply") else "", "more": more, "silent": bool(p.get("silent"))}
        x.save()
        return {"later": _later(x)}
    reply = Message.objects.filter(pk=_uuid(p["reply"]), conversation=c).first() if p.get("reply") else None
    m = talk.send(u, c, p.get("text"), files, reply, mark, p.get("more"), p.get("silent"), at=p.get("at"))
    for f in m.files.all():
        ops.event(u, "chat", f, via="app")
    return {"row": talk.say(u, [Message.objects.select_related(*talk.SELECT).get(pk=m.pk)])[0]}


@api("POST")
def act(request, cid):
    c, u, p = _conv(request, cid), request.fuser, _data(request)
    do = p.get("do")
    mem = base.membership(u, c)
    if do == "read":
        at = min(_time(p["at"]), timezone.now()) if p.get("at") else timezone.now()
        if at > mem.last_read:
            base.read(u, c, at)
        return {"ok": True}
    if do == "typing":
        base.typing(u, c)
        return {"ok": True}
    if do == "mute":
        h = int(talk.num(p.get("hours") or 0, 0, 24 * 366))
        ChatMember.objects.filter(pk=mem.pk).update(muted=bool(p.get("on")) and not h)
        s = talk.seat(u, c)
        s.still = timezone.now() + datetime.timedelta(hours=h) if p.get("on") and h else None
        s.save()
    elif do == "pin":
        ChatMember.objects.filter(pk=mem.pk).update(pinned=bool(p.get("on")))
    elif do in ("aside", "wall", "clear"):
        s = talk.seat(u, c)
        if do == "aside":
            s.aside = bool(p.get("on"))
        elif do == "wall":
            s.wall = str(p.get("v") or "")[:20]
        else:
            s.cleared = timezone.now()
        s.save()
    elif do == "unread":
        last = c.messages.exclude(sender=u).exclude(kind="system").order_by("-created").first()
        if last:
            ChatMember.objects.filter(pk=mem.pk).update(last_read=last.created - datetime.timedelta(milliseconds=1))
    elif do == "vanish":
        v = int(talk.num(p.get("v") or 0, 0, 1e8))
        if v not in talk.VANISH:
            raise OpError("Choose one of the times.")
        if c.kind == "group" and not mem.is_admin:
            raise OpError("Only an admin of the group changes that.")
        r = talk.room(c)
        r.vanish = v
        r.save()
        base.system(c, f"{display_name(u)}: new messages " + ({3600: "go after an hour", 86400: "go after a day", 604800: "go after a week", 7776000: "go after 90 days"}.get(v) or "stay"))
    elif do == "seal":                                     # {v: salt and check} or {v: ""}; the word itself never comes here
        r = talk.room(c)
        r.seal = str(p.get("v") or "")[:200]
        r.save()
        base.system(c, f"{display_name(u)} " + ("set a secret word. Ask for it in person" if r.seal else "took the secret word away"))
    elif do in ("title", "about", "sign", "quiet"):
        if c.kind != "group" or not mem.is_admin:
            raise OpError("Only an admin of the group changes that.")
        r = talk.room(c)
        if do == "title":
            t = talk.words(p.get("v"), 80)
            if t and t != c.title:
                Conversation.objects.filter(pk=c.pk).update(title=t)
                base.system(c, f"{display_name(u)} named the group “{t}”")
        else:
            setattr(r, do, bool(p.get("v")) if do == "quiet" else talk.words(p.get("v"), 300 if do == "about" else 16))
            r.save()
            if do == "quiet":
                base.system(c, "Only admins write here now" if r.quiet else "Everybody writes here again")
    elif do == "add":
        base.add_members(u, c, [_user(x) for x in (p.get("users") or [])[:100]])
    elif do == "remove":
        base.remove_member(u, c, _user(p.get("user")))
    elif do == "boss":
        if c.kind != "group" or not mem.is_admin:
            raise OpError("Only an admin of the group changes that.")
        ChatMember.objects.filter(conversation=c, user=_user(p.get("user")), left_at=None).update(is_admin=bool(p.get("on")))
        if not c.members.filter(left_at=None, is_admin=True).exists():
            ChatMember.objects.filter(pk=mem.pk).update(is_admin=True)
    elif do == "leave":
        if c.kind == "group":
            base.remove_member(u, c, u)
        else:
            s = talk.seat(u, c)
            s.cleared = timezone.now()
            s.save()
            ChatMember.objects.filter(pk=mem.pk).update(left_at=timezone.now())
        line.ring([u.pk], k="m", c=str(c.pk), m="", new=False, by=u.pk)
        return {"ok": True}
    else:
        raise OpError("What?")
    line.ring(members(c.pk) if do in ("vanish", "seal", "title", "about", "sign", "quiet", "add", "remove", "boss") else [u.pk], k="m", c=str(c.pk), m="", new=False, by=u.pk)
    return {"chat": talk.chat_json(u, c)}


@api("POST")
def message(request, mid):
    m, u, p = _msg(request, mid), request.fuser, _data(request)
    do, x = p.get("do"), getattr(m, "more", None)
    if do == "react":
        base.react(u, m, p.get("sign"), free=True)
    elif do == "edit":
        if x and x.kind and not x.data.get("own"):
            raise OpError("This one can't be changed. Delete it and send another one.")
        base.edit(u, m, p.get("text"))
    elif do == "delete":
        base.delete(u, m)
        More.objects.filter(message=m).update(once_enc="", data_enc="")
    elif do == "pin":
        m.pinned = not m.pinned
        m.save(update_fields=["pinned", "updated"])
    elif do == "star":
        if not Star.objects.filter(message=m, user=u).delete()[0]:
            Star.objects.create(message=m, user=u)
    elif do == "mark":
        talk.mark(u, m, p)
    elif do == "heard":
        with transaction.atomic():
            x = More.objects.select_for_update().filter(message=m, kind="voice").first()
            if x and u.pk != m.sender_id and u.pk not in x.opened:
                x.opened = [*x.opened, u.pk]
                x.save(update_fields=["opened"])
                m.save(update_fields=["updated"])
    elif do == "forward":
        cs = [_conv(request, c) for c in (p.get("to") or [])[:20]]
        return {"n": len(talk.forward(u, m, cs))}
    elif do == "remind":
        y = Later(user=u, chat=m.conversation, message=m, at=talk.when(p.get("when"), 20), note=talk.words(p.get("note"), 200))
        y.data = {"text": talk._about(m)}
        y.save()
        return {"later": _later(y)}
    elif do == "task":
        from apps.office.models import Plan, Task
        plan = Plan.objects.filter(owner=u, name="From chat", archived=False).first() or Plan.objects.create(name="From chat", owner=u, icon="bi-chat-dots", color="#3d43c6")
        who = _user(p["who"]) if p.get("who") else u
        t = Task.objects.create(plan=plan, title=(talk.words(p.get("title"), 200) or talk._about(m))[:200], notes=m.text[:4000], created_by=u, due=_time(p["due"]).date() if p.get("due") else None)
        t.assignees.add(who)
        if who.pk != u.pk:
            plan.members.add(who)
        return {"task": str(t.pk), "url": f"/files/planner/{plan.pk}/"}
    else:
        raise OpError("What?")
    m = Message.objects.select_related(*talk.SELECT).get(pk=m.pk)
    return {"row": talk.say(u, [m])[0]}


@api("POST")
def once(request, mid):
    """Something to see once: it is handed over, and then it is gone for this person; after the last one it is gone from the box."""
    import base64

    from .models import _open
    m, u = _msg(request, mid), request.fuser
    if u.pk == m.sender_id:
        raise OpError("You sent it. Only the others can open it, once.")
    with transaction.atomic():
        x = More.objects.select_for_update().filter(message=m, kind="once").first()
        if x is None or m.deleted or not x.once_enc or u.pk in x.opened:
            raise Http404("You have seen it already.")
        raw = _open(x.once_enc)
        x.opened = [*x.opened, u.pk]
        if all(w in x.opened for w in members(m.conversation_id) if w != m.sender_id):
            x.once_enc = ""
        x.save(update_fields=["opened", "once_enc"])
        m.save(update_fields=["updated"])
    r = HttpResponse(base64.b64decode(raw), content_type=x.data.get("mime") or "image/jpeg")
    r["Cache-Control"] = "no-store"
    return r if request.GET.get("plain") else {"data": raw, "mime": x.data.get("mime")}


@api("GET")
def find(request):
    """?q= in all chats (or ?c=), ?star=1, ?kind=media|docs|links"""
    u, g = request.fuser, request.GET
    q = Message.objects.filter(conversation__in=[c.pk for c in base.mine(u)], deleted=False).exclude(kind="system").select_related("conversation", *talk.SELECT).prefetch_related("files__blob").order_by("-created")
    for s in Seat.objects.filter(user=u).exclude(cleared=None):
        q = q.exclude(conversation=s.chat_id, created__lte=s.cleared)
    if g.get("c"):
        q = q.filter(conversation=_uuid(g["c"]))
    if g.get("star"):
        q = q.filter(stars__user=u)
    if g.get("kind") in ("media", "docs"):
        f = Q(files__kind__in=("image", "video"))
        q = q.filter(f if g["kind"] == "media" else Q(files__isnull=False) & ~f).distinct()
    t, out = " ".join(g.get("q", "").lower().split()), []
    for m in q[:8000]:
        if g.get("kind") == "links" and "http" not in m.text:
            continue
        if not t or t in m.text.lower() or any(t in f.name.lower() for f in m.files.all()):
            out.append(m)
            if len(out) >= 120:
                break
    rows = talk.say(u, out)
    for r, m in zip(rows, out):
        r["c"] = str(m.conversation_id)
    return {"rows": rows}


@api("GET")
def news(request):
    since = _time(request.GET["since"]) if request.GET.get("since") else timezone.now() - datetime.timedelta(minutes=2)
    return talk.news(request.fuser, max(since, timezone.now() - datetime.timedelta(days=3)))


@api("POST")
def myself(request):
    u, p = request.fuser, _data(request)
    m = talk.me(u)
    if "about" in p:
        m.about = talk.words(p["about"], 140)
    if "doing" in p:
        m.doing, m.sign = talk.words(p["doing"], 60), str(p.get("sign") or "")[:16]
        m.until = talk.when(p["until"], 0, 60) if p.get("until") and m.doing else None
    if "photo" in p:
        m.photo = _file(request, p["photo"], "edit")[0] if p["photo"] else None
        if m.photo and m.photo.kind != "image":
            raise OpError("Choose a picture.")
    for k in ("receipts", "shown"):
        if k in p:
            setattr(m, k, bool(p[k]))
    for k in ("only", "never"):
        if k in p:
            setattr(m, k, [int(x) for x in (p[k] or [])[:500] if str(x).isdigit()])
    m.save()
    line.ring([*talk.around(u), u.pk], k="w", u=u.pk)
    return {"me": {**talk.person(u, m), "receipts": m.receipts, "shown": m.shown, "only": m.only, "never": m.never}}


@api("GET")
def people(request):
    return {"people": talk.everybody(request.fuser)}


@api("GET")
def face(request, uid):
    m = Me.objects.filter(user=uid).select_related("photo__blob").first()
    d = storage.load_thumb(m.photo.blob, "m" if request.GET.get("size") == "m" else "s") if m and m.photo_id and not m.photo.trashed_at and m.photo.blob_id else None
    if d is None:
        raise Http404("No picture.")
    r = HttpResponse(d, content_type="image/webp")
    r["Cache-Control"], r["X-Content-Type-Options"] = "private, max-age=604800", "nosniff"
    return r


# ─────────────────────────────── moments ───────────────────────────────
@api("GET", "POST")
def moments(request):
    u = request.fuser
    if request.method == "GET":
        return {"moments": talk.moments(u)}
    p, me = _data(request), talk.me(u)
    k = p.get("kind")
    if k not in ("text", "photo", "video", "voice", "ink"):
        raise OpError("What?")
    if Moment.objects.filter(user=u, ends__gt=timezone.now()).count() >= 50:
        raise OpError("That is enough for one day.")
    d, f = {"text": str(p.get("text") or "").strip()[:700], "bg": str(p.get("bg") or "")[:20]}, None
    if k == "text" and not d["text"]:
        raise OpError("Write something first.")
    if k == "ink":
        d["ink"] = talk.clean(u, None, {**(p.get("ink") or {}), "k": "ink"})[1]
    elif k != "text":
        f, _ = _file(request, p.get("file"), "edit")
        if f.owner_id != u.pk or f.kind != {"photo": "image", "video": "video", "voice": "audio"}[k] and not (k == "voice" and f.kind == "video"):
            raise OpError("Choose another file.")
        if k == "voice":
            d["peaks"] = [int(talk.num(x, 0, 99)) for x in (p.get("peaks") or [])[:64]]
            d["dur"] = round(talk.num(p.get("dur") or 0, 0, 600), 1)
    m = Moment(user=u, kind=k, file=f, ends=timezone.now() + datetime.timedelta(hours=max(1, min(int(p.get("hours") or 24), 72))), only=me.only, never=me.never)
    m.data = d
    m.save()
    line.ring([x for x in [*talk.around(u), u.pk] if talk.may_see(m, x)], k="s", u=u.pk)
    return {"moments": talk.moments(u)}


def _moment(request, mid):
    m = Moment.objects.filter(pk=_uuid(mid), ends__gt=timezone.now()).select_related("user", "file__blob__drive").first()
    if m is None or not talk.may_see(m, request.fuser.pk):
        raise Http404("That moment has passed.")
    return m


@api("POST")
def moment(request, mid):
    m, u, p = _moment(request, mid), request.fuser, _data(request)
    do = p.get("do")
    if do == "delete" and m.user_id == u.pk:
        m.delete()
        line.ring([*talk.around(u), u.pk], k="s", u=u.pk)
    elif do == "seen" and m.user_id != u.pk:
        if talk.me(u).receipts:
            Glance.objects.get_or_create(moment=m, user=u)
            line.ring([m.user_id], k="s", u=m.user_id)
    elif do in ("sign", "say") and m.user_id != u.pk:
        about = m.data.get("text") or {"photo": "📷 Photo", "video": "🎬 Video", "voice": "🎤 Voice", "ink": "✏️ Drawing"}.get(m.kind, "")
        if do == "sign":
            g = Glance.objects.get_or_create(moment=m, user=u)[0]
            g.sign = str(p.get("sign") or "")[:16]
            g.save()
            line.ring([m.user_id], k="s", u=m.user_id)
            if not g.sign:
                return {"ok": True}
        text = str(p.get("text") or "").strip() if do == "say" else g.sign
        c = base.direct(u, m.user)
        talk.send(u, c, f"{text}\n\n↩ {talk.words(about, 80)}", cid=str(p.get("cid") or "")[:40])
        return {"chat": str(c.pk)}
    else:
        raise OpError("What?")
    return {"ok": True}


@api("GET", "HEAD")
def moment_body(request, mid):
    m = _moment(request, mid)
    if m.file_id is None or m.file.trashed_at:
        raise Http404("That moment has passed.")
    if request.GET.get("small"):
        d = storage.load_thumb(m.file.blob, "m") or storage.load_thumb(m.file.blob, "s")
        if d is None:
            raise Http404("No preview yet.")
        return HttpResponse(d, content_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})
    return serve_blob(request, m.file.blob, m.file.name, m.file.mime, inline=True)


# ─────────────────────────────── calls ───────────────────────────────
@api("GET", "POST")
def calls(request):
    u = request.fuser
    if request.method == "GET":
        q = Call.objects.filter(chat__members__user=u, chat__members__left_at=None).exclude(kind="air").select_related("chat", "by").distinct()[:80]
        return {"calls": [{**talk.call_json(k), "title": base.title_for(u, k.chat), "group": k.chat.kind == "group"} for k in q]}
    p = _data(request)
    kind = p.get("kind")
    if kind not in ("voice", "video", "air"):
        raise OpError("What?")
    return {"call": talk.call_json(talk.call(u, _conv(request, p.get("c")), kind))}


@api("GET", "POST")
def call(request, kid):
    k = Call.objects.filter(pk=_uuid(kid)).select_related("chat", "by").first()
    if k is None or not base.membership(request.fuser, k.chat):
        raise Http404("That call is over.")
    if request.method == "POST":
        do = _data(request).get("do")
        k = talk.join(request.fuser, k) if do == "join" else talk.leave(request.fuser, k, no=do == "no")
    return {"call": talk.call_json(k)}


# ─────────────────────────────── what waits ───────────────────────────────
@api("POST")
def later(request, lid):
    x = Later.objects.filter(pk=_uuid(lid), user=request.fuser).first()
    if x is None:
        raise Http404("That went already.")
    p = _data(request)
    if p.get("do") == "now" and not x.message_id:
        d = x.data
        d.pop("when", None)
        Later.objects.filter(pk=x.pk).update(at=timezone.now(), done=None, note="")
        talk.minute()
    elif p.get("do") == "at":
        x.at, x.done, x.note = talk.when(p.get("when"), 20), None, ""
        x.save()
        return {"later": _later(x)}
    else:
        x.delete()
    return {"ok": True}


# ─────────────────────────────── Easy reads along, only when he is asked ───────────────────────────────
@api("POST")
def think(request):
    """{what: catchup|translate|answers|easy, c, m, text, lang} → {id}; the answer: GET think/<id>"""
    from . import mind
    u, p = request.fuser, _data(request)
    c = _conv(request, p.get("c"))
    m = _msg(request, p["m"]) if p.get("m") else None
    return {"id": mind.ask(u, c, m, str(p.get("what") or ""), str(p.get("text") or "")[:4000], talk.words(p.get("lang"), 30), p.get("since"))}


@api("GET")
def thought(request, tid):
    from . import mind
    return mind.answer(request.fuser, tid)


urlpatterns = [
    path("boot", boot), path("ticket", ticket), path("new", new), path("c/<str:cid>", one), path("c/<str:cid>/send", send), path("c/<str:cid>/do", act), path("m/<str:mid>", message), path("m/<str:mid>/once", once), path("find", find), path("news", news),
    path("me", myself), path("people", people), path("face/<int:uid>/thumb", face), path("moments", moments), path("moments/<str:mid>", moment), path("moments/<str:mid>/body", moment_body), path("calls", calls), path("calls/<str:kid>", call), path("later/<str:lid>", later), path("think", think), path("think/<str:tid>", thought),
]
