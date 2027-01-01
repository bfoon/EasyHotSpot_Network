from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from apps.core import desktop  # noqa: E402  EHS Connect (desktop app)
from django.urls import include, path

def _mikrotik_login(request, *a, **kw):
    from apps.hotspot.portal import MikroTikLogin
    return MikroTikLogin.as_view()(request, *a, **kw)


_mikrotik_login.csrf_exempt = True

def _pac(request):
    from apps.proxy.views import pac
    return pac(request)


def _keep_view():
    from apps.network.views_address import KeepView
    return KeepView.as_view()


urlpatterns = [
    # http://<hotspot>/login?username=…&password=… — the login link printed in voucher QR codes (TapTap's cards)
    path("login", _mikrotik_login),
    path("", include("apps.core.urls")),
    path("network/", include("apps.network.urls")),
    path("keep/<str:token>/", _keep_view()),
    path("firewall/", include("apps.firewall.urls")),
    path("hotspot/", include("apps.hotspot.urls")),
    path("portal/", include("apps.hotspot.portal_urls")),
    path("billing/", include("apps.billing.urls")),
    path("devices/", include("apps.devices.urls")),
    path("monitoring/", include("apps.monitoring.urls")),
    path("explore/", include("apps.explore.views")),         # Easy's workbench: ask for charts, maps, files, a deep look
    path("", include("apps.notices.views")),
    path("backup/", include("apps.backup.urls")),
    path("api/v1/team/", include("apps.team.api_urls")),
    path("team/", include("apps.team.views")),
    path("proxy/", include("apps.proxy.views")),
    path("talk/api/", include("apps.talk.api")),
    path("talk/", include("apps.talk.views")),
    path("sos/", include("apps.panic.public")),             # the community emergency app (no login, on the Wi-Fi)
    path("panic/", include("apps.panic.views")),
    path("cdn/", include("apps.cdn.views")),
    path("wpad.dat", _pac),
    path("proxy.pac", _pac),
    path("api/v1/desktop/hello", desktop.hello),
    path("api/v1/desktop/away", desktop.away),
    path("api/v1/desktop/login", desktop.desktop_login),
    path("desktop/enter/<str:ticket>/", desktop.enter),
    path("api/v1/", include("apps.api.urls")),
    path("taptap/", include("apps.taptap.urls")),
    path("security/", include("apps.security.urls")),
    path("ai/", include("apps.ai.urls")),
    path("lab/", include("apps.lab.urls")),
    path("system/updates/", include("apps.updates.urls")),
    path("system/healing/", include("apps.healing.views")),
    path("system/outside/", include("apps.outside.views")),   # the box's pages from anywhere: open, close, keys
    path("outside/door/", include("apps.outside.public")),    # its door, for who stands outside
    path("printing/", include("apps.printing.views")),
    path("print/", include("apps.printing.public")),
    path("link/", include("apps.link.views")),
    path("mikrotik/", include("apps.mikrotik.views")),
    path("help/", include("apps.help.views")),
    path("analytics/", include("apps.analytics.views")),
    # EasySign (part of the file server): before files/ and f/, whose catch-all patterns would take these
    path("files/apps/", include("apps.files.suite")),          # the office apps: first page, start pages, one file on its own page
    path("files/sign/", include("apps.easysign.views")),
    # EasyOffice (part of the file server): documents, spreadsheets, presentations, PDF tools, planner, forms
    path("files/office/", include("apps.office.views")),
    path("files/pdf/", include("apps.office.views_pdf")),
    path("files/planner/", include("apps.office.planner")),
    path("files/forms/", include("apps.office.forms")),
    path("f/form/", include("apps.office.urls_public")),
    path("f/live/", include("apps.office.urls_live")),
    path("f/check/", include("apps.business.public")),
    path("speed/", include("apps.network.speedpage")),        # the speed test for phones and laptops (no login)
    path("files/business/", include("apps.business.views")),
    path("files/shop/", include("apps.shop.views")),          # the till, the shelves, orders and counts
    path("f/shop/", include("apps.shop.public")),              # a receipt, for who has its link
    path("files/flows/", include("apps.flows.views")),        # workflows: the studio, requests, my tasks, the board
    path("f/flow/", include("apps.flows.public")),             # where a request stands, for who has its link
    path("f/sign/", include("apps.easysign.urls_sign")),
    path("f/verify/", include("apps.easysign.urls_verify")),
    path("files/knock/", include("apps.knock.views")),        # Kura ↔ Excel, Hanns ↔ PowerPoint
    path("files/easy/", include("apps.beside.views")),        # Easy beside the open file
    path("files/qr/", include("apps.fvouchers.qr")),          # QR codes only: one, or a whole Excel list
    path("files/vouchers/", include("apps.fvouchers.views")),
    path("files/meetings/", include("apps.meetings.views")),  # Meeting Notes; speech becomes text in ehs-scribe
    path("files/", include("apps.files.views")),
    path("api/v1/files/", include("apps.files.api_urls")),
    path("api/v1/pocket/chat/", include("apps.chat.api")),    # EHS Chat; its open line is ehs-line, which nginx finds by itself
    path("api/v1/pocket/meet/", include("apps.meetings.api")),
    path("api/v1/pocket/", include("apps.pocket.api")),       # EHS Photos and EHS Files, the phone apps
    path("pocket/", include("apps.pocket.views")),
    path("f/", include("apps.files.public")),
    path("news/", include("apps.buddy.public")),              # one edition of a newspaper, for who has its link
    path("fv/", include("apps.fvouchers.public")),            # partners' phones and customers; also through TapTap's relay
    path("social/", include("apps.social.views")),
    path("api/v1/social/", include("apps.social.urls")),
    path("cctv/", include("apps.cctv.views")),
    path("api/v1/cctv/", include("apps.cctv.api_urls")),
    path("iot/", include("apps.iot.views")),
    path("api/v1/iot/", include("apps.iot.api_urls")),
    path("iclock/", include("apps.iot.push_urls")),
    path("vault/", include("apps.vault.views")),
    path("api/v1/vault/", include("apps.vault.api")),
    path("forge/", include("apps.forge.views")),
    path("codesec/", include("apps.codeintel.views")),
    path("buddy/", include("apps.buddy.views")),
    path("ide/", include("apps.ide.views")),
    path("agents/", include("apps.agents.views")),
    path("insight/", include("apps.insight.views")),
    path("fleet/", include("apps.fleet.views")),
    path("onroad/", include("apps.fleet.public")),
    path("api/v1/forge/", include("apps.forge.api")),
    path("git/", include("apps.forge.githttp")),
    path("docker/", include("apps.docker.urls")),
    path("vm/", include("apps.vm.urls")),
    path("gw/", include("apps.docker.gateway")),              # each web app's API (keys on Docker › API & access)
    path("api/v1/docker/", include("apps.docker.api")),
    path("m/", include("apps.link.mobile_urls")),
    path("api/v1/m/", include("apps.link.api_urls")),
    path("django-admin/", admin.site.urls),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
