import csv

from django.contrib import messages
from django.contrib.auth.hashers import identify_hasher
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from agent import client as agent
from apps.core.crud import Col, Crud, SingletonCrud
from apps.core.models import ApplianceSettings, audit

from .models import (HotspotSettings, MacRule, Member, Plan, PortalTheme, Session, Voucher, VoucherBatch,
                     WalledGarden)
from . import views_family as vf
from .services.auth import close_session, sync_kernel
from .services.printing import render_pdf
from .services.vouchers import create_batch


def human_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def human_secs(s):
    if s is None:
        return "∞"
    s = int(s)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, _ = divmod(s, 60)
    return (f"{d}d " if d else "") + (f"{h}h " if h or d else "") + f"{m}m"


# ---------------------------------------------------------------- sessions
class SessionsView(View):
    def get(self, request):
        if request.GET.get("format") == "json":
            return JsonResponse({"sessions": [_session_row(s) for s in
                                              Session.objects.filter(status="active").select_related(
                                                  "voucher__plan", "member__plan", "network", "nas")]})
        ended = Session.objects.filter(status="ended").select_related("voucher", "member")[:50]
        return render(request, "hotspot/sessions.html", {"ended": ended})

    def post(self, request):
        s = get_object_or_404(Session, pk=request.POST.get("session"))
        action = request.POST.get("action")
        if action == "kick":
            close_session(s, f"kicked by {request.user}")
            audit(request, "session-kick", s)
        elif action == "block" and s.mac:
            MacRule.objects.update_or_create(mac=s.mac, defaults={"action": "block", "comment": f"Blocked from session {s.ip}"})
            agent.call("mac_block", mac_addr=s.mac, block=True)
            close_session(s, "blocked")
            audit(request, "mac-block", s)
        if request.headers.get("x-requested-with") == "fetch":
            return JsonResponse({"ok": True})
        return redirect("/hotspot/sessions/")


def _session_row(s):
    owner = s.voucher or s.member
    left = owner.seconds_left() if owner else None
    from apps.devices.services.oui import vendor
    plan = owner.plan.name if owner else ("Router user" if s.nas_id else "Trial")
    where = s.network.name if s.network else (f"MikroTik {s.nas.name}" if s.nas_id else "")
    return {"id": str(s.pk), "label": s.label, "plan": plan, "ip": s.ip, "mac": s.mac,
            "vendor": vendor(s.mac), "network": where,
            "since": timezone.localtime(s.started_at).strftime("%H:%M"), "duration": human_secs(s.seconds),
            "left": human_secs(left), "down": human_bytes(s.bytes_down), "up": human_bytes(s.bytes_up),
            "rate_down": round(s.rate_down_bps / 1e6, 2), "rate_up": round(s.rate_up_bps / 1e6, 2),
            "speed": f"{s.down_kbps / 1024:g}/{s.up_kbps / 1024:g}", "throttled": s.throttled,
            "voucher_url": f"/hotspot/vouchers/{s.voucher_id}/" if s.voucher_id else ""}


