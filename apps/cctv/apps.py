from django.apps import AppConfig


class CctvConfig(AppConfig):
    name = "apps.cctv"
    label = "cctv"
    verbose_name = "CCTV"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        try:
            from . import ai_tools  # noqa: F401  (the AI assistant can look at the cameras)
        except Exception:
            pass
