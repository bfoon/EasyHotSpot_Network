"""What the IF and THEN blocks of an automation do."""
import datetime
import logging
import time

import requests
from django.utils import timezone

from . import arming, pool
from .rules import fill, test

log = logging.getLogger("ehs.iot")


class ActionError(RuntimeError):
    pass


def _thing(tid):
    from ..models import Thing
    if not tid:
        return None
    return Thing.objects.filter(pk=tid).first()


def _hm(s, default):
    try:
        h, m = str(s or default).split(":")[:2]
        return datetime.time(int(h), int(m))
    except ValueError:
        return datetime.time(*map(int, default.split(":")))


# ------------------------------------------------------------------ IF
def condition(t, c, ctx):
    """Returns (yes, why in words)."""
    if t == "if.armed":
        mode = arming.mode()
        modes = c.get("modes") or ["home", "away", "night"]
        return mode in modes, f"mode is {mode}"
    if t == "if.time":
        now = timezone.localtime()
        days = [int(d) for d in (c.get("days") or range(7))]
        a, b = _hm(c.get("from"), "18:00"), _hm(c.get("to"), "06:00")
        tt = now.time()
        inside = (a <= tt < b) if a <= b else (tt >= a or tt < b)
        day_ok = now.weekday() in days if a <= b or tt >= a else ((now.weekday() - 1) % 7) in days
        return inside and day_ok, f"it is {now:%a %H:%M}"
    if t == "if.state":
        th = _thing(c.get("thing")) or _thing(ctx.get("thing"))
        if not th:
            return False, "the device is gone"
        prop = c.get("prop") or "state"
        cur = (th.state or {}).get(prop)
        from ..catalog import say
        return test(c.get("op") or "is", cur, c.get("value"), prop), f"{th.name} {prop} is {say(prop, cur)}"
    if t == "if.presence":
        from ..models import Person
        here = Person.objects.filter(active=True, present=True)
        who = c.get("who") or "anyone"
        if who == "person":
            p = Person.objects.filter(pk=c.get("person")).first()
            return bool(p and p.present), f"{p.name if p else '?'} is {'in' if p and p.present else 'out'}"
        n = here.count()
        return (n == 0) if who == "nobody" else (n > 0), f"{n} people in"
    if t == "if.dark":
        from .rules import is_dark
        d = is_dark()
        return d, "it is dark" if d else "it is daylight"
    raise ActionError(f"unknown condition {t}")


# ------------------------------------------------------------------ THEN
def targets(sel, ctx):
    """The devices an action switches: one chosen device; "trigger" (the one that started the flow);
    "kind:access" (every device of that kind); "area:light" (devices of that kind in the trigger's area)."""
    from ..models import Thing
    sel = str(sel or "")
    if not sel:
        return []
    if sel == "trigger":
        t = _thing(ctx.get("thing"))
        return [t] if t else []
    if sel.startswith("kind:"):
        return list(Thing.objects.filter(enabled=True, kind=sel[5:]))
    if sel.startswith("area:"):
        area = ctx.get("area") or ""
        q = Thing.objects.filter(enabled=True, kind=sel[5:])
        return list(q.filter(area__iexact=area)) if area else []
    t = _thing(sel)
    return [t] if t else []


def _cameras(c, ctx):
    """The cameras an action is about: chosen ones, else the camera / thing that started the flow."""
    from apps.cctv.models import Camera
    chosen = [str(x) for x in (c.get("cameras") or []) if x and x != "auto"]
    if chosen:
        return list(Camera.objects.filter(pk__in=chosen))
    if ctx.get("camera"):
        return list(Camera.objects.filter(pk=ctx["camera"]))
    th = _thing(ctx.get("thing"))
    if th:
        from .incidents import cameras_for
        return cameras_for(th)
    return []


