"""/files/vouchers/… — the box's side of file vouchers: dashboard, campaigns, partners and their phones, settling up."""
import datetime
import functools
import io
import json
import re
import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from apps.core.models import audit, role_of

from . import apk, redeem, relay, tables
from .models import (Campaign, FileVoucher, FileVoucherSettings, Partner, Redemption, Settlement, SetupCode, Till, VoucherBatch,
                     new_code)

MAX_BATCH = 5000
ZERO = Decimal(0)
# what a kind usually does: the form starts from these
PRESETS = [
    {"kind": "fuel", "title": "Fuel", "icon": "bi-fuel-pump", "say": "Litres or money, taken at the pump in one or more visits.", "rule": "units", "amount": 20, "unit": "litre", "look": "bold", "palette": "Sunset"},
    {"kind": "discount", "title": "Discount", "icon": "bi-percent", "say": "Money or a percentage off the customer's bill.", "rule": "discount", "amount": 15, "percent": True, "uses": 1, "look": "wave", "palette": "Hibiscus"},
    {"kind": "promo", "title": "Promo", "icon": "bi-megaphone", "say": "A free item or special offer. One code each, or one code for everyone.", "rule": "entry", "amount": 1, "look": "burst", "palette": "Mango"},
    {"kind": "show", "title": "Show ticket", "icon": "bi-ticket-perforated", "say": "Lets people in at the door, with seat and time. Pay before or at the door.", "rule": "entry", "amount": 1, "look": "ticket", "palette": "Night market"},
    {"kind": "gift", "title": "Gift card", "icon": "bi-gift", "say": "Money on a card, spent bit by bit.", "rule": "money", "amount": 500, "look": "burst", "palette": "Gold on black"},
    {"kind": "meal", "title": "Meals", "icon": "bi-cup-hot", "say": "So many meals, one at a time. Good for staff, schools and events.", "rule": "units", "amount": 10, "unit": "meal", "look": "wave", "palette": "Coral reef"},
    {"kind": "transport", "title": "Transport", "icon": "bi-bus-front", "say": "Rides on a bus, taxi or ferry.", "rule": "units", "amount": 10, "unit": "ride", "look": "bold", "palette": "Atlantic"},
    {"kind": "loyalty", "title": "Loyalty stamps", "icon": "bi-stars", "say": "A stamp at each visit. A full card gives a reward.", "rule": "stamps", "amount": 8, "reward": "One free", "look": "dots", "palette": "Candy"},
    {"kind": "service", "title": "Service", "icon": "bi-tools", "say": "A repair, a haircut, a car wash: paid here, done there.", "rule": "entry", "amount": 1, "look": "wave", "palette": "Slate"},
    {"kind": "other", "title": "Your own", "icon": "bi-magic", "say": "Start empty and choose the rule yourself.", "rule": "entry", "amount": 1, "look": "dots", "palette": "Gambia river"},
]
LOOKS = [("wave", "Wave"), ("bold", "Bold"), ("ticket", "Ticket"), ("burst", "Burst"), ("dots", "Dots")]


class Wrong(ValueError):
    pass


def staff(admin=False):
    """The people who sell: administrators and operators. Money, partners and connections: administrators."""
    def deco(fn):
        @functools.wraps(fn)
        def view(request, *a, **kw):
            role = role_of(request.user)
            if role not in (("superadmin", "admin") if admin else ("superadmin", "admin", "operator")) and not (role == "viewer" and request.method == "GET" and not admin):
                return HttpResponseForbidden("File vouchers are for administrators and operators of the box.")
            try:
                return fn(request, *a, **kw)
            except (Wrong, redeem.RedeemError, tables.TableError) as e:
                if request.headers.get("x-requested-with") == "fetch":
                    return JsonResponse({"ok": False, "error": str(e)}, status=400)
                messages.error(request, str(e))
                return redirect(request.META.get("HTTP_REFERER") or "/files/vouchers/")
        return view
    return deco


def _ctx(request, tab, **kw):
    return {"tab": tab, "currency": settings.CURRENCY, "is_admin": role_of(request.user) in ("superadmin", "admin"), "can_sell": role_of(request.user) != "viewer", **kw}


