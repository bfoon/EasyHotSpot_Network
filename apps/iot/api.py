"""
Sense API — /api/v1/iot/…  For the web pages (session + CSRF), the phone app ("Authorization: Link <token>") and
scripts ("Authorization: Token <api token>").

Who may do what:
  * administrators: everything (gateways, devices, automations, people, settings);
  * guards (role "CCTV & alarms only"): the security desk and incidents — acknowledge, arm / disarm, desk buttons,
    open doors and switch devices;
  * read-only accounts: look.
"""
import datetime
import functools
import json

from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of

from . import catalog
from .gateways import GatewayError, command
from .models import (Gateway, Incident, IotSettings, Person, Punch, Reading, Rule, RuleRun, Shift, TerminalCommand,
                     Thing)
from .services import arming, attendance, incidents, recipes, rules
from .services.actions import ActionError

VIEW_ROLES = ("superadmin", "admin", "cctv", "viewer")
ACT_ROLES = ("superadmin", "admin", "cctv")
ADMIN_ROLES = ("superadmin", "admin")


class ApiError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def api(*methods, admin=False, act=False):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            from apps.files.api import _authenticate
            if request.method not in methods + (("HEAD",) if "GET" in methods else ()):
                return JsonResponse({"error": "method not allowed"}, status=405)
            user, err = _authenticate(request)
            if user is None:
                return JsonResponse({"error": err}, status=401)
            role = role_of(user)
            request.cuser, request.crole = user, role
            if role not in VIEW_ROLES:
                return JsonResponse({"error": "Your account has no access to Sense."}, status=403)
            if admin and role not in ADMIN_ROLES and (request.method != "GET" or admin == "all"):
                return JsonResponse({"error": "Only an administrator can do that."}, status=403)
            if act and role not in ACT_ROLES and request.method != "GET":
                return JsonResponse({"error": "Your account can only look."}, status=403)
            try:
                out = fn(request, *a, **kw)
            except ApiError as e:
                return JsonResponse({"error": str(e)}, status=e.status)
            except (GatewayError, ActionError, ValueError, KeyError) as e:
                return JsonResponse({"error": str(e).strip("'")}, status=400)
            except (Thing.DoesNotExist, Gateway.DoesNotExist, Rule.DoesNotExist, Incident.DoesNotExist,
                    Person.DoesNotExist, Punch.DoesNotExist, Shift.DoesNotExist, Http404):
                return JsonResponse({"error": "Not found."}, status=404)
            if isinstance(out, HttpResponse):
                return out
            return JsonResponse(out, safe=False)
        return view
    return deco


