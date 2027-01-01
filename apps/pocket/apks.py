"""The Android apps, kept on the box: phones load them from here, without a store and without internet. GitHub builds them
(.github/workflows/phone-apps.yml, releases phone-v…); an admin can also put a file here by hand."""
import json
import re

from django.utils import timezone

from apps.link.services import apk

APPS = {"chat": "EHS-Chat", "meet": "EHS-Meeting-Notes", "photos": "EHS-Photos", "files": "EHS-Files", "protect": "EasyProtect"}


def _note():
    return apk.folder() / "pocket.json"


def info():
    try:
        d = json.loads(_note().read_text())
    except (OSError, ValueError):
        d = {}
    return {k: v for k, v in d.items() if k in APPS and (apk.folder() / v.get("file", "-")).exists()}


def path(which):
    i = info().get(which)
    return apk.folder() / i["file"] if i else None


def _keep(tmp, which, version, source):
    import os
    name = f"{APPS[which]}-{version}.apk"
    for old in apk.folder().glob(f"{APPS[which]}-*.apk"):
        old.unlink(missing_ok=True)
    os.replace(tmp, apk.folder() / name)
    d = info()
    d[which] = {"file": name, "version": version, "size": (apk.folder() / name).stat().st_size, "sha256": apk._sha(apk.folder() / name), "source": source, "at": timezone.now().isoformat(timespec="seconds")}
    _note().write_text(json.dumps(d))
    return d[which]


def upload(f):
    m = re.match(r"(EHS-Chat|EHS-Meeting-Notes|EHS-Photos|EHS-Files|EasyProtect)-([0-9][0-9A-Za-z.]{0,20})", f.name)
    if not m or not f.name.endswith(".apk") or f.size > 100 << 20:
        raise ValueError("Choose EHS-Chat-….apk, EHS-Meeting-Notes-….apk, EHS-Photos-….apk, EHS-Files-….apk or EasyProtect-….apk, with the name it came with.")
    tmp = apk.folder() / ".upload-pocket.apk"
    with open(tmp, "wb") as out:
        for c in f.chunks():
            out.write(c)
    with open(tmp, "rb") as r:
        if r.read(4) != b"PK\x03\x04":
            tmp.unlink()
            raise ValueError("That is not an Android app.")
    return _keep(tmp, next(k for k, v in APPS.items() if v == m[1]), m[2].rstrip("."), "by hand")


def fetch():
    """The newest phone-v… release of the repository this box takes its updates from."""
    from apps.updates.services import UpdateError, gh, source
    s = source()
    for r in gh(f"/repos/{s['repo']}/releases?per_page=30") or []:
        if not str(r.get("tag_name", "")).startswith("phone-v") or r.get("draft"):
            continue
        assets = {a["name"]: a for a in r.get("assets", [])}
        if "SHA256SUMS" not in assets:
            continue
        sums = apk._download(assets["SHA256SUMS"]["browser_download_url"], s, 1 << 16).decode(errors="replace")
        out = {}
        for k, v in APPS.items():
            n = next((n for n in assets if re.fullmatch(re.escape(v) + r"-[0-9][0-9A-Za-z.]{0,20}\.apk", n)), None)
            want = re.search(r"([0-9a-f]{64})\s+\*?" + re.escape(n), sums) if n else None
            if not want:
                continue
            tmp = apk.folder() / ".download-pocket.apk"
            tmp.write_bytes(apk._download(assets[n]["browser_download_url"], s, 100 << 20))
            if apk._sha(tmp) != want[1]:
                tmp.unlink(missing_ok=True)
                raise UpdateError("The app that came does not match its checksum. It was not kept.")
            out[k] = _keep(tmp, k, n[len(v) + 1:-4], r["tag_name"])
        if out:
            return out
    raise UpdateError("There is no phone-v… release yet. GitHub makes one after the apps were built there.")
