"""/files/meetings/: Meeting Notes on a laptop, and /files/meetings/<id>/ for one meeting. The screens are static/pocket/meet.js, the same ones as
in the phone app. In a browser they stand inside the file server, with the menu of the box around them (templates/meetings/page.html).
In the desktop app, which has tabs, each meeting is a page of its own."""
import re

from django.http import Http404
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.files import access, suite
from apps.pocket.views import MORE

from . import room


def _tabs(request):
    """The desktop app gives each meeting its own tab since 1.3. An older one keeps all of them in one."""
    m = re.search(re.escape(suite.AGENT) + r"(\d+)\.(\d+)", request.META.get("HTTP_USER_AGENT", ""))
    return bool(m) and (int(m[1]), int(m[2])) >= (1, 3)


@ensure_csrf_cookie
def page(request, mid=None):
    if not access.can_use(request.user):
        return render(request, "files/no_access.html", {"title": "Meeting Notes"}, status=403)
    title = "Meeting Notes"
    if mid:
        try:
            title = room.get(request.user, mid)[0].title
        except PermissionError:
            raise Http404() from None
    inside, framed = suite.inside(request), request.GET.get("in") == "1" and not mid
    if not inside and not framed:
        return render(request, "meetings/page.html", {"title": title})
    r = render(request, "pocket/app.html", {"which": "meet", "name": "EHS Meeting Notes", "title": title, "css": "pocket/meet.css", "js": "pocket/meet.js", "more": MORE["meet"], "mid": mid or "",
                                               "desk": "frame" if not inside else "tabs" if _tabs(request) else "one"})
    if framed:
        r["X-Frame-Options"] = "SAMEORIGIN"
    return r


urlpatterns = [path("", page), path("<uuid:mid>/", page)]
