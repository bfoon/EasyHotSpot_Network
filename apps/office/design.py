"""The Studio: designs (.ehdesign) — flyers, posts, cards, certificates… — drawn in the browser as SVG.

A design is JSON: {"v": 1, "w", "h", "unit", "pages": [{"id", "bg", "els": [...]}], "media": {id: "data:image/…"}}.
Its pictures travel inside it, so a design can be copied, shared and opened anywhere without losing them. While someone
works, the browser sends only the pictures that are new; the ones already stored are put back here (merge_media).

What is drawn is put into other people's pages, so nothing is stored that was not checked: every field has a kind and a
range, colours, paths, fonts and pictures have their patterns, and what is not known is dropped."""
import base64
import io
import re
import secrets

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

HEX = re.compile(r"^#[0-9a-fA-F]{3}([0-9a-fA-F]{3}([0-9a-fA-F]{2})?)?$")
ID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
WORD = re.compile(r"^[A-Za-z0-9 _-]{0,40}$")
PATH = re.compile(r"^[MLHVCSQTAZmlhvcsqtaz\d\s.,e+-]{1,60000}$")
PIC = re.compile(r"^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$")
TYPES = ("text", "shape", "image", "icon", "qr", "draw", "chart")
PAGES, ELS, MEDIA = 200, 600, 200
SIDE = 20000                                             # units: pixels, or tenths of a millimetre


class Bad(ValueError):
    pass


def _n(v, lo, hi, d=0.0):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return d
    if v != v:
        return d
    v = round(max(lo, min(hi, v)), 3)
    return int(v) if v == int(v) else v


def _ink(v, d=None):
    """A colour, "none", or a gradient {"g": [colours], "a": angle, "r": 1 for round}"""
    if isinstance(v, str) and (HEX.match(v) or v == "none"):
        return v
    if isinstance(v, dict) and isinstance(v.get("g"), list):
        g = [c for c in v["g"][:6] if isinstance(c, str) and HEX.match(c)]
        if len(g) > 1:
            return {"g": g, "a": _n(v.get("a"), 0, 360), **({"r": 1} if v.get("r") else {})}
    return d


def _word(v, d=""):
    return v if isinstance(v, str) and WORD.match(v) else d


def _text(v, n):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f\ufffe\uffff]", "", str(v or ""))[:n]


def _shadow(v):
    if not isinstance(v, dict):
        return None
    return {"x": _n(v.get("x"), -500, 500), "y": _n(v.get("y"), -500, 500), "b": _n(v.get("b"), 0, 300), "c": _ink(v.get("c"), "#00000066") if isinstance(v.get("c"), str) else "#00000066"}


def _bg(v, media):
    if not isinstance(v, dict):
        return {"k": "color", "c": "#ffffff"}
    k = v.get("k")
    if k == "image" and v.get("m") in media:
        return {"k": "image", "m": v["m"], "op": _n(v.get("op", 1), 0, 1, 1), "bl": _n(v.get("bl"), 0, 100), "c": _ink(v.get("c"), "#ffffff"),
                "x": _n(v.get("x"), -1, 1), "y": _n(v.get("y"), -1, 1), "z": _n(v.get("z"), 1, 8, 1), "tint": _ink(v.get("tint"), "none")}
    if k == "pattern":
        return {"k": "pattern", "p": _word(v.get("p"), "dots"), "c": _ink(v.get("c"), "#ffffff"), "c2": _ink(v.get("c2"), "#0b7a4b"),
                "c3": _ink(v.get("c3"), "#e2b23c"), "s": _n(v.get("s"), 4, 4000, 60), "op": _n(v.get("op", 1), 0, 1, 1)}
    return {"k": "color", "c": _ink(v.get("c"), "#ffffff")}