def _data(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError("Bad JSON.") from None
    return request.POST


def _who(request):
    u = request.cuser
    return (u.get_full_name() or u.username) + (" (app)" if getattr(request, "via", "") == "app" else "")


def _iso(d):
    return d.isoformat() if d else None


def is_admin(request):
    return request.crole in ADMIN_ROLES


def _cctv_on():
    from apps.core.modules import is_enabled
    return is_enabled("cctv")


def _engine():
    import time

    from django.core.cache import cache
    hb = cache.get("iot:engine") or {}
    return {"running": bool(hb and time.time() - hb.get("at", 0) < 30), "gateways": hb.get("gateways", 0)}


# ------------------------------------------------------------------ JSON
def thing_json(t, full=False):
    kd = catalog.KINDS.get(t.kind) or catalog.KINDS["sensor"]
    show = kd.get("show") or list((t.state or {}).keys())[:3]
    st = t.state or {}
    out = {"id": str(t.pk), "name": t.name, "kind": t.kind, "kind_label": kd["label"], "icon": kd["icon"],
           "area": t.area, "zone": t.zone, "enabled": t.enabled, "reviewed": t.reviewed, "state": st,
           "since": t.since or {}, "online": t.online(), "last_seen": _iso(t.last_seen), "alarm": t.alarm_active,
           "words": {p: catalog.say(p, st[p]) for p in st}, "show": [p for p in show if p in st] or list(st)[:2],
           "commands": kd.get("commands") or [], "gateway": str(t.gateway_id) if t.gateway_id else None,
           "gateway_name": t.gateway.name if t.gateway_id and t.gateway else "", "modes": t.modes(),
           "bypass_until": _iso(t.bypass_until), "plan": str(t.plan_id) if t.plan_id else None, "x": t.plan_x,
           "y": t.plan_y, "cameras": [str(c) for c in t.cameras.values_list("pk", flat=True)], "chime": t.chime}
    if full:
        out.update({"ext_id": t.ext_id, "info": t.info or {}, "config": t.config or {}, "arm_modes": t.arm_modes or [],
                    "ptz_preset": t.ptz_preset, "zone_label": dict(catalog.ZONES).get(t.zone, t.zone)})
        if _cctv_on():
            out["watched_by"] = [{"id": str(c.pk), "name": c.name} for c in incidents.cameras_for(t)]
    return out


def gateway_json(g, full=False):
    gk = catalog.GATEWAYS.get(g.kind, {})
    out = {"id": str(g.pk), "name": g.name, "kind": g.kind, "kind_label": gk.get("label", g.kind),
           "icon": gk.get("icon", "bi-hdd-network"), "enabled": g.enabled, "status": g.status,
           "status_note": g.status_note, "last_seen": _iso(g.last_seen), "host": g.host, "port": g.port,
           "things": getattr(g, "n_things", None)}
    if full:
        cfg = dict(g.config or {})
        cfg.pop("access_secret", None)
        out.update({"username": g.username, "has_password": bool(g.password_enc), "config": cfg,
                    "hook_url": f"/iot/hook/{g.token}/" if g.kind == "webhook" else "",
                    "heard": sorted(({"topic": k, **v} for k, v in (g.heard or {}).items()),
                                    key=lambda x: -x.get("at", 0))[:100], "help": gk.get("help", "")})
    return out


def incident_json(i):
    cams = list(i.cameras.all())
    pics = []
    if i.cctv_events:
        try:
            from apps.cctv.models import Event
            for e in Event.objects.filter(pk__in=i.cctv_events).select_related("camera"):
                if e.snapshot:
                    pics.append({"camera": e.camera.name, "url": f"/api/v1/cctv/events/{e.pk}/snapshot.jpg",
                                 "event": str(e.pk), "at": _iso(e.start)})
        except Exception:
            pass
    return {"id": str(i.pk), "title": i.title, "detail": i.detail, "level": i.level, "source": i.source,
            "area": i.area, "at": _iso(i.created), "thing": str(i.thing_id) if i.thing_id else None,
            "thing_name": i.thing.name if i.thing_id and i.thing else "", "rule": i.rule.name if i.rule_id and i.rule else "",
            "cameras": [{"id": str(c.pk), "name": c.name} for c in cams], "pictures": pics,
            "takeover": i.takeover, "popup": i.popup, "sound": i.sound, "ack": _iso(i.acknowledged_at),
            "ack_by": i.acknowledged_by, "note": i.note, "delivered": i.delivered}


def rule_json(r, full=False):
    out = {"id": str(r.pk), "name": r.name, "description": r.description, "enabled": r.enabled, "runs": r.runs,
           "last_run": _iso(r.last_run), "last_error": r.last_error, "cooldown": r.cooldown, "recipe": r.recipe,
           "blocks": len((r.graph or {}).get("nodes", [])),
           "triggers": [rules.NODES.get(n.get("type"), {}).get("label", n.get("type"))
                        for n in (r.graph or {}).get("nodes", []) if str(n.get("type", "")).startswith("when.")]}
    if full:
        out["graph"] = r.graph or {"nodes": [], "edges": []}
        out["problems"] = rules.validate(r.graph)
    return out


def person_json(p):
    return {"id": str(p.pk), "name": p.name, "code": p.code, "department": p.department, "pin": p.pin, "card": p.card,
            "phones": p.phones, "shift": str(p.shift_id) if p.shift_id else None,
            "shift_name": p.shift.name if p.shift_id and p.shift else "", "email": p.email, "active": p.active,
            "vip": p.vip, "present": p.present, "present_since": _iso(p.present_since), "last_seen": _iso(p.last_seen)}


def punch_json(p):
    return {"id": str(p.pk), "person": str(p.person_id) if p.person_id else None,
            "name": p.person.name if p.person_id and p.person else (p.note or f"#{p.pin}"), "pin": p.pin,
            "at": _iso(p.at), "direction": p.direction, "direction_label": p.get_direction_display(),
            "method": p.method, "method_label": p.get_method_display(), "granted": p.granted,
            "terminal": p.thing.name if p.thing_id and p.thing else "", "by": p.by, "note": p.note,
            "photo": f"/api/v1/cctv/events/{p.cctv_event}/snapshot.jpg" if p.cctv_event else None,
            "camera": p.camera.name if p.camera_id and p.camera else ""}


def shift_json(s):
    return {"id": str(s.pk), "name": s.name, "start": s.start.strftime("%H:%M"), "end": s.end.strftime("%H:%M"),
            "grace_minutes": s.grace_minutes, "days": s.workdays(), "break_minutes": s.break_minutes,
            "is_default": s.is_default, "people": s.people.count()}


def buttons():
    out = []
    for r in Rule.objects.filter(enabled=True):
        for n in (r.graph or {}).get("nodes", []):
            if n.get("type") == "when.button":
                out.append({"rule": str(r.pk), "node": n["id"], "label": (n.get("cfg") or {}).get("label") or r.name,
                            "icon": (n.get("cfg") or {}).get("icon") or "bi-hand-index"})
    return out


# ------------------------------------------------------------------ overview, desk, watching
@api("GET")
def me(request):
    cfg = IotSettings.get()
    return {"role": request.crole, "admin": is_admin(request), "can_act": request.crole in ACT_ROLES,
            "mode": arming.mode(), "cctv": _cctv_on(), "engine": _engine(), "now": timezone.now().isoformat(),
            "popup": cfg.popup, "sound": cfg.popup_sound, "user": request.cuser.username}


@api("GET")
def desk(request):
    things = list(Thing.objects.filter(enabled=True, reviewed=True).select_related("gateway")
                  .prefetch_related("cameras"))
    open_inc = Incident.objects.filter(acknowledged_at=None)
    rows = attendance.day_sheet()
    plans = []
    if _cctv_on():
        from apps.cctv.api import plan_json
        from apps.cctv.models import FloorPlan
        plans = [plan_json(p) for p in FloorPlan.objects.prefetch_related("cameras")]
    return {"mode": arming.mode(), "things": [thing_json(t) for t in things],
            "open": open_inc.count(),
            "incidents": [incident_json(i) for i in Incident.objects.select_related("thing", "rule")
                          .prefetch_related("cameras")[:12]],
            "buttons": buttons(), "attendance": attendance.summary(rows),
            "here": [{"name": r["person"].name, "since": _iso(r["first_in"])} for r in rows if r["in_now"]][:60],
            "new_things": Thing.objects.filter(reviewed=False).count(), "plans": plans, "engine": _engine(),
            "gateways": [gateway_json(g) for g in Gateway.objects.all()]}


@api("GET")
def watch(request):
    """Polled every few seconds by every open page: new incidents (cameras come up), chimes, the arm mode."""
    import time

    from django.core.cache import cache
    since = parse_datetime(request.GET.get("since") or "") or (timezone.now() - datetime.timedelta(seconds=20))
    new = Incident.objects.filter(created__gt=since, popup=True).prefetch_related("cameras").select_related(
        "thing", "rule").order_by("created")[:10]
    t0 = float(request.GET.get("chime_since") or (time.time() - 10))
    chimes = [c for c in (cache.get("iot:chimes") or []) if c["at"] > t0]
    return {"now": timezone.now().isoformat(), "clock": time.time(), "new": [incident_json(i) for i in new],
            "chimes": chimes, "mode": arming.mode(),
            "open": Incident.objects.filter(acknowledged_at=None).count()}


@api("GET", "POST", act=True)
def arm(request):
    if request.method == "POST":
        d = _data(request)
        mode = d.get("mode")
        if mode not in arming.MODES:
            raise ApiError("Unknown mode.")
        if mode == "disarmed" and not is_admin(request) and _cctv_on():
            from django.contrib.auth.hashers import check_password

            from apps.cctv.models import CctvSettings
            pin = CctvSettings.get().arm_pin_hash
            if pin and not check_password(str(d.get("pin") or ""), pin):
                raise ApiError("Wrong PIN.", 403)
        arming.set_mode(mode, _who(request), d.get("minutes") or None)
        audit(request, "iot_arm", None, mode=mode)
    return {"mode": arming.mode(), "modes": arming.MODES}


@api("POST", act=True)
def press(request):
    d = _data(request)
    rule = Rule.objects.get(pk=d.get("rule"), enabled=True)
    rules.dispatch({"type": "button", "rule": str(rule.pk), "node": d.get("node"), "by": _who(request)})
    audit(request, "iot_button", rule, node=d.get("node"))
    return {"ok": True}


# ------------------------------------------------------------------ incidents
@api("GET", "POST", act=True)
def incident_list(request):
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "ack_all":
            n = 0
            for i in Incident.objects.filter(acknowledged_at=None):
                incidents.acknowledge(i, _who(request))
                n += 1
            return {"ok": True, "acknowledged": n}
        if d.get("action") == "manual":
            inc = incidents.open_incident(d.get("title") or "Manual alarm", detail=d.get("detail") or "",
                                          level=d.get("level") or "critical", cameras=d.get("cameras") or [],
                                          source="manual", takeover=bool(d.get("takeover")))
            return {"incident": incident_json(inc)}
        raise ApiError("Unknown action.")
    q = Incident.objects.select_related("thing", "rule").prefetch_related("cameras")
    if request.GET.get("open") == "1":
        q = q.filter(acknowledged_at=None)
    if request.GET.get("q"):
        w = request.GET["q"]
        q = q.filter(Q(title__icontains=w) | Q(area__icontains=w) | Q(detail__icontains=w))
    page = max(1, int(request.GET.get("page") or 1))
    total = q.count()
    return {"total": total, "page": page, "incidents": [incident_json(i) for i in q[(page - 1) * 50: page * 50]]}


@api("GET", "POST", act=True)
def incident(request, iid):
    i = Incident.objects.get(pk=iid)
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "ack":
            incidents.acknowledge(i, _who(request), d.get("note") or "")
            audit(request, "iot_ack", i)
        elif d.get("action") == "note":
            Incident.objects.filter(pk=i.pk).update(note=(d.get("note") or "")[:2000])
        i.refresh_from_db()
    return {"incident": incident_json(i)}


# ------------------------------------------------------------------ things
def _thing_update(t, d, request):
    for k in ("name", "area", "ptz_preset"):
        if k in d:
            setattr(t, k, str(d[k] or "")[:80])
    if "kind" in d and d["kind"] in catalog.KINDS:
        t.kind = d["kind"]
    if "zone" in d and d["zone"] in dict(catalog.ZONES):
        t.zone = d["zone"]
    for k in ("enabled", "reviewed", "chime"):
        if k in d:
            setattr(t, k, bool(d[k]) and d[k] not in ("0", "false"))
    if "arm_modes" in d:
        t.arm_modes = [m for m in (d["arm_modes"] or []) if m in arming.MODES]
    if "bypass_minutes" in d:
        m = int(d["bypass_minutes"] or 0)
        t.bypass_until = timezone.now() + datetime.timedelta(minutes=m) if m else None
    if "plan" in d:
        t.plan_id = d["plan"] or None
        t.plan_x = float(d["x"]) if d.get("x") is not None and d["plan"] else None
        t.plan_y = float(d["y"]) if d.get("y") is not None and d["plan"] else None
    if "config" in d and isinstance(d["config"], dict) and is_admin(request):
        t.config = dict(t.config or {}, **d["config"])
    t.save()
    if "cameras" in d and _cctv_on():
        from apps.cctv.models import Camera
        t.cameras.set(Camera.objects.filter(pk__in=[c for c in d["cameras"] or [] if c]))


@api("GET", "POST", admin=True)
def thing_list(request):
    if request.method == "POST":
        d = _data(request)
        gw = Gateway.objects.filter(pk=d.get("gateway")).first() if d.get("gateway") else None
        t = Thing(gateway=gw, ext_id=(d.get("ext_id") or f"manual:{timezone.now().timestamp()}")[:160],
                  name=(d.get("name") or "New device")[:80], kind=d.get("kind") or "sensor")
        t.zone = catalog.KINDS.get(t.kind, {}).get("zone", "info")
        t.save()
        _thing_update(t, d, request)
        audit(request, "iot_thing_add", t)
        return {"thing": thing_json(t, full=True)}
    q = Thing.objects.select_related("gateway").prefetch_related("cameras")
    if request.GET.get("new") == "1":
        q = q.filter(reviewed=False)
    if request.GET.get("kind"):
        q = q.filter(kind=request.GET["kind"])
    return {"things": [thing_json(t) for t in q], "kinds": [{"key": k, **v, "alarm": bool(v.get("alarm"))}
                                                           for k, v in catalog.KINDS.items()],
            "zones": catalog.ZONES, "props": {k: {"label": v[0], "unit": v[1]} for k, v in catalog.PROPS.items()}}


@api("GET", "POST", "DELETE", admin=True)
def thing(request, tid):
    t = Thing.objects.select_related("gateway").get(pk=tid)
    if request.method == "DELETE":
        audit(request, "iot_thing_delete", t)
        t.delete()
        return {"ok": True}
    if request.method == "POST":
        d = _data(request)
        if d.get("accept"):
            d = dict(d, reviewed=True, enabled=True)
            if t.zone == "info" and "zone" not in d:
                d["zone"] = catalog.KINDS.get(d.get("kind") or t.kind, {}).get("zone", "info")
        _thing_update(t, d, request)
        audit(request, "iot_thing_edit", t)
        t = Thing.objects.get(pk=t.pk)
    return {"thing": thing_json(t, full=True)}


@api("POST", act=True)
def thing_command(request, tid):
    t = Thing.objects.select_related("gateway").get(pk=tid)
    d = _data(request)
    cmd = d.get("command") or "on"
    if cmd in ("sync",) and not is_admin(request):
        raise ApiError("Only an administrator can do that.", 403)
    note = command(t, cmd, d.get("value"))
    audit(request, "iot_command", t, command=cmd)
    return {"ok": True, "message": note}


@api("GET")
def thing_readings(request, tid):
    t = Thing.objects.get(pk=tid)
    hours = min(24 * 31, int(request.GET.get("hours") or 24))
    q = Reading.objects.filter(thing=t, at__gte=timezone.now() - datetime.timedelta(hours=hours))
    if request.GET.get("prop"):
        q = q.filter(prop=request.GET["prop"])
    rows = list(q.order_by("at").values_list("at", "prop", "value")[:5000])
    return {"readings": [{"at": _iso(a), "prop": p, "value": v, "word": catalog.say(p, v)} for a, p, v in rows]}


# ------------------------------------------------------------------ gateways
def _gateway_update(g, d):
    for k in ("name", "host"):
        if k in d:
            setattr(g, k, str(d[k] or "").strip()[:200])
    if "port" in d:
        g.port = int(d["port"]) if str(d["port"] or "").strip().isdigit() else None
    if "username" in d:
        g.username = str(d["username"] or "")[:120]
    if d.get("password"):
        g.set_password(d["password"])
    if "enabled" in d:
        g.enabled = bool(d["enabled"]) and d["enabled"] not in ("0", "false")
    if isinstance(d.get("config"), dict):
        cfg = dict(g.config or {})
        for k, v in d["config"].items():
            if k == "access_secret":
                if v:
                    g.set_password(v)
                continue
            cfg[k] = v
        g.config = cfg
    g.save()


@api("GET", "POST", admin="all")
def gateway_list(request):
    if request.method == "POST":
        d = _data(request)
        if d.get("kind") not in catalog.GATEWAYS:
            raise ApiError("Choose what kind of gateway.")
        g = Gateway(kind=d["kind"], name=(d.get("name") or catalog.GATEWAYS[d["kind"]]["label"].split(" (")[0])[:80])
        _gateway_update(g, d)
        audit(request, "iot_gateway_add", g)
        return {"gateway": gateway_json(g, full=True)}
    gws = Gateway.objects.annotate(n_things=Count("things"))
    return {"gateways": [gateway_json(g) for g in gws], "engine": _engine(),
            "kinds": [{"key": k, **v} for k, v in catalog.GATEWAYS.items()], "flavours": catalog.MQTT_FLAVOURS,
            "regions": list(catalog.TUYA_REGIONS), "modbus_presets": catalog.MODBUS_PRESETS}


@api("GET", "POST", "DELETE", admin="all")
def gateway(request, gid):
    g = Gateway.objects.get(pk=gid)
    if request.method == "DELETE":
        audit(request, "iot_gateway_delete", g)
        g.delete()
        return {"ok": True}
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "adopt":
            return adopt(request, g, d)
        if d.get("action") == "forget_heard":
            Gateway.objects.filter(pk=g.pk).update(heard={})
            return {"ok": True}
        _gateway_update(g, d)
        audit(request, "iot_gateway_edit", g)
    return {"gateway": gateway_json(Gateway.objects.get(pk=g.pk), full=True),
            "things": [thing_json(t) for t in g.things.all()[:500]]}


def adopt(request, g, d):
    """A thing made from an MQTT topic heard on the broker."""
    topic = (d.get("topic") or "").strip()
    if not topic:
        raise ApiError("Which topic?")
    t = Thing.objects.create(gateway=g, ext_id=f"topic:{topic}"[:160], name=(d.get("name") or topic)[:80],
                             kind=d.get("kind") or "sensor", area=(d.get("area") or "")[:80],
                             config={"topic": topic, "key": d.get("key") or "", "prop": d.get("prop") or "state",
                                     "map": d.get("map") or {},
                                     **({"command_topic": d["command_topic"]} if d.get("command_topic") else {})})
    t.zone = catalog.KINDS.get(t.kind, {}).get("zone", "info")
    t.save()
    heard = dict(g.heard or {})
    heard.pop(topic, None)
    cfg = dict(g.config or {}, claims_at=timezone.now().isoformat())  # the listener reloads its topics
    Gateway.objects.filter(pk=g.pk).update(heard=heard, config=cfg)
    audit(request, "iot_adopt", t, topic=topic)
    return {"thing": thing_json(t, full=True)}


# ------------------------------------------------------------------ automations
@api("GET", "POST", admin=True)
def rule_list(request):
    if request.method == "POST":
        d = _data(request)
        rec = recipes.BY_KEY.get(d.get("recipe") or "")
        r = Rule.objects.create(name=(d.get("name") or (rec["name"] if rec else "New automation"))[:120],
                                description=(rec["about"] if rec else "")[:300],
                                graph=json.loads(json.dumps(rec["graph"])) if rec else
                                {"nodes": [{"id": "n1", "type": "when.thing", "cfg": {}, "x": 40, "y": 120}],
                                 "edges": []},
                                recipe=rec["key"] if rec else "", created_by=request.cuser,
                                enabled=bool(d.get("enabled", False)))
        rules.bump()
        audit(request, "iot_rule_add", r)
        return {"rule": rule_json(r, full=True)}
    return {"rules": [rule_json(r) for r in Rule.objects.all()],
            "recipes": [{k: v for k, v in x.items() if k != "graph"} for x in recipes.RECIPES],
            "palette": [{"type": k, **v, "ports": rules.ports(k)} for k, v in rules.NODES.items()]}


@api("GET", "POST", "DELETE", admin=True)
def rule(request, rid):
    r = Rule.objects.get(pk=rid)
    if request.method == "DELETE":
        audit(request, "iot_rule_delete", r)
        r.delete()
        rules.bump()
        return {"ok": True}
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "test":
            return test_rule(request, r, d)
        for k in ("name", "description"):
            if k in d:
                setattr(r, k, str(d[k] or "")[:300 if k == "description" else 120])
        if "enabled" in d:
            r.enabled = bool(d["enabled"])
        if "cooldown" in d:
            r.cooldown = max(0, int(d["cooldown"] or 0))
        if "graph" in d:
            g = d["graph"] or {}
            if not isinstance(g, dict) or len(g.get("nodes", [])) > 80:
                raise ApiError("A flow has at most 80 blocks.")
            r.graph = {"nodes": [{"id": str(n.get("id"))[:40], "type": str(n.get("type"))[:20],
                                  "cfg": n.get("cfg") or {}, "x": int(n.get("x") or 0), "y": int(n.get("y") or 0)}
                                 for n in g.get("nodes", [])],
                       "edges": [{"from": str(e.get("from"))[:40], "to": str(e.get("to"))[:40],
                                  "port": str(e.get("port") or "out")[:5]} for e in g.get("edges", [])]}
            if r.enabled and rules.validate(r.graph):
                r.enabled = False
        r.save()
        if not r.enabled:
            rules.cancel_waits(r)
        rules.bump()
        audit(request, "iot_rule_edit", r)
    runs = [{"id": x.pk, "at": _iso(x.at), "trigger": x.trigger, "ok": x.ok, "test": x.test, "trace": x.trace}
            for x in RuleRun.objects.filter(rule=r)[:30]]
    return {"rule": rule_json(r, full=True), "runs": runs, "waiting": r.pending.count()}


def test_rule(request, r, d):
    """Run the flow now as if its trigger fired (with the device / camera chosen, or a made-up one)."""
    nodes, _ = rules.graph(r)
    start = d.get("node") or next((n for n, x in nodes.items() if x.get("type", "").startswith("when.")), None)
    if not start:
        raise ApiError("Add a WHEN block first.")
    c = (nodes[start].get("cfg") or {})
    ctx = {"trigger": f"Test by {_who(request)}", "by": _who(request), "time": timezone.localtime().strftime("%H:%M"),
           "at": timezone.now().isoformat(), "rule_name": r.name, "person": "Test person", "late_minutes": 12}
    t = Thing.objects.filter(pk=c.get("thing")).first() if c.get("thing") else \
        Thing.objects.filter(kind=c.get("kind")).first() if c.get("kind") else None
    if t:
        prop = c.get("prop") or ((catalog.KINDS.get(t.kind, {}).get("show") or ["state"])[0])
        ctx.update(rules._thing_ctx(t, prop, None, (t.state or {}).get(prop, c.get("value"))))
        ctx["trigger"] = f"Test: {t.name}"
    if nodes[start].get("type") == "when.camera" and _cctv_on():
        from apps.cctv.models import Camera
        cam = Camera.objects.filter(pk__in=c.get("cameras") or []).first() or Camera.objects.first()
        if cam:
            ctx.update({"camera": str(cam.pk), "camera_name": cam.name, "area": cam.location, "what": "Test event"})
    run = rules.start(r, start, ctx, test_run=True)
    run.refresh_from_db()
    return {"run": {"id": run.pk, "trigger": run.trigger, "ok": run.ok, "trace": run.trace}}


# ------------------------------------------------------------------ attendance
@api("GET", "POST", admin=True)
def people(request):
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "sync":
            n = attendance.sync_people()
            return {"ok": True, "queued": n}
        p = Person()
        _person_update(p, d)
        audit(request, "iot_person_add", p)
        return {"person": person_json(p)}
    q = Person.objects.select_related("shift")
    if request.GET.get("q"):
        w = request.GET["q"]
        q = q.filter(Q(name__icontains=w) | Q(code__icontains=w) | Q(department__icontains=w) | Q(pin=w))
    return {"people": [person_json(p) for p in q], "shifts": [shift_json(s) for s in Shift.objects.all()],
            "departments": sorted({d for d in Person.objects.values_list("department", flat=True) if d})}


def _person_update(p, d):
    for k, n in (("name", 120), ("code", 30), ("department", 80), ("pin", 24), ("card", 30), ("email", 254)):
        if k in d:
            setattr(p, k, str(d[k] or "").strip()[:n])
    if "phones" in d:
        p.phones = str(d["phones"] or "")[:1000]
    for k in ("active", "vip"):
        if k in d:
            setattr(p, k, bool(d[k]) and d[k] not in ("0", "false"))
    if "shift" in d:
        p.shift_id = d["shift"] or None
    if not p.name:
        raise ApiError("A name, please.")
    if p.pin and Person.objects.filter(pin=p.pin).exclude(pk=p.pk).exists():
        raise ApiError(f"User ID {p.pin} is already someone else's.")
    p.save()


@api("GET", "POST", "DELETE", admin=True)
def person(request, pid):
    p = Person.objects.get(pk=pid)
    if request.method == "DELETE":
        cmd = f"DATA DELETE USERINFO PIN={p.pin}" if p.pin else ""
        if cmd:
            for t in Thing.objects.filter(kind="attendance", gateway__kind="zkteco"):
                TerminalCommand.objects.create(thing=t, command=cmd)
        p.delete()
        return {"ok": True}
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "sync":
            return {"ok": True, "queued": attendance.sync_people(people=[p])}
        _person_update(p, d)
    since = timezone.now() - datetime.timedelta(days=31)
    return {"person": person_json(p),
            "punches": [punch_json(x) for x in p.punches.filter(at__gte=since).select_related("thing", "camera")[:300]]}


@api("GET", "POST", admin=True)
def shifts(request):
    if request.method == "POST":
        d = _data(request)
        s = Shift.objects.filter(pk=d.get("id")).first() if d.get("id") else Shift()
        if d.get("delete") and s.pk:
            s.delete()
            return {"ok": True}
        s.name = (d.get("name") or s.name or "Day shift")[:60]
        for k in ("start", "end"):
            if d.get(k):
                setattr(s, k, datetime.time.fromisoformat(d[k][:5]))
        for k in ("grace_minutes", "break_minutes"):
            if k in d:
                setattr(s, k, max(0, int(d[k] or 0)))
        if "days" in d:
            s.days = [int(x) for x in d["days"] or [] if str(x).isdigit() and 0 <= int(x) <= 6]
        if d.get("is_default"):
            Shift.objects.update(is_default=False)
            s.is_default = True
        s.save()
        return {"shift": shift_json(s)}
    return {"shifts": [shift_json(s) for s in Shift.objects.all()]}


@api("GET")
def sheet(request):
    day = parse_date(request.GET.get("date") or "") or timezone.localdate()
    rows = attendance.day_sheet(day, request.GET.get("department") or "")
    return {"date": day.isoformat(), "summary": attendance.summary(rows),
            "rows": [{"person": person_json(r["person"]), "shift": r["shift"].name if r["shift"] else "",
                      "first_in": _iso(r["first_in"]), "last_out": _iso(r["last_out"]), "hours": r["hours"],
                      "late": r["late"], "status": r["status"], "in_now": r["in_now"],
                      "punches": [punch_json(p) for p in r["punches"]]} for r in rows]}


@api("GET", "POST", admin=True)
def punches(request):
    if request.method == "POST":
        d = _data(request)
        if d.get("delete"):
            p = Punch.objects.get(pk=d["delete"])
            audit(request, "iot_punch_delete", p)
            p.delete()
            return {"ok": True}
        person = Person.objects.get(pk=d.get("person"))
        at = parse_datetime(d.get("at") or "")
        if at is None:
            raise ApiError("When?")
        if timezone.is_naive(at):
            at = timezone.make_aware(at)
        p = Punch.objects.create(person=person, pin=person.pin, at=at, direction=d.get("direction") or "in",
                                 method="manual", by=_who(request), note=(d.get("note") or "")[:200])
        audit(request, "iot_punch_add", p)
        return {"punch": punch_json(p)}
    q = Punch.objects.select_related("person", "thing", "camera")
    day = parse_date(request.GET.get("date") or "")
    if day:
        a = datetime.datetime.combine(day, datetime.time.min, timezone.get_current_timezone())
        q = q.filter(at__gte=a, at__lt=a + datetime.timedelta(days=1))
    if request.GET.get("person"):
        q = q.filter(person_id=request.GET["person"])
    if request.GET.get("refused") == "1":
        q = q.filter(granted=False)
    if request.GET.get("unknown") == "1":
        q = q.filter(person=None)
    return {"punches": [punch_json(p) for p in q[:500]]}


@api("GET")
def month_csv(request):
    m = request.GET.get("month") or timezone.localdate().strftime("%Y-%m")
    y, mo = (int(x) for x in m.split("-")[:2])
    r = HttpResponse(attendance.month_csv(y, mo), content_type="text/csv")
    r["Content-Disposition"] = f'attachment; filename="attendance-{y}-{mo:02d}.csv"'
    return r


# ------------------------------------------------------------------ settings and choices
SETTINGS_FIELDS = ("broker", "broker_anonymous", "zk_port", "send_pictures", "popup", "popup_sound", "takeover",
                   "cctv_events", "incident_cooldown", "offline_minutes", "presence", "presence_away_minutes",
                   "punch_photo", "min_punch_gap", "daily_report", "keep_readings_days", "keep_punches_days")


@api("GET", "POST", admin=True)
def settings_view(request):
    s = IotSettings.get()
    if request.method == "POST":
        d = _data(request)
        for k in SETTINGS_FIELDS:
            if k in d:
                f = s._meta.get_field(k)
                v = d[k]
                setattr(s, k, (bool(v) and v not in ("0", "false")) if f.get_internal_type() == "BooleanField"
                        else max(0, int(v or 0)))
        if d.get("daily_report_at"):
            s.daily_report_at = datetime.time.fromisoformat(d["daily_report_at"][:5])
        for k in ("latitude", "longitude"):
            if k in d:
                setattr(s, k, float(d[k]) if str(d[k]).strip() else None)
        s.save()
        if "alert_channels" in d:
            s.alert_channels.set(d["alert_channels"] or [])
        if d.get("new_broker_password"):
            from apps.devices.models import encrypt
            IotSettings.objects.filter(pk=s.pk).update(broker_password_enc=encrypt(d["new_broker_password"]))
        from apps.core.models import ApplianceSettings
        ApplianceSettings.objects.update(config_dirty=True)       # broker / ports change at the next Apply
        audit(request, "iot_settings", None)
        s = IotSettings.get()
    from apps.monitoring.models import AlertChannel
    out = {f: getattr(s, f) for f in SETTINGS_FIELDS}
    out.update({"daily_report_at": s.daily_report_at.strftime("%H:%M") if hasattr(s.daily_report_at, "strftime")
                else str(s.daily_report_at)[:5], "latitude": s.latitude, "longitude": s.longitude,
                "alert_channels": [str(c) for c in s.alert_channels.values_list("pk", flat=True)],
                "channels": [{"id": str(c.pk), "label": str(c)} for c in AlertChannel.objects.all()],
                "broker_user": s.broker_user, "broker_password": s.broker_password() if is_admin(request) else ""})
    return {"settings": out, "engine": _engine()}


@api("GET")
def choices(request):
    cams, plans = [], []
    if _cctv_on():
        from apps.cctv.models import Camera, FloorPlan
        cams = [{"id": str(c.pk), "name": c.name, "location": c.location,
                 "presets": [p.get("name") or p.get("token") for p in (c.caps or {}).get("presets") or []
                             if isinstance(p, dict)]} for c in Camera.objects.all()]
        plans = [{"id": str(p.pk), "name": p.name} for p in FloorPlan.objects.all()]
    return {"cameras": cams, "plans": plans,
            "things": [{"id": str(t.pk), "name": t.name, "kind": t.kind, "area": t.area,
                        "props": sorted(set((t.state or {}).keys()) | set(catalog.KINDS.get(t.kind, {}).get("show", []))),
                        "commands": catalog.KINDS.get(t.kind, {}).get("commands") or []}
                       for t in Thing.objects.filter(enabled=True)],
            "people": [{"id": str(p.pk), "name": p.name} for p in Person.objects.filter(active=True)],
            "areas": sorted({a for a in Thing.objects.values_list("area", flat=True) if a}),
            "kinds": [{"key": k, "label": v["label"], "icon": v["icon"], "commands": v.get("commands") or [],
                       "show": v.get("show") or []} for k, v in catalog.KINDS.items()],
            "props": [{"key": k, "label": v[0], "unit": v[1], "values": [str(x).lower() for x in v[2]]}
                      for k, v in catalog.PROPS.items()],
            "zones": catalog.ZONES, "modes": arming.MODES,
            "camera_kinds": [["person", "Person"], ["vehicle", "Vehicle"], ["animal", "Animal"],
                             ["line", "Line crossed"], ["loiter", "Loitering"], ["zone", "Entered a zone"],
                             ["tamper", "Camera covered / moved"], ["sound", "Loud sound"], ["motion", "Motion"],
                             ["offline", "Camera offline"]]}


# ------------------------------------------------------------------ attendance machines: the "Add a machine" wizard
def _box_addresses():
    out = []
    try:
        from apps.network.models import Network
        for n in Network.objects.exclude(cidr=""):
            out.append({"name": n.name, "ip": n.gateway_ip})
    except Exception:
        pass
    return out


def _machine_json(t):
    i = t.info or {}
    return {"id": str(t.pk), "name": t.name, "area": t.area, "enabled": t.enabled, "reviewed": t.reviewed,
            "serial": i.get("serial", t.ext_id.replace("zk:", "")), "ip": i.get("ip", ""), "net": i.get("net", "lan"),
            "via": i.get("via", ""), "model": i.get("model", ""), "online": t.online(), "last_seen": _iso(t.last_seen),
            "users": i.get("users"), "records": i.get("records"),
            "way": "network" if t.gateway_id and t.gateway and t.gateway.kind == "zklan" else "push"}


def _zk_state():
    from django.core.cache import cache

    from .gateways import zkteco
    s = IotSettings.get()
    gw = Gateway.objects.filter(kind="zkteco").first()
    paired, pname, parea = zkteco.pairing()
    heard = []
    if gw:
        known = {t.ext_id[3:]: t for t in Thing.objects.filter(ext_id__startswith="zk:")}
        for sn, h in sorted((gw.heard or {}).items(), key=lambda kv: -kv[1].get("at", 0)):
            t = known.get(sn)
            if t and t.enabled:
                continue
            heard.append({"serial": sn, **h, "at": datetime.datetime.fromtimestamp(
                h.get("at", 0), datetime.timezone.utc).isoformat(), "thing": str(t.pk) if t else None})
    return {"lan": _box_addresses(), "port": 8081 if s.zk_port else 80, "zk_port": s.zk_port,
            "public_host": s.zk_public_host, "online": s.zk_online, "online_from": s.zk_online_from,
            "pairing": {"open": paired, "until": _iso(s.zk_pair_until) if paired else None, "name": pname,
                        "area": parea},
            "paired": cache.get("iot:zk:paired"), "heard": heard[:30],
            "machines": [_machine_json(t) for t in Thing.objects.filter(kind="attendance").select_related("gateway")]}


@api("GET", "POST", admin="all")
def zk(request):
    from .gateways import zkproto, zklan, zkteco
    if request.method == "POST":
        d = _data(request)
        act = d.get("action")
        s = IotSettings.get()
        if act == "settings":
            fields = {"zk_online": bool(d.get("online")), "zk_online_from": (d.get("online_from") or "")[:2000],
                      "zk_public_host": (d.get("public_host") or "").strip()[:200]}
            IotSettings.objects.filter(pk=s.pk).update(**fields)
            from apps.core.models import ApplianceSettings
            ApplianceSettings.objects.update(config_dirty=True)     # port 8081 on the internet lines at Apply
            audit(request, "iot_zk_settings", None, online=fields["zk_online"])
        elif act == "pair":
            mins = max(1, min(int(d.get("minutes") or 10), 120))
            IotSettings.objects.filter(pk=s.pk).update(
                zk_pair_until=timezone.now() + datetime.timedelta(minutes=mins),
                zk_pair_name=(d.get("name") or "")[:80], zk_pair_area=(d.get("area") or "")[:80])
            from django.core.cache import cache
            cache.delete("iot:zk:paired")
            zkteco.gateway()
        elif act == "stop_pair":
            IotSettings.objects.filter(pk=s.pk).update(zk_pair_until=None)
        elif act in ("serial", "accept"):
            sn = "".join(ch for ch in str(d.get("serial") or "") if ch.isalnum())[:40]
            if not sn:
                raise ApiError("The serial number, please (Menu › System info › Device info on the machine).")
            gw = zkteco.gateway()
            t = Thing.objects.filter(ext_id=f"zk:{sn}").first()
            name = (d.get("name") or (t.name if t else f"Attendance {sn[-6:]}"))[:80]
            if t:
                Thing.objects.filter(pk=t.pk).update(enabled=True, reviewed=True, name=name,
                                                     area=(d.get("area") or t.area)[:80])
            else:
                t = Thing.objects.create(gateway=gw, ext_id=f"zk:{sn}", name=name, kind="attendance", zone="info",
                                         area=(d.get("area") or "")[:80], info={"serial": sn, "via": "ZKTeco push"})
            audit(request, "iot_zk_accept", t, serial=sn)
        elif act == "forget":
            sn = str(d.get("serial") or "")
            gw = Gateway.objects.filter(kind="zkteco").first()
            if gw:
                h = dict(gw.heard or {})
                h.pop(sn, None)
                Gateway.objects.filter(pk=gw.pk).update(heard=h)
            Thing.objects.filter(ext_id=f"zk:{sn}", enabled=False).delete()
        elif act == "probe":
            info = zkproto.probe(d.get("host", ""), int(d.get("port") or 4370), int(d.get("key") or 0), timeout=4)
            if not info:
                raise ApiError(f"No attendance machine answered at {d.get('host')}:{d.get('port') or 4370}. Is it "
                               "on, on this network, and is TCP 4370 (Comm. › Ethernet) on?")
            return {"machine": info}
        elif act == "scan":
            return zklan.scan(d.get("range") or "", int(d.get("port") or 4370), int(d.get("key") or 0))
        elif act == "add_lan":
            host = (d.get("host") or "").strip()
            if not host:
                raise ApiError("The machine's address, please.")
            port = int(d.get("port") or 4370)
            if Gateway.objects.filter(kind="zklan", host=host, port=port).exists():
                raise ApiError("That machine is already added.")
            g = Gateway(kind="zklan", name=(d.get("name") or f"Attendance {host}")[:80], host=host, port=port,
                        config={"area": (d.get("area") or "")[:80], "import_users": d.get("import_users", True)
                                is not False, "set_clock": d.get("set_clock", True) is not False})
            if str(d.get("key") or "").strip() not in ("", "0"):
                g.set_password(str(int(d["key"])))
            g.save()
            audit(request, "iot_zk_add_lan", g)
            return {"gateway": gateway_json(g, full=True), **_zk_state()}
        else:
            raise ApiError("Unknown action.")
    return _zk_state()
