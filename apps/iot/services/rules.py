"""Automations: flows of nodes drawn in the editor — WHEN (a trigger) → IF (conditions, yes / no) → THEN (actions).

A flow is {"nodes": [{"id", "type", "cfg", "x", "y"}], "edges": [{"from", "port", "to"}]}.  Triggers have one
output ("out"), conditions two ("yes", "no"), actions one ("out").  A "wait" action, and a trigger that must hold for
N seconds ("door open for 2 minutes"), park the flow as a PendingStep; ehs-iot (every second) and the minute job
pick it up when it is due — so waits survive restarts.

Every run is kept (RuleRun) with a trace of each node: what it decided or did, or why it failed."""
import datetime
import logging
import re
import time

from django.core.cache import cache
from django.utils import timezone

from . import pool

log = logging.getLogger("ehs.iot")
MAX_STEPS = 60

# ------------------------------------------------------------------ the palette (also shown by the editor)
NODES = {
    # triggers
    "when.thing": {"group": "when", "label": "A sensor or device", "icon": "bi-broadcast-pin",
                   "help": "A thing's property changes: a door opens, motion, smoke, a button, temperature above…"},
    "when.camera": {"group": "when", "label": "A camera sees something", "icon": "bi-camera-video",
                    "help": "Person, vehicle, line crossed, loitering, camera covered… (CCTV module)"},
    "when.punch": {"group": "when", "label": "Attendance / access", "icon": "bi-fingerprint",
                   "help": "Someone punches in or out, is late, or is refused at a reader"},
    "when.presence": {"group": "when", "label": "Someone arrives or leaves", "icon": "bi-phone",
                      "help": "A person's phone joins or leaves the Wi-Fi; first in, last out"},
    "when.time": {"group": "when", "label": "At a time", "icon": "bi-clock",
                  "help": "Every day or on chosen days, at a time, at sunrise or sunset"},
    "when.arm": {"group": "when", "label": "The box is armed / disarmed", "icon": "bi-shield-lock"},
    "when.incident": {"group": "when", "label": "An incident opens", "icon": "bi-exclamation-triangle"},
    "when.box": {"group": "when", "label": "A box alert", "icon": "bi-hdd-network",
                 "help": "Internet line down, a device offline, a security alert…"},
    "when.button": {"group": "when", "label": "A button on the desk / phone", "icon": "bi-hand-index"},
    # conditions
    "if.armed": {"group": "if", "label": "Arm mode is…", "icon": "bi-shield-check"},
    "if.time": {"group": "if", "label": "Time is between…", "icon": "bi-hourglass-split"},
    "if.state": {"group": "if", "label": "A device is…", "icon": "bi-toggles"},
    "if.presence": {"group": "if", "label": "Somebody is in", "icon": "bi-people"},
    "if.dark": {"group": "if", "label": "It is dark (sunset → sunrise)", "icon": "bi-moon-stars"},
    # actions
    "do.show": {"group": "do", "label": "Show the cameras & alert", "icon": "bi-display",
                "help": "Opens an incident: cameras come up live on every screen, pictures are taken and sent"},
    "do.notify": {"group": "do", "label": "Send a message", "icon": "bi-send"},
    "do.thing": {"group": "do", "label": "Switch / open / lock a device", "icon": "bi-toggle-on"},
    "do.camera": {"group": "do", "label": "Camera: siren, light, PTZ, bookmark", "icon": "bi-webcam"},
    "do.arm": {"group": "do", "label": "Arm / disarm", "icon": "bi-shield-lock-fill"},
    "do.wait": {"group": "do", "label": "Wait", "icon": "bi-stopwatch"},
    "do.webhook": {"group": "do", "label": "Call a web address", "icon": "bi-globe"},
    "do.ai": {"group": "do", "label": "Ask the AI to look", "icon": "bi-stars",
              "help": "The AI assistant describes what the cameras see and sends it"},
    "do.report": {"group": "do", "label": "Send the attendance report", "icon": "bi-clipboard-data"},
}


def ports(ntype):
    return ["yes", "no"] if ntype.startswith("if.") else ["out"]