def _element(e, media):
    if not isinstance(e, dict) or e.get("t") not in TYPES:
        return None
    t = e["t"]
    out = {"id": e["id"] if isinstance(e.get("id"), str) and ID.match(e["id"]) else "e" + secrets.token_hex(4),
           "t": t, "x": _n(e.get("x"), -SIDE * 2, SIDE * 2), "y": _n(e.get("y"), -SIDE * 2, SIDE * 2), "w": _n(e.get("w"), 1, SIDE * 3, 100),
           "h": _n(e.get("h"), 1, SIDE * 3, 100)}
    if e.get("rot"):
        out["rot"] = _n(e["rot"], -360, 360)
    if e.get("op") is not None:
        out["op"] = _n(e["op"], 0, 1, 1)
    for k in ("lock", "hide", "fx", "fy"):
        if e.get(k):
            out[k] = 1
    if isinstance(e.get("g"), str) and ID.match(e["g"]):
        out["g"] = e["g"]
    if e.get("name"):
        out["name"] = _text(e["name"], 60)
    if e.get("role"):                                   # "title", "sub"…: what it is in a template
        out["role"] = _word(e["role"])
    if e.get("sh"):
        s = _shadow(e["sh"])
        if s:
            out["sh"] = s
    if isinstance(e.get("an"), dict):
        out["an"] = {"k": _word(e["an"].get("k"), "fade"), "d": _n(e["an"].get("d"), 0, 60)}
    for k in ("fill", "color", "stroke", "back"):
        if k in e:
            v = _ink(e[k])
            if v is not None:
                out[k] = v
    for k, lo, hi in (("sw", 0, 400), ("rad", 0, 5000), ("dash", 0, 400), ("size", 1, 4000), ("weight", 100, 900), ("lh", 0.5, 4), ("ls", -100, 400),
                      ("curve", -100, 100), ("vw", 1, SIDE), ("vh", 1, SIDE), ("n", 3, 24), ("cx", -1, 1), ("cy", -1, 1), ("z", 1, 20), ("pad", 0, 1000)):
        if k in e:
            out[k] = _n(e[k], lo, hi, lo)
    for k in ("ital", "under", "upper", "list"):
        if e.get(k):
            out[k] = 1
    if t == "text":
        out["text"], out["font"] = _text(e.get("text"), 20000), _word(e.get("font"), "Inter") or "Inter"
        out["align"] = e["align"] if e.get("align") in ("left", "center", "right") else "left"
        if e.get("va") in ("middle", "bottom"):
            out["va"] = e["va"]
        fx = e.get("effect")
        if isinstance(fx, dict) and _word(fx.get("k")):
            out["effect"] = {"k": _word(fx["k"]), "c": _ink(fx.get("c"), "#000000") if isinstance(fx.get("c"), str) else "#000000", "v": _n(fx.get("v", 50), 0, 100, 50)}
    elif t == "shape":
        out["s"] = _word(e.get("s"), "rect")
    elif t == "image":
        if e.get("m") not in media:
            return None
        out["m"] = e["m"]
        if _word(e.get("mask")):
            out["mask"] = _word(e["mask"])
        f = e.get("f")
        if isinstance(f, dict):
            ff = {k: _n(f[k], lo, hi) for k, lo, hi in (("b", -100, 100), ("c", -100, 100), ("s", -100, 100), ("h", -180, 180), ("bl", 0, 100), ("w", -100, 100), ("v", 0, 100)) if f.get(k)}
            if isinstance(f.get("duo"), list) and len(f["duo"]) == 2 and all(isinstance(c, str) and HEX.match(c) for c in f["duo"]):
                ff["duo"] = f["duo"]
            if ff:
                out["f"] = ff
    elif t == "icon":
        out["i"] = _word(e.get("i"), "star")
    elif t == "qr":
        out["text"] = _text(e.get("text"), 900)
    elif t == "draw":
        if not isinstance(e.get("d"), str) or not PATH.match(e["d"]):
            return None
        out["d"] = e["d"]
    elif t == "chart":
        c = e.get("chart") if isinstance(e.get("chart"), dict) else {}
        out["chart"] = {"k": c["k"] if c.get("k") in ("bar", "line", "pie", "donut", "progress") else "bar",
                        "l": [_text(x, 40) for x in (c.get("l") or [])[:24]] if isinstance(c.get("l"), list) else [],
                        "v": [_n(x, -1e12, 1e12) for x in (c.get("v") or [])[:24]] if isinstance(c.get("v"), list) else [],
                        "c": [x for x in (c.get("c") or [])[:24] if isinstance(x, str) and HEX.match(x)] if isinstance(c.get("c"), list) else []}
        out["font"] = _word(e.get("font"), "Inter") or "Inter"
    return out


