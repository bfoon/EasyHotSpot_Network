"""Colocation: one box keeps another box's repository.

The owner pairs with a code made here (address + id + secret).  From then on its backend signs every request with
the secret (see engine.backends.PeerBackend).  What arrives is sealed with a key this box never sees; this box only
enforces: the right names, the quota, and — against ransomware or a stolen admin password on the other side — that
nothing is replaced or deleted before `immutable_days` have passed."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from apps.devices.models import decrypt, encrypt

from ..models import Partner, VaultSettings
from .dest import VaultError, data_dir

NAME = re.compile(r"^(config|data/[0-9a-f]{2}/[0-9a-f]{32}|index/[0-9a-f]{24}|snapshots/[0-9]{13}-[0-9a-f]{12})$")
MAX_OBJECT = 80 * 1024 * 1024


def make_partner(name, quota_gb=200, immutable_days=14, url=""):
    secret = secrets.token_urlsafe(32)
    p = Partner.objects.create(name=(name or "Partner").strip()[:60], peer_id=secrets.token_hex(8),
                               secret_enc=encrypt(secret), quota_gb=max(int(quota_gb or 1), 1),
                               immutable_days=max(int(immutable_days or 0), 0))
    return p, code_for(p, url)


def code_for(p, url):
    from .jobs import hostname
    raw = json.dumps({"u": url.rstrip("/"), "i": p.peer_id, "s": decrypt(p.secret_enc), "n": hostname()},
                     separators=(",", ":")).encode()
    return "EHSV1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_code(code):
    code = "".join((code or "").split())
    if not code.startswith("EHSV1."):
        raise VaultError("That is not a pairing code (it starts with EHSV1.).")
    try:
        raw = code[6:]
        j = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        if not re.match(r"^https?://[^\s/]+", j["u"]):
            raise ValueError
        return {"url": j["u"], "id": j["i"], "name": j.get("n", ""), "verify": False}, j["s"]
    except (ValueError, KeyError, TypeError):
        raise VaultError("The pairing code is damaged — copy it again.") from None


def root_of(p):
    base = VaultSettings.get().host_path.strip()
    d = Path(base) / p.peer_id if base else data_dir("hosted", p.peer_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def usage(p):
    total = 0
    for d, _dirs, files in os.walk(root_of(p)):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def _err(msg, status):
    return JsonResponse({"error": msg}, status=status)


@csrf_exempt
def objects(request, name=""):
    if not VaultSettings.get().host_enabled:
        return _err("This box does not keep backups for others.", 403)
    p = Partner.objects.filter(peer_id=request.headers.get("X-EHS-Peer", ""), enabled=True).first()
    ts = request.headers.get("X-EHS-Time", "0")
    if not p or not ts.isdigit() or abs(time.time() - int(ts)) > 600:
        return _err("Unknown partner (or the clocks differ by more than 10 minutes).", 401)
    if int(request.headers.get("Content-Length") or 0) > MAX_OBJECT:
        return _err("too large", 413)
    body = request.read() if request.method == "PUT" else b""
    msg = "\n".join([request.method, name, ts, hashlib.sha256(body).hexdigest()]).encode()
    want = hmac.new(decrypt(p.secret_enc).encode(), msg, "sha256").hexdigest()
    if not hmac.compare_digest(want, request.headers.get("X-EHS-Sign", "")):
        return _err("Bad signature — pair the boxes again.", 401)
    Partner.objects.filter(pk=p.pk).update(last_seen=timezone.now(), last_ip=request.META.get("REMOTE_ADDR", "")[:45])
    root = root_of(p)
    if not name:
        if "info" in request.GET:
            st = os.statvfs(root)
            left = max(p.quota_gb * 10 ** 9 - p.used_bytes, 0)
            return JsonResponse({"free": min(left, st.f_bavail * st.f_frsize), "quota": p.quota_gb * 10 ** 9,
                                 "used": p.used_bytes, "immutable_days": p.immutable_days})
        pre = request.GET.get("list", "")
        if pre not in ("data", "index", "snapshots"):
            return _err("bad list", 400)
        items = []
        for d, _dirs, files in os.walk(root / pre):
            for f in files:
                if not f.endswith(".part"):
                    fp = Path(d) / f
                    items.append([fp.relative_to(root).as_posix(), fp.stat().st_size])
        return JsonResponse({"items": items})
    if not NAME.match(name):
        return _err("bad name", 400)
    path = root / name
    if request.method in ("GET", "HEAD"):
        if not path.exists():
            return _err("missing", 404)
        if request.method == "HEAD":
            return HttpResponse(status=200)
        size = path.stat().st_size
        m = re.match(r"bytes=(\d+)-(\d*)", request.headers.get("Range", ""))
        with open(path, "rb") as fh:
            if m:
                a = int(m.group(1))
                b = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                fh.seek(a)
                return HttpResponse(fh.read(b - a + 1), status=206, content_type="application/octet-stream")
            return HttpResponse(fh.read(), content_type="application/octet-stream")
    locked = p.immutable_days and path.exists() and time.time() - path.stat().st_mtime < p.immutable_days * 86400
    if request.method == "PUT":
        if path.exists() and name != "config":
            if path.stat().st_size == len(body):
                return HttpResponse(status=204)                   # the same sealed file again (a retry)
            return _err("That name exists and cannot be replaced.", 409)
        if p.used_bytes + len(body) > p.quota_gb * 10 ** 9:
            return _err(f"The {p.quota_gb} GB agreed with this partner are full.", 507)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(body)
        os.replace(tmp, path)
        Partner.objects.filter(pk=p.pk).update(used_bytes=p.used_bytes + len(body))
        return HttpResponse(status=204)
    if request.method == "DELETE":
        if locked:
            return _err(f"Kept for {p.immutable_days} days before it can be deleted.", 409)
        if path.exists():
            size = path.stat().st_size
            path.unlink()
            Partner.objects.filter(pk=p.pk).update(used_bytes=max(p.used_bytes - size, 0))
        return HttpResponse(status=204)
    return _err("method not allowed", 405)


def partner_json(p):
    return {"id": p.pk, "name": p.name, "quota_gb": p.quota_gb, "immutable_days": p.immutable_days, "enabled": p.enabled,
            "used": p.used_bytes, "last_seen": p.last_seen.isoformat() if p.last_seen else None, "last_ip": p.last_ip}
