"""
The job pipeline — run every two seconds by ehs-printd.

  CUPS holds the job ──► ingest: count pages from the spool (real colour pages, ink coverage), find the
  computer, user, department; apply policies (force duplex / grayscale, size limit); price it
  ──► decide: print now (direct) or wait for a PIN / voucher / approval / top-up
  ──► release: take the money (department chargeback, user balance or voucher) and let CUPS print
  ──► follow-up: printed, cancelled, failed (failed jobs are refunded automatically)
"""
import datetime
import logging
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from agent.client import AgentError
from agent.client import call as agent_call

from ..models import (Computer, PrintJob, PrintSettings, PrintTransaction, Printer, PrintUser, PrintVoucher,
                      month_start, new_pin)
from . import pricing

log = logging.getLogger("ehs.printing")
ACTIVE = ("new", "waiting", "released")


MARKET_USER = "ehs-market"


class ReleaseError(ValueError):
    pass


def agent(cmd, timeout=60, **kw):
    return agent_call(cmd, timeout=timeout, **kw)


# ======================================================================== ingest
def _match_computer(host):
    if not host or host in ("localhost", "127.0.0.1", "::1"):
        return None
    c = Computer.objects.filter(ip=host).order_by("-last_seen").first() if _is_ip(host) else None
    if c is None:
        short = host.split(".")[0]
        c = Computer.objects.filter(Q(hostname__iexact=host) | Q(hostname__iexact=short)).order_by("-last_seen").first()
    return c


def _is_ip(v):
    import ipaddress
    try:
        ipaddress.ip_address(v)
        return True
    except ValueError:
        return False


def _user_for(username, st, computer=None):
    if not username or username in ("root", "anonymous", "web", "guest", "lp"):
        return None
    u = PrintUser.objects.filter(username__iexact=username).first()
    if u is None and st.auto_users:
        dept = computer.department if computer else None
        try:
            u = PrintUser.objects.create(username=username[:80], department=dept)
        except IntegrityError:
            u = PrintUser.objects.filter(username__iexact=username).first()
    return u


def ingest(cj, st=None, source=None, client_ip=None, user=None):
    """Create the PrintJob for a CUPS job (idempotent)."""
    st = st or PrintSettings.get()
    created = int(cj.get("created") or 0)
    existing = PrintJob.objects.filter(cups_id=cj["id"], cups_created=created).first()
    if existing:
        return existing
    printer = Printer.objects.filter(name=cj.get("printer")).first()
    computer = _match_computer(cj.get("host"))
    if user is None:
        user = _user_for(cj.get("user"), st, computer)
    dept = (user.department if user and user.department_id else None) or (computer.department if computer else None)
    office = (dept.office if dept and dept.office_id else None) or (computer.office if computer else None) \
        or (dept.root().office if dept else None)
    try:
        info = agent("print_inspect", job_id=cj["id"], analyse=st.smart_colour)
    except AgentError as exc:
        log.warning("inspect job %s: %s", cj["id"], exc)
        info = {"pages": cj.get("impressions") or 1, "colour_pages": None}
    pages = int(info.get("pages") or cj.get("impressions") or 1)
    colour_req = cj.get("color_mode") not in ("monochrome", "process-monochrome", "bi-level")
    colour_pages = info.get("colour_pages")
    if not colour_req:
        colour_pages = 0
    elif colour_pages is None or not st.smart_colour:
        colour_pages = pages if (printer is None or printer.is_colour or printer.is_pool) else 0
    job = PrintJob(cups_id=cj["id"], cups_created=created, printer=printer, queue=cj.get("printer") or "",
                   title=(cj.get("name") or "")[:200], username=(cj.get("user") or "")[:80],
                   host=(cj.get("host") or "")[:120], user=user, computer=computer, department=dept, office=office,
                   source=source or ("phone" if not computer and cj.get("host") not in ("localhost", "") and
                                     any(f in str(cj.get("formats")) for f in ("image/urf", "image/jpeg")) else "driver"),
                   client_ip=client_ip, kind=",".join(info.get("kinds") or [])[:12], pages=pages,
                   colour_pages=colour_pages, copies=max(1, int(cj.get("copies") or 1)),
                   duplex=str(cj.get("sides") or "").startswith("two-sided"), colour_requested=colour_req,
                   coverage=info.get("avg_coverage"), bytes=int(info.get("bytes") or 0))
    _apply_policies(job, printer, user)
    pricing.compute(job, printer, st)
    try:
        with transaction.atomic():
            job.save()
    except IntegrityError:
        return PrintJob.objects.get(cups_id=cj["id"], cups_created=created)
    if computer:
        Computer.objects.filter(pk=computer.pk).update(last_seen=timezone.now())
    if user:
        PrintUser.objects.filter(pk=user.pk).update(last_print=timezone.now())
    return job


