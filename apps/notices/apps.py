from django.apps import AppConfig


class NoticesConfig(AppConfig):
    name = "apps.notices"
    label = "notices"
    verbose_name = "Notifications"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_save

        from apps.monitoring.models import Alert

        from .services import rules
        post_save.connect(rules.on_alert, sender=Alert, dispatch_uid="notices-alert")
