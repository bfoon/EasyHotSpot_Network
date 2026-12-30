"""An EasyOffice file opened by a visitor of a share link that allows changing it (apps/files/public.py checked the link).

The editor is the same; only its address for loading and saving differs. Pictures that live in the sender's Files are
put into the page as data, so the visitor never gets an address of another file; on the way back they become the same
references again. A reference to a file that was not in the document before is dropped: a visitor cannot use the
document to look at the sender's other files."""
import base64
import json
import re

from django.http import JsonResponse
from django.shortcuts import render

from apps.files import access, storage

from . import store

REF = re.compile(r"/api/v1/files/files/([0-9a-f-]{32,36})/content\?inline=1")
PIC_MAX = 4 * 1024 * 1024


def _pictures(f, content):
    """{address in the document: the same picture as data} for the pictures of this document the sender may see."""
    from apps.files.models import File
    text = json.dumps(content, ensure_ascii=False)
    out = {}
    for m in REF.finditer(text):
        if m.group(0) in out:
            continue
        p = File.objects.filter(pk=m.group(1), trashed_at=None, kind="image").select_related("blob", "blob__drive", "folder").first()
        out[m.group(0)] = ""
        if p is None or not (f.owner_id and access.file_level(f.owner, p)):
            continue
        try:
            data, mime = (storage.read_bytes(p.blob), p.mime) if p.size <= PIC_MAX and p.mime in ("image/png", "image/jpeg", "image/gif", "image/webp") \
                else (storage.load_thumb(p.blob, "m"), "image/webp")
        except storage.StorageError:
            data = None
        if data:
            out[m.group(0)] = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return out


def _out(f):
    content = store.load(f)
    pics = _pictures(f, content)
    if not pics:
        return content
    text = json.dumps(content, ensure_ascii=False)
    for ref, data in pics.items():
        if data:
            text = text.replace(ref, data)
    return json.loads(text)


def _back(f, content):
    old = _pictures(f, store.load(f))
    text = json.dumps(content, ensure_ascii=False)
    for ref, data in old.items():
        if data:
            text = text.replace(data, ref)
    text = REF.sub(lambda m: m.group(0) if m.group(0) in old else "", text)
    return json.loads(text)


def _info(f, x):
    return {"id": str(f.pk), "name": f.name, "kind": f.kind, "size": f.size, "updated": f.updated.isoformat(), "folder": "",
            "rev": f.version_no, "url": "", "can_edit": True}


def page(request, x, f, ctx):
    kind = store.kind_of(f)
    v = ctx.get("visitor")
    return render(request, f"office/{kind}.html", {
        **ctx, "title": f.name.rsplit(".", 1)[0], "f": f, "crumbs": [], "kind": kind, "ai_on": False, "guest": True,
        "back": f"/f/{x.token}" + (f"/{f.pk}/view" if x.folder_id else ""),
        "boot": {"file": _info(f, x), "content": _out(f), "me": {"id": 0, "name": (v.name if v else "") or "Guest", "username": ""},
                 "can_edit": True, "knock": None, "guest": f"/f/{x.token}/{f.pk}/save"}})


def api(request, x, f, note):
    """→ (answer, was it saved)"""
    if request.method == "GET":
        return JsonResponse({"ok": True, "file": _info(f, x), "content": _out(f)}), False
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    content = d.get("content") if isinstance(d, dict) else None
    if not isinstance(content, dict) or d.get("rev") is None:
        return JsonResponse({"ok": False, "error": "Nothing to save."}, status=400), False
    kind = store.kind_of(f)
    try:
        if kind == "design":
            from .design import merge_media
            content = merge_media(f, content)
        else:
            content = _back(f, content)
        from .views import clean
        content = clean(kind, content)
        if kind == "design":
            from .design import clips
            if clips(content) - clips(store.load(f) if f.size else {}):
                raise store.OfficeError("Only people with an account can put videos and sounds from Files into a design.")
        f, rev = store.save(f, x.created_by, content, d["rev"], note=note, via="link")
        if kind == "design":
            from .design import save_preview
            save_preview(f, d.get("thumb"))
    except store.Conflict as e:
        return JsonResponse({"ok": False, "error": str(e), "conflict": True}, status=409), False
    except (store.OfficeError, storage.StorageError, ValueError) as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400), False
    return JsonResponse({"ok": True, "rev": rev, "file": _info(f, x)}), True
