"""Share links: /f/<token>. No account needed. What a link allows (look, download, change, add files), until when, how often,
from how many devices and from which networks is checked here on every request, not only on the first page.

A password is asked first when the link has one (five wrong tries lock that link for that visitor for 15 minutes).
A link for N devices shows a button first: pressing it gives this device one of the places. Messengers that fetch a
preview of the link get a neutral page, so they never use up a place or an opening."""
import datetime
import functools
import json

from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import storage
from .api import CHUNK_MAX, _cd, serve_blob, zip_stream
from .models import File, Folder, LinkVisit, LinkVisitor, ShareLink, Upload
from .services import devices, ops, textfile
from . import trees

TRIES = 5
SITTING = datetime.timedelta(minutes=60)       # coming back within this time is the same opening
_ip = devices.ip_of


def _session_key(x):
    # tied to the password itself: when the sender changes it, everyone types the new one
    import hashlib
    return f"ehs-files-link-{x.pk}-{hashlib.sha256(x.password.encode()).hexdigest()[:10]}"


def _is_page(request, token):
    p = request.path.rstrip("/")
    return p.endswith(token) or p.endswith(("/view", "/edit"))


def log(request, x, action, detail="", visitor=None):
    LinkVisit.objects.create(link=x, visitor=visitor or getattr(request, "visitor", None), action=action, detail=detail[:200],
                             ip=devices.valid_ip(_ip(request)))


def _refuse(request, x, token, why):
    """Say no, in words the visitor understands, and tell the sender (once an hour for the same reason)."""
    titles = {"network": ("This link does not open from here", "It only works from the network the sender chose. Connect to that Wi-Fi or office network and open it again."),
              "devices": ("This link is already in use on another device", "The sender allowed only a limited number of devices, and they are taken. Open it on the device you used first, or ask the sender to free a place."),
              "copied": ("This link belongs to another device", "Ask the sender for a link of your own."),
              "blocked": ("The sender stopped this link for you", "Ask the person who sent it if you think this is a mistake."),
              "views": ("This link has been opened as often as allowed", "Ask the person who sent it for a new one.")}
    key = f"ehs:files:refused:{x.pk}:{_ip(request)}:{why}"
    if cache.add(key, 1, 3600):
        log(request, x, "refused", why)
    if _is_page(request, token):
        t, d = titles[why]
        return render(request, "files/link_refused.html", {"head": t, "text": d, "icon": "bi-shield-lock"}, status=403)
    return JsonResponse({"error": titles[why][0] + "."}, status=403)


def _visitor(request, x):
    key = devices.key_of(request)
    return LinkVisitor.objects.filter(link=x, key_hash=key).first() if key else None


def _describe(request, v):
    """What this visit says about the device; asked again only when the address or the browser changed."""
    ip, ua = devices.valid_ip(_ip(request)), request.META.get("HTTP_USER_AGENT", "")[:400]
    if v.ip != ip or not v.pk:
        v.hostname, v.mac = devices.on_the_network(ip) if ip else ("", "")
    v.ip = ip
    v.first_ip = v.first_ip or ip
    if v.user_agent != ua:
        v.user_agent = ua
        v.browser, v.os, v.kind = devices.describe(ua)


def _new_visitor(request, x, bound=False):
    key = devices.key_of(request)
    if not key:
        request.new_cookie, key = devices.new_cookie()
    v = LinkVisitor(link=x, key_hash=key, bound=bound)
    _describe(request, v)
    v, made = LinkVisitor.objects.get_or_create(link=x, key_hash=key, defaults={
        k: getattr(v, k) for k in ("ip", "first_ip", "hostname", "mac", "user_agent", "browser", "os", "kind", "bound")})
    if made and x.notify:
        from .tasks import link_opened
        transaction.on_commit(lambda: link_opened.delay(str(v.pk)))
    return v


def _take_place(request, x):
    """One of the link's device places for this device, if one is left. → LinkVisitor or None"""
    with transaction.atomic():
        x = ShareLink.objects.select_for_update().get(pk=x.pk)
        v = _visitor(request, x)
        if v and v.bound:
            return v
        if x.visitors.filter(bound=True).count() >= (x.max_devices or 0):
            return None
        if v is None:
            return _new_visitor(request, x, bound=True)
        v.bound = True
        v.save(update_fields=["bound", "updated"])
        return v


