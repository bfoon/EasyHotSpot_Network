"""Phones as trackers, and links for customers, from anywhere: the line through TapTap that newspaper links use, too
(apps/buddy/relay.py). What arrives there for NAME goes to /onroad/ of this website and nowhere else."""
from .models import FleetSettings

NAME, ROOT = "onroad", "/onroad"


def on():
    from apps.core.modules import is_enabled
    try:
        return is_enabled("fleet") and FleetSettings.get().outside
    except Exception:                                              # noqa: BLE001 — not sure: closed
        return False


def site():
    return [{"app": NAME, "title": "On the road", "mode": "site"}] if on() else []


def got(row):
    from apps.taptap.models import TapTapLink
    api = str(row.get("api") or "")
    if api.startswith("http://") and TapTapLink.get().base_url.startswith("https://"):
        api = "https://" + api[7:]
    FleetSettings.objects.filter(pk=FleetSettings.get().pk).update(outside_url=str(row.get("url") or "")[:200], outside_api=api[:200], outside_note=str(row.get("note") or "")[:300])


def switch(want):
    """→ "" or why it did not work (then it is off again)."""
    from apps.docker.services import share
    from apps.docker.services.engine import DockerError
    b = FleetSettings.objects.filter(pk=FleetSettings.get().pk)
    b.update(outside=want, outside_note="")
    try:
        share.changed(strict=want)
    except DockerError as e:
        if want:
            b.update(outside=False, outside_note=str(e)[:300])
            return str(e)
    if not want:
        b.update(outside_url="", outside_api="")
    return ""


def base(request=None):
    """→ (where a link starts, does it open from anywhere)"""
    s = FleetSettings.get()
    if on() and (s.outside_api or s.outside_url):
        return (s.outside_url if s.outside_url.startswith("https://") else s.outside_api or s.outside_url).rstrip("/"), True
    from apps.files.models import FilesSettings
    mine = FilesSettings.get().public_url.strip().rstrip("/")
    if mine:
        return (mine if "://" in mine else f"https://{mine}") + ROOT, True
    return (request.build_absolute_uri(ROOT).rstrip("/") if request else ROOT), False