def clean_design(d):
    if not isinstance(d, dict):
        raise Bad("This is not a design.")
    media = {k: v for k, v in list((d.get("media") if isinstance(d.get("media"), dict) else {}).items())[:MEDIA]
             if isinstance(k, str) and ID.match(k) and isinstance(v, str) and PIC.match(v)}
    pages = []
    for p in (d.get("pages") if isinstance(d.get("pages"), list) else [])[:PAGES]:
        if not isinstance(p, dict):
            continue
        els = [x for x in (_element(e, media) for e in (p.get("els") if isinstance(p.get("els"), list) else [])[:ELS]) if x]
        pages.append({"id": p["id"] if isinstance(p.get("id"), str) and ID.match(p["id"]) else f"p{len(pages) + 1}", "bg": _bg(p.get("bg"), media), "els": els,
                      **({"sec": _n(p["sec"], 1, 60, 5)} if p.get("sec") else {}), **({"note": _text(p["note"], 2000)} if p.get("note") else {})})
    used = {e.get("m") for p in pages for e in p["els"]} | {p["bg"].get("m") for p in pages}
    out = {"v": 1, "w": _n(d.get("w"), 20, SIDE, 1080), "h": _n(d.get("h"), 20, SIDE, 1080), "unit": "mm" if d.get("unit") == "mm" else "px",
           "pages": pages or [{"id": "p1", "bg": {"k": "color", "c": "#ffffff"}, "els": []}], "media": {k: v for k, v in media.items() if k in used}}
    if d.get("tpl"):
        out["tpl"] = _word(d["tpl"])
    return out


def merge_media(f, content):
    """The pictures the browser left out because the box has them already."""
    from . import store
    if not isinstance(content.get("media"), dict):
        content["media"] = {}
    have = content["media"]
    want = set()
    for p in content.get("pages") or []:
        if isinstance(p, dict):
            want.update(e.get("m") for e in p.get("els") or [] if isinstance(e, dict) and isinstance(e.get("m"), str))
            if isinstance(p.get("bg"), dict) and isinstance(p["bg"].get("m"), str):
                want.add(p["bg"]["m"])
    missing = want - set(have)
    if missing:
        old = (store.load(f).get("media") or {}) if f.size else {}
        have.update({k: old[k] for k in missing if k in old})
        if missing - set(have):
            raise store.OfficeError("A picture did not arrive. It is sent again with the next save.")
    return content


def save_preview(f, thumb):
    """The small picture of a design in Files: drawn by the browser that saved it, made anew here."""
    from PIL import Image
    from apps.files import storage
    from apps.files.models import Blob
    if not isinstance(thumb, str) or len(thumb) > 3_000_000 or not PIC.match(thumb):
        return
    try:
        im = Image.open(io.BytesIO(base64.b64decode(thumb.partition(",")[2])))
        if im.width * im.height > 8_000_000:
            return
        im = im.convert("RGB")
        for size, side in (("m", 1600), ("s", 360)):
            t = im.copy()
            t.thumbnail((side, side))
            b = io.BytesIO()
            t.save(b, "WEBP", quality=82)
            storage.save_thumb(f.blob, size, b.getvalue())
    except (OSError, ValueError, Image.DecompressionBombError, storage.StorageError):
        return
    Blob.objects.filter(pk=f.blob_id).update(preview="yes")


def blank(d):
    """A new, empty design of the size asked for."""
    mm = d.get("unit") == "mm"
    try:
        w, h = float(d.get("w") or 1080), float(d.get("h") or 1080)
    except (TypeError, ValueError):
        w = h = 1080
    return clean_design({"w": w, "h": h, "unit": "mm" if mm else "px", "tpl": d.get("template") or "", "pages": []})


