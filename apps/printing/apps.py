from django.apps import AppConfig


class PrintingConfig(AppConfig):
    name = "apps.printing"
    label = "printing"
    verbose_name = "Print server"
    default_auto_field = "django.db.models.BigAutoField"
