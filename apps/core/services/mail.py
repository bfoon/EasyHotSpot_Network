"""Email from the box: one place for every feature that sends mail (EasySign, payslips, invoices, reports, alarms).

The account is set on System › Email (MailSettings: SMTP host, port, security, user, password — the password kept
encrypted with the box's secret key). Without one, the box uses the EHS_EMAIL_* settings of /etc/easyhotspot as
before. ``Backend`` is Django's EMAIL_BACKEND, so ``send_mail`` and ``EmailMessage`` everywhere use the account.
"""
import base64
import hashlib
import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.core.mail.backends.base import BaseEmailBackend
from django.utils import timezone

log = logging.getLogger("ehs.mail")

# quick choices on the page (the user and password are the shop's own)
PRESETS = [
    {"key": "gmail", "name": "Gmail / Google Workspace", "host": "smtp.gmail.com", "port": 587, "security": "starttls",
     "note": "Use an app password (Google account › Security › 2-Step Verification › App passwords)."},
    {"key": "outlook", "name": "Outlook / Microsoft 365", "host": "smtp.office365.com", "port": 587, "security": "starttls",
     "note": "Your full email address and its password (or an app password when 2-step sign-in is on)."},
    {"key": "zoho", "name": "Zoho Mail", "host": "smtp.zoho.com", "port": 465, "security": "ssl",
     "note": "Your Zoho address and password (or an app-specific password)."},
    {"key": "yahoo", "name": "Yahoo Mail", "host": "smtp.mail.yahoo.com", "port": 465, "security": "ssl",
     "note": "Make an app password in Yahoo account security."},
    {"key": "other", "name": "My own mail server", "host": "", "port": 587, "security": "starttls",
     "note": "Your hosting company gives the server name, port and security."},
]


def _fernet():
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"ehs-mail:" + settings.SECRET_KEY.encode()).digest()))


def lock(text):
    return _fernet().encrypt(text.encode()).decode() if text else ""


def unlock(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:                                       # noqa: BLE001 — the secret key changed: set it again
        return ""


def account():
    from apps.core.models import MailSettings
    try:
        return MailSettings.get()
    except Exception:                                       # noqa: BLE001 — before the migration
        return None


def own(m=None):
    """The account from System › Email, when it is switched on and has a server."""
    m = m if m is not None else account()
    return m if (m is not None and m.enabled and m.host) else None


def ready():
    """Can the box send email at all? (System › Email, or EHS_EMAIL_HOST in /etc/easyhotspot.)"""
    return bool(own() or getattr(settings, "EMAIL_HOST", ""))


def sender(m=None):
    m = own(m)
    if m is not None and (m.from_email or m.username):
        addr = m.from_email or m.username
        name = m.from_name or _business()
        return f"{name} <{addr}>" if name else addr
    return settings.DEFAULT_FROM_EMAIL


def _business():
    try:
        from apps.core.models import ApplianceSettings
        return ApplianceSettings.get().business_name
    except Exception:                                       # noqa: BLE001
        return ""


def connection_for(m, timeout=20):
    return get_connection("django.core.mail.backends.smtp.EmailBackend", host=m.host, port=m.port,
                          username=m.username or None, password=unlock(m.password_enc) or None,
                          use_tls=m.security == "starttls", use_ssl=m.security == "ssl", timeout=timeout)


class Backend(BaseEmailBackend):
    """EMAIL_BACKEND: the account from System › Email, else what /etc/easyhotspot says (SMTP or the log)."""

    def __init__(self, fail_silently=False, **kw):
        super().__init__(fail_silently=fail_silently)
        self.kw = kw

    def _inner(self):
        m = own()
        if m is not None:
            return connection_for(m), m
        fallback = getattr(settings, "EHS_EMAIL_FALLBACK", "") or (
            "django.core.mail.backends.smtp.EmailBackend" if getattr(settings, "EMAIL_HOST", "")
            else "django.core.mail.backends.console.EmailBackend")
        return get_connection(fallback, fail_silently=self.fail_silently), None

    def send_messages(self, messages):
        if not messages:
            return 0
        conn, m = self._inner()
        if m is not None:
            frm, reply = sender(m), m.reply_to
            for msg in messages:
                if not msg.from_email or msg.from_email == settings.DEFAULT_FROM_EMAIL:
                    msg.from_email = frm                      # the account's own address: servers refuse others
                if reply and not msg.reply_to:
                    msg.reply_to = [reply]
        try:
            n = conn.send_messages(messages) or 0
        except Exception as e:
            if m is not None:
                type(m).objects.filter(pk=m.pk).update(last_error=str(e)[:300])
            if not self.fail_silently:
                raise
            return 0
        if m is not None and n:
            from django.db.models import F
            type(m).objects.filter(pk=m.pk).update(sent=F("sent") + n, last_error="")
        return n


def send(to, subject, body, attachments=(), html=None, reply_to=None):
    """One email to one or more people → (ok, error text). attachments: [(name, bytes, mime)]."""
    to = [a for a in ([to] if isinstance(to, str) else to) if a]
    if not to:
        return False, "No email address."
    if not ready():
        return False, "Email is not set up on this box (System › Email)."
    from django.core.mail import EmailMultiAlternatives
    msg = EmailMultiAlternatives(subject, body, None, to, reply_to=[reply_to] if reply_to else None)
    if html:
        msg.attach_alternative(html, "text/html")
    for name, data, mime in attachments:
        msg.attach(name, data, mime)
    try:
        msg.send(fail_silently=False)
        return True, ""
    except Exception as e:                                  # noqa: BLE001
        log.warning("email to %s failed: %s", ", ".join(to), e)
        return False, _plain(e)


def _plain(e):
    """A mail server's refusal in words a shop owner can act on."""
    t = str(e)
    low = t.lower()
    if "authentication" in low or "535" in t or "username and password not accepted" in low:
        return "The mail server refused the user name or password. Gmail and Outlook need an app password."
    if "timed out" in low or "timeout" in low:
        return "The mail server did not answer in time. Check the server name, the port and the internet line."
    if "name or service not known" in low or "getaddrinfo" in low or "nodename" in low:
        return "That mail server name was not found. Check the spelling."
    if "certificate" in low or "ssl" in low or "wrong version number" in low:
        return "The secure connection failed: try the other security choice (587 STARTTLS or 465 SSL)."
    if "connection refused" in low:
        return "The mail server refused the connection on that port."
    return t[:240]


def test(m, to):
    """Send a test email with this account (saved or not) → (ok, error)."""
    if not m.host:
        return False, "Fill in the mail server."
    msg = EmailMessage(f"Test email from {_business() or 'your EasyHotSpot box'}",
                       "This is a test from System › Email on your EasyHotSpot box.\n\n"
                       "If you can read it, the box can send payslips, invoices, EasySign requests and reports.",
                       sender(_as_on(m)), [to], connection=connection_for(m, timeout=15))
    ok, err = True, ""
    try:
        msg.send(fail_silently=False)
    except Exception as e:                                  # noqa: BLE001
        ok, err = False, _plain(e)
    if m.pk:
        type(m).objects.filter(pk=m.pk).update(last_test_at=timezone.now(), last_test_ok=ok, last_error=err[:300])
    return ok, err


def _as_on(m):
    m.enabled = True
    return m