# ─────────────────────────── dashboard ───────────────────────────
def balances():
    """[(partner, owed for scans, settled, still open)]: plus means you owe them, minus means they hold your money."""
    owed = dict(Redemption.objects.filter(undone_at=None).exclude(partner=None).order_by().values_list("partner").annotate(t=Sum("owed")))
    paid = dict(Settlement.objects.order_by().values_list("partner").annotate(t=Sum("amount")))
    return [{"p": p, "owed": owed.get(p.pk) or ZERO, "paid": paid.get(p.pk) or ZERO, "open": (owed.get(p.pk) or ZERO) - (paid.get(p.pk) or ZERO)}
            for p in Partner.objects.all()]


def _counts(campaigns):
    now, out = timezone.now(), {}
    for r in FileVoucher.objects.filter(campaign__in=campaigns).order_by().values("campaign", "status").annotate(n=Count("id")):
        out.setdefault(r["campaign"], {})[r["status"]] = r["n"]
    for c in campaigns:
        n = out.get(c.pk, {})
        c.n_ready, c.n_part, c.n_used, c.n_void = (n.get(k, 0) for k in ("ready", "part", "used", "void"))
        c.n_all = c.n_ready + c.n_part + c.n_used
        c.pct = round(100 * (c.n_used + c.n_part) / c.n_all) if c.n_all else 0
        c.over = bool(c.ends and c.ends <= now)
    return campaigns


@staff()
def home(request):
    today = timezone.localdate()
    since = today - datetime.timedelta(days=13)
    good = Redemption.objects.filter(undone_at=None)
    t = good.filter(created__date=today).aggregate(n=Count("id"), collected=Sum("collected"), off=Sum("off"), bills=Sum("bill"), people=Count("voucher", distinct=True))
    days = {r["d"]: r["n"] for r in good.filter(created__date__gte=since).annotate(d=TruncDate("created")).order_by().values("d").annotate(n=Count("id"))}
    chart = [[(since + datetime.timedelta(days=i)).strftime("%d %b"), days.get(since + datetime.timedelta(days=i), 0)] for i in range(14)]
    hours = [0] * 24
    for c in good.filter(created__date=today).values_list("created", flat=True)[:5000]:
        hours[timezone.localtime(c).hour] += 1
    bal = balances()
    st = {r["status"]: r["n"] for r in FileVoucher.objects.order_by().values("status").annotate(n=Count("id"))}
    alive = Till.objects.filter(active=True, seen__gte=timezone.now() - datetime.timedelta(minutes=15)).count()
    return render(request, "fvouchers/home.html", _ctx(
        request, "home", t=t, chart=chart, hours=[round(100 * h / max(max(hours), 1)) for h in hours], campaigns=_counts(list(Campaign.objects.filter(active=True)[:8])), st=st, total=sum(v for k, v in st.items() if k != "void"),
        feed=Redemption.objects.select_related("voucher__campaign", "partner", "till")[:14], bal=sorted([b for b in bal if b["open"]], key=lambda b: -abs(b["open"]))[:6],
        owe=sum((b["open"] for b in bal if b["open"] > 0), ZERO), hold=-sum((b["open"] for b in bal if b["open"] < 0), ZERO), tills=Till.objects.filter(active=True).count(), alive=alive,
        top=good.filter(created__date__gte=since).exclude(partner=None).order_by().values("partner__name", "partner__color").annotate(n=Count("id")).order_by("-n")[:5], relay=relay.state()))


# ─────────────────────────── campaigns ───────────────────────────
@staff()
def campaigns(request):
    rows = _counts(list(Campaign.objects.all()[:200]))
    return render(request, "fvouchers/campaigns.html", _ctx(request, "campaigns", rows=rows))


def _when(v, end=False):
    v = (v or "").strip()
    if not v:
        return None
    d = parse_datetime(v if "T" in v else v + ("T23:59" if end else "T00:00"))
    if d is None:
        raise Wrong("One of the dates cannot be read.")
    return timezone.make_aware(d) if timezone.is_naive(d) else d


def _num(d, k, default=0, least=0, name="", whole=False):
    raw = str(d.get(k) if d.get(k) not in (None, "") else default)
    n = redeem.number(raw, name or k)
    if n < least or (whole and n % 1):
        raise Wrong(f"{name or k}: at least {least}{', a whole number' if whole else ''}.")
    return n


