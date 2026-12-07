from django.apps import AppConfig


class MikrotikConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.mikrotik"
    verbose_name = "MikroTik controller"

    def ready(self):
        from . import signals  # noqa: F401  (Shield blocks → every router)
