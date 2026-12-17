"""
Error log — every unexpected error (a "500") gets a short reference, its full traceback is kept on the box,
and administrators see what broke right on the error page.  `ehs errors` shows the same from the terminal.
"""
import datetime
import json
import logging
import re
import secrets
import traceback
from pathlib import Path

from django.conf import settings
from django.utils import timezone

log = logging.getLogger("ehs.errors")
KEEP = 300


def _file():
    return Path(settings.DATA_DIR) / "errors.jsonl"


def _release():
    """The code the box runs: RELEASE.json, written by every update and by `ehs update refresh`."""
    try:
        with open(Path(settings.BASE_DIR) / "RELEASE.json") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def record(request, exc):
    ref = "E-" + secrets.token_hex(3).upper()
    try:
        request.ehs_error_ref = ref                      # a background job's notification names it
    except Exception:                                    # noqa: BLE001
        pass
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    entry = {"ref": ref, "at": timezone.now().isoformat(timespec="seconds"),
             "path": getattr(request, "path", ""), "method": getattr(request, "method", ""),
             "user": getattr(getattr(request, "user", None), "username", "") or "",
             "error": f"{exc.__class__.__name__}: {exc}"[:500], "traceback": tb[-20000:],
             "version": getattr(settings, "VERSION", ""), "sha": (_release().get("sha") or "")[:12]}
    log.error("%s %s %s\n%s", ref, entry["method"], entry["path"], tb)
    try:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        lines = f.read_text().splitlines()[-(KEEP - 1):] if f.exists() else []
        lines.append(json.dumps(entry))
        f.write_text("\n".join(lines) + "\n")
    except OSError:
        pass
    return ref


def recent(limit=50):
    f = _file()
    if not f.exists():
        return []
    out = []
    for line in reversed(f.read_text().splitlines()[-limit:]):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _when(s):
    try:
        d = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _same(e):
    """Two errors are the same when only ids, numbers and addresses differ."""
    msg = re.sub(r"\d+", "#", _UUID.sub("…", e.get("error", "")))
    return msg[:200], _UUID.sub("…", e.get("path", "")), e.get("method", "")


def grouped(limit=KEEP):
    """The error log for the page: repeats folded into one card (×N), each marked when it was recorded on older
    code than the box runs now — an error that doesn't come back after an update was fixed by it."""
    rel = _release()
    cur, since = (rel.get("sha") or "")[:12], _when(rel.get("installed_at") or "")
    groups = {}
    for e in recent(limit):                      # newest first
        g = groups.get(_same(e))
        if g:
            g["count"] += 1
            g["refs"].append(e["ref"])
            g["first"] = e["at"]
            continue
        at = _when(e.get("at"))
        if e.get("sha"):
            older = bool(cur) and e["sha"] != cur
        else:
            older = bool(since and at and at < since)
        groups[_same(e)] = {**e, "count": 1, "refs": [e["ref"]], "first": e["at"], "older": older}
    return list(groups.values()), {"sha": cur, "since": since}


def clear(refs=(), older=False, everything=False):
    """Take errors out of the log: these references, every one recorded on older code, or all. Returns how many."""
    f = _file()
    if not f.exists():
        return 0
    refs = {r.strip().upper() for r in refs if r}
    if older:
        refs |= {r for g in grouped()[0] if g["older"] for r in g["refs"]}
    keep, gone = [], 0
    for line in f.read_text().splitlines():
        try:
            ref = json.loads(line).get("ref", "")
        except ValueError:
            ref = ""
        if everything or ref.upper() in refs:
            gone += 1
        else:
            keep.append(line)
    f.write_text("\n".join(keep) + ("\n" if keep else ""))
    return gone


class ErrorCaptureMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exc):
        if settings.DEBUG:
            return None
        from django.http import Http404
        from django.core.exceptions import PermissionDenied
        if isinstance(exc, (Http404, PermissionDenied)):
            return None
        ref = record(request, exc)
        from django.shortcuts import render
        from .models import role_of
        admin = bool(getattr(request, "user", None) and request.user.is_authenticated
                     and role_of(request.user) in ("admin", "superadmin"))
        e = recent(1)[0] if admin and recent(1) else None
        return render(request, "core/error500.html", {"ref": ref, "admin": admin, "e": e}, status=500)
