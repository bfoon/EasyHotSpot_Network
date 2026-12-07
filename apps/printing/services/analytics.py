"""Print analytics — from the whole organisation down to one person or one computer."""
import datetime
import math
from decimal import Decimal

from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import ExtractHour, ExtractIsoWeekDay, TruncDate
from django.utils import timezone

from ..models import Department, PrintJob, PrintSettings

DONE = ("released", "printed")
PERIODS = [("today", "Today"), ("7d", "Last 7 days"), ("30d", "Last 30 days"), ("month", "This month"),
           ("last_month", "Last month"), ("90d", "Last 90 days"), ("year", "This year")]
SHEETS_PER_TREE = 8333


def period_range(period, start=None, end=None):
    today = timezone.localdate()
    if start and end:
        a, b = start, end + datetime.timedelta(days=1)
    elif period == "today":
        a, b = today, today + datetime.timedelta(days=1)
    elif period == "7d":
        a, b = today - datetime.timedelta(days=6), today + datetime.timedelta(days=1)
    elif period == "month":
        a, b = today.replace(day=1), today + datetime.timedelta(days=1)
    elif period == "last_month":
        b = today.replace(day=1)
        a = (b - datetime.timedelta(days=1)).replace(day=1)
    elif period == "90d":
        a, b = today - datetime.timedelta(days=89), today + datetime.timedelta(days=1)
    elif period == "year":
        a, b = today.replace(month=1, day=1), today + datetime.timedelta(days=1)
    else:
        a, b = today - datetime.timedelta(days=29), today + datetime.timedelta(days=1)
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.datetime.combine(a, datetime.time()), tz),
            timezone.make_aware(datetime.datetime.combine(b, datetime.time()), tz))


def jobs(period="30d", start=None, end=None, **filters):
    a, b = period_range(period, start, end)
    qs = PrintJob.objects.filter(created__gte=a, created__lt=b)
    if filters.get("department"):
        d = Department.objects.filter(pk=filters["department"]).first()
        qs = qs.filter(department_id__in=d.family_ids()) if d else qs.none()
    for f in ("office", "user", "computer"):
        if filters.get(f):
            qs = qs.filter(**{f"{f}_id": filters[f]})
    if filters.get("printer"):
        qs = qs.filter(Q(printer_id=filters["printer"]) | Q(printed_on_id=filters["printer"]))
    return qs, a, b


def summary(qs):
    st = PrintSettings.get()
    done = qs.filter(state__in=DONE)
    t = done.aggregate(jobs=Count("id"), imp=Sum("impressions"), col=Sum("colour_impressions"), sheets=Sum("sheets"),
                       cost=Sum("cost"), charged=Sum("charged"), price=Sum("price"), cov=Avg("coverage"),
                       duplex_imp=Sum("impressions", filter=Q(duplex=True)))
    t = {k: (v or 0) for k, v in t.items()}
    saved = qs.filter(state__in=("expired", "canceled", "denied")).exclude(released_at__isnull=False) \
        .aggregate(imp=Sum("impressions"), cost=Sum("cost"), jobs=Count("id"))
    waiting = qs.filter(state="waiting").aggregate(n=Count("id"), imp=Sum("impressions"))
    sheets = t["sheets"] or 0
    co2 = Decimal(sheets) * Decimal(str(st.co2_per_sheet_g)) / Decimal(1000)
    duplex_saved = max(0, (t["duplex_imp"] or 0) - (done.filter(duplex=True).aggregate(s=Sum("sheets"))["s"] or 0))
    smart = done.filter(colour_requested=True).aggregate(req=Sum(F("pages") * F("copies")), col=Sum("colour_impressions"))
    return {
        **t, "mono": (t["imp"] or 0) - (t["col"] or 0),
        "colour_pct": round(100 * t["col"] / t["imp"], 1) if t["imp"] else 0,
        "duplex_pct": round(100 * (t["duplex_imp"] or 0) / t["imp"], 1) if t["imp"] else 0,
        "cost_per_page": (Decimal(t["cost"]) / t["imp"]).quantize(Decimal("0.001")) if t["imp"] else 0,
        "margin": Decimal(t["charged"] or 0) - Decimal(t["cost"] or 0),
        "saved_pages": saved["imp"] or 0, "saved_cost": saved["cost"] or 0, "saved_jobs": saved["jobs"] or 0,
        "duplex_sheets_saved": duplex_saved,
        "smart_colour_pages": max(0, (smart["req"] or 0) - (smart["col"] or 0)),
        "waiting": waiting["n"] or 0, "waiting_pages": waiting["imp"] or 0,
        "co2_kg": round(float(co2), 2), "trees": round(sheets / SHEETS_PER_TREE, 3),
        "trees_saved": round(((saved["imp"] or 0) + duplex_saved) / SHEETS_PER_TREE, 3),
    }


DIMS = {
    "department": ("department_id", "department__name", "Department"),
    "office": ("office_id", "office__name", "Office"),
    "user": ("user_id", "user__username", "User"),
    "computer": ("computer_id", "computer__hostname", "Computer"),
    "printer": ("printed_on_id", "printed_on__display_name", "Printer"),
    "queue": ("printer_id", "printer__display_name", "Queue"),
    "title": ("title", "title", "Document"),
    "source": ("source", "source", "Source"),
    "payer": ("payer", "payer", "Paid by"),
}


