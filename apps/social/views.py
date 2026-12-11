"""Pages: /social/ is the wallet (open to anyone on the network, phones first); /social/network/ is for the
box's administrators."""
from django.contrib.auth.views import redirect_to_login
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import path

from apps.core.models import role_of


def wallet(request):
    get_token(request)                      # the wallet page posts with the CSRF cookie
    return render(request, "social/wallet.html")


def network(request):
    u = request.user
    if not (u.is_authenticated and role_of(u) in ("admin", "superadmin")):
        return redirect_to_login(request.get_full_path())
    return render(request, "social/network.html", {"title": "EHS Social network"})


urlpatterns = [
    path("", wallet),
    path("network/", network),
]