def _opened(request, x):
    """A page of the link was opened: count it, unless this device was here a moment ago. → False: no openings left"""
    v = request.visitor
    now = timezone.now()
    again = v.opens > 0 and now - v.last_at < SITTING
    if x.max_views and not again:
        if not ShareLink.objects.filter(pk=x.pk, views__lt=x.max_views).update(views=F("views") + 1, last_used=now):
            return False
    else:
        ShareLink.objects.filter(pk=x.pk).update(**({} if x.max_views else {"views": F("views") + 1}), last_used=now)
    _describe(request, v)
    v.opens, v.last_at = v.opens + (0 if again else 1), now
    v.save()
    if not again:
        log(request, x, "open")
    return True


def _gate(view):
    @functools.wraps(view)
    def wrapped(request, token, *a, **kw):
        request.new_cookie = None
        resp = _check(request, token, *a, **kw)
        if request.new_cookie:
            devices.set_cookie(request, resp, request.new_cookie)
        resp["Referrer-Policy"] = "same-origin"
        return resp

    def _check(request, token, *a, **kw):
        x = ops.link_by_token(token)
        if x is None or not x.alive:
            return render(request, "files/link_gone.html", status=404)
        ua = request.META.get("HTTP_USER_AGENT", "")
        if devices.is_bot(ua):
            return render(request, "files/link_refused.html", {"head": "A file was shared with you", "icon": "bi-file-earmark-lock",
                                                               "text": "Open this link in your browser to see it."})
        if not devices.allowed(_ip(request), x.networks):
            return _refuse(request, x, token, "network")
        if x.password and not request.session.get(_session_key(x)):
            lock = f"ehs:files:linktries:{x.pk}:{_ip(request)}"
            tries = cache.get(lock, 0)
            err = ""
            if request.method == "POST" and "password" in request.POST:
                if tries >= TRIES:
                    err = "Too many wrong tries. Wait 15 minutes."
                elif check_password(request.POST.get("password", ""), x.password):
                    request.session[_session_key(x)] = True
                    cache.delete(lock)
                    return redirect(f"/f/{token}")
                else:
                    cache.set(lock, tries + 1, 900)
                    err = "That password is not right."
                    if tries + 1 == TRIES:
                        log(request, x, "refused", "password")
            if _is_page(request, token):
                return render(request, "files/link_password.html", {"err": err, "token": token}, status=401 if err else 200)
            return JsonResponse({"error": "password needed"}, status=401)
        v = _visitor(request, x)
        if (v and v.blocked) or x.visitors.filter(blocked=True, ip=devices.valid_ip(_ip(request)), user_agent=ua[:400]).exists():
            return _refuse(request, x, token, "blocked")
        if x.max_devices:
            if v and v.bound:
                fam = devices.family(devices.describe(ua)[1])
                if v.os and fam != devices.family(v.os):         # its cookie turned up on another kind of system
                    return _refuse(request, x, token, "copied")
            elif request.method == "POST" and request.POST.get("take") == "1":
                v = _take_place(request, x)
                if v is None:
                    return _refuse(request, x, token, "devices")
                return redirect(f"/f/{token}")
            elif x.visitors.filter(bound=True).count() >= x.max_devices:
                return _refuse(request, x, token, "devices")
            elif _is_page(request, token):
                return render(request, "files/link_device.html", {"x": x, "token": token, "by": x.created_by,
                                                                  "left": x.max_devices - x.visitors.filter(bound=True).count()})
            else:
                return JsonResponse({"error": "Open the link's page first."}, status=403)
        elif v is None and _is_page(request, token):
            v = _new_visitor(request, x)
        request.visitor = v
        if _is_page(request, token) and request.method == "GET":
            if not _opened(request, x):
                return _refuse(request, x, token, "views")
        elif x.max_views:
            if v is None or v.opens == 0 or timezone.now() - v.last_at > SITTING:
                return _refuse(request, x, token, "views")
            if timezone.now() - v.last_at > datetime.timedelta(minutes=2):       # still watching: the same sitting
                LinkVisitor.objects.filter(pk=v.pk).update(last_at=timezone.now())
        return view(request, x, *a, **kw)
    return wrapped


