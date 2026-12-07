"""Monthly chargeback statements per department."""
import datetime

from django.conf import settings
from django.db.models import Count, Sum
from django.utils import timezone

from ..models import Department, PrintJob, PrintSettings, Statement, month_start

BILLED = ("released", "printed")


def month_range(month):
    start = month.replace(day=1)
    nxt = (start + datetime.timedelta(days=32)).replace(day=1)
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.datetime.combine(start, datetime.time()), tz),
            timezone.make_aware(datetime.datetime.combine(nxt, datetime.time()), tz))


def department_month(dept, month, include_units=True):
    a, b = month_range(month)
    ids = dept.family_ids() if include_units else {dept.pk}
    qs = PrintJob.objects.filter(created__gte=a, created__lt=b, state__in=BILLED, department_id__in=ids)
    tot = qs.aggregate(jobs=Count("id"), imp=Sum("impressions"), col=Sum("colour_impressions"), sheets=Sum("sheets"),
                       cost=Sum("cost"), charged=Sum("charged"))
    users = list(qs.values("user__username", "user__full_name").annotate(
        jobs=Count("id"), imp=Sum("impressions"), col=Sum("colour_impressions"), charged=Sum("charged"),
        cost=Sum("cost")).order_by("-charged", "-imp"))
    printers = list(qs.values("printed_on__display_name").annotate(imp=Sum("impressions"), charged=Sum("charged"))
                    .order_by("-imp"))
    units = list(qs.values("department__name").annotate(imp=Sum("impressions"), charged=Sum("charged")).order_by("-imp"))
    return {k: (v or 0) for k, v in tot.items()}, users, printers, units


def build(dept, month):
    tot, users, printers, units = department_month(dept, month)
    st, _ = Statement.objects.update_or_create(department=dept, month=month, defaults={
        "jobs": tot["jobs"], "impressions": tot["imp"], "colour_impressions": tot["col"], "sheets": tot["sheets"],
        "cost": tot["cost"], "charged": tot["charged"],
        "detail": {"users": [{**u, "charged": float(u["charged"] or 0), "cost": float(u["cost"] or 0)} for u in users],
                   "printers": [{**p, "charged": float(p["charged"] or 0)} for p in printers],
                   "units": [{**x, "charged": float(x["charged"] or 0)} for x in units]}})
    return st


def close_month(month=None):
    """Runs on the 1st: snapshot last month for every top-level billed department and mail the managers."""
    month = month or (month_start() - datetime.timedelta(days=1)).replace(day=1)
    ps = PrintSettings.get()
    made = mailed = 0
    for d in Department.objects.filter(parent__isnull=True, active=True):
        st = build(d, month)
        made += 1
        if ps.statements_email and d.manager_email and st.jobs and not st.emailed_at:
            try:
                from django.core.mail import send_mail
                body = render_text(st)
                send_mail(f"Printing statement {month:%B %Y} — {d.name}", body, None, [d.manager_email])
                Statement.objects.filter(pk=st.pk).update(emailed_at=timezone.now())
                mailed += 1
            except Exception:
                pass
    return {"month": str(month), "statements": made, "mailed": mailed}


def render_text(st):
    cur = getattr(settings, "CURRENCY", "")
    lines = [f"Printing statement — {st.department.path} — {st.month:%B %Y}", "",
             f"Jobs: {st.jobs}   Pages: {st.impressions} ({st.colour_impressions} colour)   Sheets: {st.sheets}",
             f"Charged: {st.charged:.2f} {cur}   Real cost (paper + toner): {st.cost:.2f} {cur}", "", "By person:"]
    for u in st.detail.get("users", [])[:50]:
        lines.append(f"  {(u.get('user__full_name') or u.get('user__username') or '(unknown)'):30s} "
                     f"{u['imp']:6d} pages  {u['charged']:10.2f}")
    return "\n".join(lines)
