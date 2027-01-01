"""/api/v1/pocket/… what EHS Photos and EHS Files ask the box for. Files themselves go through /api/v1/files/."""
import datetime
import hashlib
import re

from django.core import signing
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.middleware.csrf import get_token
from django.urls import path
from django.utils import timezone

from apps.files import access, storage
from apps.files.access import can, display_name, file_level
from apps.files.api import Denied, _data, _file, _person, _public_base, _user, _uuid, api
from apps.files.models import BackupSet, File, FileAccess, FolderAccess, ShareLink
from apps.files.services import backup as bk
from apps.files.services import ops
from apps.files.services.ops import OpError

from . import looks
from .protect import protect
from .models import Album, AlbumItem, Aside, Look, Mine

PAGE = 3000
STAR, SMALL, THUMB = 1, 2, 4


def mine(u):
    return Mine.objects.get_or_create(user=u)[0]


def _ids(v, most=2000):
    if not isinstance(v, list) or len(v) > most:
        raise OpError("That was not complete.")
    return [_uuid(x) for x in v]


# ─────────────────────────────── who and where ───────────────────────────────
@api("GET")
def hello(request):
    """Everything the apps want to know at their start."""
    from apps.core import desktop
    u = request.fuser
    me, i = mine(u), desktop.identity()
    _cfg, ai = looks.engine()
    m = access.member(u)
    return {"csrf": get_token(request), "user": _person(u), "box": {k: i[k] for k in ("name", "aid", "version", "fp")}, "root": str(access.personal_root(u).pk), "quota": access.quota_bytes(u),
            "used": access.used_bytes(u), "backup": m is None or m.can_backup, "links": m is None or m.can_share_links, "words": me.words, "ai": ai, "pin": bool(me.pin), "outside": bool(getattr(request, "outside", False))}


# ─────────────────────────────── photos ───────────────────────────────
def own(u):
    """The photos and videos of this person: their own, in their own folders."""
    ids = ops.folder_tree_ids(access.personal_root(u))
    return File.objects.filter(owner=u, folder__in=ids, trashed_at=None, kind__in=("image", "video")).exclude(aside__user=u)


def rows(files, stars):
    """Short rows: thousands of photos in one answer."""
    out = []
    for f in files:
        k = getattr(f, "look", None)
        e = (f.meta or {}).get("exif") or {}
        t = f.taken_at or f.created
        b = f.blob
        flags = (STAR if f.pk in stars else 0) | (SMALL if k and k.small and b and k.small == b.sha256 else 0) | (THUMB if b and b.preview == "yes" else 0)
        out.append([str(f.pk), int(t.timestamp()), f.width or 0, f.height or 0, 1 if f.kind == "video" else 0, round(f.duration or 0, 1), flags, f.size, f.name, f.folder.name,
                    k.place if k else "", " ".join(str(e.get(x) or "") for x in ("make", "model")).strip(), k.color if k else "", k.words if k else "", k.dhash if k else "",
                    k.sharp if k and k.sharp is not None else -1, k.light if k and k.light is not None else -1, [e["lat"], e["lng"]] if "lat" in e and "lng" in e else 0, f.version_no])
    return out


def _stars(u):
    return set(u.files_starred.filter(kind__in=("image", "video")).values_list("pk", flat=True))


LIST = ("folder", "blob", "look")