def _fill(c, d):
    """A campaign from the form."""
    rule = d.get("rule")
    if rule not in dict(Campaign.RULES) or d.get("kind") not in dict(Campaign.KINDS):
        raise Wrong("Choose what the voucher does.")
    used = c.pk and FileVoucher.objects.filter(campaign=c).exists()
    if used and rule != c.rule:
        raise Wrong("There are vouchers already: what they do cannot change. Make a new campaign instead.")
    c.name = (d.get("name") or "").strip()[:80]
    if not c.name:
        raise Wrong("Give it a name.")
    c.kind, c.rule = d["kind"], rule
    for k, n in (("headline", 80), ("terms", 400), ("venue", 120), ("reward", 120), ("unit", 20)):
        setattr(c, k, (d.get(k) or "").strip()[:n])
    whole_number = rule in ("entry", "stamps")
    c.amount = _num(d, "amount", 1, Decimal("0.01") if not whole_number else 2 if rule == "stamps" else 1, {"stamps": "Stamps needed", "entry": "How many times", "discount": "Money off"}.get(rule, "Amount"), whole_number)
    c.percent = bool(d.get("percent")) and rule == "discount"
    if c.percent and c.amount > 100:
        raise Wrong("A discount is at most 100 percent.")
    c.cap, c.min_bill, c.unit_price, c.price = (_num(d, k, name=n) for k, n in (("cap", "Most off"), ("min_bill", "Smallest bill"), ("unit_price", "Price per unit"), ("price", "Price")))
    c.uses, c.days = int(_num(d, "uses", 1, 1, "Uses", True)), int(_num(d, "days", 0, 0, "Days", True))
    if c.days > 3650:
        raise Wrong("At most 3,650 days.")
    c.whole, c.we_pay = bool(d.get("whole")), bool(d.get("we_pay"))
    c.starts, c.ends, c.event_at = _when(d.get("starts")), _when(d.get("ends"), True), _when(d.get("event_at"))
    if c.starts and c.ends and c.ends <= c.starts:
        raise Wrong("It ends before it starts.")
    c.look = d.get("look") if d.get("look") in dict(LOOKS) else "wave"
    c.palette = (d.get("palette") or "Gambia river")[:30]
    return c


def _json(request):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        raise Wrong("Not understood.") from None
    return d if isinstance(d, dict) else {}


@staff()
def campaign_form(request, pk=None):
    c = get_object_or_404(Campaign, pk=pk) if pk else None
    if request.method == "POST":
        d = _json(request)
        c = _fill(c or Campaign(by=request.user.username), d)
        with transaction.atomic():
            c.save()
            c.partners.set(Partner.objects.filter(pk__in=[x for x in d.get("partners") or [] if re.fullmatch(r"[0-9a-f-]{36}", str(x))]))
        audit(request, "file-vouchers-campaign", c)
        return JsonResponse({"ok": True, "url": f"/files/vouchers/c/{c.pk}/"})
    boot = {"presets": PRESETS, "looks": LOOKS, "currency": settings.CURRENCY, "rules": Campaign.RULES, "campaign": _camp(c) if c else None}
    return render(request, "fvouchers/campaign_form.html", _ctx(request, "campaigns", c=c, boot=boot, partners=Partner.objects.filter(active=True),
                                                                chosen=set(c.partners.values_list("pk", flat=True)) if c else set()))


def _camp(c):
    local = lambda v: timezone.localtime(v).strftime("%Y-%m-%dT%H:%M") if v else ""      # noqa: E731
    keep = ("name", "kind", "rule", "headline", "terms", "percent", "uses", "unit", "whole", "we_pay", "days", "venue", "reward", "look", "palette")
    say = lambda n: f"{n.normalize():f}"      # noqa: E731
    return {**{k: getattr(c, k) for k in keep}, **{k: say(getattr(c, k)) for k in ("amount", "cap", "min_bill", "unit_price", "price")}, "starts": local(c.starts), "ends": local(c.ends),
            "event_at": local(c.event_at), "gives": c.gives, "icon": c.icon}


