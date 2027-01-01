"""What a file is, what is inside it (size of a photo, when it was taken, length of a video), and its previews.

Originals are never touched: a photo is kept byte for byte, EXIF and all, at full resolution. Previews are extra
copies made for speed — 'S' (360 px) for grids and chat bubbles, 'M' (1600 px) for the viewer — and the viewer
offers the original at any time. Previews are encrypted like their file.
"""
import datetime
import io
import json
import math
import mimetypes
import os
import shutil
import subprocess
import tempfile

from django.utils import timezone

EXT = {
    "image": "jpg jpeg png gif webp bmp tif tiff heic heif avif svg raw dng cr2 nef arw ico",
    "video": "mp4 m4v mov avi mkv webm 3gp wmv flv mpg mpeg ts",
    "audio": "mp3 m4a aac wav ogg oga opus flac wma amr",
    "doc": "doc docx odt rtf pages md ehdoc",
    "sheet": "xls xlsx ods csv tsv numbers ehsheet",
    "slides": "ppt pptx odp key ehslides",
    "design": "ehdesign",
    "pdf": "pdf",
    "archive": "zip rar 7z tar gz tgz tbz2 txz bz2 xz cbz iso apk dmg",
    "code": "txt log json xml yml yaml ini conf cfg py js ts html css sh sql java kt dart c cpp h go rs php rb",
}
_BY_EXT = {e: k for k, v in EXT.items() for e in v.split()}
SIZES = {"s": 360, "m": 1600}
# shown inside the page; anything else is always downloaded (an uploaded .html or .svg must never run on the box)
INLINE_SAFE = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/avif", "video/", "audio/",
               "application/pdf", "text/plain")


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def kind_of(name, mime=""):
    k = _BY_EXT.get(ext_of(name))
    if k:
        return k
    top = (mime or "").split("/")[0]
    return {"image": "image", "video": "video", "audio": "audio", "text": "code"}.get(top, "other")


def mime_of(name, given=""):
    m = mimetypes.guess_type(name)[0]
    return (m or given or "application/octet-stream")[:120]


def inline_ok(mime):
    return any(mime == s or (s.endswith("/") and mime.startswith(s)) for s in INLINE_SAFE)


def _ffmpeg():
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def _exif_time(img):
    try:
        ex = img.getexif()
        raw = ex.get_ifd(0x8769).get(36867) or ex.get(306)           # DateTimeOriginal, else DateTime
        if raw:
            dt = datetime.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")
            return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
    except Exception:
        pass
    return None


def _storable(v):
    """What cameras write is not always a number or clean text. PostgreSQL refuses NaN, Infinity and zero bytes in JSON, and then the
    whole preview is lost: leave out what is no value, and keep the rest."""
    if isinstance(v, dict):
        return {str(k): x for k, x in ((k, _storable(x)) for k, x in v.items()) if x is not None}
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, str):
        return "".join(c for c in v if c.isprintable()).strip() or None
    return v


def _exif_bits(img):
    out = {}
    try:
        ex = img.getexif()
        for tag, key in ((271, "make"), (272, "model")):
            if ex.get(tag):
                out[key] = str(ex.get(tag)).strip()[:60]
        sub = ex.get_ifd(0x8769)
        for tag, key in ((33437, "f"), (33434, "exposure"), (34855, "iso"), (37386, "focal")):
            v = sub.get(tag)
            if v is not None:
                try:
                    out[key] = float(v) if key != "iso" else int(v)
                except (TypeError, ValueError, ArithmeticError):
                    pass
        gps = ex.get_ifd(0x8825)
        if gps and 2 in gps and 4 in gps:
            def deg(v):
                d, m, s = (float(x) for x in v)
                return d + m / 60 + s / 3600
            lat, lng = deg(gps[2]), deg(gps[4])
            if abs(lat) <= 90 and abs(lng) <= 180:                     # also false for NaN: the phone had no position yet
                out["lat"] = round(-lat if gps.get(1) == "S" else lat, 6)
                out["lng"] = round(-lng if gps.get(3) == "W" else lng, 6)
    except Exception:
        pass
    return _storable(out)