# ------------------------------------------------------------------ helpers
def fill(text, ctx):
    """{thing}, {area}, {value}, {person}, {camera}, {time}… in a text."""
    def rep(m):
        k = m.group(1)
        v = ctx.get(k)
        return m.group(0) if v is None else str(v)
    return re.sub(r"\{([a-z_]+)\}", rep, str(text or ""))


def canon(prop, value):
    from .signals import normalize
    if value in (None, ""):
        return value
    return normalize({prop: value}).get(prop, value)


def test(op, cur, want, prop=""):
    """Does the value `cur` pass "op want"?"""
    if op in ("any", "changes"):
        return True
    want = canon(prop, want) if prop else want
    if op == "is":
        return str(cur).lower() == str(want).lower()
    if op == "is_not":
        return str(cur).lower() != str(want).lower()
    try:
        c, w = float(cur), float(want)
    except (TypeError, ValueError):
        return False
    return c > w if op == "above" else c < w if op == "below" else False


def graph(rule):
    g = rule.graph or {}
    nodes = {n["id"]: n for n in g.get("nodes", []) if n.get("id")}
    return nodes, g.get("edges", [])


def outs(edges, nid, port="out"):
    return [e["to"] for e in edges if e.get("from") == nid and (e.get("port") or "out") == port]


def validate(g):
    """Problems with a flow, in words (an empty list = fine)."""
    nodes = {n.get("id"): n for n in (g or {}).get("nodes", [])}
    errs = []
    if not any(str(n.get("type", "")).startswith("when.") for n in nodes.values()):
        errs.append("Add a WHEN block: what starts the automation.")
    for n in nodes.values():
        if n.get("type") not in NODES:
            errs.append(f"Unknown block {n.get('type')}.")
    for e in (g or {}).get("edges", []):
        if e.get("from") not in nodes or e.get("to") not in nodes:
            errs.append("A link points to a block that is gone.")
        elif str(nodes[e["to"]].get("type", "")).startswith("when."):
            errs.append("Nothing can lead into a WHEN block.")
    if nodes and not (g or {}).get("edges"):
        errs.append("Link the blocks: drag from a dot on the right of one block to another block.")
    return errs


# ------------------------------------------------------------------ rules in memory
_mem = {"v": None, "rules": []}


def bump():
    try:
        cache.incr("iot:rules:v")
    except ValueError:
        cache.set("iot:rules:v", int(time.time()), None)


def active_rules():
    v = cache.get("iot:rules:v")
    if v is None:
        v = int(time.time())
        cache.set("iot:rules:v", v, None)
    if _mem["v"] != v:
        from ..models import Rule
        _mem["rules"] = list(Rule.objects.filter(enabled=True))
        _mem["v"] = v
    return _mem["rules"]


# ------------------------------------------------------------------ matching
def _thing_ctx(t, prop, old, new):
    from ..catalog import label_of, say
    return {"thing": str(t.pk), "thing_name": t.name, "name": t.name, "area": t.area or "", "prop": prop,
            "property": label_of(prop), "value": say(prop, new), "raw": new, "old": say(prop, old) if old is not None else ""}


