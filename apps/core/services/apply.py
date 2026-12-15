from django.utils import timezone

from agent import client as agent
from engine.util import ConfigError

from ..models import ApplianceSettings, ApplyRecord, audit
from .config_builder import admin_reach, build_bundle, build_cfg, fingerprint, summarize, validate_cfg


def apply_config(request=None, safe=True, user=None, seconds=None):
    s = ApplianceSettings.get()
    user = user or getattr(request, "user", None)
    seconds = (seconds or s.safe_apply_seconds) if safe else 0
    rec = ApplyRecord(user=user if getattr(user, "is_authenticated", False) else None, safe_seconds=seconds)
    try:
        cfg = build_cfg()
        problems = validate_cfg(cfg)
        if problems:
            raise ConfigError(" ".join(problems))
        bundle = build_bundle(cfg)
        rec.summary = {**summarize(cfg), "admin page": "; ".join(admin_reach(cfg)) or "only the box's console"}
        rec.ruleset = bundle["nft"]
        agent.call("apply", bundle=bundle, confirm_timeout=seconds, timeout=120)
        rec.status = "applied" if seconds else "confirmed"
        s.config_dirty = False
        s.applied_fingerprint = fingerprint(cfg)
        s.save(update_fields=["config_dirty", "applied_fingerprint", "updated"])
        from django.core.cache import cache            # the MikroTik address sets exist now, filled as built
        cache.delete_many(["mt:fw:needs-apply", "mt:fw:last"])
        # re-assert hotspot sessions on the fresh tc tree
        from apps.hotspot.services.auth import sync_kernel
        sync_kernel()
        from apps.forge.services import boxconfig        # the configuration's history: one commit per Apply
        boxconfig.on_apply(rec)
    except (ConfigError, agent.AgentError, ValueError) as exc:
        rec.status, rec.error = "failed", str(exc)
    rec.save()
    if request is not None:
        audit(request, "apply", rec, status=rec.status, error=rec.error)
    return rec


def confirm(request=None):
    res = agent.call("confirm")
    rec = ApplyRecord.objects.filter(status="applied").first()
    if rec:
        rec.status = "confirmed"
        rec.save(update_fields=["status", "updated"])
    return res


def rollback(request=None):
    res = agent.call("rollback")
    rec = ApplyRecord.objects.filter(status__in=["applied", "confirmed"]).first()
    if rec and res.get("rolled_back"):
        rec.status = "rolled_back"
        rec.save(update_fields=["status", "updated"])
        ApplianceSettings.objects.update(config_dirty=True, applied_fingerprint="")
    return res


def expire_unconfirmed():
    """If the agent auto-rolled back, reflect it in history."""
    for rec in ApplyRecord.objects.filter(status="applied"):
        if (timezone.now() - rec.created).total_seconds() > rec.safe_seconds + 15:
            try:
                pending = agent.call("ping").get("pending_confirm")
            except agent.AgentError:
                return
            if not pending:
                rec.status = "rolled_back"
                rec.error = "Not confirmed in time — previous configuration restored automatically."
                rec.save()
                ApplianceSettings.objects.update(config_dirty=True, applied_fingerprint="")


def recheck_dirty():
    """Shows "Unapplied changes" only when the configuration really differs from what was applied."""
    s = ApplianceSettings.get()
    if not s.applied_fingerprint:
        dirty = True                      # never applied with fingerprints yet (or rolled back)
        last = ApplyRecord.objects.order_by("-created").first()
        if last and last.status in ("applied", "confirmed") and last.ruleset:
            try:                          # upgraded box: adopt the fingerprint if the last apply matches
                cfg = build_cfg()
                if build_bundle(cfg)["nft"] == last.ruleset:
                    fp = fingerprint(cfg)
                    ApplianceSettings.objects.filter(pk=s.pk).update(applied_fingerprint=fp)
                    s.applied_fingerprint, dirty = fp, False
            except Exception:
                pass
    else:
        try:
            dirty = fingerprint() != s.applied_fingerprint
        except Exception:                 # half-saved config that cannot even be built: needs attention
            dirty = True
    if dirty != s.config_dirty:
        ApplianceSettings.objects.filter(pk=s.pk).update(config_dirty=dirty)
    return dirty
