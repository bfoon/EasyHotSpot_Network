"""The "Take action" buttons: one small, named set of actions shared by the advisor, the honeypot, threat reports
and the AI (which can only propose them, or run the low-risk ones under its action policy).

Every action is a narrow Python function with checked arguments — never a shell command.
run(name, args, by)  → a message for the person who pressed the button (raises ActionError)
risk(name, args)     → "safe" · "low" · "high"
"""
import ipaddress
import logging

from django.utils import timezone

log = logging.getLogger("ehs.security")


class ActionError(Exception):
    pass


def _router(args):
    from apps.mikrotik.models import MikroTik
    mt = MikroTik.objects.filter(pk=args.get("router")).first()
    if mt is None:
        raise ActionError("That router is no longer on the box.")
    return mt


def _ip(v):
    try:
        return str(ipaddress.ip_address(str(v).strip()))
    except ValueError:
        raise ActionError(f"{v!r} is not an IP address.")


def _dirty():
    from apps.core.models import ApplianceSettings
    ApplianceSettings.objects.update(config_dirty=True)


# ---------------------------------------------------------------------- the actions
def a_block_ip(args, by):
    from .response import BlockRefused, block
    ip = _ip(args.get("ip"))
    minutes = max(1, min(int(args.get("minutes") or 1440), 7 * 1440))
    try:
        bh = block(ip, (args.get("reason") or f"{by}: from the advisor")[:250], by="ai" if by == "ai" else "manual",
                   minutes=minutes)
    except BlockRefused as e:
        raise ActionError(str(e))
    how = "quarantined (a customer's device)" if bh.kind == "quarantine" else "blocked on the box and every protected router"
    return f"{ip} is {how} for {minutes // 60 if minutes >= 60 else minutes} {'h' if minutes >= 60 else 'min'}."


def a_unblock_ip(args, by):
    from .response import unblock
    ip = _ip(args.get("ip"))
    unblock(ip, by=by)
    return f"{ip} released."


