from django.urls import path

from . import views, views_advisor as va, views_geo as vg, views_malware as vm

urlpatterns = [
    path("", views.OverviewView.as_view(), name="security"),
    path("events/", views.EventsView.as_view()),
    path("events/<uuid:pk>/", views.EventDetailView.as_view()),
    path("incidents/", views.IncidentsView.as_view()),
    path("incidents/<uuid:pk>/", views.IncidentDetailView.as_view()),
    path("blocked/", views.BlockedView.as_view()),
    path("countries/", vg.CountriesView.as_view()),
    path("countries/impact.json", vg.impact_json),
    path("countries/panel/", vg.panel),
    path("posture/", views.PostureView.as_view()),
    path("ids/", views.IdsView.as_view()),
    path("score.json", views.ScoreApi.as_view()),
    path("advisor/", va.AdvisorView.as_view()),
    path("reports/", va.ReportsView.as_view()),
    path("reports/<uuid:pk>/", va.ReportView.as_view()),
    path("honeypot/", va.HoneypotView.as_view()),
    path("honeypot/<uuid:pk>/", va.HoneypotSessionView.as_view()),
    path("malware/", vm.MalwareView.as_view()),
    *views.SettingsCrud.urls(),
    *views.SuppressionCrud.urls(),
    *views.NoticeCrud.urls(),
]
