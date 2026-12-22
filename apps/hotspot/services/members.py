"""Members log in everywhere the same way: on the box's own pages, on a MikroTik that asks the box (RADIUS), on
TapTap's login pages, and on a TapTap router that hands its customers to the box.

Why members were refused
------------------------
* **Hashed logins.** Every MikroTik login page — TapTap's too — sends the password hashed with a one-time
  challenge (CHAP). Only the clear password can answer that, and the box kept members' passwords as a one-way
  hash: every member who logged in through a router was told "Wrong username or password". The box now keeps
  an encrypted copy beside the hash (Member.password_enc), with every password it sets.
* **Old codes in the way.** A TapTap member that once came in as a code (apps/taptap/align.voucher_to_member)
  keeps that code, ended and hidden, so it can never start again as new. Its name is the member's username, and
  the login found the code first: "This voucher ended (expired)". A hidden code that became a member is the
  member's login now (became_member).

Older members
-------------
Members saved before this update have only the hash. Their password is learnt, never guessed:

* from the code they came in as (TapTap gave it their password), checked against the hash once;
* from any login that carries it in clear (the box's pages, a router sending it plainly);
* from TapTap: TapTap Link's heartbeat lists the TapTap members still waiting (``mpw``, wanted()) and TapTap
  sends their passwords again, the ones its own routers use (TapTap core/ehs_members.py).
"""
import hashlib
import hmac
import re

from django.core.cache import cache
from django.db.models import Q

from ..models import Member, Voucher

TAPTAP_PLAN = r"^taptap-(unlimited-)?member-plan-[0-9]+$"
ASKED = "members:pw:asked:{}"            # this member was listed for TapTap a moment ago (rotates the list)
TRIED = "members:pw:tried"               # members refused for want of their password lately: listed first
OLD_CODE = "members:pw:oldcode:{}"       # the code it came in as was checked already
HEARTBEAT_MAX = 40


def became_member(v):
    """A hidden code whose name is a member's username now: logins with it are the member's."""
    if v is None or not v.removed_at:
        return False
    if (v.ros_extra or {}).get("became_member"):
        return True
    return Member.objects.filter(username__iexact=v.code).exists()


def md5_of(text):
    return hashlib.md5((text or "").encode()).hexdigest()


def typed_matches(given, clear):
    """What a login page sent for this password: as typed, or the MD5 of it (pages that always hash)."""
    given = given or ""
    if clear is None:
        return False
    return hmac.compare_digest(given, clear) or hmac.compare_digest(given.lower(), md5_of(clear))


def old_passwords(m):
    """Passwords this member had before the box kept them encrypted — to check against its hash, never to trust."""
    out = []
    for v in (Voucher.objects.filter(removed_at__isnull=False)
              .filter(Q(code__iexact=m.username) | Q(ros_extra__became_member=str(m.pk)))[:3]):
        out += [v.password, v.code]
    out.append(m.username)                      # TapTap wrote it with no password: the username (align.apply_member)
    from .member_sync import alt_password
    out.append(alt_password(m) or "")           # the router copy's, for a day (member_sync.keep_alt)
    return [p for p in dict.fromkeys(out) if p]


def recover(m, fits):
    """An older member's password, found among old_passwords() that `fits` (a cheap test of what the login sent:
    CHAP's MD5, or the typed text) and checked against the hash. Returns it (and keeps it), or None."""
    if m.password_enc:
        return m.clear_password()
    for pw in old_passwords(m):
        try:
            ok = fits(pw)
        except Exception:
            ok = False
        if ok is True and m.check_password(pw):
            m.learn_password(pw)
            return pw
    return None


def recover_quietly(m):
    """Background: the code it came in as still holds the password TapTap gave it. Checked once per member."""
    if m.password_enc or not cache.add(OLD_CODE.format(m.pk), 1, 30 * 86400):
        return bool(m.password_enc)
    for pw in old_passwords(m)[:3]:
        if m.check_password(pw):
            return m.learn_password(pw)
    return False


def check_login(m, given):
    """The box's own pages and TapTap pages it serves: True when `given` is this member's password."""
    given = given or ""
    from .member_sync import alt_password
    alt = alt_password(m)
    if alt is not None and typed_matches(given, alt):
        return True
    clear = m.clear_password()
    if clear is not None:
        return typed_matches(given, clear)
    if given and m.check_password(given):
        m.learn_password(given)
        return True
    # the page hashed it (MD5) and the box has only the hash: the password the code it came in as had?
    if re.fullmatch(r"[0-9a-fA-F]{32}", given):
        return recover(m, lambda pw: hmac.compare_digest(given.lower(), md5_of(pw))) is not None
    return False


def note_refused(m):
    """A router sent this member's password hashed and the box has only its hash: ask TapTap first."""
    tried = cache.get(TRIED) or []
    tried = [m.pk] + [x for x in tried if x != m.pk]
    cache.set(TRIED, tried[:HEARTBEAT_MAX], 86400)
    cache.delete(ASKED.format(m.pk))


def taptap_members():
    return Member.objects.filter(Q(note__istartswith="TapTap member") | Q(plan__name__iregex=TAPTAP_PLAN))


def waiting():
    """Members whose password the box has only hashed (they log in on the box's pages, not through a router)."""
    return Member.objects.filter(password_enc="")


def wanted(limit=HEARTBEAT_MAX):
    """TapTap members still waiting for their password, for TapTap Link's heartbeat: the ones refused lately first,
    then the rest by name. A name listed for a quarter of an hour that TapTap did not send (one it does not know)
    rests for six hours, so it never holds the others up."""
    import time
    now = time.time()
    qs = taptap_members().filter(password_enc="")
    tried = list(cache.get(TRIED) or [])
    rows = []
    if tried:
        by_pk = dict(qs.filter(pk__in=tried).values_list("pk", "username"))
        rows += [(pk, by_pk[pk]) for pk in tried if pk in by_pk]
    seen = {pk for pk, _ in rows}
    rows += [r for r in qs.order_by("username").values_list("pk", "username")[:500] if r[0] not in seen]
    names = []
    for pk, name in rows:
        if len(names) >= limit:
            break
        if not name or "," in name:
            continue
        key = ASKED.format(pk)
        first = cache.get(key)
        if first is None:
            cache.set(key, now, 6 * 3600)
            first = now
        if now - float(first) > 900:
            continue
        names.append(name)
    return names


def summary():
    """For the members page and the router test."""
    total = Member.objects.count()
    waiting_n = waiting().count()
    return {"total": total, "ready": total - waiting_n, "waiting": waiting_n,
            "taptap_waiting": taptap_members().filter(password_enc="").count()}
