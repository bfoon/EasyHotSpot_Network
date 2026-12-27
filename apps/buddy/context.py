"""What every page of the box needs to put Easy in his corner. {} where he is not wanted; one cached look otherwise."""
from django.core.cache import cache

from apps.core.models import role_of


def config(user):
    from .models import BuddyPerson, BuddySettings
    b = BuddySettings.get()
    if not b.enabled or role_of(user) not in b.roles:
        return {}
    p = BuddyPerson.objects.filter(user=user).first() or BuddyPerson(user=user)
    return {} if p.hidden else {"name": b.name, "size": p.size, "fur": p.fur, "wear": p.wear, "shape": p.shape, "movable": p.movable, "voice": p.voice, "inform": p.inform, "engine": b.engine, "lang": b.language}


def key(user):
    from .models import BuddySettings
    b = cache.get_or_set("buddy:v", lambda: str(BuddySettings.get().updated.timestamp()), 60)
    return f"buddy:cfg:{user.pk}:{b}"


def friend(request):
    u = getattr(request, "user", None)
    if u is None or not u.is_authenticated or request.path.startswith("/portal/"):
        return {}
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("buddy"):
            return {}
        return {"easy": cache.get_or_set(key(u), lambda: config(u), 60)}
    except Exception:                                      # noqa: BLE001 — a page never fails over a pet
        return {}


def changed(user=None):
    if user is not None:
        cache.delete(key(user))
    else:
        cache.delete("buddy:v")
