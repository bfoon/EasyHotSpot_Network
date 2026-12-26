"""System › Clean-up — stale codes, stale configurations and space on the box, cleared safely.

Every clean-up ("sweep") first shows exactly what it would remove (plan), and removes only that when asked (run),
looking again at that moment. Safe ones can also run by themselves (settings below); careful ones only when a
person presses, after the list. Every run is in the audit log and in DATA_DIR/cleanup/history.json.

Codes
  ended-codes       used-up and expired codes, ended over `codes_days` (30) ago: out of the lists (their row stays,
                    marked removed, so a code can never come back as new) and off the routers at the next sync  safe
  unsold-codes      codes never sold, made over `unsold_days` (180) ago: switched off and out of the lists    careful
On the MikroTiks (routers in "Watch only" are never changed)
  router-copies     the box's own copies (comment EHS:<id>) of codes that are no longer live, and the box's IP
                    bindings (EHS #CODE) and their timers whose binding is over or gone                       safe
  router-ended      hotspot users named like one of the box's codes that ended, without the box's mark      careful
  router-spent      hotspot users made on the router itself that are used up or switched off               careful
  router-tplink     forwards for TP-Links the box no longer reaches through that router                       safe
  router-invalid    the box's rules RouterOS itself marks invalid (an interface or list that is gone)      careful
  router-duplicates the same rule of the box's twice: the extra copies                                       careful
On the box
  ended-bindings    IP bindings that ended or were removed over 30 days ago                                   safe
  garden-duplicates the same walled-garden entry twice                                                         safe
  old-attempts      login attempts and free-trial counts over 30 days old                                     safe
  old-sessions      finished sessions over `sessions_days` (180) old (the codes keep their totals)         careful
  old-tplinks       TP-Links not seen for 60 days                                                           careful
Files and space
  journal · apt-cache · old-logs · core-dumps · update-leftovers   root's own folders, through the agent    safe
  update-snapshots  rollback snapshots except the newest (through the agent)                               careful
  app-files         old MikroTik imports and Docker uploads, an oversized error log                          safe

Auto (Celery: cleanup_tick every 15 minutes): the safe codes / routers / box sweeps ticked once a day after 03:00;
the safe file sweeps ticked whenever the box's disk is at or above `at` % (85), at most once an hour.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

log = logging.getLogger("ehs.cleanup")
DAY = 86400

GROUPS = [
    ("codes", "Codes", "bi-ticket-perforated", "Vouchers that are over, or were never sold."),
    ("routers", "On the MikroTiks", "bi-router", "What the box (or someone) left on the routers that nothing uses any more."),
    ("box", "On the box", "bi-hdd-stack", "Settings and records on the box that point at things now gone."),
    ("files", "Files and space", "bi-hdd", "Old files on the box's disk."),
]
DEFAULTS = {"enabled": True, "at": 85, "codes_days": 30, "unsold_days": 180, "sessions_days": 180, "sweeps": None,
            "last_daily": "", "last_disk": 0}
SWEEPS = {}


def sweep(sid, group, title, what, safe=False, routers=False):
    def deco(fn):
        SWEEPS[sid] = {"id": sid, "group": group, "title": title, "what": what, "safe": safe, "routers": routers,
                       "fn": fn}
        return fn
    return deco


def item(name, note="", size=0, ref=None, where=""):
    return {"name": str(name)[:120], "note": str(note)[:160], "size": int(size or 0), "ref": ref, "where": where}


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# ───────────────────────── settings and history ─────────────────────────
def _dir():
    d = Path(settings.DATA_DIR) / "cleanup"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(name, default):
    try:
        return json.loads((_dir() / name).read_text())
    except (OSError, ValueError):
        return default


def _write(name, data):
    p = _dir() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, default=str))
    os.replace(tmp, p)


def get_settings():
    s = {**DEFAULTS, **{k: v for k, v in _read("settings.json", {}).items() if k in DEFAULTS}}
    if s["sweeps"] is None:
        s["sweeps"] = [k for k, v in SWEEPS.items() if v["safe"]]
    return s


def save_settings(body):
    s = get_settings()
    if "enabled" in body:
        s["enabled"] = bool(body["enabled"])
    for k, lo, hi in (("at", 50, 99), ("codes_days", 3, 3650), ("unsold_days", 14, 3650), ("sessions_days", 30, 3650)):
        if k in body and str(body[k]).strip():
            s[k] = max(lo, min(hi, int(body[k])))
    if "sweeps" in body:
        s["sweeps"] = [x for x in body["sweeps"] if x in SWEEPS and SWEEPS[x]["safe"]]
    _write("settings.json", s)
    return s


def history():
    return _read("history.json", [])


def remember(entry):
    _write("history.json", (history() + [entry])[-300:])


# ───────────────────────── plan and run ─────────────────────────
class Ctx:
    def __init__(self, act=False, now=None):
        self.act = act
        self.now = now or timezone.now()
        self.s = get_settings()
        self.errors = []
        self.done = []
        self.freed = 0


def plan(sid):
    sw = SWEEPS.get(sid)
    if not sw:
        raise ValueError(f"no clean-up called {sid!r}")
    ctx = Ctx(act=False)
    items = sw["fn"](ctx) or []
    items.sort(key=lambda i: (-i["size"], i["where"], i["name"]))
    out = {"id": sid, "title": sw["title"], "what": sw["what"], "safe": sw["safe"], "group": sw["group"],
           "count": len(items), "size": sum(i["size"] for i in items), "items": items[:400], "errors": ctx.errors}
    if sw["routers"]:
        cache.set(f"ehs:cleanup:last:{sid}", {"count": out["count"], "t": time.time()}, 7 * DAY)
    return out


def run(sid, by="", auto=False):
    sw = SWEEPS.get(sid)
    if not sw:
        raise ValueError(f"no clean-up called {sid!r}")
    if not cache.add("ehs:cleanup:running", sid, 1800):
        raise RuntimeError("Another clean-up is running; try again in a moment.")
    t0 = time.time()
    try:
        ctx = Ctx(act=True)
        items = sw["fn"](ctx) or []
    finally:
        cache.delete("ehs:cleanup:running")
    entry = {"t": t0, "id": sid, "title": sw["title"], "by": by or ("auto" if auto else ""), "auto": auto,
             "count": len(ctx.done or items), "freed": int(ctx.freed), "errors": ctx.errors[:5],
             "took": round(time.time() - t0, 1)}
    remember(entry)
    cache.delete(f"ehs:cleanup:last:{sid}")
    from .models import audit
    audit(None, "cleanup", None, sweep=sid, title=sw["title"], count=entry["count"], freed=entry["freed"], by=entry["by"])
    log.info("clean-up %s: %d item(s), %s freed%s", sid, entry["count"], human(entry["freed"]), f" by {by}" if by else "")
    return {**entry, "items": (ctx.done or items)[:400]}


def overview(look_at_routers=False):
    """Every sweep with what it would clear now. Router sweeps show their last look unless asked to look again."""
    out = []
    for sid, sw in SWEEPS.items():
        row = {k: sw[k] for k in ("id", "group", "title", "what", "safe", "routers")}
        if sw["routers"] and not look_at_routers:
            last = cache.get(f"ehs:cleanup:last:{sid}")
            row.update(count=last["count"] if last else None, size=0, looked=last["t"] if last else None)
        else:
            try:
                p = plan(sid)
                row.update(count=p["count"], size=p["size"], errors=p["errors"], looked=time.time())
            except Exception as e:                       # noqa: BLE001 — one sweep never breaks the page
                row.update(count=None, size=0, errors=[str(e)[:200]])
        out.append(row)
    return out


# ───────────────────────── codes ─────────────────────────
def _ended_codes(ctx):
    from apps.hotspot.models import Session, Voucher
    cut = ctx.now - timedelta(days=ctx.s["codes_days"])
    online = Session.objects.filter(status="active").values("voucher_id")
    qs = (Voucher.objects.filter(removed_at__isnull=True).exclude(source="taptap")
          .filter(Q(status__in=Voucher.ENDED) | Q(status="disabled", ended_at__isnull=False))
          .filter(Q(ended_at__lt=cut) | Q(ended_at__isnull=True, expires_at__lt=cut)
                  | Q(ended_at__isnull=True, expires_at__isnull=True, updated__lt=cut))
          .exclude(pk__in=online).select_related("plan"))
    return qs


@sweep("ended-codes", "codes", "Codes that are over",
       "Used-up and expired codes that ended over 30 days ago (the days can be changed under By itself). They leave "
       "the voucher lists and the routers; each stays on the box marked removed, so it can never come back as a new "
       "code. Searching for a code still finds it.", safe=True)
def _sw_ended_codes(ctx):
    qs = _ended_codes(ctx)
    items = [item(v.code, f"{v.get_status_display()} · {v.plan.name} · ended {(v.ended_at or v.expires_at or v.updated):%d %b %Y}",
                  ref=str(v.pk)) for v in qs[:5000]]
    if ctx.act and items:
        from apps.hotspot.models import Voucher
        Voucher.objects.filter(pk__in=[uuid.UUID(i["ref"]) for i in items]).update(removed_at=ctx.now)
        _sync_routers()
    return items


def _unsold(ctx):
    from apps.hotspot.models import Voucher
    cut = ctx.now - timedelta(days=ctx.s["unsold_days"])
    return (Voucher.objects.filter(status="unused", sold=False, removed_at__isnull=True, first_used_at__isnull=True,
                                   created__lt=cut).exclude(source="taptap").select_related("plan", "batch"))


@sweep("unsold-codes", "codes", "Codes never sold",
       "Codes made over 180 days ago (changed under By itself) that were never sold or used. They are switched off and leave "
       "the lists and the routers: a printed card from those batches stops working. Look at the batches first.")
def _sw_unsold(ctx):
    vs_all = list(_unsold(ctx)[:20000])
    by_batch = {}
    for v in vs_all:
        by_batch.setdefault(v.batch, []).append(v)
    items = []
    for b, vs in sorted(by_batch.items(), key=lambda x: -len(x[1])):
        label = f"Batch “{b.name}”" if b else "Single codes"
        made = f"made {(b.created if b else vs[0].created):%d %b %Y}"
        printed = f", printed {b.printed_at:%d %b}" if b and b.printed_at else ""
        items.append(item(f"{label}: {len(vs)} code{'s' if len(vs) != 1 else ''}", f"{vs[0].plan.name} · {made}{printed}"))
    if ctx.act and vs_all:
        from apps.hotspot.models import Voucher
        Voucher.objects.filter(pk__in=[v.pk for v in vs_all], status="unused").update(
            status="disabled", ended_at=ctx.now, ended_reason="Cleared: never sold", removed_at=ctx.now)
        _sync_routers()
    return items


def _sync_routers():
    """The routers holding copies drop the removed codes now rather than at the next minute's sync."""
    try:
        from apps.mikrotik.tasks import sync_vouchers
        sync_vouchers.delay()
    except Exception as e:                               # noqa: BLE001 — the regular sync does it anyway
        log.info("clean-up: router sync later: %s", e)


