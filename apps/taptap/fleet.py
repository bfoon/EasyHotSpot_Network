"""
TapTap fleet: every EasyHotSpot box on TapTap's map — and "Ask TapTap support" from any box.

Every 10 minutes the box checks in with TapTap (POST {base}/api/fleet/v1/checkin), whether or not it is connected to a
TapTap account:

* who it is: its appliance id (EHS-XXXX-…), name, host name;
* that it works: uptime, load, memory, disk, its internet links up or down, how many customers are online (a number —
  never who they are, what they visit or any voucher code);
* whether it is up to date: the commit it runs, the newest version it knows, and its updater's state.

TapTap puts the box on a map from the internet address the check-in arrives from (city level), so support sees every
working box, where it is, and which ones are behind or failed an update.

The same check-in carries help requests and their conversation, both ways: a request written on the box reaches TapTap
support at once (or at the first check-in that gets through), and support's answers come back in the reply. Every
piece is acknowledged, so a line that drops loses nothing.

Every check-in is signed with the box's own Ed25519 key (made on first use, kept encrypted): TapTap pins the key to
the appliance id, so nobody else can speak for this box. A box connected to a TapTap account also sends its Link token.

An administrator can switch the regular check-in off (TapTap Network page). Help requests are still sent — asking
for help is always explicit — but the box then sends nothing else and TapTap keeps it off the map.
"""
import datetime
import hashlib
import json
import logging
import platform
import random
import shutil
import time
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .models import FleetCheckin, SupportMessage, SupportRequest, TapTapLink

log = logging.getLogger("ehs.taptap.fleet")
PATH = "/api/fleet/v1/checkin"
EVERY = 600                      # seconds between regular check-ins (TapTap may ask for more or less)
EVERY_MIN, EVERY_MAX = 45, 3600
RETRY_MAX = 600                  # a failed or refused check-in is tried again within this many seconds
DOH = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve", "https://9.9.9.9:5053/dns-query")
LOCK = "taptap:fleet:running"
SEND_AT_ONCE = 20                # help requests / messages per check-in


class FleetError(Exception):
    pass


# ---------------------------------------------------------------- identity
def state():
    return FleetCheckin.get()


def keys(fc=None):
    """(private hex, public hex) — made once, on first use."""
    from apps.social.crypto import new_keys
    fc = fc or state()
    if fc.key and fc.pub:
        return fc.key, fc.pub
    priv, pub, _, _ = new_keys()
    fc.key, fc.pub = priv, pub
    fc.save(update_fields=["key_enc", "pub", "updated"])
    return priv, pub


def appliance_id():
    from .link import appliance_id as aid
    return aid()


def base_url():
    """The TapTap server the box is linked to — or TapTap's own when it is not linked."""
    link = TapTapLink.get()
    return (link.base_url or "https://taptapnetwork.com").rstrip("/")


