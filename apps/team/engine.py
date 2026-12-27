"""The team at work: heartbeats every 2 seconds, who is main, which router asks whom first, the TapTap face, and
catching up after being away. Runs in its own service (manage.py ehs_team → ehs-team.service), one round at a time.

Who is main (main + backup):
    the member with the lowest priority number among those that are *ready* (a box that was away is ready
    again once it has taken everything that happened meanwhile). With "the main takes over again when it is
    back" off, whoever is main stays main while it is alive.
    A member is late after 6 seconds without a heartbeat and gone after 12: then the next one takes over.

Routers (MikroTik): each is given the team's addresses in order, so it asks the next one by itself the moment
one doesn't answer (3 s). The main also re-orders the routers when the team changes, so no login waits for a
box that is gone. Load balancing: each router gets the members in a different order (spread by router).

Router chores (health, voucher copies, the portal, the guard): done by the box a router asks first — never by
two boxes at once.

TapTap: with one face, only the main runs the TapTap link and tunnel (with the same token and key, so TapTap
sees one router that never went away); with each box on its own, every box reports the team's shape in its
heartbeat."""
import datetime
import logging
import time

from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from . import control, sync, wire
from .models import Peer, TeamEvent, TeamSettings

log = logging.getLogger("ehs.team")
BEAT = 2
LATE = 6
GONE = 12
PARTNER_EVERY = 30
PARTNER_GONE = 120
AWAY = 60            # a box whose team service was silent this long was away: it catches up before leading


def ts():
    return TeamSettings.get()


def event(kind, text, peer=None, **detail):
    TeamEvent.objects.create(kind=kind, text=text[:300], peer=peer, detail=detail)
    n = TeamEvent.objects.count()
    if n > 600:
        cut = TeamEvent.objects.order_by("-created").values_list("created", flat=True)[500]
        TeamEvent.objects.filter(created__lt=cut).delete()
    level = {"takeover": "critical", "offline": "critical", "online": "info", "conflict": "warning"}.get(kind)
    if level and not (kind == "takeover" and not detail.get("detail_from")):       # a take-over with nobody gone: the first start
        try:
            from apps.monitoring.services import notify
            notify(level, "team", text[:160], dedupe_minutes=2)
        except Exception:                                  # noqa: BLE001 — never in the way of a failover
            log.exception("team alert")


# ------------------------------------------------------------------ what this box says about itself
def my_radius_address(t=None):
    t = t or ts()
    if t.radius_address:
        return t.radius_address
    hit = cache.get("team:my-radius-address")
    if hit:
        return hit
    addr = None
    try:
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import routeros
        mt = MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("created").first()
        addr = mt.box_address if mt and mt.box_address else (routeros.box_address(mt) if mt else None)
    except Exception:
        addr = None
    if addr:
        cache.set("team:my-radius-address", addr, 300)
    return addr


def info(t=None, for_peer=None):
    from django.conf import settings as dj
    from apps.hotspot.models import Session, Voucher
    t = t or ts()
    data = {"node": t.node_id, "site": t.site_id, "name": t.label, "mode": t.mode, "priority": t.priority,
            "preempt": t.preempt, "acting": t.acting, "ready": t.ready and not _stepped_down(t), "face": t.taptap_face,
            "radius_address": my_radius_address(t), "url": t.my_url, "version": getattr(dj, "VERSION", ""),
            "sessions": Session.objects.filter(status="active").count(), "time": time.time()}
    if for_peer is None or for_peer.kind == "member":
        data.update(control.fields(t))
    try:
        from apps.mikrotik.models import MikroTik
        data["routers"] = MikroTik.objects.filter(enabled=True, mode="hotspot").count()
    except Exception:
        data["routers"] = 0
    try:
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        data["taptap"] = {"enabled": bool(link.enabled and link.token), "here": taptap_here(t),
                          "ok": bool(link.last_poll_ok), "name": link.router_name or link.account_business}
    except Exception:
        data["taptap"] = {}
    if for_peer is not None and for_peer.kind == "partner":
        data["holds_yours"] = Voucher.objects.filter(ros_extra__home=for_peer.site_id).count()
        data["reaches_you"] = bool(for_peer.url)
    elif for_peer is not None:
        data["reaches_you"] = bool(for_peer.url)
    return data