def _apply_policies(job, printer, user):
    forced = {}
    if printer is not None:
        if (printer.force_mono or (user is not None and not user.allow_colour)) and job.colour_requested:
            forced["print-color-mode"] = "monochrome"
            job.colour_pages, job.colour_requested = 0, False
        if printer.duplex and not job.duplex and job.pages > 1 and (
                printer.force_duplex or (printer.duplex_over and job.pages >= printer.duplex_over)):
            forced["sides"] = "two-sided-long-edge"
            job.duplex = True
    job.forced = forced


# ======================================================================== decide
def _payer(job):
    p, u, c, d = job.printer, job.user, job.computer, job.department
    if p is not None and p.mode == "voucher":
        return "voucher"
    if job.source == "web" and u is None and job.price > 0:
        return "voucher"                  # anonymous upload from a phone / hotspot: pay to print
    if u is not None and u.billing == "free":
        return "none"
    if u is not None and u.billing == "prepaid":
        return "user"
    if u is not None and u.billing == "department":
        return "department" if d else "user"
    if c is not None and c.billing:
        return "department" if (d and d.billing) else ("user" if u else "voucher")
    if c is None and d is not None and d.billing:
        return "department"
    return "none"


def _quota_problem(job):
    """Monthly quotas and budgets.  Returns a reason, or ''."""
    start = timezone.make_aware(datetime.datetime.combine(month_start(), datetime.time()))
    done = PrintJob.objects.filter(created__gte=start, state__in=("released", "printed")).exclude(pk=job.pk)
    if job.user and job.user.monthly_pages:
        used = done.filter(user=job.user).aggregate(n=Sum("impressions"))["n"] or 0
        if used + job.impressions > job.user.monthly_pages:
            return f"Monthly quota reached ({used} of {job.user.monthly_pages} pages used)"
    d = job.department
    if d is not None and (d.monthly_pages or d.monthly_budget):
        mine = done.filter(department_id__in=d.family_ids())
        if d.monthly_pages:
            used = mine.aggregate(n=Sum("impressions"))["n"] or 0
            if used + job.impressions > d.monthly_pages:
                return f"{d.name}: monthly page quota reached ({used}/{d.monthly_pages})"
        if d.monthly_budget and job.payer == "department":
            spent = mine.aggregate(n=Sum("charged"))["n"] or Decimal(0)
            if spent + job.price > d.monthly_budget:
                return f"{d.name}: monthly budget reached ({spent:.2f} of {d.monthly_budget:.2f})"
    return ""


def _unique_pin(length):
    for _ in range(50):
        pin = new_pin(length)
        if not PrintJob.objects.filter(pin=pin, state="waiting").exists() and not PrintUser.objects.filter(pin=pin).exists():
            return pin
    return new_pin(length + 1)


def decide(job, st=None):
    st = st or PrintSettings.get()
    p = job.printer
    job.payer = _payer(job)
    job.billable = job.payer != "none"
    reasons = []
    if p is None:
        reasons.append("Printer not managed by EasyHotSpot — release it from the print queue")
    elif not p.enabled:
        reasons.append("Printer is switched off in EasyHotSpot")
    if p is not None and p.max_job_pages and job.impressions > p.max_job_pages:
        return deny(job, f"Too large: {job.impressions} pages (limit {p.max_job_pages})")
    if job.user is not None and not job.user.active:
        return deny(job, "User is blocked from printing")
    if job.computer is not None and not job.computer.approved:
        reasons.append("Computer waiting for approval")
    q = _quota_problem(job)
    if q:
        reasons.append(q + " — pay with a voucher or ask for approval")
    if job.payer == "user" and job.user and job.user.balance < job.price:
        reasons.append(f"Balance too low ({job.user.balance:.2f}) — top up or pay with a voucher")
    mode = p.mode if p is not None else "direct"
    needs_release = mode in ("pin", "voucher") or (p is not None and p.is_pool)
    if reasons or needs_release:
        job.state = "waiting"
        job.reason = "; ".join(reasons)
        if not job.pin:
            job.pin = _unique_pin(st.pin_length)
        job.save()
        if st.pin_in_job_name and job.pin:
            try:
                agent("print_set", job_id=job.cups_id, options={"job-name": f"PIN {job.pin} · {job.title}"[:200]})
            except AgentError:
                pass
        return job
    job.save()
    try:
        return release(job, by="auto")
    except (ReleaseError, AgentError) as exc:
        job.refresh_from_db()
        job.state, job.reason = "waiting", str(exc)[:200]
        job.pin = job.pin or _unique_pin(st.pin_length)
        job.save(update_fields=["state", "reason", "pin", "updated"])
        return job