# ───────────────────────── the routers ─────────────────────────
def _routers(ctx):
    from apps.mikrotik.models import MikroTik
    out = []
    for mt in MikroTik.objects.filter(enabled=True).order_by("name"):
        if mt.mode != "hotspot":
            if ctx.act:
                continue
            ctx.errors.append(f"{mt.name}: Watch only — never changed from here")
            continue
        out.append(mt)
    return out


def _norm(rows):
    return [{("id" if k == ".id" else k): v for k, v in (r or {}).items()} for r in rows or []]


def _each_router(ctx, look):
    """look(mt, conn, rows) → items (and removes them when ctx.act). One login per router; a router that does not
    answer is named in the errors, the others go on."""
    from apps.mikrotik.services import routeros
    items = []
    for mt in _routers(ctx):
        try:
            with routeros.api(mt, timeout=20) as c:
                rows = routeros.read_menus(c, ["/ip/hotspot/user", "/ip/hotspot/active", "/ip/hotspot/ip-binding",
                                               "/system/scheduler"],
                                           {"/ip/hotspot/user": ".id,name,comment,disabled,uptime,limit-uptime,bytes-in,"
                                                                "bytes-out,limit-bytes-total,profile"})
                rows = {k: _norm(v) for k, v in rows.items()}
                found = look(mt, c, rows) or []
                for i in found:
                    i["where"] = mt.name
                items += found
        except Exception as e:                           # noqa: BLE001 — one router never stops the others
            ctx.errors.append(f"{mt.name}: {str(e)[:160]}")
    return items