# ---------------------------------------------------------------- what the box says
def update_report():
    """Where the box stands with updates (apps/updates): what it runs, what is newest, what the updater is doing."""
    from apps.updates import services as U
    from apps.updates.models import Release, UpdateSettings
    s = UpdateSettings.get()
    cur = U.installed()
    st = U.updater_status()
    sha = cur.get("sha") or ""
    rel = Release.objects.exclude(status__in=["superseded", "skipped"]).order_by("-created").first()
    busy = st.get("state") in ("running", "rebooting")
    if busy and st.get("action") in ("install", "rollback", "verify"):
        state_ = "installing"
    elif busy and st.get("action") == "stage":
        state_ = "downloading"
    elif rel and rel.sha != sha:
        state_ = {"available": "available", "staging": "downloading", "staged": "ready", "installing": "installing",
                  "failed": "failed", "rolled_back": "failed"}.get(rel.status, "available")
    elif s.last_error and (not rel or rel.sha != sha):
        state_ = "error"
    elif s.last_check:
        state_ = "current"
    else:
        state_ = "unknown"
    if s.mode == "off" and state_ in ("current", "unknown", "error"):
        state_ = "off"                           # a box with updates off that knows of a new one stays "available"
    out = {"state": state_, "commit": sha, "version": getattr(settings, "VERSION", ""), "mode": s.mode,
           "checked": s.last_check.isoformat() if s.last_check else "",
           "installed_at": str(cur.get("installed_at") or "")[:32],
           "error": U.update_source.redact(s.last_error)[:200] if s.last_error else "",
           "hold_until": s.hold_until.isoformat() if s.hold_until and s.hold_until > timezone.now() else ""}
    from apps.updates.models import UpdateRun
    last = UpdateRun.objects.filter(action="install").exclude(to_sha="").order_by("-started").first()
    if last is not None:                      # how the last install went: TapTap pauses a rollout that fails
        out["last"] = {"action": "install", "sha": last.to_sha, "state": last.status,
                       "error": U.update_source.redact(last.error or "")[:200],
                       "at": (last.finished or last.started).isoformat() if (last.finished or last.started) else ""}
    if rel and rel.sha != sha:
        out.update({"newest": rel.sha, "newest_title": rel.title[:120], "urgency": rel.urgency,
                    "newest_status": rel.status, "error": (U.update_source.redact(rel.error)[:200] or out["error"])
                    if rel.status in ("failed", "rolled_back") else out["error"],
                    "scheduled_for": rel.scheduled_for.isoformat() if rel.scheduled_for else ""})
    return out


def _wans():
    try:
        from apps.network.models import WanLink
        return [{"name": w.name, "up": bool(w.is_up)} for w in WanLink.objects.filter(enabled=True).order_by("name")[:12]]
    except Exception:
        return []


def _sessions():
    try:
        from apps.hotspot.models import Session
        return Session.objects.filter(status="active").count()
    except Exception:
        return 0


def box_report():
    """That the box works — numbers only, nothing about any customer."""
    import psutil
    from apps.core.models import ApplianceSettings
    a = ApplianceSettings.get()
    link = TapTapLink.get()
    try:
        disk = shutil.disk_usage("/")
        disk_pct = round(100 * disk.used / disk.total) if disk.total else None
    except OSError:
        disk_pct = None
    return {
        "name": (link.router_name or a.business_name or a.hostname)[:120], "hostname": a.hostname[:63],
        "business": a.business_name[:120], "version": getattr(settings, "VERSION", ""),
        "uptime": int(time.time() - psutil.boot_time()), "load": int(psutil.cpu_percent(0.2)),
        "mem": int(psutil.virtual_memory().percent), "disk": disk_pct, "sessions": _sessions(), "wans": _wans(),
        "linked": bool(link.enabled and link.token), "link_ok": bool(link.enabled and link.last_poll_ok),
        "tz": settings.TIME_ZONE, "os": platform.platform(terse=True)[:60],
    }


def health():
    """The health report a help request carries (the person asking can leave it out)."""
    from apps.monitoring.models import Alert
    rep = {"box": box_report(), "updates": update_report(), "at": timezone.now().isoformat()}
    rep["alerts"] = [{"level": x.level, "title": x.title[:160], "at": x.created.isoformat()}
                     for x in Alert.objects.filter(acknowledged=False).order_by("-created")[:8]]
    link = TapTapLink.get()
    rep["taptap"] = {"enabled": link.enabled, "mode": link.mode, "last_ok": link.last_poll_ok,
                     "last_at": link.last_poll_at.isoformat() if link.last_poll_at else "",
                     "error": (link.last_error or "")[:200]}
    return rep


# ---------------------------------------------------------------- help requests (the box's side)
def ask(message, user=None, category="other", urgent=False, name="", phone="", email="", page="", with_health=True):
    """A new help request: kept here, sent at once if TapTap can be reached (else at the next check-in)."""
    message = (message or "").strip()
    if len(message) < 5:
        raise FleetError("Tell TapTap support what is wrong (a sentence or two).")
    if category not in dict(SupportRequest.CATEGORIES):
        category = "other"
    who = (user.get_full_name() or user.username) if user and user.is_authenticated else ""
    req = SupportRequest.objects.create(
        category=category, urgent=bool(urgent), message=message[:4000], contact_name=(name or who)[:120],
        contact_phone=(phone or "")[:40], contact_email=(email or getattr(user, "email", "") or "")[:254],
        page=(page or "")[:300], health=health() if with_health else {}, by=user if user and user.is_authenticated else None,
        by_name=who[:150])
    SupportMessage.objects.create(request=req, from_support=False, author=req.contact_name or who, body=req.message,
                                  sent=False)
    return req


