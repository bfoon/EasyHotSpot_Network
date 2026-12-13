from django.apps import AppConfig


class TeamConfig(AppConfig):
    name = "apps.team"
    label = "team"
    verbose_name = "RADIUS team & partner caches"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_delete

        from .sync import _models, record_gone
        for kind, model in _models().items():
            if kind not in ("gone", "taptap", "sessions", "sales"):
                post_delete.connect(record_gone, sender=model, dispatch_uid=f"team-gone-{kind}")
