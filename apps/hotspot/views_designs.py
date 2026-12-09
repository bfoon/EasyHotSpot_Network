"""Hotspot › Portal & voucher designs: what customers see, what the vouchers look like — TapTap's designs as they
arrive, uploads, a MikroTik's pages, and EasyHotSpot's own, always one click away (services in designs.py)."""
import json

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.core.models import ApplianceSettings, audit, role_of

from . import designs
from .models import HotspotSettings, PortalDesign, PortalTheme, VoucherBatch, VoucherDesign, VoucherKit
from .portal import preview_token

SANDBOX = "sandbox allow-scripts allow-modals allow-popups allow-forms"
PAPERS = {"A4": [210, 297], "Letter": [215.9, 279.4], "A5": [148, 210], "thermal58": [58, 0], "thermal80": [80, 0]}


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def _cards(hs):
    """The library: every design with what the page needs to show it."""
    shows, shown = designs.what_customers_see(hs)
    from apps.mikrotik.models import MikroTik
    by_design = {}
    for mt in MikroTik.objects.filter(portal_source__in=("box", "copy")):
        pk = (mt.portal_state or {}).get("design")
        if pk:
            by_design.setdefault(pk, []).append(mt.name)
    out = []
    for d in PortalDesign.objects.defer("files").order_by("-received_at"):
        out.append({"d": d, "token": preview_token(d), "live": bool(shown and shown.pk == d.pk),
                    "folder": d.pk == hs.taptap_folder_id, "picked": d.pk == hs.portal_design_id,
                    "routers": by_design.get(str(d.pk), [])})
    return shows, shown, out


class DesignsView(View):
    def get(self, request):
        hs = HotspotSettings.get()
        shows, shown, cards = _cards(hs)
        kit = VoucherKit.get()
        vds = list(VoucherDesign.objects.all())
        printing = designs.shown_voucher_design(hs)
        from apps.mikrotik.models import MikroTik
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        return render(request, "hotspot/designs.html", {
            "hs": hs, "shows": shows, "shown": shown, "cards": cards, "admin": _admin(request),
            "shown_token": preview_token(shown) if shown else "",
            "taptap_versions": [c for c in cards if c["d"].source == "taptap"],
            "theme": PortalTheme.objects.filter(active=True, network=None).first(),
            "themes": PortalTheme.objects.count(),
            "kit": kit, "vdesigns": vds, "printing": printing,
            "routers": MikroTik.objects.filter(mode="hotspot").order_by("name"),
            "taptap": link.enabled and bool(link.token),
            "last_batch": VoucherBatch.objects.order_by("-created").first(),
        })

    def post(self, request):
        if not _admin(request):
            messages.error(request, "Only an admin can change the designs.")
            return redirect("/hotspot/designs/")
        act = request.POST.get("action", "")
        hs = HotspotSettings.get()
        try:
            if act == "portal_mode":
                mode = request.POST.get("mode", "auto")
                d = PortalDesign.objects.filter(pk=request.POST.get("design") or None).first() if mode == "design" else None
                designs.set_portal_mode(mode, d)
                audit(request, "designs.portal", None, mode=mode, design=d.name if d else "")
                messages.success(request, {"auto": "Customers see TapTap's newest page"
                                                   + ("" if hs.taptap_folder_id else " as soon as TapTap sends one — EasyHotSpot's page until then") + ".",
                                           "ehs": "Customers see EasyHotSpot's own page again.",
                                           "design": f"Customers see {d.name if d else ''} now."}[mode])
            elif act == "use":
                d = get_object_or_404(PortalDesign, pk=request.POST.get("design"))
                if d.source == "taptap" and d.pk == hs.taptap_folder_id:
                    designs.set_portal_mode("auto")
                else:
                    designs.set_portal_mode("design", d)
                audit(request, "designs.use", None, design=d.name)
                messages.success(request, f"Customers see {d.name} now. EasyHotSpot's own page is one click away.")
            elif act == "ehs":
                designs.set_portal_mode("ehs")
                audit(request, "designs.portal", None, mode="ehs")
                messages.success(request, "Customers see EasyHotSpot's own page again.")
            elif act == "keep":
                d = get_object_or_404(PortalDesign, pk=request.POST.get("design"))
                d.keep = not d.keep
                d.save(update_fields=["keep", "updated"])
                messages.success(request, f"{d.name}: {'kept for good' if d.keep else 'tidied away with old versions'}.")
            elif act == "rename":
                d = get_object_or_404(PortalDesign, pk=request.POST.get("design"))
                d.name = (request.POST.get("name") or d.name).strip()[:120]
                d.save(update_fields=["name", "updated"])
            elif act == "delete":
                d = get_object_or_404(PortalDesign, pk=request.POST.get("design"))
                if d.pk in (hs.taptap_folder_id, hs.portal_design_id):
                    raise designs.DesignError("Customers can see this one: pick another page first.")
                from apps.mikrotik.models import MikroTik
                if MikroTik.objects.filter(portal_design=d).exists():
                    raise designs.DesignError("A MikroTik shows this one: pick another page for it first.")
                audit(request, "designs.delete", None, design=d.name)
                d.delete()
                messages.success(request, "Deleted.")
            elif act == "upload":
                f = request.FILES.get("zip")
                if not f:
                    raise designs.DesignError("Choose a .zip file.")
                if f.size > designs.MAX_FOLDER:
                    raise designs.DesignError("The .zip is too large (12 MB at most).")
                d = designs.from_zip(f, request.POST.get("name", ""))
                audit(request, "designs.upload", None, design=d.name, files=len(d.files))
                messages.success(request, f"{d.name}: {len(d.files)} files. Preview it below, then Use it.")
            elif act == "voucher_mode":
                mode = request.POST.get("mode", "auto")
                if mode not in ("auto", "ehs", "design"):
                    raise designs.DesignError("Unknown choice")
                vd = VoucherDesign.objects.filter(pk=request.POST.get("design") or None).first() if mode == "design" else None
                if mode == "design" and not vd:
                    raise designs.DesignError("Pick a voucher design.")
                hs.voucher_mode, hs.voucher_design = mode, vd
                hs.save(update_fields=["voucher_mode", "voucher_design", "updated"])
                audit(request, "designs.vouchers", None, mode=mode, design=vd.name if vd else "")
                messages.success(request, {"auto": "Vouchers print with TapTap's default design.",
                                           "ehs": "Vouchers print as EasyHotSpot's PDF slips again.",
                                           "design": f"Vouchers print with {vd.name if vd else ''}."}[mode])
            elif act == "routers_now":
                from apps.mikrotik.services import portal
                out = portal.push_due(reason="copied by hand", force=True)
                messages.success(request, "MikroTiks: " + ("; ".join(f"{k}: {v}" for k, v in out.items()) or
                                                          "none takes its page from the box."))
        except designs.DesignError as e:
            messages.error(request, str(e))
        return redirect("/hotspot/designs/" + (request.POST.get("anchor") or ""))