def reply(req, body, user=None):
    body = (body or "").strip()
    if not body:
        raise FleetError("Type your answer first.")
    who = (user.get_full_name() or user.username) if user and user.is_authenticated else req.contact_name
    m = SupportMessage.objects.create(request=req, from_support=False, author=who[:120], body=body[:4000], sent=False)
    SupportRequest.objects.filter(pk=req.pk).update(status="sent" if req.status != "queued" else "queued",
                                                    synced=False, unread=False, solved_at=None, updated=timezone.now())
    return m


def solve(req, solved=True):
    SupportRequest.objects.filter(pk=req.pk).update(status="solved" if solved else ("sent" if req.ref else "queued"),
                                                    solved_at=timezone.now() if solved else None, synced=False,
                                                    unread=False, updated=timezone.now())


def unread():
    return SupportRequest.objects.filter(unread=True).count()


def _outbox():
    """Help requests TapTap does not have as they are now, and messages from the box it has not got yet."""
    reqs = list(SupportRequest.objects.filter(synced=False).order_by("created")[:SEND_AT_ONCE])
    help_, meta = [], {"first": {}, "ver": {}}
    for r in reqs:
        first = r.messages.filter(from_support=False).order_by("at").first()
        help_.append({"id": str(r.pk), "category": r.category, "urgent": r.urgent, "message": r.message,
                      "contact": {"name": r.contact_name, "phone": r.contact_phone, "email": r.contact_email},
                      "page": r.page, "health": r.health, "by": r.by_name, "at": r.created.isoformat(),
                      "status": "solved" if r.status == "solved" else "open"})
        meta["ver"][str(r.pk)] = r.updated
        if first and not first.sent:
            meta["first"][str(r.pk)] = first.pk           # the request's own text: it travels with the request
    skip = set(meta["first"].values())
    msgs = [{"id": str(m.pk), "req": str(m.request_id), "body": m.body, "by": m.author, "at": m.at.isoformat()}
            for m in SupportMessage.objects.filter(from_support=False, sent=False).order_by("at")[:SEND_AT_ONCE]
            if m.pk not in skip]
    return help_, msgs, meta


def _absorb(answer, meta):
    """TapTap's answer: what it has now, and what support wrote back.  Returns the ids of support's messages."""
    acked = answer.get("acked") or {}
    ok_reqs = {str(x) for x in (acked.get("help") or [])}
    ok_msgs = [str(x) for x in (acked.get("msgs") or [])]
    now = timezone.now()
    news, got = [], []
    with transaction.atomic():
        for rid in ok_reqs & set(meta["ver"]):
            # changed on the box while this check-in was on its way (solved, reopened): send it again next time
            n = SupportRequest.objects.filter(pk__in=_uuids([rid]), updated=meta["ver"][rid]).update(synced=True)
            if n:
                SupportRequest.objects.filter(pk__in=_uuids([rid]), status="queued").update(status="sent", sent_at=now)
            if rid in meta["first"]:
                SupportMessage.objects.filter(pk=meta["first"][rid]).update(sent=True)
        SupportMessage.objects.filter(pk__in=_uuids(ok_msgs), from_support=False).update(sent=True)
        for h in answer.get("help") or []:
            if not isinstance(h, dict):
                continue
            r = SupportRequest.objects.filter(pk__in=_uuids([str(h.get("id", ""))])).first()
            if not r:
                continue
            fields = set()
            if h.get("ref") and r.ref != str(h["ref"])[:16]:
                r.ref = str(h["ref"])[:16]
                fields.add("ref")
            new = 0
            for m in h.get("messages") or []:
                try:
                    mid = int(m.get("id"))
                except (TypeError, ValueError, AttributeError):
                    continue
                got.append(mid)
                _, made = SupportMessage.objects.get_or_create(
                    request=r, remote_id=mid, defaults={"from_support": True, "sent": True,
                                                        "author": str(m.get("by") or "TapTap support")[:120],
                                                        "body": str(m.get("body") or "")[:4000]})
                if made:
                    new += 1
                    news.append((r, str(m.get("body") or "")))
            if str(h.get("status") or "") == "solved" and r.status != "solved" and not new and r.synced:
                r.status, r.solved_at = "solved", now                         # support closed it
                fields |= {"status", "solved_at"}
            elif new:
                if r.status != "solved":
                    r.status, r.answered_at = "answered", now
                    fields |= {"status", "answered_at"}
                r.unread = True
                fields.add("unread")
            if fields:
                r.save(update_fields=sorted(fields) + ["updated"])
    for r, body in news:
        try:
            from apps.monitoring.services import notify
            notify("info", "support", f"TapTap support answered {r.ref or 'your help request'}", body[:500],
                   dedupe_minutes=0)
        except Exception:
            log.debug("support notify", exc_info=True)
    return got


