"""
Print near you — printers that shop keepers host on our network, found and paid for from the customer portal.

The promise to the customer: your file stays on your phone.  The order only knows names and page counts.  When you
stand at the shop and the provider types your pickup code, your phone hands the file over and it goes straight to
the printer; the box deletes its temporary copy before the first page is out and purges the print server's copy
when the job is done.

Money
  cash   the provider takes it at the desk.  Any hosting fee is what the provider owes the network.
  wave   the customer pays into the network's Wave (the box's payment gateway) when ordering.  Wave has no "hold":
         the money waits THERE until the print is collected.  On collection the provider's share becomes a payout
         (sent at once with a Wave payout key, otherwise listed as owed).  Never collected or cancelled: given back
         (Wave refund), or listed "to give back" when Wave refuses.

Order life
  unpaid ─(Wave paid)─▶ ready ─(provider types the code)─▶ called ─(phone sends the files)─▶ printing ─▶ done
     └─────────────── cancelled / expired (refund when paid) ◀──────┘                           └─▶ failed (refund)
"""
import datetime
import logging
import math
import os
import re
import secrets
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from agent.client import AgentError

from ..models import (PrintMarketSettings, PrintOrder, PrintPayout, PrintProvider, PrintShop, new_pickup_code)
from .pipeline import agent

log = logging.getLogger("ehs.printing.market")

