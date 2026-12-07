from django.urls import include, path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("plans", views.PlanViewSet)
router.register("vouchers", views.VoucherViewSet, basename="voucher")
router.register("sessions", views.SessionViewSet, basename="session")
router.register("devices", views.DeviceViewSet)

urlpatterns = [
    path("stats/", views.stats),
    path("auth/token/", obtain_auth_token),
    path("lab/", include("apps.lab.api_urls")),
    path("", include(router.urls)),
]
