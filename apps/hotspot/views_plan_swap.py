"""Change plan — a batch's page and a voucher's page (services/plan_swap.py does the work).

GET  /hotspot/plan-swap/preview/?batch=<id>|voucher=<id>&to=<plan>&in_use=stay|keep|fresh&reprice=1   → JSON
POST /hotspot/plan-swap/                (batch|voucher, to, in_use, reprice)                     → back to the page
POST /hotspot/plan-swap/<id>/undo/                                                               → back to the page
"""
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path
from django.views.decorators.http import require_GET, require_POST

from apps.core.models import audit

from .models import Plan, PlanSwap, Voucher, VoucherBatch
from .services import plan_swap as PS


def choices():
    """Plans a voucher can move to: in use, not family (members) or TapTap member plans."""
    from apps.taptap.align import MEMBER_PROFILE
    return [p for p in Plan.objects.filter(active=True, family=False).order_by("position", "price")
            if p.name != "default" and not MEMBER_PROFILE.match(p.name)]


def _target(request, data):
    """(batch or None, vouchers, back url) from batch=… or voucher=…"""
    bid, vid = data.get("batch"), data.get("voucher")
    try:
        if bid:
            b = get_object_or_404(VoucherBatch.objects.select_related("plan"), pk=bid)
            return b, b.vouchers.select_related("plan").order_by("code"), f"/hotspot/batches/{b.pk}/"
        if vid:
            v = get_object_or_404(Voucher.objects.select_related("plan"), pk=vid)
            return None, [v], f"/hotspot/vouchers/{v.pk}/"
    except (ValueError, TypeError):
        pass
    raise Http404


def _options(data):
    in_use = data.get("in_use") if data.get("in_use") in PS.IN_USE else "stay"
    return in_use, str(data.get("reprice", "1")).lower() not in ("0", "", "false", "off", "no")


def _plan(data):
    try:
        return Plan.objects.filter(pk=data.get("to")).first()
    except (ValueError, TypeError):
        return None


@require_GET
def preview(request):
    _, vouchers, _ = _target(request, request.GET)
    dst = _plan(request.GET)
    if dst is None:
        return JsonResponse({"ok": False, "error": "Choose a plan."}, status=400)
    in_use, reprice = _options(request.GET)
    return JsonResponse({"ok": True, **PS.preview(vouchers, dst, in_use, reprice)})


@require_POST
def apply(request):
    batch, vouchers, back = _target(request, request.POST)
    dst = _plan(request.POST)
    if dst is None:
        messages.error(request, "Choose the plan to move to.")
        return redirect(back)
    in_use, reprice = _options(request.POST)
    by = request.user.get_username() or "admin"
    try:
        sw = PS.apply(vouchers, dst, by=by, in_use=in_use, reprice=reprice, batch=batch)
    except PS.SwapError as e:
        messages.error(request, str(e))
        return redirect(back)
    c = sw.counts
    parts = [f"{c['unused']} not used yet" if c.get("unused") else "", f"{c['in_use']} in use" if c.get("in_use") else ""]
    skipped = ", ".join(f"{n} {PS.SKIP_WORDS.get(w, w)}" for w, n in (c.get("skipped") or {}).items())
    messages.success(request, f"{sw.moved} voucher{'s' if sw.moved != 1 else ''} now on {dst.name}"
                     + (f" ({' and '.join(p for p in parts if p)})" if any(parts) else "")
                     + (f"; {c['repriced']} took its price" if c.get("repriced") else "") + "."
                     + (f" Left as they were: {skipped}." if skipped else "") + " TapTap and the routers follow.")
    audit(request, "hotspot.plan.change", batch or vouchers[0], to=dst.name, moved=sw.moved, in_use=in_use,
          reprice=reprice, swap=str(sw.pk))
    return redirect(back)


@require_POST
def undo(request, pk):
    sw = get_object_or_404(PlanSwap.objects.select_related("batch", "voucher"), pk=pk)
    back = (f"/hotspot/batches/{sw.batch_id}/" if sw.batch_id and not sw.voucher_id
            else f"/hotspot/vouchers/{sw.voucher_id}/" if sw.voucher_id else "/hotspot/vouchers/")
    try:
        n = PS.undo(sw, by=request.user.get_username() or "admin")
    except PS.SwapError as e:
        messages.error(request, str(e))
        return redirect(back)
    messages.success(request, f"Undone: {n} voucher{'s' if n != 1 else ''} back on {sw.from_name}."
                     + (f" {sw.moved - n} had changed since and stay as they are." if sw.moved > n else ""))
    audit(request, "hotspot.plan.undo", sw, back=n)
    return redirect(back)


def history(batch=None, voucher=None, limit=8):
    q = PlanSwap.objects.all()
    if batch is not None:
        q = q.filter(batch=batch)
    if voucher is not None:
        q = q.filter(before__has_key=str(voucher.pk)) if _json_keys() else q.filter(voucher=voucher)
    out = []
    for sw in q[:limit]:
        ok, why = PS.can_undo(sw)
        out.append({"sw": sw, "can_undo": ok, "why": why})
    return out


def _json_keys():
    from django.db import connection
    return connection.vendor in ("postgresql", "sqlite")


urlpatterns = [
    path("plan-swap/preview/", preview),
    path("plan-swap/", apply),
    path("plan-swap/<uuid:pk>/undo/", undo),
]
