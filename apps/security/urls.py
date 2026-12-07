from django.urls import path

from . import views

urlpatterns = [
    path("", views.OverviewView.as_view(), name="security"),
    path("events/", views.EventsView.as_view()),
    path("events/<uuid:pk>/", views.EventDetailView.as_view()),
    path("incidents/", views.IncidentsView.as_view()),
    path("incidents/<uuid:pk>/", views.IncidentDetailView.as_view()),
    path("blocked/", views.BlockedView.as_view()),
    path("posture/", views.PostureView.as_view()),
    path("ids/", views.IdsView.as_view()),
    path("score.json", views.ScoreApi.as_view()),
    *views.SettingsCrud.urls(),
    *views.SuppressionCrud.urls(),
    *views.NoticeCrud.urls(),
]