def seen(peer, data, rtt=None):
    """A heartbeat from (or answered by) a peer."""
    was = peer.status
    now = timezone.now()
    fields = dict(status="online", last_seen=now, last_error="", name=(data.get("name") or peer.name)[:60],
                  priority=int(data.get("priority") or peer.priority), mode=(data.get("mode") or "")[:10],
                  acting=bool(data.get("acting")), ready=bool(data.get("ready", True)),
                  radius_address=data.get("radius_address") or peer.radius_address,
                  info={k: data.get(k) for k in ("version", "sessions", "routers", "taptap", "face", "holds_yours",
                                                  "reaches_you", "url", "preempt", "time") + control.KEEP})
    if rtt is not None:
        fields["rtt_ms"] = int(rtt * 1000)
    if peer.kind == "member":
        control.take_wide(data)
    if data.get("site") and peer.kind == "partner":
        fields["site_id"] = data["site"][:32]
    if was == "offline":
        fields["offline_since"] = None
    Peer.objects.filter(pk=peer.pk).update(**fields)
    for k, v in fields.items():
        setattr(peer, k, v)
    if peer.kind == "member":
        from . import copies
        copies.heard(peer, data)
    if was == "offline":
        away = ""
        if peer.offline_since:
            away = f" after {_human((now - peer.offline_since).total_seconds())}"
        event("online", f"{peer.name} is back{away}.", peer)
    elif was == "new":
        ms = f" ({fields['rtt_ms']} ms away)" if "rtt_ms" in fields else ""
        event("online", f"{peer.name} answered for the first time{ms}.", peer)


def beat(peer, t=None):
    t0 = time.monotonic()
    Peer.objects.filter(pk=peer.pk).update(last_try=timezone.now())
    try:
        ans = wire.call(peer, "beat", info(t, peer), timeout=(2, 4))
    except wire.WireError as e:
        Peer.objects.filter(pk=peer.pk).update(last_error=str(e)[:300])
        peer.last_error = str(e)
        return False
    seen(peer, ans, time.monotonic() - t0)
    return True


def health(peers):
    """late / offline from the time since the last heartbeat."""
    now = timezone.now()
    for p in peers:
        if not p.last_seen:
            continue
        gone = GONE if p.kind == "member" else PARTNER_GONE
        late = LATE if p.kind == "member" else PARTNER_EVERY * 2
        age = (now - p.last_seen).total_seconds()
        st = "offline" if age > gone else "late" if age > late else "online"
        if st != p.status:
            upd = {"status": st}
            if st == "offline":
                upd["offline_since"] = p.last_seen
                event("offline", f"{p.name} went quiet ({p.last_error or 'no heartbeat for ' + _human(age)}).", p)
            Peer.objects.filter(pk=p.pk).update(**upd)
            for k, v in upd.items():
                setattr(p, k, v)


# ------------------------------------------------------------------ who is main
def _stepped_down(t):
    return bool(t.stepped_down_until and t.stepped_down_until > timezone.now())


def nodes(t=None, peers=None):
    """Every member (this box first), alive or not, with what decides the main."""
    t = t or ts()
    peers = peers if peers is not None else list(Peer.objects.filter(kind="member", enabled=True))
    out = [{"node": t.node_id, "name": t.label, "priority": t.priority, "acting": t.acting, "alive": True,
            "ready": t.ready and not _stepped_down(t), "me": True, "address": my_radius_address(t), "peer": None}]
    for p in peers:
        if p.kind != "member":
            continue
        out.append({"node": p.node_id, "name": p.name, "priority": p.priority, "acting": p.acting, "alive": p.alive,
                    "ready": p.ready, "me": False, "address": p.radius_address, "peer": p})
    return out


def winner(t=None, peers=None):
    t = t or ts()
    ns = [n for n in nodes(t, peers) if n["alive"]]
    if t.mode == "solo":
        return ns[0]
    cands = [n for n in ns if n["ready"]] or ns
    key = lambda n: (n["priority"], n["node"])            # noqa: E731
    if not t.preempt:
        holders = [n for n in cands if n["acting"]]
        if holders:
            return min(holders, key=key)
    return min(cands, key=key)


def elect(t=None, peers=None):
    """Decide, and act when this box starts or stops being main."""
    t = t or ts()
    w = winner(t, peers)
    me_main = w["me"]
    if t.mode == "solo":
        me_main = True
    if me_main == t.acting:
        return me_main
    now = timezone.now()
    TeamSettings.objects.filter(pk=t.pk).update(acting=me_main, acting_since=now if me_main else None)
    t.acting, t.acting_since = me_main, (now if me_main else None)
    if t.mode != "solo":
        if me_main:
            gone = [n["name"] for n in nodes(t, peers) if not n["me"] and not n["alive"]]
            why = f" — {', '.join(gone)} not answering" if gone else ""
            event("takeover", f"{t.label} is now the main{why}.", detail_from=gone)
        else:
            event("handback", f"{w['name']} is the main now; {t.label} stands by.")
        on_role_change(t)
    return me_main


