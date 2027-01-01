"""EasySign's work: an envelope from a PDF, out for signing, signed, completed — every step in the ledger."""
import datetime
import hashlib
import logging
import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from . import ledger, pdf
from .models import Entry, Envelope, EnvelopeShare, Field, Signer, SignSettings

log = logging.getLogger(__name__)

CONSENT = ("I agree to sign this document electronically. My electronic signature is as binding as my handwritten "
           "one, and EasySign keeps a record of it.")
MAX_SIGNERS = 20
MAX_FIELDS = 400
CODE_TRIES = 5


class SignError(ValueError):
    pass


# ─────────────────────────── where files go ───────────────────────────
def folder(env):
    d = Path(settings.DATA_DIR) / "easysign" / str(env.pk)
    d.mkdir(parents=True, exist_ok=True)
    return d


def original_path(env):
    return folder(env) / "original.pdf"


def signed_path(env):
    return folder(env) / "signed.pdf"


def certificate():
    """The box's signing certificate, made on first use — and written into the ledger when it is."""
    from apps.core.models import ApplianceSettings
    bc = pdf.BoxCertificate()
    if bc.load(ApplianceSettings.get().hostname or "EasyHotSpot box"):
        ledger.append("key", "", {"certificate": bc.fingerprint, "subject": bc.subject,
                                  "until": bc.not_after.isoformat()})
    return bc


def box_name():
    from apps.core.models import ApplianceSettings
    return ApplianceSettings.get().hostname or "EasyHotSpot box"


def contact_hash(s):
    v = (s.email or s.phone or "").strip().lower()
    return hashlib.sha256(v.encode()).hexdigest()[:16] if v else ""


def user_name(u):
    return (u.get_full_name() or u.username) if u else ""


# ─────────────────────────── a new envelope ───────────────────────────
def _new(user, data, name, source=None):
    info = pdf.inspect(data)
    stem = Path(name).stem or "Document"
    env = Envelope.objects.create(title=stem[:200], sender=user, sender_name=user_name(user), source=source,
                                  source_name=name[:200], original_sha=pdf.sha(data), pages=info["pages"])
    original_path(env).write_bytes(data)
    return env


def from_file(user, f):
    """An envelope from a PDF on the file server (the person must be allowed to see it)."""
    from apps.files import access, storage
    if f.trashed_at or not access.can(access.file_level(user, f), "view"):
        raise SignError("You can't open that file.")
    if not (f.mime == "application/pdf" or f.name.lower().endswith(".pdf")):
        raise SignError("EasySign signs PDFs. Save the document as a PDF first.")
    try:
        data = storage.read_bytes(f.blob)
    except Exception as e:                               # noqa: BLE001 — a drive that is missing
        raise SignError(f"The file could not be read: {e}")
    return _new(user, data, f.name, source=f)


def from_upload(user, up):
    if up.size > pdf.MAX_BYTES:
        raise SignError(f"That PDF is larger than {pdf.MAX_BYTES // 1024 // 1024} MB.")
    return _new(user, up.read(), up.name or "Document.pdf")


# ─────────────────────────── preparing it ───────────────────────────
def _frac(v, lo=0.0, hi=1.0):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        raise SignError("A field is placed outside the page.")


