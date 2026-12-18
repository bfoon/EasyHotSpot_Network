import datetime

from celery import shared_task
from django.db.models import Count, Sum
from django.utils import timezone


@shared_task
def poll_pending_payments():
    from .models import Payment
    from .services.sales import refresh_payment
    since = timezone.now() - datetime.timedelta(hours=2)
    n = 0
    for p in Payment.objects.filter(status="pending", created__gte=since).select_related("gateway", "plan"):
        refresh_payment(p)
        n += 1
    return n


def day_summary(day=None):
    from apps.hotspot.models import Session
    from .models import Sale
    day = day or timezone.localdate()
    qs = Sale.objects.filter(created__date=day)
    by_channel = {r["channel"]: float(r["t"] or 0) for r in qs.values("channel").annotate(t=Sum("amount"))}
    from .models import plan_label
    by_plan = list(qs.values(plan_label=plan_label()).annotate(t=Sum("amount"), n=Count("id")).order_by("-t"))
    sessions = Session.objects.filter(started_at__date=day)
    return {
        "day": str(day),
        "total": float(qs.aggregate(t=Sum("amount"))["t"] or 0),
        "by_channel": by_channel,
        "by_plan": [{"plan": r["plan_label"], "amount": float(r["t"] or 0), "count": r["n"]} for r in by_plan],
        "sessions": sessions.count(),
        "unique_devices": sessions.values("mac").distinct().count(),
        "data_gb": round(sum((s.bytes_up + s.bytes_down) for s in sessions.only("bytes_up", "bytes_down")) / 1e9, 2),
    }


@shared_task
def daily_report():
    from django.conf import settings
    from django.core.mail import send_mail
    from apps.core.models import ApplianceSettings
    from apps.monitoring.services import notify
    s = ApplianceSettings.get()
    d = day_summary()
    lines = [f"EasyHotSpot daily report — {s.business_name} — {d['day']}",
             f"Sales: {d['total']:,.2f} {settings.CURRENCY}",
             *[f"  {k}: {v:,.2f}" for k, v in d["by_channel"].items()],
             f"Sessions: {d['sessions']} · devices: {d['unique_devices']} · data: {d['data_gb']} GB",
             "Top plans:", *[f"  {p['plan']}: {p['count']} sold, {p['amount']:,.2f}" for p in d["by_plan"][:5]]]
    text = "\n".join(lines)
    if s.report_email:
        send_mail(f"[{s.hostname}] Daily report {d['day']}", text, None, [s.report_email], fail_silently=True)
    notify("info", "billing", f"Daily report {d['day']}", text)
    return d
