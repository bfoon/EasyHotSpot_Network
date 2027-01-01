from django.apps import AppConfig


class ChatConfig(AppConfig):
    name = "apps.chat"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "EHS Chat"

    def ready(self):
        from . import signals  # noqa: F401