class DesignZip(View):
    def get(self, request, pk):
        d = get_object_or_404(PortalDesign, pk=pk)
        resp = HttpResponse(designs.to_zip(d), content_type="application/zip")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in d.name)[:60] or "design"
        resp["Content-Disposition"] = f'attachment; filename="hotspot-{safe}.zip"'
        return resp


# ------------------------------------------------------------------ voucher cards
def _renderer_ok(kit):
    return bool(kit.renderer)


def _business(kit):
    a = ApplianceSettings.get()
    hs = HotspotSettings.get()
    b = dict(kit.business or {})
    b.setdefault("name", a.business_name)
    b["currency"] = a.currency or b.get("currency") or ""
    b["login_url"] = f"http://{hs.portal_host}"          # QR codes log in on this box (http://login.hotspot/login?…)
    b.setdefault("phone", a.business_phone)
    return b


def _money(v):
    v = float(v or 0)
    return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"


def voucher_rows(vouchers):
    rows = []
    for i, v in enumerate(vouchers, 1):
        p = v.plan
        rows.append({"code": v.code, "plan": p.name, "price": _money(v.price or p.price), "free": not (v.price or p.price),
                     "duration": p.duration_label(), "devices": f"{p.max_devices} device{'s' if p.max_devices != 1 else ''}",
                     "speed": p.speed_label() if p.down_kbps else "Full speed", "data": p.data_label(),
                     "serial": f"{i:06d}", "batch": v.batch.name if v.batch_id else "",
                     "created": timezone.localtime(v.created).strftime("%d %b %Y")})
    return rows


def _print_page(request, *, title, rows, design, back, sample=False, pdf=""):
    kit = VoucherKit.get()
    if not _renderer_ok(kit):
        raise Http404("No voucher designs from TapTap yet")
    ctx = {"title": title, "design": design, "designs": VoucherDesign.objects.all(), "back": back, "pdf": pdf,
           "count": len(rows), "sample": sample,
           "cfg_json": json.dumps(design.config), "rows_json": json.dumps(rows),
           "biz_json": json.dumps(_business(kit)), "papers_json": json.dumps(kit.papers or PAPERS),
           "renderer": kit.renderer}
    for k in ("cfg_json", "rows_json", "biz_json", "papers_json"):
        ctx[k] = ctx[k].replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    ctx["renderer"] = ctx["renderer"].replace("</script", "<\\/script")
    resp = render(request, "hotspot/voucher_print.html", ctx)
    # TapTap's renderer runs in a sandbox: its scripts can print, and reach nothing of the box's admin pages
    resp["Content-Security-Policy"] = SANDBOX
    resp["Cache-Control"] = "no-store"
    return resp


