"""EasyOffice pages: the launcher, the three editors, and their API (load, save, new, import, export)."""
import io
import json
import logging
import re
import shutil

from django.contrib.auth.views import redirect_to_login
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.views.decorators.http import require_POST

from apps.files import access, media, storage

from . import store, templates_lib
from .functions import urls as function_urls

log = logging.getLogger("ehs.office")

EDITORS = {"doc": "Document", "sheet": "Spreadsheet", "slides": "Presentation", "design": "Design"}
IMPORTS = {"docx": "doc", "md": "doc", "txt": "doc", "html": "doc", "rtf": "doc", "odt": "doc",
           "xlsx": "sheet", "csv": "sheet", "tsv": "sheet", "ods": "sheet", "pptx": "slides", "odp": "slides"}


def _who(view):
    def wrapped(request, *a, **kw):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "EasyOffice"}, status=403)
        try:
            return view(request, *a, **kw)
        except store.Conflict as e:
            return JsonResponse({"ok": False, "error": str(e), "conflict": True}, status=409)
        except store.OfficeError as e:
            if request.headers.get("Accept", "").startswith("application/json") or request.method == "POST":
                return JsonResponse({"ok": False, "error": str(e)}, status=400)
            raise Http404(str(e))
        except PermissionError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=403)
    wrapped.__name__ = view.__name__
    return wrapped


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


def _file_info(f, lv=None):
    return {"id": str(f.pk), "name": f.name, "kind": f.kind, "size": f.size, "updated": f.updated.isoformat(),
            "folder": str(f.folder_id), "rev": f.version_no, "sha": f.blob.sha256 if f.blob_id else "", "url": store.editor_url(f) or "",
            "can_edit": access.can(lv, "edit") if lv else None}


@_who
def home(request):
    u = request.user
    vis = access.visible_files(u).filter(trashed_at=None)
    recent = [{"pk": f.pk, "stem": f.name.rsplit(".", 1)[0], "kind": store.kind_of(f), "updated": f.updated}
              for f in vis.filter(name__iregex=r"\.(ehdoc|ehsheet|ehslides|ehdesign)$").order_by("-updated")[:24]]
    convertible = list(vis.filter(name__iregex=r"\.(docx|xlsx|pptx|csv|md|odt|ods|odp)$").order_by("-updated")[:8])
    from .models import Form, Plan
    from .planner import plans_for
    from .forms import forms_for
    from apps.files import parts
    met = None
    if parts.open_to("meetings", u):
        from apps.meetings.room import mine
        met = mine(u).order_by("-updated")[:4]
    return render(request, "office/home.html", {
        "meetings": met,
        "title": "Office", "recent": recent, "convertible": convertible,
        "templates": templates_lib.gallery(), "starts": _starts(u), "plans": plans_for(u)[:6], "forms": forms_for(u)[:6],
        "folder": request.GET.get("folder", ""), "n_plans": Plan.objects.count(), "n_forms": Form.objects.count()})


def _starts(u):
    """For the gallery: {"doc": [groups of templates], "slides": …, "sheet": …}"""
    from .pen import ready
    got, own = templates_lib.gallery(), own_templates(u)
    return {"kinds": {k: own[k] + [t for t in v if t["key"] != "blank"] for k, v in got.items() if k in own}, "pen": ready(u)}


@_who
def open_file(request, fid):
    """Open a file the right way: an office file in its editor, a PDF in the PDF tools, anything else in Files."""
    f, _lv = store.get_file(request.user, fid)
    url = store.editor_url(f)
    if url:
        return redirect(url)
    if f.kind == "pdf":
        return redirect(f"/files/pdf/?file={f.pk}")
    return redirect(f"/files/f/{f.folder_id}/")


def _editor(kind):
    @_who
    def view(request, fid):
        f, lv = store.get_file(request.user, fid)
        if store.kind_of(f) != kind:
            url = store.editor_url(f)
            if url:
                return redirect(url)
            raise Http404
        from apps.files.services import ops
        crumbs = ops.breadcrumbs(f.folder)
        from apps.core.modules import is_enabled
        from apps.knock.hooks import badge, locked
        may = access.can(lv, "edit") and not locked(f)
        return render(request, f"office/{kind}.html", {
            "title": f.name.rsplit(".", 1)[0], "f": f, "crumbs": crumbs, "kind": kind, "ai_on": is_enabled("ai"),
            "boot": {"file": _file_info(f, lv), "content": store.load(f), "me": _me(request.user),
                     "can_edit": may, "knock": badge(f), **_helpers(request.user, kind), **({"brand": _brand(request.user), "portal": _portal(), "film": bool(shutil.which("ffmpeg")), "ai": is_enabled("ai")} if kind == "design" else {})}})
    view.__name__ = f"edit_{kind}"
    return view


