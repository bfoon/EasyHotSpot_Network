from django.apps import AppConfig


class BuddyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.buddy"
    verbose_name = "Easy, the furry friend"

    def ready(self):
        from . import guide  # noqa: F401 — his skills for finding, opening and looking deeper