def prepare(env, data):
    """Signers, fields, order, title and message of a draft, from the page's editor."""
    if env.status != "draft":
        raise SignError("It was sent already: void it and start again to change it.")
    people = data.get("signers") or []
    places = data.get("fields") or []
    if not people:
        raise SignError("Add at least one person to sign.")
    if len(people) > MAX_SIGNERS or len(places) > MAX_FIELDS:
        raise SignError("That is too many people or fields.")
    with transaction.atomic():
        env.title = (str(data.get("title") or env.title).strip() or env.title)[:200]
        env.message = str(data.get("message") or "")[:2000]
        env.order = "sequence" if data.get("order") == "sequence" else "any"
        env.save()
        old = {str(s.pk): s for s in env.signers.all()}
        keep, by_key = set(), {}
        for i, p in enumerate(people, start=1):
            name = str(p.get("name") or "").strip()[:120]
            if not name:
                raise SignError(f"Person {i} needs a name.")
            email = str(p.get("email") or "").strip()[:254]
            if email and ("@" not in email or " " in email):
                raise SignError(f"{name}: that email address does not look right.")
            s = old.get(str(p.get("id") or "")) or Signer(envelope=env)
            s.name, s.email, s.phone, s.position = name, email, str(p.get("phone") or "").strip()[:30], i
            s.user = team_member(p.get("user"))
            code = str(p.get("code") or "").strip()
            if code:
                if len(code) < 4:
                    raise SignError(f"{name}: an access code has at least 4 characters.")
                s.code_hash = make_password(code)
            elif p.get("code_clear"):
                s.code_hash = ""
            s.save()
            keep.add(s.pk)
            by_key[str(p.get("key") or p.get("id") or i)] = s
        env.signers.exclude(pk__in=keep).delete()
        env.fields.all().delete()
        n = len(env.pages)
        for f in places:
            s = by_key.get(str(f.get("signer")))
            if s is None:
                continue
            kind = f.get("kind") if f.get("kind") in dict(Field.KIND) else "signature"
            page = int(_frac(f.get("page"), 1, n))
            x, y = _frac(f.get("x"), 0, 0.99), _frac(f.get("y"), 0, 0.995)
            w, h = _frac(f.get("w"), 0.01, 1 - x), _frac(f.get("h"), 0.005, 1 - y)
            Field.objects.create(envelope=env, signer=s, kind=kind, page=page, x=x, y=y, w=w, h=h,
                                 label=str(f.get("label") or "")[:60], required=bool(f.get("required", True)))
        for s in env.signers.all():
            if not s.fields.filter(kind="signature").exists():
                raise SignError(f"Place a signature for {s.name} on the document.")
    return env


def send(env, base_url, user=None, now=None):
    now = now or timezone.now()
    if env.status != "draft":
        raise SignError("It was sent already.")
    signers = list(env.signers.all())
    if not signers:
        raise SignError("Add at least one person to sign.")
    for s in signers:
        if not s.fields.filter(kind="signature").exists():
            raise SignError(f"Place a signature for {s.name} on the document.")
    st = SignSettings.get()
    with transaction.atomic():
        env.status, env.sent_at, env.base_url = "sent", now, base_url.rstrip("/")[:200]
        env.expires_at = now + datetime.timedelta(days=st.days_to_sign or 30)
        env.save()
        for s in signers:
            s.status = "sent" if (env.order == "any" or s is signers[0]) else "waiting"
            s.save(update_fields=["status", "updated"])
        ledger.append("sent", env.ref, {
            "title": env.title, "file": env.source_name, "original": env.original_sha, "pages": len(env.pages),
            "by": env.sender_name, "order": env.order, "fields": env.fields.count(),
            "signers": [{"n": s.position, "name": s.name, "contact": contact_hash(s), "code": bool(s.code_hash)}
                        for s in signers]}, now=now)
    for s in signers:
        if s.status == "sent":
            invite(s)
    return env


def link(s):
    return f"{s.envelope.base_url}/f/sign/{s.token}/"


def verify_link(env):
    return f"{env.base_url}/f/verify/{env.ref}/"


def invite(s):
    """An email, when the box can send email; else the sender shares the link (copy, QR, WhatsApp). A team member
    is also told on the box (their bell, and *Waiting for my signature* in EasySign)."""
    from apps.core.services import mail
    if s.user_id:
        _tell(s.user_id, f"Please sign: {s.envelope.title}",
              f"{s.envelope.sender_name or 'Someone'} asks you to sign “{s.envelope.title}” ({s.envelope.ref}).",
              link(s), "Sign it")
    if not (s.email and mail.ready()):
        return False
    from django.core.mail import send_mail
    env = s.envelope
    body = (f"Hello {s.name},\n\n{env.sender_name or 'Someone'} asks you to sign “{env.title}”.\n\n"
            + (f"{env.message}\n\n" if env.message else "")
            + f"Open it here:\n{link(s)}\n\nReference: {env.ref}\n— EasySign on {box_name()}")
    try:
        send_mail(f"Please sign: {env.title}", body, None, [s.email], fail_silently=False)
        return True
    except Exception as e:                               # noqa: BLE001 — the link still works
        log.warning("EasySign: email to %s failed: %s", s.email, e)
        return False