@api("GET")
def photos(request):
    """The whole timeline, kept on the phone: first everything in pages (?from=), then only what changed (?after=)."""
    u, now = request.fuser, timezone.now()
    q = own(u)
    out = {"till": (now - datetime.timedelta(seconds=3)).isoformat(), "n": q.count()}
    stars = _stars(u)
    after = request.GET.get("after")
    if after:
        try:
            t = datetime.datetime.fromisoformat(after)
            t = t if timezone.is_aware(t) else timezone.make_aware(t)
        except ValueError:
            raise OpError("That was not complete.") from None
        got = list(q.filter(Q(updated__gt=t) | Q(look__updated__gt=t)).select_related(*LIST).order_by("pk")[:PAGE + 1])
        if len(got) > PAGE:
            return {**out, "again": True}
        gone = File.objects.filter(owner=u, trashed_at__gt=t).values_list("pk", flat=True)
        aside = Aside.objects.filter(user=u).values_list("file_id", flat=True)
        return {**out, "rows": rows(got, stars), "gone": [str(x) for x in gone] + [str(x) for x in aside], "stars": [str(x) for x in stars]}
    if request.GET.get("from"):
        q = q.filter(pk__gt=_uuid(request.GET["from"]))
    got = list(q.select_related(*LIST).order_by("pk")[:PAGE + 1])
    return {**out, "rows": rows(got[:PAGE], stars), "next": str(got[PAGE - 1].pk) if len(got) > PAGE else ""}


@api("POST")
def mark(request):
    """{ids, star: bool} or {ids, aside: bool, pass} """
    u, p = request.fuser, _data(request)
    files = list(File.objects.filter(pk__in=_ids(p.get("ids")), owner=u))
    if "star" in p:
        for f in files:
            (f.starred_by.add if p["star"] else f.starred_by.remove)(u)
    elif "aside" in p:
        if p["aside"]:
            if not mine(u).pin:
                raise OpError("Choose a PIN first.")
            Aside.objects.bulk_create([Aside(user=u, file=f) for f in files], ignore_conflicts=True)
            AlbumItem.objects.filter(file__in=files, album__owner=u).delete()
        else:
            _open(u, p.get("pass"))
            Aside.objects.filter(user=u, file__in=files).delete()
    for f in files:
        Look.objects.update_or_create(file=f, defaults={})
    return {"ok": True, "n": len(files)}


def _open(u, ticket):
    try:
        if signing.loads(str(ticket or ""), salt="pocket.aside", max_age=900) == [u.pk, mine(u).pin[-12:]]:
            return
    except signing.BadSignature:
        pass
    raise Denied("Type your PIN again.")


@api("POST")
def pin(request):
    """{pin} opens what is out of sight for a quarter of an hour; {new, pin} sets another one. Five wrong ones wait."""
    u, p = request.fuser, _data(request)
    with transaction.atomic():
        me = Mine.objects.select_for_update().get(pk=mine(u).pk)
        if me.pin:
            if me.wait and me.wait > timezone.now():
                raise OpError("Too many wrong PINs. Wait ten minutes.")
            if not check_password(str(p.get("pin") or ""), me.pin):
                me.tries += 1
                if me.tries >= 5:
                    me.tries, me.wait = 0, timezone.now() + datetime.timedelta(minutes=10)
                me.save()
                wrong = True
            else:
                wrong = False
        else:
            wrong = False
        if not wrong:
            if p.get("new") is not None:
                if not re.fullmatch(r"\d{4,12}", str(p["new"])):
                    raise OpError("A PIN has 4 to 12 digits.")
                me.pin = make_password(str(p["new"]))
            elif not me.pin:
                raise OpError("Choose a PIN first.")
            me.tries, me.wait = 0, None
            me.save()
    if wrong:
        raise OpError("That is not the PIN.")
    return {"pass": signing.dumps([u.pk, me.pin[-12:]], salt="pocket.aside")}


@api("POST")
def aside(request):
    u = request.fuser
    _open(u, _data(request).get("pass"))
    q = File.objects.filter(aside__user=u, trashed_at=None).select_related(*LIST).order_by("-taken_at")
    return {"rows": rows(q[:5000], _stars(u))}


@api("POST")
def words(request):
    me = mine(request.fuser)
    me.words = bool(_data(request).get("on"))
    me.save()
    if not me.words and _data(request).get("forget"):
        Look.objects.filter(file__owner=request.fuser).update(words="", told=None, updated=timezone.now())
    return {"words": me.words}


