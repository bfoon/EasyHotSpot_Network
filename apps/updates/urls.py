from django.urls import path

from . import views

urlpatterns = [
    path("", views.UpdatesView.as_view(), name="updates"),
    path("status/", views.StatusView.as_view()),
    path("runs/<uuid:pk>/", views.RunView.as_view()),
]