UPLOAD_DIR = Path(os.environ.get("EHS_PRINT_UPLOADS") or (Path(settings.DATA_DIR) / "print-uploads"))
KINDS = {".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".txt": "text"}
RANGES_RE = re.compile(r"^\d{1,5}(-\d{1,5})?(,\d{1,5}(-\d{1,5})?){0,200}$")
CALL_WAIT = 300          # seconds a "called" order waits for the customer's phone before it goes back to "ready"
PRINT_WAIT = 1800        # a job the printer never finishes is given up after this
MAX_FILES = 8
WAVE = "https://api.wave.com"


class MarketError(ValueError):
    pass


def D(v):
    return Decimal(str(v or 0))


def money(v):
    return D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def ms():
    return PrintMarketSettings.get()


def enabled():
    from apps.core.modules import is_enabled
    return is_enabled("printing") and ms().enabled


# ------------------------------------------------------------------ where things are
def metres(a, b):
    """Great-circle distance between (lat, lng) pairs."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(h)))


def bearing(a, b):
    la1, la2, dlo = math.radians(a[0]), math.radians(b[0]), math.radians(b[1] - a[1])
    y = math.sin(dlo) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dlo)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def valid_place(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return lat, lng


def place_of_ip(ip):
    """Roughly where a customer is when their phone shares no GPS: where their hotspot network is."""
    s = ms()
    try:
        from apps.hotspot.services.auth import network_for_ip
        net = network_for_ip(ip)
    except Exception:
        net = None
    return s.place_of(net.pk if net else None)


def gps_helper():
    s = ms()
    if s.gps_helper:
        return s.gps_helper
    try:
        from apps.core.modules import is_enabled
        from apps.taptap.models import TapTapLink
        tt = TapTapLink.get()
        if is_enabled("taptap") and tt.base_url and getattr(tt, "enabled", True):
            return tt.base_url.rstrip("/") + "/p/gps/"
    except Exception:
        pass
    return ""


# ------------------------------------------------------------------ prices
def quote(shop, pages, colour):
    unit = D(shop.price_colour if colour else shop.price_bw)
    sub = unit * pages
    disc = Decimal("0")
    if shop.discount_from and shop.discount_pct and pages >= shop.discount_from:
        disc = money(sub * shop.discount_pct / 100)
    total = money(sub - disc)
    fee = money(total * D(shop.provider.fee()) / 100)
    return {"unit": money(unit), "subtotal": money(sub), "discount": disc, "total": total, "fee": fee,
            "discount_pct": shop.discount_pct if disc else 0}


def shops(colour=False, pages=1, where=None):
    """Shops that can take this order now, each with its price and distance; the closest and the cheapest are
    marked, and the list is ordered closest first (cheapest first when nobody knows where the customer is)."""
    out = []
    for s in PrintShop.objects.filter(active=True, provider__active=True).select_related("provider", "printer"):
        if colour and not s.colour:
            continue
        if not s.printer_id or not s.printer.enabled:
            continue
        q = quote(s, pages, colour)
        dist = round(metres(where, (s.lat, s.lng))) if where and s.placed else None
        out.append({"id": str(s.pk), "name": s.name, "landmark": s.landmark, "hours": s.hours, "open": s.open,
                    "colour": s.colour, "lat": s.lat, "lng": s.lng, "distance": dist,
                    "bearing": round(bearing(where, (s.lat, s.lng))) if where and s.placed else None,
                    "unit": float(q["unit"]), "total": float(q["total"]), "discount": float(q["discount"]),
                    "discount_pct": q["discount_pct"],
                    "discount_from": s.discount_from if s.discount_pct else 0, "discount_offer": s.discount_pct,
                    "price_bw": float(s.price_bw), "price_colour": float(s.price_colour) if s.colour else None,
                    "walk_min": max(1, round(dist / 75)) if dist is not None else None, "tags": []})
    openers = [x for x in out if x["open"]]
    if openers:
        near = [x for x in openers if x["distance"] is not None]
        if near:
            min(near, key=lambda x: x["distance"])["tags"].append("closest")
        cheapest = min(openers, key=lambda x: (x["total"], x["distance"] if x["distance"] is not None else 1e12))
        cheapest["tags"].append("cheapest")
    out.sort(key=lambda x: (not x["open"], x["distance"] if x["distance"] is not None else 1e12, x["total"], x["name"]))
    return out


# ------------------------------------------------------------------ orders
def _count(ranges, total):
    seen = set()
    for part in ranges.split(","):
        a, _, b = part.partition("-")
        a, b = int(a), int(b or a)
        seen.update(range(max(1, min(a, b)), min(max(a, b), total) + 1))
    return len(seen)


def clean_files(files, limit_pages):
    """The customer's list → [{name, kind, total, ranges, pages, sent: False}] (names and counts only)."""
    if not isinstance(files, list) or not files:
        raise MarketError("Choose a file to print.")
    if len(files) > MAX_FILES:
        raise MarketError(f"At most {MAX_FILES} files in one order.")
    out = []
    for f in files:
        name = re.sub(r"[^\w .,()\-]", "_", str(f.get("name") or "file"))[:100]
        kind = KINDS.get(Path(name).suffix.lower())
        if not kind:
            raise MarketError(f"“{name}” can't be printed here. PDF files and photos (JPG, PNG) work — save Word "
                              "or Excel files as PDF first.")
        try:
            total = max(1, min(int(f.get("total") or 1), 5000))
        except (TypeError, ValueError):
            raise MarketError("Could not count the pages of that file.")
        ranges = str(f.get("ranges") or "").replace(" ", "")
        if kind != "pdf":
            total, ranges = (total if kind == "text" else 1), ""
        if ranges and not RANGES_RE.match(ranges):
            raise MarketError("Choose pages like 1-3,5.")
        pages = _count(ranges, total) if ranges else total
        if pages < 1:
            raise MarketError(f"No page of “{name}” is selected.")
        out.append({"name": name, "kind": kind, "total": total, "ranges": ranges, "pages": pages, "sent": False})
    if sum(f["pages"] for f in out) > limit_pages:
        raise MarketError(f"That is more than {limit_pages} pages — split it into two orders.")
    return out


def _new_code():
    for _ in range(40):
        c = new_pickup_code()
        if not PrintOrder.objects.filter(code=c, state__in=PrintOrder.OPEN).exists():
            return c
    raise MarketError("Could not make a pickup code — try again.")


def _new_ref():
    for _ in range(40):
        r = "P" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(7))
        if not PrintOrder.objects.filter(ref=r).exists():
            return r
    raise MarketError("try again")


def wave_gateway():
    try:
        from apps.billing.models import PaymentGateway
        from apps.core.modules import is_enabled
        if not is_enabled("billing"):
            return None
        return (PaymentGateway.objects.filter(enabled=True, kind="wave").first()
                or PaymentGateway.objects.filter(enabled=True, kind="sandbox").first())
    except Exception:
        return None


