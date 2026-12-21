"""The box's portal, live, for the customers of one MikroTik (/portal/r/<router>/…).

The router's hand-off pages (services/portal.py) send the phone here with the router's own values: its login
address, the phone's MAC and IP, an error to show, the address it first asked for. The box fills in the portal the
router should show — TapTap's Portal Studio page, a design, or EasyHotSpot's page — with those values, so its login
form posts back to the router, which asks the box (RADIUS) as always. Only addresses of that router (or private
addresses) are accepted for its login form: a link someone crafts can never make the page post codes elsewhere.
"""
from django.http import Http404, HttpResponse
from django.views import View

from apps.hotspot import designs, mtpages

from .models import MikroTik
from .services import portal

GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
       b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
PAGES = {"": "login.html", "alogin": "alogin.html", "status": "status.html", "logout": "logout.html"}
REFUSED = ("<!doctype html><meta name=viewport content='width=device-width'><body style='font-family:system-ui,sans-serif;"
           "padding:40px 24px;text-align:center;color:#334'><h2>Open the Wi-Fi page from the Wi-Fi</h2>"
           "<p>This page belongs to {name}'s Wi-Fi. Join that Wi-Fi and open any website: the login page comes by itself.</p>")


def ping(request, pk):
    """The hand-off page loads this to see that the box answers before sending the phone here."""
    resp = HttpResponse(GIF, content_type="image/gif")
    resp["Cache-Control"] = "no-store"
    return resp


class RouterPortal(View):
    def get(self, request, pk, page=""):
        mt = MikroTik.objects.filter(pk=pk).first()
        if not mt:
            raise Http404
        page = page.strip("/")
        kind, d = portal.wanted(mt)
        if page not in PAGES:                                        # a picture or style of the design
            name = designs.clean_name(page)
            if not d or not name or not d.has(name) or name.lower().endswith((".html", ".htm")):
                raise Http404
            resp = HttpResponse(designs.file_bytes(d, name), content_type=designs.content_type(name))
            resp["Cache-Control"] = "max-age=300"
            return resp
        name = PAGES[page]
        v = portal.router_vars(mt, request.GET, name)
        if v is None:
            from django.utils.html import escape
            return HttpResponse(REFUSED.format(name=escape(mt.name)), status=400)
        raw = designs.file_bytes(d, name) if d and d.has(name) else portal.ehs_pages(mt)[name]
        html = mtpages.render(raw.decode("utf-8", "replace"), v)
        if name == "login.html":
            # the safety net: the router's own simple page (its hand-off shows it with ?var=stay)
            html = mtpages.with_rescue(html, v["link-login-only"] + ("&" if "?" in v["link-login-only"] else "?") + "var=stay")
        # the community emergency, as on the box's own login page: the SOS button and the alert that is on (a TapTap
        # design's Emergency SOS block gets the details instead) — the router has the box in its walled garden
        from apps.hotspot.portal import _with_sos
        html = _with_sos(html, request.client_ip)
        resp = HttpResponse(html, content_type="text/html; charset=utf-8")
        resp["Cache-Control"] = "no-store"
        return resp