def perform(t, c, ctx, rule=None, test_run=False):
    if t == "do.show":
        from .incidents import open_incident
        th = _thing(ctx.get("thing"))
        cams = c.get("cameras") or []
        if not [x for x in cams if x and x != "auto"]:
            cams = [ctx["camera"]] if ctx.get("camera") else "auto"
        title = fill(c.get("title") or "{trigger}", dict(ctx, trigger=ctx.get("trigger") or _default_title(ctx)))
        inc = open_incident(("[test] " if test_run else "") + title, detail=fill(c.get("detail") or "", ctx),
                            level=c.get("level") or "critical", thing=th, cameras=cams, rule=rule, source="rule",
                            dedupe=None if test_run else f"rule:{rule.pk if rule else ''}:"
                                                         f"{ctx.get('thing') or ctx.get('camera') or ''}",
                            takeover=bool(c.get("takeover")), sound=c.get("sound", True) is not False,
                            notify=c.get("notify", True) is not False, pictures=c.get("pictures", True) is not False)
        if not inc:
            return "the same incident is already open (cool-down)"
        return f"incident opened with {inc.cameras.count()} camera(s)"
    if t == "do.notify":
        from apps.monitoring.services import notify
        text = fill(c.get("text") or "{trigger}", dict(ctx, trigger=ctx.get("trigger") or _default_title(ctx)))
        notify(c.get("level") or "warning", "iot", ("[test] " if test_run else "") + text[:150], text, dedupe_minutes=0)
        return "message sent"
    if t == "do.thing":
        from ..gateways import command
        things = targets(c.get("thing"), ctx)
        if not things:
            raise ActionError("choose the device to switch")
        cmd = c.get("command") or "on"
        secs = int(c.get("seconds") or 0)
        notes = []
        for th in things[:20]:
            try:
                notes.append(command(th, cmd, c.get("value")) or f"{th.name}: {cmd}")
                if secs and cmd in ("on", "off", "unlock", "lock"):
                    back = {"on": "off", "off": "on", "unlock": "lock", "lock": "unlock"}[cmd]
                    pool.submit(_later, secs, command, th, back, None)
            except Exception as e:
                notes.append(f"{th.name}: {e}")
                if len(things) == 1:
                    raise
        return "; ".join(notes) + (f" (back after {secs} s)" if secs else "")
    if t == "do.camera":
        from apps.cctv import control
        cams = _cameras(c, ctx)
        if not cams:
            raise ActionError("no camera to use")
        op, done = c.get("op") or "siren", []
        secs = int(c.get("seconds") or 30)
        for cam in cams:
            try:
                if op in ("siren", "light"):
                    fn = control.siren if op == "siren" else control.light
                    fn(cam, True)
                    pool.submit(_later, secs, fn, cam, False)
                elif op == "ptz":
                    control.ptz(cam, "goto", preset=c.get("preset") or "1")
                elif op == "bookmark":
                    from apps.cctv import storage
                    from apps.cctv.models import Event
                    e = Event(camera=cam, kind="bookmark", label=fill(c.get("note") or "{trigger}", ctx)[:200],
                              start=timezone.now(), end=timezone.now(), starred=True, storage=storage.for_camera(cam))
                    e.index_text()
                    e.save()
                elif op == "record":
                    from apps.cctv.models import Camera
                    Camera.objects.filter(pk=cam.pk).update(record_mode="continuous")
                    pool.submit(_later, max(60, secs), Camera.objects.filter(pk=cam.pk).update,
                                record_mode=cam.record_mode)
                done.append(cam.name)
            except Exception as e:
                done.append(f"{cam.name} ({e})")
        return f"{op}: " + ", ".join(done)
    if t == "do.arm":
        mode = c.get("mode") or "away"
        arming.set_mode(mode, f"automation: {rule.name if rule else ''}"[:120], c.get("minutes") or None)
        return f"armed {mode}" if mode != "disarmed" else "disarmed"
    if t == "do.webhook":
        url = fill(c.get("url") or "", ctx)
        if not url.startswith(("http://", "https://")):
            raise ActionError("the address must start with http:// or https://")
        method = (c.get("method") or "POST").upper()
        body = fill(c.get("body") or "", ctx)
        headers = {"Content-Type": "application/json"} if body.strip().startswith(("{", "[")) else {}
        r = requests.request(method, url, data=body.encode() if body else None, headers=headers, timeout=10)
        return f"{method} {url} → {r.status_code}"
    if t == "do.ai":
        from apps.cctv.services.vision import ask
        from apps.monitoring.services import notify

        from .incidents import picture
        cams = _cameras(c, ctx)[:3]
        if not cams:
            raise ActionError("no camera to look through")
        q = c.get("question") or ("Look at this security camera picture. In two sentences: who or what is there "
                                  "and what are they doing? Say clearly if anything looks dangerous.")
        lines = []
        for cam in cams:
            img = picture(cam)
            if not img:
                lines.append(f"{cam.name}: no picture")
                continue
            text, _ = ask(img, prompt=q)
            lines.append(f"{cam.name}: {text}")
        msg = "\n".join(lines)
        notify(c.get("level") or "warning", "iot", f"AI looked: {fill(ctx.get('trigger') or '', ctx)}"[:150], msg,
               dedupe_minutes=0)
        return msg[:280]
    if t == "do.report":
        from .attendance import send_report
        return send_report()
    raise ActionError(f"unknown action {t}")


def _later(secs, fn, *a, **kw):
    if pool.SYNC:                    # tests: the undo is not waited for
        return
    time.sleep(min(int(secs), 900))
    try:
        fn(*a, **kw)
    except Exception as e:
        log.info("undo after %s s: %s", secs, e)


def _default_title(ctx):
    if ctx.get("thing_name"):
        return f"{ctx['thing_name']}: {ctx.get('value', '')}"
    if ctx.get("camera_name"):
        return f"{ctx['camera_name']}: {ctx.get('what', 'event')}"
    if ctx.get("person"):
        return f"{ctx['person']}: {ctx.get('event') or ctx.get('direction') or ''}"
    return ctx.get("alert") or ctx.get("button") or "Automation"
