"""Share links: /f/<token>. No account needed. A password is asked first when the link has one (five wrong tries
lock that link for that visitor for 15 minutes). Folder links can let visitors drop files in ("file request")."""
import functools

from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import storage
from .api import CHUNK_MAX, _cd, serve_blob, zip_stream
from .models import File, Folder, ShareLink, Upload
from .services import ops

TRIES = 5


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _session_key(x):
    return f"ehs-files-link-{x.pk}"


def _gate(view):
    @functools.wraps(view)
    def wrapped(request, token, *a, **kw):
        x = ops.link_by_token(token)
        if x is None or not x.alive:
            return render(request, "files/link_gone.html", status=404)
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
                    return wrapped(request, token, *a, **kw) if request.method == "GET" else _redirect(token)
                else:
                    cache.set(lock, tries + 1, 900)
                    err = "That password is not right."
            if request.path.rstrip("/").endswith(token) or request.path.endswith("/view"):
                return render(request, "files/link_password.html", {"err": err, "token": token}, status=401 if err else 200)
            return JsonResponse({"error": "password needed"}, status=401)
        return view(request, x, *a, **kw)
    return wrapped


def _redirect(token):
    from django.shortcuts import redirect
    return redirect(f"/f/{token}")


def _in_link(x, folder):
    """Is `folder` inside the shared folder?"""
    from .access import chain
    return x.folder_id and any(f.pk == x.folder_id for f in chain(folder))


@_gate
def page(request, x):
    ShareLink.objects.filter(pk=x.pk).update(views=F("views") + 1, last_used=timezone.now())
    ctx = {"x": x, "token": x.token, "by": x.created_by}
    if x.file_id:
        ctx.update(_file_ctx(x.file))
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
         "slides": "bi-file-earmark-ppt", "archive": "bi-file-earmark-zip", "code": "bi-file-earmark-code"}


def _file_ctx(f):
    """What the file's page shows: the file, and for a PDF what EasySign knows about it."""
    from . import peek as pk
    ctx = {"f": f, "peekable": pk.can_peek(f.name, f.kind), "icon": ICONS.get(f.kind, "bi-file-earmark")}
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
    ctx = {"x": x, "token": x.token, "by": x.created_by, "in_folder": True, **_file_ctx(f)}
    return render(request, "files/link_file.html", ctx)


@_gate
def peek(request, x, fid):
    from . import peek as pk
    f = _link_file(x, fid)
    return JsonResponse(pk.peek(f.blob, f.name, f.kind))


@_gate
def content(request, x, fid):
    if not x.allow_download and request.GET.get("inline") != "1":
        raise Http404()
    f = _link_file(x, fid)
    if not request.META.get("HTTP_RANGE") and request.GET.get("inline") != "1":
        ShareLink.objects.filter(pk=x.pk).update(downloads=F("downloads") + 1, last_used=timezone.now())
        ops.event(None, "download", f, bytes_=f.size, via="link")
    return serve_blob(request, f.blob, f.name, f.mime, request.GET.get("inline") == "1")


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
    ShareLink.objects.filter(pk=x.pk).update(downloads=F("downloads") + 1, last_used=timezone.now())
    ops.event(None, "download", folder=x.folder, bytes_=sum(f.size for _, f in entries), via="link")
    r = StreamingHttpResponse(zip_stream(entries), content_type="application/zip")
    r["Content-Disposition"] = _cd(f"{x.folder.name}.zip", False)
    return r


@csrf_exempt
@_gate
def drop(request, x):
    """A visitor drops a file into a shared folder ("file request"). Same resumable protocol as the app."""
    import json
    if not (x.folder_id and x.allow_upload):
        raise Http404()
    if request.method == "POST" and request.GET.get("step") == "new":
        p = json.loads(request.body or b"{}")
        who = (p.get("from") or "").strip()[:40]
        name = ops.clean_name(p.get("name"), "file name")
        if who:
            name = f"{who} - {name}"
        owner = x.created_by
        up = ops.start_upload(owner, x.folder, name, p.get("size") or 0, mime=p.get("mime") or "", via="link", link=x)
        cache.set(f"ehs:files:drop:{up.pk}", _ip(request), 86400)
        if up.size == 0:
            ops.finish_upload(up)
        return JsonResponse({"id": str(up.pk), "chunk": CHUNK_MAX, "received": 0})
    uid = request.GET.get("id", "")
    up = Upload.objects.filter(pk=uid, link=x).select_related("drive", "folder").first() if len(uid) in (32, 36) else None
    if up is None or cache.get(f"ehs:files:drop:{up.pk}") != _ip(request):
        raise Http404()
    try:
        if request.method == "PUT":
            n = int(request.META.get("CONTENT_LENGTH") or 0)
            if n > CHUNK_MAX:
                return JsonResponse({"error": "chunk too big"}, status=400)
            ops.write_chunk(up, int(request.GET.get("offset") or 0), request, n)
            return JsonResponse({"received": up.received})
        if request.method == "POST" and request.GET.get("step") == "finish":
            f = ops.finish_upload(up)
            return JsonResponse({"ok": True, "name": f.name})
        if request.method == "GET":
            return JsonResponse({"received": up.received})
    except ops.OpError as e:
        return JsonResponse({"error": str(e)}, status=400)
    raise Http404()


urlpatterns = [
    path("<str:token>", page),
    path("<str:token>/", page),
    path("<str:token>/zip", zipped),
    path("<str:token>/drop", drop),
    path("<str:token>/<str:fid>/content", content),
    path("<str:token>/<str:fid>/thumb", thumb),
    path("<str:token>/<str:fid>/view", view),
    path("<str:token>/<str:fid>/peek", peek),
]
