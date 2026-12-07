"""The phone app authenticates with its device token — and only through its own tunnel address.

WireGuard's cryptokey routing guarantees that a packet arriving from tunnel address X was encrypted with
phone X's key, so a token copied off a phone is useless anywhere else.
"""
from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import LinkDevice


class LinkTokenAuthentication(authentication.BaseAuthentication):
    keyword = "Link"

    def authenticate(self, request):
        h = request.META.get("HTTP_AUTHORIZATION", "")
        if not h.startswith(self.keyword + " "):
            return None
        token = h[len(self.keyword) + 1:].strip()
        d = LinkDevice.objects.select_related("user").filter(token_hash=LinkDevice.hash(token), revoked=False).first()
        if d is None or d.user is None or not d.user.is_active:
            raise exceptions.AuthenticationFailed("unknown or revoked phone")
        ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR")
        if ip != d.ip:
            raise exceptions.AuthenticationFailed("this phone's token only works through its own tunnel")
        LinkDevice.objects.filter(pk=d.pk).update(last_api=timezone.now())
        request.link_device = d
        return d.user, d

    def authenticate_header(self, request):
        return self.keyword
