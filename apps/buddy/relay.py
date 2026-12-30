"""Newspaper links that open from anywhere: the same line through TapTap that carries web apps and file vouchers
(apps/docker/share/, apps/fvouchers/relay.py). What arrives there for NAME goes to /news/ of this website and nowhere else."""
from .models import BuddySettings

NAME, ROOT = "newspaper", "/news"


def on():
    from apps.core.modules import is_enabled
    try:
        b = BuddySettings.get()
        return is_enabled("buddy") and b.enabled and b.news and b.outside
    except Exception:  # noqa: BLE001 — not sure: closed
        return False


def site():
    return [{"app": NAME, "title": "Newspaper", "mode": "site"}] if on() else []


def got(row):
    from apps.taptap.models import TapTapLink
    api = str(row.get("api") or "")
    if api.startswith("http://") and TapTapLink.get().base_url.startswith("https://"):
        api = "https://" + api[7:]
    BuddySettings.objects.filter(pk=BuddySettings.get().pk).update(outside_url=str(row.get("url") or "")[:200], outside_api=api[:200], outside_note=str(row.get("note") or "")[:300])


def switch(want):
    """→ '' or why it did not work (then it is off again)."""
    from apps.docker.services import share
    from apps.docker.services.engine import DockerError
    b = BuddySettings.objects.filter(pk=BuddySettings.get().pk)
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


def base(own=""):
    """Where a link starts, and whether it opens from anywhere. own: the box's address as its reader uses it."""
    import ipaddress
    from urllib.parse import urlsplit

    from apps.files.models import FilesSettings
    b, mine = BuddySettings.get(), FilesSettings.get().public_url.strip().rstrip("/")
    if on() and (b.outside_api or b.outside_url):
        return (b.outside_url if b.outside_url.startswith("https://") else b.outside_api or b.outside_url).rstrip("/"), True
    if mine:
        return (mine if "://" in mine else f"https://{mine}") + ROOT, True
    if not own:
        return "", False
    try:
        far = ipaddress.ip_address(urlsplit(own).hostname or "").is_global
    except ValueError:
        far = False
    return own + ROOT, far
