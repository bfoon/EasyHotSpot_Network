"""The door of the box: opening and closing it, keys, knocks and spare keys. Everything a page, the console and the
two-minute task do goes through here.

A key never replaces the password. It only decides whose browser gets to see the sign-in page at all:

* a **link** shown at the box (a QR code), good once and for ten minutes;
* a **knock**: a new browser shows a number, and somebody who is already in picks the same number;
* a **spare key** from paper, good once."""
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .models import OutsideKey, OutsideSettings, OutsideTicket, OutsideVisit, digest

log = logging.getLogger("ehs.outside")
COOKIE, HEADER = "__Host-ehs_door", "HTTP_X_EHS_OUTSIDE"
HOURS = [(1, "1 hour"), (8, "8 hours"), (24, "a day"), (168, "a week"), (0, "until I close it")]
QUIET_DAYS = 14                            # "until I close it", and nobody came for so long: closed
LINK_MINUTES, KNOCK_MINUTES, SPARES = 10, 3, 6
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class DoorError(Exception):
    pass


# ---------------------------------------------------------------- what ehs-share and Django say to each other
def token():
    """ehs-share puts this on what came from outside; nobody on the network can guess it."""
    return hmac.new(settings.SECRET_KEY.encode(), b"ehs-outside", "sha256").hexdigest()


def note(what, text="", ip="", good=True):
    OutsideVisit.objects.create(what=what, text=str(text)[:160], ip=str(ip or "")[:45], good=good)
    old = OutsideVisit.objects.values_list("pk", flat=True)[500:501]
    if old:
        OutsideVisit.objects.filter(pk__lte=old[0]).delete()


def _tell(level, title, text, minutes=0):
    from apps.monitoring.services import notify
    try:
        notify(level, "outside", title, text, dedupe_minutes=minutes)
    except Exception:                      # noqa: BLE001
        log.exception("notice")


# ---------------------------------------------------------------- open and close
def address():
    """The address from anywhere while it is open, else ""."""
    from . import relay
    return OutsideSettings.get().url if relay.on() else ""


def open_up(hours=1, by=""):
    from apps.docker.services import share
    from apps.docker.services.engine import DockerError
    if int(hours) not in dict(HOURS):
        raise DoorError("Choose how long.")
    now, row = timezone.now(), OutsideSettings.objects.filter(pk=OutsideSettings.get().pk)
    row.update(open=True, until=now + timedelta(hours=int(hours)) if int(hours) else None, note="", opened_at=now, opened_by=str(by)[:80], last_visit=None)
    try:
        share.changed(strict=True)
        s = OutsideSettings.get()
        if not s.url:
            raise DockerError(s.note or "TapTap gave no address.")
    except DockerError as e:
        why = str(e)[:400]
        row.update(open=False, until=None, note=why, url="")
        _quietly()
        raise DoorError(why) from None
    note("opened", f"opened by {by or 'the console'}")
    _tell("info", "The box can be opened from anywhere", f"{by or 'Somebody at the console'} opened it "
          + (f"for {dict(HOURS)[int(hours)]}." if int(hours) else "until it is closed by hand.") + " Close it on System, Open from anywhere.")
    return OutsideSettings.get()


def _quietly():
    from apps.docker.services import share
    try:
        share.changed()
    except Exception:                      # noqa: BLE001 — ehs-share itself stops serving within two seconds
        log.warning("telling TapTap", exc_info=True)


def close(by="", why=""):
    s = OutsideSettings.get()
    was = s.open
    OutsideSettings.objects.filter(pk=s.pk).update(open=False, until=None, note="")
    OutsideTicket.objects.filter(kind__in=("link", "knock")).delete()
    if was:
        _quietly()
        note("closed", f"closed: {why}" if why else f"closed by {by or 'the console'}")
    OutsideSettings.objects.filter(pk=s.pk).update(url="")


def tick():
    """Every two minutes: closes when the time is over, or when nobody came for two weeks. Old tickets go."""
    now, s = timezone.now(), OutsideSettings.get()
    OutsideTicket.objects.filter(until__lt=now).delete()
    OutsideKey.objects.filter(until__lt=now - timedelta(days=30)).delete()
    if not s.open:
        return ""
    if s.until and s.until <= now:
        why = "its time was over"
    elif not s.until and now - max(x for x in (s.opened_at or now, s.last_visit) if x) > timedelta(days=QUIET_DAYS):
        why = f"nobody came for {QUIET_DAYS} days"
        _tell("info", "The box was closed from outside", f"It was open from anywhere, and {why}.")
    else:
        return ""
    close(why=why)
    return why