class BatchPrint(View):
    def get(self, request, pk):
        b = get_object_or_404(VoucherBatch.objects.select_related("plan"), pk=pk)
        vd = VoucherDesign.objects.filter(pk=request.GET.get("design") or None).first() or designs.shown_voucher_design()
        if not vd:
            return redirect(f"/hotspot/batches/{b.pk}/?format=pdf")
        vs = list(b.vouchers.select_related("plan", "batch").order_by("code"))
        b.printed_at = timezone.now()
        b.save(update_fields=["printed_at"])
        return _print_page(request, title=b.name, rows=voucher_rows(vs), design=vd, back=f"/hotspot/batches/{b.pk}/",
                           pdf=f"/hotspot/batches/{b.pk}/?format=pdf")


class DesignTestSheet(View):
    def get(self, request, pk):
        vd = get_object_or_404(VoucherDesign, pk=pk)
        import secrets
        hs = HotspotSettings.get()
        alphabet = "23456789" if hs.code_charset == "digits" else "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
        rows = [{"code": hs.code_prefix + "".join(secrets.choice(alphabet) for _ in range(hs.code_length)),
                 "serial": f"{i:06d}"} for i in range(1, 25)]
        return _print_page(request, title=f"Test sheet — {vd.name}", rows=rows, design=vd, back="/hotspot/designs/#vouchers",
                           sample=True)


FONTS_JS = """var FQ={outfit:'Outfit:wght@400;600;800',sora:'Sora:wght@400;600;800',grotesk:'Space+Grotesk:wght@400;600;700',
bricolage:'Bricolage+Grotesque:opsz,wght@12..96,400;12..96,700;12..96,800',syne:'Syne:wght@500;700;800',archivo:'Archivo+Black',
fraunces:'Fraunces:opsz,wght@9..144,400;9..144,700',dmserif:'DM+Serif+Display',nunito:'Nunito:wght@400;700;900',rubik:'Rubik:wght@400;600;800',
mono:'JetBrains+Mono:wght@400;700;800',caveat:'Caveat:wght@500;700',bebas:'Bebas+Neue'};
function loadFonts(cfg){var used=[cfg.font].concat((cfg.elements||[]).map(function(e){return e.font;})).filter(function(f,i,a){return FQ[f]&&a.indexOf(f)===i;});
if(!used.length)return;var l=document.createElement('link');l.rel='stylesheet';
l.href='https://fonts.googleapis.com/css2?family='+used.map(function(f){return FQ[f];}).join('&family=')+'&display=swap';document.head.appendChild(l);}"""


@method_decorator(xframe_options_sameorigin, name="dispatch")
class VoucherCard(View):
    """One example card of a TapTap voucher design, for the library (sandboxed, like the print page)."""

    def get(self, request, pk):
        vd = get_object_or_404(VoucherDesign, pk=pk)
        kit = VoucherKit.get()
        if not _renderer_ok(kit):
            raise Http404
        esc = lambda s: s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")  # noqa: E731
        cfg, biz = esc(json.dumps(vd.config)), esc(json.dumps(_business(kit)))
        html = ("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                "<style>html,body{margin:0;height:100%;background:transparent;overflow:hidden}"
                "#c{position:absolute;left:50%;top:50%;transform-origin:0 0}</style></head><body><div id='c'></div>"
                f"<script>{kit.renderer.replace('</script', '<' + chr(92) + '/script')}</script><script>{FONTS_JS}"
                f"var cfg={cfg},b={biz};loadFonts(cfg);var d=TapVoucher.sample({{business:b.name,currency:b.currency,"
                "login_url:b.login_url,phone:b.phone,ssid:b.ssid,logo:b.logo});var box=document.getElementById('c');"
                "var card=TapVoucher.renderCard(cfg,d);box.appendChild(card);"
                "function fit(){var w=card.offsetWidth,h=card.offsetHeight,k=Math.min((innerWidth-12)/w,(innerHeight-12)/h);"
                "box.style.transform='scale('+k+') translate(-50%,-50%)';}fit();addEventListener('resize',fit);"
                "if(document.fonts)document.fonts.ready.then(fit);</script></body></html>")
        resp = HttpResponse(html, content_type="text/html; charset=utf-8")
        resp["Content-Security-Policy"] = SANDBOX
        resp["Cache-Control"] = "no-store"
        return resp