def _team_alive():
    return [p for p in Peer.objects.filter(kind="member", enabled=True) if p.alive]


# ------------------------------------------------------------------ routers
def order_for(mt, t=None, peers=None):
    """The members a router should ask, in order: [(node, name, address, me)]."""
    t = t or ts()
    ns = [n for n in nodes(t, peers) if n["address"]]
    if t.mode == "solo" or not ns:
        return [(t.node_id, t.label, None, True)]
    key = lambda n: (n["priority"], n["node"])            # noqa: E731
    alive = sorted([n for n in ns if n["alive"]], key=key)
    dead = sorted([n for n in ns if not n["alive"]], key=key)
    if t.mode == "failover":
        w = winner(t, peers)
        alive = [n for n in alive if n["node"] == w["node"]] + [n for n in alive if n["node"] != w["node"]]
    elif alive:                                           # balance: each router starts with a different member
        k = int(str(mt.pk).replace("-", "")[:8], 16) % len(alive)
        alive = alive[k:] + alive[:k]
    first = (t.wide or {}).get("radius")                  # one box that answers the logins, main or not
    alive = [n for n in alive if n["node"] == first] + [n for n in alive if n["node"] != first]
    return [(n["node"], n["name"], n["address"], n["me"]) for n in alive + dead]


def addresses_for(mt, box):
    """The RADIUS server addresses for a router (routeros.connect): just this box, or the team's in order."""
    try:
        t = ts()
        if t.mode == "solo":
            return [box]
        out = []
        for node, name, addr, me in order_for(mt, t):
            a = box if me else addr
            if a and a not in out:
                out.append(a)
        return out or [box]
    except Exception:
        log.exception("team: router order")
        return [box]


def owns(mt):
    """Should this box do a router's chores (health, copies, portal)? Only the box it asks first."""
    try:
        t = ts()
        if t.mode == "solo":
            return True
        if t.mode == "failover":
            return t.acting
        o = order_for(mt, t)
        return bool(o and o[0][3])
    except Exception:
        return True


def repoint(t=None, force=False):
    """Give the routers the team's order (only the main does this). → names of routers changed."""
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import routeros
    t = t or ts()
    if t.mode == "solo" or not t.acting:
        return []
    done, saved = [], dict(t.order or {})
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot"):
        if not (mt.setup or {}).get("radius"):
            continue                                       # never connected to the box: nothing to point
        want = [n[0] for n in order_for(mt, t)]
        if not force and saved.get(str(mt.pk)) == want:
            continue
        try:
            box = mt.box_address or routeros.box_address(mt)
            routeros.set_radius_servers(mt, addresses_for(mt, box))
            saved[str(mt.pk)] = want
            done.append(mt.name)
        except Exception as e:
            log.warning("team: re-pointing %s: %s", mt.name, e)
    if saved != (t.order or {}):
        TeamSettings.objects.filter(pk=t.pk).update(order=saved)
        t.order = saved
    if done:
        event("routers", f"Routers now ask {t.label} first: {', '.join(done)}." if t.mode == "failover"
              else f"Logins re-shared between the members: {', '.join(done)}.", routers=done)
    return done


# ------------------------------------------------------------------ TapTap
def taptap_here(t=None):
    """Should this box run the TapTap link (heartbeat, commands, tunnel)?"""
    t = t or ts()
    if t.mode == "solo" or t.taptap_face == "each":
        return True
    return t.acting


def on_role_change(t):
    if t.taptap_face != "main":
        return
    try:
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        if not (link.enabled and link.token):
            return
        from agent import client as agent
        from apps.taptap import link as tl
        if t.acting and link.wg_private and link.server_key:
            agent.call("write_file", path=f"/etc/wireguard/{tl.WG_IF}.conf", content=tl.wg_conf(link))
            agent.call("service", name=f"wg-quick@{tl.WG_IF}", action="restart")
            event("taptap", f"{t.label} took over the TapTap link and tunnel: TapTap still sees "
                            f"{link.router_name or 'the same router'}.")
        elif not t.acting:
            agent.call("service", name=f"wg-quick@{tl.WG_IF}", action="stop")
            event("taptap", f"{t.label} let go of the TapTap link (the main holds it).")
    except Exception as e:
        log.warning("team: TapTap face: %s", e)