# ─────────────────────────── the person signing ───────────────────────────
def signer_by_token(token):
    return Signer.objects.select_related("envelope").filter(token=token).first()


def state_for(s, now=None):
    """What the signing page shows → (state, words)."""
    env, now = s.envelope, now or timezone.now()
    if env.status == "voided":
        return "closed", "This document was withdrawn by its sender" + (f": {env.void_reason}" if env.void_reason else ".")
    if env.status == "declined":
        return "closed", "This document was declined, so it can no longer be signed."
    if s.status == "signed":
        return "signed", "You signed this document."
    if s.status == "declined":
        return "closed", "You declined to sign this document."
    if env.status == "draft":
        return "closed", "This document has not been sent yet."
    if env.expires_at and now > env.expires_at:
        return "closed", "The time to sign this document has passed. Ask the sender to send it again."
    if s.status == "waiting":
        before = env.signers.filter(position__lt=s.position).exclude(status="signed").first()
        return "waiting", f"It is not your turn yet: {before.name if before else 'someone'} signs first. You'll be " \
                          "able to sign here right after."
    return "open", ""


def code_ok(s, code):
    if not s.code_hash:
        return True
    if s.tries >= CODE_TRIES:
        raise SignError("Too many wrong codes. Ask the sender for a new link.")
    if check_password(str(code or ""), s.code_hash):
        return True
    Signer.objects.filter(pk=s.pk).update(tries=s.tries + 1)
    s.tries += 1
    return False


def viewed(s, ip, ua, now=None):
    if s.viewed_at:
        return
    now = now or timezone.now()
    with transaction.atomic():
        s.viewed_at = now
        if s.status == "sent":
            s.status = "viewed"
        s.save(update_fields=["viewed_at", "status", "updated"])
        ledger.append("viewed", s.envelope.ref, {"n": s.position, "name": s.name, "ip": ip or "", "device": ua[:200]},
                      now=now)


def sign(s, data, ip, ua, now=None):
    """The person signs: their signature (drawn or typed), initials, what they filled in. → the envelope."""
    now = now or timezone.now()
    state, words = state_for(s, now)
    if state != "open":
        raise SignError(words)
    if not data.get("consent"):
        raise SignError("Tick the box to agree to sign electronically.")
    sig = pdf.clean_data_url(data.get("signature") or "")
    if not sig:
        raise SignError("Draw or type your signature.")
    initials = pdf.clean_data_url(data.get("initials") or "")
    values = data.get("values") or {}
    fields = list(s.fields.all())
    if any(f.kind == "initials" for f in fields) and not initials:
        raise SignError("Add your initials.")
    name = (str(data.get("name") or "").strip() or s.name)[:120]
    filled = {}
    for f in fields:
        if f.kind == "signature":
            f.value = "signature"
        elif f.kind == "initials":
            f.value = "initials"
        elif f.kind == "date":
            f.value = timezone.localtime(now).strftime("%d %b %Y")
        elif f.kind == "name":
            f.value = name
        elif f.kind == "check":
            f.value = "1" if values.get(str(f.pk)) in (True, "1", "on", "true") else ""
        else:
            f.value = str(values.get(str(f.pk)) or "").strip()[:300]
            if f.required and not f.value:
                raise SignError(f"Fill in “{f.label or 'the text field'}” on page {f.page}.")
        filled[str(f.pk)] = f.value
    with transaction.atomic():
        s = Signer.objects.select_for_update().get(pk=s.pk)
        if s.status in ("signed", "declined"):
            raise SignError("This was already answered.")
        for f in fields:
            f.save(update_fields=["value", "updated"])
        s.status, s.signed_at, s.ip, s.agent = "signed", now, ip or None, ua[:300]
        s.signature, s.initials = sig, initials
        s.how = "typed" if data.get("how") == "typed" else "drawn"
        if not s.viewed_at:
            s.viewed_at = now
        s.save()
        ledger.append("signed", s.envelope.ref, {
            "n": s.position, "name": s.name, "as": name, "ip": ip or "", "device": ua[:200], "how": s.how,
            "signature": hashlib.sha256(pdf.png_of(sig)).hexdigest(),
            "initials": hashlib.sha256(pdf.png_of(initials)).hexdigest() if initials else "",
            "values": ledger.sha(ledger.canonical(filled)), "consent": ledger.sha(CONSENT.encode())}, now=now)
    env = s.envelope
    rest = list(env.signers.exclude(status="signed"))
    if not rest:
        complete(env, now=now)
    elif env.order == "sequence":
        nxt = rest[0]
        if nxt.status == "waiting":
            nxt.status = "sent"
            nxt.save(update_fields=["status", "updated"])
            invite(nxt)
    env.refresh_from_db()
    return env


