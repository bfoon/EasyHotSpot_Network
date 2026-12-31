from django.contrib.auth import views as auth_views
from django.urls import path

from . import background, gate, maptiles, views, views_cleanup, views_resources

urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("healthz", views.healthz),
    path("maps/tiles/<slug:layer>/<int:z>/<int:x>/<int:y>.png", maptiles.tile),   # keyless map tiles, cached on the box
    path("welcome/", gate.page),                     # a new box (gate.py)
    path("welcome/key/", gate.key),
    path("welcome/shelf/", gate.shelf_now),
    path("login/", auth_views.LoginView.as_view(template_name="registration/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="/login/"), name="logout"),
    path("setup/", views.SetupWizardView.as_view(), name="setup"),
    path("account/", views.AccountView.as_view(), name="account"),
    path("account/live/", views.LiveShellView.as_view()),   # top-bar status for live pages (every role may read it)
    path("account/live/pulse/", views.LivePulseView.as_view()),   # "what changed" for open pages (every role)
    path("system/apply/", views.ApplyView.as_view(), name="apply"),
    path("system/confirm/", views.ConfirmView.as_view(), name="confirm"),
    path("system/terminal/", views.TerminalView.as_view()),
    path("system/terminal/recordings/<str:name>/", views.TerminalRecordingView.as_view()),
    path("system/terminal/start/", views.TerminalApi.as_view(), {"op": "start"}),
    path("system/terminal/<str:sid>/<str:op>/", views.TerminalApi.as_view()),
    path("system/rollback/", views.RollbackView.as_view(), name="rollback"),
    path("system/applies/", views.AppliesView.as_view()),
    path("system/applies/<uuid:pk>/", views.ApplyDetailView.as_view()),
    path("system/modules/", views.ModulesView.as_view()),
    path("system/audit/", views.AuditView.as_view()),
    path("system/errors/", views.ErrorsView.as_view()),
    path("bg/", background.history_view),
    path("bg/feed/", background.feed_view),
    path("bg/<str:job>/result/", background.result_view),
    path("system/console/", views.ConsoleGuardView.as_view()),
    path("system/users/", views.UsersView.as_view()),
    path("system/power/", views.PowerView.as_view()),
    path("system/health/", views.HealthView.as_view()),
    path("system/resources/", views_resources.ResourcesView.as_view()),
    path("system/resources/live.json", views_resources.live),
    path("system/cleanup/", views_cleanup.CleanupView.as_view()),
    path("system/cleanup/<slug:sid>/", views_cleanup.SweepView.as_view()),
    path("system/health/live/", views.HealthLiveView.as_view()),
    path("system/settings/", views.SettingsCrud.urls()[0].callback, name="system-settings"),
    path("system/email/", views.EmailSettingsView.as_view(), name="system-email"),
]
