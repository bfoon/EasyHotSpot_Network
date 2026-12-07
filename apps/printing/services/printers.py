"""Printers on the print server: create / update / remove queues, live state, supplies, discovery."""
import logging

from django.utils import timezone

from agent.client import AgentError

from ..models import Printer, PrintSettings
from .pipeline import agent

log = logging.getLogger("ehs.printing")


def provision(printer):
    """Make CUPS match the Printer row.  Returns an error string ('' when fine)."""
    try:
        if printer.is_pool:
            members = list(printer.members.values_list("name", flat=True))
            if not members:
                raise AgentError("A follow-me pool needs at least one member printer")
            agent("print_class", name=printer.name, members=members, info=printer.display_name,
                  location=printer.location, shared=printer.shared, timeout=120)
        else:
            if not printer.device_uri:
                raise AgentError("Device address (URI) is empty")
            agent("print_add", name=printer.name, uri=printer.device_uri, model=printer.driver or "everywhere",
                  info=printer.display_name, location=printer.location, shared=printer.shared, timeout=180)
        agent("print_modify", name=printer.name, accepting=printer.enabled, enabled=printer.enabled)
        printer.installed, printer.last_error = True, ""
    except AgentError as exc:
        printer.last_error = str(exc)[:300]
    Printer.objects.filter(pk=printer.pk).update(installed=printer.installed, last_error=printer.last_error)
    if not printer.last_error:
        sync_state()
    return printer.last_error


def remove(printer):
    try:
        agent("print_remove", name=printer.name)
    except AgentError as exc:
        if "not exist" not in str(exc).lower() and "unknown" not in str(exc).lower():
            return str(exc)
    return ""


def sync_state():
    """Copy live CUPS state (status, supplies, queue length, model) onto the Printer rows."""
    try:
        live = {p["name"]: p for p in agent("print_printers", timeout=30)}
    except AgentError as exc:
        return {"error": str(exc)}
    now = timezone.now()
    for p in Printer.objects.all():
        lp = live.get(p.name)
        if lp is None:
            if p.installed:
                Printer.objects.filter(pk=p.pk).update(installed=False, state="missing",
                                                       state_message="Queue not on the print server — press Save to recreate")
            continue
        reasons = lp.get("reasons") or []
        reasons = reasons if isinstance(reasons, list) else [reasons]
        # "-report" reasons are informational (e.g. a printer's conformance notes); warnings/errors matter
        msg = lp.get("message") or ", ".join(r.replace("-warning", "").replace("-error", "").replace("-", " ")
                                             for r in reasons if r and r != "none" and not r.endswith("-report")
                                             and not r.startswith("cups-"))
        Printer.objects.filter(pk=p.pk).update(
            installed=True, state=lp.get("state", ""), state_message=msg[:200], markers=lp.get("markers") or [],
            queued=lp.get("queued") or 0, model_name=(lp.get("model") or "")[:120], last_seen=now)
    return {"printers": len(live), "unmanaged": sorted(set(live) - set(Printer.objects.values_list("name", flat=True)))}


def health_alerts():
    st = PrintSettings.get()
    try:
        from apps.monitoring.services import notify
    except ImportError:
        return 0
    n = 0
    for p in Printer.objects.filter(enabled=True, kind="printer"):
        low = p.low_markers(st.low_toner_pct)
        if low:
            names = ", ".join(f"{m['name']} {m['level']}%" for m in low)
            notify("warning", "printing", f"{p} is low on supplies", f"{p} ({p.location or 'no location'}): {names}",
                   dedupe_minutes=24 * 60)
            n += 1
        if p.state == "stopped" or (p.state_message and any(w in p.state_message.lower() for w in
                                                             ("jam", "offline", "unreachable", "error", "door"))):
            notify("warning", "printing", f"{p} needs attention", p.state_message or "Printer stopped",
                   dedupe_minutes=120)
            n += 1
    return n
