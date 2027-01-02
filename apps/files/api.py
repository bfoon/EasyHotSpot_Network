"""
File server API — /api/v1/files/…  One API for the web portal (signed-in session + CSRF) and the phone app
(through its private tunnel: "Authorization: Link <token>", only valid from that phone's tunnel address).

Uploads are resumable: POST uploads → PUT uploads/<id>?offset=N (raw bytes, up to 32 MiB a chunk, in order) →
POST uploads/<id>/finish.  GET uploads/<id> says how much the box already has, so a dropped connection carries on
where it stopped.  Downloads honour Range, so videos stream and big downloads resume.
"""
import datetime
import functools
import json
import re
import zipfile

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit

from . import access, media, storage
from .access import can, display_name, file_level, folder_level
from .models import (BackupSet, ChatMember, Conversation, Drive, File, FileAccess, FileEvent, FilesSettings,
                     FileVersion, Folder, FolderAccess, Member, Message, ShareLink, Upload, KINDS)
from .services import backup as bk
from .services import chat
from .services import ops
from .services.ops import OpError, file_json, folder_json

SAFE = ("GET", "HEAD", "OPTIONS")
CHUNK_MAX = 32 * 1024 * 1024      # big chunks: fewer round trips through the tunnel
BIG_FINISH = 768 * 1024 * 1024
U = get_user_model()


class Denied(Exception):
    pass


# ------------------------------------------------------------------ plumbing
def _authenticate(request):
    h = request.META.get("HTTP_AUTHORIZATION", "")
    if h.startswith("Link "):
        from rest_framework import exceptions
        from apps.link.auth import LinkTokenAuthentication
        try:
            res = LinkTokenAuthentication().authenticate(request)
        except exceptions.AuthenticationFailed as e:
            return None, str(e.detail)
        if not res:
            return None, "Sign in first."
        request.link_device = res[1]
        request.via = "app"
        return res[0], None
    if h.startswith("Token "):
        from rest_framework.authtoken.models import Token
        t = Token.objects.select_related("user").filter(key=h[6:].strip()).first()
        if t and t.user.is_active:
            request.via = "api"
            return t.user, None
        return None, "Unknown API token."
    u = getattr(request, "user", None)
    if u is not None and u.is_authenticated:
        if request.method not in SAFE:
            from django.middleware.csrf import CsrfViewMiddleware
            reason = CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {})
            if reason is not None:
                return None, "The page is out of date — reload it (security check failed)."
        request.via = "web"
        return u, None
    return None, "Sign in first."


def api(*methods, admin=False, public_ok=False):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            if request.method not in methods:
                return JsonResponse({"error": "method not allowed"}, status=405)
            user, err = _authenticate(request)
            if user is None:
                return JsonResponse({"error": err}, status=401)
            request.fuser = user
            if not access.can_use(user):
                return JsonResponse({"error": "You do not have access to the file server. Ask an administrator."},
                                    status=403)
            if admin and not access.is_admin(user):
                return JsonResponse({"error": "Only an administrator can do that."}, status=403)
            if request.method not in ("GET", "HEAD"):
                try:
                    ops.guard(user)
                except ops.Frozen as e:                  # the ransomware shield: writes wait for an admin
                    return JsonResponse({"error": str(e), "frozen": True}, status=423)
            try:
                out = fn(request, *a, **kw)
            except OpError as e:
                return JsonResponse({"error": str(e)}, status=400)
            except storage.StorageError as e:
                return JsonResponse({"error": str(e)}, status=503)
            except (Denied, PermissionDenied) as e:
                return JsonResponse({"error": str(e) or "You are not allowed to do that."}, status=403)
            except Http404 as e:
                return JsonResponse({"error": str(e) or "Not found (or not shared with you)."}, status=404)
            if isinstance(out, (HttpResponse, StreamingHttpResponse)):
                return out
            return JsonResponse(out, safe=False)
        return view
    return deco


