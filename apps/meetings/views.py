"""/files/meetings/: Meeting Notes on a laptop. The screens are static/pocket/meet.js, the same ones as in the phone app."""
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.files import access, suite
from apps.pocket.views import MORE


@ensure_csrf_cookie
def page(request):
    if not access.can_use(request.user):
        return render(request, "files/no_access.html", {"title": "Meeting Notes"}, status=403)
    return render(request, "pocket/app.html", {"which": "meet", "name": "EHS Meeting Notes", "css": "pocket/meet.css", "js": "pocket/meet.js", "more": MORE["meet"], "desk": True, "inside": suite.inside(request)})


urlpatterns = [path("", page)]