@staff()
def campaign(request, pk):
    c = get_object_or_404(Campaign, pk=pk)
    _counts([c])
    qs = FileVoucher.objects.filter(campaign=c).select_related("campaign", "batch")
    show, q = request.GET.get("show", ""), (request.GET.get("q") or "").strip()
    if show in dict(FileVoucher.STATUS):
        qs = qs.filter(status=show)
    elif show == "unpaid":
        qs = qs.filter(paid=False).exclude(status="void")
    if q:
        qs = qs.filter(Q(code__icontains=redeem.code_of(q) or q) | Q(holder__icontains=q) | Q(phone__icontains=q) | Q(label__icontains=q))
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    good = Redemption.objects.filter(voucher__campaign=c, undone_at=None)
    return render(request, "fvouchers/campaign.html", _ctx(
        request, "campaigns", c=c, page=page, show=show, q=q, batches=c.batches.all()[:30], n_unpaid=c.vouchers.filter(paid=False).exclude(status="void").count(),
        s=good.aggregate(n=Count("id"), collected=Sum("collected"), off=Sum("off"), taken=Sum("taken"), owed=Sum("owed")),
        sold=c.vouchers.filter(paid=True).exclude(status="void").aggregate(t=Sum("price"))["t"] or ZERO,
        feed=Redemption.objects.filter(voucher__campaign=c).select_related("voucher__campaign", "partner", "till")[:10], places=c.partners.all(),
        filters=[("", "All"), ("ready", "Not used"), ("part", "Partly used"), ("used", "Used"), ("unpaid", "Not paid"), ("void", "Cancelled")],
        boot={"id": str(c.pk), "campaign": _camp(c), "currency": settings.CURRENCY, "business": _business(), "base": relay.customer_base()}))


def _business():
    from apps.core.models import ApplianceSettings
    return ApplianceSettings.get().business_name


HEADS = {"holder": ("name", "holder", "customer", "guest", "full name", "owner"), "phone": ("phone", "mobile", "tel", "telephone", "whatsapp", "number"), "email": ("email", "e-mail", "mail"),
         "code": ("code", "voucher", "voucher code", "serial"), "value": ("value", "amount", "litres", "liters", "units", "meals", "balance"), "label": ("seat", "table", "label", "row", "vehicle", "plate", "class"),
         "price": ("price", "cost"), "paid": ("paid", "payment")}
YES = {"yes", "y", "1", "true", "paid", "x", "ok"}


def _read_list(c, rows, paid):
    """Rows of a spreadsheet → vouchers to be; every problem named with its row, so nothing is made by halves."""
    low = [h.lower().strip() for h in rows[0]]
    cols = {k: next((i for i, h in enumerate(low) if h in names), None) for k, names in HEADS.items()}
    if all(i is None for i in cols.values()):
        raise tables.TableError("The first row must name the columns: Name, Phone, Email, Code, Value, Seat, Price or Paid.")
    out, bad, seen = [], [], set()
    for n, row in enumerate(rows[1:], 2):
        get = lambda k, r=row: (r[cols[k]] if cols[k] is not None and cols[k] < len(r) else "")      # noqa: E731
        try:
            code = get("code")
            if code:
                code = redeem.code_of(code)
                if len(code) < 4:
                    raise Wrong("the code needs 4 to 32 letters and numbers")
                if code in seen:
                    raise Wrong(f"the code {code} is there twice")
                seen.add(code)
            v = {"code": code, "holder": get("holder")[:100], "phone": get("phone")[:40], "email": get("email")[:254], "label": get("label")[:60], "price": c.price, "paid": paid}
            if get("value") and c.rule in ("money", "units", "entry"):
                v["start"] = redeem.number(get("value"), "value")
                if v["start"] <= 0 or (c.rule == "entry" and v["start"] % 1):
                    raise Wrong("the value is not possible")
            if get("price"):
                v["price"] = redeem.number(get("price"), "price")
            if get("paid"):
                v["paid"] = get("paid").lower() in YES
            out.append(v)
        except (Wrong, redeem.RedeemError) as e:
            bad.append(f"Row {n}: {e}")
    if seen:
        for code in FileVoucher.objects.filter(code__in=seen).values_list("code", flat=True)[:20]:
            bad.append(f"The code {code} exists already.")
    return out, bad, [k for k, i in cols.items() if i is not None]


def make(c, items, by, name="", source=""):
    """Vouchers for these people, all or none."""
    with transaction.atomic():
        Campaign.objects.select_for_update().get(pk=c.pk)      # numbers follow each other, also when two people press at once
        n = c.vouchers.aggregate(m=Max("number"))["m"] or 0
        b = VoucherBatch.objects.create(campaign=c, name=name[:100], quantity=len(items), source=source[:160], by=by)
        codes = set()
        while len(codes) < len(items):
            codes.add(new_code())
        codes -= set(FileVoucher.objects.filter(code__in=codes).values_list("code", flat=True))
        while len(codes) < len(items):
            codes.add(new_code())
        fresh = iter(codes)
        out = []
        for i, it in enumerate(items, 1):
            price = it.get("price", c.price)
            start = it.get("start", c.start_left)
            out.append(FileVoucher(campaign=c, batch=b, number=n + i, code=it.get("code") or next(fresh), holder=it.get("holder", ""), phone=it.get("phone", ""), email=it.get("email", ""),
                                   label=it.get("label", ""), start=start, left=start, price=price, paid=it.get("paid", True) or not price))
        FileVoucher.objects.bulk_create(out, 500)
    return b


