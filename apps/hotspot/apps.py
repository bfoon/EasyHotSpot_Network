from django.apps import AppConfig


class HotspotConfig(AppConfig):
    name = "apps.hotspot"
    label = "hotspot"

    def ready(self):
        from django.db.models.signals import post_delete

        from .models import Voucher
        from .services.guard import voucher_deleted
        post_delete.connect(voucher_deleted, sender=Voucher, dispatch_uid="voucher-guard-tombstone")