def _who(request):
    v = getattr(request, "visitor", None)
    return (v.name or v.hostname or v.ip or "a visitor") if v else "a visitor"


def _base(request, x):
    ctx = {"x": x, "token": x.token, "by": x.created_by, "visitor": getattr(request, "visitor", None)}
    if x.watermark:
        ctx["mark"] = " · ".join(t for t in (x.recipient, _ip(request), timezone.localtime().strftime("%d %b %Y %H:%M")) if t)
    return ctx


def _in_link(x, folder):
    """Is `folder` inside the shared folder?"""
    from .access import chain
    return x.folder_id and any(f.pk == x.folder_id for f in chain(folder))


def _editor(x, f):
    """The page that changes this file: "text", "office", or "" when only a new version can be sent."""
    if not x.allow_edit:
        return ""
    from apps.knock.hooks import locked
    from apps.office.store import EXT_KIND
    if locked(f):
        return ""
    if f.name.rsplit(".", 1)[-1].lower() in EXT_KIND:
        return "office"
    return "text" if textfile.editable(f) else ""


@_gate
def page(request, x):
    ctx = _base(request, x)
    if x.file_id:
        ctx.update(_file_ctx(x, x.file))
        return render(request, "files/link_file.html", ctx)
    d = x.folder
    sub = request.GET.get("in")
    if sub:
        cand = Folder.objects.filter(pk=sub, trashed_at=None).first() if len(sub) in (32, 36) else None
        if cand and _in_link(x, cand):
            d = cand
    crumbs = []
    c = d
    while c is not None:
        crumbs.insert(0, c)
        if c.pk == x.folder_id:
            break
        c = c.parent
    from . import peek as pk
    files = list(d.files.filter(trashed_at=None).select_related("blob").order_by("name"))
    for f in files:                                      # shown on its own page rather than downloaded
        f.viewable = f.kind in ("image", "video", "audio", "pdf") or pk.can_peek(f.name, f.kind)
        f.icon = ICONS.get(f.kind, "bi-file-earmark")
        f.editor = _editor(x, f)
    ctx.update({"d": d, "crumbs": crumbs, "folders": d.children.filter(trashed_at=None).order_by("name"),
                "files": files, "chunk": CHUNK_MAX})
    return render(request, "files/link_folder.html", ctx)


def _link_file(x, fid):
    if x.file_id:
        if str(x.file_id) != str(fid):
            raise Http404()
        return x.file
    f = File.objects.filter(pk=fid, trashed_at=None).select_related("blob", "folder").first() if len(str(fid)) in (32, 36) else None
    if f is None or not _in_link(x, f.folder):
        raise Http404()
    return f


ICONS = {"pdf": "bi-file-earmark-pdf", "image": "bi-file-earmark-image", "video": "bi-file-earmark-play",
         "audio": "bi-file-earmark-music", "doc": "bi-file-earmark-word", "sheet": "bi-file-earmark-excel",
         "slides": "bi-file-earmark-ppt", "archive": "bi-file-earmark-zip", "design": "bi-palette2", "code": "bi-file-earmark-code"}


def _file_ctx(x, f):
    """What the file's page shows: the file, and for a PDF what EasySign knows about it."""
    from . import peek as pk
    ctx = {"f": f, "peekable": pk.can_peek(f.name, f.kind), "icon": ICONS.get(f.kind, "bi-file-earmark"), "editor": _editor(x, f),
           "chunk": CHUNK_MAX}
    if f.kind == "pdf":
        try:
            from apps.easysign.service import seal_for_blob
            ctx["seal"] = seal_for_blob(f.blob)
        except Exception:                                # noqa: BLE001 — EasySign has nothing to say
            ctx["seal"] = None
    return ctx


@_gate
def view(request, x, fid):
    """One file of a shared folder, on its own page (a PDF, a document, a photo… shown, not downloaded)."""
    f = _link_file(x, fid)
    log(request, x, "view", f.name)
    return render(request, "files/link_file.html", {**_base(request, x), "in_folder": bool(x.folder_id), **_file_ctx(x, f)})


