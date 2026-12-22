import contextlib
import logging

from celery import shared_task
from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")


def _mine(routers):
    """The routers whose chores are this box's: all of them, or — in a RADIUS team — the ones that ask this box
    first (apps/team). Two boxes never push copies, portals or blocks to the same router."""
    try:
        from apps.team.engine import owns
    except Exception:
        return list(routers)
    return [mt for mt in routers if owns(mt)]


def _parallel(items, fn, workers=6, budget=50):
    """Run fn for each item in threads; a result that isn't back within the budget is left for the next minute."""
    import concurrent.futures

    from django.db import connection

    def run(x):
        try:
            return fn(x)
        except Exception as e:                       # one router's trouble never stops the rest
            log.warning("poll %s: %s", getattr(x, "name", x), e)
            return {}
        finally:
            connection.close()                       # this thread's own database connection
    if not items:
        return []
    if len(items) == 1:
        return [fn(items[0])]
    out = []
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(items)), thread_name_prefix="mt-poll")
    futs = [ex.submit(run, x) for x in items]
    try:
        for f in concurrent.futures.as_completed(futs, timeout=budget):
            out.append(f.result())
    except concurrent.futures.TimeoutError:
        log.warning("poll: %d router(s) still busy after %s s — carried on", sum(not f.done() for f in futs), budget)
    ex.shutdown(wait=False, cancel_futures=True)
    return out


def _poll_one(mt, now):
    """One router's minute on ONE login (routeros.session): every job below used to log in again by itself. The
    page menus are read in the same trip and kept, so the router's page opens without waiting for the router."""
    from .services import routeros
    with routeros.session(mt):
        out = _poll_one_jobs(mt, now)
        if out.get(mt.name) == "online":
            try:
                routeros.snapshot(mt, routeros.SNAP_PAGE, max_age=30)
            except Exception as e:
                log.info("snapshot of %s: %s", mt.name, e)
            try:   # the router that gives the box's customers the internet: its lines and who is on which, for TapTap
                from .services import upstream
                upstream.poll_part(mt)
            except Exception as e:
                log.info("upstream of %s: %s", mt.name, e)
            try:   # every ten minutes: the router's members and IP bindings come in (apps/hotspot/services/member_sync)
                from apps.hotspot.services.member_sync import poll_part as members_part
                members_part(mt)
            except Exception as e:
                log.info("members of %s: %s", mt.name, e)
    return out