def _remove(ctx, c, menu, row, mt=None, before=None):
    if not ctx.act:
        return
    try:
        if before:
            before(mt, row)
        c.get_resource(menu).remove(id=row["id"])
    except Exception as e:                               # noqa: BLE001 — gone meanwhile, or refused: said, not fatal
        ctx.errors.append(f"{mt.name if mt else ''} {menu} {row.get('name') or row.get('comment') or row.get('id')}: "
                          f"{str(e)[:100]}")


MARK = "EHS:"
BIND_RE = re.compile(r"\bEHS #([A-Z2-9]{8})\b")


@sweep("router-copies", "routers", "The box's copies that are no longer live",
       "Codes the box copied onto a router (comment EHS:…) that ended, were removed or no longer exist on the box, and "
       "the box's IP bindings (EHS #CODE) and their timers whose binding is over. Someone online now is left alone.",
       safe=True, routers=True)
def _sw_router_copies(ctx):
    from apps.hotspot.models import IpBinding, Voucher
    from apps.mikrotik.services import vguard

    def look(mt, c, rows):
        online = {a.get("user") for a in rows.get("/ip/hotspot/active", [])}
        ours = {}
        for r in rows.get("/ip/hotspot/user", []):
            com = r.get("comment") or ""
            if com.startswith(MARK) and r.get("name") not in online:
                ours[com[len(MARK):len(MARK) + 32]] = r
        live = set()
        keys = [k for k in ours if len(k) == 32 and re.fullmatch(r"[0-9a-f]{32}", k)]
        for v in Voucher.objects.filter(pk__in=[uuid.UUID(k) for k in keys], removed_at__isnull=True).select_related("plan"):
            if v.is_usable():
                live.add(v.pk.hex)
        out = []
        for k, r in ours.items():
            if k in live:
                continue
            out.append(item(r.get("name"), "copy of a code that is over or gone", ref=r.get("id")))
            _remove(ctx, c, "/ip/hotspot/user", r, mt, before=vguard.gone)
        codes = {b.code: b for b in IpBinding.objects.filter(router=mt)}
        for r in rows.get("/ip/hotspot/ip-binding", []):
            m = BIND_RE.search(r.get("comment") or "")
            if not m:
                continue
            b = codes.get(m.group(1))
            if b is None or b.state in ("ended", "gone"):
                out.append(item(f"IP binding #{m.group(1)}", (r.get("mac-address") or r.get("address") or "")
                                + (" · its binding ended" if b else " · not on the box any more"), ref=r.get("id")))
                _remove(ctx, c, "/ip/hotspot/ip-binding", r, mt)
        for r in rows.get("/system/scheduler", []):
            name = r.get("name") or ""
            if name.startswith("ehs-bind-"):
                b = codes.get(name[len("ehs-bind-"):])
                if b is None or b.state in ("ended", "gone"):
                    out.append(item(name, "timer of a binding that is over", ref=r.get("id")))
                    _remove(ctx, c, "/system/scheduler", r, mt)
        return out
    return _each_router(ctx, look)