def decline(s, reason, ip, ua, now=None):
    now = now or timezone.now()
    state, words = state_for(s, now)
    if state not in ("open", "waiting"):
        raise SignError(words)
    reason = str(reason or "").strip()[:300]
    with transaction.atomic():
        s.status, s.decline_reason, s.ip, s.agent = "declined", reason, ip or None, ua[:300]
        s.save()
        env = s.envelope
        env.status = "declined"
        env.save(update_fields=["status", "updated"])
        ledger.append("declined", env.ref, {"n": s.position, "name": s.name, "reason": reason, "ip": ip or ""},
                      now=now)
    ledger.seal()
    _flows(env)
    return env


def void(env, user, reason, now=None):
    if env.status not in ("draft", "sent"):
        raise SignError("Only a document still out for signing can be withdrawn.")
    with transaction.atomic():
        was = env.status
        env.status, env.void_reason = "voided", str(reason or "").strip()[:300]
        env.save(update_fields=["status", "void_reason", "updated"])
        if was == "sent":
            ledger.append("voided", env.ref, {"by": user_name(user), "reason": env.void_reason}, now=now)
    _flows(env)
    return env


# ─────────────────────────── completing it ───────────────────────────
def complete(env, now=None):
    """Everybody signed: seal their signatures in a block, make the signed PDF, record its fingerprint, seal again."""
    now = now or timezone.now()
    block = ledger.seal(now=now) or ledger.block_of(Entry.objects.filter(ref=env.ref).order_by("-seq").first())
    bc = certificate()
    data = render(env, block, bc, now)
    final = pdf.sha(data)
    signed_path(env).write_bytes(data)
    with transaction.atomic():
        env.status, env.completed_at, env.final_sha, env.block = "completed", now, final, block.height
        env.save()
        ledger.append("completed", env.ref, {"final": final, "original": env.original_sha, "block": block.hash,
                                             "height": block.height, "signers": env.signers.count(),
                                             "certificate": bc.fingerprint}, now=now)
    ledger.seal(now=now)
    try:
        if SignSettings.get().save_signed_to_files:
            keep_in_files(env, data)
            grant_signed(env)
    except Exception as e:                               # noqa: BLE001 — the signed copy is kept here anyway
        log.warning("EasySign: could not put %s in the file server: %s", env.ref, e)
    notify_done(env)
    for uid in team_of(env):
        _tell(uid, f"Signed: {env.title}", f"Everyone signed “{env.title}” ({env.ref}).", f"/files/sign/{env.pk}/",
              "Open it")
    _flows(env)
    return env


