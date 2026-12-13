"""Time attendance: punches from fingerprint / face / card terminals (ZKTeco push, Hikvision, Dahua), from a phone that
joins the office Wi-Fi, or entered by hand — each with a picture from the camera that watches the terminal.

The day sheet works out, per person, the first in and last out, hours worked, minutes late against their shift, and
who is absent.  Automations can start on a punch (late, refused, unknown finger), on arrivals and departures, and the
report can be sent every morning."""
import csv
import datetime
import io
import logging

from django.db.models import Q
from django.utils import timezone

from . import pool

log = logging.getLogger("ehs.iot")
IN_DIRS = ("in", "break_in", "ot_in")


def default_shift():
    from ..models import Shift
    return Shift.objects.filter(is_default=True).first() or Shift.objects.first()


def person_for(pin="", card=""):
    from ..models import Person
    q = Q()
    if pin:
        q |= Q(pin=str(pin).strip())
    if card:
        q |= Q(card=str(card).strip())
    return Person.objects.filter(q, active=True).first() if q else None


def _day_bounds(day):
    tz = timezone.get_current_timezone()
    a = datetime.datetime.combine(day, datetime.time.min, tz)
    return a, a + datetime.timedelta(days=1)


def record_punch(*, pin="", card="", at=None, thing=None, method="other", direction="auto", granted=True, raw="",
                 name="", by="", photo=True):
    """Keep one punch (unless the same person punched moments ago).  Returns the punch or None."""
    from ..models import IotSettings, Punch
    cfg = IotSettings.get()
    at = at or timezone.now()
    person = person_for(pin, card)
    if person is None and name and pin:
        from ..models import Person
        person = Person.objects.filter(name__iexact=name.strip(), pin="").first()
        if person:                                         # a name known from the terminal, no ID yet
            Person.objects.filter(pk=person.pk).update(pin=str(pin))
    gap = datetime.timedelta(seconds=max(0, cfg.min_punch_gap))
    near = Punch.objects.filter(at__gte=at - gap, at__lte=at + gap, granted=granted)
    near = near.filter(person=person) if person else near.filter(pin=str(pin), person=None)
    if near.exists():
        return None
    a, b = _day_bounds(timezone.localtime(at).date())
    today = Punch.objects.filter(person=person, at__gte=a, at__lt=at, granted=True) if person else Punch.objects.none()
    first = not today.exists()
    if direction in ("auto", "", None):
        last = today.order_by("-at").first()
        direction = "out" if last and last.direction in IN_DIRS else "in"
    p = Punch.objects.create(person=person, pin=str(pin or (person.pin if person else ""))[:24], thing=thing, at=at,
                             direction=direction, method=method, granted=granted, raw=raw[:300], by=by[:120],
                             note="" if person else (f"Unknown: {name}" if name else "Unknown user"))
    late = 0
    if person and granted and first and direction in IN_DIRS:
        late = minutes_late(person, at)
    ctx = {"person": person.name if person else (name or f"Unknown #{pin}"), "person_id": str(person.pk) if person else "",
           "pin": str(pin), "direction": "first" if first and direction in IN_DIRS else direction,
           "method": p.get_method_display(), "granted": granted, "late": late,
           "late_minutes": late, "thing": str(thing.pk) if thing else "", "thing_name": thing.name if thing else "",
           "area": thing.area if thing else "", "punch": str(p.pk), "vip": bool(person and person.vip),
           "value": ("in" if direction in IN_DIRS else "out") if granted else "refused",
           "trigger": f"{person.name if person else (name or 'Unknown #' + str(pin))} "
                      f"{'punched ' + ('in' if direction in IN_DIRS else 'out') if granted else 'was refused'}"
                      f"{f' ({late} min late)' if late else ''}"}
    if abs((timezone.now() - at).total_seconds()) > 600:
        return p                                           # an old record a machine sent late: kept, nothing more
    if photo and cfg.punch_photo and thing is not None:
        pool.submit(take_photo, str(p.pk))
    try:
        from . import rules
        rules.dispatch({"type": "punch", "ctx": ctx})
    except Exception:
        log.exception("punch automations")
    return p


def take_photo(punch_id):
    from apps.core.modules import is_enabled

    from ..models import Incident, Punch
    from .incidents import cameras_for, mark_cctv
    if not is_enabled("cctv"):
        return
    p = Punch.objects.select_related("person", "thing").get(pk=punch_id)
    cams = cameras_for(p.thing, limit=1) if p.thing else []
    if not cams:
        return
    fake = Incident(title=f"Punch: {p.person or 'Unknown #' + p.pin} ({p.get_direction_display()})",
                    detail=p.get_method_display())
    fake.pk = p.pk
    eid, _ = mark_cctv(cams[0], fake, as_alarm=not p.granted, kind="bookmark")
    Punch.objects.filter(pk=p.pk).update(camera=cams[0], cctv_event=eid or "")


