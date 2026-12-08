"""
Console Guard: the box's own screen and keyboard are no longer an open door.

Before, anyone who plugged a keyboard into the box got the console menu at once: reset the admin password, open a
shell, open the web UI to the internet, reboot. Now tty1 shows a lock screen (apps/core/console.py):

* **Unlock** with the console PIN, the recovery key, or the username and password of an EasyHotSpot admin.
* **Wrong tries cost time**: 3 → 30 s, 4 → 1 min, 5 → 2 min, 6 → 5 min, 7 → 15 min, then 1 h each. The count
  survives a reboot (it lives in the database), so pulling the plug does not reset it.
* **It locks itself** after a few idle minutes, whatever was open (menu, shell, live sessions), and when an admin
  presses *Lock the console now* on the web page or runs `ehs console lock`.
* **Everything is reported** in the Shield security log and on the alert channels: every unlock (who, how), wrong
  PINs, a shell opened, a USB device plugged in.
* **Lock down the hardware** (agent `console_lockdown`): the boot menu can only be edited with the recovery key (no
  more `init=/bin/bash`), no recovery entries, Ctrl+Alt+Del and SysRq off, no login prompt on the other screens
  (tty2-6), and USB plug-in alerts. The normal boot entry stays unrestricted: the box still starts by itself after
  a power cut.

The recovery key is shown once when it is made. It unlocks the console when the PIN is forgotten, and it is the
boot-menu password (user ``ehs``, the 24 digits without dashes).
"""
import hashlib
import re
import secrets

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

PIN_RE = re.compile(r"^\d{6,12}$")
STEPS = [(3, 30), (4, 60), (5, 120), (6, 300), (7, 900)]      # failures → seconds to wait
AFTER_STEPS = 3600
GRUB_USER = "ehs"
GRUB_ITERATIONS = 10000


class GuardError(ValueError):
    pass


def guard():
    from apps.core.models import ConsoleGuard
    return ConsoleGuard.get()


# ------------------------------------------------------------------ secrets
def weak_pin(pin):
    """Why a PIN is too easy to guess, or ''."""
    if not PIN_RE.match(pin or ""):
        return "The PIN must be 6 to 12 digits."
    if len(set(pin)) == 1:
        return "All digits are the same."
    if pin in "01234567890123456789" or pin in "98765432109876543210":
        return "The digits are in a row."
    if re.fullmatch(r"(\d+)\1+", pin):                   # 121212, 123123, 4545454545
        return "The PIN repeats itself."
    if pin in ("123123", "112233", "121212", "696969", "007007", "199000", "200000"):
        return "That PIN is on every list of common PINs."
    return ""


def set_pin(pin, by=""):
    why = weak_pin(pin)
    if why:
        raise GuardError(why)
    g = guard()
    g.pin_hash, g.pin_set_at = make_password(pin), timezone.now()
    g.failures, g.locked_until = 0, None
    g.save()
    event(5, f"Console PIN {'changed' if by else 'set'}{' by ' + by if by else ''}", category="Console")
    return g


def _digits(text):
    return re.sub(r"\D", "", text or "")


def new_recovery_key(by=""):
    """24 random digits (about 80 bits), shown once as 6 groups of 4. Digits type the same on every keyboard layout
    at the boot menu (which only knows US-English)."""
    raw = "".join(str(secrets.randbelow(10)) for _ in range(24))
    key = "-".join(raw[i:i + 4] for i in range(0, 24, 4))
    g = guard()
    g.recovery_hash, g.recovery_set_at = make_password(raw), timezone.now()
    g.save()
    if g.hardware_locked:      # the boot-menu password follows the key
        lockdown(True, key=key)
    event(5, f"New console recovery key made{' by ' + by if by else ''}", category="Console")
    return key


def grub_hash(password, salt=None):
    """GRUB's password_pbkdf2 line, the same as `grub-mkpasswd-pbkdf2` makes (PBKDF2-HMAC-SHA512)."""
    salt = salt or secrets.token_bytes(64)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, GRUB_ITERATIONS, dklen=64)
    return f"grub.pbkdf2.sha512.{GRUB_ITERATIONS}.{salt.hex().upper()}.{dk.hex().upper()}"


# ------------------------------------------------------------------ unlocking
def wait_seconds(g=None, now=None):
    g = g or guard()
    now = now or timezone.now()
    if g.locked_until and g.locked_until > now:
        return int((g.locked_until - now).total_seconds()) + 1
    return 0


def _delay_for(failures):
    if failures < STEPS[0][0]:
        return 0
    for n, secs in reversed(STEPS):
        if failures >= n:
            return secs if failures <= STEPS[-1][0] else AFTER_STEPS
    return 0