def _flows(env):
    """A workflow may wait for this document (apps/flows): it goes on now. Its clock looks again should this fail."""
    try:
        from apps.flows.engine import signed
        signed(env)
    except Exception:                                    # noqa: BLE001 — what was signed is signed
        log.exception("EasySign: the workflow of %s could not go on", env.ref)


def render(env, block, bc, now):
    signers = list(env.signers.all())
    entries = {e.data.get("n"): e for e in Entry.objects.filter(ref=env.ref, kind="signed")}
    items = {}
    for f in env.fields.select_related("signer"):
        s = f.signer
        it = {"kind": f.kind, "x": f.x, "y": f.y, "w": f.w, "h": f.h, "color": s.color, "value": f.value}
        if f.kind == "signature":
            it["png"] = pdf.png_of(s.signature)
            e = entries.get(s.position)
            it["tag"] = f"{s.name[:28]} · {e.hash[:10]}" if e else s.name[:28]
        elif f.kind == "initials":
            it["png"] = pdf.png_of(s.initials)
        items.setdefault(f.page, []).append(it)
    short = env.original_sha[:12]
    cert = {
        "ref": env.ref, "completed": pdf.when(now), "box": box_name(), "title": env.title,
        "file": env.source_name or "—", "pages": len(env.pages), "sender": env.sender_name or "—",
        "sent": pdf.when(env.sent_at), "original_sha": env.original_sha,
        "signers": [{"name": s.name, "contact": s.email or s.phone, "signed": pdf.when(s.signed_at),
                     "viewed": pdf.when(s.viewed_at), "ip": s.ip or "", "device": pdf.device(s.agent),
                     "entry": entries[s.position].hash if s.position in entries else "—",
                     "png": pdf.png_of(s.signature), "how": s.how,
                     "sig_sha": hashlib.sha256(pdf.png_of(s.signature) or b"").hexdigest(), "color": s.color}
                    for s in signers],
        "events": [{"at": pdf.when(e.at), "what": describe(e), "seq": e.seq, "hash": e.hash}
                   for e in Entry.objects.filter(ref=env.ref).order_by("seq")],
        "block": {"height": block.height, "hash": block.hash, "root": block.root, "prev": block.prev,
                  "at": pdf.when(block.at)},
        "cert_sha": bc.fingerprint, "verify_url": verify_link(env),
        "note": (f"This page is part of the signed document. The file carries the digital signature of {box_name()}: "
                 "change anything in it — one letter, one pixel — and PDF readers say so, and its fingerprint no "
                 "longer matches the one kept in the EasySign ledger, which other EasySign servers witness. Scan the "
                 "code, or open the address under it, to check a copy."),
    }
    return pdf.build(original_path(env).read_bytes(), items,
                     lambda n, t: f"EasySign {env.ref} · original {short} · page {n} of {t}", cert,
                     {"EasySignRef": env.ref, "EasySignOriginal": env.original_sha, "EasySignBlock": block.hash},
                     signer_cert=bc)


def keep_in_files(env, data):
    """The signed PDF on the file server: next to the original, or in the sender's EasySign folder."""
    from apps.files import access, media, storage
    from apps.files.models import File, FileVersion, Folder
    from apps.files.services import ops
    src = env.source
    target = src.folder if (src and not src.trashed_at and not src.folder.trashed_at) else None
    if target is None:
        if not env.sender:
            return None
        root = access.personal_root(env.sender)
        target = Folder.objects.filter(parent=root, name="EasySign", trashed_at=None).first() or \
            ops.make_folder(root, "EasySign", env.sender, unique=False)
    name = ops.free_name(target, f"{Path(env.source_name or env.title).stem} — signed.pdf")
    drive = storage.pick_drive(target, len(data))
    storage.ensure_drive_dirs(drive)
    blob, _same = storage.store_bytes(drive, data, "application/pdf")
    with transaction.atomic():
        f = File.objects.create(folder=target, name=name, kind=media.kind_of(name, "application/pdf"),
                                mime="application/pdf", size=blob.size, blob=blob, owner=env.sender,
                                description=f"EasySign {env.ref}: signed by "
                                            f"{', '.join(env.signers.values_list('name', flat=True))}"[:500])
        FileVersion.objects.create(file=f, no=1, blob=blob, size=blob.size, by=env.sender)
        env.final_file = f
        env.save(update_fields=["final_file", "updated"])
    ops.event(env.sender, "upload", f, bytes_=blob.size, via="easysign")
    return f