def minutes_late(person, at):
    sh = person.shift or default_shift()
    if not sh:
        return 0
    local = timezone.localtime(at)
    if local.weekday() not in sh.workdays():
        return 0
    start = datetime.datetime.combine(local.date(), sh.start, local.tzinfo)
    late = (local - start).total_seconds() / 60
    return int(late) if late > sh.grace_minutes else 0


# ------------------------------------------------------------------ the day sheet
def day_sheet(day=None, department=""):
    from ..models import Person, Punch
    day = day or timezone.localdate()
    a, b = _day_bounds(day)
    people = Person.objects.filter(active=True).select_related("shift")
    if department:
        people = people.filter(department=department)
    punches = {}
    for p in Punch.objects.filter(at__gte=a, at__lt=b, granted=True, person__isnull=False).order_by("at"):
        punches.setdefault(p.person_id, []).append(p)
    rows = []
    now = timezone.now()
    ds = default_shift()
    for person in people:
        ps = punches.get(person.pk, [])
        sh = person.shift or ds
        workday = bool(sh and day.weekday() in sh.workdays())
        first = next((p for p in ps if p.direction in IN_DIRS), ps[0] if ps else None)
        last_out = next((p for p in reversed(ps) if p.direction not in IN_DIRS), None)
        worked = 0
        cur = None
        for p in ps:                                       # pairs of in → out
            if p.direction in IN_DIRS:
                cur = cur or p.at
            elif cur:
                worked += (p.at - cur).total_seconds()
                cur = None
        if cur and day == timezone.localdate():
            worked += max(0, (now - cur).total_seconds())   # still in
        late = minutes_late(person, first.at) if first and workday else 0
        if ps:
            status = "late" if late else "present"
        elif not workday:
            status = "off"
        else:
            start = datetime.datetime.combine(day, sh.start, timezone.get_current_timezone()) if sh else None
            status = "absent" if (day < timezone.localdate() or (start and now > start + datetime.timedelta(
                minutes=sh.grace_minutes))) else "expected"
        rows.append({"person": person, "shift": sh, "first_in": first.at if first else None,
                     "last_out": last_out.at if last_out and (not first or last_out.at > first.at) else None,
                     "hours": round(max(0, worked) / 3600, 2), "late": late, "status": status, "punches": ps,
                     "in_now": bool(cur) or person.present})
    order = {"late": 0, "absent": 1, "expected": 2, "present": 3, "off": 4}
    rows.sort(key=lambda r: (order[r["status"]], r["person"].name.lower()))
    return rows


def summary(rows):
    out = {"people": len(rows)}
    for k in ("present", "late", "absent", "expected", "off"):
        out[k] = sum(1 for r in rows if r["status"] == k)
    out["in_now"] = sum(1 for r in rows if r["in_now"])
    return out


def report_text(day=None):
    day = day or timezone.localdate()
    rows = day_sheet(day)
    s = summary(rows)
    lines = [f"📋 Attendance {day:%a %d %b %Y}",
             f"✅ {s['present'] + s['late']} in · ⏰ {s['late']} late · ❌ {s['absent']} absent · {s['expected']} not yet"]
    late = [r for r in rows if r["status"] == "late"]
    if late:
        lines.append("Late: " + ", ".join(f"{r['person'].name} ({r['late']} min)" for r in late[:30]))
    absent = [r for r in rows if r["status"] == "absent"]
    if absent:
        lines.append("Absent: " + ", ".join(r["person"].name for r in absent[:40]))
    return "\n".join(lines)


def send_report(day=None):
    from apps.monitoring.services import notify
    text = report_text(day)
    notify("info", "iot", text.splitlines()[0], text, dedupe_minutes=0)
    return "report sent"


def month_csv(year, month):
    """One line per person and day: first in, last out, hours, late minutes, status."""
    first = datetime.date(year, month, 1)
    nxt = (first + datetime.timedelta(days=32)).replace(day=1)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "staff_no", "name", "department", "status", "first_in", "last_out", "hours", "late_minutes"])
    d = first
    while d < nxt and d <= timezone.localdate():
        for r in day_sheet(d):
            p = r["person"]
            w.writerow([d.isoformat(), p.code, p.name, p.department, r["status"],
                        timezone.localtime(r["first_in"]).strftime("%H:%M") if r["first_in"] else "",
                        timezone.localtime(r["last_out"]).strftime("%H:%M") if r["last_out"] else "",
                        r["hours"], r["late"]])
        d += datetime.timedelta(days=1)
    return buf.getvalue()