# ─────────────────────────────── from the phone ───────────────────────────────
@api("POST")
def phone(request):
    """This phone's place for its photos: made once, found again after the app was installed anew."""
    u, p = request.fuser, _data(request)
    m = access.member(u)
    if m is not None and not m.can_backup:
        raise Denied("Backup is turned off for you.")
    name = ops.clean_name(str(p.get("name") or "Phone"), "phone name")[:60]
    ref = f"pocket:{str(p.get('device') or '')[:64]}"
    bs = BackupSet.objects.filter(user=u, source_ref=ref).select_related("folder").first()
    if bs is None or bs.folder.trashed_at:
        top = ops.ensure_path(access.personal_root(u), f"Photos/{name}", u)
        if bs is None:
            bs = bk.create(u, name, top, source="photos" if "photos" in dict(BackupSet._meta.get_field("source").choices) else "folder", source_ref=ref)
            BackupSet.objects.filter(pk=bs.pk).update(device_name=name)
        else:
            bs.folder = top
            bs.save(update_fields=["folder", "updated"])
    return {"backup": bk.backup_json(bs)}


@api("POST")
def known(request):
    """Photos the box has already, by their content: {backup, items: [{key, sha, size, mtime}]} → {key: file id}. Nothing is sent twice."""
    u, p = request.fuser, _data(request)
    bs = BackupSet.objects.filter(pk=_uuid(p.get("backup")), user=u).first()
    if bs is None:
        raise Http404("That backup is gone.")
    items = {}
    for i in (p.get("items") or [])[:500]:
        if isinstance(i, dict) and re.fullmatch(r"[0-9a-f]{64}", str(i.get("sha") or "")) and i.get("key"):
            items.setdefault(i["sha"], []).append(i)
    out = {}
    for f in File.objects.filter(owner=u, trashed_at=None, folder__space="personal", blob__sha256__in=list(items)).select_related("blob").order_by("created"):
        for i in items.get(f.blob.sha256, ()):
            if i["key"] not in out and int(i.get("size") or 0) == f.size:
                out[i["key"]] = str(f.pk)
                bk.record_entry(bs, str(i["key"]), f, f.size, int(i.get("mtime") or 0))
    return {"have": out}


@api("POST")
def small(request):
    """This file is only the small copy a phone sent over mobile data."""
    f, _ = _file(request, _data(request).get("file"), "edit")
    Look.objects.update_or_create(file=f, defaults={"small": f.blob.sha256})
    return {"ok": True}


@api("POST")
def sure(request):
    """Before a photo leaves the phone: the box reads its own copy once more from the disk, and counts it. {items: [[id, sha, size]]} → the ids that are
    really here, byte for byte."""
    items = _data(request).get("items")
    if not isinstance(items, list) or len(items) > 60:
        raise OpError("That was not complete.")
    want = {_uuid(i[0]): (str(i[1]), int(i[2])) for i in items if isinstance(i, list) and len(i) == 3}
    ok = []
    for f in File.objects.filter(pk__in=list(want), owner=request.fuser, trashed_at=None).select_related("blob", "blob__drive", "folder"):
        sha, size = want[str(f.pk)]
        if f.size != size or f.blob.sha256 != sha or any(d.trashed_at for d in access.chain(f.folder)):
            continue
        h, n = hashlib.sha256(), 0
        try:
            with storage.open_blob(f.blob) as r:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    h.update(b)
                    n += len(b)
        except Exception:                                     # noqa: BLE001 — a disk that is gone, a broken file: then the phone keeps its own
            continue
        if n == size and h.hexdigest() == sha:
            ok.append(str(f.pk))
    return {"sure": ok}


# ─────────────────────────────── albums ───────────────────────────────
def _album(request, aid, need=""):
    a = Album.objects.filter(pk=_uuid(aid)).select_related("owner", "folder", "link", "cover").first()
    u = request.fuser
    if a is None or not (a.owner_id == u.pk or a.people.filter(pk=u.pk).exists()):
        raise Http404("That album is gone.")
    if need == "owner" and a.owner_id != u.pk:
        raise Denied("Only who made the album can do that.")
    return a


