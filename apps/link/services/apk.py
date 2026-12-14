"""The Android app, served by the box itself (login page → "Get the phone app").

GitHub Actions publishes every build as a release `app-v<version>` with `EasyHotSpot-<version>.apk` and
`SHA256SUMS` (.github/workflows/mobile-app.yml).  The box fetches the newest one from the same repository
it takes updates from, checks the SHA-256, and keeps it, so phones download it from the box over the LAN —
no internet, no Play Store.  An administrator can also upload an APK by hand (offline boxes).
"""
import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path

from django.conf import settings
from django.utils import timezone

APK_RE = re.compile(r"^EasyHotSpot-([0-9][0-9A-Za-z.\-+]{0,30})\.apk$")


def folder():
    p = Path(settings.DATA_DIR) / "app"
    p.mkdir(parents=True, exist_ok=True)
    return p


def info():
    try:
        return json.loads((folder() / "app.json").read_text())
    except (OSError, ValueError):
        return {}


def path():
    i = info()
    p = folder() / i.get("file", "-")
    return p if i.get("file") and p.exists() else None


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _keep(tmp, version, source):
    name = f"EasyHotSpot-{version}.apk"
    dest = folder() / name
    os.replace(tmp, dest)
    for old in folder().glob("EasyHotSpot-*.apk"):
        if old.name != name:
            old.unlink(missing_ok=True)
    meta = {"file": name, "version": version, "sha256": _sha(dest), "size": dest.stat().st_size,
            "source": source, "at": timezone.now().isoformat(timespec="seconds")}
    (folder() / "app.json").write_text(json.dumps(meta))
    return meta


def fetch(force=False):
    """Newest app-v* release from GitHub → this box.  Returns the app info, or raises UpdateError."""
    from apps.updates.services import UpdateError, gh, source
    s = source()                                   # the box's one update source (engine/update_source.py)
    rels = gh(f"/repos/{s['repo']}/releases?per_page=15")
    for r in rels if isinstance(rels, list) else []:
        if not str(r.get("tag_name", "")).startswith("app-v") or r.get("draft"):
            continue
        assets = {a["name"]: a for a in r.get("assets", [])}
        apk = next((a for n, a in assets.items() if APK_RE.match(n)), None)
        if not apk:
            continue
        version = APK_RE.match(apk["name"]).group(1)
        cur = info()
        if not force and cur.get("version") == version and path():
            return cur
        want = None
        if "SHA256SUMS" in assets:
            sums = _download(assets["SHA256SUMS"]["browser_download_url"], s, limit=1 << 16).decode(errors="replace")
            m = re.search(r"([0-9a-f]{64})\s+\*?" + re.escape(apk["name"]), sums)
            want = m.group(1) if m else None
        tmp = folder() / ".download.apk"
        tmp.write_bytes(_download(apk["browser_download_url"], s, limit=300 << 20))
        if want and _sha(tmp) != want:
            tmp.unlink(missing_ok=True)
            raise UpdateError("the downloaded app does not match its SHA-256 — not kept")
        return _keep(tmp, version, f"EasyHotSpot release {r['tag_name']}")
    raise UpdateError("no app release (app-v…) from the update source yet — the build publishes one on push")


def _download(url, s, limit):
    headers = {"User-Agent": f"EasyHotSpot/{settings.VERSION}", "Accept": "application/octet-stream"}
    if s.get("token"):
        headers["Authorization"] = f"Bearer {s['token']}"
    from apps.updates.services import UpdateError
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
            data = r.read(limit + 1)
    except OSError as e:
        raise UpdateError(f"download failed: {getattr(e, 'reason', e)}")
    if len(data) > limit:
        raise UpdateError("file too large")
    return data


def upload(f):
    """An APK uploaded by an administrator."""
    if not f.name.lower().endswith(".apk") or f.size > 300 << 20:
        raise ValueError("Choose the .apk file (at most 300 MB)")
    tmp = folder() / ".upload.apk"
    with open(tmp, "wb") as out:
        head = b""
        for chunk in f.chunks():
            head = head or chunk[:4]
            out.write(chunk)
    if head[:2] != b"PK":
        tmp.unlink(missing_ok=True)
        raise ValueError("That is not an Android app (.apk)")
    m = APK_RE.match(f.name)
    version = m.group(1) if m else timezone.localdate().strftime("%Y.%m.%d")
    return _keep(tmp, version, "uploaded")