@_gate
def peek(request, x, fid):
    from . import peek as pk
    f = _link_file(x, fid)
    return JsonResponse(pk.peek(f.blob, f.name, f.kind))


def _downloaded(request, x, name):
    ShareLink.objects.filter(pk=x.pk).update(downloads=F("downloads") + 1, last_used=timezone.now())
    if request.visitor:
        LinkVisitor.objects.filter(pk=request.visitor.pk).update(downloads=F("downloads") + 1)
    log(request, x, "download", name)


@_gate
def content(request, x, fid):
    inline = request.GET.get("inline") == "1"
    if not x.allow_download and (not inline or request.headers.get("Sec-Fetch-Dest") == "document"):
        raise Http404()                                  # shown inside the page only, not opened on its own to save it
    f = _link_file(x, fid)
    if not inline and request.META.get("HTTP_RANGE", "bytes=0-").startswith("bytes=0-"):
        _downloaded(request, x, f.name)
        ops.event(None, "download", f, bytes_=f.size, via="link")
    return serve_blob(request, f.blob, f.name, f.mime, inline)


@_gate
def clip(request, x, fid, cid):
    """A film or sound that plays in a shared design (only what the saved design plays)."""
    from apps.office.films import clip_of
    f = _link_file(x, fid)
    c = clip_of(f, cid) if f.kind == "design" else None
    if c is None or not x.allow_download and request.headers.get("Sec-Fetch-Dest") == "document":
        raise Http404()
    return serve_blob(request, c.blob, c.name, c.mime, True)


@_gate
def thumb(request, x, fid):
    from django.http import HttpResponse
    f = _link_file(x, fid)
    data = storage.load_thumb(f.blob, "m" if request.GET.get("size") == "m" else "s")
    if not data:
        raise Http404()
    r = HttpResponse(data, content_type="image/webp")
    r["Cache-Control"] = "private, max-age=86400"
    return r


@_gate
def zipped(request, x):
    from django.http import StreamingHttpResponse
    if not x.folder_id or not x.allow_download:
        raise Http404()
    entries = []

    def walk(d, prefix, depth=0):
        if depth > 20:
            return
        for f in d.files.filter(trashed_at=None).select_related("blob"):
            entries.append((prefix + f.name, f))
        for s in d.children.filter(trashed_at=None):
            walk(s, f"{prefix}{s.name}/", depth + 1)
    walk(x.folder, "")
    _downloaded(request, x, f"{x.folder.name}.zip")
    ops.event(None, "download", folder=x.folder, bytes_=sum(f.size for _, f in entries), via="link")
    r = StreamingHttpResponse(zip_stream(entries), content_type="application/zip")
    r["Content-Disposition"] = _cd(f"{x.folder.name}.zip", False)
    return r


@_gate
def hello(request, x):
    """The page tells what every website can see (screen, time zone, language), and the visitor may give a name."""
    v = request.visitor
    if request.method != "POST" or v is None:
        raise Http404()
    p = _json(request)
    if "name" in p:
        v.name = " ".join(str(p["name"] or "").split())[:60]
    info = {k: str(p[k])[:60] for k in ("model", "screen", "tz", "lang", "cores", "touch") if p.get(k)}
    v.info = {**v.info, **info}
    v.save(update_fields=["name", "info", "updated"])
    return JsonResponse({"ok": True})


def _json(request):
    try:
        p = json.loads(request.body or b"{}")
    except ValueError:
        return {}
    return p if isinstance(p, dict) else {}


@_gate
def edit(request, x, fid):
    f = _link_file(x, fid)
    how = _editor(x, f)
    if not how:
        raise Http404()
    if how == "office":
        from apps.office.guest import page as office_page
        return office_page(request, x, f, _base(request, x))
    try:
        text, _ = textfile.read(f)
    except ops.OpError as e:
        return render(request, "files/link_refused.html", {"head": "This file cannot be changed here", "text": str(e), "icon": "bi-file-earmark-x"})
    return render(request, "files/link_text.html", {**_base(request, x), "f": f, "boot": {
        "text": text, "rev": f.version_no, "url": f"/f/{x.token}/{f.pk}/save", "back": f"/f/{x.token}" + (f"/{f.pk}/view" if x.folder_id else "")}})


