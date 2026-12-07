from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("", include("apps.core.urls")),
    path("network/", include("apps.network.urls")),
    path("firewall/", include("apps.firewall.urls")),
    path("hotspot/", include("apps.hotspot.urls")),
    path("portal/", include("apps.hotspot.portal_urls")),
    path("billing/", include("apps.billing.urls")),
    path("devices/", include("apps.devices.urls")),
    path("monitoring/", include("apps.monitoring.urls")),
    path("backup/", include("apps.backup.urls")),
    path("api/v1/", include("apps.api.urls")),
    path("taptap/", include("apps.taptap.urls")),
    path("security/", include("apps.security.urls")),
    path("ai/", include("apps.ai.urls")),
    path("lab/", include("apps.lab.urls")),
    path("system/updates/", include("apps.updates.urls")),
    path("printing/", include("apps.printing.views")),
    path("print/", include("apps.printing.public")),
    path("link/", include("apps.link.views")),
    path("mikrotik/", include("apps.mikrotik.views")),
    path("m/", include("apps.link.mobile_urls")),
    path("api/v1/m/", include("apps.link.api_urls")),
    path("django-admin/", admin.site.urls),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