# ---------------------------------------------------------------- vouchers
class VouchersView(View):
    def get(self, request):
        qs = Voucher.objects.select_related("plan", "batch", "reseller")
        st, plan, q, batch = (request.GET.get(k, "") for k in ("status", "plan", "q", "batch"))
        removed = request.GET.get("removed") == "1"
        # cleared codes (System › Clean-up) and codes TapTap removed stay on the box so they never come back as new,
        # out of the list unless asked for — or searched for by their code
        if removed:
            qs = qs.filter(removed_at__isnull=False)
        elif not q:
            qs = qs.filter(removed_at__isnull=True)
        if st:
            qs = qs.filter(status=st)
        if plan:
            qs = qs.filter(plan_id=plan)                # a plan in the bin: its vouchers, asked for by name
        else:
            qs = qs.filter(plan__deleted_at__isnull=True)       # the bin's vouchers stay in the bin
        if batch:
            qs = qs.filter(batch_id=batch)
        if q:
            qs = qs.filter(Q(code__icontains=q.replace(" ", "")) | Q(customer_phone__icontains=q) | Q(note__icontains=q))
        counts = dict(Voucher.objects.filter(plan__deleted_at__isnull=True, removed_at__isnull=True)
                      .values_list("status").annotate(n=Count("id")))
        n_removed = Voucher.objects.filter(removed_at__isnull=False).count()
        from apps.billing.models import Reseller
        return render(request, "hotspot/vouchers.html", {
            "page": Paginator(qs, 60).get_page(request.GET.get("page")), "plans": Plan.objects.filter(active=True),
            "batches": VoucherBatch.objects.select_related("plan")[:30], "counts": counts,
            "resellers": Reseller.objects.filter(active=True), "f": request.GET, "statuses": Voucher.STATUS,
            "removed": removed, "n_removed": n_removed})

    def post(self, request):
        from apps.billing.services.sales import record_cash_batch, reseller_buy_batch
        from apps.billing.models import Reseller
        plan = get_object_or_404(Plan, pk=request.POST.get("plan"))
        qty = int(request.POST.get("quantity") or 0)
        reseller = Reseller.objects.filter(pk=request.POST.get("reseller") or None).first()
        try:
            if reseller and request.POST.get("charge_wallet") == "on":
                batch = reseller_buy_batch(reseller, plan, qty, user=request.user)
            else:
                batch = create_batch(plan=plan, quantity=qty, name=request.POST.get("name", ""), user=request.user,
                                     reseller=reseller, note=request.POST.get("note", ""),
                                     length=int(request.POST.get("length") or 0) or None)
                if request.POST.get("record_sale") == "on":
                    record_cash_batch(batch, request.user)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("/hotspot/vouchers/")
        audit(request, "batch-create", batch, quantity=qty)
        messages.success(request, f"{qty} vouchers created.")
        return redirect(f"/hotspot/batches/{batch.pk}/")


class VoucherDetailView(View):
    def get(self, request, pk):
        from .views_guard import KIND_ICON
        v = get_object_or_404(Voucher.objects.select_related("plan", "batch"), pk=pk)
        counters = list(v.router_counters.select_related("router").order_by("router__name"))
        from . import views_plan_swap as ps
        from .services.plan_swap import kind as ps_kind
        return render(request, "hotspot/voucher_detail.html", {
            "ps_plans": ps.choices(), "ps_current": v.plan, "ps_kind": ps_kind(v), "ps_history": ps.history(voucher=v, limit=5),
            "v": v, "sessions": v.sessions.all()[:50], "left": human_secs(v.seconds_left()),
            "data_left": human_bytes(v.bytes_left()) if v.bytes_left() is not None else "Unlimited",
            "used": human_bytes(v.used_bytes), "events": v.events.all()[:40], "icons": KIND_ICON,
            "counters": counters, "pending": v.events.filter(pending=True).first(),
            "has_left": v.is_usable_ignoring_status(), "calendar": v.plan.plan_type == "validity" and v.limit_uptime is None,
            "extra": human_secs(v.extra_seconds) if v.extra_seconds else "",
            "extra_data": human_bytes(v.extra_bytes) if v.extra_bytes else ""})

    def post(self, request, pk):
        from .services import guard
        v = get_object_or_404(Voucher.objects.select_related("plan"), pk=pk)
        a = request.POST.get("action")
        by = request.user.get_username() or "admin"
        msg = "Voucher updated."
        try:
            with guard.acting(by):
                if a == "disable":
                    v.status = "disabled"
                    v.save()
                    for s in v.sessions.filter(status="active"):
                        close_session(s, "voucher disabled")
                elif a == "enable":
                    guard.enable(v, by)
                    msg = ("Switched on — it stays ended (it had used everything): add time to bring it back."
                           if v.is_ended else "Switched on.")
                elif a == "reset_devices":
                    v.bound_macs = []
                    v.save()
                    for s in v.sessions.filter(status="active"):
                        close_session(s, "devices reset")
                elif a in ("extend", "add_time"):
                    minutes = int(request.POST.get("minutes") or 0) + 60 * int(request.POST.get("hours") or 0)
                    guard.add_time(v, minutes * 60, by, request.POST.get("note", "").strip()[:120])
                    msg = f"+{guard._human(minutes * 60)} — {human_secs(v.seconds_left())} left now."
                elif a == "add_data":
                    mb = int(request.POST.get("mb") or 0)
                    guard.add_data(v, mb * 1024 * 1024, by, request.POST.get("note", "").strip()[:120])
                    msg = f"+{mb} MB added."
                elif a == "calendar":
                    guard.extend_calendar(v, int(request.POST.get("days") or 0), by)
                    msg = "Calendar extended."
                elif a == "end_now":
                    guard.end_now(v, by, request.POST.get("why", "").strip()[:60])
                    msg = "Ended. It is off every router and won't work again unless you add time or reopen it."
                elif a == "reopen":
                    guard.reopen(v, by)
                    msg = "Reopened — it works again with what it had left."
                elif a == "renew":
                    if request.POST.get("confirm") != v.code:
                        raise ValueError("Type the code to confirm giving it again as new.")
                    guard.renew(v, by, request.POST.get("note", "").strip()[:120])
                    msg = "Given again as new: its old use no longer counts, on the box and on every router."
                elif a == "sell":
                    v.sold, v.sold_at = True, timezone.now()
                    v.save()
                    from apps.billing.models import Sale
                    Sale.objects.create(channel="cash", plan=v.plan, voucher=v, amount=v.price, created_by=request.user)
                else:
                    raise ValueError("Unknown action.")
        except ValueError as e:
            messages.error(request, str(e))
            return redirect(f"/hotspot/vouchers/{v.pk}/")
        audit(request, f"voucher-{a}", v)
        messages.success(request, msg)
        return redirect(f"/hotspot/vouchers/{v.pk}/")


