"""The EHS SOS app for Android — kept on the box, so a phone on its Wi-Fi gets it in seconds and without internet.

Where the app comes from:

* the owner uploads the APK (Emergency → Settings → The phone app), or
* the box fetches the newest build from the project's GitHub release ``sos-app`` — the "EHS SOS app" workflow
  publishes ``ehs-sos.apk`` there with ``ehs-sos.json`` (version, build, SHA-256) on every change. The box looks at
  that small file once a day and downloads the app only when it changed; the download must match the SHA-256 before
  it replaces the copy phones get.

Phones get it from ``/sos/app.apk`` (apps/panic/public.py) — linked from the web app, the Wi-Fi login page, the
poster and TapTap's Emergency SOS block.
"""
import datetime
import hashlib
import json
import logging
import os
import re
import tempfile
import urllib.error
import urllib.request
import zipfile

from django.conf import settings as dj
from django.core.cache import cache

log = logging.getLogger("ehs.panic")
RELEASE = os.environ.get("EHS_SOS_APP_RELEASE",
                         "https://github.com/bfoon/EasyHotSpot_Network/releases/download/sos-app").rstrip("/")
MAX_BYTES = 150 * 1024 * 1024
UA = "EasyHotSpot-box (+https://github.com/bfoon/EasyHotSpot_Network)"
FETCH_KEY = "panic:app:fetch"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class AppError(Exception):
    pass


def folder():
    d = os.path.join(str(dj.DATA_DIR), "sos", "app")
    os.makedirs(d, exist_ok=True)
    return d


def apk_path():
    return os.path.join(folder(), "ehs-sos.apk")


def _meta_path():
    return os.path.join(folder(), "ehs-sos.json")


def present():
    return os.path.isfile(apk_path())


def info():
    """{"present", "size", "mb", "version", "build", "sha256", "source", "at"} — what phones download now."""
    if not present():
        return {"present": False}
    meta = {}
    try:
        with open(_meta_path()) as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        pass
    st = os.stat(apk_path())
    at = meta.get("at") or datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()
    return {"present": True, "size": st.st_size, "mb": round(st.st_size / 1048576, 1), "version": meta.get("version", ""),
            "build": meta.get("build"), "sha256": meta.get("sha256", ""), "source": meta.get("source", "upload"), "at": at}


def _check_apk(path):
    """An APK is a zip with a manifest and code — anything else (an error page, a picture) is refused."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, OSError):
        raise AppError("That is not an Android app (.apk).") from None
    if "AndroidManifest.xml" not in names or not any(n.startswith("classes") and n.endswith(".dex") for n in names):
        raise AppError("That is not an Android app (.apk).")


def _install(tmp, sha, source, version="", build=None):
    _check_apk(tmp)
    os.chmod(tmp, 0o644)
    os.replace(tmp, apk_path())
    meta = {"sha256": sha, "source": source, "version": str(version or "")[:20], "build": build,
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    part = _meta_path() + ".part"
    with open(part, "w") as fh:
        json.dump(meta, fh)
    os.replace(part, _meta_path())
    log.info("panic: the SOS app on the box is now %s (%s)", meta["version"] or sha[:12], source)


def _copy(chunks, limit=MAX_BYTES):
    """Write the chunks to a temporary file next to the app → (path, sha256). Too big: AppError."""
    fd, tmp = tempfile.mkstemp(dir=folder(), suffix=".part")
    h, n = hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as out:
            for chunk in chunks:
                n += len(chunk)
                if n > limit:
                    raise AppError(f"The app is bigger than {limit // 1048576} MB — that is not the SOS app.")
                h.update(chunk)
                out.write(chunk)
    except BaseException:
        _drop(tmp)
        raise
    return tmp, h.hexdigest()


def _drop(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def store(f, source="upload"):
    """An uploaded APK (Django's UploadedFile, or any file object) becomes the app phones download → info()."""
    if getattr(f, "size", 0) and f.size > MAX_BYTES:
        raise AppError(f"The app is bigger than {MAX_BYTES // 1048576} MB — that is not the SOS app.")
    chunks = f.chunks() if hasattr(f, "chunks") else iter(lambda: f.read(1 << 20), b"")
    tmp, sha = _copy(chunks)
    try:
        _install(tmp, sha, source)
    finally:
        _drop(tmp)
    return info()


def remove():
    for p in (apk_path(), _meta_path()):
        _drop(p)


def _open(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def latest():
    """What the GitHub release offers: {"version", "build", "sha256", "size"}."""
    try:
        with _open(RELEASE + "/ehs-sos.json", timeout=20) as r:
            rel = json.loads(r.read(64 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise AppError("No SOS app has been published on GitHub yet (the “EHS SOS app” workflow makes it). "
                           "You can upload the APK instead.") from None
        raise AppError(f"GitHub answered {e.code} — try again later, or upload the APK.") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AppError(f"Could not reach GitHub ({getattr(e, 'reason', e)}) — check the internet, or upload "
                       "the APK.") from None
    if not isinstance(rel, dict) or not SHA_RE.match(str(rel.get("sha256", "")).lower()):
        raise AppError("The release does not give the app's fingerprint (SHA-256), so the box will not use it.")
    rel["sha256"] = rel["sha256"].lower()
    return rel


def fetch(force=False):
    """The newest app from GitHub, when it changed (or ``force``) → (info(), changed)."""
    rel = latest()
    cur = info()
    if not force and cur.get("present") and cur.get("sha256") == rel["sha256"]:
        return cur, False
    try:
        r = _open(RELEASE + "/ehs-sos.apk", timeout=60)
    except urllib.error.HTTPError as e:
        raise AppError(f"GitHub answered {e.code} for the app itself — try again later.") from None
    except (urllib.error.URLError, OSError) as e:
        raise AppError(f"The download did not start ({getattr(e, 'reason', e)}).") from None
    with r:
        try:
            tmp, sha = _copy(iter(lambda: r.read(1 << 20), b""))
        except (urllib.error.URLError, OSError) as e:
            raise AppError(f"The download was cut ({getattr(e, 'reason', e)}) — press the button again.") from None
    try:
        if sha != rel["sha256"]:
            raise AppError("The download was damaged (its fingerprint does not match the release) — try again.")
        _install(tmp, sha, "github", rel.get("version", ""), rel.get("build"))
    finally:
        _drop(tmp)
    return info(), True


def fetch_state():
    return cache.get(FETCH_KEY) or {}


def set_fetch_state(**kw):
    cache.set(FETCH_KEY, {**kw, "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}, 3600)