def create(shop, files, *, colour, copies=1, pay="cash", ip=None, where=None, phone="", return_url=""):
    s = ms()
    if not enabled():
        raise MarketError("Printing is switched off here.")
    if not shop.ready:
        raise MarketError(f"{shop.name} is closed right now — pick another one.")
    if colour and not shop.colour:
        raise MarketError(f"{shop.name} prints in black & white only.")
    try:
        copies = max(1, min(int(copies or 1), 50))
    except (TypeError, ValueError):
        copies = 1
    files = clean_files(files, s.max_pages)
    pages = sum(f["pages"] for f in files) * copies
    if pages > s.max_pages:
        raise MarketError(f"That is more than {s.max_pages} pages — split it into two orders.")
    key = f"ehs:market:new:{ip}"
    if ip and (cache.get(key) or 0) >= 12:
        raise MarketError("Too many orders from this phone. Wait a few minutes.")
    q = quote(shop, pages, colour)
    gw = wave_gateway() if pay == "wave" else None
    if pay == "wave" and gw is None:
        raise MarketError("Wave is not available here — choose cash on collection.")
    if pay not in ("wave", "cash"):
        raise MarketError("Choose Wave or cash.")
    dist = round(metres(where, (shop.lat, shop.lng))) if where and shop.placed else None
    o = PrintOrder.objects.create(
        ref=_new_ref(), code=_new_code(), shop=shop, provider=shop.provider, shop_name=shop.name, files=files,
        pages=pages, colour=bool(colour), copies=copies, unit_price=q["unit"], discount=q["discount"],
        price=q["total"], fee=q["fee"], pay=pay, money="pending" if pay == "wave" else "none",
        state="unpaid" if pay == "wave" else "ready", phone=str(phone or "")[:30], client_ip=ip, distance_m=dist,
        expires_at=timezone.now() + datetime.timedelta(hours=s.hold_hours or 12))
    if ip:
        cache.add(key, 0, 600)
        try:
            cache.incr(key)
        except ValueError:
            pass
    if pay == "wave":
        from apps.billing.models import Payment
        from apps.billing.services.gateways import adapter_for
        p = Payment.objects.create(gateway=gw, amount=o.price, phone=o.phone, reference=Payment.new_reference(),
                                   client_ip=ip, raw={"print_order": o.ref})
        try:
            res = adapter_for(gw).initiate(p, return_url.replace("{ref}", o.ref).replace("{token}", o.token))
        except Exception as exc:
            p.status = "failed"
            p.save(update_fields=["status", "updated"])
            o.state, o.money, o.note = "cancelled", "none", "Wave could not start the payment"
            o.save(update_fields=["state", "money", "note", "updated"])
            raise MarketError(f"Wave could not start the payment ({exc}). Choose cash on collection, or try again.")
        p.checkout_url = res.get("checkout_url") or ""
        p.provider_ref = res.get("provider_ref") or ""
        p.raw = {"print_order": o.ref, "initiate": res}
        p.save()
        o.payment = p
        o.save(update_fields=["payment", "updated"])
    return o


def payment_paid(payment):
    """billing.complete_payment hands us a paid Wave payment for an order (idempotent)."""
    with transaction.atomic():
        from apps.billing.models import Payment
        p = Payment.objects.select_for_update().get(pk=payment.pk)
        o = PrintOrder.objects.select_for_update().filter(ref=(p.raw or {}).get("print_order")).first()
        if p.status != "paid":
            p.status, p.paid_at = "paid", timezone.now()
            p.save(update_fields=["status", "paid_at", "updated"])
        if o is None:
            return p
        if o.state == "unpaid":
            o.state, o.money = "ready", "held"
            o.save(update_fields=["state", "money", "updated"])
        elif o.state in ("cancelled", "expired") and o.money in ("pending", "none"):
            o.money = "refund_due"          # paid after it was given up: give it back
            o.save(update_fields=["money", "updated"])
    if o.money == "refund_due":
        refund(o)
    return p


def refresh(o):
    """Bring an order up to date: the Wave payment, the customer's phone that never came, the printer's answer."""
    if o.state == "unpaid" and o.payment_id:
        from apps.billing.services.sales import refresh_payment
        p = refresh_payment(o.payment)
        o.refresh_from_db()
        if o.state == "unpaid" and p.status in ("failed", "expired"):
            o.state, o.money, o.note = "cancelled", "none", "The Wave payment did not go through"
            o.save(update_fields=["state", "money", "note", "updated"])
    if o.state == "called" and o.called_at and (timezone.now() - o.called_at).total_seconds() > CALL_WAIT \
            and not any(f.get("sent") for f in o.files):
        o.state, o.note = "ready", "The customer's phone did not send the file — ask them to open their print page"
        o.save(update_fields=["state", "note", "updated"])
    if o.state == "printing":
        _progress(o)
        o.refresh_from_db()
    if o.state in ("unpaid", "ready") and o.expires_at and o.expires_at < timezone.now():
        cancel(o, by="system", state="expired", note="Never collected")
        o.refresh_from_db()
    return o


def find_by_code(provider, code):
    code = re.sub(r"\D", "", str(code or ""))
    if len(code) != 6:
        return None
    o = PrintOrder.objects.filter(provider=provider, code=code, state__in=PrintOrder.OPEN).first()
    return refresh(o) if o else None


