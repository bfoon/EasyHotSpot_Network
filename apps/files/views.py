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


urlpatterns = [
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
