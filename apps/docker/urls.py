from django.urls import path, re_path

from . import views

urlpatterns = [
    path("", views.overview),
    path("live.json", views.live),
    path("history.json", views.history),
    path("progress.json", views.progress),
    path("apps/", views.apps),
    re_path(r"^apps/(?P<name>[a-z0-9][a-z0-9-]{0,40})/$", views.app_detail),
    re_path(r"^apps/(?P<name>[a-z0-9][a-z0-9-]{0,40})/upload/$", views.app_upload),
    re_path(r"^apps/(?P<name>[a-z0-9][a-z0-9-]{0,40})/logs\.json$", views.app_logs),
    re_path(r"^apps/(?P<name>[a-z0-9][a-z0-9-]{0,40})/live\.json$", views.app_live),
    path("tools/", views.tools),
    path("helpers/", views.helpers_page),
    re_path(r"^helpers/script/(?P<code>[A-Za-z0-9_-]{10,40})/ehs-build-helper\.ps1$", views.helper_script),
    path("containers/", views.containers),
    path("containers/logs.json", views.container_logs),
    path("engine/", views.engine_page),
]