@staff()
@require_POST
def add(request, pk):
    """More vouchers: a number of them, one shared code, or a list from Excel (check=1 only looks at it)."""
    c = get_object_or_404(Campaign, pk=pk)
    paid = request.POST.get("paid", "1") == "1"
    if request.FILES.get("file") or request.POST.get("fid"):
        name, rows = tables.from_request(request)
        if len(rows) < 2:
            raise tables.TableError("There are no rows under the first one.")
        items, bad, found = _read_list(c, rows, paid)
        if request.POST.get("check") or bad:
            return JsonResponse({"ok": not bad or bool(request.POST.get("check")), "count": len(items), "found": found, "bad": bad[:12], "more": max(0, len(bad) - 12), "first": [i["holder"] or i["code"] for i in items[:4]],
                                 "error": bad[0] if bad else ""}, status=200 if request.POST.get("check") else 400)
        b = make(c, items, request.user.username, request.POST.get("name") or name.rsplit(".", 1)[0], name)
    else:
        code = (request.POST.get("code") or "").strip()
        if code:                                               # one code on every poster
            code = redeem.code_of(code)
            if len(code) < 4:
                raise Wrong("The code needs 4 to 32 letters and numbers, for example EID2027.")
            if FileVoucher.objects.filter(code=code).exists():
                raise Wrong("This code exists already.")
            many = int(redeem.number(request.POST.get("times") or 100, "number"))
            if many < 1:
                raise Wrong("Choose how many times it works.")
            if c.rule not in ("entry", "discount"):
                raise Wrong("One code for everyone works for offers, entries and discounts.")
            b = make(c, [{"code": code, "start": Decimal(many), "holder": "Everyone", "price": ZERO, "paid": True}], request.user.username, f"Shared code {code}")
        else:
            many = int(redeem.number(request.POST.get("quantity") or 1, "number"))
            if not 1 <= many <= MAX_BATCH:
                raise Wrong(f"Between 1 and {MAX_BATCH:,} at a time.")
            one = {"holder": (request.POST.get("holder") or "").strip()[:100], "phone": (request.POST.get("phone") or "").strip()[:40], "label": (request.POST.get("label") or "").strip()[:60], "paid": paid}
            b = make(c, [one] * many, request.user.username, request.POST.get("name") or "")
    audit(request, "file-vouchers-made", c, quantity=b.quantity)
    return JsonResponse({"ok": True, "batch": str(b.pk), "count": b.quantity})


@staff()
def cards(request, pk):
    """What the browser needs to draw and print the cards."""
    c = get_object_or_404(Campaign, pk=pk)
    qs = c.vouchers.exclude(status="void").select_related("campaign")
    if request.GET.get("batch"):
        qs = qs.filter(batch=request.GET["batch"])
    if request.GET.get("one"):
        qs = qs.filter(pk=request.GET["one"])
    if request.GET.get("unused"):
        qs = qs.filter(status="ready")
    base, rows = relay.customer_base(), []
    for v in qs[:MAX_BATCH]:
        rows.append({"id": str(v.pk), "code": v.nice, "qr": f"{base}/v/{v.code}" if base else f"EHSV:{v.code}", "holder": "" if v.holder == "Everyone" else v.holder, "label": v.label, "number": f"{v.number:04d}",
                     "value": c.gives if v.start == c.start_left or c.rule in ("discount", "stamps") or v.holder == "Everyone" else c.say(v.start), "phone": v.phone,
                     "ends": timezone.localtime(v.ends).strftime("%d %b %Y") if v.ends else ""})
    return JsonResponse({"ok": True, "rows": rows})


