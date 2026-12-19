"""TapTap's changes to a MikroTik the box is the brain of — applied by the box, with a version before and after.

TapTap (core/ehs_brain.py there) sends voucher work straight to a router, but hands everything else — plans,
speeds, ports, firewall, the login page, reboots — to the box that is the router's brain, in its fleet check-in
answer (``handoffs``: id, brain = the box's id for the router, kind, label, the RouterOS commands, who asked).
For each, by the router's setting (``setup["taptap_gate"]``, on the router's TapTap tab):

  apply    (default) the box records a version, runs the commands on the router through its API, records the
           version after ("TapTap: … (through the box)") — the change is in the router's history like any other
  ask      it waits on the router's TapTap tab until the owner approves or refuses it
  refuse   TapTap is told the box refused it

Whatever the setting, commands that would cut the box off or wipe the router (a reset, the box's own login or
RADIUS entry removed, a different password for it, files the box needs) always wait for the owner.
The answer travels back with the next check-in and becomes the command's result in TapTap.
"""
import logging
import re

from django.db import transaction
from django.utils import timezone

from .models import TapTapHandoff

log = logging.getLogger("ehs.taptap.handoff")
GATES = (("apply", "Apply TapTap's changes, with a version before and after"),
         ("ask", "Ask me first"), ("refuse", "Refuse them"))
POLICY = "ftp,reboot,read,write,policy,test,password,sniff,sensitive,romon"
SCRIPT = "ehs-taptap-{}"
FINAL = {"done", "failed", "refused"}
MAX_BODY = 60000


def gate(mt):
    g = ((mt.setup or {}).get("taptap_gate") or "apply") if mt else "apply"
    return g if g in dict(GATES) else "apply"


def danger(mt, body):
    """Why these commands must wait for the owner whatever the setting, or ''."""
    b = body or ""
    low = b.lower()
    if "reset-configuration" in low or "/system reset" in low:
        return "it resets the router's configuration"
    user = re.escape(mt.username or "easyhotspot")
    if re.search(rf"/user\b[^;]*\b(remove|disable|set)\b[^;]*\b{user}\b", b, re.I) or \
            re.search(rf"/user\b[^;]*\bname=\"?{user}\"?[^;]*\b(remove|disable|password=)", b, re.I):
        return f"it changes the box's own login on the router ({mt.username})"
    if re.search(r"/radius\b[^;]*\b(remove|disable)\b", b, re.I):
        return "it removes or switches off the router's RADIUS (the box's logins)"
    if re.search(r"/ip service\b[^;]*\bapi\b[^;]*\b(disabled=yes|disable)\b", b, re.I):
        return "it switches the API off (the box manages the router through it)"
    if len(b) > MAX_BODY:
        return "it is unusually long"
    return ""


def take(items):
    """The check-in answer's handoffs → records (each once). Returns how many are new."""
    from apps.mikrotik.models import MikroTik
    if not isinstance(items, list):
        return 0
    n = 0
    for it in items[:50]:
        if not isinstance(it, dict):
            continue
        try:
            ref = int(it.get("id"))
        except (TypeError, ValueError):
            continue
        body = str(it.get("body") or "")
        if not body.strip() or TapTapHandoff.objects.filter(ref=ref).exists():
            continue
        brain = str(it.get("brain") or "")[:40]
        mt = next((m for m in MikroTik.objects.filter(enabled=True) if m.pk.hex == brain), None)
        TapTapHandoff.objects.create(ref=ref, router=mt, brain=brain, kind=str(it.get("kind") or "")[:40],
                                     label=str(it.get("label") or "")[:200], body=body[:MAX_BODY + 1000],
                                     by=str(it.get("by") or "TapTap")[:80])
        n += 1
    return n


def process():
    """Decide on and run every received handoff. → {ref: status}"""
    out = {}
    for h in TapTapHandoff.objects.filter(status="new").select_related("router").order_by("ref")[:50]:
        out[h.ref] = decide(h)
    return out


def decide(h):
    mt = h.router
    if mt is None or not mt.enabled:
        return _finish(h, "refused", "This box doesn't manage that router (any more).")
    if mt.mode != "hotspot":
        return _finish(h, "refused", f"{mt.name} is on Watch only on the box: the box changes nothing on it.")
    g = gate(mt)
    if g == "refuse":
        return _finish(h, "refused", f"The box's owner refuses TapTap's changes on {mt.name} (setting on the box).")
    why = danger(mt, h.body)
    if g == "ask" or why:
        h.status, h.why = "held", (f"Waits for you: {why}." if why else "Waits for you (setting: ask me first).")
        h.save(update_fields=["status", "why", "updated"])
        _tell(h)
        return h.status
    return run(h)