def notify_done(env):
    from apps.core.services import mail
    if not mail.ready():
        return
    from django.core.mail import EmailMessage
    to = [s.email for s in env.signers.all() if s.email]
    if env.sender and env.sender.email:
        to.append(env.sender.email)
    for addr in set(to):
        try:
            m = EmailMessage(f"Signed: {env.title}", f"Everyone signed “{env.title}” ({env.ref}).\n\nThe signed PDF is "
                             f"attached. Check any copy at:\n{verify_link(env)}\n\n— EasySign on {box_name()}",
                             None, [addr])
            m.attach(f"{Path(env.source_name or env.title).stem} - signed.pdf", signed_path(env).read_bytes(),
                     "application/pdf")
            m.send(fail_silently=False)
        except Exception as e:                           # noqa: BLE001
            log.warning("EasySign: email to %s failed: %s", addr, e)


# ─────────────────────────── telling what happened ───────────────────────────
def describe(e, public=False):
    """What a ledger record says, in words. public: without addresses (the check page anybody can open)."""
    d = e.data or {}
    who = d.get("name", "")
    where = f" from {d['ip']}" if d.get("ip") and not public else ""
    return {
        "sent": lambda: f"Sent by {d.get('by') or 'the sender'} to "
                        f"{', '.join(x.get('name', '') for x in d.get('signers', []))}",
        "viewed": lambda: f"Opened by {who}{where}",
        "signed": lambda: f"Signed by {who} ({d.get('how', 'drawn')}){where}",
        "declined": lambda: f"Declined by {who}" + (f": {d['reason']}" if d.get("reason") else ""),
        "voided": lambda: f"Withdrawn by {d.get('by') or 'the sender'}" + (f": {d['reason']}" if d.get("reason") else ""),
        "completed": lambda: f"Completed: signed PDF {d.get('final', '')[:16]}…",
        "key": lambda: f"New signing certificate {d.get('certificate', '')[:16]}…",
    }.get(e.kind, lambda: e.kind)()


def events(env, public=False):
    return [{"at": e.at, "what": describe(e, public), "kind": e.kind, "seq": e.seq, "hash": e.hash}
            for e in Entry.objects.filter(ref=env.ref).order_by("seq")]


# ─────────────────────────── checking a copy ───────────────────────────
def seal_for_blob(blob, viewer=None):
    """What EasySign can say about a PDF stored on the file server — shown over it when it is previewed.
    → {"verdict": authentic|original|added|altered|foreign, …} or None (nothing to say).

    The fingerprint is looked up each time (cheap, and a document that was just completed shows at once); reading the
    file to look for a changed copy is done once per fingerprint (kept a day)."""
    from django.core.cache import cache
    sha = blob.sha256
    env = Envelope.objects.filter(final_sha=sha).first() if sha else None
    verdict = "authentic" if env else ""
    if env is None and sha:
        env = Envelope.objects.filter(original_sha=sha).exclude(status="draft").first()
        verdict = "original" if env else ""
    if env is None:
        key = f"ehs:easysign:seal:{sha}"
        hit = cache.get(key)
        if hit is None:
            hit = _read_and_check(blob) or {}
            cache.set(key, hit, 86400)
        if not hit:
            return None
        if hit.get("verdict") == "foreign":
            return dict(hit)
        env, verdict = Envelope.objects.filter(pk=hit.get("env")).first(), hit.get("verdict")
        if env is None:
            return None
    signers = [{"name": x.name, "at": x.signed_at.isoformat() if x.signed_at else ""} for x in env.signers.all()]
    p = proof(env) if env.status == "completed" else None
    out = {"verdict": verdict, "ref": env.ref, "title": env.title, "status": env.status, "signers": signers,
           "completed": env.completed_at.isoformat() if env.completed_at else "",
           "block": p["proof"]["height"] if p and p["proof"] else env.block,          # the block holding its fingerprint
           "witnesses": len(p["witnesses"]) if p else 0, "chain": bool(p and p["chain"]["ok"]),
           "proof": f"/f/verify/{env.ref}/",
           "signed_file": str(env.final_file_id) if verdict == "original" and env.final_file_id else ""}
    if viewer is not None and (env.sender_id == getattr(viewer, "pk", None) or _files_admin(viewer)):
        out["manage"] = f"/files/sign/{env.pk}/"
    return out