def _inside(a, u):
    """The files of an album that this person may open."""
    q = Q(in_albums__album=a)
    if a.folder_id:
        q |= Q(folder_id=a.folder_id)
    return File.objects.filter(q, trashed_at=None, kind__in=("image", "video")).filter(Q(owner=u) | Q(access__user=u) | Q(folder__owner=u) | Q(folder__access__user=u)).distinct()


def album_json(a, request, full=False):
    u = request.fuser
    q = _inside(a, u).select_related(*LIST).order_by("taken_at", "created")
    c = a.cover if a.cover_id and not a.cover.trashed_at else q.last()
    out = {"id": str(a.pk), "title": a.title, "n": q.count(), "cover": str(c.pk) if c else "", "mine": a.owner_id == u.pk, "owner": display_name(a.owner), "people": [_person(x) for x in a.people.all()], "at": a.updated.isoformat(),
           "folder": str(a.folder_id or ""), "party": ""}
    if a.link_id and a.link.alive and a.owner_id == u.pk:
        out["party"] = f"{_public_base(request)}/f/{a.link.token}"
        out["link"] = str(a.link_id)
    if full:
        out["rows"] = rows(q[:5000], _stars(u))
    return out


def _give(a, item, people):
    """Who is in the album may look at its photos: only at them, and only while they are in it."""
    gave = set(item.gave)
    if not can(file_level(item.by or a.owner, item.file), "edit"):
        return                                                # somebody else's photo, kept here to look at: not theirs to give on
    for w in people:
        if w.pk != item.file.owner_id and not file_level(w, item.file):
            FileAccess.objects.get_or_create(file=item.file, user=w, defaults={"level": "view", "by": a.owner})
            gave.add(w.pk)
    if gave != set(item.gave):
        item.gave = sorted(gave)
        item.save(update_fields=["gave"])


def _take(item, uids=None):
    who = [x for x in item.gave if uids is None or x in uids]
    for uid in who:
        other = any(uid in o.gave for o in AlbumItem.objects.filter(file=item.file).exclude(pk=item.pk))
        if not other:
            FileAccess.objects.filter(file=item.file, user_id=uid, level="view").delete()
    item.gave = [x for x in item.gave if x not in who]


def _place(a):
    if a.folder_id and not a.folder.trashed_at:
        return a.folder
    a.folder = ops.make_folder(ops.ensure_path(access.personal_root(a.owner), "Photos/Albums", a.owner), a.title, a.owner)
    a.save(update_fields=["folder", "updated"])
    for w in a.people.all():
        FolderAccess.objects.update_or_create(folder=a.folder, user=w, defaults={"level": "edit", "by": a.owner})
    return a.folder


@api("GET", "POST")
def albums(request):
    u = request.fuser
    if request.method == "POST":
        p = _data(request)
        a = Album.objects.create(title=ops.clean_name(str(p.get("title") or ""), "album name")[:80], owner=u)
        _add(a, request, p.get("ids") or [])
        return {"album": album_json(a, request, True)}
    q = Album.objects.filter(Q(owner=u) | Q(people=u)).distinct().select_related("owner", "link", "cover")
    return {"albums": [album_json(a, request) for a in q[:400]]}


def _add(a, request, ids):
    u, n = request.fuser, 0
    people = [*a.people.all()] + ([a.owner] if a.owner_id != u.pk else [])
    for f in File.objects.filter(pk__in=_ids(ids), trashed_at=None, kind__in=("image", "video")).exclude(aside__user=u).select_related("folder"):
        if not can(file_level(u, f), "edit" if people else "view"):
            continue                                          # somebody else's photo: theirs to give on
        it, new = AlbumItem.objects.get_or_create(album=a, file=f, defaults={"by": u})
        _give(a, it, people)
        n += new
    a.save(update_fields=["updated"])
    return n


