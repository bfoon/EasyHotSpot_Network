"""Who: from "seat:…", "boss" or "u:12" to real people, minus those who are away, and never somebody deciding for themselves."""
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.files import access

from .models import Colleague, Seat

NAMES = {"starter": "Who asked", "boss": "Their manager", "owner": "Who runs this workflow"}


def _me(uid):
    return Colleague.objects.filter(user_id=uid).select_related("boss", "deputy").first() if uid else None


def boss_of(uid):
    m = _me(uid)
    return m.boss if m and m.boss_id and m.boss_id != uid and m.boss.is_active else None


def stand_in(u):
    """The person, or who stands in for them today (not further than one step)."""
    m = _me(u.pk)
    if m and m.away_until and m.away_until >= timezone.localdate() and m.deputy_id and m.deputy_id != u.pk and access.can_use(m.deputy):
        return m.deputy
    return u


def admins():
    return [u for u in get_user_model().objects.filter(is_active=True).order_by("-is_superuser", "pk") if access.is_admin(u)][:5]


def resolve(who, case, own=True):
    """→ ([people], [what could not be found]). own=False: not the person who asked."""
    U, out, lost = get_user_model(), [], []
    for w in who:
        if w == "starter":
            found = [case.starter] if case.starter_id else []
        elif w == "boss":
            b = boss_of(case.starter_id)
            found = [b] if b else []
        elif w == "owner":
            found = [case.flow.owner] if case.flow.owner_id else []
        elif w.startswith("u:"):
            found = list(U.objects.filter(pk=int(w[2:]), is_active=True))
        else:
            s = Seat.objects.filter(pk=w[5:]).first()
            found = list(s.users.filter(is_active=True)) if s else []
        found = [u for u in found if access.can_use(u)]
        if not found:
            lost.append(name_of(w))
        out += found
    seen, people = set(), []
    for u in out:
        s = stand_in(u)
        if not own and s.pk == case.starter_id:          # who asked stands in for the one who decides: then not them
            s = u
        if s.pk not in seen and (own or s.pk != case.starter_id):
            seen.add(s.pk)
            people.append(s)
    return people, lost


def or_somebody(who, case, own=True):
    """Like resolve(), and never empty while there is somebody: their manager, who runs the workflow, an administrator."""
    people, lost = resolve(who, case, own)
    if people:
        return people, lost, False
    for w in ("boss", "owner"):
        people, _l = resolve([w], case, own)
        if people:
            return people, lost, True
    left = [u for u in admins() if own or u.pk != case.starter_id]
    return left[:1], lost, True


def name_of(w):
    if w in NAMES:
        return NAMES[w]
    if w.startswith("seat:"):
        s = Seat.objects.filter(pk=w[5:]).first()
        return s.name if s else "A seat that is gone"
    u = get_user_model().objects.filter(pk=int(w[2:])).first() if w.startswith("u:") else None
    return access.display_name(u) if u else "Somebody"
