"""The update cache (Proxy & cache › update cache) and the CDN.

Windows, Android, Apple and game updates are public files, but every box downloads each one from abroad. With the
CDN, a box whose update cache holds a file whole tells TapTap (its fingerprint); TapTap downloads it from the vendor
itself and only a file byte for byte the vendor's goes to other boxes — at their quiet hours, from the boxes nearby.
A box that gets one this way puts it in its own update cache: when its customers' phones and laptops ask for that
update, it is already here.

The update cache keeps files in 1 MiB slices (apps/proxy/engine/cache.py): <cache>/dl/<sha256(key)[:2]>/<sha256(key)>/
with meta.json and s0, s1, … — the same size as the CDN's pieces."""
import hashlib
import json
import os
import tempfile
import time

from . import core as K
from . import crypto as C

MIN = 1 << 20
MAX = 8 * 10 ** 9


def _cache():
    try:
        from apps.proxy.service import cache_dir
        return cache_dir()
    except Exception:                               # noqa: BLE001 — no proxy module: nothing to share
        return None


def _dl(key):
    h = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()
    base = _cache()
    return os.path.join(base, "dl", h[:2], h) if base else None


def _meta(d):
    try:
        with open(os.path.join(d, "meta.json")) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


def _whole(d, total):
    n = C.pieces(total)
    return all(os.path.exists(os.path.join(d, f"s{i}")) for i in range(n))


def candidates(s=None, limit=5):
    """Update files held whole and not yet told to TapTap: {key, host, path, size, etag, lm, type, sha256, plain}."""
    s = s or K.CdnSettings.get()
    base = _cache()
    if not base or not os.path.isdir(os.path.join(base, "dl")):
        return []
    told = dict(s.reported or {})
    out = []
    for top in sorted(os.listdir(os.path.join(base, "dl"))):
        sub = os.path.join(base, "dl", top)
        for h in (os.listdir(sub) if os.path.isdir(sub) else []):
            if len(out) >= limit:
                break
            d = os.path.join(sub, h)
            m = _meta(d)
            if not m or not m.get("host") or not isinstance(m.get("total"), int):
                continue
            total, key = m["total"], str(m.get("key") or "")
            mark = f"{key}|{m.get('etag') or ''}|{total}"
            if not (MIN <= total <= MAX) or "/" not in key or told.get(hashlib.sha1(mark.encode()).hexdigest()):
                continue
            if not _whole(d, total):
                continue
            whole, plain = hashlib.sha256(), []
            for i in range(C.pieces(total)):
                with open(os.path.join(d, f"s{i}"), "rb") as f:
                    data = f.read()
                whole.update(data)
                plain.append(C.sha(data))
            ctype = next((v for k, v in (m.get("headers") or []) if str(k).lower() == "content-type"), "")
            out.append({"key": key, "host": m["host"], "path": "/" + key.split("/", 1)[1], "size": total,
                        "etag": m.get("etag") or "", "lm": m.get("lm") or "", "type": ctype,
                        "sha256": whole.hexdigest(), "plain": "".join(plain),
                        "mark": hashlib.sha1(mark.encode()).hexdigest()})
    return out


def reported(s, sent):
    """TapTap has them: not again (apps/cdn/core.py, after a sync that got through)."""
    told = dict(s.reported or {})
    told.update({c["mark"]: int(time.time()) for c in sent if c.get("mark")})
    K.CdnSettings.objects.filter(pk=s.pk).update(reported=dict(list(told.items())[-5000:]))


def local_piece(o, i):
    """Plain piece i of a public file from this box's own update cache (the box that reported it)."""
    key = (o.manifest.get("meta") or {}).get("key")
    d = _dl(key) if key else None
    if not d:
        return None
    try:
        with open(os.path.join(d, f"s{i}"), "rb") as f:
            return f.read()
    except OSError:
        return None


def seed(o, store=None):
    """A public file the CDN brought: into the update cache, so customers' devices get it from here."""
    meta = o.manifest.get("meta") or {}
    key, d = meta.get("key"), _dl(meta.get("key") or "")
    if not key or not d or (_meta(d) and _whole(d, (_meta(d) or {}).get("total") or 0)):
        return False
    k = K.key(o.oid)
    if k is None:
        return False
    store = store or K.Store()
    os.makedirs(d, exist_ok=True)
    salt = o.manifest.get("salt")
    for i in range(o.pieces):
        plain = C.unseal(k, salt, i, store.get(o.oid, i) or b"")
        if plain is None:
            return False
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".s")
        with os.fdopen(fd, "wb") as f:
            f.write(plain)
        os.replace(tmp, os.path.join(d, f"s{i}"))
    headers = [[n, v] for n, v in (("Content-Type", meta.get("type")), ("ETag", meta.get("etag")),
                                   ("Last-Modified", meta.get("lm"))) if v]
    m = {"key": key, "total": o.size, "headers": headers, "etag": meta.get("etag") or None,
         "lm": meta.get("lm") or None, "stored": time.time(), "host": meta.get("host"), "from": "taptap-cdn"}
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".m")
    with os.fdopen(fd, "w") as f:
        json.dump(m, f)
    os.replace(tmp, os.path.join(d, "meta.json"))
    return True