# ------------------------------------------------------------------ pages and API
def _brand(user):
    from .models import BrandKit
    b = BrandKit.objects.filter(user=user).first()
    return b.data if b else {}


def urls():
    from .store import OfficeError, get_file
    from .views import _body, _table_rows, _who
    from apps.files import access

    @_who
    def home(request):
        mine = access.visible_files(request.user).filter(kind="design").select_related("blob").order_by("-updated")[:36]
        return render(request, "office/studio_home.html", {
            "title": "Studio", "folder": request.GET.get("folder", ""),
            "recent": [{"id": str(f.pk), "name": f.name.rsplit(".", 1)[0], "thumb": f.blob.preview == "yes", "v": f.version_no, "updated": f.updated} for f in mine]})

    @_who
    def brand(request):
        from .models import BrandKit
        if request.method == "POST":
            d = _body(request)
            logos = [x for x in (d.get("logos") or [])[:8] if isinstance(x, str) and PIC.match(x) and len(x) < 1_500_000] if isinstance(d.get("logos"), list) else []
            data = {"colors": [c for c in (d.get("colors") or [])[:16] if isinstance(c, str) and HEX.match(c)] if isinstance(d.get("colors"), list) else [],
                    "head": _word(d.get("head")), "body": _word(d.get("body")), "logos": logos, "name": _text(d.get("name"), 80), "phone": _text(d.get("phone"), 40),
                    "web": _text(d.get("web"), 100), "address": _text(d.get("address"), 160)}
            BrandKit.objects.update_or_create(user=request.user, defaults={"data": data})
        return JsonResponse({"ok": True, "brand": _brand(request.user)})

    @_who
    def rows(request):
        """All rows of a spreadsheet, for "one card per row"."""
        src, _lv = get_file(request.user, request.GET.get("file"))
        t = [[str(c)[:500] for c in r[:40]] for r in _table_rows(src)[:1001]]
        t = [r for r in t if any(c.strip() for c in r)]
        if len(t) < 2:
            raise OfficeError("The spreadsheet needs a first row of names and at least one row under it.")
        return JsonResponse({"ok": True, "rows": t})

    @require_POST
    @_who
    def picture(request):
        """A picture from Files as data, ready to go into a design: {file}"""
        from apps.files import storage
        f, _lv = get_file(request.user, _body(request).get("file"))
        if f.kind != "image":
            raise OfficeError("Choose a picture.")
        try:
            if f.size <= 20 * 1024 * 1024 and f.mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                data, mime = storage.read_bytes(f.blob), f.mime
            else:
                data, mime = storage.load_thumb(f.blob, "m"), "image/webp"
        except storage.StorageError as e:
            raise OfficeError(str(e)) from None
        if not data:
            raise OfficeError("This picture's format cannot be used. Save it as PNG or JPEG first.")
        return JsonResponse({"ok": True, "name": f.name, "data": f"data:{mime};base64,{base64.b64encode(data).decode()}"})

    @require_POST
    @_who
    def export(request):
        """Keep an exported picture or PDF next to the design: multipart {file, design}"""
        from . import store
        up = request.FILES.get("file")
        f, _lv = get_file(request.user, request.POST.get("design"))
        if up is None or up.size > 60 * 1024 * 1024 or up.name.rsplit(".", 1)[-1].lower() not in ("png", "jpg", "webp", "pdf", "zip", "webm", "mp4", "svg"):
            raise OfficeError("Exports up to 60 MB can be kept in Files.")
        from apps.files import media
        new = store.create(request.user, store.folder_for(request.user, str(f.folder_id)), up.name, up.read(), media.mime_of(up.name), via="office")
        from apps.files.tasks import make_previews
        make_previews.delay(str(new.blob_id))
        return JsonResponse({"ok": True, "file": {"id": str(new.pk), "name": new.name}, "folder": str(new.folder_id)})

    return [path("studio/", home), path("studio/brand/", brand), path("studio/rows/", rows), path("studio/picture/", picture), path("studio/export/", export)]
