"""The other file tools: pictures (size, format, privacy, mark), names, sorting into folders, doubles and clean-up,
comparing two files, cutting a big file into parts and putting them together again."""
import datetime
import difflib
import io
import re
from pathlib import Path

from django.db.models import Count
from django.utils import timezone

from .. import media, storage
from ..access import personal_root
from ..models import File, Folder
from . import archives, ops
from .ops import OpError

PIC = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif", "avif"}
OUT = {"jpg": ("JPEG", ".jpg"), "png": ("PNG", ".png"), "webp": ("WEBP", ".webp")}


# ------------------------------------------------------------------ pictures
def picture(data, name, p):
    """One picture changed as asked → (bytes, name). p: size, percent, format, quality, rotate, gray, clean, mark, mark_at"""
    from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
    try:
        im = Image.open(io.BytesIO(data))
        fmt = {"JPEG": "jpg", "WEBP": "webp"}.get(im.format, "png")
        exif = im.info.get("exif")
        icc = im.info.get("icc_profile")
        im = ImageOps.exif_transpose(im)
        im.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        raise OpError(f"{name}: this picture cannot be read.") from e
    w, h = im.size
    if int(p.get("rotate") or 0) % 360:
        im = im.rotate(-(int(p["rotate"]) % 360), expand=True)
        w, h = im.size
    k = 1.0
    if p.get("size"):
        k = min(1.0, max(16, int(p["size"])) / max(w, h))
    elif p.get("percent"):
        k = max(1, min(int(p["percent"]), 200)) / 100
    if k != 1.0:
        im = im.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
    if p.get("gray"):
        im = ImageOps.grayscale(im)
    text = str(p.get("mark") or "").strip()[:80]
    if text:
        im = im.convert("RGBA")
        size = max(12, round(max(im.size) / 28))
        font = ImageFont.load_default(size)
        layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        box = d.textbbox((0, 0), text, font=font)
        tw, th, m = box[2], box[3], size
        spots = {"center": [((im.width - tw) / 2, (im.height - th) / 2)], "bottom-left": [(m, im.height - th - m)]}.get(p.get("mark_at"))
        if p.get("mark_at") == "tiles":
            spots = [(x, y) for i, y in enumerate(range(m, im.height, max(1, th * 5))) for x in range(m - (i % 2) * (tw // 2), im.width, max(1, round(tw * 1.6)))][:2000]
        for at in spots or [(im.width - tw - m, im.height - th - m)]:
            d.text(at, text, font=font, fill=(255, 255, 255, 170), stroke_width=max(1, size // 18), stroke_fill=(0, 0, 0, 110))
        im = Image.alpha_composite(im, layer)
    out = p.get("format") if p.get("format") in OUT else fmt
    pil, ext = OUT[out]
    if out == "jpg" and im.mode != "L":
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        im = im.convert("RGB")
    q = max(20, min(int(p.get("quality") or 85), 98))
    kw = {"jpg": {"quality": q, "optimize": True, "progressive": True}, "webp": {"quality": q, "method": 4}, "png": {"optimize": True}}[out]
    if icc and im.mode in ("RGB", "RGBA"):
        kw["icc_profile"] = icc
    if exif and not p.get("clean") and out in ("jpg", "webp"):
        ex = Image.Exif()
        ex.load(exif)
        ex[0x0112] = 1                                        # it stands upright now
        kw["exif"] = ex.tobytes()
    b = io.BytesIO()
    im.save(b, pil, **kw)
    stem = name.rsplit(".", 1)[0] if "." in name else name
    keep_ext = media.ext_of(name) == "jpeg" and out == "jpg"
    return b.getvalue(), stem + (".jpeg" if keep_ext else ext)


def pictures(user, files, p, folder=None, tick=lambda n: None):
    """Change many pictures. how "new": new files next to them (or in `folder`); "version": a new version of each."""
    made, skipped, before, after = [], [], 0, 0
    for f in files:
        if media.ext_of(f.name) not in PIC:
            skipped.append(f"{f.name}: not a photo the box can change")
            tick(f.size)
            continue
        try:
            data = storage.read_bytes(f.blob)
            out, name = picture(data, f.name, p)
            same = media.ext_of(name) == media.ext_of(f.name)
            dest = folder or f.folder
            replace = f if p.get("how") == "version" and same else None
            if replace is None and same and dest.pk == f.folder_id:
                stem, _, ext = name.rpartition(".")
                name = f"{stem} ({p.get('suffix') or 'edited'}).{ext}"
            drive, tmp = archives.temp(dest, len(out))
            Path(tmp).write_bytes(out)
            made.append(archives.keep(user, dest, name, drive, tmp, replace=replace, note="picture tools"))
            before, after = before + len(data), after + len(out)
        except ops.Frozen:
            raise
        except (OpError, storage.StorageError) as e:
            skipped.append(str(e))
        tick(f.size)
    if not made:
        raise OpError(skipped[0] if skipped else "Choose pictures.")
    return made, skipped, before, after


# ------------------------------------------------------------------ names
def new_names(files, p):
    """[(File, new name)] for many files at once. p: find, replace, case, pattern ("{name}", "{n}", "{date}"), start, digits"""
    out = []
    start, digits = int(p.get("start") or 1), max(1, min(int(p.get("digits") or 2), 6))
    pattern, find = str(p.get("pattern") or "").strip(), str(p.get("find") or "")
    for i, f in enumerate(files):
        stem, dot, ext = f.name.rpartition(".")
        if not dot or not stem:
            stem, ext = f.name, ""
        if find:
            stem = re.sub(re.escape(find), lambda _m: str(p.get("replace") or ""), stem, flags=0 if p.get("exact") else re.I)
        when = timezone.localtime(f.taken_at or f.created)
        if pattern:
            words = {"name": stem, "n": str(start + i).zfill(digits), "date": when.strftime("%Y-%m-%d"),
                     "time": when.strftime("%H-%M"), "folder": f.folder.name}
            stem = re.sub(r"\{(name|n|date|time|folder)\}", lambda m, w=words: w[m.group(1)], pattern)
        stem = {"lower": stem.lower(), "upper": stem.upper(), "title": stem.title()}.get(p.get("case"), stem)
        if p.get("spaces"):
            stem = re.sub(r"[\s_]+", "-", stem.strip())
        try:
            out.append((f, ops.clean_name(stem + (f".{ext}" if ext else ""))))
        except OpError:
            out.append((f, f.name))
    return out


# ------------------------------------------------------------------ sorting into folders
def sort_into(user, folder, by):
    """The loose files of a folder go into sub-folders: by month, by kind, by ending, or by first letter."""
    names = {"image": "Photos", "video": "Videos", "audio": "Music and recordings", "doc": "Documents", "sheet": "Spreadsheets",
             "slides": "Presentations", "pdf": "PDF", "archive": "Archives", "code": "Text and code", "other": "Other"}
    moved, places = 0, set()
    for f in list(folder.files.filter(trashed_at=None)):
        when = timezone.localtime(f.taken_at or f.created)
        place = {"month": when.strftime("%Y/%m %B"), "year": when.strftime("%Y"), "kind": names.get(f.kind, "Other"),
                 "ending": (media.ext_of(f.name) or "no ending").upper(), "letter": (f.name[:1].upper() if f.name[:1].isalnum() else "#")}.get(by)
        if place is None:
            raise OpError("Choose how to sort.")
        ops.move_file(f, ops.ensure_path(folder, place, user))
        places.add(place)
        moved += 1
    return moved, sorted(places)


# ------------------------------------------------------------------ clean-up
def _own(user):
    """The person's own files in My files and team folders (chat attachments stay with their chat)."""
    return File.objects.filter(owner=user, trashed_at=None).exclude(folder__space="chat").select_related("folder", "blob")


def doubles(user, limit=200):
    groups = _own(user).filter(size__gt=0).values("blob__sha256", "size").annotate(n=Count("id")).filter(n__gt=1).order_by("-size")[:limit]
    out = []
    for g in groups:
        rows = list(_own(user).filter(blob__sha256=g["blob__sha256"], size=g["size"]).order_by("created"))
        out.append({"size": g["size"], "files": rows})
    out.sort(key=lambda g: -g["size"] * (len(g["files"]) - 1))
    return out


def cleanup(user):
    root = personal_root(user)
    ids = ops.folder_tree_ids(root)
    full = set(File.objects.filter(folder_id__in=ids, trashed_at=None).values_list("folder_id", flat=True))
    parents = set(Folder.objects.filter(pk__in=ids, trashed_at=None).values_list("parent_id", flat=True))
    empty = Folder.objects.filter(pk__in=[i for i in ids if i not in full and i not in parents and i != root.pk])[:100]
    old = timezone.now() - datetime.timedelta(days=365)
    return {"doubles": doubles(user), "empty": list(empty),
            "large": list(_own(user).filter(size__gt=50 * 1024 ** 2).order_by("-size")[:30]),
            "old": list(_own(user).filter(updated__lt=old, size__gt=1024 ** 2).order_by("-size")[:30])}


# ------------------------------------------------------------------ comparing
def words_of(f):
    """The lines of a file as the viewer reads them: text, Word, Excel, PDF…"""
    from .. import peek
    if f.kind == "pdf":
        from apps.office import pdftools
        t = pdftools.text(storage.read_bytes(f.blob))
        pages = t if isinstance(t, list) else [t]
        return [ln.rstrip() for pg in pages for ln in str(pg.get("text") if isinstance(pg, dict) else pg).split("\n")]
    d = peek.peek(f.blob, f.name, f.kind)
    if d["type"] in ("text", "markdown"):
        return d["text"].split("\n")
    if d["type"] == "doc":
        return [ln for b in d["blocks"] for ln in ([" | ".join(r) for r in b["rows"]] if b.get("rows") else [b.get("text", "")])]
    if d["type"] == "table":
        return [ln for s in d["sheets"] for ln in [f"— {s['name']} —"] + [" | ".join(str(c) for c in r).rstrip(" |") for r in s["rows"]]]
    if d["type"] == "slides":
        return [ln for s in d["slides"] for ln in [s["title"]] + s["lines"]]
    raise OpError(f"“{f.name}” has no text to compare.")


def compare(a, b):
    """Two files line by line → {"same": bool, "rows": [[kind, line in a, text, line in b, text]], …}"""
    if a.blob.sha256 == b.blob.sha256:
        return {"same": True, "exact": True, "rows": [], "added": 0, "removed": 0, "changed": 0}
    x, y = words_of(a)[:20000], words_of(b)[:20000]
    rows, n = [], {"insert": 0, "delete": 0, "replace": 0}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=len(x) + len(y) > 4000).get_opcodes():
        if tag == "equal":
            if i2 - i1 > 8:                                   # long equal stretches are folded
                rows += [["equal", i + 1, x[i], j1 + i - i1 + 1, x[i]] for i in range(i1, i1 + 3)]
                rows.append(["skip", 0, f"{i2 - i1 - 6} equal lines", 0, ""])
                rows += [["equal", i + 1, x[i], j1 + i - i1 + 1, x[i]] for i in range(i2 - 3, i2)]
            else:
                rows += [["equal", i + 1, x[i], j1 + i - i1 + 1, x[i]] for i in range(i1, i2)]
            continue
        n[tag] += max(i2 - i1, j2 - j1)
        for k in range(max(i2 - i1, j2 - j1)):
            i, j = i1 + k, j1 + k
            rows.append([tag, i + 1 if i < i2 else 0, x[i] if i < i2 else "", j + 1 if j < j2 else 0, y[j] if j < j2 else ""])
    return {"same": not any(n.values()), "exact": False, "rows": rows[:6000], "cut": len(rows) > 6000,
            "added": n["insert"], "removed": n["delete"], "changed": n["replace"]}


# ------------------------------------------------------------------ parts
def split(user, f, mb, tick=lambda n: None):
    """A big file as "name.001", "name.002"… (7-Zip and HJSplit join them too) in a folder next to it."""
    size = max(1, int(mb)) * 1024 ** 2
    n = -(-f.size // size)
    if n < 2:
        raise OpError("The file is already smaller than one part.")
    if n > 999:
        raise OpError("That makes more than 999 parts. Choose larger parts.")
    dest, made = ops.make_folder(f.folder, f"{f.name} (parts)", user), []
    with storage.open_blob(f.blob) as r:
        for i in range(1, n + 1):
            drive, tmp = archives.temp(dest, size)
            try:
                left = size
                with open(tmp, "wb") as w:
                    while left:
                        b = r.read(min(1024 * 1024, left))
                        if not b:
                            break
                        w.write(b)
                        left -= len(b)
                        tick(len(b))
                made.append(archives.keep(user, dest, f"{f.name}.{i:03d}", drive, tmp))
            finally:
                Path(tmp).unlink(missing_ok=True)
    return dest, made


def join(user, files, tick=lambda n: None):
    parts = {}
    for f in files:
        m = re.fullmatch(r"(.+)\.(\d{3})", f.name)
        if not m:
            raise OpError(f"“{f.name}” is not a part (parts end in .001, .002, …).")
        parts[int(m.group(2))] = f
    stems = {f.name[:-4] for f in files}
    if len(stems) != 1:
        raise OpError("Choose the parts of one file only.")
    missing = [i for i in range(1, max(parts) + 1) if i not in parts]
    if missing:
        raise OpError(f"Part {missing[0]:03d} is missing.")
    folder = files[0].folder
    drive, tmp = archives.temp(folder, sum(f.size for f in files))
    try:
        with open(tmp, "wb") as w:
            for i in sorted(parts):
                with storage.open_blob(parts[i].blob) as r:
                    for b in archives.chunks(r, 1024 * 1024):
                        w.write(b)
                        tick(len(b))
        return archives.keep(user, folder, stems.pop(), drive, tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)