class QuickSellView(View):
    """Shop counter: pick a plan, get one code on a 58mm receipt."""

    def post(self, request):
        from apps.billing.models import Sale
        from .services.vouchers import single_voucher
        plan = get_object_or_404(Plan, pk=request.POST.get("plan"))
        v = single_voucher(plan, phone=request.POST.get("phone", ""))
        Sale.objects.create(channel="cash", plan=plan, voucher=v, amount=plan.price, created_by=request.user)
        audit(request, "quick-sell", v)
        return render(request, "hotspot/receipt.html", {"v": v, "s": ApplianceSettings.get(), "hs": HotspotSettings.get()})


class BatchView(View):
    def get(self, request, pk):
        b = get_object_or_404(VoucherBatch.objects.select_related("plan", "reseller"), pk=pk)
        fmt = request.GET.get("format")
        vouchers = b.vouchers.select_related("plan").order_by("code")
        if fmt == "pdf":
            b.printed_at = timezone.now()
            b.save(update_fields=["printed_at"])
            pdf = render_pdf(list(vouchers), ApplianceSettings.get().business_name,
                             cols=int(request.GET.get("cols", 4)), rows=int(request.GET.get("rows", 10)))
            resp = HttpResponse(pdf, content_type="application/pdf")
            resp["Content-Disposition"] = f'inline; filename="vouchers-{b.pk.hex[:8]}.pdf"'
            return resp
        if fmt == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="vouchers-{b.pk.hex[:8]}.csv"'
            w = csv.writer(resp)
            w.writerow(["code", "plan", "price", "status", "first_used", "expires"])
            for v in vouchers:
                w.writerow([v.code, v.plan.name, v.price, v.status, v.first_used_at or "", v.expires_at or ""])
            return resp
        stats = dict(vouchers.order_by().values_list("status").annotate(n=Count("id")))   # no ORDER BY in the GROUP BY
        from . import designs
        from .models import VoucherDesign
        hs = HotspotSettings.get()
        from . import views_plan_swap as ps
        return render(request, "hotspot/batch.html", {"b": b, "vouchers": vouchers, "stats": stats,
                                                      "hs": hs, "s": ApplianceSettings.get(),
                                                      "printing": designs.shown_voucher_design(hs),
                                                      "vdesigns": VoucherDesign.objects.all(),
                                                      "ps_plans": ps.choices(), "ps_current": b.plan,
                                                      "ps_history": ps.history(batch=b),
                                                      "ps_in_use": stats.get("active", 0)})

    def post(self, request, pk):
        b = get_object_or_404(VoucherBatch, pk=pk)
        if request.POST.get("action") == "disable_unused":
            n = b.vouchers.filter(status="unused").update(status="disabled")
            if n:
                from apps.taptap.outbox import vouchers_changed
                vouchers_changed("batch disabled on the box")
            messages.success(request, f"{n} unused vouchers disabled.")
        audit(request, "batch-" + request.POST.get("action", ""), b)
        return redirect(f"/hotspot/batches/{b.pk}/")