def call(o, by=""):
    """The provider typed the code (and has the cash, for a cash order): ask the customer's phone for the files."""
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        if o.state == "unpaid":
            raise MarketError("The Wave payment has not arrived yet.")
        if o.state not in ("ready", "called"):
            raise MarketError(f"This order is {o.get_state_display().lower()}.")
        if o.shop is None or not o.shop.printer_id:
            raise MarketError("This printer is no longer on the network.")
        o.state, o.called_at, o.note = "called", timezone.now(), ""
        if o.pay == "cash":
            o.money = "cash"
        o.save(update_fields=["state", "called_at", "note", "money", "updated"])
    return o


def uncall(o):
    PrintOrder.objects.filter(pk=o.pk, state="called").update(state="ready", money="none" if o.pay == "cash" else o.money)


def receive(o, index, upload):
    """One file from the customer's phone → the printer.  Nothing of it stays here."""
    s = ms()
    if o.state not in ("called", "printing"):
        raise MarketError("Give your code to the shop first — the file is sent when they enter it.")
    try:
        f = o.files[int(index)]
    except (IndexError, ValueError, TypeError):
        raise MarketError("No such file in this order.")
    if f.get("sent"):
        return o
    ext = Path(f["name"]).suffix.lower()
    if upload.size > s.max_file_mb * 1024 * 1024:
        raise MarketError(f"File too large (max {s.max_file_mb} MB).")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOAD_DIR / f"m-{int(time.time())}-{secrets.token_hex(8)}{ext}"
    try:
        with open(dest, "wb") as out:
            for chunk in upload.chunks():
                out.write(chunk)
        os.chmod(dest, 0o640)
        res = agent("print_market_send", path=str(dest), queue=o.shop.printer.name,
                    title=f"{o.ref} {f['name']}"[:120], copies=o.copies, color="color" if o.colour else "monochrome",
                    ranges=f.get("ranges") or "", max_pages=f["pages"], timeout=90)
    except AgentError as exc:
        raise MarketError(str(exc))
    finally:
        try:
            dest.unlink()                 # the agent already deleted it; this covers every other way out
        except OSError:
            pass
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        o.files[int(index)]["sent"] = True
        o.cups_jobs = list(o.cups_jobs or []) + [int(res["job_id"])]
        if all(x.get("sent") for x in o.files):
            o.state = "printing"
        o.save(update_fields=["files", "cups_jobs", "state", "updated"])
    return o


def _progress(o):
    try:
        st = agent("print_market_done", job_ids=list(o.cups_jobs or []), timeout=30)
    except AgentError as exc:
        log.warning("print order %s: %s", o.ref, exc)
        return o
    states = [v["state"] for v in st.values()]
    if states and all(x in ("completed", "gone") for x in states):
        return _done(o)
    if any(x in ("aborted", "canceled") for x in states):
        msg = next((v["message"] for v in st.values() if v["message"]), "") or "The printer refused the job"
        return _failed(o, msg)
    if o.called_at and (timezone.now() - o.called_at).total_seconds() > PRINT_WAIT:
        for j in o.cups_jobs or []:
            try:
                agent("print_cancel", job_id=j, purge=True)
            except AgentError:
                pass
        return _failed(o, "The printer did not answer (paper, toner or switched off?)")
    return o


def _done(o):
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        if o.state != "printing":
            return o
        o.state, o.done_at = "done", timezone.now()
        payout = None
        if o.pay == "wave":
            o.money = "owed"
            payout = PrintPayout.objects.create(provider=o.provider, order=o, amount=o.provider_gets,
                                                mobile=o.provider.wave_number, reference=f"PRN-{o.ref}")
        else:
            o.money = "cash"
        o.save(update_fields=["state", "done_at", "money", "updated"])
        if o.fee > 0:
            try:
                from apps.billing.models import Sale
                Sale.objects.create(channel="print", amount=o.fee, payment=o.payment,
                                    note=f"Hosting fee · {o.shop_name} · {o.ref}"[:200])
            except Exception:
                log.exception("print order %s: booking the fee", o.ref)
    if payout is not None and ms().payout_key:
        send_payout(payout)
    return o


def _failed(o, why):
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        if o.state != "printing":
            return o
        o.state, o.note = "failed", str(why)[:200]
        o.money = "refund_due" if o.pay == "wave" else "none"
        o.save(update_fields=["state", "note", "money", "updated"])
    if o.money == "refund_due":
        refund(o)
    return o


def retry(o):
    """After "could not print" (paper jam…): the same order, the same code, once the printer is fine again."""
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        if o.state != "failed" or o.money in ("refunded",):
            raise MarketError("This order can't be printed again.")
        for f in o.files:
            f["sent"] = False
        o.state, o.cups_jobs, o.note = "ready", [], ""
        o.money = "held" if o.pay == "wave" else "none"
        o.expires_at = timezone.now() + datetime.timedelta(hours=2)
        o.save()
    return o


