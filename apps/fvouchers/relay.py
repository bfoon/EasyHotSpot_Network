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


def plain(url):
    """An address a partner's phone accepts. The box's own certificate is one it signed itself: Android refuses https with
    it, so on the network the app uses http, like the box's other phone apps."""
    import ipaddress
    import re
    m = re.fullmatch(r"https://(\[[0-9a-fA-F:]+\]|[^/:]+)(:\d+)?(/.*)?", url or "")
    if not m:
        return url
    try:
        ip = ipaddress.ip_address(m.group(1).strip("[]"))
    except ValueError:
        return url
    return url if ip.is_global or m.group(2) not in (None, ":443") else f"http://{m.group(1)}{m.group(3) or ''}"


def got(row):
    """TapTap's answer for it."""
    from apps.taptap.models import TapTapLink
    s = FileVoucherSettings.get()
    if str(row.get("api") or "").startswith("http://") and TapTapLink.get().base_url.startswith("https://"):
        row = {**row, "api": "https://" + row["api"][7:]}          # it would only send the phone on to https, and a scan is not sent twice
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
        out.append({"via": "network", "url": plain(home) + ROOT})
    if s.public and s.public_api:
        out.append({"via": "relay", "url": s.public_api})
    return out


def refresh():
    """The addresses as TapTap has them now, before they are built into an app."""
    from apps.docker.services import share
    from apps.docker.services.engine import DockerError
    if FileVoucherSettings.get().public:
        try:
            share.sync()
        except DockerError as e:
            log.warning("addresses from TapTap: %s", e)


def check():
    """Goes the way a partner's phone goes: out to TapTap and back in to this box. → (works, what to do)"""
    import json
    import urllib.error
    import urllib.request
    s = FileVoucherSettings.get()
    if not s.public:
        return False, "Off: the app only works on this box's own network."
    if not s.public_api:
        return False, s.public_note or "TapTap gave no address yet. Switch it off and on again."
    req = urllib.request.Request(s.public_api.rstrip("/") + "/api/ping", data=b"{}", headers={"Content-Type": "application/json", "User-Agent": "EHS-Vouchers"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read(10000) or b"{}")
        if d.get("ok") and d.get("box") == str(s.pk):
            return True, "Tested: a phone on any internet connection reaches this box."
        return False, "The address leads to something else, not to this box. Switch it off and on again."
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read(10000) or b"{}").get("error") or ""
        except (ValueError, AttributeError):
            said = ""
        if e.code == 503:
            from apps.docker.services import share
            try:
                share.changed(strict=True)                     # starts the line's service when it is not running
                more = "The box has started the line again. Test again in a minute."
            except Exception as x:                             # noqa: BLE001 — a test only reports
                more = f"The box could not start it: {str(x)[:160]}"
            return False, f"TapTap answers, but its line to this box is down. {more} {share.state().get('text') or ''}".strip()
        if e.code == 502:
            return False, "TapTap answers, but its relay for boxes is not running. On TapTap, Platform › Public web apps must say Running."
        if e.code == 404:
            return False, "TapTap does not know this address any more. Switch it off and on again."
        return False, f"TapTap answered {e.code}. {said}".strip()
    except (OSError, ValueError) as e:
        return False, f"The box cannot reach TapTap ({getattr(e, 'reason', None) or e.__class__.__name__})."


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
        FileVoucherSettings.objects.filter(pk=s.pk).update(home_url=plain(f"{request.scheme}://{request.get_host()}"))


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