def _uuids(values):
    import uuid
    out = []
    for v in values:
        try:
            out.append(uuid.UUID(str(v)))
        except (ValueError, TypeError):
            continue
    return out


# ---------------------------------------------------------------- the check-in
def payload(fc=None):
    fc = fc or state()
    _, pub = keys(fc)
    help_, msgs, meta = _outbox()
    body = {"v": 1, "aid": appliance_id(), "pub": pub, "ts": int(time.time()) + fc.clock_offset,
            "help": help_, "msgs": msgs, "got": cache.get("taptap:fleet:got") or []}
    from . import license as L
    body["orders"] = L.outbox()                  # always: ordering is explicit, like asking for help
    if fc.enabled:
        body["box"], body["upd"] = box_report(), update_report()
        body["mods"] = modules_report()
        try:                                     # the hotspot in numbers, and the routers it is the brain for
            from .boxdata import brains_report, hotspot_report
            body["data"], body["brains"] = hotspot_report(), brains_report()
        except Exception:                        # noqa: BLE001 — never stops the check-in
            log.warning("fleet check-in: hotspot report", exc_info=True)
        try:                                     # the answers to TapTap's changes it handed to the box
            from .handoff import report
            body["handoffs"] = meta["handoffs"] = report()
        except Exception:                        # noqa: BLE001
            log.warning("fleet check-in: handoff answers", exc_info=True)
        try:                                     # deleted on the box: TapTap deletes it too
            from .deletions import report as deletes
            body["deletes"] = deletes()
        except Exception:                        # noqa: BLE001
            log.warning("fleet check-in: deletions", exc_info=True)
        body["incidents"], meta["incidents"] = incidents_report()
        pkg = packages_report()
        if pkg:
            body["pkg"] = pkg                    # what would not install, and how TapTap's hotfixes went
            meta["hotfixes"] = list((pkg.get("hotfixes") or {}).keys())
    else:
        body["private"] = True
    return body, meta


def incidents_report():
    """What the web guardian met (agent/webguard.py): open ones, and those TapTap has not heard of yet (14 days).
    → (the report, their ids)."""
    try:
        from agent.client import call
        st = call("web_status", timeout=5) or {}
    except Exception:                                # noqa: BLE001 — the agent restarting: next time
        return [], []
    cutoff = time.time() - 14 * 86400
    rows = [i for i in st.get("incidents") or [] if isinstance(i, dict) and i.get("started", 0) > cutoff
            and (not i.get("reported") or i.get("state") == "open")][-10:]
    out = []
    for i in rows:
        out.append({"id": str(i.get("id", ""))[:40], "kind": "web", "state": str(i.get("state", ""))[:10],
                    "title": str(i.get("title", ""))[:200], "cause": str(i.get("cause", ""))[:300],
                    "started": int(i.get("started") or 0), "ended": int(i.get("ended") or 0) or None,
                    "stuck": bool(i.get("stuck")), "log": str(i.get("log", ""))[-1500:],
                    "steps": [{"at": int(x.get("at") or 0), "what": str(x.get("what", ""))[:200],
                               "ok": bool(x.get("ok"))} for x in (i.get("steps") or [])[-12:] if isinstance(x, dict)]})
    ids = [r["id"] for r in out]
    hw = hardware_report() + net_report()
    return out + hw, ids + [h["id"] for h in hw]