def cancel(o, by="customer", state="cancelled", note=""):
    with transaction.atomic():
        o = PrintOrder.objects.select_for_update().get(pk=o.pk)
        if o.state not in ("unpaid", "ready", "called"):
            raise MarketError("This order can't be cancelled any more.")
        if o.state == "called" and any(f.get("sent") for f in o.files):
            raise MarketError("It is already printing.")
        o.state, o.note = state, (note or f"Cancelled by the {by}")[:200]
        o.money = "refund_due" if o.money == "held" else "none"
        o.save(update_fields=["state", "note", "money", "updated"])
    if o.money == "refund_due":
        refund(o)
    return o


# ------------------------------------------------------------------ Wave: give back, pay out
def _wave(method, path, key, body=None, idem=None, base=None):
    import json

    import requests
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if idem:
        headers["idempotency-key"] = idem
    r = requests.request(method, (base or WAVE) + path, headers=headers,
                         data=json.dumps(body, separators=(",", ":")) if body is not None else None, timeout=20)
    return r


def refund(o):
    """Give a held Wave payment back.  Sandbox payments are simply marked; when Wave refuses, the order stays
    "to give back" for the owner."""
    p = o.payment
    if o.money != "refund_due" or p is None:
        return o
    ok, why = False, ""
    if p.gateway.kind == "sandbox":
        ok = True
    elif p.gateway.kind == "wave" and p.provider_ref:
        try:
            r = _wave("POST", f"/v1/checkout/sessions/{p.provider_ref}/refund", p.gateway.api_key,
                      base=p.gateway.api_base or None)
            ok = r.status_code in (200, 201, 204)
            why = "" if ok else f"Wave {r.status_code}: {r.text[:120]}"
        except Exception as exc:
            why = f"Wave unreachable: {exc}"
    else:
        why = "Give it back by hand"
    if ok:
        o.money = "refunded"
        o.save(update_fields=["money", "updated"])
        p.raw = {**(p.raw or {}), "refunded": timezone.now().isoformat()}
        p.save(update_fields=["raw", "updated"])
    else:
        PrintOrder.objects.filter(pk=o.pk).update(note=(f"{o.note} · " if o.note else "") [:80] + why[:110])
        try:
            from apps.monitoring.services import notify
            notify("warning", "printing", f"Give {o.price:g} back to a print customer ({o.ref})",
                   f"{o.shop_name}: the order was not collected and Wave did not refund it by itself. {why}", 0)
        except Exception:
            pass
    return o


def e164(number):
    n = "".join(ch for ch in str(number or "") if ch.isdigit() or ch == "+")
    if n.startswith("+"):
        return n
    if n.startswith("00"):
        return "+" + n[2:]
    if len(n) == 7:
        return "+220" + n               # The Gambia
    if len(n) == 10 and n.startswith("220"):
        return "+" + n
    return ""


def send_payout(p):
    """Send what a provider is owed to their Wave number (idempotent: a retry never pays twice)."""
    key = ms().payout_key
    with transaction.atomic():
        p = PrintPayout.objects.select_for_update().get(pk=p.pk)
        if not key or p.status not in ("owed", "failed"):
            return p
        mobile = e164(p.mobile or p.provider.wave_number)
        if not mobile:
            p.status, p.error = "stuck", "The provider has no Wave number"
            p.save(update_fields=["status", "error", "updated"])
            return p
        if p.attempts >= 5:
            p.status = "stuck"
            p.save(update_fields=["status", "updated"])
            return p
        if p.status == "failed" or not p.idempotency_key:
            p.idempotency_key = f"{p.reference}-{p.attempts + 1}-{secrets.token_hex(4)}"
        p.attempts += 1
        p.status, p.mobile = "processing", mobile
        p.save(update_fields=["idempotency_key", "attempts", "status", "mobile", "updated"])
    body = {"currency": settings.CURRENCY, "receive_amount": str(int(p.amount)), "mobile": mobile,
            "client_reference": p.reference, "payment_reason": "Print collected"[:40], "name": p.provider.name[:60]}
    try:
        r = _wave("POST", "/v1/payout", key, body, idem=p.idempotency_key)
        if 500 <= r.status_code < 600:
            PrintPayout.objects.filter(pk=p.pk).update(error=f"Wave {r.status_code}"[:255])
            return p
        if r.status_code >= 400:
            PrintPayout.objects.filter(pk=p.pk).update(status="failed", error=f"Wave {r.status_code}: {r.text[:180]}"[:255])
            return p
        _apply_payout(p, r.json())
    except Exception as exc:
        PrintPayout.objects.filter(pk=p.pk).update(error=f"Wave unreachable: {exc}"[:255])
    return p


