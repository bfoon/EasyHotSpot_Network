"""PDF tools pages (/files/pdf/): every result is a new file next to the first source; the sources stay as they were."""
import json

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

from apps.files import media, storage
from apps.files.services import ops

from . import pdftools as T
from . import store
from .views import _file_info, _who

MAX_SOURCE = 250 * 1024 * 1024
IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "heic"}

TOOLS = [
    ("organize", "bi-grid-3x3-gap", "Organize pages", "Reorder, turn, remove, copy and insert pages — from one PDF or several."),
    ("merge", "bi-union", "Merge", "Several PDFs (and pictures) into one, in the order you choose."),
    ("extract", "bi-box-arrow-up-right", "Extract pages", "The pages you pick, as a new PDF."),
    ("remove", "bi-file-earmark-minus", "Remove pages", "The same PDF without the pages you pick."),
    ("rotate", "bi-arrow-clockwise", "Rotate", "Turn some pages, or all of them."),
    ("split", "bi-scissors", "Split", "Into ranges, every few pages, or one file per page."),
    ("compress", "bi-file-zip", "Compress", "A smaller PDF for WhatsApp and email."),
    ("topdf", "bi-file-earmark-pdf", "Convert to PDF", "Word, Excel, PowerPoint, OpenDocument, CSV, Markdown, text and pictures."),
    ("images", "bi-images", "PDF to pictures", "Every page as a PNG or JPEG picture."),
    ("text", "bi-file-text", "PDF to text", "The words of a PDF, as a text file."),
    ("watermark", "bi-droplet-half", "Watermark", "CONFIDENTIAL, DRAFT, PAID — across every page."),
    ("numbers", "bi-123", "Page numbers", "Page 1 of 12, where you want it."),
    ("headerfooter", "bi-layout-text-window", "Header & footer", "A line of text at the top or bottom of every page."),
    ("redact", "bi-eraser-fill", "Redact", "Black out what must not be seen — for real."),
    ("protect", "bi-lock", "Protect", "Needs a password to open."),
    ("unlock", "bi-unlock", "Unlock", "Remove the password (you need to know it)."),
    ("properties", "bi-tags", "Properties", "Title, author, subject, keywords."),
    ("sign", "bi-pen", "Sign", "Send it for signing with EasySign."),
]


@_who
def page(request):
    return render(request, "office/pdf.html", {
        "title": "PDF tools", "tools": TOOLS, "lo": bool(T.soffice()), "gs": bool(__import__("shutil").which("gs")),
        "boot": {"file": request.GET.get("file", ""), "tool": request.GET.get("tool", ""),
                 "files": [x for x in request.GET.get("files", "").split(",") if x]}})


def _source(user, fid):
    f, _lv = store.get_file(user, fid)
    if f.size > MAX_SOURCE:
        raise store.OfficeError(f"“{f.name}” is larger than 250 MB.")
    return f, storage.read_bytes(f.blob)


def _stem(f):
    return f.name.rsplit(".", 1)[0] if "." in f.name else f.name


def _save(user, near, name, data, mime="application/pdf", folder=None):
    d = folder or store.folder_for(user, str(near.folder_id))
    return store.create(user, d, name, data, mime, via="pdf-tools")


def _new_folder(user, near, name):
    d = store.folder_for(user, str(near.folder_id))
    return ops.make_folder(d, name, user)


@_who
def api_info(request):
    f, data = _source(request.user, request.GET.get("file"))
    if f.kind != "pdf" and media.ext_of(f.name) != "pdf":
        return JsonResponse({"ok": True, "file": _file_info(f), "pdf": None})
    try:
        return JsonResponse({"ok": True, "file": _file_info(f), "pdf": T.info(data)})
    except T.PdfError as e:
        return JsonResponse({"ok": True, "file": _file_info(f), "pdf": None, "locked": "password" in str(e),
                             "error": str(e)})


@require_POST
@_who
def api_run(request, op):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    u = request.user
    from .html import as_user
    try:
        with as_user(u):
            out = _run(u, op, d)
    except T.PdfError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    return JsonResponse({"ok": True, **out})


