"""Code & pipelines pages: shells; the work is in static/forge/forge.js over /api/v1/forge/."""
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.urls import path, re_path

from apps.core.models import role_of

from .githttp import READ_ROLES, WRITE_ROLES

PAGES = {"repos": "Repositories", "pipelines": "Pipelines", "config": "Box configuration history",
         "settings": "Runner & secrets", "repo": "Repository"}


def _page(key, admin=False):
    def view(request, **kw):
        role = role_of(request.user)
        if role not in READ_ROLES or (admin and role not in ("superadmin", "admin")):
            return HttpResponseForbidden("Your account cannot open this page.")
        leaky, grade = 0, ""
        if key == "repo":
            from .models import Repo
            from .services import leaks
            r = Repo.objects.filter(name=kw.get("name"), is_config=False).first()
            leaky = len(leaks.open_rows(r)) if r else None
            last = r.code_scans.filter(status="done").only("grade").first() if r else None
            grade = last.grade if last else ""
        return render(request, "forge/page.html", {"leaky": leaky, "grade": grade, "title": kw.get("name") or PAGES[key], "page": key, "arg": kw.get("name", ""),
                                                   "can_write": role in WRITE_ROLES, "is_admin": role in ("superadmin", "admin")})
    return view


urlpatterns = [path("", _page("repos")), path("pipelines/", _page("pipelines")), path("config/", _page("config", True)),
               path("settings/", _page("settings", True)),
               re_path(r"^r/(?P<name>[a-z0-9][a-z0-9._-]{0,59})/$", _page("repo"))]


from .views_connect import urlpatterns as _connect  # noqa: E402 - Code › Connect & editors

urlpatterns += _connect

from .views_secrets import urlpatterns as _secrets  # noqa: E402 - a project › Secrets

urlpatterns += _secrets

from .views_terminal import urlpatterns as _terminal  # noqa: E402 - a project › Terminal

urlpatterns += _terminal