@api("GET", "POST")
def album(request, aid):
    a = _album(request, aid)
    u = request.fuser
    if request.method == "GET":
        return {"album": album_json(a, request, True)}
    p = _data(request)
    act = p.get("do")
    if act == "add":
        _add(a, request, p.get("ids"))
    elif act == "place":                                      # new photos straight into the album
        return {"folder": str(_place(a).pk)}
    elif act == "remove":
        for it in a.items.filter(file__in=_ids(p.get("ids"))).select_related("file"):
            if a.owner_id == u.pk or it.by_id == u.pk or it.file.owner_id == u.pk:
                _take(it)
                it.delete()
        if a.folder_id and a.owner_id == u.pk:
            for f in File.objects.filter(folder=a.folder, pk__in=_ids(p.get("ids")), trashed_at=None):
                ops.trash_file(f, u)
    elif act == "leave" and a.owner_id != u.pk:
        _people(a, [x for x in a.people.all() if x.pk != u.pk])
        return {"ok": True}
    else:
        a = _album(request, aid, "owner")
        if act == "name":
            a.title = ops.clean_name(str(p.get("title") or ""), "album name")[:80]
        elif act == "cover":
            a.cover = _inside(a, u).filter(pk=_uuid(p.get("id"))).first()
        elif act == "people":
            who = [_user(x) for x in (p.get("people") or [])[:100]]
            if any(not access.can_use(w) for w in who):
                raise OpError("Somebody in the list cannot use the file server.")
            _people(a, [w for w in who if w.pk != u.pk])
        elif act == "party":
            _party(a, request, p)
        elif act == "delete":
            _people(a, [])
            if a.link_id:
                ShareLink.objects.filter(pk=a.link_id).update(revoked=True)
            a.delete()                                        # the photos stay where they are
            return {"ok": True}
        else:
            raise OpError("What?")
        a.save()
    a.refresh_from_db()
    return {"album": album_json(a, request, True)}


def _people(a, who):
    had, now = {x.pk for x in a.people.all()}, {x.pk for x in who}
    a.people.set(who)
    for it in a.items.select_related("file", "file__folder"):
        if had - now:
            _take(it, had - now)
            it.save(update_fields=["gave"])
        _give(a, it, who)
    if a.folder_id:
        FolderAccess.objects.filter(folder=a.folder, user_id__in=had - now).delete()
        for w in who:
            FolderAccess.objects.update_or_create(folder=a.folder, user=w, defaults={"level": "edit", "by": a.owner})


def _party(a, request, p):
    """A link for guests: they put their photos into the album from their own phones, without an app or an account."""
    u = request.fuser
    m = access.member(u)
    if a.link_id:
        ShareLink.objects.filter(pk=a.link_id).update(revoked=True)
        a.link = None
    if p.get("on"):
        if m is not None and not m.can_share_links:
            raise Denied("You are not allowed to make share links.")
        a.link = ops.make_link(u, None, _place(a), days=max(1, min(int(p.get("days") or 2), 30)), allow_upload=True, allow_download=bool(p.get("see", True)), label=f"Guests: {a.title}"[:80])


# ─────────────────────────────── signing and deciding ───────────────────────────────
@api("GET")
def desk(request):
    """What waits for this person: signatures and decisions."""
    from apps.easysign import service
    from apps.flows import views as fl
    u = request.fuser
    from apps.flows import engine
    from apps.flows.models import Case
    todo = fl.my_steps(u)
    cases = {str(c.pk): c for c in Case.objects.filter(pk__in={s["case"] for s in todo}).select_related("version")}
    for s in todo:                                            # the card says what it is about, before anybody opens it
        c = cases.get(s["case"])
        said = [(q.get("title"), engine.show(q, c.data.get(q["id"]))) for q in c.version.fields if q["type"] not in ("file", "signature") and c.data.get(q["id"]) not in (None, "", [], {})] if c else []
        s["facts"] = [[str(a)[:80], str(b)[:160]] for a, b in said[:4]]
        s["flags"] = [str(f.get("text"))[:200] for f in (c.flags if c else [])][:2]
    in_flow = {s.get("sign") for s in todo}
    _shared, wait = service.for_me(u)
    sign = [{"token": s.token, "title": s.envelope.title, "from": s.envelope.sender_name, "ref": s.envelope.ref, "pages": len(s.envelope.pages), "at": s.envelope.sent_at.isoformat() if s.envelope.sent_at else "",
             "until": s.envelope.expires_at.isoformat() if s.envelope.expires_at else ""} for s in wait[:60] if f"/f/sign/{s.token}/" not in in_flow]
    from apps.easysign.models import Envelope
    sent = [{"id": str(e.pk), "title": e.title, "ref": e.ref, "status": e.status, "word": e.get_status_display(), "at": e.updated.isoformat(), "signers": [{"name": x.name, "status": x.status} for x in e.signers.all()]}
            for e in Envelope.objects.filter(sender=u).exclude(status="draft").prefetch_related("signers").order_by("-updated")[:40]]
    return {"todo": todo, "sign": sign, "sent": sent}