def _apply_payout(p, res):
    status = str(res.get("status") or "").lower()
    upd = {"wave_id": str(res.get("id") or "")[:80]}
    if status == "succeeded":
        upd.update(status="paid", paid_at=timezone.now(), paid_by="wave", error="")
    elif status in ("failed", "reversed"):
        err = res.get("payout_error") or {}
        upd.update(status="failed", error=str(err.get("error_message") or err or status)[:255])
    PrintPayout.objects.filter(pk=p.pk).update(**upd)
    if upd.get("status") == "paid" and p.order_id:
        PrintOrder.objects.filter(pk=p.order_id).update(money="paid_out")


def mark_paid(payouts, by):
    """The owner paid these by hand (cash, their own Wave app)."""
    n = 0
    for p in payouts:
        if p.status in ("owed", "failed", "stuck"):
            p.status, p.paid_at, p.paid_by, p.error = "paid", timezone.now(), by[:60], ""
            p.save(update_fields=["status", "paid_at", "paid_by", "error", "updated"])
            if p.order_id:
                PrintOrder.objects.filter(pk=p.order_id).update(money="paid_out")
            n += 1
    return n


def balances():
    """Per provider: what the network holds for them (Wave prints collected), what they owe (fees on cash prints)."""
    from django.db.models import Sum
    out = []
    for pr in PrintProvider.objects.all():
        owed = pr.payouts.filter(status__in=("owed", "failed", "stuck", "processing")).aggregate(t=Sum("amount"))["t"] or 0
        fees = pr.orders.filter(state="done", pay="cash", fee__gt=0, fee_settled=False).aggregate(t=Sum("fee"))["t"] or 0
        held = pr.orders.filter(state__in=("ready", "called", "printing"), money="held").aggregate(t=Sum("price"))["t"] or 0
        out.append({"provider": pr, "owed": D(owed), "fees": D(fees), "held": D(held), "net": D(owed) - D(fees)})
    return out


# ------------------------------------------------------------------ the provider's desk
def order_public(o, for_desk=False):
    d = {"ref": o.ref, "state": o.state, "state_label": o.get_state_display(), "pages": o.pages, "colour": o.colour,
         "copies": o.copies, "price": float(o.price), "discount": float(o.discount), "pay": o.pay, "money": o.money,
         "shop": o.shop_name, "note": o.note, "at": o.created.isoformat(),
         "files": [{"name": f["name"], "pages": f["pages"], "ranges": f.get("ranges") or "", "sent": bool(f.get("sent"))}
                   for f in o.files]}
    if for_desk:
        d.update(gets=float(o.provider_gets), fee=float(o.fee), distance=o.distance_m,
                 called=o.called_at.isoformat() if o.called_at else None)
    else:
        s = o.shop
        d.update(code=o.code if o.state in ("ready", "called", "unpaid") else "",
                 checkout=(o.payment.checkout_url if o.payment_id and o.state == "unpaid" else ""),
                 instructions=((o.payment.raw.get("initiate") or {}).get("instructions", "")
                               if o.payment_id and o.state == "unpaid" else ""),
                 lat=s.lat if s else None, lng=s.lng if s else None, landmark=s.landmark if s else "",
                 hours=s.hours if s else "", shop_id=str(s.pk) if s else "",
                 expires=o.expires_at.isoformat() if o.expires_at else None)
    return d


def desk(provider):
    """What the provider's screen shows: orders on their way, today's numbers."""
    now = timezone.now()
    PrintShop.objects.filter(provider=provider).update(seen=now)
    live = [refresh(o) for o in PrintOrder.objects.filter(provider=provider, state__in=PrintOrder.OPEN)[:60]]
    live = [o for o in live if o.is_open]
    day = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    done = list(PrintOrder.objects.filter(provider=provider, state="done", done_at__gte=day)[:200])
    recent = PrintOrder.objects.filter(provider=provider, updated__gte=now - datetime.timedelta(hours=6)) \
        .exclude(state__in=PrintOrder.OPEN)[:12]
    return {"orders": [order_public(o, True) for o in live],
            "recent": [order_public(o, True) for o in recent],
            "today": {"prints": len(done), "pages": sum(o.pages for o in done),
                      "cash": float(sum(o.price for o in done if o.pay == "cash")),
                      "wave": float(sum(o.provider_gets for o in done if o.pay == "wave")),
                      "fees": float(sum(o.fee for o in done if o.pay == "cash"))},
            "shops": [{"id": str(s.pk), "name": s.name, "open": s.open,
                       "printer": (s.printer.state or "unknown") if s.printer_id else "none",
                       "message": s.printer.state_message if s.printer_id else "",
                       "price_bw": float(s.price_bw), "price_colour": float(s.price_colour), "colour": s.colour,
                       "discount_from": s.discount_from, "discount_pct": s.discount_pct}
                      for s in provider.shops.select_related("printer")]}


