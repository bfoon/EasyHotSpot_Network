"""Partners outside the office. Nothing new is opened: file vouchers ride on the public-address relay TapTap already runs
for web apps (apps/docker/share/). The box keeps one encrypted line out; what arrives there for ``NAME`` goes to /fv/ of
this website and nowhere else. Two addresses come back from TapTap: one for the partner app (https, no pages), and one
with pages, for the web version and customers."""
import logging

from django.conf import settings

from .models import FileVoucherSettings

log = logging.getLogger("ehs.fvouchers")
NAME = "file-vouchers"                      # its name at TapTap; no web app of the box may be called this
ROOT = "/fv"


def on():
    from apps.core.modules import is_enabled
    try:
        return is_enabled("files") and FileVoucherSettings.get().public
    except Exception:                                      # noqa: BLE001 — not sure: closed
        return False


def site():
    """The line for TapTap's list."""
    return [{"app": NAME, "title": "File vouchers", "mode": "site"}] if on() else []


def got(row):
    """TapTap's answer for it."""
    s = FileVoucherSettings.get()
    FileVoucherSettings.objects.filter(pk=s.pk).update(public_url=str(row.get("url") or "")[:200], public_api=str(row.get("api") or "")[:200],
                                                       public_note=str(row.get("note") or "")[:300])


def switch(want):
    """→ '' or why it did not work (then it is off again)."""
    from apps.docker.services import share
    from apps.docker.services.engine import DockerError
    s = FileVoucherSettings.get()
    FileVoucherSettings.objects.filter(pk=s.pk).update(public=want, public_note="")
    try:
        share.changed(strict=want)
    except DockerError as e:
        if want:
            FileVoucherSettings.objects.filter(pk=s.pk).update(public=False, public_note=str(e)[:300])
            return str(e)
    if not want:
        FileVoucherSettings.objects.filter(pk=s.pk).update(public_url="", public_api="")
    return ""


def state():
    from apps.docker.services import share
    s, line = FileVoucherSettings.get(), share.state()
    return {"on": s.public, "url": s.public_url, "api": s.public_api, "note": s.public_note, "ok": bool(line.get("ok")), "text": line.get("text") or ""}


def bases(request=None):
    """The addresses a partner's phone tries, best first: the office network is quicker, the relay works everywhere."""
    s, out = FileVoucherSettings.get(), []
    home = s.home_url.rstrip("/")
    if not home and request is not None and not request.headers.get("X-EHS-Public"):
        home = f"{request.scheme}://{request.get_host()}"
    if home:
        out.append({"via": "network", "url": home + ROOT})
    if s.public and s.public_api:
        out.append({"via": "relay", "url": s.public_api})
    return out


def remember_home(request):
    """The address the box is used at in the office goes into the partners' phones, also into apps downloaded from outside."""
    import ipaddress
    s = FileVoucherSettings.get()
    if s.home_url or request.headers.get("X-EHS-Public"):
        return
    try:
        ip = ipaddress.ip_address(request.get_host().rsplit(":", 1)[0].strip("[]"))
    except ValueError:
        return                                             # a name: it may not exist on a partner's phone
    if ip.is_private and not ip.is_loopback:
        FileVoucherSettings.objects.filter(pk=s.pk).update(home_url=f"{request.scheme}://{request.get_host()}")


def pages_base():
    """The address outside that may show pages and carry a phone's key: only over https."""
    s = FileVoucherSettings.get()
    return s.public_url.rstrip("/") if s.public and s.public_url.startswith("https://") else ""


def customer_base():
    """Where a customer's phone can open their voucher, or ''. The app's own address shows it too (a page without scripts)."""
    s = FileVoucherSettings.get()
    return (pages_base() or s.public_api).rstrip("/") if s.public else ""


def currency():
    return settings.CURRENCY