def _poll_one_jobs(mt, now):
    """One router's minute: health, sessions, vouchers, protection… → its part of poll()'s answer."""
    from apps.monitoring.models import MetricSample

    from .services import brain, netflow, protect, routeros, vouchers
    out = {}
    try:
        info = routeros.probe(mt)
        for k in ("cpu", "mem", "hotspot_users"):
            MetricSample.objects.create(key=f"mt:{mt.pk.hex[:8]}:{k}", ts=now, value=float(info[k] or 0))
        out[mt.name] = "online"
    except Exception as e:
        from .services import locate
        mt.status = "offline" if "reach" in str(e) or "answer" in str(e) else "error"
        mt.error = str(e)[:300]
        mt.save(update_fields=["status", "error", "updated"])
        out[mt.name] = mt.error
        # gone from its address (a new DHCP lease, or another router answers there): find it again
        if isinstance(e, locate.WrongRouter) or any(w in str(e) for w in ("reach", "answer", "refused")):
            try:
                locate.lost(mt, e)
                hit = locate.search(mt)
                if hit:
                    mt.refresh_from_db()
                    out[mt.name] = "online"
                    out.setdefault("moved", {})[mt.name] = {"to": hit[0], "how": hit[1]}
            except Exception as e2:
                log.warning("looking for %s: %s", mt.name, e2)
    if mt.mode == "hotspot":
        brain.lost_sessions(mt, minutes=5)
    if mt.mode == "hotspot" and mt.connected and out[mt.name] == "online" and now.minute % 5 == 2:
        try:                                             # the box got a new address (DHCP): follow it
            fresh = routeros.box_address(mt)
            if fresh != mt.box_address:
                log.warning("box address towards %s changed %s → %s: updating the router", mt.name,
                            mt.box_address, fresh)
                routeros.connect(mt)
                from .services.locate import sync_firewall
                sync_firewall()
        except Exception as e:
            log.warning("box address check on %s: %s", mt.name, e)
    if mt.mode == "hotspot" and out[mt.name] == "online" and now.minute % 10 == 4:
        from .services import keeper                     # dropped customers back in by themselves (on unless
        keeper.ensure(mt)                                # switched off by hand; put back if removed)
    vo = vouchers.options(mt)
    if mt.mode == "hotspot" and out[mt.name] == "online":
        try:
            vouchers.read_active(mt)                     # logins the router approved itself (no accounting)
            first = not (mt.setup or {}).get("voucher_guard") and not (mt.setup or {}).get("voucher_guard_error")
            if first or now.minute % 5 == 3:            # a router seen for the first time: at once
                from .services import vguard
                try:
                    g = vguard.sweep(mt, now)            # ended codes off, usage it counted on the codes
                    if first:
                        out.setdefault("voucher_guard", {})[mt.name] = g.get("first_look")
                    if (mt.setup or {}).get("voucher_guard_error"):
                        mt.setup.pop("voucher_guard_error", None)
                        type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
                except Exception as e:
                    log.warning("voucher guard on %s: %s", mt.name, e)
                    mt.setup = {**(mt.setup or {}), "voucher_guard_error": {"at": now.isoformat(), "error": str(e)[:300]}}
                    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
                mt.refresh_from_db(fields=["setup"])
            if vouchers.needs_sync(mt) and (now.minute % 5 == 0 or first):
                try:
                    vouchers.sync(mt, wait=0)            # limits kept to what's left; used-up codes taken away
                except vouchers.SyncBusy:
                    pass                                 # a person's save is running: it does the same
        except Exception as e:
            log.warning("vouchers on %s: %s", mt.name, e)
    if mt.flows_on and (mt.setup or {}).get("flow_mode") == "counters" and out[mt.name] == "online":
        try:
            netflow.poll_counters(mt, now)
        except Exception as e:
            log.warning("counters on %s: %s", mt.name, e)
    if ((mt.setup or {}).get("footprint") or {}).get("trials") and out[mt.name] == "online":
        try:                                             # "try without it": switched back on when the time is up
            from .services import footprint
            footprint.restore_due(mt)
        except Exception as e:
            log.warning("footprint trials on %s: %s", mt.name, e)
    if mt.shield_on and out[mt.name] == "online":
        try:
            protect.harvest(mt)                          # attackers the router caught → Shield
            if now.minute % 5 == 0:
                protect.sync_lists(mt)                   # safety net; blocks are pushed as they happen
        except Exception as e:
            log.warning("shield on %s: %s", mt.name, e)
    if (mt.balance or {}).get("wans") and out[mt.name] == "online" and now.minute % 5 == 1:
        try:                                             # a DHCP line got a new gateway: our routes follow
            from .services import balance
            moved = balance.follow(mt)
            if moved:
                out.setdefault("balance", {})[mt.name] = moved
        except Exception as e:
            log.warning("load balancing on %s: %s", mt.name, e)
    if out[mt.name] == "online" and now.hour == 4 and now.minute == 17:
        try:                                             # the nightly security check (findings feed the advisor)
            from .services import audit as rcheck
            rcheck.check(mt)
        except Exception as e:
            log.warning("security check on %s: %s", mt.name, e)
    return out


@shared_task
def poll():
    """Once a minute: one short API login per router for its health; close sessions whose router went silent."""
    from .models import MikroTik
    now = timezone.now()
    out = {}
    if now.minute % 30 == 7:
        with contextlib.suppress(Exception):
            from .services.locate import sync_firewall
            sync_firewall(force=True)
    # every router at once (each in its own thread): one slow or unreachable router never holds up the others,
    # and the whole minute's work fits in the minute
    routers = _mine(MikroTik.objects.filter(enabled=True))
    for part in _parallel(routers, lambda mt: _poll_one(mt, now)):
        for k, v in part.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k].update(v)
            else:
                out[k] = v
    if routers and now.minute % 10 == 6:          # another DHCP server on a customer network: found and stopped
        with contextlib.suppress(Exception):
            watch_dhcp.delay()
    if routers and now.minute % 10 == 8:          # Router Doctor: captive page, addresses, internet, vouchers, Wi-Fi
        with contextlib.suppress(Exception):
            router_doctor_sweep.delay()
    if routers and now.minute % 10 == 3:          # TapTap's login addresses (login.wifi …) stay on the routers
        with contextlib.suppress(Exception):
            keep_login_names.delay()
    try:                       # the portal routers take from the box: send it again where it changed (prices, TapTap …)
        from .services import portal
        pushed = portal.push_due(reason="the box's portal changed") if routers else None
        if pushed:
            out["portal"] = pushed
        for mt in _mine(MikroTik.objects.filter(enabled=True, mode="hotspot", portal_source__in=("box", "copy"), portal_guard=True)):
            if out.get(mt.name) != "online" or not portal.guard_due(mt, now):
                continue
            try:                                             # the portal guard: is it still the box's portal?
                g = portal.guard(mt)
                if g in ("restored", "replaced"):
                    out.setdefault("guard", {})[mt.name] = g
            except Exception as e:
                mt.portal_state = {**(mt.portal_state or {}), "error": portal._clean_error(e),
                                   "tried": timezone.now().isoformat()}
                mt.save(update_fields=["portal_state", "updated"])
                log.warning("portal guard on %s: %s", mt.name, e)
    except Exception as e:
        log.warning("customer portals on routers: %s", e)
    return out