def _run(u, op, d):
    ids = d.get("files") or ([d["file"]] if d.get("file") else [])
    if not ids:
        raise T.PdfError("Choose a file first.")
    if len(ids) > 60:
        raise T.PdfError("Up to 60 files at a time.")
    if op == "topdf":
        return _topdf(u, ids, d)
    sources = [_source(u, i) for i in ids]
    first, data = sources[0]
    stem = _stem(first)
    if op in ("organize", "merge", "extract", "remove", "rotate"):
        pdfs, plan = [], d.get("plan")
        for f, b in sources:
            ext = media.ext_of(f.name)
            if ext in IMAGE_EXT:
                b = T.images_to_pdf([b], page="A4")
            elif ext != "pdf":
                b = T.office_to_pdf(b, ext, _stem(f))
            pdfs.append(b)
        if not plan:                                     # merge without a plan: everything, in order
            plan = [{"f": i, "p": p} for i, b in enumerate(pdfs) for p in range(len(T.info(b)["pages"]))]
        out = T.organize(pdfs, plan)
        label = {"merge": "merged", "extract": "pages", "remove": "edited", "rotate": "rotated"}.get(op, "organized")
        name = (d.get("name") or "").strip() or f"{stem} ({label}).pdf"
        return {"file": _file_info(_save(u, first, name if name.lower().endswith(".pdf") else name + ".pdf", out))}
    if op == "split":
        parts = T.split(data, d.get("mode") or "ranges", d.get("spec") or "", d.get("every") or 1)
        folder = _new_folder(u, first, f"{stem} (split)")
        made = [_save(u, first, f"{stem} {suffix}.pdf", b, folder=folder) for suffix, b in parts]
        return {"folder": str(folder.pk), "files": [_file_info(x) for x in made], "count": len(made)}
    if op == "compress":
        out = T.compress(data, d.get("level") or "ebook")
        f = _save(u, first, f"{stem} (smaller).pdf", out)
        return {"file": _file_info(f), "before": len(data), "after": len(out)}
    if op == "protect":
        out = T.protect(data, d.get("password") or "", d.get("owner") or "", bool(d.get("allow_print", True)),
                        bool(d.get("allow_copy")))
        return {"file": _file_info(_save(u, first, f"{stem} (protected).pdf", out))}
    if op == "unlock":
        return {"file": _file_info(_save(u, first, f"{stem} (unlocked).pdf", T.unlock(data, d.get("password") or "")))}
    if op == "watermark":
        out = T.watermark(data, d.get("text") or "", float(d.get("opacity") or 0.18), d.get("color") or "#dc2626",
                          float(d.get("size") or 0), bool(d.get("diagonal", True)))
        return {"file": _file_info(_save(u, first, f"{stem} ({(d.get('text') or 'watermark').strip()[:30].lower()}).pdf", out))}
    if op == "numbers":
        out = T.page_numbers(data, d.get("fmt") or "Page {n} of {total}", d.get("where") or "bottom-center",
                             int(d.get("start") or 1), float(d.get("size") or 10), bool(d.get("skip_first")))
        return {"file": _file_info(_save(u, first, f"{stem} (numbered).pdf", out))}
    if op == "headerfooter":
        out = T.header_footer(data, (d.get("header") or "")[:200], (d.get("footer") or "")[:200])
        return {"file": _file_info(_save(u, first, f"{stem} (header).pdf", out))}
    if op == "properties":
        out = T.properties(data, d.get("title"), d.get("author"), d.get("subject"), d.get("keywords"))
        return {"file": _file_info(_save(u, first, f"{stem}.pdf", out))}
    if op == "redact":
        out = T.redact(data, d.get("boxes") or [])
        return {"file": _file_info(_save(u, first, f"{stem} (redacted).pdf", out))}
    if op == "images":
        pics = T.to_images(data, int(d.get("dpi") or 110), "jpg" if d.get("fmt") == "jpg" else "png")
        folder = _new_folder(u, first, f"{stem} (pictures)")
        made = [_save(u, first, name, b, media.mime_of(name), folder=folder) for name, b in pics]
        return {"folder": str(folder.pk), "count": len(made), "files": [_file_info(x) for x in made[:3]]}
    if op == "text":
        f = _save(u, first, f"{stem}.txt", T.text(data).encode(), "text/plain")
        return {"file": _file_info(f)}
    raise T.PdfError("Unknown tool.")


def _topdf(u, ids, d):
    sources = [_source(u, i) for i in ids]
    pics = [(f, b) for f, b in sources if media.ext_of(f.name) in IMAGE_EXT]
    made = []
    if pics:
        out = T.images_to_pdf([b for _f, b in pics], page=d.get("page") or "fit", margin=float(d.get("margin") or 0))
        made.append(_save(u, pics[0][0], f"{_stem(pics[0][0])}{' and more' if len(pics) > 1 else ''}.pdf", out))
    for f, b in sources:
        ext = media.ext_of(f.name)
        if ext in IMAGE_EXT:
            continue
        if ext not in T.OFFICE_EXT:
            raise T.PdfError(f"“{f.name}” cannot be turned into a PDF.")
        made.append(_save(u, f, f"{_stem(f)}.pdf", T.office_to_pdf(b, ext, _stem(f))))
    return {"file": _file_info(made[0]), "files": [_file_info(x) for x in made], "count": len(made)}


urlpatterns = [
    path("", page),
    path("api/info/", api_info),
    path("api/<str:op>/", api_run),
]