def match(node, sig):
    """The contexts in which this trigger node fires for the signal (empty: it does not)."""
    t, c = node.get("type"), node.get("cfg") or {}
    kind = sig["type"]
    if t == "when.thing" and kind == "thing":
        from ..models import Thing
        th = Thing.objects.filter(pk=sig["thing"]).first()
        if not th:
            return []
        if c.get("thing"):
            if str(c["thing"]) != str(th.pk):
                return []
        else:
            if c.get("kind") and c["kind"] != th.kind:
                return []
            if c.get("area") and c["area"].strip().lower() not in (th.area or "").lower():
                return []
        out = []
        for prop, (old, new) in sig["changes"].items():
            if c.get("prop") and c["prop"] != prop:
                continue
            if not c.get("prop") and prop in ("battery", "online", "temperature", "humidity", "power", "energy",
                                               "voltage", "current"):
                continue                                  # "any change" means events, not every reading
            op = c.get("op") or "changes"
            if not test(op, new, c.get("value"), prop):
                continue
            if op == "is" and old is not None and test("is", old, c.get("value"), prop) and \
                    prop not in ("action", "access", "panic"):
                continue                                  # it already was: not a new "door opened"
            if op in ("above", "below") and old is not None and test(op, old, c.get("value"), prop):
                continue                                  # crossing the line, not every reading beyond it
            out.append({**_thing_ctx(th, prop, old, new), **(sig.get("ctx") or {})})
        return out
    if t == "when.camera" and kind == "cctv":
        if c.get("cameras") and sig["camera"] not in [str(x) for x in c["cameras"]]:
            return []
        if c.get("kinds") and sig["kind"] not in c["kinds"]:
            return []
        if c.get("zone") and c["zone"].lower() not in (sig.get("zone") or "").lower():
            return []
        if c.get("armed_only") and not sig.get("armed"):
            return []
        return [dict(sig.get("ctx") or {})]
    if t == "when.punch" and kind == "punch":
        r = c.get("result") or "any"
        s = sig.get("ctx") or {}
        if c.get("person") and str(c["person"]) != str(s.get("person_id")):
            return []
        if c.get("terminal") and str(c["terminal"]) != str(s.get("thing")):
            return []
        if r == "granted" and not s.get("granted"):
            return []
        if r == "denied" and s.get("granted"):
            return []
        if r == "unknown" and s.get("person_id"):
            return []
        if r == "late" and not s.get("late"):
            return []
        if r == "in" and s.get("direction") not in ("in", "first"):
            return []
        if r == "out" and s.get("direction") != "out":
            return []
        return [dict(s)]
    if t == "when.presence" and kind == "presence":
        s = sig.get("ctx") or {}
        ev = c.get("event") or "arrived"
        if ev != s.get("event") and not (ev == "arrived" and s.get("event") == "first_in") and \
                not (ev == "left" and s.get("event") == "last_out"):
            return []
        if c.get("person") and str(c["person"]) != str(s.get("person_id")):
            return []
        if c.get("who") == "vip" and not s.get("vip"):
            return []
        return [dict(s)]
    if t == "when.arm" and kind == "arm":
        if c.get("mode") and c["mode"] != "any" and c["mode"] != sig["mode"]:
            return []
        return [{"mode": sig["mode"], "by": sig.get("by", "")}]
    if t == "when.incident" and kind == "incident":
        rank = {"info": 0, "warning": 1, "critical": 2}
        if rank.get(sig.get("level"), 0) < rank.get(c.get("level") or "info", 0):
            return []
        if c.get("area") and c["area"].lower() not in (sig.get("area") or "").lower():
            return []
        if sig.get("rule") and str(sig["rule"]) == str(node.get("_rule")):
            return []                                     # never feeds itself
        return [dict(sig.get("ctx") or {})]
    if t == "when.box" and kind == "box":
        rank = {"info": 0, "warning": 1, "critical": 2}
        if rank.get(sig.get("level"), 0) < rank.get(c.get("level") or "warning", 1):
            return []
        words = (c.get("contains") or "").lower().strip()
        if words and words not in (sig.get("title", "") + " " + sig.get("source", "")).lower():
            return []
        return [{"alert": sig.get("title", ""), "source": sig.get("source", ""), "level": sig.get("level", "")}]
    if t == "when.button" and kind == "button":
        if sig.get("node") != node.get("id"):
            return []
        return [{"by": sig.get("by", ""), "button": (c.get("label") or "Button")}]
    return []


def dispatch(sig):
    """A signal: run every automation that it starts.  Quick here; the flows themselves run in the pool."""
    sig = dict(sig)
    sig.setdefault("at", timezone.now().isoformat())
    for rule in active_rules():
        if sig["type"] == "button" and str(sig.get("rule")) != str(rule.pk):
            continue
        nodes, edges = graph(rule)
        for node in nodes.values():
            if not str(node.get("type", "")).startswith("when."):
                continue
            node = dict(node, _rule=str(rule.pk))
            try:
                ctxs = match(node, sig)
            except Exception:
                log.exception("rule %s: trigger %s", rule, node.get("id"))
                continue
            for ctx in ctxs:
                ctx = dict(ctx, at=sig["at"], time=timezone.localtime().strftime("%H:%M"), rule_name=rule.name)
                pool.submit(fire, str(rule.pk), node["id"], ctx)


