"""Mark the running config as dirty whenever something that renders into the kernel changes."""
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from django.contrib.auth import get_user_model

CONFIG_MODELS = {
    ("network", "wanlink"), ("network", "network"), ("network", "bridge"), ("network", "vlan"),
    ("network", "staticlease"), ("network", "staticroute"), ("network", "wanpin"), ("network", "networksettings"),
    ("network", "dnshost"), ("network", "blocklist"),
    ("firewall", "firewallrule"), ("firewall", "portforward"), ("firewall", "addresslist"),
    ("firewall", "firewallsettings"),
    ("taptap", "taptaplink"), ("security", "securitysettings"), ("security", "suppression"), ("hotspot", "walledgarden"), ("hotspot", "macrule"), ("hotspot", "hotspotsettings"),
    ("printing", "printsettings"),
}


# Fields that are live status or bookkeeping, written by background jobs (WAN monitor, blocklist
# refresh, TapTap heartbeat).  Saving only these never changes what Apply would push.
STATUS_FIELDS = {"is_up", "last_rtt", "last_loss", "updated", "domain_count", "last_updated", "last_seen",
                 "last_error", "polls", "commands_seen", "last_poll_at", "last_api_login_at", "hits", "last_hit",
                 "rules_updated_at", "rules_count", "last_posture_at", "posture_score"}



def _ehs_recheck():
    from .services.apply import recheck_dirty
    recheck_dirty()


def _mark_dirty(sender, update_fields=None, **kwargs):
    key = (sender._meta.app_label, sender._meta.model_name)
    if key not in CONFIG_MODELS:
        return
    if update_fields and set(update_fields) <= STATUS_FIELDS:
        return
    conn = transaction.get_connection()
    if conn.in_atomic_block and any(len(f) > 1 and f[1] is _ehs_recheck for f in conn.run_on_commit):
        return                       # one re-check per transaction is enough
    transaction.on_commit(_ehs_recheck)


post_save.connect(_mark_dirty, dispatch_uid="ehs-dirty-save")
post_delete.connect(_mark_dirty, dispatch_uid="ehs-dirty-del")


@receiver(post_save, sender=get_user_model())
def ensure_profile(sender, instance, created, **kwargs):
    from .models import UserProfile
    if created:
        UserProfile.objects.get_or_create(user=instance, defaults={"role": "superadmin" if instance.is_superuser else "viewer"})


# ---------------------------------------------------------------- live pulse: open pages hear about every change
from django.db.models.signals import m2m_changed  # noqa: E402

from . import pulse  # noqa: E402

post_save.connect(pulse.on_change, dispatch_uid="ehs-pulse-save")
post_delete.connect(pulse.on_change, dispatch_uid="ehs-pulse-delete")
m2m_changed.connect(pulse.on_m2m, dispatch_uid="ehs-pulse-m2m")
pulse.install()     # queryset.update() / bulk_create() / bulk_update() feed the pulse as well