@staff()
def export(request, pk):
    c = get_object_or_404(Campaign, pk=pk)
    base = relay.customer_base()
    when = lambda d: timezone.localtime(d).strftime("%Y-%m-%d %H:%M") if d else ""      # noqa: E731
    qs = c.vouchers.select_related("campaign", "batch")
    if request.GET.get("batch"):
        qs = qs.filter(batch=request.GET["batch"])
    rows = [[v.number, v.nice, v.holder, v.phone, v.email, v.label, float(v.start), float(v.left), v.state_label, float(v.price), "Yes" if v.paid else "No", when(v.first_at), when(v.last_at),
             f"{base}/v/{v.code}" if base else ""] for v in qs.iterator(1000)]
    wb = tables.book(["Number", "Code", "Name", "Phone", "Email", "Seat", "Value", "Left", "State", "Price", "Paid", "First used", "Last used", "Link"], rows, (9, 18, 24, 16, 26, 12, 10, 10, 13, 10, 8, 17, 17, 50), "Vouchers")
    return tables.answer(wb, re.sub(r"[^\w .-]", "", c.name, flags=re.A).strip()[:50] + " vouchers.xlsx" if re.sub(r"\W", "", c.name, flags=re.A) else "vouchers.xlsx")


def example(request):
    wb = tables.book(["Name", "Phone", "Email", "Value", "Seat", "Price", "Paid"], [["Awa Jallow", "7001122", "awa@example.com", "", "A1", "", "yes"], ["Lamin Ceesay", "3004455", "", "", "A2", "", "no"]], (24, 16, 26, 10, 10, 10, 8), "Vouchers")
    return tables.answer(wb, "vouchers-example.xlsx")


@staff()
@require_POST
def act(request, pk):
    """On chosen vouchers: void, restore, paid. On the campaign: stop, start, delete."""
    c = get_object_or_404(Campaign, pk=pk)
    what = request.POST.get("do")
    vs = c.vouchers.filter(pk__in=[x for x in request.POST.getlist("v") if re.fullmatch(r"[0-9a-f-]{36}", x)])
    if what in ("stop", "start"):
        c.active = what == "start"
        c.save(update_fields=["active", "updated"])
        messages.success(request, "These vouchers work again." if c.active else "Stopped. Partners see that these vouchers do not work at the moment.")
    elif what == "delete":
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden("Only an administrator deletes a campaign.")
        if Redemption.objects.filter(voucher__campaign=c).exists():
            raise Wrong("Some of these vouchers were scanned, and partners' accounts count on that. Stop the campaign instead of deleting it.")
        audit(request, "file-vouchers-delete", c, vouchers=c.vouchers.count())
        c.delete()
        messages.success(request, "Deleted.")
        return redirect("/files/vouchers/campaigns/")
    elif what == "void":
        n = vs.filter(status__in=("ready", "part")).update(status="void")
        messages.success(request, f"{n} voucher{'s' if n != 1 else ''} cancelled.")
    elif what == "restore":
        n = 0
        for v in vs.filter(status="void"):
            v.status = "part" if v.first_at else "ready"
            v.save(update_fields=["status", "updated"])
            n += 1
        messages.success(request, f"{n} voucher{'s' if n != 1 else ''} work{'s' if n == 1 else ''} again.")
    elif what == "paid":
        n = vs.filter(paid=False).exclude(status="void").update(paid=True)
        messages.success(request, f"{n} marked as paid.")
    else:
        raise Wrong("Choose what to do.")
    audit(request, f"file-vouchers-{what}", c)
    return redirect(request.META.get("HTTP_REFERER") or f"/files/vouchers/c/{pk}/")


# ─────────────────────────── scanning on the box ───────────────────────────
@staff()
def scan(request):
    return render(request, "fvouchers/scan.html", _ctx(request, "scan", methods=redeem.METHODS, partners=Partner.objects.filter(active=True)))


@staff()
@require_POST
def scan_api(request, what):
    d = _json(request)
    p = Partner.objects.filter(pk=d["partner"]).first() if re.fullmatch(r"[0-9a-f-]{36}", str(d.get("partner") or "")) else None
    try:
        if what == "look":
            return JsonResponse({"ok": True, "voucher": redeem.look(d.get("code"), p)})
        if what == "take":
            r, new = redeem.take(d.get("code"), ref=d.get("ref"), partner=p, by=request.user.username, amount=d.get("amount"), bill=d.get("bill"), method=str(d.get("method") or ""), via="box",
                                 ip=getattr(request, "client_ip", "") or "")
            return JsonResponse({"ok": True, "receipt": redeem.receipt(r), "again": not new})
    except redeem.RedeemError as e:
        return JsonResponse({"ok": False, "error": str(e), "code": e.code, **({"voucher": redeem.describe(e.voucher)} if e.voucher else {})}, status=409)
    raise Http404