# ------------------------------------------------------------------ hosting a printer
def candidates(minutes=30):
    """Devices that could be the printer that was just plugged in or joined the Wi-Fi: DHCP leases and
    neighbours, newest first, with their maker — printers' makers first."""
    from agent import client as agent_client
    from apps.devices.services.oui import vendor
    from apps.hotspot.models import MacRule
    seen = {}
    try:
        for n in agent_client.call("neighbors", timeout=8) or []:
            if n.get("mac") and n.get("ip") and n.get("state", "").upper() not in ("FAILED", "INCOMPLETE"):
                seen[n["mac"].lower()] = {"mac": n["mac"].lower(), "ip": n["ip"], "iface": n.get("iface") or "",
                                          "name": "", "age": None}
    except Exception:
        pass
    try:
        from apps.network.services import read_leases
        for le in read_leases():
            m = (le.get("mac") or "").lower()
            if m:
                d = seen.setdefault(m, {"mac": m, "ip": le.get("ip"), "iface": "", "name": "", "age": None})
                d["ip"] = le.get("ip") or d["ip"]
                d["name"] = le.get("hostname") or le.get("name") or ""
    except Exception:
        pass
    taken = set(PrintShop.objects.exclude(mac="").values_list("mac", flat=True))
    ruled = dict(MacRule.objects.values_list("mac", "action"))
    makers = ("hp", "hewlett", "canon", "epson", "brother", "xerox", "kyocera", "ricoh", "lexmark", "samsung",
              "konica", "oki", "sharp", "toshiba", "pantum", "zebra", "seiko")
    out = []
    for d in seen.values():
        v = vendor(d["mac"]) or ""
        d["vendor"] = v
        d["likely"] = any(k in v.lower() for k in makers) or any(k in (d["name"] or "").lower() for k in
                                                                 makers + ("print", "laserjet", "deskjet", "npi"))
        d["hosted"] = d["mac"] in taken
        d["rule"] = ruled.get(d["mac"], "")
        out.append(d)
    out.sort(key=lambda d: (d["hosted"], not d["likely"], d["ip"] or ""))
    return out[:80]


def network_of(ip):
    """(Network or None, WanLink or None) whose subnet holds this address."""
    import ipaddress

    from apps.network.models import Network, WanLink
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return None, None
    for n in Network.objects.all():
        try:
            if a in ipaddress.IPv4Interface(n.cidr).network:
                return n, None
        except ValueError:
            continue
    for w in WanLink.objects.filter(enabled=True, proto="static"):
        try:
            if w.address and a in ipaddress.IPv4Interface(w.address).network:
                return None, w
        except ValueError:
            continue
    return None, None


