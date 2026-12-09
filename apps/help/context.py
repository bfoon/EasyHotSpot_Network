"""The Help button in the top bar: whether the manual has something new since this box's last update."""


def help_button(request):
    if request.path.startswith(("/portal/", "/static/", "/api/")) or not getattr(request, "user", None) \
            or not request.user.is_authenticated:
        return {}
    try:
        from . import changes
        from . import manual as man
        changes.check(man.get())               # after an update, the first page anyone opens records what changed
        return {"help_stamp": changes.latest_stamp()}
    except Exception:                          # the manual must never break a page
        return {"help_stamp": 0}