@staff()
@require_POST
def take_back(request, pk):
    r = get_object_or_404(Redemption, pk=pk)
    redeem.undo(r, request.user.username)
    audit(request, "file-vouchers-undo", r.voucher)
    messages.success(request, f"Taken back. Voucher {r.voucher.nice} is as it was before.")
    return redirect(request.META.get("HTTP_REFERER") or "/files/vouchers/")


# ─────────────────────────── partners ───────────────────────────
def _logo(up):
    from PIL import Image
    if up.size > 5 * 1024 * 1024:
        raise Wrong("The logo is larger than 5 MB.")
    try:
        im = Image.open(up)
        if im.width * im.height > 40_000_000:
            raise Wrong("The logo is too large.")
        im = im.convert("RGBA")
        im.thumbnail((256, 256))
    except Wrong:
        raise
    except Exception:                                          # noqa: BLE001
        raise Wrong("The logo is not a picture this box can read. Use PNG or JPEG.") from None
    import base64
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def _partner(p, request):
    d = request.POST
    p.name = (d.get("name") or "").strip()[:80]
    if not p.name:
        raise Wrong("Give the partner a name.")
    for k, n in (("trade", 60), ("contact", 80), ("phone", 40), ("email", 254), ("place", 160)):
        setattr(p, k, (d.get(k) or "").strip()[:n])
    p.color = d.get("color") if re.fullmatch(r"#[0-9a-fA-F]{6}", d.get("color") or "") else "#0b7a4b"
    p.max_tills = max(1, min(200, int(redeem.number(d.get("max_tills") or 5, "number"))))
    p.can_undo = d.get("can_undo") == "on"
    if request.FILES.get("logo"):
        p.logo = _logo(request.FILES["logo"])
    elif d.get("no_logo"):
        p.logo = ""
    p.save()
    return p


@staff(admin=True)
def partners(request):
    if request.method == "POST":
        p = _partner(Partner(), request)
        audit(request, "file-vouchers-partner", p)
        return redirect(f"/files/vouchers/partners/{p.pk}/")
    now, live = timezone.now(), {}
    for t in Till.objects.filter(active=True):
        live.setdefault(t.partner_id, []).append(bool(t.seen and (now - t.seen).total_seconds() < 900))
    rows = balances()
    n = dict(Redemption.objects.filter(undone_at=None).order_by().values_list("partner").annotate(n=Count("id")))
    for r in rows:
        r["tills"], r["alive"], r["scans"] = len(live.get(r["p"].pk, [])), sum(live.get(r["p"].pk, [])), n.get(r["p"].pk, 0)
    return render(request, "fvouchers/partners.html", _ctx(request, "partners", rows=rows, relay=relay.state(), st=FileVoucherSettings.get(), here=f"{request.scheme}://{request.get_host()}", apk=apk.present()))