def heartbeat_fields():
    """EasyHotSpot-only fields in the TapTap heartbeat: the team's shape, so TapTap can show it."""
    try:
        t = ts()
        if t.mode == "solo" and not Peer.objects.filter(kind="partner").exists():
            return {}
        role = "main" if t.acting else ("balance" if t.mode == "balance" else "backup")
        peers = ";".join(f"{p.name}:{'main' if p.acting else ('balance' if t.mode == 'balance' else 'backup') if p.kind == 'member' else 'partner'}:"
                         f"{p.status}" for p in Peer.objects.filter(enabled=True))
        w = winner(t)
        return {"tm": t.mode, "tr": role, "tmn": w["name"], "tn": t.label, "tp": peers, "tf": t.taptap_face}
    except Exception:
        return {}


# ------------------------------------------------------------------ catching up
def recover(peer, by="box"):
    """Ask a partner (or a member) for what this site may have lost: our vouchers and plans as it holds them,
    and the usage it counted for them. Missing ones come back; lost usage is taken back."""
    if peer.kind == "partner":
        res = sync.pull(peer, kinds=sync.PARTNER_KINDS, recovering=True, only_mine=True)
    else:
        res = sync.pull(peer, recovering=True)
    back = sum(r.get("recovered", 0) for r in res.values())
    changed = sum(r.get("changed", 0) for r in res.values())
    Peer.objects.filter(pk=peer.pk).update(recovered_at=timezone.now())
    if back or changed:
        event("recovered", f"Checked with {peer.name}: {back} missing record(s) brought back, {changed} brought "
                           f"up to date ({sync.describe(res) or 'nothing else'}).", peer, by=by)
    else:
        event("recovered", f"Checked with {peer.name}: nothing missing.", peer, by=by)
    return res


def came_back(t=None):
    """At the start of the service: was this box away? Then it is not ready to lead until it caught up, and it
    checks with its partners for anything missing."""
    t = t or ts()
    away = not t.last_tick or (timezone.now() - t.last_tick).total_seconds() > AWAY
    if not away:
        return False
    members = Peer.objects.filter(kind="member", enabled=True).exists()
    TeamSettings.objects.filter(pk=t.pk).update(ready=not members)
    t.ready = not members
    cache.set("team:recover-partners", 1, 3600)
    if t.last_tick:
        event("online", f"{t.label} is back after {_human((timezone.now() - t.last_tick).total_seconds())}: "
                        f"{'catching up with the team before leading' if members else 'checking with its partners'}.")
    return True


# ------------------------------------------------------------------ one round
def round_(now=None):
    t = ts()
    now = now or timezone.now()
    peers = list(Peer.objects.filter(enabled=True))
    members = [p for p in peers if p.kind == "member"]
    partners = [p for p in peers if p.kind == "partner"]
    # heartbeats
    for p in members:
        if p.url:
            beat(p, t)
    due_partner = (now.timestamp() - (cache.get("team:partner-round") or 0) >= PARTNER_EVERY
                   or any(not p.synced_at for p in partners))       # a partner just paired: at once
    if due_partner:
        cache.set("team:partner-round", now.timestamp(), 3600)
        for p in partners:
            if p.url:
                beat(p, t)
    health(peers)
    # copies: members every round, partners every 30 s
    caught_up = True
    for p in members:
        if not p.alive:
            continue
        try:
            if p.url:
                res = sync.pull(p)
                _note_sync(p, res)
            if not (p.info or {}).get("reaches_you"):
                sync.push(p)
        except wire.WireError as e:
            caught_up = False
            Peer.objects.filter(pk=p.pk).update(last_error=str(e)[:300])
        except Exception:
            caught_up = False
            log.exception("team: copies with %s", p.name)
    if not t.ready and caught_up and any(p.alive for p in members):
        TeamSettings.objects.filter(pk=t.pk).update(ready=True)
        t.ready = True
        event("sync", f"{t.label} has caught up with the team.")
    elif not t.ready and not any(p.alive for p in members):
        TeamSettings.objects.filter(pk=t.pk).update(ready=True)      # alone: nobody to catch up with
        t.ready = True
    recover_partners = cache.get("team:recover-partners")
    if due_partner or recover_partners:
        for p in partners:
            if not p.alive and not recover_partners:
                continue
            try:
                if recover_partners:
                    recover(p, by="came back")
                if p.url:
                    _note_sync(p, sync.pull(p))
                if not (p.info or {}).get("reaches_you"):
                    sync.push(p)
            except wire.WireError as e:
                Peer.objects.filter(pk=p.pk).update(last_error=str(e)[:300])
            except Exception:
                log.exception("team: partner %s", p.name)
        if recover_partners and all(p.alive for p in partners):
            cache.delete("team:recover-partners")
    # roles
    elect(t, members)
    control.carry(t)
    if t.acting:
        repoint(t)
    TeamSettings.objects.filter(pk=t.pk).update(last_tick=timezone.now())
    return t


