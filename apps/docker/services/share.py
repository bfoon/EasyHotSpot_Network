"""A web app's public address: https through TapTap's relay, on only while its owner wants it.

The box tells TapTap which apps are public (``sync``: the whole list each time) and gets each one's address back. The
line itself is ehs-share's (share/client.py). Same credential and same subscription as the relay of the phone app
(apps/link/services/relayclient.py)."""
import logging

from django.core.cache import cache
from django.utils import timezone

from ..models import DockerSettings, WebApp
from .engine import DockerError, call

log = logging.getLogger("ehs.share")
STATE = "share:line"
HOURS = [(0, "until I close it"), (1, "1 hour"), (24, "a day"), (168, "a week")]


def _ask(path, **extra):
    from apps.link.services import relayclient
    from apps.taptap.license import relay_allowed
    ok, why = relay_allowed("link")
    if not ok:
        raise DockerError(why)
    try:
        return relayclient._taptap(path, "apps", root="app-relay", extra=extra)
    except relayclient.RelayError as e:
        text = str(e)
        if e.code == 404:
            text = "This TapTap server can't show web apps yet: update TapTap and start its app relay."
        raise DockerError(text) from None


def _rows():
    if DockerSettings.get().access_stopped:
        return []
    return [a for a in WebApp.objects.exclude(share="off") if a.shared != "off"]


def sync():
    """Tell TapTap the whole list; keep the addresses it gives."""
    from apps.buddy import relay as paper                 # newspaper links, and file vouchers, use the same line
    from apps.fvouchers import relay as fv
    from apps.fleet import relay as road                  # phones of the fleet, and customers' links
    from apps.outside import relay as whole               # the box's own pages, while their owner keeps them open
    rows, vouchers = _rows(), fv.site() + paper.site() + road.site() + whole.site()
    r = _ask("/sites", sites=vouchers + [{"app": a.name, "title": a.title[:80], "mode": a.shared} for a in rows])
    got = {s.get("app"): s for s in r.get("sites") or [] if isinstance(s, dict)}
    for part in (fv, paper, road, whole):
        if part.site():
            part.got(got.get(part.NAME) or {})
    for a in rows:
        s = got.get(a.name) or {}
        WebApp.objects.filter(pk=a.pk).update(share_url=str(s.get("url") or "")[:200], share_api=str(s.get("api") or "")[:200],
                                              share_note=str(s.get("note") or "")[:300])
    WebApp.objects.exclude(pk__in=[a.pk for a in rows]).exclude(share_url="", share_api="").update(share_url="", share_api="")
    from . import djangokit
    djangokit.sync_hosts()                               # Django answers the new address at once
    return got


def set_share(app, mode, hours=0):
    if mode not in dict(WebApp.SHARE):
        raise DockerError("Choose what is public.")
    until = timezone.now() + timezone.timedelta(hours=int(hours)) if mode != "off" and int(hours or 0) else None
    WebApp.objects.filter(pk=app.pk).update(share=mode, share_until=until, share_note="")
    try:
        changed(strict=mode != "off")
    except DockerError:
        WebApp.objects.filter(pk=app.pk).update(share="off", share_until=None)
        raise
    app.refresh_from_db()
    return app


def changed(strict=False):
    """After anything that opens or closes an app: the list at TapTap, and the service on or off. Closing never waits
    for TapTap: the box itself stops serving within two seconds."""
    from apps.buddy import relay as paper
    from apps.buddy.models import BuddySettings
    from apps.fleet import relay as road
    from apps.fleet.models import FleetSettings
    from apps.fvouchers import relay as fv
    from apps.fvouchers.models import FileVoucherSettings
    from apps.outside import relay as whole
    from apps.outside.models import OutsideSettings
    try:
        if strict or FleetSettings.objects.exclude(outside_api="").exists() or OutsideSettings.objects.exclude(url="").exists() or BuddySettings.objects.exclude(outside_api="").exists() or FileVoucherSettings.objects.exclude(public_api="").exists() or WebApp.objects.exclude(share_url="", share_api="").exists():
            sync()
    except DockerError:
        if strict:
            raise
    try:
        call("share_service", on=bool(_rows() or fv.site() or paper.site() or road.site() or whole.site()), timeout=60)
    except DockerError:
        if strict:
            raise
        log.warning("share service", exc_info=True)


def expire():
    """Every two minutes: public addresses whose time is over are closed at TapTap too."""
    n = WebApp.objects.exclude(share="off").filter(share_until__lte=timezone.now()).update(share="off", share_until=None)
    if n:
        changed()
    return n


def open_line():
    """A ticket for a new line (ehs-share asks): the list goes first, so TapTap knows what the line may carry."""
    sync()
    r = _ask("/open")
    if not r.get("host") or not r.get("ticket"):
        raise DockerError("TapTap gave no line.")
    return r


def note(ok, text):
    cache.set(STATE, {"ok": ok, "text": text, "at": timezone.now().isoformat()}, 3600)


def state():
    return cache.get(STATE) or {}