def _taptap_row(r):
    com, name = (r.get("comment") or "").lower(), (r.get("name") or "").lower()
    return com.startswith("taptap") or name.startswith("taptap")


@sweep("router-ended", "routers", "Codes of the box's on a router without its mark",
       "Hotspot users named like one of the box's codes that ended or were removed, but without the box's mark (left "
       "by an older copy or another manager). TapTap's own users are never touched; someone online now is left alone.",
       routers=True)
def _sw_router_ended(ctx):
    from apps.hotspot.models import Voucher

    def look(mt, c, rows):
        online = {a.get("user") for a in rows.get("/ip/hotspot/active", [])}
        cand = {r.get("name"): r for r in rows.get("/ip/hotspot/user", [])
                if not (r.get("comment") or "").startswith(MARK) and not _taptap_row(r) and r.get("name") not in online
                and r.get("name") not in ("admin", "default-trial")}
        out = []
        if not cand:
            return out
        over = Voucher.objects.filter(code__in=list(cand)).filter(
            Q(removed_at__isnull=False) | Q(status__in=Voucher.ENDED) | Q(status="disabled"))
        for v in over:
            r = cand[v.code]
            out.append(item(v.code, f"on the box: {'removed' if v.removed_at else v.get_status_display().lower()}",
                            ref=r.get("id")))
            _remove(ctx, c, "/ip/hotspot/user", r, mt)
        return out
    return _each_router(ctx, look)


def _secs(v):
    from apps.mikrotik.services.vouchers import secs
    return secs(v)


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


@sweep("router-spent", "routers", "Used-up users made on a router",
       "Hotspot users made on the router itself (not the box's, not TapTap's) that are switched off, or have used all "
       "their time or data. Users with no limit are never counted as used up.", routers=True)
