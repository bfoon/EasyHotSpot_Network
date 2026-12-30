from django.apps import AppConfig


class OutsideConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.outside"
    verbose_name = "Open from anywhere"