def breakdown(qs, dim, limit=50, order="-imp"):
    key, label, _ = DIMS[dim]
    rows = qs.filter(state__in=DONE).values(key, label).annotate(
        jobs=Count("id"), imp=Sum("impressions"), col=Sum("colour_impressions"), sheets=Sum("sheets"),
        cost=Sum("cost"), charged=Sum("charged"), duplex=Sum("impressions", filter=Q(duplex=True)),
        avg_pages=Avg("pages")).order_by(order)[:limit]
    total = qs.filter(state__in=DONE).aggregate(n=Sum("impressions"))["n"] or 0
    out = []
    for r in rows:
        imp = r["imp"] or 0
        out.append({"id": r[key], "label": r[label] or "(unknown)", "jobs": r["jobs"], "imp": imp, "col": r["col"] or 0,
                    "sheets": r["sheets"] or 0, "cost": r["cost"] or 0, "charged": r["charged"] or 0,
                    "colour_pct": round(100 * (r["col"] or 0) / imp, 1) if imp else 0,
                    "duplex_pct": round(100 * (r["duplex"] or 0) / imp, 1) if imp else 0,
                    "share": round(100 * imp / total, 1) if total else 0, "avg_pages": round(r["avg_pages"] or 0, 1)})
    return out


def daily(qs, a, b):
    rows = {r["d"]: r for r in qs.filter(state__in=DONE).annotate(d=TruncDate("created")).values("d").annotate(
        imp=Sum("impressions"), col=Sum("colour_impressions"), charged=Sum("charged"), cost=Sum("cost")).order_by("d")}
    out, d, end = [], timezone.localtime(a).date(), timezone.localtime(b).date()
    days = (end - d).days
    if days > 120:                     # long ranges: weekly buckets keep the chart readable
        step = 7
    else:
        step = 1
    while d < end:
        bucket = [rows.get(d + datetime.timedelta(days=i)) for i in range(step)]
        imp = sum((r["imp"] or 0) for r in bucket if r)
        col = sum((r["col"] or 0) for r in bucket if r)
        out.append({"date": d, "imp": imp, "col": col, "mono": imp - col,
                    "charged": sum((r["charged"] or 0) for r in bucket if r)})
        d += datetime.timedelta(days=step)
    peak = max([x["imp"] for x in out] + [1])
    for x in out:
        x["h"] = round(100 * x["imp"] / peak, 1)
        x["hc"] = round(100 * x["col"] / peak, 1)
    return out


def heatmap(qs):
    rows = qs.filter(state__in=DONE).annotate(wd=ExtractIsoWeekDay("created"), h=ExtractHour("created")) \
        .values("wd", "h").annotate(n=Sum("impressions"))
    grid = [[0] * 24 for _ in range(7)]
    for r in rows:
        grid[(r["wd"] or 1) - 1][r["h"] or 0] += r["n"] or 0
    peak = max([max(r) for r in grid] + [1])
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return [{"day": names[i], "cells": [{"h": h, "n": n, "o": round(0.1 + 0.9 * n / peak, 2) if n else 0.05} for h, n in enumerate(row)]}
            for i, row in enumerate(grid)]


def insights(qs, s):
    """Plain-language findings with a money value where we can compute one."""
    out = []
    done = qs.filter(state__in=DONE)
    simplex = done.filter(duplex=False, pages__gt=2)
    could = 0
    for p, c in simplex.values_list("pages", "copies")[:20000]:
        could += c * (p - math.ceil(p / 2))
    if could > 20:
        out.append(("bi-files", f"{could:,} sheets would have been saved by printing jobs over 2 pages double-sided.",
                    "Turn on “Double-sided from (pages)” on the printers."))
    if s["smart_colour_pages"]:
        out.append(("bi-palette", f"{s['smart_colour_pages']:,} pages were sent in colour but contained no colour — "
                                  "they were billed as black & white.", "Smart colour billing at work."))
    if s["saved_pages"]:
        out.append(("bi-tree", f"{s['saved_pages']:,} pages were never printed because nobody collected them "
                               f"({s['saved_jobs']} jobs).", "Secure release keeps paying off."))
    if s["imp"] and s["colour_pct"] > 40:
        out.append(("bi-droplet-half", f"{s['colour_pct']}% of pages are colour.",
                    "Consider “Always black & white” on shared office printers."))
    dups = done.values("user_id", "title", "pages").annotate(n=Count("id")).filter(n__gt=2, user_id__isnull=False) \
        .order_by("-n")[:3]
    for d in dups:
        if d["title"]:
            out.append(("bi-copy", f"“{d['title'][:60]}” was printed {d['n']} times by the same person.",
                        "Possible reprints — check the printer output tray or the document."))
    big = done.filter(pages__gte=100).count()
    if big:
        out.append(("bi-journal-text", f"{big} job(s) had 100 pages or more.", "Set “Largest job” to stop accidents."))
    return out
