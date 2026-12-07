from django.urls import path

from . import views

urlpatterns = [
    path("", views.LabView.as_view(), name="lab"),
    path("live/", views.LiveView.as_view()),
    path("live/api/<path:rest>", views.LiveProxy.as_view()),
    path("runs/<uuid:pk>/", views.RunView.as_view()),
    path("runs/<uuid:pk>/report/", views.RunReport.as_view()),
    path("download/ehs-sim.zip", views.Download.as_view()),
]
