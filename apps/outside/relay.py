"""The whole website of the box as one more part of the line to TapTap (apps/docker/share/), like file vouchers and the
newspaper. The difference: this part keeps cookies, because people sign in, so ehs-share lets nothing through without a
key (share/client.py) and https is a must."""
from django.utils import timezone

from .models import OutsideKey, OutsideSettings

NAME = "box"
PORT = 8890                                # nginx, on 127.0.0.1 only (packaging/nginx/easyhotspot.conf)
NO_HTTPS = ("TapTap gave an address without https, and a password must not travel like that. The administrator of TapTap sets its "
            "apps domain (TAPTAP_APPS_DOMAIN) once, with a certificate; then open it here again.")


def wanted():
    try:
        s = OutsideSettings.get()
        return bool(s.open and (s.until is None or s.until > timezone.now()))
    except Exception:                      # noqa: BLE001 — not sure: closed
        return False


def on():
    return wanted() and OutsideSettings.get().url.startswith("https://")


def address():
    return OutsideSettings.get().url.rstrip("/")


def site():
    return [{"app": NAME, "title": "EasyHotSpot box", "mode": "site"}] if wanted() else []


def got(row):
    url = str(row.get("url") or "").rstrip("/")[:200]
    note = str(row.get("note") or "")[:300] or ("" if url.startswith("https://") else NO_HTTPS)
    OutsideSettings.objects.filter(pk=OutsideSettings.get().pk).update(url=url if url.startswith("https://") else "", note=note)


def keys():
    """{digest: (id, ends)} of the keys that open now: ehs-share asks every two seconds, so taking one away works at once."""
    return {k.hash: (str(k.pk), k.until.timestamp()) for k in OutsideKey.objects.filter(until__gt=timezone.now())}
