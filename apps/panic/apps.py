from django.apps import AppConfig


class PanicConfig(AppConfig):
    name = "apps.panic"
    label = "panic"
    verbose_name = "Community emergency (SOS)"
    default_auto_field = "django.db.models.BigAutoField"
