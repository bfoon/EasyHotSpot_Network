"""What the rest of the box asks and tells: is this file linked, may it be changed, it was saved."""
from django.core.cache import cache

LOCKED = "This file is live from Kura, so it cannot be changed here. Save a copy and work on that; the answers in Kura stay as they are."


def any_links():
    n = cache.get("knock:any")
    if n is None:
        from .models import KnockLink
        n = KnockLink.objects.exists()
        cache.set("knock:any", n, 60)
    return n


def link_of(f):
    from .models import KnockLink
    if not f.name.lower().endswith((".xlsx", ".pptx", ".ehslides", ".csv")) or not any_links():
        return None
    return KnockLink.objects.select_related("account").filter(file_id=f.pk).first()


def locked(f):
    x = link_of(f)
    return bool(x and x.locked)


def in_sheets(f):
    """A linked Excel file opens in Sheets as itself (not as a copy) — unless it is too large for a browser."""
    x = link_of(f)
    return bool(x and x.kind in ("data", "form") and f.size <= 3_000_000)


def badge(f):
    """For the file list."""
    x = link_of(f)
    return {"kind": x.kind, "state": x.state, "locked": x.locked, "sheet": x.kind in ("data", "form") and f.size <= 3_000_000, "label": x.get_kind_display()} if x else None


def saved(f, note=""):
    """The file has new content (a new version, or the same session went on). ``note``: “editing” while somebody types."""
    x = link_of(f)
    if x is None or x.locked:
        return
    from django.db import transaction

    from .models import KnockLink
    if f.blob.sha256 == x.sha:
        if x.state in ("changed", "problem"):
            KnockLink.objects.filter(pk=x.pk).update(state="ok", note="", news={})
        return
    KnockLink.objects.filter(pk=x.pk).update(state="changed", note="")
    # Somebody typing in the editor is not done yet: that goes over with “Save to Kura” (or Ctrl+S).
    if x.auto and note != "editing":
        from .tasks import push
        transaction.on_commit(lambda: push.delay(str(x.pk)))