@shared_task
def push_blocks():
    """The box's blocklist → every protected router (only the differences travel)."""
    from django.core.cache import cache

    from .models import MikroTik
    from .services import protect
    cache.delete("mikrotik:push-blocks")
    want = protect.wanted()
    done = {}
    for mt in _mine(MikroTik.objects.filter(enabled=True, shield_on=True)):
        try:
            done[mt.name] = protect.sync_lists(mt, want)
        except Exception as e:
            done[mt.name] = str(e)
    return done


@shared_task
def refresh_threats():
    from .models import MikroTik
    from .services import protect
    if not MikroTik.objects.filter(shield_on=True, shield__threats=True).exists():
        return "not used"
    n = protect.refresh_threats()
    push_blocks()
    return n


@shared_task
def flows_cleanup():
    from .services import netflow
    return netflow.cleanup()



@shared_task
def sync_vouchers(pk=None):
    """Send the routers that keep copies only what changed."""
    from django.core.cache import cache

    from .models import MikroTik
    from .services import vouchers
    cache.delete("mikrotik:voucher-sync")
    q = MikroTik.objects.filter(enabled=True, mode="hotspot")
    if pk:
        q = q.filter(pk=pk)
    out = {}
    for mt in _mine(q):
        if not vouchers.needs_sync(mt):
            continue
        try:
            r = vouchers.sync(mt)
            out[mt.name] = {k: r[k] for k in ("added", "updated", "removed", "copies")}
        except Exception as e:
            out[mt.name] = str(e)
            mt.setup = {**(mt.setup or {}), "vouchers_sync": {**(mt.setup or {}).get("vouchers_sync", {}),
                                                               "error": str(e)[:300], "at": timezone.now().isoformat()}}
            mt.save(update_fields=["setup", "updated"])
    return out


@shared_task
def relocate(pk, deep=False):
    """Something says this router is at another address now (its RADIUS packets, its own call): check, and
    follow it if it really moved."""
    from .models import MikroTik
    from .services import locate, routeros
    mt = MikroTik.objects.filter(pk=pk, enabled=True).first()
    if not mt:
        return None
    try:
        routeros.probe(mt)                  # still answering where it was: the hint was another address of it
        return {"at": mt.host, "moved": False}
    except Exception as e:
        locate.lost(mt, e)
    hit = locate.find(mt, deep=deep)
    if not hit:
        return {"at": mt.host, "moved": False, "found": False}
    ip, how, fp = hit
    locate.moved(mt, ip, how, fp)
    return {"at": ip, "moved": True, "how": how}


@shared_task
def find_router(pk):
    """The router page's "Find it now"."""
    from .models import MikroTik
    from .services import locate
    mt = MikroTik.objects.get(pk=pk)
    hit = locate.search(mt, force=True)
    return {"to": hit[0], "how": hit[1]} if hit else None


@shared_task
def evict_codes(codes=None):
    """Codes that just ended (or were given again as new) leave every router now."""
    from django.core.cache import cache

    from .services import vguard
    pend = list(codes or []) + list(cache.get("guard:evict") or [])
    cache.delete("guard:evict")
    cache.delete("guard:evict:queued")
    return vguard.evict(pend)


@shared_task
def guard_sweep(pk=None):
    """The voucher guard's look at the routers, now (the guard page's button)."""
    from .models import MikroTik
    from .services import vguard
    out = {}
    q = MikroTik.objects.filter(enabled=True, mode="hotspot")
    if pk:
        q = q.filter(pk=pk)
    for mt in _mine(q):
        try:
            out[mt.name] = vguard.sweep(mt)
        except Exception as e:
            out[mt.name] = {"error": str(e)[:200]}
    return out


@shared_task
def push_portals(reason=""):
    """The box's customer page changed (TapTap sent a new one, another design was picked): copy it to the routers."""
    from django.core.cache import cache

    from .services import portal
    cache.delete("mikrotik:portal:push")
    return portal.push_due(reason=reason or "the box's page changed")