def fire(rule_id, node_id, ctx, test_run=False):
    """A trigger fired: cool-down, "for N seconds", then the flow."""
    from ..models import PendingStep, Rule
    rule = Rule.objects.filter(pk=rule_id).first()
    if not rule or (not rule.enabled and not test_run):
        return None
    nodes, edges = graph(rule)
    node = nodes.get(node_id) or {}
    secs = int((node.get("cfg") or {}).get("for_seconds") or 0)
    if secs and not test_run and node.get("type") == "when.thing":
        key = f"confirm:{rule.pk}:{node_id}:{ctx.get('thing', '')}"
        PendingStep.objects.filter(key=key).delete()
        PendingStep.objects.create(rule=rule, due=timezone.now() + datetime.timedelta(seconds=secs), node=node_id,
                                   confirm=True, ctx=ctx, key=key)
        return "waiting"
    if not test_run and rule.cooldown:
        who = ctx.get("thing") or ctx.get("camera") or ctx.get("person_id") or ""
        if not cache.add(f"iot:cool:{rule.pk}:{who}", 1, rule.cooldown):
            return "cooldown"
    return start(rule, node_id, ctx, test_run)


def start(rule, node_id, ctx, test_run=False):
    from ..models import Rule, RuleRun
    nodes, edges = graph(rule)
    label = fill(ctx.get("trigger") or _describe_trigger(nodes.get(node_id) or {}, ctx), ctx)
    run = RuleRun.objects.create(rule=rule, trigger=label[:200], test=test_run,
                                 trace=[{"node": node_id, "ok": True, "note": label}])
    Rule.objects.filter(pk=rule.pk).update(runs=rule.runs + 1, last_run=timezone.now())
    walk(rule, outs(edges, node_id), ctx, run, test_run)
    return run


def _describe_trigger(node, ctx):
    if ctx.get("thing_name"):
        return f"{ctx['thing_name']}: {ctx.get('value', '')}"
    if ctx.get("camera_name"):
        return f"{ctx['camera_name']}: {ctx.get('what', '')}"
    if ctx.get("person"):
        return f"{ctx['person']} {ctx.get('event') or ctx.get('direction') or ''}".strip()
    if ctx.get("alert"):
        return ctx["alert"]
    return NODES.get(node.get("type"), {}).get("label", "Started")


def walk(rule, todo, ctx, run, test_run=False):
    from ..models import PendingStep, Rule, RuleRun
    from . import actions
    nodes, edges = graph(rule)
    trace = list(run.trace or []) if run else []
    steps, ok = 0, True
    todo = list(todo)
    while todo and steps < MAX_STEPS:
        nid = todo.pop(0)
        steps += 1
        n = nodes.get(nid)
        if not n:
            continue
        t, c = n.get("type", ""), n.get("cfg") or {}
        try:
            if t.startswith("if."):
                yes, why = actions.condition(t, c, ctx)
                trace.append({"node": nid, "ok": True, "note": f"{'yes' if yes else 'no'} — {why}"})
                todo += outs(edges, nid, "yes" if yes else "no")
            elif t == "do.wait":
                secs = max(1, int(c.get("seconds") or 60))
                PendingStep.objects.create(rule=rule, run=run, due=timezone.now() + datetime.timedelta(seconds=secs),
                                           node=nid, ctx=ctx)
                trace.append({"node": nid, "ok": True, "note": f"waiting {secs} s"})
            elif t.startswith("do."):
                note = actions.perform(t, c, ctx, rule=rule, test_run=test_run)
                trace.append({"node": nid, "ok": True, "note": note or "done"})
                todo += outs(edges, nid)
            else:
                todo += outs(edges, nid)
        except Exception as e:
            ok = False
            trace.append({"node": nid, "ok": False, "note": str(e)[:300]})
            log.info("rule %s, block %s: %s", rule.name, nid, e)
            Rule.objects.filter(pk=rule.pk).update(last_error=f"{n.get('type')}: {e}"[:300])
    if run:
        RuleRun.objects.filter(pk=run.pk).update(trace=trace[-100:], ok=ok and run.ok)
        run.trace = trace
    return trace


