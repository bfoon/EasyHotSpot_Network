from django.conf import settings

from .menu import build_menu
from .models import ApplianceSettings, Module, role_of


def appliance(request):
    if request.path.startswith("/portal/"):
        return {}
    try:
        s = ApplianceSettings.get()
        if s.config_dirty and _recheck_due():
            from .services.apply import recheck_dirty
            s.config_dirty = recheck_dirty()
        enabled = Module.enabled_keys()
    except Exception:  # during migrate
        return {}
    role = role_of(request.user) if hasattr(request, "user") else None
    update = heal = None
    if role in ("admin", "superadmin"):
        try:
            from apps.updates.services import banner
            update = banner()
        except Exception:
            update = None
        try:                                  # a restart coming, or the owner's approval needed (apps/healing)
            from apps.healing.services import banner as heal_banner
            heal = heal_banner()
        except Exception:
            heal = None
    return {
        "update_banner": update,
        "heal_banner": heal,
        "appliance": s,
        "ehs_version": settings.VERSION,
        "dry_run": settings.DRY_RUN,
        "currency": s.currency,
        "menu": build_menu(enabled, role, request.user) if role else [],
        "rooms_closed": _rooms_closed(request.user) if role and "files" in enabled else (),
        "user_role": role,
        "modules": enabled,
        "all_plans": _plans(),
    }


def _rooms_closed(user):
    """Links to rooms of the file server that are closed for this person are not shown anywhere (base.html)."""
    from apps.files import parts
    return [u for u in parts.closed_urls(user) if u.startswith("/files/")]


def _plans():
    from apps.hotspot.models import Plan
    return Plan.objects.filter(active=True)


def _recheck_due():
    """At most once a minute, confirm a lit "Unapplied changes" banner against the real config."""
    from django.core.cache import cache
    return cache.add("ehs:dirty-recheck", 1, timeout=60)