def _helpers(u, kind):
    """What Docs and Slides know about the person and the AI team"""
    if kind not in ("doc", "slides"):
        return {}
    from . import compose, pen
    return {"pen": pen.ready(u), "like": pen.liked(u), **({"samples": compose.samples()} if kind == "slides" else {})}


def _brand(u):
    from .design import _brand as b
    return b(u)


def _portal():
    try:
        from apps.hotspot.models import HotspotSettings
        h = HotspotSettings.get().portal_host
        return f"http://{h}/" if h else ""
    except Exception:                                    # noqa: BLE001 — no hotspot on this box
        return ""


def _me(u):
    return {"id": u.pk, "name": access.display_name(u), "username": u.username}


@_who
def api_file(request, fid):
    f, lv = store.get_file(request.user, fid)
    if request.method == "GET":
        return JsonResponse({"ok": True, "file": _file_info(f, lv), "content": store.load(f)})
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "method"}, status=405)
    f, lv = store.get_file(request.user, fid, need="edit")
    d = _body(request)
    content = d.get("content")
    if not isinstance(content, dict):
        raise store.OfficeError("Nothing to save.")
    if d.get("was") and f.blob and d["was"] != f.blob.sha256:           # written without the box, on an older content
        raise store.Conflict("Somebody saved this file while you worked without the box.")
    kind = store.kind_of(f)
    if kind == "design":
        from .design import merge_media
        content = merge_media(f, content)
    content = clean(kind, content)
    if kind == "design":
        from .design import allow_clips
        allow_clips(request.user, store.load(f) if f.size else {}, content)
    if d.get("name"):
        from apps.files.services import ops
        name = ops.clean_name(str(d["name"]))
        end = store.KINDS[kind] if store.native(f) else "." + media.ext_of(f.name)
        if not name.lower().endswith(end):
            name += end
        if name != f.name:
            f.name = ops.free_name(f.folder, name, exclude=f)
            f.save(update_fields=["name", "updated"])
    f, rev = store.save(f, request.user, content, d.get("rev"))
    if kind == "design":
        from .design import save_preview
        save_preview(f, d.get("thumb"))
    return JsonResponse({"ok": True, "rev": rev, "file": _file_info(f, lv)})


def clean(kind, content):
    """What the browser sent, made safe to store and to show to the next person."""
    from .html import IMG_SRC, sanitize
    if kind == "design":
        from .design import clean_design
        return clean_design(content)
    if kind == "doc":
        content["html"] = sanitize(str(content.get("html") or ""))
        for k in ("header", "footer"):
            content[k] = str(content.get(k) or "")[:300]
        from . import looks
        content["look"] = looks.clean(content.get("look"))
        content["mark"] = str(content.get("mark") or "").strip()[:40]
        content["numbers"] = "of" if content.get("numbers") == "of" else content.get("numbers", True) is not False
        for k in ("look", "mark"):
            if not content[k]:
                content.pop(k)
    elif kind == "slides":
        _clean_slides(content, IMG_SRC, sanitize)
    elif kind == "sheet":
        if "fns" in content:
            from .functions import clean_all
            content["fns"] = clean_all(content["fns"])
        colour = re.compile(r"^#[0-9a-fA-F]{6}$")
        for sh in content.get("sheets") or []:
            if not isinstance(sh, dict):
                continue
            if sh.get("color") and not colour.match(str(sh["color"])):
                sh.pop("color")
            for c in (sh.get("cells") or {}).values():
                st = c.get("s") if isinstance(c, dict) else None
                if isinstance(st, dict):
                    for k in ("c", "bg"):
                        if st.get(k) and not colour.match(str(st[k])):
                            st.pop(k)
    return content


MOVES = ("fade", "slide", "zoom", "none", "push", "flip", "rise", "blur")
COMES = ("fade", "up", "left", "zoom", "wipe")