# ----------------------------------------------------------------- cruds
class PlanCrud(Crud):
    model = Plan
    slug = "plans"
    title = "Plans & pricing"
    icon = "bi-box-seam"
    list_template = "hotspot/plans.html"
    fields = ["name", "price", "plan_type", "minutes", "validity_days", "data_mb", "down_kbps", "up_kbps",
              "burst_down_kbps", "burst_up_kbps", "fup_mb", "fup_down_kbps", "fup_up_kbps", "max_devices",
              "hour_start", "hour_end", "sell_online", "color", "position", "active",
              "family", "away_mb", "away_every_days", "home_share", "seat_swap_days", "talk"]
    sections = [("Plan", ["name", "price", "color", "position", "active", "sell_online"]),
                ("Time & data", ["plan_type", "minutes", "validity_days", "data_mb", "max_devices"]),
                ("Speed", ["down_kbps", "up_kbps", "burst_down_kbps", "burst_up_kbps"]),
                ("Fair use (slow down instead of cut off)", ["fup_mb", "fup_down_kbps", "fup_up_kbps"]),
                ("Hours of use (optional)", ["hour_start", "hour_end"]),
                ("Family plan — members' logins stay with the family (Hotspot › Family & sharing)",
                 ["family", "away_mb", "away_every_days", "home_share", "seat_swap_days"]),
                ("Calls & messages (EHS Talk)", ["talk"])]


    @classmethod
    def extra_context(cls, request, obj):
        from .services import plan_bin
        return {"bin": list(plan_bin.binned()[:50])} if obj is None else {}

    @classmethod
    def urls(cls):
        out = [u for u in super().urls() if not str(u.pattern).endswith("/delete/")]
        return out + [path(f"{cls.slug}/prices/", PlanPrices.as_view(), name="hotspot-plans-prices"),
                      path(f"{cls.slug}/<uuid:pk>/taptap-price/", PlanPrices.as_view(), name="hotspot-plans-taptap-price"),
                      path(f"{cls.slug}/<uuid:pk>/delete/", PlanDelete.as_view(), name="hotspot-plans-delete"),
                      path(f"{cls.slug}/<uuid:pk>/toggle/", PlanToggle.as_view(), name="hotspot-plans-toggle"),
                      path(f"{cls.slug}/bin/<uuid:pk>/", PlanBin.as_view(), name="hotspot-plans-bin")]


class PlanToggle(View):
    """Switch a plan off (not sold, not on the portal or in TapTap Link's lists; codes already sold keep working) or on."""

    def post(self, request, pk):
        p = get_object_or_404(Plan, pk=pk)
        p.active = not p.active
        p.save(update_fields=["active", "updated"])
        audit(request, "plan-on" if p.active else "plan-off", p)
        if p.active:
            messages.success(request, f"“{p.name}” is on again: sold and shown.")
        else:
            messages.success(request, f"“{p.name}” is off: no longer sold or shown. Codes already sold keep working.")
        return redirect(PlanCrud.base_url())


class PlanPrices(View):
    """Prices: ask TapTap now (and read what the router profiles carry), or take TapTap's price for one plan."""

    def post(self, request, pk=None):
        from apps.taptap import boxdata
        if pk:
            p = get_object_or_404(Plan, pk=pk)
            try:
                price = boxdata.take_taptap_price(p)
                audit(request, "plan-price-taptap", p, price=str(price))
                messages.success(request, f"“{p.name}” now costs {price:g}, as on TapTap.")
            except ValueError as e:
                messages.error(request, str(e))
            return redirect(PlanCrud.base_url())
        before = dict(Plan.objects.values_list("pk", "price"))
        from apps.taptap.align import fill_missing_prices
        fill_missing_prices()
        asked = ""
        try:
            from apps.taptap import fleet
            ans = fleet.checkin(force=True, timeout=15)
            asked = "" if ans else (fleet.state().last_error or "TapTap didn't answer")
        except Exception as e:                           # noqa: BLE001
            asked = str(e)[:160]
        changed = [p for p in Plan.objects.all() if before.get(p.pk) != p.price]
        differ = [p for p in Plan.objects.all() if (p.ros_extra or {}).get("taptap_price_differs")]
        if changed:
            messages.success(request, "Prices filled in: " + ", ".join(f"{p.name} {p.price:g}" for p in changed[:8]) + ".")
        elif not asked:
            messages.info(request, "No plan without a price found a price."
                          + (" Some differ from TapTap: see the plans marked “TapTap says”." if differ else ""))
        if asked:
            messages.warning(request, f"Prices from your TapTap account need the box's TapTap check-in: {asked}")
        return redirect(PlanCrud.base_url())


