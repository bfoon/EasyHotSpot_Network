"""The box's own configuration as a repository ("box-config").  Every Apply commits one readable file per kind of
setting, so you can see what changed between any two Applies, who did it — and put an old state back."""
import json

from django.core import management
from django.db import transaction

from ..models import ForgeSettings, Repo
from . import git as G

NAME = "box-config"
# what the box *is configured to do* — not customers' vouchers, sales or sessions (those belong to backups)
LABELS = ["core.appliancesettings", "core.module", "network", "firewall", "hotspot.hotspotsettings", "hotspot.plan",
          "hotspot.walledgarden", "hotspot.macrule", "devices.site", "devices.device", "devices.link",
          "monitoring.alertchannel"]
README = """# Box configuration

Written by the box at every **Apply**. One file per kind of setting under `config/`, and the firewall rules that
were loaded under `rendered/`. Compare any two commits to see what changed; "Put this state back" on the
Box configuration history page loads a commit's settings again (then press Apply).

Passwords inside are sealed with the box's secret key. Keep this repository private.
"""


def repo():
    r = Repo.objects.filter(name=NAME).first()
    if r is None:
        r = Repo.objects.create(name=NAME, description="This box's configuration, one commit per Apply", is_config=True)
    if not G.path(r).exists():
        G.init(r)
    return r


def _dump():
    """{file: bytes}: one pretty, stable JSON file per model."""
    import io
    from django.apps import apps as django_apps
    files = {}
    for label in LABELS:
        models = [label] if "." in label else [f"{label}.{m._meta.model_name}" for m in
                                               django_apps.get_app_config(label).get_models()]
        for m in models:
            out = io.StringIO()
            try:
                management.call_command("dumpdata", m, format="json", indent=1, stdout=out)
            except (management.CommandError, LookupError):
                continue
            rows = json.loads(out.getvalue() or "[]")
            for row in rows:
                for k in ("updated", "created"):
                    row["fields"].pop(k, None)             # they change at every save and hide the real changes
            rows.sort(key=lambda r: str(r["pk"]))
            files[f"config/{m}.json"] = (json.dumps(rows, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()
    return files


def snapshot(message, author="EasyHotSpot", ruleset=""):
    r = repo()
    files = _dump()
    files["README.md"] = README.encode()
    if ruleset:
        files["rendered/firewall.nft"] = ruleset.encode()
    have = {t["path"] for t in G.tree(r, r.default_branch, "config")} if G.resolve(r, r.default_branch) else set()
    for gone in have - set(files):
        files[gone] = None
    return G.commit_files(r, r.default_branch, files, message, author)


def on_apply(rec):
    """Called after a successful Apply.  Never lets a problem here disturb the Apply."""
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("forge") or not ForgeSettings.get().config_history:
            return None
        who = rec.user.get_username() if rec.user_id else "EasyHotSpot"
        what = rec.summary if isinstance(rec.summary, str) else ", ".join(f"{k}: {v}" for k, v in (rec.summary or {}).items())
        return snapshot(f"Apply #{rec.pk}: {(what or 'configuration applied')[:150]}", who, rec.ruleset or "")
    except G.GitError as e:                                    # one line: the Apply itself went fine
        import logging
        logging.getLogger("forge").warning("box-config history not written: %s", e)
        return None
    except Exception:                                          # noqa: BLE001
        import logging
        logging.getLogger("forge").exception("box-config snapshot")
        return None


def restore(sha, user="EasyHotSpot"):
    """Load the settings of a commit again.  The present state is committed first, so this too can be undone."""
    from django.apps import apps as django_apps
    r = repo()
    if not G.resolve(r, sha):
        raise G.GitError("no such commit")
    snapshot("Before putting an older state back", user)
    rows, models = [], []
    for item in G.tree(r, sha, "config"):
        data, _n = G.blob(r, sha, item["path"], limit=None)
        label = item["name"][:-5]
        try:
            models.append(django_apps.get_model(label))
        except (LookupError, ValueError):
            continue
        rows += json.loads(data)
    from django.core import serializers
    from django.utils import timezone
    with transaction.atomic():
        for m in reversed(models):
            keep = {row["pk"] for row in rows if row["model"] == m._meta.label_lower}
            m.objects.exclude(pk__in=keep).delete()
        for obj in serializers.deserialize("json", json.dumps(rows), ignorenonexistent=True):
            inst = obj.object
            was = type(inst).objects.filter(pk=inst.pk).first()
            for f in ("created", "updated"):                  # not recorded (they hide real changes): keep or set now
                if hasattr(inst, f) and getattr(inst, f, None) is None:
                    setattr(inst, f, getattr(was, f, None) or timezone.now())
            obj.save()
    from apps.core.models import ApplianceSettings
    s = ApplianceSettings.get()
    s.config_dirty = True
    s.save(update_fields=["config_dirty", "updated"])
    snapshot(f"Put back the state of {sha[:8]}", user)
    return len(rows)