@_gate
def save(request, x, fid):
    f = _link_file(x, fid)
    how = _editor(x, f)
    if not how or request.method not in ("POST",) + (("GET",) if how == "office" else ()):
        raise Http404()
    who = _who(request)
    if how == "office":
        from apps.office.guest import api as office_api
        r, saved = office_api(request, x, f, f"by link: {who}")
        if saved:
            _edited(request, x, f)
        return r
    p = _json(request)
    if p.get("rev") is None:
        return JsonResponse({"error": "Reload the page."}, status=400)
    try:
        f = textfile.save(f, x.created_by, str(p.get("text") or ""), p["rev"], note=f"by link: {who}", via="link")
    except textfile.Changed as e:
        return JsonResponse({"error": str(e)}, status=409)
    except (ops.OpError, storage.StorageError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    _edited(request, x, f)
    return JsonResponse({"ok": True, "rev": f.version_no})


def _edited(request, x, f):
    if cache.add(f"ehs:files:edited:{x.pk}:{f.pk}:{getattr(request.visitor, 'pk', _ip(request))}", 1, 600):   # one line per sitting
        log(request, x, "edit", f.name)


@csrf_exempt
@_gate
def drop(request, x):
    """A visitor drops a file into a shared folder ("file request"), or sends a new version of a file the link lets them
    change (?replace=<file>). Same resumable protocol as the app."""
    replace = None
    if request.GET.get("replace"):
        replace = _link_file(x, request.GET["replace"])
        if not x.allow_edit:
            raise Http404()
    elif request.GET.get("step") == "new" and not (x.folder_id and x.allow_upload):
        raise Http404()
    if not (x.allow_edit or x.allow_upload):
        raise Http404()
    try:
        if request.method == "POST" and request.GET.get("step") == "new":
            p = _json(request)
            who = (p.get("from") or "").strip()[:40]
            name = replace.name if replace else ops.clean_name(p.get("name"), "file name")
            into = replace.folder if replace else x.folder
            if p.get("path") and not replace:                    # a whole folder: it stays one
                into, who = trees.for_link(x, p.get("batch"), p["path"], ops.clean_name(who, "name") if who else ""), ""
            if who and not replace:
                name = f"{who} - {name}"
            owner = x.created_by
            up = ops.start_upload(owner, into, name, p.get("size") or 0, mime=p.get("mime") or "",
                                  via="link", link=x, replace=replace)
            cache.set(f"ehs:files:drop:{up.pk}", _ip(request), 86400)
            if up.size == 0:
                ops.finish_upload(up)
            return JsonResponse({"id": str(up.pk), "chunk": CHUNK_MAX, "received": 0})
        uid = request.GET.get("id", "")
        up = Upload.objects.filter(pk=uid, link=x).select_related("drive", "folder", "replace").first() if len(uid) in (32, 36) else None
        if up is None or cache.get(f"ehs:files:drop:{up.pk}") != _ip(request):
            raise Http404()
        if request.method == "PUT":
            n = int(request.META.get("CONTENT_LENGTH") or 0)
            if n > CHUNK_MAX:
                return JsonResponse({"error": "chunk too big"}, status=400)
            ops.write_chunk(up, int(request.GET.get("offset") or 0), request, n)
            return JsonResponse({"received": up.received})
        if request.method == "POST" and request.GET.get("step") == "finish":
            f = ops.finish_upload(up)
            log(request, x, "edit" if up.replace_id else "upload", f.name)
            return JsonResponse({"ok": True, "name": f.name})
        if request.method == "GET":
            return JsonResponse({"received": up.received})
    except (ops.OpError, storage.StorageError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    raise Http404()


urlpatterns = [
    path("<str:token>", page),
    path("<str:token>/", page),
    path("<str:token>/zip", zipped),
    path("<str:token>/drop", drop),
    path("<str:token>/hello", hello),
    path("<str:token>/<str:fid>/content", content),
    path("<str:token>/<str:fid>/clip/<str:cid>", clip),
    path("<str:token>/<str:fid>/thumb", thumb),
    path("<str:token>/<str:fid>/view", view),
    path("<str:token>/<str:fid>/peek", peek),
    path("<str:token>/<str:fid>/edit", edit),
    path("<str:token>/<str:fid>/save", save),
]