def _files_admin(u):
    from apps.files import access
    return access.is_admin(u)


def _read_and_check(blob):
    """A PDF that is neither a signed copy nor an original: is it a changed one, or signed elsewhere?"""
    if blob.size > pdf.MAX_BYTES:
        return None
    from apps.files import storage
    try:
        data = storage.read_bytes(blob)
    except Exception:                                    # noqa: BLE001 — a drive that is away: say nothing
        return None
    r = check_copy(data)
    if r["envelope"] is not None:
        return {"verdict": r["verdict"], "env": str(r["envelope"].pk)}
    if pdf.signed_ranges(data):
        from apps.taptap import fleet
        return {"verdict": "foreign", "taptap": fleet.base_url() + "/easysign/verify/"}
    return None


def check_copy(data):
    """Somebody has a PDF: is it one this box had signed, and is it untouched? → {"verdict", "envelope", …}

    verdicts: authentic · original (the unsigned original) · added (the signed file is intact inside it, but
    something was added afterwards) · altered (it says it is an EasySign document, but it was changed) · unknown."""
    h = pdf.sha(data)
    env = Envelope.objects.filter(final_sha=h).first()
    if env:
        return {"verdict": "authentic", "envelope": env, "sha": h}
    env = Envelope.objects.filter(original_sha=h).first()
    if env:
        return {"verdict": "original", "envelope": env, "sha": h}
    for _a, _b, c, d in pdf.signed_ranges(data):
        end = c + d
        env = Envelope.objects.filter(final_sha=pdf.sha(data[:end])).first() if end < len(data) else None
        if env:
            return {"verdict": "added", "envelope": env, "sha": h}
    ref = claimed_ref(data)
    env = Envelope.objects.filter(ref=ref).exclude(status="draft").first() if ref else None
    if env:
        return {"verdict": "altered", "envelope": env, "sha": h}
    return {"verdict": "unknown", "envelope": None, "sha": h}


def claimed_ref(data):
    """The EasySign ref a PDF says it is (its information, else anywhere in its bytes), or ""."""
    import io
    import re
    try:
        from pypdf import PdfReader
        ref = str((PdfReader(io.BytesIO(data)).metadata or {}).get("/EasySignRef") or "")
        if re.match(r"^ES-[A-Z0-9]{4}-[A-Z0-9]{4}$", ref):
            return ref
    except Exception:                                    # noqa: BLE001 — a damaged file: look at the bytes
        pass
    m = re.search(rb"ES(?:-|\\055)([A-Z0-9]{4})(?:-|\\055)([A-Z0-9]{4})", data)
    return f"ES-{m.group(1).decode()}-{m.group(2).decode()}" if m else ""


def proof(env):
    """What the verify page shows about a completed envelope: the entries, their blocks, the witnesses."""
    done = Entry.objects.filter(ref=env.ref, kind="completed").order_by("-seq").first()
    p = ledger.proof_for(done) if done else None
    height = p["height"] if p else None
    wit = ledger.witnesses_from(height) if height else {}
    return {"entry": done, "proof": p, "witnesses": wit, "chain": ledger.verify(alarm=False)}


def drop(env):
    """A draft nobody will send: its files go too (nothing of it is in the ledger yet)."""
    if env.status != "draft":
        raise SignError("Only a draft can be deleted; the history of a sent document is kept.")
    shutil.rmtree(folder(env), ignore_errors=True)
    env.delete()


