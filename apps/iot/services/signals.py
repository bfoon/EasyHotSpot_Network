"""Everything a gateway hears comes in here: the thing is found (or created when new), its state updated, the change
kept in its history, checked against the arm mode (alarm-panel zones) and handed to the automations."""
import logging

from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from ..catalog import ALARM_TRUE, KINDS, guess_kind, say

log = logging.getLogger("ehs.iot")
MOMENTARY = {"action", "access", "panic"}        # every report counts, even the same value twice (button presses)
TRUE_WORDS = {"true", "on", "1", "yes", "open", "active", "alarm", "detected", "wet", "leak", "triggered"}
FALSE_WORDS = {"false", "off", "0", "no", "closed", "inactive", "normal", "clear", "dry", "idle", "none"}
BOOL_PROPS = ALARM_TRUE | {"occupancy", "input", "online"}


def normalize(props):
    """Values as the catalog wants them: booleans for alarms, words for doors and switches, numbers for numbers."""
    out = {}
    for k, v in (props or {}).items():
        if v is None or k in ("linkquality", "last_seen", "update", "update_available"):
            continue
        k = str(k).strip().lower()
        if isinstance(v, str):
            s = v.strip().lower()
            if k in BOOL_PROPS:
                v = s in TRUE_WORDS if s in TRUE_WORDS | FALSE_WORDS else bool(s)
            elif k == "contact":
                v = "open" if s in ("open", "true", "1", "on", "opened") else "closed"
            elif k == "state":
                v = "on" if s in ("on", "true", "1", "open") else "off" if s in ("off", "false", "0", "closed") else s
            elif k == "lock":
                v = "locked" if s in ("locked", "lock", "true", "1") else "unlocked"
            else:
                try:
                    v = float(s) if "." in s else int(s)
                except ValueError:
                    v = v.strip()[:80]
        elif k == "contact" and isinstance(v, bool):
            v = "open" if v else "closed"
        elif k == "state" and isinstance(v, bool):
            v = "on" if v else "off"
        elif k in BOOL_PROPS and isinstance(v, (int, float)):
            v = bool(v)
        elif isinstance(v, (dict, list)):
            continue
        out[k] = v
    return out


def thing_for(gateway, ext_id, *, name=None, kind=None, info=None, props=None, create=True):
    from ..models import Thing
    t = Thing.objects.filter(gateway=gateway, ext_id=ext_id[:160]).first() if gateway else \
        Thing.objects.filter(gateway=None, ext_id=ext_id[:160]).first()
    if t or not create:
        if t and info and not t.info:
            Thing.objects.filter(pk=t.pk).update(info=info)
        return t
    k = kind or guess_kind(props or {})
    t = Thing.objects.create(gateway=gateway, ext_id=ext_id[:160], name=(name or ext_id)[:80], kind=k,
                             zone="info", reviewed=False, info=info or {})
    log.info("new thing %s (%s) on %s", t.name, k, gateway)
    return t


def ingest(gateway, ext_id, props, *, name=None, kind=None, info=None, ctx=None, create=True, at=None):
    """A gateway heard `props` from the thing `ext_id`.  Returns the thing (None when unknown and not created)."""
    props = normalize(props)
    if not props:
        return None
    t = thing_for(gateway, ext_id, name=name, kind=kind, info=info, props=props, create=create)
    if t is None:
        return None
    return update(t, props, ctx=ctx, at=at)


def update(t, props, ctx=None, at=None):
    from ..models import Reading, Thing
    now = at or timezone.now()
    props = normalize(props)
    state, since = dict(t.state or {}), dict(t.since or {})
    changes = {}
    for k, v in props.items():
        old = state.get(k)
        if old != v or k in MOMENTARY:
            changes[k] = [old, v]
            since[k] = now.isoformat()
        state[k] = v
    t.state, t.since, t.last_seen = state, since, now
    Thing.objects.filter(pk=t.pk).update(state=state, since=since, last_seen=now)
    rows = []
    for k, (old, v) in changes.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if not cache.add(f"iot:rd:{t.pk}:{k}", 1, 60):
                continue
        rows.append(Reading(thing=t, at=now, prop=k, value=v))
    if rows:
        Reading.objects.bulk_create(rows)
    if changes and t.enabled:
        react(t, changes, ctx or {})
    return t


def react(t, changes, ctx):
    try:
        check_alarm(t, changes, ctx)
    except Exception:
        log.exception("alarm check for %s", t)
    try:
        from . import rules
        rules.dispatch({"type": "thing", "thing": str(t.pk), "changes": changes, "ctx": ctx})
    except Exception:
        log.exception("automations for %s", t)


def tripped(t, changes):
    """The alarm properties that just went into alarm (and those that came back to normal)."""
    kd = KINDS.get(t.kind) or KINDS["sensor"]
    alarm = kd.get("alarm")
    hit, back = [], []
    watch = {}
    if alarm:
        watch[alarm[0]] = alarm[1]
    if t.zone == "24h":
        for p in ALARM_TRUE:
            watch.setdefault(p, [True])
    if t.zone != "info":
        watch.setdefault("tamper", [True])
    for p, (old, new) in changes.items():
        if p in watch:
            if new in watch[p] and (old not in watch[p] or p in MOMENTARY):
                hit.append(p)
            elif new not in watch[p] and old in watch[p]:
                back.append(p)
    return hit, back


def check_alarm(t, changes, ctx):
    from ..models import Thing
    from . import arming, incidents
    hit, back = tripped(t, changes)
    if t.chime and changes.get("contact", [None, None])[1] == "open":
        chime(t)
    if back and not hit:
        Thing.objects.filter(pk=t.pk).update(alarm_active=False)
    if not hit:
        return None
    mode = arming.mode()
    always = t.zone == "24h" or "tamper" in hit and t.zone != "info" and mode != "disarmed"
    if not (always or t.armed(mode)):
        return None
    Thing.objects.filter(pk=t.pk).update(alarm_active=True)
    p = hit[0]
    what = f"{t.name}: {say(p, t.state.get(p))}"
    if ctx.get("person"):
        what += f" — {ctx['person']}"
    level = "critical"
    detail = f"{KINDS.get(t.kind, {}).get('label', t.kind)}" + (f" in {t.area}" if t.area else "") + \
             (f" · mode {mode}" if mode != "disarmed" else " · 24-hour zone")
    return incidents.open_incident(what, detail=detail, level=level, thing=t, source="thing",
                                   dedupe=f"thing:{t.pk}:{p}")


def chime(t):
    items = cache.get("iot:chimes") or []
    import time
    items = [c for c in items if time.time() - c["at"] < 60][-20:]
    items.append({"at": time.time(), "thing": str(t.pk), "name": t.name, "area": t.area})
    cache.set("iot:chimes", items, 120)


def set_online(t, online, note=""):
    """A thing (or a whole terminal) came online or went offline."""
    if (t.state or {}).get("online") == online:
        return
    update(t, {"online": online}, ctx={"note": note})


def safe(fn):
    """For gateway threads: a database error in one message never stops the listener."""
    def run(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception:
            log.exception("iot %s", fn.__name__)
        finally:
            close_old_connections()
    return run
