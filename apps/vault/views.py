"""Backup & recovery pages: shells; the work is in static/vault/vault.js over /api/v1/vault/."""
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.urls import path

from apps.core.models import role_of

PAGES = {"overview": "Backup & recovery", "jobs": "Backup jobs", "restore": "Snapshots & restore",
         "computers": "Computers & servers", "destinations": "Destinations & copies", "partner": "Partner boxes",
         "settings": "Backup settings"}


def _page(key):
    def view(request):
        role = role_of(request.user)
        if role not in ("superadmin", "admin", "viewer"):
            return HttpResponseForbidden("Only an administrator can open this page.")
        return render(request, "vault/page.html", {"title": PAGES[key], "page": key,
                                                   "is_admin": role in ("superadmin", "admin")})
    return view


urlpatterns = [path("", _page("overview"))] + [path(f"{k}/", _page(k)) for k in PAGES if k != "overview"]