def _image_previews(src):
    from PIL import Image, ImageOps
    out, info = {}, {}
    with Image.open(src) as im:
        info["width"], info["height"] = im.size
        info["taken_at"] = _exif_time(im)
        info["exif"] = _exif_bits(im)
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        for key, px in SIZES.items():
            if key == "m" and max(im.size) <= SIZES["s"]:
                continue
            c = im.copy()
            c.thumbnail((px, px), Image.LANCZOS)
            buf = io.BytesIO()
            c.save(buf, "WEBP", quality=82 if key == "s" else 88, method=4)
            out[key] = buf.getvalue()
    return out, info


def _probe_video(path):
    _, probe = _ffmpeg()
    if not probe:
        return {}
    try:
        r = subprocess.run([probe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                           capture_output=True, text=True, timeout=30)
        j = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    info = {}
    for s in j.get("streams", []):
        if s.get("codec_type") == "video" and "width" not in info:
            info["width"], info["height"] = s.get("width"), s.get("height")
            info["codec"] = s.get("codec_name")
    try:
        info["duration"] = float(j.get("format", {}).get("duration") or 0) or None
    except ValueError:
        pass
    ct = (j.get("format", {}).get("tags", {}) or {}).get("creation_time")
    if ct:
        try:
            info["taken_at"] = datetime.datetime.fromisoformat(ct.replace("Z", "+00:00"))
        except ValueError:
            pass
    return info


def _video_frame(path, at):
    ff, _ = _ffmpeg()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-v", "error", "-ss", str(at), "-i", path, "-frames:v", "1", "-f", "image2pipe",
                            "-vcodec", "png", "-"], capture_output=True, timeout=60)
        return r.stdout or None
    except Exception:
        return None


def build_previews(blob, name):
    """Make the previews and read the details of one stored body. Returns details for its File rows."""
    from . import storage
    kind = kind_of(name, blob.mime)
    info = {}
    if kind not in ("image", "video") or (kind == "image" and ext_of(name) in ("svg", "raw", "dng", "cr2", "nef", "arw")):
        blob.preview = "none"                    # nothing to draw: do not try again
        blob.save(update_fields=["preview", "updated"])
        return info
    tmpdir = tempfile.mkdtemp(prefix="ehs-prev-")
    try:
        path = os.path.join(tmpdir, "src")
        if blob.encrypted:
            if kind == "video" and blob.size > 4 * 1024 ** 3:
                return info                      # not worth decrypting 4 GB for a poster frame
            with storage.open_blob(blob) as r, open(path, "wb") as w:
                shutil.copyfileobj(r, w, 4 * storage.CHUNK)
        else:
            path = str(storage.blob_path(blob))
        if kind == "image":
            try:
                prev, info = _image_previews(path)
            except Exception:
                if ext_of(name) in ("heic", "heif"):
                    try:
                        import pillow_heif  # noqa: F401  (optional: pip install pillow-heif)
                        pillow_heif.register_heif_opener()
                        prev, info = _image_previews(path)
                    except Exception:
                        prev = {}
                else:
                    prev = {}
        else:
            info = _probe_video(path)
            frame = _video_frame(path, min(1.0, (info.get("duration") or 2) / 3))
            prev = {}
            if frame:
                p2 = os.path.join(tmpdir, "frame.png")
                with open(p2, "wb") as f:
                    f.write(frame)
                try:
                    prev, _ = _image_previews(p2)
                except Exception:
                    prev = {}
        for k, data in prev.items():
            storage.save_thumb(blob, k, data)
        blob.preview = "yes" if prev else "none"
        blob.meta = _storable({k: v for k, v in info.items() if k in ("width", "height", "duration", "exif", "codec")})
        if info.get("taken_at"):
            blob.meta["taken_at"] = info["taken_at"].isoformat()
        blob.save(update_fields=["preview", "meta", "updated"])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return info


def apply_blob_meta(f, blob):
    """Copy what was learnt about the body onto a File row."""
    m = blob.meta or {}
    f.width, f.height, f.duration = m.get("width"), m.get("height"), m.get("duration")
    if m.get("taken_at"):
        try:
            f.taken_at = datetime.datetime.fromisoformat(m["taken_at"])
        except ValueError:
            pass
    if m.get("exif"):
        f.meta = {**(f.meta or {}), "exif": m["exif"]}
