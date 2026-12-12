from django.urls import path

from . import api

urlpatterns = [
    path("me", api.me),
    path("desk", api.desk),
    path("watch", api.watch),
    path("arm", api.arm),
    path("press", api.press),
    path("choices", api.choices),
    path("incidents", api.incident_list),
    path("incidents/<str:iid>", api.incident),
    path("things", api.thing_list),
    path("things/<str:tid>", api.thing),
    path("things/<str:tid>/command", api.thing_command),
    path("things/<str:tid>/readings", api.thing_readings),
    path("gateways", api.gateway_list),
    path("gateways/<str:gid>", api.gateway),
    path("rules", api.rule_list),
    path("rules/<str:rid>", api.rule),
    path("people", api.people),
    path("people/<str:pid>", api.person),
    path("shifts", api.shifts),
    path("attendance", api.sheet),
    path("attendance/month.csv", api.month_csv),
    path("punches", api.punches),
    path("settings", api.settings_view),
    path("zk", api.zk),
]
