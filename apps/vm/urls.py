from django.urls import path, re_path

from . import views

NAME = r"(?P<name>[a-z0-9][a-z0-9-]{0,40})"
urlpatterns = [
    path("", views.index),
    path("live.json", views.live),
    path("ws-auth/", views.ws_auth),
    path("new/", views.new),
    path("media/", views.media),
    path("media/upload/", views.upload),
    path("media/live.json", views.media_live),
    path("networks/", views.networks),
    path("backups/", views.backups),
    path("backups/<uuid:pk>/screen.png", views.drill_png),
    path("settings/", views.settings_page),
    re_path(rf"^m/{NAME}/$", views.machine),
    re_path(rf"^m/{NAME}/console/$", views.console),
    re_path(rf"^m/{NAME}/screen\.png$", views.screen),
    re_path(rf"^m/{NAME}/logs\.json$", views.logs),
]