def _clean_slides(content, img, sanitize):
    from .looks import INKS, clean_theme, themes
    from .native import FONT, GRAD, HEX, layers

    def ink(v, more=()):
        """A colour, or a gradient without anything else in it."""
        v = str(v or "")
        return v if v in more or v in INKS or HEX.match(v) or "gradient" in v and len(v) < 2000 and all(GRAD.match(p) or HEX.match(p) for p in layers(v)) else ""

    def number(d, k):
        try:
            d[k] = round(float(d[k]), 2)
            if d[k] != d[k] or abs(d[k]) > 1e6:
                d[k] = 0
        except (TypeError, ValueError):
            d[k] = 0

    def plain(v, depth=0):
        """What Hanns keeps for itself: only shown inside the closed frame of its own player."""
        return depth < 24 and (v is None or isinstance(v, (str, int, float, bool)) or isinstance(v, list) and all(plain(x, depth + 1) for x in v) or isinstance(v, dict) and all(plain(x, depth + 1) for x in v.values()))

    if "theme" in content:
        content["theme"] = clean_theme(content["theme"])
    if content.get("themeName") not in themes():
        content["themeName"] = "emerald"
    if content.get("transition") not in (None, *MOVES):
        content.pop("transition")
    if "hanns" in content:
        h = content["hanns"] if isinstance(content["hanns"], dict) else {}
        content["hanns"] = {"player": re.sub(r"[^0-9a-f]", "", str(h.get("player") or ""))[:40]}
    for s in content.get("slides") or []:
        if not isinstance(s, dict):
            continue
        s["bg"] = ink(s.get("bg"))
        if s.get("bgi") and not img.match(str(s["bgi"])):
            s.pop("bgi")
        s["notes"] = str(s.get("notes") or "")[:5000]
        keep = []
        for e in s.get("els") or []:
            if not isinstance(e, dict) or e.get("type") not in ("text", "shape", "image", "chart", "table", "qr", "live"):
                continue
            for k in ("x", "y", "w", "h", "rot", "sw", "rad", "op"):
                if k in e:
                    number(e, k)
            e["id"] = re.sub(r"[^\w-]", "", str(e.get("id") or ""))[:24]
            if e["type"] == "text":
                e["html"] = sanitize(str(e.get("html") or ""))
            if e["type"] == "image" and not img.match(str(e.get("src") or "")):
                continue
            if e["type"] == "live":
                e["label"] = str(e.get("label") or "")[:120]
                e["media"] = {str(k)[:600]: v for k, v in (e.get("media") if isinstance(e.get("media"), dict) else {}).items() if isinstance(v, str) and re.match(r"(data:image/|https?://)", v)}
            for k in ("fill", "stroke"):
                if e.get(k):
                    e[k] = ink(e[k], ("none",))
            if e.get("d") and not re.fullmatch(r"[MLHVCQAZmlhvcqaz\d\s.,e+-]{1,200000}", str(e["d"])):
                e.pop("d")
            if "anim" in e and e["anim"] not in COMES:
                e.pop("anim")
            if "steps" in e:
                e["steps"] = 1 if e["steps"] else 0
            fx = e.get("fx")
            if fx is not None:
                e["fx"] = {**{k: [*[float(x) if isinstance(x, (int, float)) else 0 for x in v[:-1]][:3], ink(v[-1]) or "#00000061"] for k, v in fx.items() if k in ("sh", "gl") and isinstance(v, list) and len(v) == (4 if k == "sh" else 2)},
                           **{k: 1 for k in ("fh", "fv") if fx.get(k)}} if isinstance(fx, dict) else {}
            lk = e.get("look")
            if isinstance(lk, dict):
                for k in ("hbg", "hc", "c", "alt", "line"):
                    if k in lk:
                        lk[k] = ink(lk[k], ("none",))
                lk["cells"] = [[{**{k: ink(c[k], ("none",)) for k in ("bg", "c") if c.get(k)}, **({"b": 1 if c["b"] else 0} if "b" in c else {}), **({"a": c["a"]} if c.get("a") in ("left", "center", "right") else {})} if isinstance(c, dict) else {} for c in r] if isinstance(r, list) else [] for r in lk.get("cells") or []] if isinstance(lk.get("cells"), list) else []
            ch = e.get("chart")
            if isinstance(ch, dict) and "colors" in ch:
                ch["colors"] = [c for c in ch["colors"] if HEX.match(str(c))][:24] if isinstance(ch["colors"], list) else []
            st = e.get("style")
            if isinstance(st, dict):
                if st.get("color") and st["color"] not in INKS and not HEX.match(str(st["color"])):
                    st.pop("color")
                if st.get("bg") and not ink(st["bg"]):
                    st.pop("bg")
                if st.get("font") and not FONT.match(str(st["font"])):
                    st.pop("font")
                if st.get("align") not in (None, "left", "center", "right"):
                    st.pop("align")
                for k in ("size", "lh", "ls", "weight"):
                    if k in st:
                        number(st, k)
            for k in ("hn", "was"):
                if k in e and not (isinstance(e[k], dict) and plain(e[k])):
                    e.pop(k)
            keep.append(e)
        for k in ("hn", "was"):
            if k in s and not (isinstance(s[k], dict) and plain(s[k])):
                s.pop(k)
        s["els"] = keep