def _note_sync(peer, res):
    if not res:
        return
    st = dict(peer.stats or {})
    for kind, r in res.items():
        k = st.setdefault(kind, {})
        for what, n in r.items():
            k[what] = k.get(what, 0) + n
    st["last"] = sync.describe(res)
    st["last_at"] = timezone.now().isoformat()
    Peer.objects.filter(pk=peer.pk).update(stats=st)


def serve(once=False):
    came_back()
    if not once:
        from . import copies
        copies.start()
    while True:
        t0 = time.monotonic()
        try:
            close_old_connections()
            if Peer.objects.filter(enabled=True).exists() or ts().mode != "solo":
                round_()
            else:
                TeamSettings.objects.filter(pk=ts().pk).update(last_tick=timezone.now())
        except Exception:
            log.exception("team round")
        if once:
            return
        time.sleep(max(0.2, BEAT - (time.monotonic() - t0)))


# ------------------------------------------------------------------ the page's actions
def drill(minutes=2, by="admin"):
    """A failover drill: this box stops being main for a few minutes (the next member takes over; routers and
    TapTap follow), then it takes over again by itself."""
    t = ts()
    until = timezone.now() + datetime.timedelta(minutes=minutes)
    TeamSettings.objects.filter(pk=t.pk).update(stepped_down_until=until)
    event("drill", f"Failover drill by {by}: {t.label} steps aside for {minutes} minutes.", by=by)
    return until


def make_main(by="admin"):
    t = ts()
    others = [p.priority for p in Peer.objects.filter(kind="member", enabled=True)]
    new = max(0, min(others + [t.priority]) - 1) if others else t.priority
    TeamSettings.objects.filter(pk=t.pk).update(priority=new, stepped_down_until=None)
    event("drill", f"{by} made {t.label} the main (priority {new}).", by=by)
    return new


def _human(s):
    s = int(s or 0)
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{s // 60} min"
    if s < 172800:
        return f"{s // 3600} h {s % 3600 // 60} min"
    return f"{s // 86400} days"


def summary():
    """Everything the page shows."""
    from apps.hotspot.models import Plan, Voucher
    t = ts()
    peers = list(Peer.objects.filter(enabled=True))
    members = [p for p in peers if p.kind == "member"]
    w = winner(t, members) if t.mode != "solo" else None
    routers = []
    try:
        from apps.mikrotik.models import MikroTik
        for mt in MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("name"):
            o = order_for(mt, t, members)
            routers.append({"mt": mt, "order": [{"name": n[1], "address": n[2] or my_radius_address(t), "me": n[3],
                                                 "alive": n[3] or any(p.node_id == n[0] and p.alive for p in members)}
                                                for n in o],
                            "owner": o[0][1] if o else t.label, "pushed": (t.order or {}).get(str(mt.pk)) == [n[0] for n in o]})
    except Exception:
        log.exception("team: routers for the page")
    partner_rows = []
    for p in peers:
        if p.kind != "partner":
            continue
        path = None
        if p.via == "relay":
            from . import relay
            path = relay.health(p)
        partner_rows.append({"p": p, "path": path, "theirs_here": Voucher.objects.filter(ros_extra__home=p.site_id).count() if p.site_id else 0,
                             "plans_here": Plan.objects.filter(ros_extra__home=p.site_id).count() if p.site_id else 0,
                             "mine_there": (p.info or {}).get("holds_yours")})
    taptap = {}
    try:
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        taptap = {"enabled": bool(link.enabled and link.token), "name": link.router_name or link.account_business,
                  "here": taptap_here(t), "ok": link.last_poll_ok}
    except Exception:
        pass
    return {"t": t, "my_load": control.load(), "vip": (t.wide or {}).get("vip") or "", "vip_error": cache.get("team:vip-error"),
            "radius_first": (t.wide or {}).get("radius") or "", "members": members, "partners": partner_rows, "winner": w, "routers": routers, "taptap": taptap,
            "events": list(TeamEvent.objects.select_related("peer")[:30]),
            "mine": Voucher.objects.exclude(ros_extra__has_key="home").count(),
            "stepped_down": _stepped_down(t), "service_ok": bool(t.last_tick and (timezone.now() - t.last_tick).total_seconds() < 15)}
