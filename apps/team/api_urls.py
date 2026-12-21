from django.urls import path

from .views import _signed
from .views import api_urlpatterns as _team


def _talk(name):
    @_signed
    def view(request, peer, data):
        from apps.talk import partners
        return getattr(partners, name)(request, peer, data)
    return view


@_signed
def _sos(request, peer, data):
    from apps.panic.services import reach
    return reach.on_partner(request, peer, data)


# EHS Talk rides on the team wire: hello (site codes) and messages between boxes; and partner sites' emergencies
urlpatterns = _team + [path("talk/hello", _talk("on_hello")), path("talk/msg", _talk("on_message")),
                       path("sos/alert", _sos)]
