"""The Help button in the top bar: whether the manual has something new since this box's last update."""


def help_button(request):
    if request.path.startswith(("/portal/", "/static/", "/api/")) or not getattr(request, "user", None) \
            or not request.user.is_authenticated:
        return {}
    try:
        from . import changes
        from . import manual as man
        changes.check(man.get())               # after an update, the first page anyone opens records what changed
        return {"help_stamp": changes.latest_stamp(), "support_unread": _support_unread(request)}
    except Exception:                          # the manual must never break a page
        return {"help_stamp": 0}


def _support_unread(request):
    """Answers from TapTap support nobody opened yet (Help › Ask TapTap support): a badge on the Help button."""
    try:
        from apps.core.models import role_of
        from apps.taptap.models import SupportRequest
        qs = SupportRequest.objects.filter(unread=True)
        if role_of(request.user) not in ("superadmin", "admin"):
            qs = qs.filter(by=request.user)
        return qs.count()
    except Exception:
        return 0
