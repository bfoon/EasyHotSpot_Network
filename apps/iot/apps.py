from django.apps import AppConfig


class IotConfig(AppConfig):
    name = "apps.iot"
    label = "iot"
    verbose_name = "IoT, access & automations"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        try:
            from . import ai_tools  # noqa: F401  (the AI assistant can see the sensors, incidents and attendance)
        except Exception:
            pass
