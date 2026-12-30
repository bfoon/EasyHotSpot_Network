"""Web pages of the file server. Each page is a shell; the work happens in static/files/files.js over the API."""
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.urls import path

from . import access


def _page(tpl, title, admin=False):
    def view(request, *a, **kw):
        u = request.user
        if not access.can_use(u):
            return render(request, "files/no_access.html", {"title": title}, status=403)
        if admin and not access.is_admin(u):
            return HttpResponseForbidden("Only an administrator can open this page.")
        return render(request, tpl, {"title": title, "is_admin": access.is_admin(u), "fview": kw.get("view", ""),
                                     "start": kw.get("fid", "")})
    return view


def rooms(request):
    """Which rooms of the file server are on, for administrators: one switch each, at work at once."""
    from django.http import JsonResponse
    from django.shortcuts import redirect

    from apps.core.models import audit

    from . import parts
    if not access.is_admin(request.user):
        return HttpResponseForbidden("Only an administrator can open this page.")
    if request.method == "POST":
        key, state = request.POST.get("key", ""), request.POST.get("state", "")
        try:
            parts.switch(key, state)
        except ValueError as e:
            return JsonResponse({"error": str(e)}, status=400)
        audit(request, "files.room", None, room=key, state=state)
        if request.POST.get("next", "").startswith("/files/"):       # "Turn it on" on a closed room's page
            return redirect(request.POST["next"])
        return JsonResponse({"states": parts.states()})
    st = parts.states()
    return render(request, "files/rooms.html", {"title": "File server rooms", "rooms": [{**p, "state": st[p["key"]], "needs_label": parts.BY_KEY[p["needs"]]["label"] if p.get("needs") else ""}
                                                                                       for p in parts.PARTS]})


urlpatterns = [
    path("rooms/", rooms),
    path("", _page("files/explorer.html", "Files")),
    path("f/<str:fid>/", _page("files/explorer.html", "Files"), name="files-folder"),
    path("<str:view>/", _page("files/explorer.html", "Files"), name="files-view"),
]
admin_urls = [
    path("drives/", _page("files/drives.html", "Drives", admin=True)),
    path("insights/", _page("files/insights.html", "File server insights")),
    path("people/", _page("files/people.html", "File server people", admin=True)),
    path("tools/", _page("files/tools.html", "File tools")),
    path("chat/", _page("files/chat.html", "Chat")),
    path("settings/", _page("files/settings.html", "File server settings", admin=True)),
]
urlpatterns = admin_urls + urlpatterns
