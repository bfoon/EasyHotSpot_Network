"""What an update changed in the manual.

The manual ships with the code, so an update brings its new tips with it.  The box keeps one hash per tip
(ManualState); when the manual it runs differs from the one it saw last, it records which tips are new, changed or
gone (ManualChange).  Those tips wear a New / Updated badge for BADGE_DAYS, What's new lists them with the update
that brought them, and the Help button shows a dot until you have looked.

The first look on a box only records the starting point: nothing is "new" on a fresh install.
"""
import datetime

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import manual as man
from .models import ManualChange, ManualState

BADGE_DAYS = 30
KNOWN = "help:fp:"


def _installed_sha():
    try:
        from apps.updates.services import installed
        return (installed() or {}).get("sha", "")[:40]
    except Exception:
        return ""


def check(m=None):
    """Compare the manual with what the box saw last; record a ManualChange when tips differ. Cheap when nothing
    changed (one cache lookup)."""
    m = m or man.get()
    if cache.get(KNOWN + m.fingerprint):
        return None
    if not cache.add("help:check-lock", 1, timeout=30):
        return None
    try:
        with transaction.atomic():
            st = ManualState.get()
            st = ManualState.objects.select_for_update().get(pk=st.pk)
            now = {s.id: {"h": s.hash, "t": s.title, "c": s.chapter.slug} for s in m.sections}
            change = None
            if st.fingerprint and st.fingerprint != m.fingerprint:
                old = st.sections or {}
                added = [i for i in now if i not in old]
                changed = [i for i in now if i in old and old[i].get("h") != now[i]["h"]]
                removed = [old[i].get("t", i) for i in old if i not in now]
                if added or changed or removed:
                    change = ManualChange.objects.create(version=settings.VERSION, sha=_installed_sha(),
                                                         added=added, changed=changed, removed=removed)
            if st.fingerprint != m.fingerprint:
                st.fingerprint, st.sections = m.fingerprint, now
                st.save()
        cache.set(KNOWN + m.fingerprint, 1, timeout=24 * 3600)
        cache.delete_many(["help:badges", "help:latest"])
        return change
    finally:
        cache.delete("help:check-lock")


def recent(days=BADGE_DAYS):
    since = timezone.now() - datetime.timedelta(days=days)
    return list(ManualChange.objects.filter(at__gte=since))


def badges():
    """tip id → "new" | "updated", for changes in the last BADGE_DAYS days (the newest change wins)."""
    out = cache.get("help:badges")
    if out is not None:
        return out
    out = {}
    for ch in reversed(recent()):              # oldest first, so newer changes overwrite
        for i in ch.added:
            out[i] = "new"
        for i in ch.changed:
            out[i] = "updated" if out.get(i) != "new" else "new"
    cache.set("help:badges", out, timeout=300)
    return out


def latest_stamp():
    """A number that grows with every change — the Help button's "something new" dot compares it with what this
    browser has seen."""
    out = cache.get("help:latest")
    if out is None:
        ch = ManualChange.objects.order_by("-at").first()
        out = int(ch.at.timestamp()) if ch and ch.at >= timezone.now() - datetime.timedelta(days=BADGE_DAYS) else 0
        cache.set("help:latest", out, timeout=300)
    return out


def whats_new(m=None, limit=8):
    """What the box's own updates brought: the tips each one changed, and the installed releases with their notes."""
    m = m or man.get()
    out = []
    for ch in ManualChange.objects.all()[:limit]:
        out.append({"at": ch.at, "sha": ch.sha[:8], "version": ch.version,
                    "added": [s for s in (m.section(i) for i in ch.added) if s],
                    "changed": [s for s in (m.section(i) for i in ch.changed) if s],
                    "removed": ch.removed})
    releases = []
    try:
        from apps.updates.models import Release
        for r in Release.objects.filter(status="installed").order_by("-installed_at")[:limit]:
            releases.append({"title": r.title, "at": r.installed_at, "sha": r.short, "notes": r.notes,
                             "urgency": r.urgency, "commits": (r.commits or [])[-12:]})
    except Exception:          # the updates app is optional on a dev box
        pass
    return {"changes": out, "releases": releases}