def run_due(now=None):
    """Flows whose wait is over (every second in ehs-iot, every minute from the background jobs)."""
    from ..models import PendingStep, Thing
    now = now or timezone.now()
    n = 0
    for p in list(PendingStep.objects.filter(due__lte=now).select_related("rule", "run")[:100]):
        if PendingStep.objects.filter(pk=p.pk).delete()[0] != 1:
            continue                                      # someone else took it
        rule = p.rule
        nodes, edges = graph(rule)
        node = nodes.get(p.node) or {}
        if p.confirm:
            c = node.get("cfg") or {}
            th = Thing.objects.filter(pk=p.ctx.get("thing")).first()
            prop = p.ctx.get("prop")
            if not th or not prop:
                continue
            since = (th.since or {}).get(prop)
            if not test(c.get("op") or "changes", (th.state or {}).get(prop), c.get("value"), prop) or \
                    (since and since > p.ctx.get("at", "")):
                continue                                  # it did not hold (or changed and came back)
            ctx = dict(p.ctx, trigger=f"{p.ctx.get('thing_name')}: {p.ctx.get('value')} for "
                                      f"{int(c.get('for_seconds') or 0)} s")
            if rule.cooldown and not cache.add(f"iot:cool:{rule.pk}:{ctx.get('thing', '')}", 1, rule.cooldown):
                continue
            pool.submit(start, rule, p.node, ctx)
        else:
            run = p.run
            pool.submit(walk, rule, outs(edges, p.node), p.ctx, run)
        n += 1
    return n


def cancel_waits(rule):
    from ..models import PendingStep
    return PendingStep.objects.filter(rule=rule).delete()[0]


# ------------------------------------------------------------------ time triggers
def tick_time(now=None):
    """Each minute: fire the "at a time" triggers due now (sunrise / sunset with an offset too)."""
    now = timezone.localtime(now or timezone.now())
    hhmm = now.strftime("%H:%M")
    sun = None
    for rule in active_rules():
        nodes, _ = graph(rule)
        for n in nodes.values():
            if n.get("type") != "when.time":
                continue
            c = n.get("cfg") or {}
            days = c.get("days") or list(range(7))
            if now.weekday() not in [int(d) for d in days]:
                continue
            at = (c.get("at") or "").strip()
            if at in ("sunrise", "sunset"):
                if sun is None:
                    sun = sun_times(now.date())
                base = sun.get(at)
                if not base:
                    continue
                t = base + datetime.timedelta(minutes=int(c.get("offset") or 0))
                if timezone.localtime(t).strftime("%H:%M") != hhmm:
                    continue
            elif at[:5] != hhmm:
                continue
            if not cache.add(f"iot:time:{rule.pk}:{n['id']}:{now:%Y%m%d%H%M}", 1, 120):
                continue
            pool.submit(fire, str(rule.pk), n["id"], {"time": hhmm, "trigger": f"It is {at or hhmm}",
                                                      "at": timezone.now().isoformat(), "rule_name": rule.name})


def sun_times(day):
    from ..models import IotSettings
    s = IotSettings.get()
    lat, lon = s.latitude, s.longitude
    try:
        from apps.cctv import control
        if lat is None:
            from apps.cctv.models import CctvSettings
            cc = CctvSettings.get()
            lat, lon = cc.latitude, cc.longitude
        r = control.sun_times(day, lat, lon)
        if isinstance(r, dict):
            return r
        if isinstance(r, (tuple, list)) and len(r) >= 2 and r[0] and r[1]:
            return {"sunrise": r[0], "sunset": r[1]}
    except Exception:
        pass
    tz = timezone.get_current_timezone()
    return {"sunrise": datetime.datetime.combine(day, datetime.time(7, 0), tz),
            "sunset": datetime.datetime.combine(day, datetime.time(19, 15), tz)}


def is_dark(now=None):
    now = now or timezone.now()
    s = sun_times(timezone.localtime(now).date())
    return not (s["sunrise"] <= now < s["sunset"])