@staff(admin=True)
def partner(request, pk):
    p = get_object_or_404(Partner, pk=pk)
    if request.method == "POST":
        what = request.POST.get("do")
        if what == "save":
            _partner(p, request)
            messages.success(request, "Saved. Their phones show it the next time they open the app.")
        elif what == "setup":
            days = max(1, min(30, int(redeem.number(request.POST.get("days") or 7, "number"))))
            many = max(1, min(p.max_tills, int(redeem.number(request.POST.get("phones") or 1, "number"))))
            p.codes.all().delete()                             # a new code ends the old one
            relay.remember_home(request)
            relay.refresh()
            SetupCode.objects.create(partner=p, code=secrets.token_urlsafe(18), left=many, expires=timezone.now() + datetime.timedelta(days=days), by=request.user.username)
        elif what == "unsetup":
            p.codes.all().delete()
            messages.success(request, "The setup code no longer works.")
        elif what == "active":
            p.active = not p.active
            p.save(update_fields=["active", "updated"])
            messages.success(request, "Their phones work again." if p.active else "Switched off: their phones cannot scan any more.")
        elif what == "settle":
            a = redeem.number(request.POST.get("amount"), "amount")
            if not a:
                raise Wrong("Type the amount.")
            a = -a if request.POST.get("way") == "got" else a
            Settlement.objects.create(partner=p, amount=a, method=(request.POST.get("method") or "")[:20], note=(request.POST.get("note") or "")[:160], by=request.user.username)
            messages.success(request, "Written down.")
        elif what == "unsettle":
            Settlement.objects.filter(partner=p, pk=request.POST.get("s")).delete()
        elif what == "delete":
            if p.redemptions.exists() or p.settlements.exists():
                raise Wrong("This partner has scans or payments. Switch it off instead of deleting it.")
            audit(request, "file-vouchers-partner-delete", p)
            p.delete()
            return redirect("/files/vouchers/partners/")
        audit(request, f"file-vouchers-partner-{what}", p)
        return redirect(f"/files/vouchers/partners/{pk}/")
    code = next((c for c in p.codes.order_by("-created") if c.usable), None)
    bases = relay.bases(request)
    links = {}
    if code and bases:
        page = relay.pages_base()
        away = next((b["url"] for b in bases if b["via"] == "relay"), "")
        near = next((b["url"] for b in bases if b["via"] == "network"), "")
        links = {"page": f"{page or near}/get/{code.code}", "apk": f"{away or near}/get/{code.code}/app.apk", "web": f"{page or near}/app/#{code.code}", "away": bool(away)}
        links["qr"] = json.dumps({"fv": 1, "s": code.code, "b": [b["url"] for b in bases]}, separators=(",", ":"))
    b = next(x for x in balances() if x["p"].pk == p.pk)
    return render(request, "fvouchers/partner.html", _ctx(
        request, "partners", p=p, code=code, links=links, b=b, tills=p.tills.filter(active=True), settlements=p.settlements.all()[:20], relay=relay.state(), apk=apk.present(),
        scans=p.redemptions.select_related("voucher__campaign", "till", "partner")[:25], methods=redeem.METHODS, takes=Campaign.objects.filter(active=True).filter(Q(partners=p) | Q(partners=None)).distinct()))


@staff(admin=True)
def partner_app(request, pk):
    """The app for this partner, straight from the box's page."""
    from .public import get_apk
    p = get_object_or_404(Partner, pk=pk)
    code = next((c for c in p.codes.order_by("-created") if c.usable), None)
    if code is None:
        raise Wrong("Make a setup code first: it goes into the app.")
    r = get_apk(request, code.code)
    if r.status_code == 200:
        r["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9]+", "-", p.name).strip("-").lower() or "partner"}-vouchers.apk"'
    return r


@staff(admin=True)
@require_POST
def till_off(request, pk):
    t = get_object_or_404(Till, pk=pk)
    t.active = False
    t.save(update_fields=["active", "updated"])
    audit(request, "file-vouchers-phone-off", t)
    messages.success(request, f"{t.name} is disconnected.")
    return redirect(f"/files/vouchers/partners/{t.partner_id}/")


@staff(admin=True)
@require_POST
def connection(request):
    s, what = FileVoucherSettings.get(), request.POST.get("do")
    if what == "home":
        u = (request.POST.get("home_url") or "").strip().rstrip("/")
        if u and not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d{1,5})?", u):
            raise Wrong("Write the address like http://192.168.1.10")
        s.home_url = relay.plain(u)
        s.save(update_fields=["home_url", "updated"])
        messages.success(request, "Saved." if s.home_url == u else f"Saved as {s.home_url}: Android refuses https with the box's own certificate.")
    elif what in ("on", "off"):
        why = relay.switch(what == "on")
        if why:
            messages.error(request, why)
        else:
            messages.success(request, "Partners reach this box from anywhere now, through TapTap." if what == "on" else "Closed. Partners only reach the box on its own network.")
    audit(request, f"file-vouchers-relay-{what}")
    return redirect("/files/vouchers/partners/")


@staff(admin=True)
def connection_test(request):
    ok, text = relay.check()
    return JsonResponse({"ok": True, "works": ok, "text": text})


C = "c/<uuid:pk>/"
P = "partners/<uuid:pk>/"
urlpatterns = [
    path("", home), path("campaigns/", campaigns), path("new/", campaign_form), path("example.xlsx", example),
    path(C, campaign), path(C + "edit/", campaign_form), path(C + "add/", add), path(C + "cards/", cards), path(C + "export.xlsx", export), path(C + "act/", act),
    path("scan/", scan), path("scan/<str:what>/", scan_api), path("undo/<uuid:pk>/", take_back),
    path("partners/", partners), path(P, partner), path(P + "app.apk", partner_app), path("phones/<uuid:pk>/off/", till_off), path("connection/", connection), path("connection/test/", connection_test),
]
