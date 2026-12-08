from django.apps import AppConfig


class TaptapConfig(AppConfig):
    name = "apps.taptap"
    label = "taptap"
    verbose_name = "TapTap Network"

    def ready(self):
        from .outbox import connect_signals
        connect_signals()