# ---------------------------------------------------------------- keys
def _browser(agent):
    a = agent or ""
    what = next((n for k, n in (("Edg", "Edge"), ("OPR", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                                ("CriOS", "Chrome"), ("Safari", "Safari")) if k in a), "A browser")
    on = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS", "Mac"), ("CrOS", "Chromebook"),
                              ("Linux", "Linux")) if k in a), "")
    return f"{what} on {on}" if on else what


def _key(how, name, agent, by=None):
    secret = secrets.token_urlsafe(32)
    days = max(1, min(365, OutsideSettings.get().key_days))
    k = OutsideKey.objects.create(name=(name or _browser(agent))[:60], hash=digest(secret), how=how, browser=_browser(agent)[:80], made_by=by,
                                  until=timezone.now() + timedelta(days=days))
    return k, secret


def new_link(by=None, name=""):
    """→ (address with the one-time secret after #, so it is in no log, when it ends)"""
    base = address()
    if not base:
        raise DoorError("Open it first.")
    secret, until = secrets.token_urlsafe(24), timezone.now() + timedelta(minutes=LINK_MINUTES)
    OutsideTicket.objects.filter(kind="link", state="waiting").delete()          # one at a time
    OutsideTicket.objects.create(kind="link", hash=digest("link:" + secret), name=name[:60], until=until, made_by=by)
    return f"{base}/outside/door/#k={secret}", until


def new_spares(by=None):
    """Six codes for paper, shown once; the old ones stop."""
    OutsideTicket.objects.filter(kind="spare").delete()
    out = []
    for _ in range(SPARES):
        c = "".join(secrets.choice(LETTERS) for _ in range(12))
        OutsideTicket.objects.create(kind="spare", hash=digest("spare:" + c), until=timezone.now() + timedelta(days=365), made_by=by)
        out.append("-".join((c[:4], c[4:8], c[8:])))
    note("spares", "new spare keys were made")
    return out


def _slow(ip):
    """Wrong tries: 6 in 15 minutes from one address, 40 from everywhere."""
    return (cache.get(f"outside:bad:{ip}") or 0) >= 6 or (cache.get("outside:bad") or 0) >= 40


def _bad(ip, text):
    for k in (f"outside:bad:{ip}", "outside:bad"):
        cache.add(k, 0, 900)
        try:
            n = cache.incr(k)
        except ValueError:
            n = 1
    note("refused", text, ip, good=False)
    if n == 10:
        _tell("warning", "Somebody tries keys at the box's door", f"{n} wrong keys in 15 minutes, the last from {ip}. Nobody got in with them.", 60)


def use(kind, secret, ip="", agent="", name=""):
    """A link or a spare key becomes a key of this browser. → (key, secret)"""
    if _slow(ip):
        raise DoorError("Too many wrong tries. Wait 15 minutes.")
    secret = str(secret or "").strip()[:80]
    if kind == "spare":
        secret = "".join(c for c in secret.upper() if c.isalnum())
    # taken in one step: two browsers with the same link never both get in
    row = OutsideTicket.objects.filter(kind=kind, hash=digest(f"{kind}:{secret}"), until__gt=timezone.now()).first() if secret else None
    if row is None or not OutsideTicket.objects.filter(pk=row.pk, state="waiting").update(state="used"):
        _bad(ip, "a link that is used or too old" if kind == "link" else "a wrong spare key")
        raise DoorError("This link was used already, or is older than ten minutes. Make a new one at the box." if kind == "link" else "That is not one of the spare keys, or it was used already.")
    k, key = _key(kind, name or row.name, agent, row.made_by)
    note("key", f"{k.name} got a key ({'the link from the box' if kind == 'link' else 'a spare key from paper'})", ip)
    if kind == "spare":
        left = OutsideTicket.objects.filter(kind="spare", state="waiting").count()
        _tell("warning", "A spare key was used", f"{k.name} came in with a spare key from paper ({ip}). {left} left. Was it not you? Take the key away on System, Open from anywhere.")
    return k, key