PKG_REPORT = "/var/lib/easyhotspot/pkg-report.json"
NET_EVENTS = "/var/lib/easyhotspot/netguard-events.jsonl"
NET_SENT = "taptap:fleet:net-sent"


def packages_report():
    """The package engine's report (packaging/ehs-pkg.py): only the trouble — packages that failed, are building or
    came another way — the repository changes it made, and the hotfixes TapTap has not heard the end of. {} when all
    is well and nothing is waiting."""
    try:
        with open(PKG_REPORT) as f:
            r = json.load(f)
    except (OSError, ValueError):
        return {}
    pk = {}
    for name, e in (r.get("packages") or {}).items():
        if isinstance(e, dict):
            pk[str(name)[:80]] = {k: str(v)[:600] if k == "detail" else v for k, v in e.items()
                                  if k in ("state", "tier", "reason", "detail", "via", "tries", "module", "recipe", "at")}
    hf = {str(k)[:40]: {x: y for x, y in v.items() if x != "reported"}
          for k, v in (r.get("hotfixes") or {}).items() if isinstance(v, dict) and not v.get("reported")}
    if not pk and not hf:
        return {}
    repos = r.get("repos") or {}
    return {"v": 1, "at": r.get("at", ""), "run": r.get("run", ""), "os": r.get("os") or {}, "packages": pk,
            "failed": r.get("failed") or [], "core_failed": r.get("core_failed") or [],
            "building": r.get("building") or [], "hotfixes": hf,
            "repos": {"changes": (repos.get("changes") or [])[-10:], "disabled": (repos.get("disabled") or [])[-10:],
                      "errors": (repos.get("errors") or [])[-5:]}}


def net_report():
    """What Net Guard went through (packaging/ehs-netguard.py) that TapTap has not heard: internet lost and how it
    came back, services it had to start. Sent like the health watch's freezes (kind "hardware", hw "net")."""
    sent = set(cache.get(NET_SENT) or [])
    cutoff = time.time() - 14 * 86400
    out = []
    try:
        lines = open(NET_EVENTS).read().splitlines()[-200:]
    except OSError:
        return []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        eid = str(e.get("id", ""))[:40]
        if not eid or eid in sent or (e.get("at") or 0) < cutoff or e.get("severity") == "info" and \
                "internet back" not in str(e.get("title", "")):
            continue
        out.append({"id": eid, "kind": "hardware", "state": "fixed", "title": str(e.get("title", ""))[:200],
                    "cause": str(e.get("advice", ""))[:300], "started": int(e.get("at") or 0),
                    "ended": int(e.get("at") or 0), "stuck": e.get("severity") == "critical", "log": "",
                    "steps": [], "hw": "net"})
    return out[-15:]


HW_KINDS = {"lockup", "stall", "io", "disk", "oom", "sleep", "protect", "power", "heat"}
HW_SENT = "taptap:fleet:hw-sent"


def hardware_report():
    """Freezes and the like the box's health watch saw (14 days) that TapTap has not heard of: the processor locked
    up, the box stood still, the disk stopped answering, memory ran out, freeze protections switched on."""
    try:
        from agent.client import call
        events = (call("health", history=False, timeout=8) or {}).get("events") or []
    except Exception:                                # noqa: BLE001
        return []
    sent = set(cache.get(HW_SENT) or [])
    cutoff = time.time() - 14 * 86400
    out = []
    for e in events:
        if not isinstance(e, dict) or e.get("kind") not in HW_KINDS or (e.get("at") or 0) < cutoff:
            continue
        if e.get("kind") == "stall" and e.get("severity") != "critical":
            continue                                 # a few seconds' stand-still: not worth TapTap's time
        eid = f"hw-{e.get('id', '')}"[:40]
        if eid in sent:
            continue
        out.append({"id": eid, "kind": "hardware", "state": "fixed", "title": str(e.get("title", ""))[:200],
                    "cause": str(e.get("advice", ""))[:300], "started": int(e.get("at") or 0),
                    "ended": int(e.get("at") or 0), "stuck": False, "log": str(e.get("line") or "")[-600:],
                    "steps": [], "hw": e.get("kind")})
    return out[-15:]