def approve(h, user=None):
    if h.status != "held":
        raise ValueError("Only a change that waits can be approved.")
    h.decided_by = _who(user)
    h.save(update_fields=["decided_by", "updated"])
    return run(h)


def refuse(h, user=None, why=""):
    if h.status not in ("held", "new"):
        raise ValueError("Only a change that waits can be refused.")
    h.decided_by = _who(user)
    return _finish(h, "refused", why or f"Refused by {h.decided_by} on the box.")


def run(h):
    """Version before → the commands on the router → version after."""
    from apps.mikrotik.services import routeros
    mt = h.router
    with transaction.atomic():
        got = TapTapHandoff.objects.select_for_update().filter(pk=h.pk, status__in=("new", "held")).update(
            status="running")
    if not got:
        return TapTapHandoff.objects.get(pk=h.pk).status
    h.version_before = _version(mt, f"Before TapTap: {h.label or h.kind}", "the box")
    name = SCRIPT.format(h.ref)
    from apps.mikrotik.services.vouchers import _already_gone as _gone
    try:
        with routeros.api(mt, timeout=60) as c:
            scripts = c.get_resource("/system/script")
            for old in scripts.get():
                if old.get("name") == name:
                    _gone(scripts.remove, id=old["id"])
            scripts.add(name=name, source=h.body, policy=POLICY,
                        comment=f"EasyHotSpot: TapTap's change #{h.ref} (removed after it runs)")
            try:
                scripts.call("run", {"number": name})
            finally:
                for s in scripts.get():
                    if s.get("name") == name:
                        _gone(scripts.remove, id=s["id"])     # the script may remove itself
    except Exception as e:                              # noqa: BLE001
        msg = routeros.router_message(e)
        h.version_after = _version(mt, f"After TapTap's change that failed: {h.label or h.kind}", "TapTap")
        return _finish(h, "failed", f"The router answered: {msg}")
    h.version_after = _version(mt, f"TapTap: {h.label or h.kind} (through the box, asked by {h.by})", "TapTap")
    return _finish(h, "done", f"Applied on {mt.name}" + (f"; version {h.version_after[:10]}" if h.version_after else ""))


def _version(mt, reason, by):
    if not mt.versions_on:
        return ""
    try:
        from apps.mikrotik.services import versions
        res = versions.capture(mt, reason=reason, by=by) or {}
        return res.get("sha") or ""
    except Exception as e:                              # noqa: BLE001 — no SSH, a busy router: the change still goes
        log.info("version around TapTap's change on %s: %s", mt.name, e)
        return ""


def _finish(h, status, result):
    h.status, h.result, h.done_at = status, result[:2000], timezone.now()
    h.save(update_fields=["status", "result", "done_at", "version_before", "version_after", "decided_by", "updated"])
    _tell(h)
    return status


def _tell(h):
    try:
        from apps.monitoring.services import notify
        level = {"held": "warning", "failed": "warning", "refused": "info"}.get(h.status)
        if level:
            notify(level, "mikrotik", f"TapTap's change on {h.router.name if h.router else 'a router'}: "
                                      f"{h.get_status_display().lower()}", f"{h.label}\n{h.why or h.result}")
    except Exception:                                   # noqa: BLE001
        pass


def _who(user):
    return (getattr(user, "get_username", lambda: "")() or "the box")[:150] if user else "the box"


def report():
    """For the check-in: the answers TapTap hasn't acknowledged. → [{"id", "status", "result"}]"""
    out = []
    for h in TapTapHandoff.objects.exclude(status__in=("new", "running")).order_by("ref")[:100]:
        if h.reported != h.status:
            out.append({"id": h.ref, "status": h.status, "result": (h.why if h.status == "held" else h.result)[:1500]})
    return out


def acknowledged(refs, sent):
    """TapTap has these answers: stop sending them (each in the state it was sent in)."""
    state = {x["id"]: x["status"] for x in sent}
    for ref in refs or []:
        try:
            ref = int(ref)
        except (TypeError, ValueError):
            continue
        if ref in state:
            TapTapHandoff.objects.filter(ref=ref, status=state[ref]).update(reported=state[ref])
