from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"
    verbose_name = "Core"

    def ready(self):
        from . import signals  # noqa: F401
        from .background import connect_signals
        connect_signals()                                # tasks a page started tell that person when they end
