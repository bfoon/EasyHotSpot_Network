from django.urls import path

from . import views, views_skills
from .views_local import urlpatterns as _local
from .views_team import urlpatterns as _the_team
from .views_way import urlpatterns as _the_way

urlpatterns = [
    path("", views.ChatView.as_view(), name="ai"),
    path("c/<uuid:pk>/", views.ChatView.as_view()),
    path("c/<uuid:pk>/poll/", views.PollView.as_view()),
    path("c/<uuid:pk>/delete/", views.ConvDeleteView.as_view()),
    path("approvals/", views.ApprovalsView.as_view()),
    path("missions/", views.MissionsView.as_view()),
    path("missions/<uuid:pk>/", views.MissionDetailView.as_view()),
    path("runs/<uuid:pk>/", views.RunView.as_view()),
    path("dashboards/", views.DashboardsView.as_view()),
    path("dashboards/building/<uuid:pk>/", views.DashboardBuildingView.as_view()),
    path("dashboards/<uuid:pk>/", views.DashboardView.as_view()),
    path("skills/", views_skills.index),
    path("skills/new/", views_skills.skill),
    path("skills/<uuid:pk>/", views_skills.skill),
    path("tools/new/", views_skills.tool),
    path("tools/<uuid:pk>/", views_skills.tool),
    path("settings/", views.SettingsView.as_view()),
    *views.MissionCrud.urls(),
]
urlpatterns += _the_team
urlpatterns += _the_way
urlpatterns += _local       # the box's own AI: engine, Ask your box, document assistant (views_local.py)