def unreported_incidents():
    try:
        from agent.client import call
        return any(not i.get("reported") for i in (call("web_status", timeout=5) or {}).get("incidents") or [])
    except Exception:                                # noqa: BLE001
        return False


def modules_report():
    """Which modules this box has and which its owner switched on (TapTap's catalogue fills itself from these)."""
    from apps.core.modules import MODULES, wanted_keys
    on = wanted_keys()
    return [{"key": m["key"], "label": m["label"], "icon": m["icon"], "desc": m["desc"][:600], "on": m["key"] in on}
            for m in MODULES]


def sign(raw, fc=None):
    from apps.social.crypto import sign as ed_sign
    priv, _ = keys(fc)
    return ed_sign(priv, hashlib.sha256(raw).digest())


def due(fc=None, now=None):
    """A regular check-in is due, or something waits to be sent."""
    fc = fc or state()
    now = now or timezone.now()
    from .models import ModuleOrder
    waiting = SupportRequest.objects.filter(synced=False).exists() or \
        SupportMessage.objects.filter(from_support=False, sent=False).exists() or \
        ModuleOrder.objects.filter(synced=False).exclude(status="cancelled", ref="").exists()
    if waiting and (not fc.last_at or now - fc.last_at >= datetime.timedelta(seconds=30)):
        return True
    if fc.enabled and (not fc.last_at or now - fc.last_at >= datetime.timedelta(seconds=60)) \
            and unreported_incidents():          # the admin pages failed or came back: TapTap hears it soon
        return True
    # the check-in switched off still says "alive" (private: no details, never on the map) — TapTap lists every
    # working box, whatever its owner chose about the details
    return not fc.next_at or now >= fc.next_at


def checkin(force=False, _retry=True, timeout=20):
    """One check-in. Returns TapTap's answer (dict) or None when nothing was due / another one is running.
    `timeout`: shorter when someone waits on a page for it."""
    fc = state()
    if not force and not due(fc):
        return None
    if not cache.add(LOCK, 1, timeout=120):
        return None
    try:
        return _checkin(fc, _retry, timeout)
    finally:
        cache.delete(LOCK)


