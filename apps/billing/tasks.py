import datetime

from celery import shared_task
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


@shared_task
def sales_from_taptap(first, last, full=False):
    """Behind the dashboard and the Sales page of a box that is connected to TapTap (services/source.py)."""
    from apps.core import pulse
    from .services import source
    if source.connected():
        source.ask(datetime.date.fromisoformat(first), datetime.date.fromisoformat(last), full)
        pulse.bump("sales")                                    # pages that are open show it at once


def day_summary(day=None):
    from apps.hotspot.models import Session
    from .services import source
    day = day or timezone.localdate()
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    s = source.report(day, wait=True)
    sessions = Session.objects.filter(started_at__date=day)
    return {
        "day": str(day),
        "total": float(s["total"] or 0),
        "source": s["source"], "source_note": s["why"] if s["total"] is None or s["why"] else "",
        "by_channel": {r["name"]: float(r["amount"]) for r in s["methods"]},
        "by_plan": [{"plan": r["name"], "amount": float(r["amount"]), "count": r["n"]} for r in s["plans"]],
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
             f"Sales: {d['total']:,.2f} {settings.CURRENCY}" + (" (TapTap)" if d["source"] == "taptap" else ""),
             *([f"  Note: {d['source_note']}"] if d["source_note"] else []),
             *[f"  {k}: {v:,.2f}" for k, v in d["by_channel"].items()],
             f"Sessions: {d['sessions']} · devices: {d['unique_devices']} · data: {d['data_gb']} GB",
             "Top plans:", *[f"  {p['plan']}: {p['count']} sold, {p['amount']:,.2f}" for p in d["by_plan"][:5]]]
    text = "\n".join(lines)
    if s.report_email:
        send_mail(f"[{s.hostname}] Daily report {d['day']}", text, None, [s.report_email], fail_silently=True)
    notify("info", "billing", f"Daily report {d['day']}", text)
    return d
