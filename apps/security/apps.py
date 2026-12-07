from django.apps import AppConfig


class SecurityConfig(AppConfig):
    name = "apps.security"
    label = "security"
    verbose_name = "Security (IDS/IPS)"

    def ready(self):
        from . import signals  # noqa: F401