@api("GET")
def paper(request, token):
    """One document to sign, for the person who must sign it."""
    from apps.easysign import public, service
    s = service.signer_by_token(token)
    if s is None or s.user_id != request.fuser.pk:
        raise Http404("That document is gone, or it is not for you.")
    state, said = service.state_for(s)
    if state == "open":
        service.viewed(s, public._ip(request), public._ua(request))
    env = s.envelope
    step = env.flow_steps.select_related("case").first()
    return {"title": env.title, "from": env.sender_name, "message": env.message, "ref": env.ref, "pages": env.pages, "state": state, "said": said, "consent": service.CONSENT, "name": s.name, "code": bool(s.code_hash), "pdf": f"/f/sign/{token}/pdf/",
            "case": str(step.case_id) if step else "", "fields": [{"id": str(f.pk), "kind": f.kind, "page": f.page, "x": f.x, "y": f.y, "w": f.w, "h": f.h, "label": f.label, "required": f.required} for f in s.fields.all()]}


@api("POST")
def sign(request):
    """Sign a PDF of the file server oneself ({file, fields, signature, …}), or ask others ({file, people, fields, order, message})."""
    from apps.easysign import public, service
    from apps.easysign.pdf import PdfProblem
    u, p = request.fuser, _data(request)
    f, _ = _file(request, p.get("file"))
    if not f.name.lower().endswith(".pdf"):
        raise OpError("Only a PDF can be signed. Make it a PDF first.")
    env = None
    try:
        env = service.from_file(u, f)
        own_ = not p.get("people")
        people = [{"key": "1", "name": display_name(u), "user": u.pk}] if own_ else [{k: x.get(k) for k in ("key", "name", "email", "phone", "user")} for x in p["people"] if isinstance(x, dict)]
        fields = [{**x, "signer": "1"} if own_ else x for x in (p.get("fields") or []) if isinstance(x, dict)]
        service.prepare(env, {"title": p.get("title") or env.title, "message": p.get("message"), "order": p.get("order"), "signers": people, "fields": fields})
        service.send(env, _public_base(request), u)
        if own_:
            s = env.signers.get()
            env = service.sign(s, {"consent": p.get("consent"), "signature": p.get("signature"), "initials": p.get("initials"), "how": p.get("how"), "name": display_name(u), "values": {}}, public._ip(request), public._ua(request))
    except (service.SignError, PdfProblem) as e:
        if env is not None and env.status in ("draft", "sent"):
            if env.status == "sent":
                service.void(env, u, "It was not finished")
            else:
                service.drop(env)
        raise OpError(str(e)) from None
    env.refresh_from_db()
    signed = env.final_file
    return {"id": str(env.pk), "ref": env.ref, "status": env.status, "file": ops.file_json(signed, u, "manage") if signed else None,
            "links": [{"name": s.name, "phone": s.phone, "user": s.user_id, "url": service.link(s)} for s in env.signers.all()] if not own_ else []}


urlpatterns = [
    path("hello", hello), path("photos", photos), path("mark", mark), path("pin", pin), path("aside", aside), path("words", words), path("phone", phone), path("known", known), path("small", small), path("sure", sure),
    path("albums", albums), path("albums/<str:aid>", album), path("desk", desk), path("paper/<str:token>", paper), path("sign", sign), path("protect", protect),
]
