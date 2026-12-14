from django.apps import AppConfig


class ProxyConfig(AppConfig):
    name = "apps.proxy"
    label = "proxy"
    verbose_name = "Proxy & cache"
    default_auto_field = "django.db.models.BigAutoField"