def _sw_router_spent(ctx):
    from apps.hotspot.models import Voucher

    def look(mt, c, rows):
        online = {a.get("user") for a in rows.get("/ip/hotspot/active", [])}
        users = [r for r in rows.get("/ip/hotspot/user", [])
                 if not (r.get("comment") or "").startswith(MARK) and not _taptap_row(r)
                 and r.get("name") not in online and r.get("name") not in ("admin", "default-trial")]
        mine = set(Voucher.objects.filter(code__in=[r.get("name") for r in users]).values_list("code", flat=True))
        out = []
        for r in users:
            if r.get("name") in mine:
                continue                                     # one of the box's codes: router-ended decides
            why = ""
            if str(r.get("disabled", "")).lower() in ("true", "yes"):
                why = "switched off"
            lu, up = _secs(r.get("limit-uptime")), _secs(r.get("uptime"))
            if not why and lu and up >= lu:
                why = "used all its time"
            lb = _int(r.get("limit-bytes-total"))
            if not why and lb and _int(r.get("bytes-in")) + _int(r.get("bytes-out")) >= lb:
                why = "used all its data"
            if why:
                out.append(item(r.get("name"), f"{why} · {r.get('profile') or 'default'}", ref=r.get("id")))
                _remove(ctx, c, "/ip/hotspot/user", r, mt)
        return out
    return _each_router(ctx, look)


def _footprint_sweep(ctx, pick):
    """Sweeps over what the box put on each router (footprint.scan): pick(mt, items) → the ones to remove."""
    from apps.mikrotik.services import footprint, routeros
    out = []
    for mt in _routers(ctx):
        try:
            with routeros.api(mt, timeout=25) as c:
                rep = footprint.scan(mt, conn=c)
                chosen = pick(mt, [i for i in rep["items"] if i["who"] not in ("taptap", "box-radius", "box-user")
                                   and i["can_remove"]])
                for i, why in chosen:
                    out.append(item(i["title"], f"{why} · {i['cli']} {i['summary'][:90]}", ref=i["key"], where=mt.name))
                if ctx.act and chosen:
                    try:
                        footprint.act(mt, "remove", [i["key"] for i, _w in chosen], by="clean-up", conn=c)
                    except ValueError as e:
                        ctx.errors.append(f"{mt.name}: {e}")
        except Exception as e:                           # noqa: BLE001
            ctx.errors.append(f"{mt.name}: {str(e)[:160]}")
    return out


TPL_RE = re.compile(r"^EHS TP-Link ([0-9a-f]{2}(?::[0-9a-f]{2}){5})", re.I)


@sweep("router-tplink", "routers", "Forwards for TP-Links no longer reached that way",
       "The forwards the box made on a MikroTik to reach a TP-Link (comment EHS TP-Link …) when that TP-Link is gone "
       "from the fleet, or is now reached another way.", safe=True, routers=True)
def _sw_router_tplink(ctx):
    from apps.devices.models import TPLinkRouter

    def pick(mt, items):
        out = []
        for i in items:
            m = TPL_RE.match(i["comment"] or "")
            if m and not TPLinkRouter.objects.filter(mac=m.group(1).lower(), router=mt, reach="relay").exists():
                out.append((i, "its TP-Link is gone or reached another way"))
        return out
    return _footprint_sweep(ctx, pick)


@sweep("router-invalid", "routers", "The box's rules the router marks invalid",
       "Rules of the box's that RouterOS itself marks invalid — most often an interface or a list they name is gone. "
       "They do nothing; they only clutter the router.", routers=True)
def _sw_router_invalid(ctx):
    return _footprint_sweep(ctx, lambda mt, items: [(i, "RouterOS marks it invalid") for i in items if i.get("invalid")])


@sweep("router-duplicates", "routers", "The same rule of the box's twice",
       "Rules of the box's that are exactly the same as another one in the same place (same comment, same settings): "
       "the first stays, the extra copies go.", routers=True)
def _sw_router_dupes(ctx):
    def pick(mt, items):
        seen, out = {}, []
        for i in items:
            if i.get("count", 1) != 1 or i["menu"] == "/ip/hotspot/user":
                continue
            k = (i["menu"], i["comment"], i["summary"])
            if k in seen:
                out.append((i, "the same as another one"))
            else:
                seen[k] = i
        return out
    return _footprint_sweep(ctx, pick)


# ───────────────────────── the box ─────────────────────────
@sweep("ended-bindings", "box", "IP bindings that are over",
       "Bindings that ended or were removed on the router over 30 days ago. Their history stays in the audit log.",
       safe=True)
def _sw_bindings(ctx):
    from apps.hotspot.models import IpBinding
    qs = IpBinding.objects.filter(state__in=("ended", "gone"), updated__lt=ctx.now - timedelta(days=30))
    items = [item(f"#{b.code} {b.name or b.mac or b.address}", f"{b.get_state_display()} · {b.updated:%d %b %Y}",
                  ref=b.pk) for b in qs[:5000]]
    if ctx.act and items:
        IpBinding.objects.filter(pk__in=[i["ref"] for i in items]).delete()
    return items


