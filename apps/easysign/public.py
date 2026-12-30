"""EasySign pages for everyone else — no account needed:

    /f/sign/<token>/      the person asked to sign: read, fill in, sign (or decline)
    /f/verify/            anybody: drop a PDF here to learn whether it is the one that was signed, untouched
    /f/verify/<ref>/      what the QR code on a certificate opens
"""
import json

from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.views.decorators.http import require_POST

from . import ledger, pdf, service
from .models import Envelope

SESSION = "easysign-ok-{}"


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _ua(request):
    return request.META.get("HTTP_USER_AGENT", "")[:300]


def _signer(view):
    def wrapped(request, token, *a, **kw):
        s = service.signer_by_token(token)
        if s is None:
            return render(request, "easysign/public_gone.html", {"title": "EasySign"}, status=404)
        if s.code_hash and not request.session.get(SESSION.format(s.pk)):
            err = ""
            if request.method == "POST" and "code" in request.POST:
                try:
                    if service.code_ok(s, request.POST.get("code")):
                        request.session[SESSION.format(s.pk)] = True
                        return redirect(f"/f/sign/{token}/")
                    err = "That code is not right."
                except service.SignError as e:
                    err = str(e)
            if request.path.rstrip("/").endswith(token):
                return render(request, "easysign/public_code.html", {"title": "EasySign", "s": s, "err": err},
                              status=401 if err else 200)
            return JsonResponse({"ok": False, "error": "The access code is needed."}, status=401)
        return view(request, s, *a, **kw)
    wrapped.__name__ = view.__name__
    return wrapped


@_signer
def sign_page(request, s):
    env = s.envelope
    state, words = service.state_for(s)
    if state == "open":
        service.viewed(s, _ip(request), _ua(request))
    fields = [{"id": str(f.pk), "kind": f.kind, "page": f.page, "x": f.x, "y": f.y, "w": f.w, "h": f.h,
               "label": f.label, "required": f.required} for f in s.fields.all()]
    others = [{"page": f.page, "x": f.x, "y": f.y, "w": f.w, "h": f.h, "kind": f.kind, "color": f.signer.color,
               "name": f.signer.name, "done": f.signer.status == "signed"}
              for f in env.fields.exclude(signer=s).select_related("signer")]
    data = {"token": s.token, "name": s.name, "pages": env.pages, "fields": fields, "others": others,
            "pdf": f"/f/sign/{s.token}/pdf/", "color": s.color, "state": state}
    proof = service.proof(env) if env.status == "completed" else None
    return render(request, "easysign/public_sign.html", {
        "title": f"Sign: {env.title}", "s": s, "env": env, "state": state, "words": words, "data": data,
        "seal_block": proof["proof"]["height"] if proof and proof["proof"] else env.block,
        "seal_witnesses": len(proof["witnesses"]) if proof else 0,
        "consent": service.CONSENT, "done": env.status == "completed",
        "signers": env.signers.all(), "case": _case(request, env)})


def _case(request, env):
    """The request this document belongs to, for somebody of the house (apps/flows)."""
    step = env.flow_steps.first() if request.user.is_authenticated else None
    return f"/files/flows/case/{step.case_id}/" if step and step.people.filter(pk=request.user.pk).exists() else ""


@_signer
def sign_pdf(request, s):
    state, _w = service.state_for(s)
    p = service.original_path(s.envelope)
    if state not in ("open", "waiting") or not p.exists():
        raise Http404
    return FileResponse(open(p, "rb"), content_type="application/pdf")


@_signer
def signed_pdf(request, s):
    env = s.envelope
    p = service.signed_path(env)
    if env.status != "completed" or not p.exists():
        raise Http404
    stem = (env.source_name or env.title).rsplit(".", 1)[0]
    return FileResponse(open(p, "rb"), content_type="application/pdf", as_attachment=request.GET.get("dl") == "1",
                        filename=f"{stem} - signed.pdf")


@require_POST
@_signer
def sign_now(request, s):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    try:
        env = service.sign(s, d, _ip(request), _ua(request))
    except service.SignError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    return JsonResponse({"ok": True, "completed": env.status == "completed"})


@require_POST
@_signer
def decline_now(request, s):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    try:
        service.decline(s, d.get("reason", ""), _ip(request), _ua(request))
    except service.SignError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    return JsonResponse({"ok": True})


def _proof_ctx(env):
    ctx = {"env": env, "signers": env.signers.all(), "events": service.events(env, public=True)}
    if env.status == "completed":
        ctx.update(service.proof(env))
        ctx["witness_names"] = list(ctx["witnesses"].values())
    return ctx


def verify(request):
    ctx = {"title": "Check a signed document"}
    if request.method == "POST":
        up = request.FILES.get("pdf")
        if not up:
            ctx["err"] = "Choose the PDF to check."
        elif up.size > pdf.MAX_BYTES:
            ctx["err"] = "That file is too large to be one EasySign made."
        else:
            r = service.check_copy(up.read())
            ctx.update({"verdict": r["verdict"], "sha": r["sha"], "fname": up.name})
            if r["envelope"]:
                ctx.update(_proof_ctx(r["envelope"]))
    return render(request, "easysign/public_verify.html", ctx)


def verify_ref(request, ref):
    env = Envelope.objects.filter(ref=ref.upper()).exclude(status="draft").first()
    if env is None:
        return render(request, "easysign/public_verify.html", {"title": "Check a signed document",
                                                                "missing": ref}, status=404)
    return render(request, "easysign/public_verify.html", {"title": f"{env.ref} · EasySign", "by_ref": True,
                                                            **_proof_ctx(env)})


def certificate(request):
    """The box's signing certificate (public): import it in Adobe Reader as a trusted identity and it shows the
    signed PDFs of this box as valid, not just unaltered."""
    from django.http import HttpResponse
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    bc = service.certificate()
    der = x509.load_pem_x509_certificate(bc.pem()).public_bytes(serialization.Encoding.DER)
    r = HttpResponse(der, content_type="application/pkix-cert")
    name = "".join(ch for ch in service.box_name() if ch.isalnum() or ch in "-_") or "box"
    r["Content-Disposition"] = f'attachment; filename="EasySign-{name}.cer"'
    return r


def chain(request):
    """The ledger's state, for anybody: entries, blocks, witnesses — no content."""
    v = ledger.verify(alarm=False)
    st = ledger.stats()
    last = st["last_block"]
    return JsonResponse({"ok": v["ok"], "entries": v["entries"], "blocks": v["blocks"], "witnesses": st["witnesses"],
                         "head": {"height": last.height, "hash": last.hash, "at": ledger.iso(last.at)} if last else None,
                         "problem": v["problem"]})


sign_urls = [
    path("<str:token>/", sign_page),
    path("<str:token>/pdf/", sign_pdf),
    path("<str:token>/signed/", signed_pdf),
    path("<str:token>/sign/", sign_now),
    path("<str:token>/decline/", decline_now),
]
verify_urls = [
    path("", verify),
    path("chain/", chain),
    path("certificate/", certificate),
    path("<str:ref>/", verify_ref),
]