def _checkin(fc, retry, timeout=20):
    try:
        body, meta = payload(fc)
    except Exception as e:                       # e.g. the root agent is restarting (appliance id): try again later
        log.warning("fleet check-in: could not prepare it", exc_info=True)
        return _failed(fc, timezone.now(), f"The box could not prepare its check-in: {e.__class__.__name__}", wait=120)
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "X-EHS-Signature": sign(raw, fc),
               "User-Agent": f"EasyHotSpot/{getattr(settings, 'VERSION', '')} (fleet)"}
    link = TapTapLink.get()
    if link.enabled and link.token:
        headers["Authorization"] = f"Bearer {link.token}"
    now = timezone.now()
    try:
        try:
            r = requests.post(base_url() + PATH, data=raw, headers=headers, timeout=timeout, verify=link.verify_tls)
        except requests.ConnectionError as e:
            if not _name_failed(e):
                raise
            host = urlsplit(base_url()).hostname or ""
            ip = resolve_without_dns(host)
            if not ip:
                raise
            log.warning("fleet check-in: the box's DNS cannot find %s — using %s (asked over HTTPS)", host, ip)
            with pinned(host, ip):
                r = requests.post(base_url() + PATH, data=raw, headers=headers, timeout=timeout,
                                  verify=link.verify_tls)
        answer = r.json() if getattr(r, "content", b"?") else {}
    except (requests.RequestException, ValueError) as e:
        why = "the box cannot look up TapTap's name (its DNS)" if _name_failed(e) else e.__class__.__name__
        return _failed(fc, now, f"Cannot reach TapTap: {why}")
    if r.status_code == 400 and answer.get("code") == "clock" and retry:
        try:
            fc.clock_offset = int(answer.get("now")) - int(time.time())
            fc.save(update_fields=["clock_offset", "updated"])
        except (TypeError, ValueError):
            pass
        return _checkin(fc, False, timeout)
    if r.status_code == 404:
        return _failed(fc, now, "This TapTap server does not take fleet check-ins yet (it needs the fleet update).",
                       wait=3600)
    if r.status_code >= 400:
        msg = answer.get("error") or f"TapTap answered HTTP {r.status_code}"
        if answer.get("code") == "key_mismatch":
            # a reinstalled box: same hardware, new key. Connecting it to its TapTap account (ehs taptap login, or
            # System › TapTap Network) vouches for the new key at the next check-in — so ask again soon, not in an hour
            msg = ("TapTap knows this box with its old key (it was reinstalled). Connect it to its TapTap account once "
                   "— sudo ehs taptap login, or System › TapTap Network — and it is accepted at the next check-in; "
                   "TapTap staff can also accept the new key on the box's platform page.")
            return _failed(fc, now, msg, wait=600)
        return _failed(fc, now, msg, wait=3600 if r.status_code in (403, 409) else None)
    got = _absorb(answer, meta)
    if meta.get("incidents"):                    # TapTap has them: the agent stops sending the ones that ended
        hw = [i for i in meta["incidents"] if i.startswith("hw-")]
        if hw:
            cache.set(HW_SENT, ((cache.get(HW_SENT) or []) + hw)[-500:], 30 * 86400)
        net = [i for i in meta["incidents"] if i.startswith("net-")]
        if net:
            cache.set(NET_SENT, ((cache.get(NET_SENT) or []) + net)[-500:], 30 * 86400)
        try:
            from agent.client import call
            call("web_reported", ids=[i for i in meta["incidents"] if not i.startswith(("hw-", "net-"))], timeout=5)
        except Exception:                        # noqa: BLE001 — sent again next time, TapTap keeps one of each
            pass
    _take_hotfixes(answer, meta)
    try:                                         # TapTap's changes for routers the box is the brain of
        from . import handoff
        handoff.acknowledged((answer.get("acked") or {}).get("handoff"), meta.get("handoffs") or [])
        if handoff.take(answer.get("handoffs")) or handoff.TapTapHandoff.objects.filter(status="new").exists():
            from .tasks import taptap_handoffs
            taptap_handoffs.delay()
    except Exception:                            # noqa: BLE001
        log.exception("fleet check-in: TapTap's handed changes")
    try:                                         # TapTap's answers to what was deleted on the box
        from . import deletions
        deletions.absorb((answer.get("acked") or {}).get("deletes"))
    except Exception:                            # noqa: BLE001 — sent again with the next check-in
        log.exception("fleet check-in: TapTap's answers to the deletions")
    if "plans" in answer:                        # TapTap's prices for this business's plans
        try:
            from . import deletions
            from .boxdata import absorb_prices, follow_plans
            with deletions.quiet():                  # TapTap's own deletions are not sent back to it
                follow_plans(answer.get("plans"), complete=bool(answer.get("plans_complete")),   # off / deleted
                             business=str(answer.get("plans_business") or ""))
            absorb_prices(answer.get("plans"))
        except Exception:                        # noqa: BLE001
            log.exception("fleet check-in: could not take TapTap's plans")
    from . import license as L
    try:
        lic = L.absorb(answer)                   # what the box may use, its approved update, its orders
    except Exception:
        log.exception("fleet check-in: could not take TapTap's license")
        lic = {}
    if got:                                  # tell TapTap next time: it stops sending these again
        old = cache.get("taptap:fleet:got") or []
        cache.set("taptap:fleet:got", (old + [g for g in got if g not in old])[-200:], 3 * 86400)
    every = answer.get("next")
    try:
        every = max(EVERY_MIN, min(int(every), EVERY_MAX))
    except (TypeError, ValueError):
        every = EVERY
    fc.refresh_from_db()
    fc.last_at, fc.last_ok, fc.last_error, fc.fails = now, True, "", 0
    fc.checkins += 1
    fc.next_at = now + datetime.timedelta(seconds=every + random.randint(0, 20))
    fc.seen_as = {k: str(v)[:160] for k, v in (answer.get("box") or {}).items() if isinstance(k, str)}
    if answer.get("check_updates"):
        fc.check_asked_at = now
    fc.save()
    if answer.get("check_updates") or lic.get("target_changed"):
        _check_updates_now()                     # support asked, or TapTap approved a new version for this box
    return answer


