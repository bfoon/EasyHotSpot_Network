from celery import shared_task


def _here():
    """In a RADIUS team that shows one face to TapTap, only the main runs the link (apps/team)."""
    try:
        from apps.team.engine import taptap_here
        return taptap_here()
    except Exception:
        return True


@shared_task
def taptap_heartbeat():
    from .link import poll
    if not _here():
        return "standby: the team's main holds the TapTap link"
    try:   # once: TapTap reads the box's table and puts every member's and code's time right (apps/taptap/clock.py)
        from .clock import announce_once
        announce_once()
    except Exception:
        pass
    return poll()


@shared_task
def taptap_fleet():
    """Fleet check-in (apps/taptap/fleet.py): every box checks in for itself — teams included — when it is due, and
    at once when a help request or an answer waits to be sent."""
    from .fleet import checkin
    r = checkin()
    return "checked in" if r else "not due"


@shared_task
def fleet_checkin_now():
    """Something the owner did must reach TapTap now (an order for a module): check in at once."""
    from .fleet import checkin
    r = checkin(force=True)
    return "checked in" if r else "could not check in"


@shared_task
def apply_after_taptap():
    from apps.core.services.apply import apply_config
    rec = apply_config(safe=False)
    return rec.status


@shared_task
def ros_scheduler_tick():
    """Runs /system scheduler entries (added by TapTap or over the API) like RouterOS does."""
    import time as _t
    from .link import _fetcher, run_link_script, _after, _session
    from .models import RosObject, TapTapLink
    from .ros.values import parse_duration
    if not _here():
        return 0
    now = int(_t.time())
    link = TapTapLink.get()
    fetch = _fetcher(_session(link), link, {}, []) if link.enabled and link.token else None
    ran = 0
    for obj in RosObject.objects.filter(path="/system/scheduler"):
        d = dict(obj.data)
        if str(d.get("disabled", "false")) in ("true", "yes"):
            continue
        interval = parse_duration(str(d.get("interval", "0s"))) or 0
        last = int(d.get("_last", 0) or 0)
        startup = str(d.get("start-time", "")) == "startup"
        if (interval and now - last >= interval) or (not interval and not last and not startup):
            d["_last"] = now
            d["run-count"] = str(int(d.get("run-count", 0) or 0) + 1)
            d["next-run"] = ""
            obj.data = d
            obj.save(update_fields=["data"])
            it, err = run_link_script(str(d.get("on-event", "")), fetch, peer="scheduler")
            if err:
                import logging
                logging.getLogger("ehs.taptap").warning("scheduler %s: %s", d.get("name"), err)
            _after(it.after)
            ran += 1
            if not interval:      # a one-shot entry (no interval) runs once
                obj.data = {**d, "disabled": "true"}
                obj.save(update_fields=["data"])
    return ran


@shared_task
def taptap_handoffs():
    """TapTap's changes for the routers the box is the brain of (apps/taptap/handoff.py): decided and run in the
    background — a version before and after takes a few seconds per router."""
    from .handoff import process
    return process()