class PlanDelete(View):
    """Delete a plan: at once when nothing uses it, into the bin (with its vouchers) when something does."""

    def get(self, request, pk):
        from .services import plan_bin
        p = get_object_or_404(Plan, pk=pk)
        return render(request, "hotspot/plan_delete.html", {"p": p, "u": plan_bin.usage(p), "base_url": PlanCrud.base_url()})

    def post(self, request, pk):
        from .services import plan_bin
        p = get_object_or_404(Plan, pk=pk)
        try:
            how = plan_bin.delete(p, request.user)
        except plan_bin.PlanInUse as e:
            messages.error(request, str(e))
            return redirect(f"{PlanCrud.base_url()}{pk}/delete/")
        audit(request, "delete" if how == "deleted" else "plan-bin", p)
        messages.success(request, f"Plan “{p.name}” deleted." if how == "deleted" else
                         f"Plan “{p.name}” is in the bin with its vouchers. Codes customers hold keep working; "
                         "restore it or delete it permanently from the bin below.")
        return redirect(PlanCrud.base_url() + ("#bin" if how == "binned" else ""))


class PlanBin(View):
    """A plan in the bin: restore it, or delete it permanently (with its vouchers — sales and payments stay)."""

    def get(self, request, pk):
        from .services import plan_bin
        p = get_object_or_404(Plan.all_objects, pk=pk, deleted_at__isnull=False)
        return render(request, "hotspot/plan_delete.html", {"p": p, "u": plan_bin.usage(p), "binned": True,
                                                             "base_url": PlanCrud.base_url()})

    def post(self, request, pk):
        from .services import plan_bin
        p = get_object_or_404(Plan.all_objects, pk=pk, deleted_at__isnull=False)
        if not _is_admin(request):
            messages.error(request, "Only an admin can restore or delete plans.")
            return redirect(PlanCrud.base_url() + "#bin")
        act = request.POST.get("action")
        try:
            if act == "restore":
                plan_bin.restore(p)
                audit(request, "plan-restore", p)
                messages.success(request, f"Plan “{p.name}” is back, with its vouchers.")
            elif act == "purge":
                if (request.POST.get("confirm") or "").strip() != p.name:
                    messages.error(request, "Type the plan's name exactly to delete it permanently.")
                    return redirect(f"{PlanCrud.base_url()}bin/{pk}/")
                name = p.name
                out = plan_bin.purge(p, request.user)
                audit(request, "plan-purge", None, plan=name, **out)
                messages.success(request, f"“{name}” deleted permanently with {out['vouchers']} voucher(s) and "
                                          f"{out['batches']} batch(es). Kept in the books: {out['sales_kept']} sale(s), "
                                          f"{out['payments_kept']} payment(s).")
        except plan_bin.PlanInUse as e:
            messages.error(request, str(e))
        return redirect(PlanCrud.base_url() + "#bin")


def _is_admin(request):
    try:
        from apps.core.models import role_of
        return role_of(request.user) in ("superadmin", "admin") or request.user.is_superuser
    except Exception:                                   # noqa: BLE001
        return request.user.is_superuser


class MemberCrud(Crud):
    model = Member
    slug = "members"
    title = "Members (subscribers)"
    icon = "bi-person-badge"
    fields = ["username", "password", "full_name", "phone", "email", "plan", "expires_at", "active", "note",
              "lock_mode", "lock_routers", "lock_learn"]
    sections = [("Member", ["username", "password", "full_name", "phone", "email", "plan", "expires_at", "active", "note"]),
                ("Wi-Fi router lock — stop shared logins", ["lock_mode", "lock_routers", "lock_learn"])]
    columns = ["username", "full_name", "phone", "plan", "expires_at", "active", Col("chap_ready", "Any router")]
    search = ["username", "full_name", "phone"]
    help = ("Any router ✓: the box can check the member's password however a router sends it — MikroTik and TapTap "
            "login pages send it hashed. A member saved before the box kept passwords for routers gets ✓ when TapTap "
            "sends the password again (at the box's check-in) or at their next login on the box's own page.")
    live = 30

    @classmethod
    def before_save(cls, request, obj, created):
        try:
            identify_hasher(obj.password)
        except ValueError:
            if obj.password:
                obj.set_password(obj.password)

    @classmethod
    def after_save(cls, request, obj, created):
        if obj.lock_mode and not created:       # sessions already open somewhere else end now
            from .services.wifilock import sweep
            n = sweep(obj)
            if n:
                messages.info(request, f"{n} session{'s' if n != 1 else ''} of {obj.username} on another Wi-Fi ended.")