def redecide(job):
    """Run the rules again (after approving a computer, a top-up, a quota change)."""
    if job.state != "waiting":
        return job
    job.state, job.reason = "new", ""
    job.save(update_fields=["state", "reason", "updated"])
    return decide(job)


def deny(job, reason):
    try:
        agent("print_cancel", job_id=job.cups_id)
    except AgentError as exc:
        log.warning("cancel denied job %s: %s", job.cups_id, exc)
    job.state, job.reason = "denied", reason[:200]
    job.finished_at = timezone.now()
    job.save()
    return job


# ======================================================================== release
def release(job, *, by="auto", voucher=None, at_printer=None, override=False, actor=None):
    """Take payment (if any) and let the job print.  Raises ReleaseError with a message for the user."""
    with transaction.atomic():
        job = PrintJob.objects.select_for_update(of=("self",)).select_related("printer", "user", "department", "computer").get(pk=job.pk)
        if job.state not in ("new", "waiting"):
            raise ReleaseError(f"This job is already {job.get_state_display().lower()}.")
        if job.computer_id and not job.computer.approved and not override:
            raise ReleaseError("This computer is waiting for approval by IT.")
        target = None
        if job.printer is not None and job.printer.is_pool:
            points = job.printer.release_points()
            target = at_printer if at_printer in points else (points[0] if override and points else None)
            if target is None:
                raise ReleaseError("Choose the printer you are standing at.")
        payer = job.payer
        if voucher is not None:
            payer = "voucher"
        elif payer == "voucher" and not override:
            raise ReleaseError("Enter a print voucher to pay for this job.")
        if not override and job.reason and "quota" in job.reason.lower() and voucher is None:
            raise ReleaseError(job.reason)
        if not override and job.reason and "budget" in job.reason.lower() and voucher is None:
            raise ReleaseError(job.reason)
        charged = Decimal(0)
        if payer == "voucher" and voucher is not None:
            v = PrintVoucher.objects.select_for_update().get(pk=voucher.pk)
            if not v.usable():
                raise ReleaseError("This voucher is used up, expired or blocked.")
            need = pricing.voucher_need(job, v)
            if v.balance < need:
                raise ReleaseError(f"Voucher has {v.balance:g} {v.unit} left — this job needs {need:g}.")
            now = timezone.now()
            v.balance -= need
            v.last_used = now
            if not v.first_used:
                v.first_used = now
                if v.valid_days:
                    v.expires_at = now + datetime.timedelta(days=v.valid_days)
            v.save()
            job.voucher, job.voucher_units = v, need
            charged = job.price
            PrintTransaction.objects.create(kind="charge", amount=-job.price, voucher=v, job=job, user=job.user,
                                            department=job.department, note=f"{need:g} {v.unit} from voucher")
        elif payer == "user" and job.user is not None:
            u = PrintUser.objects.select_for_update().get(pk=job.user_id)
            if u.balance < job.price and not override:
                raise ReleaseError(f"Balance too low ({u.balance:.2f}); this job costs {job.price:.2f}.")
            u.balance -= job.price
            u.save(update_fields=["balance", "updated"])
            charged = job.price
            PrintTransaction.objects.create(kind="charge", amount=-job.price, user=u, job=job, department=job.department)
        elif payer == "department":
            charged = job.price
            PrintTransaction.objects.create(kind="charge", amount=-job.price, department=job.department, user=job.user,
                                            job=job, note="Chargeback")
        job.payer, job.charged = payer, charged
        job.billable = payer != "none"
        job.state, job.released_at, job.released_by = "released", timezone.now(), by[:60]
        job.printed_on = target or job.printer
        job.save()
        agent("print_release", job_id=job.cups_id, options=job.forced or {},
              move_to=target.name if target is not None else None)
    if actor is not None:
        from apps.core.models import audit
        audit(actor, "print_release", job, by=by, override=override)
    return job


def cancel(job, by="admin", refund=True):
    try:
        agent("print_cancel", job_id=job.cups_id)
    except AgentError as exc:
        if "not found" not in str(exc).lower():
            raise
    with transaction.atomic():
        job = PrintJob.objects.select_for_update().get(pk=job.pk)
        if job.state in ("released",) and refund and job.charged:
            _refund(job, f"Cancelled by {by}")
        if job.state in ACTIVE:
            job.state = "canceled"
            job.reason = f"Cancelled by {by}"[:200]
            job.finished_at = timezone.now()
            job.save()
    return job