@sweep("garden-duplicates", "box", "Walled-garden entries listed twice",
       "The same site or address in the walled garden more than once: the first stays.", safe=True)
def _sw_garden(ctx):
    from apps.hotspot.models import WalledGarden
    seen, items = {}, []
    for w in WalledGarden.objects.order_by("-enabled", "created"):
        k = w.entry.strip().lower().rstrip(".")
        if k in seen:
            items.append(item(w.entry, "also listed as " + seen[k].entry, ref=w.pk))
        else:
            seen[k] = w
    if ctx.act and items:
        WalledGarden.objects.filter(pk__in=[i["ref"] for i in items]).delete()
    return items


@sweep("old-attempts", "box", "Old login attempts and trial counts",
       "Records of login attempts and free-trial uses over 30 days old (the limits only look at the last days).",
       safe=True)
def _sw_attempts(ctx):
    from apps.hotspot.models import LoginAttempt, TrialUsage
    cut = ctx.now - timedelta(days=30)
    a = LoginAttempt.objects.filter(created__lt=cut)
    t = TrialUsage.objects.filter(day__lt=cut.date())
    na, nt = a.count(), t.count()
    items = ([item(f"{na} login attempt{'s' if na != 1 else ''}", "over 30 days old")] if na else []) + \
            ([item(f"{nt} free-trial count{'s' if nt != 1 else ''}", "over 30 days old")] if nt else [])
    if ctx.act:
        a.delete()
        t.delete()
    return items


@sweep("old-sessions", "box", "Old finished sessions",
       "Sessions that finished over 180 days ago (changed under By itself). Each code keeps its own totals of time and data; "
       "only the per-session history goes.")
def _sw_sessions(ctx):
    from apps.hotspot.models import Session
    qs = Session.objects.filter(status="ended", ended_at__lt=ctx.now - timedelta(days=ctx.s["sessions_days"]))
    n = qs.count()
    items = [item(f"{n} session{'s' if n != 1 else ''}", f"finished before {(ctx.now - timedelta(days=ctx.s['sessions_days'])):%d %b %Y}")] if n else []
    if ctx.act and n:
        while True:                                       # in slices: a busy box stays answering
            ids = list(qs.values_list("pk", flat=True)[:5000])
            if not ids:
                break
            Session.objects.filter(pk__in=ids).delete()
    return items


@sweep("old-tplinks", "box", "TP-Links not seen for 60 days",
       "TP-Link routers in the fleet the box has not seen for 60 days (sold, moved, broken). Their forwards on the "
       "MikroTik go with them.")
def _sw_tplinks(ctx):
    from apps.devices.models import TPLinkRouter
    cut = ctx.now - timedelta(days=60)
    qs = TPLinkRouter.objects.filter(Q(last_seen__lt=cut) | Q(last_seen__isnull=True, created__lt=cut))
    items = [item(tp.label, f"{tp.mac} · last seen {tp.last_seen:%d %b %Y}" if tp.last_seen else tp.mac, ref=tp.pk) for tp in qs]
    if ctx.act and items:
        from apps.devices.services.tplink import fleet
        for tp in TPLinkRouter.objects.filter(pk__in=[i["ref"] for i in items]):
            if tp.reach == "relay" or tp.relay_port:
                try:
                    fleet.forget_reach(tp)
                except Exception as e:                   # noqa: BLE001 — router-tplink catches what is left
                    ctx.errors.append(f"{tp.label}: {str(e)[:100]}")
            tp.delete()
    return items


# ───────────────────────── files and space ─────────────────────────
def _agent(what, act, ctx):
    from agent import client as agent
    try:
        res = agent.call("disk_clean", timeout=600, what=what, dry_run=not act) or {}
    except Exception as e:                               # noqa: BLE001
        ctx.errors.append(f"The agent: {str(e)[:160]}")
        return []
    ctx.freed += res.get("freed") or 0
    ctx.errors += res.get("errors") or []
    if res.get("note"):
        ctx.errors.append(res["note"])
    return [item(i["name"], i.get("note", ""), i.get("size")) for i in res.get("items", [])]