def _take_hotfixes(answer, meta):
    """TapTap's side of the package loop: its hotfix key (pinned once), the hotfix results it now has, and new
    hotfixes. The web app only carries them: the root agent hands each to packaging/ehs-pkg.py, which checks TapTap's
    signature itself and applies it in the background. The result travels back with the next check-in."""
    try:
        from agent.client import call
    except Exception:                                # noqa: BLE001
        return
    try:
        if answer.get("hotfix_pub"):
            call("pkg_pin", key=str(answer["hotfix_pub"])[:64], timeout=20)
        # "<id>:<state>": the box stops sending a result only when TapTap has it in the state the box is in now
        acked = [str(x) for x in ((answer.get("acked") or {}).get("hotfix") or []) if str(x).split(":")[0] in
                 set(meta.get("hotfixes") or [])]
        if acked:
            call("pkg_reported", ids=acked[:60], timeout=20)
        for hf in (answer.get("hotfixes") or [])[:5]:
            if isinstance(hf, dict):
                r = call("pkg_hotfix", hotfix=hf, timeout=40)
                log.info("TapTap hotfix %s: %s", hf.get("id"), r)
    except Exception:                                # noqa: BLE001 — sent again until the box reports it
        log.warning("TapTap hotfix: could not hand it to the agent", exc_info=True)


def _name_failed(e):
    t = repr(e)
    return any(x in t for x in ("NameResolution", "Name or service not known", "Temporary failure in name resolution",
                                "nodename nor servname", "No address associated", "getaddrinfo failed"))


def resolve_without_dns(host):
    """TapTap's address when the box's own DNS does not answer: asked over HTTPS (DNS over HTTPS) straight to
    well-known resolvers by their addresses — no name needed to reach them."""
    import ipaddress as _ip
    try:
        _ip.ip_address(host)
        return host
    except ValueError:
        pass
    cached = cache.get(f"taptap:doh:{host}")
    if cached:
        return cached
    for url in DOH:
        try:
            r = requests.get(url, params={"name": host, "type": "A"}, headers={"accept": "application/dns-json"},
                             timeout=6)
            for a in (r.json().get("Answer") or []):
                if a.get("type") == 1 and a.get("data"):
                    cache.set(f"taptap:doh:{host}", a["data"], 3600)
                    return a["data"]
        except Exception:                                  # noqa: BLE001 — the next resolver
            continue
    return ""


class pinned:
    """Inside: `host` resolves to `ip` for this process (TLS still checks the name: the certificate must match)."""

    def __init__(self, host, ip):
        self.host, self.ip = host, ip

    def __enter__(self):
        import socket
        self._orig = socket.getaddrinfo
        host, ip, orig = self.host, self.ip, self._orig

        def gai(name, *a, **kw):
            return orig(ip if name == host else name, *a, **kw)
        socket.getaddrinfo = gai
        return self

    def __exit__(self, *exc):
        import socket
        socket.getaddrinfo = self._orig
        return False


def _failed(fc, now, msg, wait=None):
    fc.refresh_from_db()
    fc.fails += 1
    wait = min(wait or 60 * 2 ** min(fc.fails, 5), RETRY_MAX)   # an online box is back on TapTap within 10 minutes
    fc.last_at, fc.last_ok, fc.last_error = now, False, msg[:300]
    fc.next_at = now + datetime.timedelta(seconds=wait)
    fc.save()
    log.info("fleet check-in: %s", msg)
    return None


def _check_updates_now():
    """TapTap support pressed "Check for updates" for this box: look now (the box's own source, as always)."""
    from apps.updates import services as U
    try:
        U.check(force=False)
    except U.UpdateError as e:
        log.info("update check asked by TapTap: %s", e)