class ThemeCrud(Crud):
    model = PortalTheme
    slug = "themes"
    title = "Portal designer"
    icon = "bi-palette"
    list_template = "hotspot/themes.html"
    fields = ["name", "active", "network", "layout", "title", "subtitle", "primary_color", "accent_color",
              "background_color", "logo", "hero_image", "show_plans", "announcement", "support_phone",
              "support_whatsapp", "terms", "success_url", "custom_css"]
    sections = [("Theme", ["name", "active", "network", "layout"]),
                ("Text", ["title", "subtitle", "announcement", "terms"]),
                ("Look", ["primary_color", "accent_color", "background_color", "logo", "hero_image", "custom_css"]),
                ("Behaviour", ["show_plans", "support_phone", "support_whatsapp", "success_url"])]


class WalledCrud(Crud):
    model = WalledGarden
    slug = "walled"
    title = "Walled garden"
    icon = "bi-signpost-split"
    fields = ["entry", "comment", "enabled"]
    help = "Sites reachable without logging in — your payment provider, your website, Wi-Fi calling, etc."


class MacCrud(Crud):
    model = MacRule
    slug = "macs"
    title = "MAC bypass / block"
    icon = "bi-upc-scan"
    fields = ["mac", "action", "comment"]


class HsSettingsCrud(SingletonCrud):
    model = HotspotSettings
    slug = "settings"
    title = "Hotspot settings"
    icon = "bi-sliders"
    fields = ["portal_host", "redirect_port", "idle_timeout_min", "mac_auto_login", "code_length", "code_charset",
              "code_prefix", "allow_qr_login", "trial_enabled", "trial_minutes", "trial_per_day", "trial_down_kbps",
              "trial_up_kbps", "allow_member_login", "allow_online_purchase", "max_failed_attempts", "bind_mac"]
    sections = [("Portal", ["portal_host", "redirect_port", "idle_timeout_min", "mac_auto_login", "allow_member_login",
                            "allow_online_purchase", "max_failed_attempts"]),
                ("Session security", ["bind_mac"]),
                ("Voucher codes", ["code_length", "code_charset", "code_prefix", "allow_qr_login"]),
                ("Free trial", ["trial_enabled", "trial_minutes", "trial_per_day", "trial_down_kbps", "trial_up_kbps"])]


class ResyncView(View):
    def post(self, request):
        res = sync_kernel()
        messages.success(request, f"Kernel re-synchronised: {res}")
        return redirect("/hotspot/sessions/")


from . import views_designs as vd  # noqa: E402  (after this module's helpers: the design pages use them)
from . import views_guard as vg  # noqa: E402

urlpatterns = [
    path("designs/", vd.DesignsView.as_view()),
    path("designs/<uuid:pk>/zip/", vd.DesignZip.as_view()),
    path("designs/vouchers/<uuid:pk>/card/", vd.VoucherCard.as_view()),
    path("designs/vouchers/<uuid:pk>/test/", vd.DesignTestSheet.as_view()),
    path("batches/<uuid:pk>/print/", vd.BatchPrint.as_view()),
    path("sessions/", SessionsView.as_view()),
    path("sessions/resync/", ResyncView.as_view()),
    path("vouchers/", VouchersView.as_view()),
    path("vouchers/<uuid:pk>/", VoucherDetailView.as_view()),
    path("guard/", vg.GuardView.as_view()),
    path("vouchers/quick-sell/", QuickSellView.as_view()),
    path("batches/<uuid:pk>/", BatchView.as_view()),
    path("family/", vf.FamilyView.as_view()),
    path("family/<uuid:pk>/", vf.FamilyMemberView.as_view()),
    *PlanCrud.urls(), *MemberCrud.urls(), *ThemeCrud.urls(), *WalledCrud.urls(), *MacCrud.urls(),
    *HsSettingsCrud.urls(),
]
from .views_bindings import urlpatterns as _bindings  # noqa: E402 — Hotspot › IP bindings (/hotspot/bindings/…)
from .views_plan_swap import urlpatterns as _plan_swap  # noqa: E402 — Change plan (/hotspot/plan-swap/…)

urlpatterns += _bindings + _plan_swap
