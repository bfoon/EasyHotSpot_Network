"""
Error log — every unexpected error (a "500") gets a short reference, its full traceback is kept on the box,
and administrators see what broke right on the error page.  `ehs errors` shows the same from the terminal.
"""
import json
import logging
import secrets
import traceback
from pathlib import Path

from django.conf import settings
from django.utils import timezone

log = logging.getLogger("ehs.errors")
KEEP = 300


def _file():
    return Path(settings.DATA_DIR) / "errors.jsonl"


def record(request, exc):
    ref = "E-" + secrets.token_hex(3).upper()
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    entry = {"ref": ref, "at": timezone.now().isoformat(timespec="seconds"),
             "path": getattr(request, "path", ""), "method": getattr(request, "method", ""),
             "user": getattr(getattr(request, "user", None), "username", "") or "",
             "error": f"{exc.__class__.__name__}: {exc}"[:500], "traceback": tb[-20000:],
             "version": getattr(settings, "VERSION", "")}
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