# ─────────────────────────── sharing with the team ───────────────────────────
def team_member(uid):
    """The box account of a team member picked as a signer (someone who may use the file server), or None."""
    if not uid:
        return None
    from django.contrib.auth import get_user_model
    from apps.files import access
    try:
        u = get_user_model().objects.filter(pk=int(uid), is_active=True).first()
    except (TypeError, ValueError):
        return None
    return u if u is not None and access.can_use(u) else None


def level_for(env, user):
    """'manage' (the sender, a file server admin, or shared to manage), 'view' (shared to view, or signs it as a
    team member), or None."""
    from apps.files import access
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if env.sender_id == user.pk or access.is_admin(user):
        return "manage"
    sh = EnvelopeShare.objects.filter(envelope=env, user=user).values_list("level", flat=True).first()
    if sh:
        return sh
    if env.status != "draft" and env.signers.filter(user=user).exists():
        return "view"
    return None


def team_of(env):
    """Who on the box follows it: the people it is shared with and the team members who sign it (not the sender)."""
    ids = set(EnvelopeShare.objects.filter(envelope=env).values_list("user_id", flat=True))
    ids |= set(env.signers.exclude(user=None).values_list("user_id", flat=True))
    ids.discard(env.sender_id)
    return ids


def share(env, who, level, by):
    """Share with a team member (level view|manage), or stop (level '' / 'none'). → the share or None."""
    from apps.files import access
    if who is None or who.pk == env.sender_id:
        raise SignError("That is the person who sent it.")
    if level in ("", "none", None):
        EnvelopeShare.objects.filter(envelope=env, user=who).delete()
        return None
    if level not in dict(EnvelopeShare.LEVELS):
        raise SignError("Pick “Can view” or “Can manage”.")
    if not access.can_use(who):
        raise SignError(f"{user_name(who)} cannot use the file server yet.")
    sh, made = EnvelopeShare.objects.update_or_create(envelope=env, user=who, defaults={"level": level, "by": by})
    if made:
        _tell(who.pk, f"Shared with you: {env.title}",
              f"{user_name(by)} shared the EasySign document “{env.title}” ({env.ref}) with you"
              + (" — you can manage it." if level == "manage" else "."), f"/files/sign/{env.pk}/", "Open it")
    grant_signed(env, [who.pk])
    return sh


def shares(env):
    from apps.files.access import display_name
    return [{"user": {"id": x.user_id, "name": display_name(x.user)}, "level": x.level,
             "by": display_name(x.by) if x.by_id else ""}
            for x in EnvelopeShare.objects.filter(envelope=env).select_related("user", "by").order_by("created")]


def grant_signed(env, uids=None):
    """The signed PDF in Files is shared with them too (Shared with me), the way Files shares a file."""
    f = env.final_file
    if f is None or env.status != "completed":
        return 0
    from apps.files.models import FileAccess
    n = 0
    for uid in (uids if uids is not None else team_of(env)):
        if uid and uid != f.owner_id:
            FileAccess.objects.update_or_create(file=f, user_id=uid, defaults={"level": "view", "by": env.sender})
            n += 1
    return n


def for_me(user):
    """What a team member sees in EasySign beyond what they sent: shared with them, and waiting for their signature."""
    shared = (Envelope.objects.filter(shares__user=user).exclude(sender=user)
              .select_related("sender").prefetch_related("signers").distinct().order_by("-updated"))
    to_sign = (Signer.objects.filter(user=user, status__in=("sent", "viewed"), envelope__status="sent")
               .select_related("envelope").order_by("-envelope__sent_at"))
    return shared, to_sign


def _tell(uid, label, text, link_, link_label):
    try:
        from apps.core import background
        background.notify(uid, label, text=text, link=link_, link_label=link_label)
    except Exception:                                    # noqa: BLE001 — the share itself stands
        log.warning("EasySign: could not tell user %s", uid)
