from django.apps import AppConfig


class TalkConfig(AppConfig):
    name = "apps.talk"
    label = "talk"
    verbose_name = "EHS Talk — calls & messaging"
    default_auto_field = "django.db.models.BigAutoField"