def _own_folder(user, make=False):
    from apps.files.models import Folder
    from apps.files.services import ops
    root = access.personal_root(user)
    d = Folder.objects.filter(parent=root, name="Templates", trashed_at=None).first()
    return d or (ops.make_folder(root, "Templates", user, unique=False) if make else None)


def own_templates(user):
    """{"doc": [{"key": "my:…", "name"}], "slides": …}: whatever lies in the person's folder “Templates”"""
    out, d = {"doc": [], "sheet": [], "slides": []}, _own_folder(user)
    for f in d.files.filter(trashed_at=None).order_by("name")[:80] if d is not None else ():
        k = store.kind_of(f)
        if k in out and store.native(f):
            out[k].append({"key": f"my:{f.pk}", "name": f.name.rsplit(".", 1)[0], "icon": "bi-bookmark-heart", "group": "My templates"})
    return out


def _start(user, kind, key):
    """What a new file begins with → (content, name)"""
    if key.startswith("my:"):
        f, _lv = store.get_file(user, key[3:])
        if store.kind_of(f) != kind or not store.native(f):
            raise store.OfficeError("That template is of another kind.")
        return clean(kind, store.load(f)), f.name.rsplit(".", 1)[0]
    return templates_lib.make(kind, key, user)


@_who
def api_template(request, kind, key):
    """What a template holds, for its picture in the gallery"""
    if kind not in ("doc", "slides"):
        raise Http404
    content, name = _start(request.user, kind, key)
    if kind == "slides":
        content = {**content, "slides": (content.get("slides") or [])[:6]}
    return JsonResponse({"ok": True, "name": name, "content": content})


@require_POST
@_who
def api_keep(request, fid):
    """This file as a template of one's own: a copy in the folder “Templates”"""
    f, _lv = store.get_file(request.user, fid)
    kind, d = store.kind_of(f), _body(request)
    if kind not in ("doc", "slides", "sheet") or not store.native(f):
        raise store.OfficeError("Only documents, spreadsheets and presentations can be a template.")
    content = clean(kind, d["content"]) if isinstance(d.get("content"), dict) else store.load(f)
    content.pop("hanns", None)
    new = store.new_office(request.user, _own_folder(request.user, True), kind, str(d.get("name") or f.name.rsplit(".", 1)[0])[:120], content)
    return JsonResponse({"ok": True, "file": _file_info(new)})


@require_POST
@_who
def api_pen(request):
    """A wish for the pen (pen.py): write, rework or format. → the number of the draft"""
    from . import pen
    d = _body(request)
    f, _lv = store.get_file(request.user, d.get("file"), need="edit")
    if store.kind_of(f) != ("slides" if d.get("job") in ("deck", "slides", "redo", "notes", "design") else "doc"):
        raise store.OfficeError("This file is of another kind.")
    try:
        return JsonResponse({"ok": True, "id": pen.ask(request.user, f, d)})
    except pen.Nope as e:
        raise store.OfficeError(str(e)) from None


@_who
def api_pen_draft(request, tid):
    from . import pen
    if request.method == "POST":
        pen.stop(request.user, tid)
        return JsonResponse({"ok": True})
    return JsonResponse({"ok": True, **pen.told(request.user, tid)})


@_who
def api_like(request):
    """How a person likes it: looks they kept, and what the pen should always mind"""
    from . import looks, pen
    if request.method == "POST":
        d, more = _body(request), {}
        if "always" in d:
            more["always"] = str(d.get("always") or "").strip()[:800]
        if isinstance(d.get("looks"), list):
            more["looks"] = [{"name": str(x.get("name") or "My look")[:40], "look": looks.clean(x.get("look"))} for x in d["looks"][:12] if isinstance(x, dict) and looks.clean(x.get("look"))]
        if isinstance(d.get("themes"), list):
            more["themes"] = [{"name": str(x.get("name") or "My theme")[:40], "theme": x["theme"] if x.get("theme") in looks.themes() else "emerald", "own": looks.clean_theme(x.get("own"))} for x in d["themes"][:12] if isinstance(x, dict)]
        pen.like(request.user, **more)
    return JsonResponse({"ok": True, "like": pen.liked(request.user)})