def _data(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise OpError("Bad JSON.") from None
    return request.POST


def _via(request):
    return getattr(request, "via", "web")


def _uuid(v):
    if not re.match(r"^[0-9a-fA-F-]{32,36}$", str(v or "")):
        raise Http404("Not found.")
    return str(v)


def _folder(request, fid, need="view"):
    d = Folder.objects.filter(pk=_uuid(fid)).select_related("parent", "drive", "owner").first()
    if d is None:
        raise Http404("That folder is gone (or not shared with you).")
    lv = folder_level(request.fuser, d)
    if not lv:
        raise Http404("That folder is gone (or not shared with you).")
    if not can(lv, need):
        raise Denied(f"You can only {'view' if lv == 'view' else 'edit'} this folder.")
    return d, lv


def _file(request, fid, need="view"):
    f = File.objects.filter(pk=_uuid(fid)).select_related("folder", "blob", "blob__drive", "owner").first()
    if f is None:
        raise Http404("That file is gone (or not shared with you).")
    lv = file_level(request.fuser, f)
    if not lv:
        raise Http404("That file is gone (or not shared with you).")
    if not can(lv, need):
        raise Denied("You can only view this file.")
    return f, lv


def _user(uid):
    u = U.objects.filter(pk=uid, is_active=True).first() if str(uid).isdigit() else None
    if u is None:
        raise OpError("Unknown person.")
    return u


def _person(u):
    m = Member.objects.filter(user=u).first()
    return {"id": u.pk, "name": display_name(u), "username": u.username, "title": m.title if m else "",
            "admin": access.is_admin(u)}


# ------------------------------------------------------------------ me & navigation
@api("GET")
def me(request):
    u = request.fuser
    s = FilesSettings.get()
    root = access.personal_root(u)
    m = access.member(u)
    q = access.quota_bytes(u)
    return {"user": _person(u), "admin": access.is_admin(u), "root": folder_json(root, "manage"),
            "teams": [folder_json(t, folder_level(u, t)) for t in access.team_roots(u)],
            "quota": q, "used": access.used_bytes(u), "chat": access.can_chat(u),
            "links": s.links_enabled and (m is None or m.can_share_links),
            "backup": m is None or m.can_backup, "chunk": CHUNK_MAX, "max_file": s.max_file_gb * 1024 ** 3,
            "unread": chat.unread_total(u) if access.can_chat(u) else 0,
            "reactions": chat.REACTIONS, "kinds": dict(KINDS), "via": _via(request)}


def _sorted_files(qs, sort):
    key = {"name": "name", "-name": "-name", "updated": "updated", "-updated": "-updated", "size": "size",
           "-size": "-size", "kind": "kind", "taken": "taken_at"}.get(sort, "name")
    return qs.order_by(key, "name")


@api("GET")
def folder(request, fid):
    d, lv = _folder(request, fid)
    sort = request.GET.get("sort", "name")
    offset = max(0, int(request.GET.get("offset") or 0))
    limit = max(1, min(int(request.GET.get("limit") or 500), 2000))
    subs = d.children.filter(trashed_at=None).order_by("name")
    files = _sorted_files(d.files.filter(trashed_at=None).select_related("blob", "owner"), sort)
    total = files.count()
    u = request.fuser
    starred = set(u.files_starred.filter(folder=d).values_list("pk", flat=True))
    out_files = []
    for f in files[offset:offset + limit]:
        j = file_json(f, None, lv)
        j["starred"] = f.pk in starred
        out_files.append(j)
    return {"folder": folder_json(d, lv), "crumbs": ops.breadcrumbs(d) if lv else [],
            "folders": [folder_json(x, lv, counts=True) for x in subs] if offset == 0 else [],
            "files": out_files, "total": total, "more": offset + limit < total,
            "shared": [{"user": _person(a.user), "level": a.level} for a in d.access.select_related("user")]
            if can(lv, "manage") else []}


@api("POST")
def folder_new(request):
    p = _data(request)
    parent, _ = _folder(request, p.get("parent"), "edit")
    d = ops.make_folder(parent, p.get("name"), request.fuser, color=p.get("color") or "")
    ops.event(request.fuser, "folder", folder=d, via=_via(request))
    return {"folder": folder_json(d, "manage")}


@api("POST")
def folder_action(request, fid):
    p = _data(request)
    act = p.get("action")
    u = request.fuser
    if act == "restore":
        d = Folder.objects.filter(pk=_uuid(fid)).exclude(trashed_at=None).first()
        if d is None or d.trashed_by_id != u.pk and not access.is_admin(u):
            raise Http404()
        ops.restore_folder(d)
        return {"ok": True}
    d, lv = _folder(request, fid, "edit")
    if act == "rename":
        ops.rename_folder(d, p.get("name"))
    elif act == "trash":
        if access.top(d).space == "chat":
            raise Denied()
        ops.trash_folder(d, u)
        ops.event(u, "trash", folder=d, via=_via(request))
    elif act == "move":
        dest, _ = _folder(request, p.get("to"), "edit")
        if access.top(dest).space == "chat" or access.top(d).space == "chat":
            raise Denied("Chat folders cannot be moved.")
        ops.move_folder(d, dest)
    elif act == "copy":
        dest, _ = _folder(request, p.get("to"), "edit")
        nd = ops.copy_folder(d, dest, u)
        return {"folder": folder_json(nd, "manage")}
    elif act == "style":
        d.color, d.description = (p.get("color") or "")[:9], (p.get("description") or "")[:300]
        d.save(update_fields=["color", "description", "updated"])
    elif act == "drive":
        if not access.is_admin(u):
            raise Denied("Only an administrator can choose drives.")
        drv = Drive.objects.filter(pk=_uuid(p.get("drive")), status="ok").first()
        if not drv:
            raise OpError("Choose a working drive.")
        from .tasks import move_folder
        move_folder.delay(str(d.pk), str(drv.pk))
        audit(request, "files.folder_drive", d, drive=drv.name)
        return {"ok": True, "message": f"Moving the files to {drv.name} in the background."}
    else:
        raise OpError("Unknown action.")
    return {"ok": True, "folder": folder_json(d, lv)}


@api("GET", "POST")
def folder_access(request, fid):
    d, lv = _folder(request, fid, "manage")
    if request.method == "POST":
        p = _data(request)
        who = _user(p.get("user"))
        level = p.get("level")
        if d.parent_id is None and d.space == "personal" and who.pk == d.owner_id:
            raise OpError("That is their own folder.")
        if level in ("", "none", None):
            FolderAccess.objects.filter(folder=d, user=who).delete()
        elif level in ("view", "edit", "manage"):
            if not access.can_use(who):
                raise OpError(f"{display_name(who)} cannot use the file server yet (People › add them).")
            FolderAccess.objects.update_or_create(folder=d, user=who, defaults={"level": level, "by": request.fuser})
            ops.event(request.fuser, "share", folder=d, via=_via(request), name=f"{d.name} → {display_name(who)}")
        else:
            raise OpError("Choose view, edit or manage.")
    return {"access": [{"user": _person(a.user), "level": a.level} for a in d.access.select_related("user")],
            "owner": _person(d.owner) if d.owner_id else None}


@api("GET")
def tree(request):
    """Folders for the "Move to…" picker: your folders and team folders, two levels deep at a time."""
    u = request.fuser
    pid = request.GET.get("parent")
    if pid:
        d, lv = _folder(request, pid)
        kids = d.children.filter(trashed_at=None).order_by("name")
        return {"folders": [dict(folder_json(k, lv), has=k.children.filter(trashed_at=None).exists()) for k in kids]}
    roots = [access.personal_root(u)] + list(access.team_roots(u))
    sf, _ = access.shared_with(u)
    roots += [f for f in sf if can(folder_level(u, f), "edit")]
    return {"folders": [dict(folder_json(r, folder_level(u, r)), has=r.children.filter(trashed_at=None).exists())
                        for r in roots]}


# ------------------------------------------------------------------ files
@api("GET")
def file_detail(request, fid):
    f, lv = _file(request, fid)
    j = file_json(f, request.fuser, lv)
    j["versions"] = [{"id": str(v.pk), "no": v.no, "size": v.size, "at": v.created.isoformat(),
                      "by": display_name(v.by) if v.by_id else "", "note": v.note}
                     for v in f.versions.select_related("by")]
    j["path"] = ops.breadcrumbs(f.folder)
    j["meta"] = f.meta
    j["downloads"] = f.downloads
    j["drive"] = f.blob.drive.name if f.blob_id else ""
    j["can_change"] = access.can_change_file(request.fuser, f, lv)
    if can(lv, "edit") and access.top(f.folder).space != "chat":
        j["shared_with"] = [{"user": _person(a.user), "level": a.level} for a in f.access.select_related("user")]
        j["links"] = [_link_json(x) for x in f.links.filter(revoked=False)]
    return j


@api("POST")
def file_action(request, fid):
    p = _data(request)
    act = p.get("action")
    u = request.fuser
    if act in ("restore", "purge"):
        f = File.objects.filter(pk=_uuid(fid)).exclude(trashed_at=None).first()
        if f is None or (f.trashed_by_id != u.pk and not access.is_admin(u)):
            raise Http404()
        if act == "restore":
            ops.restore_file(f)
        else:
            ops.purge_file(f)
        return {"ok": True}
    if act in ("star", "unstar", "save", "copy", "opened"):
        f, lv = _file(request, fid)
        if act == "star":
            f.starred_by.add(u)
        elif act == "unstar":
            f.starred_by.remove(u)
        elif act == "opened":
            File.objects.filter(pk=f.pk).update(opened_at=timezone.now())
        else:                                   # copy / save (e.g. a chat attachment into my folders)
            dest, _ = _folder(request, p.get("to") or access.personal_root(u).pk, "edit")
            nf = ops.copy_file(f, dest, u, name=p.get("name"))
            ops.event(u, "save", nf, via=_via(request))
            return {"file": file_json(nf, u, "manage")}
        return {"ok": True}
    f, lv = _file(request, fid, "edit")
    if not access.can_change_file(u, f, lv):
        raise Denied("Only the person who sent it can change this file.")
    if act == "rename":
        ops.rename_file(f, p.get("name") or "")
    elif act == "describe":
        f.description = (p.get("description") or "")[:500]
        f.save(update_fields=["description", "updated"])
    elif act == "move":
        dest, _ = _folder(request, p.get("to"), "edit")
        if access.top(dest).space == "chat":
            raise Denied("Files cannot be moved into a chat.")
        ops.move_file(f, dest)
    elif act == "trash":
        ops.trash_file(f, u)
        ops.event(u, "trash", f, via=_via(request))
    elif act == "restore_version":
        v = FileVersion.objects.filter(file=f, pk=_uuid(p.get("version"))).select_related("blob").first()
        if not v:
            raise Http404()
        ops.restore_version(f, v, u)
    elif act == "share":
        who = _user(p.get("user"))
        level = p.get("level")
        if level in ("", "none", None):
            FileAccess.objects.filter(file=f, user=who).delete()
        else:
            if not access.can_use(who):
                raise OpError(f"{display_name(who)} cannot use the file server yet.")
            FileAccess.objects.update_or_create(file=f, user=who, defaults={"level": "edit" if level == "edit" else "view",
                                                                          "by": u})
            ops.event(u, "share", f, via=_via(request), name=f"{f.name} → {display_name(who)}")
    else:
        raise OpError("Unknown action.")
    f.refresh_from_db()
    return {"ok": True, "file": file_json(f, u, lv)}


@api("POST")
def bulk(request):
    """Many at once: {action: move|copy|trash|star, files:[ids], folders:[ids], to:folder}."""
    p = _data(request)
    act, u = p.get("action"), request.fuser
    dest = _folder(request, p.get("to"), "edit")[0] if act in ("move", "copy") else None
    if dest is not None and access.top(dest).space == "chat":
        raise Denied("Not into a chat.")
    done, errors = 0, []
    for fid in (p.get("files") or [])[:1000]:
        try:
            f, lv = _file(request, fid, "view" if act in ("copy", "star") else "edit")
            if act == "move":
                if not access.can_change_file(u, f, lv):
                    raise Denied()
                ops.move_file(f, dest)
            elif act == "copy":
                ops.copy_file(f, dest, u)
            elif act == "trash":
                if not access.can_change_file(u, f, lv):
                    raise Denied()
                ops.trash_file(f, u)
                ops.event(u, "trash", f, via=_via(request))
            elif act == "star":
                f.starred_by.add(u)
            done += 1
        except (OpError, Denied, Http404, PermissionDenied) as e:
            errors.append(str(e) or "not allowed")
    for did in (p.get("folders") or [])[:200]:
        try:
            d, _ = _folder(request, did, "view" if act == "copy" else "edit")
            if access.top(d).space == "chat":
                raise Denied()
            if act == "move":
                ops.move_folder(d, dest)
            elif act == "copy":
                ops.copy_folder(d, dest, u)
            elif act == "trash":
                ops.trash_folder(d, u)
            done += 1
        except (OpError, Denied, Http404, PermissionDenied) as e:
            errors.append(str(e) or "not allowed")
    return {"done": done, "errors": errors[:10]}


# ------------------------------------------------------------------ content
def _range(header, size):
    m = re.match(r"^bytes=(\d*)-(\d*)$", (header or "").strip())
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    if m.group(1) == "":
        n = int(m.group(2))
        return max(0, size - n), size - 1
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else size - 1
    if a >= size or b < a:
        return "bad"
    return a, min(b, size - 1)


def _cd(name, inline):
    from urllib.parse import quote
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", name)[:150] or "file"
    return f'{"inline" if inline else "attachment"}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'


def serve_blob(request, blob, name, mime, inline=False):
    if (blob.meta or {}).get("malware"):                 # a weekly scan found a virus in it: Shield holds it
        return JsonResponse({"error": f"{name} is held by Shield: it contains {blob.meta['malware'].get('sig', 'a virus')}. "
                             "An administrator can release it if this is a false alarm."}, status=451)
    size = blob.size
    r = _range(request.META.get("HTTP_RANGE"), size)
    if r == "bad":
        resp = HttpResponse(status=416)
        resp["Content-Range"] = f"bytes */{size}"
        return resp
    etag = f'"{blob.sha256[:32]}"'
    if request.META.get("HTTP_IF_NONE_MATCH") == etag and not r:
        return HttpResponse(status=304)
    start, end = r if r else (0, size - 1)
    reader = storage.open_blob(blob)
    reader.seek(start)

    def gen(left=end - start + 1):
        try:
            while left > 0:
                b = reader.read(min(256 * 1024, left))
                if not b:
                    break
                left -= len(b)
                yield b
        finally:
            reader.close()
    inline = inline and media.inline_ok(mime)
    resp = StreamingHttpResponse(gen(), status=206 if r else 200,
                                 content_type=(mime if inline else "application/octet-stream") or "application/octet-stream")
    resp["Content-Length"] = str(max(0, end - start + 1)) if size else "0"
    if r:
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
    resp["Accept-Ranges"] = "bytes"
    resp["ETag"] = etag
    resp["Content-Disposition"] = _cd(name, inline)
    resp["X-Content-Type-Options"] = "nosniff"
    if not (inline and mime == "application/pdf"):     # the browser's PDF viewer does not run in a sandbox
        resp["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'"
    resp["Cache-Control"] = "private, max-age=3600"
    resp["X-Accel-Buffering"] = "no"
    return resp


@api("GET", "HEAD")
def content(request, fid, vid=None):
    f, lv = _file(request, fid)
    blob, name = f.blob, f.name
    if vid:
        v = FileVersion.objects.filter(file=f, pk=_uuid(vid)).select_related("blob").first()
        if not v:
            raise Http404()
        blob = v.blob
        stem, dot, ext = f.name.rpartition(".")
        name = f"{stem} (v{v.no}).{ext}" if dot else f"{f.name} (v{v.no})"
    inline = request.GET.get("inline") == "1"
    if not request.META.get("HTTP_RANGE") or request.META.get("HTTP_RANGE", "").startswith("bytes=0-"):
        if not inline or f.kind not in ("image", "video", "audio", "pdf"):          # looking is not downloading
            File.objects.filter(pk=f.pk).update(downloads=F("downloads") + 1)
            ops.event(request.fuser, "download", f, bytes_=f.size, via=_via(request))
    return serve_blob(request, blob, name, f.mime, inline)


@api("GET")
def peek(request, fid):
    """What is inside a document, spreadsheet, presentation, text file or archive — for the viewer (peek.py)."""
    from . import peek as pk
    f, _ = _file(request, fid)
    return JsonResponse(pk.peek(f.blob, f.name, f.kind))


@api("GET")
def thumb(request, fid):
    f, _ = _file(request, fid)
    size = "m" if request.GET.get("size") == "m" else "s"
    data = storage.load_thumb(f.blob, size) or (storage.load_thumb(f.blob, "s") if size == "m" else None)
    if data is None:
        if not f.blob.preview:
            from .tasks import make_previews
            make_previews.delay(str(f.blob_id))
        raise Http404("No preview yet.")
    resp = HttpResponse(data, content_type="image/webp")
    resp["Cache-Control"] = "private, max-age=604800"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


class _Sink:
    def __init__(self):
        self.buf, self.pos = bytearray(), 0

    def write(self, b):
        self.buf += b
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self):
        b = bytes(self.buf)
        self.buf.clear()
        return b


def zip_stream(entries):
    """entries: [(path inside the zip, File)] → a streamed .zip (no temp file, any size)."""
    sink = _Sink()
    z = zipfile.ZipFile(sink, "w", allowZip64=True)
    for path, f in entries:
        if (f.blob.meta or {}).get("malware"):           # held by Shield: left out of the zip
            continue
        packed = f.kind in ("image", "video", "audio", "archive")
        zi = zipfile.ZipInfo(path, date_time=timezone.localtime(f.updated).timetuple()[:6])
        zi.compress_type = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
        try:
            with storage.open_blob(f.blob) as r, z.open(zi, "w", force_zip64=True) as w:
                while True:
                    b = r.read(1024 * 1024)
                    if not b:
                        break
                    w.write(b)
                    if len(sink.buf) > 1024 * 1024:
                        yield sink.take()
        except storage.StorageError:
            continue
        yield sink.take()
    z.close()
    yield sink.take()


def _walk(request, d, prefix, out, depth=0):
    if depth > 40:
        return
    for f in d.files.filter(trashed_at=None).select_related("blob"):
        out.append((f"{prefix}{f.name}", f))
    for sub in d.children.filter(trashed_at=None):
        _walk(request, sub, f"{prefix}{sub.name}/", out, depth + 1)


@api("GET")
def zip_download(request):
    entries = []
    for fid in request.GET.getlist("file")[:2000]:
        f, _ = _file(request, fid)
        entries.append((f.name, f))
    names = [request.GET.get("name") or ""]
    for did in request.GET.getlist("folder")[:50]:
        d, _ = _folder(request, did)
        names.append(d.name)
        _walk(request, d, f"{d.name}/", entries)
    if not entries:
        raise OpError("Nothing to download.")
    seen, uniq = set(), []
    for p, f in entries:
        q, i = p, 2
        while q.lower() in seen:
            stem, dot, ext = p.rpartition(".")
            q = f"{stem} ({i}).{ext}" if dot else f"{p} ({i})"
            i += 1
        seen.add(q.lower())
        uniq.append((q, f))
    ops.event(request.fuser, "download", name=f"{len(uniq)} files (zip)", bytes_=sum(f.size for _, f in uniq),
              via=_via(request))
    title = next((n for n in names if n), "files")
    resp = StreamingHttpResponse(zip_stream(uniq), content_type="application/zip")
    resp["Content-Disposition"] = _cd(f"{title}.zip", False)
    resp["X-Accel-Buffering"] = "no"
    return resp


# ------------------------------------------------------------------ uploads
def _upload_json(up):
    return {"id": str(up.id), "name": up.name, "size": up.size, "received": up.received, "state": up.state,
            "error": up.error, "chunk": CHUNK_MAX,
            "file": file_json(up.result, None, "manage") if up.result_id else None}


def _mtime(v):
    """When the file was last changed on the device: seconds or milliseconds → datetime or None"""
    try:
        return datetime.datetime.fromtimestamp(int(v) / (1000 if int(v) > 1e11 else 1), tz=datetime.timezone.utc) if v else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@api("POST")
def upload_new(request):
    p = _data(request)
    u = request.fuser
    replace = None
    bs = None
    if p.get("backup"):                         # phone backup: the set says where (no folder sent)
        member = access.member(u)
        if member is not None and not member.can_backup:
            raise Denied("Backup is turned off for you.")
        bs = BackupSet.objects.filter(pk=_uuid(p["backup"]), user=u).select_related("folder").first()
        if bs is None:
            raise Http404("That backup is gone — set it up again in the app.")
        device = getattr(request, "link_device", None)
        if device is not None and bs.device_id != device.pk:
            raise Denied("This backup belongs to another device.")
        if bs.folder.trashed_at or not can(folder_level(u, bs.folder), "edit"):
            raise Denied("The backup's server folder was deleted or is no longer yours to add to. Choose another.")
        d = bk.target_folder(bs, p.get("rel") or "", u)
    elif p.get("replace"):
        replace, _ = _file(request, p["replace"], "edit")
        if p.get("was") and replace.blob and str(p["was"]) != replace.blob.sha256:      # the desktop app worked on an older content
            return JsonResponse({"error": "Somebody changed this file meanwhile.", "conflict": True}, status=409)
        d = replace.folder
    else:
        d, _ = _folder(request, p.get("folder"), "edit")
    mtime = _mtime(p.get("mtime"))
    up = ops.start_upload(u, d, p.get("name"), p.get("size") or 0, mime=p.get("mime") or "", sha256=p.get("sha256") or "",
                          replace=replace, via=_via(request) if not bs else "backup", backup=bs,
                          backup_key=p.get("key") or "", mtime=mtime)
    if up.size == 0:
        f = ops.finish_upload(up)
        return {"upload": _upload_json(up), "file": file_json(f, u, "manage")}
    return {"upload": _upload_json(up)}


def _my_upload(request, uid):
    up = Upload.objects.filter(pk=_uuid(uid), user=request.fuser).select_related("drive", "folder", "result").first()
    if up is None:
        raise Http404("That upload is gone (abandoned uploads are cleared after 2 days).")
    return up


@api("GET", "PUT", "DELETE")
def upload_one(request, uid):
    up = _my_upload(request, uid)
    if request.method == "GET":
        return {"upload": _upload_json(up)}
    if request.method == "DELETE":
        ops.cancel_upload(up)
        return {"ok": True}
    length = int(request.META.get("CONTENT_LENGTH") or 0)
    if length > CHUNK_MAX:
        raise OpError(f"Send at most {CHUNK_MAX // (1024 * 1024)} MiB per chunk.")
    offset = int(request.GET.get("offset") or 0)
    ops.write_chunk(up, offset, request, length)
    return {"received": up.received}


@api("POST")
def upload_finish(request, uid):
    up = _my_upload(request, uid)
    if up.state == "done":
        return {"upload": _upload_json(up), "file": file_json(up.result, request.fuser, "manage") if up.result_id else None}
    if up.state == "processing":
        return {"upload": _upload_json(up)}
    if up.size > BIG_FINISH:
        from django.conf import settings
        if not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            if up.received != up.size:
                raise OpError(f"The file is not complete yet ({up.received} of {up.size} bytes).")
            Upload.objects.filter(pk=up.pk).update(state="processing")
            from .tasks import finish_upload
            finish_upload.delay(str(up.pk))
            up.state = "processing"
            return {"upload": _upload_json(up)}
    f = ops.finish_upload(up)
    return {"upload": _upload_json(up), "file": file_json(f, request.fuser, "manage")}


# ------------------------------------------------------------------ views across folders
def _list(request, qs, limit=300):
    u = request.fuser
    starred = set(u.files_starred.values_list("pk", flat=True))
    out = []
    for f in qs[:limit]:
        j = file_json(f, None, None)
        j["starred"] = f.pk in starred
        j["folder_name"] = f.folder.name
        out.append(j)
    return out


@api("GET")
def recent(request):
    qs = access.visible_files(request.fuser).select_related("blob", "owner", "folder").order_by("-updated")
    return {"files": _list(request, qs, 100)}


@api("GET")
def starred(request):
    qs = request.fuser.files_starred.filter(trashed_at=None).select_related("blob", "owner", "folder")
    return {"files": _list(request, qs, 500)}


@api("GET")
def shared(request):
    u = request.fuser
    folders, files = access.shared_with(u)
    by_me = Folder.objects.filter(owner=u, access__isnull=False, trashed_at=None).distinct()
    files_by_me = File.objects.filter(owner=u, access__isnull=False, trashed_at=None).distinct().select_related("blob", "folder")
    return {"folders": [dict(folder_json(d, folder_level(u, d)), owner=display_name(d.owner)) for d in folders],
            "files": _list(request, files.select_related("blob", "owner")),
            "by_me": {"folders": [folder_json(d, "manage") for d in by_me], "files": _list(request, files_by_me)}}


@api("GET")
def photos(request):
    u = request.fuser
    qs = access.visible_files(u, include_chat=request.GET.get("chat") == "1").filter(kind__in=("image", "video")) \
        .annotate(when=Coalesce("taken_at", "created")).select_related("blob", "owner", "folder")
    before = request.GET.get("before")
    if before:
        try:
            qs = qs.filter(when__lt=datetime.datetime.fromisoformat(before))
        except ValueError:
            pass
    rows = list(qs.order_by("-when")[:240])
    out = _list(request, rows, 240)
    for j, f in zip(out, rows):
        j["when"] = f.when.isoformat()
    return {"files": out, "next": out[-1]["when"] if len(out) == 240 else None}


@api("GET")
def search(request):
    folders, files = ops.search(request.fuser, request.GET.get("q", "").strip()[:100], request.GET.get("kind", ""))
    u = request.fuser
    return {"folders": [dict(folder_json(d, folder_level(u, d)), path=" › ".join(c["name"] for c in ops.breadcrumbs(d)))
                        for d in folders],
            "files": _list(request, files)}


@api("GET", "POST")
def trash(request):
    u = request.fuser
    folders, files = ops.trash_for(u)
    if request.method == "POST":
        if _data(request).get("action") != "empty":
            raise OpError("Unknown action.")
        n = 0
        for d in folders:
            ops.purge_folder(d)
            n += 1
        for f in files:
            if File.objects.filter(pk=f.pk).exists():
                ops.purge_file(f)
                n += 1
        return {"deleted": n}
    days = FilesSettings.get().trash_days
    return {"days": days, "folders": [folder_json(d) for d in folders],
            "files": [dict(file_json(f), folder_name=f.folder.name) for f in files.select_related("blob")]}


@api("GET")
def people(request):
    q = request.GET.get("q", "").strip()[:60]
    return {"people": [_person(x) for x in access.people(request.fuser, q)[:200]]}


# ------------------------------------------------------------------ share links
def _link_json(x):
    return {"id": str(x.pk), "token": x.token, "url": f"/f/{x.token}", "file": str(x.file_id) if x.file_id else None,
            "folder": str(x.folder_id) if x.folder_id else None, "name": (x.file or x.folder).name if (x.file or x.folder) else "",
            "password": bool(x.password), "expires": x.expires_at.isoformat() if x.expires_at else None,
            "max_downloads": x.max_downloads, "downloads": x.downloads, "views": x.views, "upload": x.allow_upload,
            "download": x.allow_download, "alive": x.alive, "created": x.created.isoformat(), "edit": x.allow_edit,
            "mode": "edit" if x.allow_edit else "download" if x.allow_download else "view", "max_views": x.max_views,
            "max_devices": x.max_devices, "networks": x.networks, "watermark": x.watermark, "notify": x.notify,
            "label": x.label, "note": x.note, "recipient": x.recipient,
            "last": x.last_used.isoformat() if x.last_used else None, "devices": x.visitors.count(),
            "kind": x.file.kind if x.file_id else "folder"}


def _public_base(request):
    """Where people outside reach this box: the address set for links, else the one in use (the phone's tunnel address
    means nothing to them)."""
    own = FilesSettings.get().public_url.strip().rstrip("/")
    if own:
        return own if "://" in own else f"https://{own}"
    if getattr(request, "via", "") != "app":
        return request.build_absolute_uri("/").rstrip("/")
    try:
        from apps.link.models import LinkSettings
        host = LinkSettings.get().public_host.strip()
        if host:
            return host.rstrip("/") if "://" in host else f"https://{host}"
    except Exception:
        pass
    try:
        from apps.hotspot.models import HotspotSettings
        h = HotspotSettings.get().portal_host
        if h:
            return f"http://{h}"
    except Exception:
        pass
    return request.build_absolute_uri("/").rstrip("/")


LINK_OPTIONS = ("mode", "edit", "until", "minutes", "max_views", "max_devices", "networks", "watermark", "notify", "label", "note")


@api("GET", "POST")
def links(request):
    u = request.fuser
    if request.method == "POST":
        m = access.member(u)
        if m is not None and not m.can_share_links:
            raise Denied("You are not allowed to make share links.")
        p = _data(request)
        f = d = None
        if p.get("file"):
            f, lv = _file(request, p["file"], "edit")
            if access.top(f.folder).space == "chat":
                raise Denied("Chat files cannot be shared by link.")
        else:
            d, lv = _folder(request, p.get("folder"), "manage")
            if d.space == "chat":
                raise Denied()
        more = {k: p[k] for k in LINK_OPTIONS if k in p}
        x = ops.make_link(u, f, d, password=p.get("password") or "", days=p.get("days") if p.get("days") not in (None, "") else 7,
                          max_downloads=p.get("max_downloads"), allow_upload=p.get("upload"),
                          allow_download=p.get("download", True) not in (False, "0", "false"), **more)
        ops.event(u, "link", f, folder=d, via=_via(request))
        j = _link_json(x)
        j["public_url"] = _public_base(request) + j["url"]
        return {"link": j}
    qs = ShareLink.objects.filter(created_by=u).select_related("file", "folder")
    if access.is_admin(u) and request.GET.get("all"):
        qs = ShareLink.objects.all().select_related("file", "folder", "created_by")
    base = _public_base(request)
    return {"links": [dict(_link_json(x), by=display_name(x.created_by), public_url=f"{base}/f/{x.token}") for x in qs[:300]]}


def _my_link(request, lid):
    x = ShareLink.objects.filter(pk=_uuid(lid)).select_related("file", "folder").first()
    if x is None or (x.created_by_id != request.fuser.pk and not access.is_admin(request.fuser)):
        raise Http404()
    return x


@api("POST")
def link_action(request, lid):
    x = _my_link(request, lid)
    p = _data(request)
    act = p.get("action")
    if act == "revoke":
        x.revoked = True
        x.save(update_fields=["revoked", "updated"])
    elif act == "delete":
        x.delete()
        return {"ok": True}
    elif act == "update":
        if x.revoked:
            raise OpError("This link was stopped. Make a new one.")
        if p.get("mode") == "edit" or p.get("edit") or p.get("upload"):      # may this person still give that away?
            _file(request, x.file_id, "edit") if x.file_id else _folder(request, x.folder_id, "manage")
        ops.link_options(x, {k: v for k, v in p.items() if k in LINK_OPTIONS + ("password", "days", "max_downloads", "upload", "download")})
        x.save()
    elif act == "send":
        return _send_link(request, x, p)
    else:
        raise OpError("Unknown action.")
    return {"link": _link_json(x)}


def _outside(url):
    """Does this address mean anything to someone who is not on this network?"""
    from urllib.parse import urlparse
    import ipaddress
    host = urlparse(url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith((".local", ".lan", ".wifi", ".home", ".internal", ".test"))


def _send_link(request, x, p):
    """Email the link. Each person gets a link of their own, so the list shows who opened it — and one can be stopped
    without the others."""
    from django.core.cache import cache
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from django.utils.html import escape
    from apps.core.services import mail
    from apps.devices.models import encrypt
    u = request.fuser
    if not x.alive:
        raise OpError("This link does not work any more. Make a new one.")
    if not mail.ready():
        raise OpError("Email is not set up on this box yet (System › Email). Copy the link and send it yourself.")
    to = list(dict.fromkeys(a.strip().lower() for a in re.split(r"[\s,;]+", str(p.get("to") or "")) if a.strip()))
    if not to:
        raise OpError("Type an email address.")
    if len(to) > 20:
        raise OpError("At most 20 people at a time.")
    for a in to:
        try:
            validate_email(a)
        except ValidationError:
            raise OpError(f"“{a[:80]}” is not an email address.") from None
    key = f"ehs:files:linkmail:{u.pk}"
    if cache.get(key, 0) + len(to) > 100:
        raise OpError("That is more than 100 emails in an hour. Try again later.")
    message = str(p.get("message") or "").strip()[:2000]
    sent, failed, base, who = [], [], _public_base(request), display_name(u)
    what = (x.file or x.folder).name
    can_do = {"edit": "You can open, download and change it.", "download": "You can open and download it.", "view": "You can open it (viewing only)."}[_link_json(x)["mode"]]
    for a in to:
        tok = ShareLink.new_token()
        one = ShareLink.objects.get(pk=x.pk)
        one.pk = one.id = None
        one._state.adding = True
        one.token_hash, one.token_enc, one.recipient, one.views, one.downloads, one.last_used = ShareLink.hash(tok), encrypt(tok), a, 0, 0, None
        one.created_by = u
        one.save()
        url = f"{base}/f/{tok}"
        facts = [can_do]
        if x.expires_at:
            facts.append(f"The link works until {timezone.localtime(x.expires_at):%d %B %Y, %H:%M}.")
        if x.max_devices:
            facts.append("It opens only on the first device you use it on." if x.max_devices == 1 else f"It opens on at most {x.max_devices} devices.")
        if x.password:
            facts.append(f"You need a password. {who} will give it to you.")
        plain = (f"{who} shared “{what}” with you.\n\n" + (f"{message}\n\n" if message else "") + f"Open it: {url}\n\n" + "\n".join(facts)
                 + f"\n\n{who} can see when the link is opened, and from which device and address.")
        html = (f'<div style="font:15px/1.5 Arial,sans-serif;color:#1c2b22;max-width:520px;margin:auto;padding:24px">'
                f'<p style="margin:0 0 4px;color:#6b6f68">{escape(who)} shared with you</p><h2 style="margin:0 0 16px">{escape(what)}</h2>'
                + (f'<p style="white-space:pre-line;border-left:3px solid #0b7a4b;padding-left:12px">{escape(message)}</p>' if message else "")
                + f'<p style="margin:22px 0"><a href="{escape(url)}" style="background:#0b7a4b;color:#fff;padding:12px 22px;border-radius:8px;text-decoration:none;font-weight:bold">Open</a></p>'
                f'<p style="color:#6b6f68;font-size:13px">{"<br>".join(escape(t) for t in facts)}<br>{escape(who)} can see when the link is opened, and from which device and address.</p></div>')
        ok, err = mail.send(a, f"{who} shared “{what}” with you"[:200], plain, html=html, reply_to=u.email or None)
        if ok:
            sent.append(a)
        else:
            one.delete()
            failed.append({"to": a, "why": err})
    cache.set(key, cache.get(key, 0) + len(to), 3600)
    ops.event(u, "link", x.file, folder=x.folder, via=_via(request), name=f"{what} → {len(sent)} by email")
    return {"sent": sent, "failed": failed, "outside": _outside(base)}


@api("GET", "POST")
def link_visitors(request, lid):
    """Who opened a link: the devices, and what they did. POST {visitor, action: block|unblock|release|only|name}"""
    x = _my_link(request, lid)
    if request.method == "POST":
        p = _data(request)
        v = x.visitors.filter(pk=_uuid(p.get("visitor"))).first()
        if v is None:
            raise Http404()
        act = p.get("action")
        if act in ("block", "unblock"):
            v.blocked = act == "block"
            if v.blocked:
                v.bound = False
            v.save(update_fields=["blocked", "bound", "updated"])
        elif act == "release":                               # its place is free for another device
            v.bound = False
            v.save(update_fields=["bound", "updated"])
        elif act == "only":                                  # from now on this device and no other
            x.visitors.update(bound=False)
            v.bound, v.blocked = True, False
            v.save(update_fields=["bound", "blocked", "updated"])
            x.max_devices = 1
            x.save(update_fields=["max_devices", "updated"])
        elif act == "name":
            v.name = " ".join(str(p.get("name") or "").split())[:60]
            v.save(update_fields=["name", "updated"])
        else:
            raise OpError("Unknown action.")
    base = _public_base(request)
    return {"link": dict(_link_json(x), public_url=f"{base}/f/{x.token}", outside=_outside(base)),
            "devices": [{"id": str(v.pk), "name": v.name, "ip": v.ip, "first_ip": v.first_ip, "computer": v.hostname, "mac": v.mac,
                         "browser": v.browser, "os": v.os, "kind": v.kind, "info": v.info, "bound": v.bound, "blocked": v.blocked,
                         "opens": v.opens, "downloads": v.downloads, "first": v.created.isoformat(), "last": v.last_at.isoformat(),
                         "agent": v.user_agent} for v in x.visitors.all()[:200]],
            "visits": [{"at": e.at.isoformat(), "action": e.action, "detail": e.detail, "ip": e.ip,
                        "device": str(e.visitor_id) if e.visitor_id else None} for e in x.visits.all()[:200]]}


@api("GET")
def link_qr(request, lid):
    import io
    import qrcode
    import qrcode.image.svg
    b = io.BytesIO()
    qrcode.make(f"{_public_base(request)}/f/{_my_link(request, lid).token}", image_factory=qrcode.image.svg.SvgPathImage, border=2).save(b)
    r = HttpResponse(b.getvalue(), content_type="image/svg+xml")
    r["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    r["Cache-Control"] = "private, no-store"
    return r


# ------------------------------------------------------------------ chat
def _chat_guard(request):
    if not access.can_chat(request.fuser):
        raise Denied("Chat is not available for you.")


def _conv(request, cid):
    _chat_guard(request)
    c = Conversation.objects.filter(pk=_uuid(cid)).first()
    if c is None or not chat.membership(request.fuser, c):
        raise Http404("That conversation is gone.")
    return c


@api("GET", "POST")
def chats(request):
    _chat_guard(request)
    u = request.fuser
    if request.method == "POST":
        p = _data(request)
        ids = p.get("users") or []
        users = [_user(i) for i in ids[:100]]
        if len(users) == 1 and not p.get("group"):
            c = chat.direct(u, users[0])
        else:
            c = chat.group(u, p.get("title") or "", users)
        return {"chat": chat.conversation_json(u, c)}
    convs = list(chat.mine(u))
    out = [chat.conversation_json(u, c) for c in convs]
    out.sort(key=lambda c: c["last_at"], reverse=True)
    out.sort(key=lambda c: not c["pinned"])            # pinned first, each group newest first
    return {"chats": out, "unread": sum(c["unread"] for c in out if not c["muted"])}


@api("GET", "POST")
def chat_one(request, cid):
    c = _conv(request, cid)
    u = request.fuser
    if request.method == "POST":
        p = _data(request)
        files = []
        for fid in (p.get("files") or [])[:30]:
            f, _ = _file(request, fid)
            files.append(f)
        reply = Message.objects.filter(pk=_uuid(p["reply_to"])).first() if p.get("reply_to") else None
        fresh_before = Message.objects.filter(conversation=c, sender=u, client_id=p.get("client_id") or "-").exists()
        m = chat.send(u, c, p.get("text") or "", files, reply, client_id=p.get("client_id") or "")
        if not fresh_before:
            for f in m.files.all():
                ops.event(u, "chat", f, via=_via(request))
        return {"message": chat.message_json(u, m)}
    qs = c.messages.select_related("sender", "reply_to", "reply_to__sender")
    after, before = request.GET.get("after"), request.GET.get("before")
    if after:
        try:
            qs = qs.filter(Q(created__gt=datetime.datetime.fromisoformat(after)) |
                           Q(updated__gt=datetime.datetime.fromisoformat(after)))
        except ValueError:
            pass
        rows = list(qs.order_by("created")[:500])
    else:
        if before:
            try:
                qs = qs.filter(created__lt=datetime.datetime.fromisoformat(before))
            except ValueError:
                pass
        rows = list(qs.order_by("-created")[:60])[::-1]
    me_ = chat.membership(u, c)
    others = c.members.filter(left_at=None).exclude(user=u)
    read_upto = min((m.last_read for m in others), default=None)
    return {"chat": chat.conversation_json(u, c), "messages": [chat.message_json(u, m) for m in rows],
            "typing": chat.typing_now(u, c), "read_upto": read_upto.isoformat() if read_upto else None,
            "my_read": me_.last_read.isoformat() if me_ else None, "now": timezone.now().isoformat(),
            "more": not after and len(rows) == 60,
            "members": [dict(_person(m.user), admin=m.is_admin) for m in c.members.filter(left_at=None).select_related("user")]}


@api("POST")
def chat_action(request, cid):
    c = _conv(request, cid)
    u = request.fuser
    p = _data(request)
    act = p.get("action")
    if act == "read":
        chat.read(u, c)
    elif act == "typing":
        chat.typing(u, c)
    elif act in ("mute", "unmute", "pin", "unpin"):
        field = "muted" if "mute" in act else "pinned"
        ChatMember.objects.filter(conversation=c, user=u).update(**{field: not act.startswith("un")})
    elif act == "rename":
        if c.kind != "group":
            raise OpError("Only groups have names.")
        c.title = (p.get("title") or "").strip()[:80] or c.title
        c.save(update_fields=["title", "updated"])
        chat.system(c, f"{display_name(u)} renamed the group to “{c.title}”")
    elif act == "add":
        chat.add_members(u, c, [_user(i) for i in (p.get("users") or [])[:50]])
    elif act == "remove":
        chat.remove_member(u, c, _user(p.get("user")))
    elif act == "leave":
        if c.kind == "direct":
            ChatMember.objects.filter(conversation=c, user=u).update(left_at=timezone.now())
        else:
            chat.remove_member(u, c, u)
    else:
        raise OpError("Unknown action.")
    return {"ok": True}


@api("POST")
def message_action(request, mid):
    _chat_guard(request)
    m = Message.objects.filter(pk=_uuid(mid)).select_related("conversation").first()
    if m is None or not chat.membership(request.fuser, m.conversation):
        raise Http404()
    p = _data(request)
    act = p.get("action")
    if act == "edit":
        chat.edit(request.fuser, m, p.get("text"))
    elif act == "delete":
        chat.delete(request.fuser, m)
    elif act == "react":
        chat.react(request.fuser, m, p.get("emoji"))
    elif act == "pin":
        m.pinned = not m.pinned
        m.save(update_fields=["pinned", "updated"])
    else:
        raise OpError("Unknown action.")
    return {"message": chat.message_json(request.fuser, m)}


@api("GET")
def chat_media(request, cid):
    c = _conv(request, cid)
    qs = chat.media_of(c, request.GET.get("kind", "")).select_related("blob", "owner", "folder")
    return {"files": _list(request, qs, 500)}


@api("GET")
def chat_search(request, cid):
    c = _conv(request, cid)
    return {"messages": [chat.message_json(request.fuser, m) for m in chat.search(request.fuser, c, request.GET.get("q", ""))]}


@api("GET")
def chat_sync(request):
    """For the chat list badge and notifications: what changed since `since`."""
    _chat_guard(request)
    u = request.fuser
    try:
        since = datetime.datetime.fromisoformat(request.GET.get("since", ""))
    except ValueError:
        since = timezone.now() - datetime.timedelta(minutes=2)
    new = Message.objects.filter(conversation__members__user=u, conversation__members__left_at=None,
                                 conversation__members__muted=False, created__gt=since, deleted=False) \
        .exclude(sender=u).select_related("sender", "conversation").order_by("created")[:30]
    return {"now": timezone.now().isoformat(), "unread": chat.unread_total(u),
            "messages": [{"chat": str(m.conversation_id), "title": chat.title_for(u, m.conversation),
                          "sender": display_name(m.sender), "text": (m.text[:120] or "📎 file"), "at": m.created.isoformat()}
                         for m in new]}


# ------------------------------------------------------------------ phone backup
@api("GET", "POST")
def backups(request):
    u = request.fuser
    m = access.member(u)
    if m is not None and not m.can_backup:
        raise Denied("Backup is turned off for you.")
    if request.method == "POST":
        p = _data(request)
        d, _ = _folder(request, p.get("folder") or access.personal_root(u).pk, "edit")
        bs = bk.create(u, p.get("name") or "", d, source=p.get("source") or "folder", source_ref=p.get("source_ref") or "",
                       device=getattr(request, "link_device", None), auto=p.get("auto", True),
                       wifi_only=p.get("wifi_only", True), charging_only=p.get("charging_only", False),
                       new_folder=p.get("new_folder") or "")
        return {"backup": bk.backup_json(bs)}
    qs = BackupSet.objects.filter(user=u).select_related("folder")
    dev = getattr(request, "link_device", None)
    if dev is not None and request.GET.get("device") == "this":
        qs = qs.filter(device=dev)
    return {"backups": [bk.backup_json(b) for b in qs]}


@api("GET", "POST")
def backup_one(request, bid):
    u = request.fuser
    bs = BackupSet.objects.filter(pk=_uuid(bid), user=u).select_related("folder").first()
    if bs is None:
        raise Http404("Unknown backup.")
    if request.method == "GET":
        return {"backup": bk.backup_json(bs)}
    p = _data(request)
    act = p.get("action")
    if act == "plan":
        need, total = bk.plan(bs, p.get("items") or [])
        return {"need": need, "total": total}
    if act == "report":
        bk.report(bs, int(p.get("sent") or 0), int(p.get("failed") or 0), p.get("note") or "")
    elif act == "update":
        for k in ("auto", "wifi_only", "charging_only", "paused"):
            if k in p:
                setattr(bs, k, bool(p[k]))
        if p.get("name"):
            bs.name = ops.clean_name(p["name"])[:80]
        bs.save()
    elif act == "delete":
        bs.delete()
        return {"ok": True}
    else:
        raise OpError("Unknown action.")
    return {"backup": bk.backup_json(bs)}


# ------------------------------------------------------------------ insights
def _days(qs, field, days):
    start = timezone.localdate() - datetime.timedelta(days=days - 1)
    rows = {r["d"]: r for r in qs.filter(**{f"{field}__date__gte": start}).annotate(d=TruncDate(field))
            .values("d").annotate(b=Sum("bytes"), n=Count("id"))}
    return [{"day": str(start + datetime.timedelta(days=i)),
             "bytes": (rows.get(start + datetime.timedelta(days=i)) or {}).get("b") or 0,
             "count": (rows.get(start + datetime.timedelta(days=i)) or {}).get("n") or 0} for i in range(days)]


@api("GET")
def stats(request):
    u = request.fuser
    days = max(7, min(int(request.GET.get("days") or 30), 365))
    everyone = request.GET.get("scope") == "all" and access.is_admin(u)
    files = File.objects.filter(trashed_at=None) if everyone else File.objects.filter(owner=u, trashed_at=None)
    ev = FileEvent.objects.all() if everyone else FileEvent.objects.filter(user=u)
    by_kind = ops.usage_by_kind(files)
    out = {
        "scope": "all" if everyone else "me",
        "totals": files.aggregate(bytes=Sum("size"), files=Count("id")),
        "kinds": [{"kind": k, "label": dict(KINDS)[k], **by_kind.get(k, {"bytes": 0, "files": 0})} for k, _ in KINDS],
        "uploads": _days(ev.filter(action__in=("upload",)), "at", days),
        "downloads": _days(ev.filter(action="download"), "at", days),
        "via": list(ev.filter(at__gte=timezone.now() - datetime.timedelta(days=days), action="upload")
                    .values("via").annotate(b=Sum("bytes"), n=Count("id")).order_by("-b")),
        "largest": [dict(file_json(f), folder_name=f.folder.name) for f in files.select_related("blob", "folder").order_by("-size")[:12]],
        "activity": [{"at": e.at.isoformat(), "who": display_name(e.user) if e.user_id else "Someone (link)",
                      "action": e.action, "name": e.name, "bytes": e.bytes, "via": e.via} for e in ev.select_related("user")[:40]],
        "quota": access.quota_bytes(u), "used": access.used_bytes(u),
    }
    if everyone:
        from .services import drives as dr
        out["drives"] = [dr.drive_json(d) for d in Drive.objects.exclude(status="retired")]
        out["people"] = [{"name": display_name(x), "bytes": x.b or 0, "files": x.n} for x in
                         U.objects.annotate(b=Sum("files_owned__size", filter=Q(files_owned__trashed_at=None)),
                                            n=Count("files_owned", filter=Q(files_owned__trashed_at=None)))
                         .filter(n__gt=0).order_by("-b")[:12]]
        from .models import Blob, DriveSnapshot
        logical = File.objects.filter(trashed_at=None).aggregate(b=Sum("size"))["b"] or 0
        stored = Blob.objects.aggregate(b=Sum("size"))["b"] or 0
        out["dedup"] = {"logical": logical, "stored": stored, "saved": max(0, logical - stored)}
        start = timezone.localdate() - datetime.timedelta(days=days - 1)
        snaps = {}
        for s in DriveSnapshot.objects.filter(day__gte=start).select_related("drive"):
            snaps.setdefault(str(s.drive_id), {"name": s.drive.name, "color": s.drive.color, "points": []})["points"] \
                .append({"day": str(s.day), "used": s.used, "disk_used": s.disk_used, "total": s.disk_total})
        out["growth"] = list(snaps.values())
        out["links"] = {"active": sum(1 for x in ShareLink.objects.filter(revoked=False) if x.alive),
                        "downloads": ShareLink.objects.aggregate(n=Sum("downloads"))["n"] or 0}
        out["chat"] = {"conversations": Conversation.objects.count(),
                       "messages": Message.objects.filter(created__gte=timezone.now() - datetime.timedelta(days=days)).count()}
        out["backups"] = {"sets": BackupSet.objects.count(),
                          "bytes": BackupSet.objects.aggregate(b=Sum("bytes"))["b"] or 0,
                          "stale": BackupSet.objects.filter(auto=True, paused=False)
                          .filter(Q(last_ok__lt=timezone.now() - datetime.timedelta(days=3)) | Q(last_ok=None)).count()}
    return out


# ------------------------------------------------------------------ administration
@api("GET", "POST", admin=True)
def drives(request):
    from .services import drives as dr
    if request.method == "POST":
        p = _data(request)
        kind = p.get("kind")
        enc = p.get("encrypted", True) not in (False, "0", "false")
        if kind == "disk":
            d = dr.add_disk(p.get("name") or "Disk", p.get("device"), erase=bool(p.get("erase")),
                            fstype=p.get("fstype") or "ext4", encrypted=enc, confirm_size=p.get("confirm_size"))
        elif kind in ("smb", "nfs"):
            d = dr.add_share(p.get("name") or "Share", kind, p.get("source") or "", p.get("username") or "",
                             p.get("password") or "", p.get("domain") or "", p.get("version") or "", encrypted=enc)
        elif kind == "local":
            d = dr.add_local(p.get("name") or "Folder", p.get("path") or "", encrypted=enc)
        else:
            raise OpError("Choose what to add.")
        audit(request, "files.drive_add", d, kind=kind)
        return {"drive": dr.drive_json(d)}
    storage.default_drive()
    return {"drives": [dr.drive_json(d) for d in Drive.objects.all()]}


@api("GET", admin=True)
def disks(request):
    from .services import drives as dr
    return {"disks": dr.disks()}


@api("POST", admin=True)
def drive_action(request, did):
    from .services import drives as dr
    d = Drive.objects.filter(pk=_uuid(did)).first()
    if d is None:
        raise Http404()
    p = _data(request)
    act = p.get("action")
    if act == "default":
        dr.make_default(d)
    elif act == "check":
        dr.check(d)
    elif act == "update":
        if "name" in p:
            d.name = (p.get("name") or d.name).strip()[:60]
        if "read_only" in p:
            d.read_only = bool(p["read_only"])
        if "encrypted" in p:
            d.encrypted = bool(p["encrypted"])
        if "reserve_gb" in p:
            d.reserve_gb = max(0, min(int(p["reserve_gb"] or 0), 10000))
        if "color" in p and re.match(r"^#[0-9a-fA-F]{6}$", p.get("color") or ""):
            d.color = p["color"]
        d.save()
    elif act == "evacuate":
        from .tasks import evacuate
        evacuate.delay(str(d.pk))
        d.read_only = True
        d.save(update_fields=["read_only", "updated"])
    elif act == "retire":
        dr.retire(d)
    else:
        raise OpError("Unknown action.")
    audit(request, f"files.drive_{act}", d)
    return {"drive": dr.drive_json(d)}


def _member_json(m):
    u = m.user
    used = access.used_bytes(u)
    q = access.quota_bytes(u)
    devices = []
    try:
        from apps.link.models import LinkDevice
        devices = [{"id": str(x.pk), "name": x.name, "online": x.online,
                    "last": x.last_api.isoformat() if x.last_api else None}
                   for x in LinkDevice.objects.filter(user=u, revoked=False)]
    except Exception:
        pass
    from apps.core.models import role_of
    return {"id": str(m.pk), "user": _person(u), "enabled": m.enabled, "quota_gb": m.quota_gb, "quota": q, "used": used,
            "can_chat": m.can_chat, "can_share_links": m.can_share_links, "can_backup": m.can_backup,
            "drive": str(m.drive_id) if m.drive_id else None, "title": m.title, "role": role_of(u),
            "files": File.objects.filter(owner=u, trashed_at=None).count(),
            "last_login": u.last_login.isoformat() if u.last_login else None, "phones": devices}


@api("GET", "POST", admin=True)
def members(request):
    if request.method == "POST":
        p = _data(request)
        import secrets as _s
        from apps.core.models import UserProfile
        password = None
        if p.get("user"):
            u = _user(p["user"])
        else:
            username = re.sub(r"[^A-Za-z0-9_.@+-]", "", p.get("username") or "")[:150]
            if not username:
                raise OpError("Give a username.")
            if U.objects.filter(username__iexact=username).exists():
                raise OpError("That username is taken.")
            password = p.get("password") or _s.token_urlsafe(9)
            if len(password) < 8:
                raise OpError("Passwords need at least 8 characters.")
            u = U.objects.create_user(username=username, password=password, first_name=(p.get("first_name") or "")[:150],
                                      last_name=(p.get("last_name") or "")[:150], email=(p.get("email") or "")[:254])
            UserProfile.objects.update_or_create(user=u, defaults={"role": "files"})
            u.refresh_from_db()
        m, _ = Member.objects.update_or_create(user=u, defaults={
            "enabled": True, "title": (p.get("title") or "")[:80],
            "quota_gb": int(p["quota_gb"]) if str(p.get("quota_gb") or "").isdigit() else None})
        access.personal_root(u)
        audit(request, "files.member_add", m)
        return {"member": _member_json(m), "password": password}
    for u in U.objects.filter(Q(is_superuser=True) | Q(profile__role__in=("admin", "superadmin"))):
        Member.objects.get_or_create(user=u)
    return {"members": [_member_json(m) for m in Member.objects.select_related("user").order_by("user__username")],
            "candidates": [_person(u) for u in U.objects.filter(is_active=True, files_member__isnull=True)
                           .exclude(username__startswith="ehs-")[:200]]}


@api("POST", admin=True)
def member_action(request, mid):
    m = Member.objects.filter(pk=_uuid(mid)).select_related("user").first()
    if m is None:
        raise Http404()
    p = _data(request)
    act = p.get("action")
    if act == "update":
        for k in ("enabled", "can_chat", "can_share_links", "can_backup"):
            if k in p:
                setattr(m, k, bool(p[k]))
        if "title" in p:
            m.title = (p.get("title") or "")[:80]
        if "quota_gb" in p:
            m.quota_gb = int(p["quota_gb"]) if str(p.get("quota_gb") or "").isdigit() else None
        if "drive" in p:
            m.drive = Drive.objects.filter(pk=_uuid(p["drive"])).first() if p.get("drive") else None
        m.save()
    elif act == "password":
        import secrets as _s
        pw = p.get("password") or _s.token_urlsafe(9)
        if len(pw) < 8:
            raise OpError("Passwords need at least 8 characters.")
        m.user.set_password(pw)
        m.user.save(update_fields=["password"])
        audit(request, "files.member_password", m)
        return {"password": pw}
    elif act == "pair":
        from apps.core.modules import enabled_keys
        if "link" not in enabled_keys():
            raise OpError("Turn on “Phone app & secure tunnel” (System › Modules) first.")
        from apps.link.services import tunnel
        d = tunnel.pair((p.get("name") or f"{display_name(m.user)}'s phone")[:80], m.user, "viewer")
        audit(request, "files.member_pair", m)
        return {"pair_url": f"/link/pair/{d.pk}/"}
    else:
        raise OpError("Unknown action.")
    audit(request, f"files.member_{act}", m)
    return {"member": _member_json(m)}


@api("POST", admin=True)
def team_new(request):
    p = _data(request)
    name = ops.clean_name(p.get("name"), "folder name")
    d = Folder.objects.create(name=name, space="team", owner=request.fuser, color=(p.get("color") or "")[:9],
                              icon="bi-people", description=(p.get("description") or "")[:300])
    for uid in p.get("users") or []:
        FolderAccess.objects.update_or_create(folder=d, user=_user(uid), defaults={"level": p.get("level") or "edit",
                                                                                  "by": request.fuser})
    if p.get("drive"):
        d.drive = Drive.objects.filter(pk=_uuid(p["drive"]), status="ok").first()
        d.save(update_fields=["drive"])
    audit(request, "files.team_add", d)
    return {"folder": folder_json(d, "manage")}


@api("GET", "POST", admin=True)
def settings_view(request):
    s = FilesSettings.get()
    fields = ["max_file_gb", "default_quota_gb", "trash_days", "versions_kept", "links_enabled", "link_max_days",
              "spill_over", "chat_enabled", "admins_see_all"]
    if request.method == "POST":
        p = _data(request)
        if "public_url" in p:
            url = str(p["public_url"] or "").strip().rstrip("/")
            if url and not re.fullmatch(r"(https?://)?[A-Za-z0-9.-]+(:\d{1,5})?", url):
                raise OpError("The address looks like https://files.example.gm")
            s.public_url = url[:200]
        for k in fields:
            if k in p:
                cur = getattr(s, k)
                setattr(s, k, bool(p[k]) if isinstance(cur, bool) else max(0, min(int(p[k] or 0), 100000)))
        s.versions_kept = max(1, s.versions_kept)
        s.trash_days = max(1, s.trash_days)
        s.max_file_gb = max(1, s.max_file_gb)
        s.parts = {**s.parts, "chat": "off" if not s.chat_enabled else "on" if s.parts.get("chat") == "off" else s.parts.get("chat", "on")}
        s.save()
        from . import parts
        parts.forget()
        audit(request, "files.settings", s)
    return {k: getattr(s, k) for k in fields + ["public_url"]}