def a_dns_block(args, by):
    import re
    from apps.network.models import NetworkSettings
    doms = [d.strip().lower().rstrip(".") for d in (args.get("domains") or []) if d and d.strip()]
    doms = [d for d in doms if re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", d)][:20]
    if not doms:
        raise ActionError("No valid domain names.")
    ns = NetworkSettings.get()
    have = {x.strip() for x in ns.blocked_domains.splitlines() if x.strip()}
    new = [d for d in doms if d not in have]
    if new:
        ns.blocked_domains = "\n".join(sorted(have | set(new)))
        ns.save(update_fields=["blocked_domains"])
        _dirty()
    return (f"Added to the box's DNS block list: {', '.join(new)}. Press Apply to make it live." if new
            else "Already blocked.")


def a_router_fix(args, by):
    from apps.mikrotik.services import audit
    from apps.mikrotik.services.routeros import RouterError
    mt = _router(args)
    try:
        f, ch = audit.fix(mt, str(args.get("key")), by=by)
    except RouterError as e:
        raise ActionError(f"{mt.name}: {e}")
    return f"{mt.name}: {f['fix_label'] or f['title']} — done" + (" (can be undone on its Security check)." if ch.undo_ops else ".")


def a_router_fix_safe(args, by):
    from apps.mikrotik.services import audit
    from apps.mikrotik.services.routeros import RouterError
    mt = _router(args)
    try:
        done, failed = audit.fix_safe(mt, by=by)
    except RouterError as e:
        raise ActionError(f"{mt.name}: {e}")
    msg = f"{mt.name}: fixed {len(done)}" + (f" ({'; '.join(done)})" if done else "")
    return msg + (f". Not done: {'; '.join(failed)}" if failed else ".")


def a_router_check(args, by):
    from apps.mikrotik.services import audit
    from apps.mikrotik.services.routeros import RouterError
    mt = _router(args)
    try:
        r = audit.check(mt)
    except RouterError as e:
        raise ActionError(f"{mt.name}: {e}")
    return f"{mt.name}: score {r['score']}/100 ({r['grade']}), {len(r['findings'])} finding(s)."


def a_router_shield(args, by):
    from apps.mikrotik.services import protect
    from apps.mikrotik.services.routeros import RouterError
    mt = _router(args)
    try:
        n, skipped = protect.apply(mt)
    except RouterError as e:
        raise ActionError(f"{mt.name}: {e}")
    type(mt).objects.filter(pk=mt.pk).update(shield_on=True)
    return f"{mt.name}: protection pack on ({n} rules)."


def a_posture_fix(args, by):
    from .posture import fix
    try:
        return fix(str(args.get("key")), by=by)
    except ValueError as e:
        raise ActionError(str(e))


def a_forward_off(args, by):
    from apps.firewall.models import PortForward
    f = PortForward.objects.filter(pk=args.get("id")).first()
    if f is None:
        raise ActionError("That port forward is gone.")
    f.enabled = False
    f.save(update_fields=["enabled"])
    _dirty()
    return f"Port forward {f.ext_port} → {f.to_ip} is off. Press Apply to make it live."


def a_honeypot_on(args, by):
    from ..models import HoneypotSettings
    st = HoneypotSettings.get()
    st.enabled = True
    st.save(update_fields=["enabled"])
    _dirty()
    return "Honeypot on. Press Apply: the firewall then sends attackers to the decoys."


def a_analytics_on(args, by):
    from apps.core.models import Module
    from apps.core.modules import invalidate
    Module.objects.update_or_create(key="analytics", defaults={"enabled": True})
    invalidate()
    return "Traffic analytics is on; the first numbers show in a minute or two."


def a_kick(args, by):
    from apps.hotspot.services.auth import logout_ip
    ip = _ip(args.get("ip"))
    logout_ip(ip, reason=(args.get("reason") or "logged off by the admin")[:100])
    return f"{ip} logged off."


ACTIONS = {
    "block_ip": (a_block_ip, lambda a: "low" if int(a.get("minutes") or 1440) <= 1440 else "high"),
    "unblock_ip": (a_unblock_ip, "low"),
    "dns_block": (a_dns_block, "low"),
    "router_fix": (a_router_fix, None),
    "router_fix_safe": (a_router_fix_safe, "low"),
    "router_check": (a_router_check, "safe"),
    "router_shield": (a_router_shield, "low"),
    "posture_fix": (a_posture_fix, "high"),
    "forward_off": (a_forward_off, "high"),
    "honeypot_on": (a_honeypot_on, "low"),
    "analytics_on": (a_analytics_on, "safe"),
    "kick": (a_kick, "low"),
}


def risk(name, args):
    if name not in ACTIONS:
        return "high"
    r = ACTIONS[name][1]
    if name == "router_fix":
        try:
            mt = _router(args)
            f = next((x for x in (mt.security or {}).get("findings", []) if x.get("key") == args.get("key")), None)
            return "low" if f and f.get("safe") else "high"
        except ActionError:
            return "high"
    try:
        return r(args) if callable(r) else r
    except (TypeError, ValueError):
        return "high"


def run(name, args, by="admin"):
    if name not in ACTIONS:
        raise ActionError(f"Unknown action {name!r}.")
    fn = ACTIONS[name][0]
    try:
        msg = fn(dict(args or {}), by)
    except ActionError:
        raise
    except (TypeError, ValueError) as e:
        raise ActionError(f"Bad details for {name}: {e}")
    try:
        from apps.core.models import AuditLog
        AuditLog.objects.create(user=None, action="security.action", object_type="Action", object_repr=msg[:200],
                                detail={"action": name, "args": args, "by": by, "at": timezone.now().isoformat()})
    except Exception:
        log.debug("audit log not written", exc_info=True)
    return msg