for _sid, _title, _what, _safe in (
        ("journal", "System journal", "Archived journal files beyond 200 MB, or older than 30 days. The journal being "
                                      "written stays.", True),
        ("apt-cache", "Downloaded packages", "The .deb files apt keeps after installing updates (apt-get clean).", True),
        ("old-logs", "Rotated system logs", "syslog.2.gz, nginx access.log.3 … in /var/log, older than 7 days.", True),
        ("core-dumps", "Crash dumps", "Memory dumps of programs that crashed, older than a day.", True),
        ("update-leftovers", "Update leftovers", "Updates that never finished downloading (over a day old) and updater "
                                                 "logs over 90 days old.", True),
        ("update-snapshots", "Older update snapshots", "Each update keeps a copy of the code and the database to roll "
                                                       "back to. The newest one stays; the older ones go.", False)):
    def _make(sid):
        return lambda ctx: _agent(sid, ctx.act, ctx)
    sweep(_sid, "files", _title, _what, safe=_safe)(_make(_sid))


@sweep("app-files", "files", "The app's old files",
       "MikroTik imports over 30 days old, Docker uploads over 7 days old, and the error log past 10 MB (its newest "
       "2 MB stay).", safe=True)
def _sw_app_files(ctx):
    base = Path(settings.DATA_DIR)
    t = time.time()
    items, paths = [], []
    for sub, days in (("mikrotik-imports", 30), (os.path.join("docker", "uploads"), 7), ("vm-uploads", 3)):
        top = base / sub
        if not top.is_dir():
            continue
        for p in top.rglob("*"):
            try:
                st = p.lstat()
            except OSError:
                continue
            if p.is_file() and not p.is_symlink() and t - st.st_mtime > days * DAY:
                items.append(item(str(p.relative_to(base)), time.strftime("%Y-%m-%d", time.localtime(st.st_mtime)), st.st_size))
                paths.append(p)
    err = base / "errors.jsonl"
    big = err.exists() and err.stat().st_size > 10 * 1024 * 1024
    if big:
        items.append(item("errors.jsonl", "the error log: its newest 2 MB stay", err.stat().st_size - 2 * 1024 * 1024))
    if ctx.act:
        for p, i in zip(paths, items):
            try:
                p.unlink()
                ctx.freed += i["size"]
            except OSError as e:
                ctx.errors.append(f"{p.name}: {e.strerror or e}")
        if big:
            before = err.stat().st_size
            with open(err, "rb") as fh:
                fh.seek(-2 * 1024 * 1024, os.SEEK_END)
                tail = fh.read()
            tail = tail[tail.find(b"\n") + 1:]
            tmp = err.with_suffix(".tmp")
            tmp.write_bytes(tail)
            os.replace(tmp, err)
            ctx.freed += before - len(tail)
    return items


# ───────────────────────── the disk ─────────────────────────
def _tree(p, budget=8.0):
    total, deadline = 0, time.monotonic() + budget
    for dirpath, _dirs, files in os.walk(p):
        for n in files:
            try:
                total += os.lstat(os.path.join(dirpath, n)).st_size
            except OSError:
                pass
        if time.monotonic() > deadline:
            break
    return total


def disk(fresh=False):
    """The box's disk: usage, the biggest folders of its data, the database, root's own places."""
    hit = cache.get("ehs:cleanup:disk")
    if hit and not fresh:
        return hit
    base = Path(settings.DATA_DIR)
    du = shutil.disk_usage(base)
    folders = []
    if base.is_dir():
        for p in base.iterdir():
            try:
                size = _tree(p) if p.is_dir() and not p.is_symlink() else p.lstat().st_size
            except OSError:
                continue
            if size:
                folders.append({"name": p.name, "size": size})
    folders.sort(key=lambda f: -f["size"])
    db = None
    try:
        from django.db import connection
        with connection.cursor() as cur:
            if connection.vendor == "postgresql":
                cur.execute("SELECT pg_database_size(current_database())")
                db = int(cur.fetchone()[0])
            elif connection.vendor == "sqlite":
                name = connection.settings_dict.get("NAME")
                db = os.path.getsize(name) if name and os.path.exists(str(name)) else None
    except Exception:                                    # noqa: BLE001
        db = None
    root_places = {}
    try:
        from agent import client as agent
        got = agent.call("disk_clean", timeout=60, what="sizes") or {}
        root_places = {k: v for k, v in got.items() if isinstance(v, int)} if isinstance(got, dict) else {}
    except Exception:                                    # noqa: BLE001
        pass
    out = {"total": du.total, "used": du.used, "free": du.free, "pct": round(100.0 * du.used / max(1, du.total), 1),
           "folders": folders[:12], "database": db, "root": root_places, "t": time.time()}
    cache.set("ehs:cleanup:disk", out, 600)
    return out


