"""/f/check/<code>/ — anyone holding a payslip, invoice, quote or receipt from this box checks it is genuine.

It shows only what is printed on the document (who it is for, its number, period and amount), whether it is still
valid, its seal in EasySign's ledger, and — when they drop the PDF on the page — whether the file is the very one
issued. Invoices, quotes and receipts can be downloaded again (the customer's copy); payslips never."""
import hashlib

from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import docs, rules
from .models import BusinessSettings, Invoice, IssuedDoc, Payment, Payslip

MAX = 30 * 1024 * 1024


def _doc(code):
    d = IssuedDoc.objects.filter(code=(code or "").strip().upper()[:16]).first()
    if d is None:
        raise Http404
    return d


def _live(d):
    """The document's state now: an invoice's payments, a quote's answer."""
    out = {}
    if d.kind in ("invoice", "quote"):
        inv = Invoice.objects.filter(pk=d.obj).first()
        if inv is not None:
            cur = rules.currency()
            out["state"] = inv.state
            if d.kind == "invoice":
                out["balance"] = rules.money(inv.balance, cur)
                out["paid"] = rules.money(inv.paid, cur)
                out["due"] = inv.due_date
                out["settled"] = inv.status == "paid"
            else:
                out["valid_until"] = inv.due_date
    return out


def check(request, code):
    d = _doc(code)
    st = BusinessSettings.get()
    return render(request, "business/check.html", {"d": d, "business": st.display_name(), "color": st.color,
                                                    "proof": docs.proof(d), "live": _live(d), "contact": st})


@csrf_exempt                                          # a public page: it only compares a file with a fingerprint
@require_POST
def compare(request, code):
    d = _doc(code)
    up = request.FILES.get("pdf")
    if up is None or up.size > MAX:
        return JsonResponse({"ok": False, "error": "Choose the PDF (30 MB at most)."}, status=400)
    h = hashlib.sha256()
    for chunk in up.chunks():
        h.update(chunk)
    same = h.hexdigest() == d.sha
    return JsonResponse({"ok": True, "same": same, "revoked": d.revoked})


def pdf(request, code):
    d = _doc(code)
    if not d.downloadable or d.revoked:
        raise Http404
    model = {"invoice": Invoice, "quote": Invoice, "receipt": Payment}.get(d.kind)
    obj = model.objects.filter(pk=d.obj).select_related("file__blob").first() if model else None
    if obj is None or not obj.file_id:
        raise Http404
    from apps.files import storage
    data = storage.read_bytes(obj.file.blob)
    if hashlib.sha256(data).hexdigest() != d.sha:      # the file in Files was replaced: never hand out another one
        raise Http404
    import io
    return FileResponse(io.BytesIO(data), content_type="application/pdf", filename=obj.file.name,
                        as_attachment=request.GET.get("dl") == "1")


urlpatterns = [path("<str:code>/", check), path("<str:code>/compare/", compare), path("<str:code>/pdf/", pdf)]

_ = Payslip                                           # payslips are checked, never downloaded here