@require_POST
@_who
def api_ideas(request):
    """Other ways to lay out a slide; no AI in it"""
    from . import compose
    from .html import sanitize
    d = _body(request)
    one = {"slides": [d.get("slide") if isinstance(d.get("slide"), dict) else {}]}
    _clean_slides(one, re.compile(r"^/api/v1/files/files/[0-9a-f-]{32,36}/content\?inline=1$|^data:image/"), sanitize)
    got, rest = compose.ideas(one["slides"][0], 1)
    return JsonResponse({"ok": True, "ideas": got, "rest": rest})


@require_POST
@_who
def api_new(request):
    d = _body(request) if request.content_type == "application/json" else request.POST
    kind = d.get("kind")
    if kind not in store.KINDS:
        raise store.OfficeError("Unknown kind of document.")
    folder = store.folder_for(request.user, d.get("folder"))
    if kind == "design":
        from .design import blank
        content, name = blank(d), "Untitled design"
    else:
        content, name = _start(request.user, kind, str(d.get("template") or "blank"))
    f = store.new_office(request.user, folder, kind, d.get("name") or name, content)
    if request.content_type != "application/json":
        return redirect(store.editor_url(f))
    return JsonResponse({"ok": True, "file": _file_info(f), "url": store.editor_url(f)})


@require_POST
@_who
def api_import(request):
    """A Word, Excel, PowerPoint, CSV or Markdown file → an EasyOffice document next to it (the original stays)."""
    d = _body(request)
    f, _lv = store.get_file(request.user, d.get("file"))
    ext = media.ext_of(f.name)
    kind = IMPORTS.get(ext)
    if not kind:
        raise store.OfficeError("EasyOffice opens Word, Excel, PowerPoint, OpenDocument, CSV, Markdown and text files.")
    data = storage.read_bytes(f.blob)
    try:
        if kind == "doc":
            from .html import import_doc
            content = import_doc(data, ext)
        elif kind == "sheet":
            from .xl import import_sheet
            content = import_sheet(data, ext)
        else:
            from .deck import import_deck
            content = import_deck(data, ext)
    except ValueError as e:
        raise store.OfficeError(str(e) or "This file could not be read.") from e
    except Exception as e:                # a damaged or unusual file: say so instead of failing
        log.warning("office import of %s failed: %s", f.pk, e)
        raise store.OfficeError(f"“{f.name}” could not be read. It may be damaged, or saved in an older format.") from e
    folder = store.folder_for(request.user, str(f.folder_id))
    new = store.new_office(request.user, folder, kind, f.name.rsplit(".", 1)[0], content)
    return JsonResponse({"ok": True, "file": _file_info(new), "url": store.editor_url(new)})