# ───────────────────────── by itself ─────────────────────────
def tick(now=None):
    """Celery every 15 minutes: the daily tidy (codes, routers, box) and the disk clean-ups when space runs low."""
    s = get_settings()
    if not s["enabled"]:
        return None
    now = now or timezone.now()
    local = timezone.localtime(now)
    done = []
    chosen = [x for x in s["sweeps"] if x in SWEEPS and SWEEPS[x]["safe"]]
    today = local.strftime("%Y-%m-%d")
    if local.hour >= 3 and s.get("last_daily") != today:
        _write("settings.json", {**get_settings(), "last_daily": today})
        for sid in chosen:
            if SWEEPS[sid]["group"] != "files":
                done.append(_auto(sid))
    try:
        du = shutil.disk_usage(Path(settings.DATA_DIR))
        pct = 100.0 * du.used / max(1, du.total)
    except OSError:
        pct = 0
    if pct >= s["at"] and time.time() - float(s.get("last_disk") or 0) > 3600:
        _write("settings.json", {**get_settings(), "last_disk": time.time()})
        for sid in chosen:
            if SWEEPS[sid]["group"] == "files":
                done.append(_auto(sid))
        cache.delete("ehs:cleanup:disk")
    return [d for d in done if d]


def _auto(sid):
    try:
        res = run(sid, by="auto", auto=True)
        return (sid, res["count"], res["freed"])
    except Exception as e:                               # noqa: BLE001
        log.warning("clean-up %s by itself: %s", sid, e)
        return None


# ───────────────────────── the terminal: ehs cleanup ─────────────────────────
HELP = """ehs cleanup                         every clean-up and what it would clear now (routers: their last look)
ehs cleanup look                    the same, looking at the routers now
ehs cleanup show ID                 the list one would clear (nothing is removed)
ehs cleanup run ID --yes            clear it (it looks again first, and clears only what is still stale)
ehs cleanup safe --yes              every safe one that is not on the routers
ehs cleanup auto on|off             by itself: daily, and when the disk runs low
ehs cleanup history                 what was cleared, by whom"""


def command(args, table, out, yes=False, who="terminal"):
    what = (args[0].lower() if args else "list")
    rest = list(args[1:])
    if what in ("list", "look"):
        rows = overview(look_at_routers=what == "look")
        table([[r["id"], r["title"], "safe" if r["safe"] else "careful", "–" if r["count"] is None else r["count"],
                human(r["size"]) if r["size"] else ""] for r in rows], ["id", "clean-up", "kind", "items", "size"])
        d = disk()
        out(f"disk: {d['pct']}% used, {human(d['free'])} free · by itself: {'on' if get_settings()['enabled'] else 'off'}")
    elif what == "show":
        if not rest:
            raise ValueError("cleanup show ID — the ids are in `ehs cleanup`")
        p = plan(rest[0])
        table([[i["where"], i["name"], i["note"], human(i["size"]) if i["size"] else ""] for i in p["items"]],
              ["where", "what", "why / when", "size"])
        out(f"{p['count']} item(s){' · ' + human(p['size']) if p['size'] else ''} — {p['what']}")
        for e in p["errors"]:
            out(f"  ! {e}")
    elif what in ("run", "safe"):
        ids = rest[:1] if what == "run" else [k for k, v in SWEEPS.items() if v["safe"] and not v["routers"]]
        if what == "run" and not ids:
            raise ValueError("cleanup run ID --yes")
        if not yes:
            raise ValueError("add --yes to clear (first look: ehs cleanup show ID)")
        for sid in ids:
            res = run(sid, by=who)
            out(f"{res['title']}: {res['count']} cleared" + (f", {human(res['freed'])} freed" if res["freed"] else "")
                + (f" — {'; '.join(res['errors'][:3])}" if res["errors"] else ""))
    elif what == "auto":
        if not rest or rest[0] not in ("on", "off"):
            raise ValueError("cleanup auto on|off")
        s = save_settings({"enabled": rest[0] == "on"})
        out(f"by itself: {'on' if s['enabled'] else 'off'} (daily after 03:00; files when the disk is over {s['at']}%)")
    elif what == "history":
        table([[time.strftime("%Y-%m-%d %H:%M", time.localtime(h["t"])), h["title"], "by itself" if h["auto"] else h["by"],
                h["count"], human(h["freed"]) if h["freed"] else ""] for h in reversed(history()[-40:])],
              ["when", "clean-up", "by", "items", "freed"])
    else:
        out(HELP)