def app_key(user, agent="", name="", have=""):
    """A desktop app (desktop/ in this repository), signed in at the box: its key for the way through TapTap. The same key goes on
    while it is good for another week. → (secret, until), or DoorError with the reason."""
    from apps.core.models import role_of
    what = next((n for a, n in (("EHS-Connect/", "EHS Connect"), ("EHS-Code/", "EasyCode"), ("EHS-Photos/", "EHS Photos"), ("EHS-Files/", "EHS Files"), ("EasyProtect/", "EasyProtect")) if a in agent), "Business Apps")
    s = OutsideSettings.get()
    if not address():
        raise DoorError("closed")
    if s.who == "admins" and role_of(user) not in ("admin", "superadmin"):
        raise DoorError("admins")
    now, title = timezone.now(), f"{what}, {name or 'a computer'} ({user.get_username()})"[:60]
    old = OutsideKey.objects.filter(hash=digest(have), how="app", made_by=user, until__gt=now + timedelta(days=min(7, s.key_days // 2))).first() if have else None
    if old:
        return have, old.until
    OutsideKey.objects.filter(how="app", made_by=user, name=title).delete()          # one for each computer
    k, secret = _key("app", title, agent, user)
    note("key", f"{title} got a key at the box")
    return secret, k.until


# ---------------------------------------------------------------- knocking
def knock(ip="", agent="", name=""):
    """→ (ticket, secret for the browser that knocks)"""
    s = OutsideSettings.get()
    if not s.knocking:
        raise DoorError("Knocking is switched off here. Use a link from the box or a spare key.")
    now = timezone.now()
    waiting = OutsideTicket.objects.filter(kind="knock", state="waiting", until__gt=now)
    if waiting.filter(ip=ip).exists() or waiting.count() >= 3:
        raise DoorError("Somebody is knocking already. Wait three minutes.")
    n = f"outside:knock:{ip}"
    cache.add(n, 0, 3600)
    if cache.incr(n) > 5:
        raise DoorError("That is enough knocking for this hour.")
    secret = secrets.token_urlsafe(24)
    t = OutsideTicket.objects.create(kind="knock", hash=digest("knock:" + secret), number=secrets.randbelow(90) + 10, ip=ip[:45], browser=_browser(agent)[:80],
                                     name="".join(c for c in str(name or "") if c.isprintable())[:40], until=now + timedelta(minutes=KNOCK_MINUTES))
    note("knock", f"{t.name or 'Somebody'} knocked, {t.browser}", ip)
    _tell("warning", "Somebody knocks at the box's door", f"{t.name or 'No name given'}, {t.browser}, from {ip}. If you know who it is, open System, Open from anywhere, and "
          "pick the number they see. If not, do nothing.")
    return t, secret


def choices(t):
    """The right number among three, always in the same places for the same knock."""
    import random
    r = random.Random(str(t.pk))
    out = {t.number}
    while len(out) < 3:
        out.add(r.randrange(10, 100))
    out = sorted(out)
    r.shuffle(out)
    return out


def waiting():
    out = list(OutsideTicket.objects.filter(kind="knock", state="waiting", until__gt=timezone.now()))
    for t in out:
        t.choices = choices(t)
    return out


def answer(pk, number=None, by=None):
    """number None: no. A wrong number is a no too: then somebody else is knocking than the one you talk to."""
    t = OutsideTicket.objects.filter(pk=pk, kind="knock", state="waiting", until__gt=timezone.now()).first()
    if t is None:
        raise DoorError("Nobody knocks any more.")
    yes = number is not None and str(number) == str(t.number)
    OutsideTicket.objects.filter(pk=t.pk, state="waiting").update(state="yes" if yes else "no", made_by=by)
    note("knock", f"{t.name or t.browser}: {'let in' if yes else 'not let in'} by {by or 'the console'}", t.ip, good=yes)
    if number is not None and not yes:
        raise DoorError(f"The number was not {number}. The door stays closed: ask them to knock again.")
    return yes


def look(secret, agent=""):
    """The browser that knocked asks. → (state, key secret or "")"""
    t = OutsideTicket.objects.filter(kind="knock", hash=digest("knock:" + str(secret or ""))).first()
    if t is None or (t.until <= timezone.now() and t.state != "yes"):
        return "gone", ""
    if t.state == "yes":
        if not OutsideTicket.objects.filter(pk=t.pk, state="yes").update(state="used"):
            return "gone", ""
        _k, key = _key("knock", t.name, agent, t.made_by)
        return "yes", key
    return ("no" if t.state == "no" else "waiting" if t.state == "waiting" else "gone"), ""


def seen(key_id, ip="", user=""):
    """A key at work: written down at most once a minute."""
    if not cache.add(f"outside:seen:{key_id}:{user}", 1, 60):
        return
    now, k = timezone.now(), OutsideKey.objects.filter(pk=key_id).first()
    if k is None:
        return
    if not k.last_at or now - k.last_at > timedelta(minutes=30) or k.last_ip != ip:
        note("visit", f"{k.name}" + (f", signed in as {user}" if user else ""), ip)
    OutsideKey.objects.filter(pk=k.pk).update(last_at=now, last_ip=ip[:45], **({"last_user": user[:80]} if user else {}))
    OutsideSettings.objects.update(last_visit=now)