EXPORTS = {"doc": ("pdf", "docx", "md", "html", "txt"), "sheet": ("pdf", "xlsx", "csv"), "slides": ("pdf", "pptx")}
MIMES = {"pdf": "application/pdf", "csv": "text/csv", "md": "text/markdown", "html": "text/html", "txt": "text/plain",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def export_bytes(kind, content, fmt, title="", sheet=None):
    if kind == "doc":
        from . import html
        return {"pdf": html.to_pdf, "docx": html.to_docx, "md": html.to_markdown, "html": html.to_html_file,
                "txt": html.to_text}[fmt](content, title)
    if kind == "sheet":
        from . import xl
        if fmt == "csv":
            return xl.to_csv(content, sheet)
        return {"pdf": xl.to_pdf, "xlsx": xl.to_xlsx}[fmt](content, title)
    from . import deck
    return {"pdf": deck.to_pdf, "pptx": deck.to_pptx}[fmt](content, title)


@_who
def api_export(request, fid, fmt):
    """Download as PDF, Word, Excel, PowerPoint, CSV, Markdown — or (POST) save that copy next to the original."""
    f, _lv = store.get_file(request.user, fid)
    kind = store.kind_of(f)
    if fmt not in EXPORTS.get(kind, ()):
        raise Http404
    content = _body(request).get("content") if request.method == "POST" else None
    content = clean(kind, content) if isinstance(content, dict) else store.load(f)
    stem = f.name.rsplit(".", 1)[0]
    sheet = request.GET.get("sheet")
    from .html import as_user
    with as_user(request.user):
        data = export_bytes(kind, content, fmt, stem, int(sheet) if sheet and sheet.isdigit() else None)
    if request.GET.get("save") == "1":
        folder = store.folder_for(request.user, str(f.folder_id))
        new = store.create(request.user, folder, f"{stem}.{fmt}", data, MIMES[fmt], via="office")
        return JsonResponse({"ok": True, "file": _file_info(new), "folder": str(new.folder_id)})
    r = HttpResponse(data, content_type=MIMES[fmt])
    from apps.files.api import _cd
    r["Content-Disposition"] = _cd(f"{stem}.{fmt}", request.GET.get("inline") == "1" and fmt == "pdf")
    return r


@_who
def api_files(request):
    """Files to pick from (pictures for a document, a sheet to chart, PDFs to merge…): the person's recent ones."""
    q = (request.GET.get("q") or "").strip()
    kinds = [k for k in (request.GET.get("kinds") or "").split(",") if k]
    qs = access.visible_files(request.user).filter(trashed_at=None)
    if kinds:
        qs = qs.filter(kind__in=kinds)
    if q:
        qs = qs.filter(name__icontains=q)
    return JsonResponse({"files": [{"id": str(x.pk), "name": x.name, "kind": x.kind, "size": x.size,
                                    "updated": x.updated.isoformat(), "thumb": x.blob.preview == "yes"}
                                   for x in qs.select_related("blob").order_by("-updated")[:60]]})


@_who
def api_image(request):
    """A picture pasted or dropped into a document or a slide: kept in Files (“Pictures in documents”)."""
    if request.method != "POST" or not request.FILES.get("image"):
        raise store.OfficeError("No picture.")
    up = request.FILES["image"]
    if up.size > 15 * 1024 * 1024:
        raise store.OfficeError("That picture is larger than 15 MB.")
    data = up.read()
    if not re.match(rb"^(\x89PNG|\xff\xd8\xff|GIF8|RIFF....WEBP)", data[:12], re.S):
        raise store.OfficeError("Use a PNG, JPEG, GIF or WebP picture.")
    from apps.files.models import Folder
    from apps.files.services import ops
    root = access.personal_root(request.user)
    d = Folder.objects.filter(parent=root, name="Pictures in documents", trashed_at=None).first() or \
        ops.make_folder(root, "Pictures in documents", request.user, unique=False)
    f = store.create(request.user, d, up.name or "picture.png", data, media.mime_of(up.name or "x.png"))
    return JsonResponse({"ok": True, "id": str(f.pk), "url": f"/api/v1/files/files/{f.pk}/content?inline=1"})


def _table_rows(f):
    """The rows of a table file (an EasyOffice spreadsheet, Excel, OpenDocument or CSV): [[cell, …], …]"""
    ext = media.ext_of(f.name)
    from . import xl
    if ext == "ehsheet":
        book = store.load(f)
    elif ext in ("xlsx", "ods", "csv", "tsv"):
        book = xl.import_sheet(storage.read_bytes(f.blob), ext)
    else:
        raise store.OfficeError("Choose a spreadsheet (Sheets, Excel, OpenDocument or CSV) with the names in its first row.")
    sheets = book.get("sheets") or []
    return xl.grid(sheets[int(book.get("active") or 0) % len(sheets)]) if sheets else []


@require_POST
@_who
def api_merge(request, fid):
    """Mail merge: the document once for every row of a spreadsheet, {{Name}} filled in from the row → one PDF."""
    import html as H
    from pypdf import PdfReader, PdfWriter
    from . import html as doc
    f, _lv = store.get_file(request.user, fid)
    if store.kind_of(f) != "doc":
        raise store.OfficeError("Mail merge works on documents.")
    d = _body(request)
    src, _l2 = store.get_file(request.user, d.get("source"))
    rows = _table_rows(src)
    if len(rows) < 2:
        raise store.OfficeError("The spreadsheet needs a first row of names and at least one row under it.")
    content = clean("doc", d["content"]) if isinstance(d.get("content"), dict) else store.load(f)
    head = [str(h).strip().lower() for h in rows[0]]
    fields = re.compile(r"\{\{\s*([^{}]{1,60}?)\s*\}\}")
    w, made = PdfWriter(), 0
    for row in rows[1:501]:
        if not any(str(x).strip() for x in row):
            continue
        vals = {h: (str(row[i]) if i < len(row) else "") for i, h in enumerate(head) if h}

        def fill(text, esc=True):
            return fields.sub(lambda m: (H.escape(vals.get(m.group(1).strip().lower(), ""), quote=False) if esc
                                         else vals.get(m.group(1).strip().lower(), "")), text or "")
        one = dict(content, html=fill(content.get("html")), header=fill(content.get("header"), False),
                   footer=fill(content.get("footer"), False))
        with doc.as_user(request.user):
            pdf = doc.to_pdf(one, f.name)
        for page in PdfReader(io.BytesIO(pdf)).pages:
            w.add_page(page)
        made += 1
    if not made:
        raise store.OfficeError("No rows to merge.")
    out = io.BytesIO()
    w.write(out)
    stem = f.name.rsplit(".", 1)[0]
    new = store.create(request.user, store.folder_for(request.user, str(f.folder_id)), f"{stem} (merged, {made}).pdf",
                       out.getvalue(), "application/pdf", via="office")
    return JsonResponse({"ok": True, "file": _file_info(new), "count": made, "folder": str(new.folder_id)})


@_who
def api_fields(request):
    """The first row of a spreadsheet (the field names for a mail merge)."""
    src, _lv = store.get_file(request.user, request.GET.get("file"))
    rows = _table_rows(src)
    return JsonResponse({"ok": True, "fields": [str(h) for h in (rows[0] if rows else []) if str(h).strip()],
                         "rows": max(0, len(rows) - 1), "sample": [str(x) for x in (rows[1] if len(rows) > 1 else [])]})


@_who
def api_qr(request):
    """A QR code picture for any text (slides, documents)."""
    import qrcode
    b = io.BytesIO()
    qrcode.make((request.GET.get("t") or " ")[:900], border=1, box_size=10).save(b, "PNG")
    r = HttpResponse(b.getvalue(), content_type="image/png")
    r["Cache-Control"] = "private, max-age=86400"
    return r


# ─────────────────────────── presenting live: the audience follows on their phones ───────────────────────────
LIVE_HOURS = 4


def _live_key(fid):
    return f"office:live:{fid}"


@_who
def api_live(request, fid):
    """The presenter says which slide is showing (POST {slide, on}); a link and QR let the audience follow."""
    import secrets
    from django.core.cache import cache
    f, _lv = store.get_file(request.user, fid)
    if store.kind_of(f) != "slides":
        raise store.OfficeError("Only presentations can be followed live.")
    key = _live_key(f.pk)
    cur = cache.get(key) or {}
    if request.method == "POST":
        d = _body(request)
        if d.get("on") is False:
            if cur.get("token"):
                cache.delete(f"office:livetok:{cur['token']}")
            cache.delete(key)
            return JsonResponse({"ok": True, "on": False})
        if not cur.get("token"):
            cur = {"token": secrets.token_urlsafe(9), "slide": 0}
            cache.set(f"office:livetok:{cur['token']}", str(f.pk), LIVE_HOURS * 3600)
        cur["by"] = request.user.pk                       # pictures are shown as this person may see them
        cur["slide"] = max(0, int(d.get("slide") or 0))
        cur["black"] = bool(d.get("black"))
        cache.set(key, cur, LIVE_HOURS * 3600)
        cache.set(f"office:livetok:{cur['token']}", str(f.pk), LIVE_HOURS * 3600)
    from apps.files.api import _public_base
    url = _public_base(request) + f"/f/live/{cur['token']}/" if cur.get("token") else ""
    return JsonResponse({"ok": True, "on": bool(cur.get("token")), "slide": cur.get("slide", 0), "url": url})


def _live_file(token):
    from django.core.cache import cache
    from apps.files.models import File
    fid = cache.get(f"office:livetok:{token}")
    f = File.objects.filter(pk=fid, trashed_at=None).select_related("blob").first() if fid else None
    if f is None:
        raise Http404("This presentation is not live any more.")
    return f


def live_watch(request, token):
    try:
        f = _live_file(token)
    except Http404:
        return render(request, "office/live.html", {"gone": True, "title": "Presentation"}, status=404)
    content = store.load(f)
    return render(request, "office/live.html", {"title": f.name.rsplit(".", 1)[0], "boot": {
        "token": token, "content": _public_deck(content, token), "title": f.name.rsplit(".", 1)[0]}})


def _public_deck(content, token):
    """The deck for people without an account: pictures come through the live link (only those in the deck)."""
    out = json.loads(json.dumps(content))
    for s in out.get("slides") or []:
        for k in ("notes",):
            s.pop(k, None)
            if isinstance(s.get("hn"), dict):
                s["hn"].pop(k, None)
        # what only the speaker may see: his text, and what he brings up later
        s["els"] = [e for e in s.get("els") or [] if not (isinstance(e.get("hn"), dict) and (e["hn"].get("objectType") == "teleprompter" or e["hn"].get("type") == "focus"))]
        for e in s.get("els") or []:
            m = re.match(r"^/api/v1/files/files/([0-9a-f-]{36})/content\?inline=1$", str(e.get("src") or ""))
            if m and token:
                e["src"] = f"/f/live/{token}/img/{m.group(1)}/"
    return out


def live_state(request, token):
    from django.core.cache import cache
    f = _live_file(token)
    cur = cache.get(_live_key(f.pk)) or {}
    r = JsonResponse({"ok": True, "slide": cur.get("slide", 0), "black": cur.get("black", False), "rev": f.version_no})
    r["Cache-Control"] = "no-store"
    return r


def live_deck(request, token):
    f = _live_file(token)
    return JsonResponse({"ok": True, "content": _public_deck(store.load(f), token), "rev": f.version_no})


def live_img(request, token, img):
    from apps.files.models import File
    f = _live_file(token)
    if f"/api/v1/files/files/{img}/content?inline=1" not in json.dumps(store.load(f)):
        raise Http404
    from django.contrib.auth import get_user_model
    from django.core.cache import cache
    pic = File.objects.filter(pk=img, trashed_at=None, kind="image").select_related("blob", "folder").first()
    by = get_user_model().objects.filter(pk=(cache.get(_live_key(f.pk)) or {}).get("by")).first()
    if pic is None or by is None or not access.can(access.file_level(by, pic), "view") or not media.inline_ok(pic.mime):
        raise Http404
    r = HttpResponse(storage.read_bytes(pic.blob), content_type=pic.mime)
    r["Cache-Control"] = "private, max-age=3600"
    return r


def live_qr(request, token):
    import qrcode
    _live_file(token)
    b = io.BytesIO()
    qrcode.make((request.GET.get("t") or " ")[:600], border=1, box_size=10).save(b, "PNG")
    return HttpResponse(b.getvalue(), content_type="image/png")


live_urlpatterns = [
    path("<str:token>/", live_watch),
    path("<str:token>/state/", live_state),
    path("<str:token>/deck/", live_deck),
    path("<str:token>/qr/", live_qr),
    path("<str:token>/img/<str:img>/", live_img),
]


@_who
def api_upload(request):
    """A file from this device into Files (the PDF tools and the pickers): into the folder asked for, else My files."""
    if request.method != "POST" or not request.FILES.get("file"):
        raise store.OfficeError("No file.")
    up = request.FILES["file"]
    if up.size > 150 * 1024 * 1024:
        raise store.OfficeError("Up to 150 MB here. Upload larger files in Files.")
    folder = store.folder_for(request.user, request.POST.get("folder"))
    f = store.create(request.user, folder, up.name or "file", up.read(), media.mime_of(up.name or "file", up.content_type or ""),
                     via="office")
    return JsonResponse({"ok": True, "file": _file_info(f)})


from .design import urls as design_urls  # noqa: E402 (it uses what is defined above)

urlpatterns = [
    *design_urls(),
    path("", home),
    path("open/<str:fid>/", open_file),
    path("doc/<str:fid>/", _editor("doc")),
    path("sheet/<str:fid>/", _editor("sheet")),
    path("slides/<str:fid>/", _editor("slides")),
    path("design/<str:fid>/", _editor("design")),
    *function_urls(_who, _body),
    path("api/new/", api_new),
    path("api/import/", api_import),
    path("api/files/", api_files),
    path("api/image/", api_image),
    path("api/upload/", api_upload),
    path("api/fields/", api_fields),
    path("api/qr.png", api_qr),
    path("api/pen/", api_pen),
    path("api/pen/<str:tid>/", api_pen_draft),
    path("api/like/", api_like),
    path("api/ideas/", api_ideas),
    path("api/template/<str:kind>/<str:key>/", api_template),
    path("api/<str:fid>/", api_file),
    path("api/<str:fid>/template/", api_keep),
    path("api/<str:fid>/export/<str:fmt>/", api_export),
    path("api/<str:fid>/merge/", api_merge),
    path("api/<str:fid>/live/", api_live),
]
