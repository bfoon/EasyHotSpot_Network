"""EasySign pages for the people who send documents: /files/sign/…"""
import json
import re
import uuid
from urllib.parse import quote

from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from apps.files import access

from . import ledger, sentinel, service
from .models import Alarm, Block, Entry, Envelope, PeerBlock, SignSettings, Witness


def _who(view):
    def wrapped(request, *a, **kw):
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "EasySign"}, status=403)
        return view(request, *a, **kw)
    wrapped.__name__ = view.__name__
    return wrapped


def _mine(request, eid, need="manage"):
    """The envelope, if this person may (need) view it or manage it: the sender, a file server admin, or a team
    member it is shared with (EnvelopeShare) — like a file in Files."""
    try:
        uuid.UUID(str(eid))
    except ValueError:
        raise Http404
    env = Envelope.objects.filter(pk=eid).first()
    if env is None:
        raise Http404
    level = service.level_for(env, request.user)
    if level is None or (need == "manage" and level != "manage"):
        raise Http404
    request.es_level = level
    return env


def qr_data_uri(text):
    import base64
    import io

    import qrcode
    img = qrcode.make(text, box_size=6, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _json(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


def _mail_ready():
    from apps.core.services import mail
    return mail.ready()


def _base(request):
    from apps.files.api import _public_base
    return _public_base(request)


@_who
def index(request):
    u = request.user
    mine = Envelope.objects.all() if access.is_admin(u) and request.GET.get("all") else Envelope.objects.filter(sender=u)
    show = request.GET.get("show", "")
    envs = (mine.annotate(n=Count("signers", distinct=True),
                          done=Count("signers", filter=Q(signers__status="signed"), distinct=True))
            .prefetch_related("signers"))
    if show in dict(Envelope.STATUS):
        envs = envs.filter(status=show)
    counts = dict(mine.values_list("status").annotate(c=Count("id")).values_list("status", "c"))
    from apps.files.models import File
    pdfs = (File.objects.filter(owner=u, trashed_at=None).filter(Q(mime="application/pdf") | Q(name__iendswith=".pdf"))
            .order_by("-updated")[:12])
    shared, to_sign = service.for_me(u)
    if show == "shared":
        envs = (shared.annotate(n=Count("signers", distinct=True),
                                done=Count("signers", filter=Q(signers__status="signed"), distinct=True)))
    return render(request, "easysign/index.html", {
        "title": "EasySign", "envs": envs[:200], "counts": counts, "show": show, "pdfs": pdfs,
        "stats": ledger.stats(), "is_admin": access.is_admin(u), "all": bool(request.GET.get("all")),
        "shared_n": shared.count(), "to_sign": [(x, service.link(x)) for x in to_sign[:20]]})


@_who
def new(request):
    from apps.files.models import File
    try:
        if request.method == "POST" and request.FILES.get("pdf"):
            env = service.from_upload(request.user, request.FILES["pdf"])
        else:
            fid = request.GET.get("file") or request.POST.get("file") or ""
            try:
                uuid.UUID(fid)
            except ValueError:
                return redirect("/files/sign/")
            f = File.objects.filter(pk=fid).first()
            if f is None:
                raise Http404
            env = service.from_file(request.user, f)
    except (service.SignError, service.pdf.PdfProblem) as e:
        return render(request, "easysign/problem.html", {"title": "EasySign", "problem": str(e)}, status=400)
    return redirect(f"/files/sign/{env.pk}/")


@_who
def envelope(request, eid):
    env = _mine(request, eid, "view")
    u = request.user
    signers = list(env.signers.all())
    data = {
        "id": str(env.pk), "ref": env.ref, "title": env.title, "message": env.message, "order": env.order,
        "status": env.status, "pages": env.pages, "pdf": f"/files/sign/{env.pk}/pdf/", "block": env.block,
        "completed": env.completed_at.isoformat() if env.completed_at else "",
        "signers": [{"id": str(s.pk), "key": str(s.pk), "name": s.name, "email": s.email, "phone": s.phone,
                     "code": bool(s.code_hash), "color": s.color, "status": s.status, "user": s.user_id,
                     "link": service.link(s) if env.status != "draft" and request.es_level == "manage" else ""}
                    for s in signers],
        "fields": [{"id": str(f.pk), "signer": str(f.signer_id), "kind": f.kind, "page": f.page, "x": f.x, "y": f.y,
                    "w": f.w, "h": f.h, "label": f.label, "required": f.required, "value": f.value if f.kind in
                    ("date", "name", "text", "check") else ""} for f in env.fields.all()],
    }
    data["me"] = {"name": u.get_full_name() or u.username, "email": u.email or ""}
    proof = service.proof(env) if env.status == "completed" else None
    data["witnesses"] = len(proof["witnesses"]) if proof else 0
    if proof and proof["proof"]:
        data["block"] = proof["proof"]["height"]                     # the block holding the signed PDF's fingerprint
    rows = []
    for s in signers:
        r = {"s": s, "events": []}
        if env.status != "draft" and (request.es_level == "manage" or s.user_id == u.pk):
            r["link"] = service.link(s)
            r["qr"] = qr_data_uri(r["link"])
            text = quote(f"Hello {s.name}, please sign “{env.title}” ({env.ref}): {r['link']}")
            digits = re.sub(r"\D", "", s.phone or "")
            r["wa"] = f"https://wa.me/{digits}?text={text}" if len(digits) >= 7 else f"https://wa.me/?text={text}"
            r["mail"] = (f"mailto:{quote(s.email)}?subject={quote('Please sign: ' + env.title)}&body={text}"
                         if s.email else "")
        rows.append(r)
    return render(request, "easysign/envelope.html", {
        "title": f"{env.title} · EasySign", "env": env, "signers": signers, "data": data, "rows": rows,
        "events": service.events(env), "proof": proof,
        "verify_url": service.verify_link(env) if env.base_url else "", "email_on": _mail_ready(),
        "editing": env.status == "draft" and request.es_level == "manage", "manage": request.es_level == "manage",
        "shares": service.shares(env), "mine_to_sign": next((r for r in rows if r["s"].user_id == u.pk
                                                             and r["s"].status == "sent"), None)})


@_who
def original(request, eid):
    env = _mine(request, eid, "view")
    p = service.original_path(env)
    if not p.exists():
        raise Http404
    return FileResponse(open(p, "rb"), content_type="application/pdf", filename=f"{env.ref}.pdf")


@xframe_options_sameorigin                                # shown in the envelope page's frame
@_who
def signed(request, eid):
    env = _mine(request, eid, "view")
    p = service.signed_path(env)
    if env.status != "completed" or not p.exists():
        raise Http404
    stem = (env.source_name or env.title).rsplit(".", 1)[0]
    return FileResponse(open(p, "rb"), content_type="application/pdf", as_attachment=request.GET.get("dl") == "1",
                        filename=f"{stem} - signed.pdf")


@require_POST
@_who
def save(request, eid):
    env = _mine(request, eid)
    d = _json(request)
    try:
        service.prepare(env, d)
        if d.get("send"):
            service.send(env, _base(request), request.user)
    except service.SignError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    return JsonResponse({"ok": True, "status": env.status, "url": f"/files/sign/{env.pk}/"})


@require_POST
@_who
def act(request, eid):
    env = _mine(request, eid)
    what = request.POST.get("do", "")
    try:
        if what == "void":
            service.void(env, request.user, request.POST.get("reason", ""))
        elif what == "delete":
            service.drop(env)
            return redirect("/files/sign/")
        elif what == "finish" and env.status == "sent" and not env.signers.exclude(status="signed").exists():
            service.complete(env)
    except service.SignError as e:
        return render(request, "easysign/problem.html", {"title": "EasySign", "problem": str(e)}, status=400)
    return redirect(f"/files/sign/{env.pk}/")


@_who
def people(request):
    """Team members to share with or to ask to sign: everyone who may use the file server."""
    from apps.files.access import display_name, people as who
    q = request.GET.get("q", "").strip()[:60]
    return JsonResponse({"people": [{"id": x.pk, "name": display_name(x), "email": x.email or "", "username": x.username}
                                    for x in who(request.user, q)[:40]]})


@_who
def share(request, eid):
    """GET: who it is shared with. POST {user, level: view|manage|none}: share it, change it, stop it."""
    from django.contrib.auth import get_user_model
    from apps.core.models import audit
    env = _mine(request, eid, "view")
    if request.method == "POST":
        if request.es_level != "manage":
            return JsonResponse({"ok": False, "error": "Only someone who manages it can share it."}, status=403)
        d = _json(request)
        who = get_user_model().objects.filter(pk=d.get("user") or 0, is_active=True).first()
        if who is None:
            return JsonResponse({"ok": False, "error": "No such person."}, status=400)
        try:
            service.share(env, who, d.get("level"), request.user)
        except service.SignError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)
        audit(request, "easysign.share", env, who=who.username, level=d.get("level") or "none")
    return JsonResponse({"ok": True, "shares": service.shares(env), "manage": request.es_level == "manage"})


@_who
def ledger_page(request):
    admin = access.is_admin(request.user)
    note = ""
    if request.method == "POST" and admin:
        what = request.POST.get("do", "")
        if what == "seal":
            b = ledger.seal()
            note = f"Sealed block {b.height}." if b else "Nothing new to seal."
        elif what == "sync":
            r = sentinel.sync() if sentinel.wanted() else {"skipped": "off"}
            note = ("TapTap could not be reached: " + r["error"]) if r.get("error") else (
                "The sentinel is off." if r.get("skipped") else
                f"Synced: {r.get('published', 0)} block(s) given, {r.get('receipts', 0)} receipt(s), "
                f"{r.get('witnessed', 0)} block(s) of other servers witnessed.")
        elif what == "settings":
            st = SignSettings.get()
            st.sentinel = request.POST.get("sentinel") == "on"
            st.save_signed_to_files = request.POST.get("save_signed_to_files") == "on"
            try:
                st.days_to_sign = max(1, min(365, int(request.POST.get("days_to_sign") or 30)))
            except ValueError:
                pass
            st.save()
            note = "Saved."
    check = ledger.verify() if request.method == "POST" or request.GET.get("check") else ledger.verify(alarm=False)
    blocks = list(Block.objects.order_by("-height")[:30])
    wit = {}
    for w in Witness.objects.filter(height__in=[b.height for b in blocks]):
        wit.setdefault(w.height, []).append(w)
    peers = (PeerBlock.objects.values("aid", "name").annotate(n=Count("id")).order_by("-n")[:50])
    return render(request, "easysign/ledger.html", {
        "title": "EasySign ledger", "check": check, "stats": ledger.stats(), "blocks": blocks, "wit": wit,
        "entries": [{"e": e, "what": service.describe(e)} for e in Entry.objects.order_by("-seq")[:40]], "peers": peers, "alarms": Alarm.objects.order_by("-at")[:30],
        "st": SignSettings.get(), "is_admin": admin, "note": note, "wanted": sentinel.wanted(),
        "cert_sha": service.certificate().fingerprint if admin else ""})


@_who
def seal(request, fid):
    """What EasySign says about a PDF of the file server (the viewer shows it over the document)."""
    from apps.files.models import File
    try:
        uuid.UUID(str(fid))
    except ValueError:
        raise Http404
    f = File.objects.filter(pk=fid, trashed_at=None).select_related("blob").first()
    if f is None or not access.can(access.file_level(request.user, f), "view"):
        raise Http404
    return JsonResponse({"seal": service.seal_for_blob(f.blob, request.user)})


urlpatterns = [
    path("", index),
    path("seal/<str:fid>/", seal),
    path("new/", new),
    path("ledger/", ledger_page),
    path("people/", people),
    path("<str:eid>/", envelope),
    path("<str:eid>/share/", share),
    path("<str:eid>/pdf/", original),
    path("<str:eid>/signed/", signed),
    path("<str:eid>/save/", save),
    path("<str:eid>/do/", act),
]