def host_printer(*, provider, name, mac, ip, colour=None, link="cable", landmark="", hours="", lat=None, lng=None,
                 accuracy=None, price_bw=5, price_colour=15, discount_from=0, discount_pct=0, by="", uri="",
                 driver="everywhere"):
    """Everything "host this printer" means, in one go:
       fixed address (DHCP reservation) · on the network without internet · a print queue · a shop customers see.
    → (shop, notes[]) — notes say what still needs the owner (an Apply, a driver…)."""
    from django.utils.text import slugify
    from engine.util import ConfigError
    from engine.util import ip4 as _ip4
    from engine.util import mac as _mac

    from apps.hotspot.models import MacRule
    from apps.network.models import StaticLease

    from ..models import Printer
    from . import printers as printer_svc
    notes = []
    try:
        mac = _mac(mac) if mac else ""
        ip = _ip4(ip)
    except ConfigError as exc:
        raise MarketError(str(exc))
    name = (name or "").strip()[:80]
    if not name:
        raise MarketError("Give the printer a name customers will recognise.")
    if PrintShop.objects.filter(mac=mac).exclude(mac="").exists():
        raise MarketError("This printer is already hosted.")
    probe = {}
    if not uri:
        try:
            probe = agent("print_probe", host=ip, timeout=40)
        except AgentError as exc:
            probe = {"ok": False, "error": str(exc)}
        if not probe.get("ok"):
            raise MarketError(f"No printer answered at {ip}. Is it switched on and on this network? "
                              "(Network printing — IPP/AirPrint or port 9100 — must be on in the printer's menu.)")
        uri = probe["uri"]
        if not probe.get("everywhere") and driver == "everywhere":
            driver = "raw"
            notes.append("This printer does not speak driverless printing: it was added as a raw printer. If pages "
                         "come out wrong, pick its driver under Print service › Printers.")
    if colour is None:
        colour = bool(probe.get("color"))
    with transaction.atomic():
        if mac:
            net, wan = network_of(ip)
            if net or wan:
                StaticLease.objects.filter(mac__iexact=mac).delete()
                StaticLease.objects.filter(ip=ip).exclude(mac__iexact=mac).delete()
                StaticLease.objects.create(network=net, wan=wan, mac=mac, ip=ip,
                                           name=("print-" + slugify(name))[:40] or "printer")
                notes.append(f"{ip} is now reserved for this printer.")
            else:
                notes.append(f"{ip} is not on a network the box hands out addresses for: set this address as fixed "
                             "on the printer itself.")
            MacRule.objects.update_or_create(mac=mac, defaults={"action": "local",
                                                                "comment": f"Hosted printer: {name}"[:120]})
        base = slugify(name)[:40] or "printer"
        q, i = "shop-" + base, 2
        while Printer.objects.filter(name=q).exists():
            q, i = f"shop-{base}-{i}", i + 1
        pr = Printer.objects.create(name=q, display_name=name, device_uri=uri, driver=driver, location=landmark[:120],
                                    mode="direct", shared=False, is_colour=bool(colour), duplex=bool(probe.get("duplex")),
                                    price_mono=price_bw, price_colour=price_colour, model_name=(probe.get("model") or "")[:120])
        place = valid_place(lat, lng)
        shop = PrintShop.objects.create(
            provider=provider, printer=pr, name=name, landmark=landmark[:120], hours=hours[:80], link=link,
            mac=mac, ip=ip, colour=bool(colour), price_bw=D(price_bw), price_colour=D(price_colour),
            discount_from=int(discount_from or 0), discount_pct=min(90, int(discount_pct or 0)),
            lat=place[0] if place else None, lng=place[1] if place else None,
            accuracy=float(accuracy) if accuracy not in (None, "") else None,
            located_by=by[:60] if place else "", located_at=timezone.now() if place else None)
    err = printer_svc.provision(pr)
    if err:
        notes.append(f"The print queue could not be made yet: {err}")
    if not place:
        notes.append("It has no place on the map yet — customers can't see how far it is.")
    notes.append("Press Apply so the fixed address and “no internet” take effect.")
    return shop, notes


def unhost(shop):
    """Take a hosted printer off: queue, reservation, rule.  Orders stay as history."""
    from apps.hotspot.models import MacRule
    from apps.network.models import StaticLease

    from . import printers as printer_svc
    for o in shop.orders.filter(state__in=PrintOrder.OPEN):
        try:
            cancel(o, by="network", note="The printer left the network")
        except MarketError:
            pass
    if shop.mac:
        StaticLease.objects.filter(mac__iexact=shop.mac).delete()
        MacRule.objects.filter(mac__iexact=shop.mac, action="local").delete()
    if shop.printer_id:
        printer_svc.remove(shop.printer)
        shop.printer.delete()
    shop.delete()


# ------------------------------------------------------------------ housekeeping (every minute)
def tick():
    n = {"orders": 0, "payouts": 0}
    for o in PrintOrder.objects.filter(state__in=PrintOrder.OPEN)[:300]:
        refresh(o)
        n["orders"] += 1
    for o in PrintOrder.objects.filter(money="refund_due", updated__lt=timezone.now() - datetime.timedelta(hours=1),
                                       updated__gt=timezone.now() - datetime.timedelta(days=2))[:20]:
        refund(o)
    if ms().payout_key:
        for p in PrintPayout.objects.filter(status__in=("owed", "failed"))[:30]:
            send_payout(p)
            n["payouts"] += 1
        for p in PrintPayout.objects.filter(status="processing",
                                            updated__lt=timezone.now() - datetime.timedelta(minutes=2))[:30]:
            try:
                if p.wave_id:
                    r = _wave("GET", f"/v1/payout/{p.wave_id}", ms().payout_key)
                    if r.status_code == 200:
                        _apply_payout(p, r.json())
                else:                            # the first answer never came: the same key returns the same payout
                    PrintPayout.objects.filter(pk=p.pk).update(status="owed")
            except Exception as exc:
                PrintPayout.objects.filter(pk=p.pk).update(error=f"Could not check: {exc}"[:255])
    # leftovers of an upload that was interrupted: never older than a few minutes
    try:
        for f in UPLOAD_DIR.glob("m-*"):
            if time.time() - f.stat().st_mtime > 300:
                f.unlink()
    except OSError:
        pass
    return n
