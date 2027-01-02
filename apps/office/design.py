"""The Studio: designs (.ehdesign) — flyers, posts, cards, certificates, films… — drawn in the browser as SVG.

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
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PIC = re.compile(r"^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$")
TYPES = ("text", "shape", "image", "icon", "qr", "draw", "chart", "art", "video")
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
                "x": _n(v.get("x"), -1, 1), "y": _n(v.get("y"), -1, 1), "z": _n(v.get("z"), 1, 8, 1), "tint": _ink(v.get("tint"), "none"),
                **({"kb": v["kb"]} if v.get("kb") in CAMERA else {})}
    if k == "pattern":
        return {"k": "pattern", "p": _word(v.get("p"), "dots"), "c": _ink(v.get("c"), "#ffffff"), "c2": _ink(v.get("c2"), "#0b7a4b"),
                "c3": _ink(v.get("c3"), "#e2b23c"), "s": _n(v.get("s"), 4, 4000, 60), "op": _n(v.get("op", 1), 0, 1, 1)}
    return {"k": "color", "c": _ink(v.get("c"), "#ffffff")}


CAMERA = ("in", "out", "left", "right", "up", "down")


def _move(v, keys):
    """How something comes, goes or keeps moving: {"k": name, numbers…} (static/studio/motion.js)"""
    out = {"k": _word(v.get("k"), "fade") or "fade"}
    for k in keys:
        if k in ("u", "o", "e"):
            if v.get(k):
                out[k] = _word(v[k])
        elif v.get(k) is not None:
            out[k] = _n(v[k], *{"d": (0, 120), "s": (0.05, 60, 0.8), "g": (0, 5), "v": (0.05, 10, 1), "a": (0, 5, 1)}[k])
    if v.get("gp"):
        out["gp"] = 1
    return out


def _path(v):
    """Points in time an element passes: moved by x and y, scaled s, turned r, opacity o"""
    pts = [{"t": _n(p.get("t"), 0, 120), "x": _n(p.get("x"), -SIDE * 2, SIDE * 2), "y": _n(p.get("y"), -SIDE * 2, SIDE * 2),
            "s": _n(p.get("s", 1), 0.01, 20, 1), "r": _n(p.get("r"), -3600, 3600), "o": _n(p.get("o", 1), 0, 1, 1)}
           for p in v[:40] if isinstance(p, dict)]
    return sorted(pts, key=lambda p: p["t"])


def _film(f):
    """What belongs to the whole film: its sounds, captions and style."""
    if not isinstance(f, dict):
        return None
    out = {"au": []}
    if _word(f.get("style")):
        out["style"] = _word(f["style"])
    if f.get("fx"):
        out["fx"] = 1
    for a in (f.get("au") if isinstance(f.get("au"), list) else [])[:40]:
        if not isinstance(a, dict) or a.get("k") not in ("music", "file", "voice"):
            continue
        t = {"id": a["id"] if isinstance(a.get("id"), str) and ID.match(a["id"]) else "a" + secrets.token_hex(4), "k": a["k"], "vol": _n(a.get("vol", 100), 0, 200, 100)}
        if a["k"] == "music":
            if not _word(a.get("m")):
                continue
            t["m"] = _word(a["m"])
        elif isinstance(a.get("f"), str) and UUID.match(a["f"]):
            t["f"], t["name"] = a["f"], _text(a.get("name"), 80)
        else:
            continue
        for k in ("at", "from", "len", "fi", "fo"):
            if a.get(k):
                t[k] = _n(a[k], 0, 3600)
        if a.get("loop"):
            t["loop"] = 1
        out["au"].append(t)
    c = f.get("cap")
    if isinstance(c, dict):
        out["cap"] = {"on": 0 if c.get("on") == 0 else 1, "k": _word(c.get("k"), "box"), "z": _n(c.get("z", 1), 0.4, 3, 1), "p": c["p"] if c.get("p") in ("top", "mid", "low") else "auto",
                      "c": c["c"] if isinstance(c.get("c"), str) and HEX.match(c["c"]) else "#ffd23f", "f": _word(c.get("f"), "Outfit"),
                      "i": [{"t": _n(x.get("t"), 0, 3600), "s": _n(x.get("s"), 0.1, 60, 2), "x": _text(x.get("x"), 300)} for x in (c.get("i") if isinstance(c.get("i"), list) else [])[:400] if isinstance(x, dict)]}
    return out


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
        out["an"] = {"d": 0, **_move(e["an"], ("d", "s", "u", "o", "e", "g"))}
    if isinstance(e.get("ou"), dict):
        out["ou"] = _move(e["ou"], ("d", "s"))
    if isinstance(e.get("lo"), dict):
        out["lo"] = _move(e["lo"], ("v", "a"))
    if isinstance(e.get("mv"), list) and e["mv"]:
        out["mv"] = _path(e["mv"])
    if e.get("kb") in CAMERA:
        out["kb"] = e["kb"]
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
    elif t == "art":                                    # a living picture (static/studio/art.js)
        out["a"] = _word(e.get("a"), "memphis")
        out["c"] = [x if isinstance(x, str) and HEX.match(x) else "#111111" for x in (e.get("c") if isinstance(e.get("c"), list) else [])[:5]]
        if _word(e.get("mask")):
            out["mask"] = _word(e["mask"])
        if e.get("v") is not None:
            out["v"] = _n(e["v"], 0, 5, 1)
    elif t in ("image", "video"):
        if t == "video":                                # the film stays in Files; its first picture (m) travels in the design
            if not isinstance(e.get("f"), str) or not UUID.match(e["f"]):
                return None
            out["f"] = e["f"]
            for k, lo, hi, d in (("from", 0, 86400, 0), ("until", 0, 86400, 0), ("speed", 0.25, 4, 1), ("vol", 0, 200, 0)):
                if e.get(k):
                    out[k] = _n(e[k], lo, hi, d)
            if e.get("once"):
                out["once"] = 1
        if e.get("m") in media:
            out["m"] = e["m"]
        elif t == "image":
            return None
        if _word(e.get("mask")):
            out["mask"] = _word(e["mask"])
        f = e.get("f") if t == "image" else None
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
        bm, tr = p.get("bm"), p.get("tr")
        pages.append({"id": p["id"] if isinstance(p.get("id"), str) and ID.match(p["id"]) else f"p{len(pages) + 1}", "bg": _bg(p.get("bg"), media), "els": els,
                      **({"sec": _n(p["sec"], 0.4, 120, 5)} if p.get("sec") else {}),
                      **({"tr": {"k": _word(tr.get("k"), "fade"), "s": _n(tr.get("s", .7), 0.1, 3, 0.7)}} if isinstance(tr, dict) and _word(tr.get("k")) else {}),
                      **({"bm": {"k": _word(bm.get("k")), "v": _n(bm.get("v", 1), 0.1, 5, 1), "n": _n(bm.get("n", 50), 1, 200, 50),
                                 **({"top": 1} if bm.get("top") else {}), **({"c": [x for x in bm["c"][:6] if isinstance(x, str) and HEX.match(x)]} if isinstance(bm.get("c"), list) else {})}}
                         if isinstance(bm, dict) and _word(bm.get("k")) else {}), **({"note": _text(p["note"], 2000)} if p.get("note") else {})})
    used = {e.get("m") for p in pages for e in p["els"]} | {p["bg"].get("m") for p in pages}
    out = {"v": 1, "w": _n(d.get("w"), 20, SIDE, 1080), "h": _n(d.get("h"), 20, SIDE, 1080), "unit": "mm" if d.get("unit") == "mm" else "px",
           "pages": pages or [{"id": "p1", "bg": {"k": "color", "c": "#ffffff"}, "els": []}], "media": {k: v for k, v in media.items() if k in used}}
    if d.get("tpl"):
        out["tpl"] = _word(d["tpl"])
    film = _film(d.get("film"))
    if film:
        out["film"] = film
    return out


def clips(d):
    """The files in Files a design plays: its films, voices and sounds."""
    out = {e.get("f") for p in d.get("pages") or [] if isinstance(p, dict) for e in p.get("els") or [] if isinstance(e, dict) and e.get("t") == "video"}
    out |= {a.get("f") for a in (d.get("film") or {}).get("au") or [] if isinstance(a, dict)}
    return {f for f in out if isinstance(f, str) and UUID.match(f)}


def allow_clips(user, old, new):
    """Whoever opens a design may play what is in it. So a clip can only be put in by someone who may open it himself."""
    from .store import OfficeError, get_file
    for fid in clips(new) - clips(old):
        try:
            f, _lv = get_file(user, fid)
        except OfficeError:
            f = None
        if f is None or f.kind not in ("video", "audio"):
            raise OfficeError("A video or sound in this design is gone, or not shared with you. Take it out, then save again.")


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
    from .films import urls as film_urls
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
            if _brand(request.user).get("office"):                       # the looks and wishes of Docs and Slides live beside it
                data["office"] = _brand(request.user)["office"]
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

    return [path("studio/", home), path("studio/brand/", brand), path("studio/rows/", rows), path("studio/picture/", picture), path("studio/export/", export), *film_urls()]
