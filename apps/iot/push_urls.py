"""/iclock/… — attendance machines (ZKTeco ADMS push).  No session: machines are recognised by their serial number
and must be accepted by an administrator (or come from the allowed networks with auto-accept on)."""
from django.urls import path, re_path

from .gateways import zkteco

urlpatterns = [
    re_path(r"^cdata(?:\.aspx)?$", zkteco.cdata),
    re_path(r"^getrequest(?:\.aspx)?$", zkteco.getrequest),
    re_path(r"^devicecmd(?:\.aspx)?$", zkteco.devicecmd),
    path("ping", zkteco.ping),
]