def try_unlock(secret="", username="", password="", now=None):
    """(ok, how, message). Checks the waiting time first: during a lockout nothing is even tried."""
    from datetime import timedelta
    from django.db import transaction

    from apps.core.models import ConsoleGuard
    now = now or timezone.now()
    with transaction.atomic():
        g = ConsoleGuard.objects.select_for_update().get(pk=guard().pk)
        wait = wait_seconds(g, now)
        if wait:
            return False, "", f"Too many wrong tries. Wait {wait} s."
        how, who = "", ""
        if username:
            from django.contrib.auth import authenticate
            from apps.core.models import role_of
            u = authenticate(username=username, password=password)
            if u is not None and u.is_active and role_of(u) in ("superadmin", "admin"):
                how, who = "admin login", u.username
        elif secret:
            digits = _digits(secret)
            if g.pin_hash and PIN_RE.match(secret.strip()) and check_password(secret.strip(), g.pin_hash):
                how = "PIN"
            elif g.recovery_hash and len(digits) == 24 and check_password(digits, g.recovery_hash):
                how = "recovery key"
        if how:
            g.failures, g.locked_until = 0, None
            g.last_unlock_at, g.last_unlock_by = now, f"{how}{' ' + who if who else ''}"[:120]
            g.lock_requested_at = None
            g.save()
        else:
            g.failures += 1
            g.last_failure_at = now
            delay = _delay_for(g.failures)
            g.locked_until = now + timedelta(seconds=delay) if delay else None
            g.save()
    if how:
        event(5, f"Console unlocked with {g.last_unlock_by}", category="Console unlock", action="allowed",
              who=who)
        if g.alert_unlock:
            notify("warning", f"The box's console was unlocked ({g.last_unlock_by})",
                   f"Someone at the box unlocked its screen and keyboard at {timezone.localtime(now):%H:%M} "
                   f"with {g.last_unlock_by}. If this was not you or your staff, change the console PIN now.")
        return True, g.last_unlock_by, ""
    tried = "admin login" if username else "PIN"
    sev = 2 if g.failures >= 5 else (3 if g.failures >= 3 else 4)
    event(sev, f"Wrong {tried} on the box's console ({g.failures} in a row)", category="Console login failure",
          action="blocked" if g.locked_until else "alert", who=username[:120])
    if g.failures in (3, 5, 8) or (g.failures > 8 and g.failures % 5 == 0):
        notify("critical" if g.failures >= 5 else "warning",
               f"{g.failures} wrong tries on the box's console",
               f"Someone at the box typed {g.failures} wrong PINs or passwords in a row. The console now waits "
               f"{_delay_for(g.failures)} s between tries. Check who has access to the box.")
    msg = "Wrong." + (f" Wait {_delay_for(g.failures)} s before the next try." if g.locked_until else "")
    return False, "", msg


def lock_requested(since):
    """True when an admin asked for the console to lock after ``since`` (an aware datetime)."""
    g = guard()
    return bool(g.lock_requested_at and since and g.lock_requested_at > since)


def request_lock(by=""):
    from apps.core.models import ConsoleGuard
    ConsoleGuard.objects.filter(pk=guard().pk).update(lock_requested_at=timezone.now())
    event(5, f"Console lock requested{' by ' + by if by else ''}", category="Console")


def note_shell(who=""):
    event(3, "A shell was opened on the box's console", category="Console shell", who=who)
    notify("warning", "A shell was opened on the box's console",
           "Someone at the box unlocked the console and opened a command shell. If this was not you, change the "
           "console PIN and check the box.")


def note_locked(reason):
    event(5, f"Console locked ({reason})", category="Console")


# ------------------------------------------------------------------ hardware lockdown
def lockdown(on, key=None, by=""):
    """Boot menu password + the rest of the hardware lockdown, through the root agent."""
    from agent import client as agent
    from apps.core.models import ConsoleGuard
    g = guard()
    if on:
        if not g.recovery_hash:
            raise GuardError("Make a recovery key first: it is the boot-menu password.")
        if key is None:
            raise GuardError("Type the recovery key to protect the boot menu with it.")
        digits = _digits(key)
        if not check_password(digits, g.recovery_hash):
            raise GuardError("That is not the recovery key.")
        res = agent.call("console_lockdown", on=True, grub_line=f"password_pbkdf2 {GRUB_USER} {grub_hash(digits)}",
                         timeout=180)
    else:
        res = agent.call("console_lockdown", on=False, timeout=180)
    ConsoleGuard.objects.filter(pk=g.pk).update(hardware_locked=bool(on), hardware_locked_at=timezone.now() if on else None)
    event(4 if on else 3, f"Hardware lockdown turned {'on' if on else 'off'}{' by ' + by if by else ''}",
          category="Console")
    return res


# ------------------------------------------------------------------ reporting
def event(severity, text, category="Console", action="alert", who=""):
    try:
        from apps.security.services.ingest import record
        record({"source": "system", "severity": severity, "category": category, "signature": text[:255],
                "action": action, "who": who[:120], "app_proto": "console", "direction": "internal"},
               score=False, correlate=False)
    except Exception:          # the lock screen must keep working without the security log
        pass


def notify(level, title, message):
    try:
        from apps.monitoring.services import notify as send
        send(level, "security", title, message, dedupe_minutes=1)
    except Exception:
        pass


def status():
    g = guard()
    return {"pin": bool(g.pin_hash), "recovery": bool(g.recovery_hash), "idle_minutes": g.idle_minutes,
            "failures": g.failures, "wait": wait_seconds(g), "last_unlock_at": g.last_unlock_at,
            "last_unlock_by": g.last_unlock_by, "hardware_locked": g.hardware_locked, "alert_unlock": g.alert_unlock}