# ------------------------------------------------------------------ configuration versions
@shared_task
def watch_configs():
    """Every two minutes: each router's change history → a version when it moved; jobs waiting on a router."""
    from .models import ConfigJob, MikroTik
    from .services import versions
    for job in ConfigJob.objects.filter(state="watching").select_related("router"):
        if (timezone.now() - job.updated).total_seconds() > 60:      # the job's own wait is over: look again
            with contextlib.suppress(Exception):
                versions.follow_up(job)
    routers = _mine(MikroTik.objects.filter(enabled=True, versions_on=True).exclude(status="new"))
    out = _parallel(routers, lambda mt: {mt.name: bool((versions.watch(mt) or {}).get("sha"))}, workers=4, budget=100)
    return {k: v for d in out for k, v in (d or {}).items()}


@shared_task
def capture_config(pk, reason="", by=""):
    from .models import MikroTik
    from .services import versions
    mt = MikroTik.objects.filter(pk=pk).first()
    if not mt or not mt.versions_on:
        return None
    try:
        r = versions.capture(mt, reason=reason, by=by)
    except versions.VersionError as e:
        return {"error": str(e)}
    if r.get("busy"):                                   # another capture holds it: try once more a bit later
        capture_config.apply_async(args=[pk, reason, by], countdown=30)
    return {"sha": r.get("sha")}


@shared_task(soft_time_limit=1800)
def run_config_job(pk):
    from .models import ConfigJob
    from .services import versions
    job = ConfigJob.objects.filter(pk=pk).select_related("router", "source").first()
    if job and job.state == "queued":
        versions.run(job)


@shared_task
def keep_login_names():
    """TapTap's login addresses (login.wifi …) on every hotspot router — run when TapTap sends them and every
    10 minutes, so a name removed on the router comes back. Also refreshes what TapTap is shown of each
    router's hotspot (its login address)."""
    from .models import MikroTik
    from .services import portal_doctor, routeros
    out = {}

    def one(mt):
        said = []
        with routeros.api(mt, timeout=20) as c:
            servers = routeros._rows(c, "/ip/hotspot")
            ifaces = {s.get("interface") for s in servers if str(s.get("disabled", "false")) not in ("true", "yes")}
            portal_doctor.remember_hotspot(mt, servers, routeros._rows(c, "/ip/hotspot/profile"),
                                           routeros._rows(c, "/ip/address"))
            portal_doctor.login_names(c, mt, lambda st, t, d="": said.append(f"{st}: {t} {d}".strip()), True, ifaces)
        return {mt.name: said}

    def look(mt):                                           # Watch only: read what its hotspot is, change nothing
        try:
            with routeros.api(mt, timeout=20) as c:
                portal_doctor.remember_hotspot(mt, routeros._rows(c, "/ip/hotspot"),
                                               routeros._rows(c, "/ip/hotspot/profile"), routeros._rows(c, "/ip/address"))
        except Exception as e:                              # noqa: BLE001 — read again in 10 minutes
            log.info("hotspot view of %s: %s", mt.name, e)
        return {}

    for part in _parallel(_mine(MikroTik.objects.filter(enabled=True, mode="hotspot")), lambda mt: _safe(one, mt)):
        out.update(part)
    for part in _parallel(_mine(MikroTik.objects.filter(enabled=True).exclude(mode="hotspot")), look):
        out.update(part or {})
    return out


def _safe(fn, mt):
    try:
        return fn(mt)
    except Exception as e:                                  # noqa: BLE001
        log.warning("login addresses on %s: %s", mt.name, e)
        return {mt.name: [f"error: {e}"]}


@shared_task
def router_doctor_sweep():
    """Every 10 minutes: every router examined by Router Doctor (services/router_doctor.py) — the safe fixes made
    where the router's self-healing may act, everything new on System › Self-healing's timeline."""
    from .services import router_doctor
    return router_doctor.sweep()


@shared_task
def watch_dhcp():
    """Every hotspot router: another DHCP server on its customers' network is found (MAC, maker, port, address),
    and administrators notified without blocking (services/dhcp_watch.py)."""
    from .models import MikroTik
    from .services import dhcp_watch
    out = {}

    def one(mt):
        r = dhcp_watch.scan(mt, fix=True)
        return {mt.name: [f"{x['mac']} {x['vendor']} on {x['port']} {x['ip']}".strip() for x in r["rogues"]]}

    for part in _parallel(_mine(MikroTik.objects.filter(enabled=True, mode="hotspot")), lambda mt: _safe(one, mt)):
        out.update(part)
    return out