# ------------------------------------------------------------------ Wi-Fi presence
def live(n):
    """A neighbour that answered lately (REACHABLE, DELAY, PROBE).  STALE is not enough: the kernel keeps a stale
    entry for a phone that left long ago when nobody talks to it."""
    st = n.get("state") or ["REACHABLE"]
    st = set(st if isinstance(st, list) else [st])
    return bool(st & {"REACHABLE", "DELAY", "PROBE", "PERMANENT"})


def presence_tick(neighbours=None):
    """Each minute: whose phone is on the network.  Arrivals and departures start automations (first in, last out)
    and — for people who have no terminal punch today — count as punches ("Phone on the Wi-Fi")."""
    from ..models import IotSettings, Person, Punch
    cfg = IotSettings.get()
    if not cfg.presence:
        return {"off": True}
    if neighbours is None:
        from apps.cctv.discovery import neighbours as nb
        neighbours = nb()
    seen = {(n.get("mac") or "").lower() for n in neighbours if n.get("mac") and live(n)}
    now = timezone.now()
    away = datetime.timedelta(minutes=max(3, cfg.presence_away_minutes))
    before = Person.objects.filter(active=True, present=True).count()
    events = []
    for p in Person.objects.filter(active=True).exclude(phones=""):
        macs = set(p.macs())
        if not macs:
            continue
        if macs & seen:
            Person.objects.filter(pk=p.pk).update(last_seen=now)
            if not p.present:
                Person.objects.filter(pk=p.pk).update(present=True, present_since=now)
                events.append((p, "arrived"))
        elif p.present and (not p.last_seen or now - p.last_seen > away):
            Person.objects.filter(pk=p.pk).update(present=False, present_since=now)
            events.append((p, "left"))
    after = Person.objects.filter(active=True, present=True).count()
    a, b = _day_bounds(timezone.localdate())
    from . import rules
    for p, ev in events:
        # a departure belongs to the shift it ends: someone in at 21:30 and out at 00:30 still gets the "out"
        start = min(a, now - datetime.timedelta(hours=18)) if ev == "left" else a
        today = Punch.objects.filter(person=p, at__gte=start, at__lt=b, granted=True)
        wifi_only = not today.exclude(method="wifi").exists()
        if wifi_only:
            if ev == "arrived":
                record_punch(pin=p.pin, at=now, method="wifi", direction="in", photo=False) if p.pin else \
                    Punch.objects.create(person=p, at=now, direction="in", method="wifi")
            elif today.exists():
                at = p.last_seen or now
                if p.pin:
                    record_punch(pin=p.pin, at=at, method="wifi", direction="out", photo=False)
                else:
                    Punch.objects.create(person=p, at=at, direction="out", method="wifi")
        kind = ev
        if ev == "arrived" and before == 0:
            kind = "first_in"
        elif ev == "left" and after == 0 and p == events[-1][0]:
            kind = "last_out"
        rules.dispatch({"type": "presence", "ctx": {"person": p.name, "person_id": str(p.pk), "event": kind,
                                                    "vip": p.vip, "trigger": f"{p.name} {ev.replace('_', ' ')}",
                                                    "value": ev}})
        if p.vip:
            from apps.monitoring.services import notify
            notify("info", "iot", f"{p.name} {'arrived' if ev == 'arrived' else 'left'}", "", dedupe_minutes=5)
    return {"present": after, "events": [(p.name, e) for p, e in events]}


# ------------------------------------------------------------------ terminals
def zk_user_command(person):
    name = (person.name or "")[:24].replace("\t", " ")
    card = person.card or ""
    return f"DATA UPDATE USERINFO PIN={person.pin}\tName={name}\tPri=0\tPasswd=\tCard={card}\tGrp=1\tTZ=0000000100000000"


def sync_people(thing=None, people=None):
    """Send the staff list to the ZKTeco terminals (they pick the commands up within seconds)."""
    from ..models import Person, TerminalCommand, Thing
    terminals = [thing] if thing else list(Thing.objects.filter(kind="attendance", enabled=True,
                                                                gateway__kind__in=("zkteco", "zklan")))
    people = people or list(Person.objects.filter(active=True).exclude(pin=""))
    n = 0
    for t in terminals:
        lan = t.gateway and t.gateway.kind == "zklan"
        for p in people:
            cmd = f"USER {p.pin}\t{p.name[:24]}\t{p.card or ''}" if lan else zk_user_command(p)
            TerminalCommand.objects.create(thing=t, command=cmd)
            n += 1
    return n