def _refund(job, note):
    amount = job.charged
    if not amount and not job.voucher_units:
        return
    if job.payer == "voucher" and job.voucher_id:
        v = PrintVoucher.objects.select_for_update().get(pk=job.voucher_id)
        v.balance += job.voucher_units
        v.save(update_fields=["balance", "updated"])
    elif job.payer == "user" and job.user_id:
        u = PrintUser.objects.select_for_update().get(pk=job.user_id)
        u.balance += amount
        u.save(update_fields=["balance", "updated"])
    PrintTransaction.objects.create(kind="refund", amount=amount, user=job.user, department=job.department,
                                    voucher=job.voucher, job=job, note=note[:200])
    job.charged = Decimal(0)


def refund(job, by="admin"):
    with transaction.atomic():
        job = PrintJob.objects.select_for_update().get(pk=job.pk)
        _refund(job, f"Refunded by {by}")
        job.save()
    return job


# ======================================================================== the loop
def _key(cj):
    return (int(cj["id"]), int(cj.get("created") or 0))


def tick():
    st = PrintSettings.get()
    try:
        live = agent("print_jobs", which="not-completed", timeout=30)
    except AgentError as exc:
        return {"error": str(exc)}
    seen, new = set(), 0
    for cj in live:
        if cj.get("user") == MARKET_USER:        # Print near you: paid and released by its own order
            continue
        job = PrintJob.objects.filter(cups_id=cj["id"], cups_created=int(cj.get("created") or 0)).first()
        if job is None:
            job = ingest(cj, st)
            new += 1
        seen.add(job.pk)
        if job.state == "new":
            decide(job, st)
        elif job.state == "waiting" and cj.get("state") not in ("held", "pending"):
            pass
    # jobs that left the "not completed" list: printed, cancelled by the user, or aborted
    gone = list(PrintJob.objects.filter(state__in=ACTIVE).exclude(pk__in=seen))
    if gone:
        try:
            done = {_key(cj): cj for cj in agent("print_jobs", which="completed", limit=2000, timeout=30)}
        except AgentError:
            done = {}
        for job in gone:
            cj = done.get((job.cups_id, job.cups_created))
            _finish(job, cj)
    return {"live": len(live), "new": new, "finished": len(gone)}


def _finish(job, cj):
    now = timezone.now()
    with transaction.atomic():
        job = PrintJob.objects.select_for_update().get(pk=job.pk)
        if cj is None:
            if (now - job.updated).total_seconds() < 600:
                return                       # CUPS may still be writing its job history
            job.state, job.reason = ("error" if job.state == "released" else "canceled"), "Job vanished from the print server"
        elif cj["state"] == "completed":
            if job.state == "released":
                job.state = "printed"
                job.printed_impressions = cj.get("impressions_done")
            else:                            # finished without our release: CUPS must not do that — record it
                job.state, job.reason = "printed", "Printed without release (queue not guarded)"
        elif cj["state"] in ("canceled", "aborted"):
            if job.state == "released" and job.charged:
                _refund(job, "Printer failed — refunded automatically" if cj["state"] == "aborted" else "Cancelled")
            job.state = "canceled" if cj["state"] == "canceled" else "error"
            job.reason = job.reason or ("Cancelled by the user" if cj["state"] == "canceled" else "Printer error")
        job.finished_at = now
        job.save()


def expire_unreleased():
    st = PrintSettings.get()
    cutoff = timezone.now() - datetime.timedelta(hours=st.hold_hours or 24)
    n = 0
    for job in PrintJob.objects.filter(state="waiting", created__lt=cutoff):
        try:
            agent("print_cancel", job_id=job.cups_id)
        except AgentError:
            pass
        job.state, job.reason, job.finished_at = "expired", "Never collected", timezone.now()
        job.save(update_fields=["state", "reason", "finished_at", "updated"])
        n += 1
    return n


def ingest_submitted(job_id, *, source="web", client_ip=None, user=None):
    """Right after a web upload: create the job now (with who uploaded it) instead of waiting for printd."""
    for cj in agent("print_jobs", which="not-completed"):
        if int(cj["id"]) == int(job_id):
            job = ingest(cj, source=source, client_ip=client_ip, user=user)
            changed = []
            if job.source != source:
                job.source = source
                changed.append("source")
            if client_ip and job.client_ip != client_ip:
                job.client_ip = client_ip
                changed.append("client_ip")
            if changed:
                job.save(update_fields=changed + ["updated"])
            if job.state == "new":
                job = decide(job)
            return job
    return None
