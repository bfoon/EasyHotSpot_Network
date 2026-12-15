"""Admin sign-ins and failures feed the security log (and protect admins from being blocked)."""
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.dispatch import receiver


def _ip(request):
    return getattr(request, "client_ip", None) or (request.META.get("REMOTE_ADDR") if request else None)


@receiver(user_login_failed)
def admin_login_failed(sender, credentials=None, request=None, **kw):
    if request is None or request.path.startswith("/portal/"):
        return
    try:
        from .services.ingest import record
        user = (credentials or {}).get("username", "?")
        record({"source": "admin", "severity": 4, "category": "Admin login failure",
                "signature": f"Web admin login failed for '{str(user)[:40]}'", "src_ip": _ip(request),
                "dst_port": 443, "app_proto": "http"})
    except Exception:
        pass


@receiver(user_logged_in)
def admin_logged_in(sender, request=None, user=None, **kw):
    if request is None:
        return
    try:
        from django.core.cache import cache
        from .services.ingest import record
        from .services.response import note_admin_ip
        ip = _ip(request)
        note_admin_ip(ip)
        from apps.core.models import AdminSeen
        AdminSeen.note(ip)                          # the admin page stays reachable from here (admin lifeline)
        key = f"security:admin-known:{user.pk}:{ip}"
        new = not cache.get(key)
        cache.set(key, 1, 90 * 86400)
        record({"source": "admin", "severity": 4 if new else 5, "category": "Admin login", "action": "allowed",
                "signature": f"Web admin '{user.username}' signed in{' from a new address' if new else ''}",
                "src_ip": ip, "app_proto": "http"}, score=False, correlate=False)
    except Exception:
        pass
