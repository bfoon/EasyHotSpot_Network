"""What the box knows: the text of its files, planner, forms and its own facts, for "Ask your box", the document
assistant and the assistant's tools — searched and read on the box, and only what the person asking may see.

Sources (each item is a KnowledgeDoc; its text is cut into KnowledgeChunks):
* **files** — documents, sheets and slides of EasyOffice, Word / Excel / PDF / text files on the file server. Read
  again only when the file changes (its content hash). Visible to whoever can open the file (apps/files/access.py).
* **planner** — each board with its tasks, due dates and who does them. Its owner and members.
* **forms** — each form's questions and how many answered. Its owner and editors.
* **meetings** — the minutes of Meeting Notes, never what was said word by word. Only people who were in it, also no admin.
* **facts** — the box itself, written out every hour: plans and prices, batches and stock, sales, members, routers,
  internet lines, Shield. By role: the hotspot for operators, money, network and security for admins.
* **manual** — the box's help, searched live (apps/help/search.py).

Search is by meaning when a local embedding model is set (a float32 vector per chunk, cosine) and by words always,
mixed. Files on an encrypted drive are only indexed when allowed; their text is then sealed in the index too.
"""
import datetime
import hashlib
import logging
import re
import time
from html import unescape

from django.db import transaction
from django.utils import timezone

log = logging.getLogger("ehs.ai.knowledge")
CHUNK, OVERLAP = 1100, 150
TEXT_EXT = {"txt", "md", "markdown", "csv", "tsv", "json", "log", "xml", "yml", "yaml", "ini", "conf", "cfg", "py",
            "js", "ts", "css", "sh", "sql", "rst", "srt", "vtt", "html", "htm"}
READABLE = TEXT_EXT | {"ehdoc", "ehsheet", "ehslides", "docx", "xlsx", "pdf"}
WORD_RE = re.compile(r"[\w'’-]{2,}", re.U)
STOP = set("the a an and or of to in on for is are was were be by with at as it this that from your you our we they "
           "le la les des un une et ou de du en au aux pour est sont par avec sur ce cette qui que".split())
ROLE_FACTS = {"facts:hotspot": ("superadmin", "admin", "operator"), "facts:money": ("superadmin", "admin"),
              "facts:network": ("superadmin", "admin"), "facts:security": ("superadmin", "admin")}


def settings():
    from .models import AiSettings
    return AiSettings.get()


def words(text):
    return [w for w in (m.group(0).lower().strip("'’-") for m in WORD_RE.finditer(text or "")) if w and w not in STOP]


def token(w):
    """A word of a sealed document, as a keyed fingerprint: findable by the same word, unreadable in the index."""
    import hmac

    from django.conf import settings as dj
    key = hashlib.sha256((dj.SECRET_KEY + ":ehs-ai-words").encode()).digest()
    return "h" + hmac.new(key, w.encode(), hashlib.sha256).hexdigest()[:14]


# ------------------------------------------------------------------ reading text out of things
def _strip_html(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", s)
    return unescape(re.sub(r"<[^>]+>", " ", s))


def _slides_text(content):
    out = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("text", "title", "subtitle", "notes", "body", "caption") and isinstance(v, str):
                    t = _strip_html(v).strip()
                    if t:
                        out.append(t)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for i, s in enumerate(content.get("slides") or [], start=1):
        out.append(f"--- Slide {i}")
        walk(s)
    return "\n".join(out)


def _sheet_text(content):
    from apps.office import xl
    out = []
    for i, sh in enumerate(content.get("sheets") or []):
        try:
            csv = xl.to_csv(content, i)
        except Exception:                                  # noqa: BLE001 - one bad sheet doesn't stop the rest
            continue
        csv = csv.decode("utf-8", "replace") if isinstance(csv, bytes) else str(csv)
        out.append(f"--- Sheet {sh.get('name') or i + 1}\n{csv}")
    return "\n".join(out)


def file_text(f, limit_mb=20):
    """The readable text of a file of the file server ('' when it has none)."""
    from apps.files import media, storage
    ext = media.ext_of(f.name)
    if ext not in READABLE or not f.blob_id or f.size > limit_mb * 1024 * 1024:
        return ""
    if ext in ("ehdoc", "ehsheet", "ehslides"):
        from apps.office import html, store
        content = store.load(f)
        if ext == "ehdoc":
            t = html.to_text(content, f.name)
            return t.decode("utf-8", "replace") if isinstance(t, bytes) else t
        return _sheet_text(content) if ext == "ehsheet" else _slides_text(content)
    data = storage.read_bytes(f.blob)
    if ext in TEXT_EXT:
        t = data.decode("utf-8", "replace")
        return _strip_html(t) if ext in ("html", "htm", "xml") else t
    if ext == "docx":
        from apps.office import html
        t = html.to_text(html.import_doc(data, "docx"), f.name)
        return t.decode("utf-8", "replace") if isinstance(t, bytes) else t
    if ext == "xlsx":
        from apps.office import xl
        return _sheet_text(xl.import_sheet(data, "xlsx"))
    if ext == "pdf":
        import io

        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        pages = []
        for i, p in enumerate(r.pages[:80], start=1):
            try:
                pages.append(f"--- Page {i}\n{p.extract_text() or ''}")
            except Exception:                              # noqa: BLE001
                continue
        return "\n".join(pages)
    return ""


def chunks_of(text):
    """Pieces of about CHUNK characters, cut at paragraph or sentence ends, overlapping a little."""
    text = re.sub(r"[ \t\r\f\v]+", " ", text or "")
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    out, i = [], 0
    while i < len(text):
        end = min(len(text), i + CHUNK)
        if end < len(text):
            cut = max(text.rfind("\n\n", i + CHUNK // 2, end), text.rfind(". ", i + CHUNK // 2, end))
            if cut > i:
                end = cut + 1
        piece = text[i:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        i = max(end - OVERLAP, i + 1)
    return out


# ------------------------------------------------------------------ the box's facts (written out each hour)
def _money(v):
    try:
        return f"{float(v):,.2f}"
    except (TypeError, ValueError):
        return str(v)


def facts():
    """{ref: (title, text)} — what the box is, in words a small model reads well."""
    from django.conf import settings as dj
    from django.db.models import Count, Q, Sum

    from apps.core.models import ApplianceSettings
    now = timezone.now()
    cur = getattr(dj, "CURRENCY", "")
    a = ApplianceSettings.get()
    out = {}
    try:
        from apps.hotspot.models import Member, Plan, Session, Voucher, VoucherBatch
        lines = [f"Business: {a.business_name or a.hostname}. Facts written {timezone.localtime(now):%d %b %Y %H:%M}.",
                 "", "Voucher plans (name: price, length, speed, devices, data):"]
        for p in Plan.objects.filter(active=True).order_by("position", "price"):
            lines.append(f"- {p.name}: {_money(p.price)} {cur}, {p.duration_label()}, {p.speed_label()}, "
                         f"{p.max_devices} device(s), {p.data_label()}" + ("" if p.sell_online else ", not sold online"))
        st = dict(Voucher.objects.filter(removed_at__isnull=True).values_list("status").annotate(n=Count("id")))
        lines += ["", "Vouchers: " + ", ".join(f"{k} {v}" for k, v in sorted(st.items())) + "."]
        lines += ["", "Batches (newest first: name — plan — codes: unused / in use / used up or expired):"]
        for b in VoucherBatch.objects.select_related("plan").order_by("-created")[:40]:
            c = b.vouchers.aggregate(u=Count("id", filter=Q(status="unused")), a=Count("id", filter=Q(status="active")),
                                     e=Count("id", filter=Q(status__in=("exhausted", "expired"))))
            lines.append(f"- {b.name} — {b.plan.name} — {b.quantity} codes: {c['u']} unused / {c['a']} in use / "
                         f"{c['e']} ended; made {timezone.localtime(b.created):%d %b %Y}")
        lines += ["", f"People online now: {Session.objects.filter(status='active').count()}.",
                  f"Members: {Member.objects.count()} ({Member.objects.filter(active=True).count()} active)."]
        out["facts:hotspot"] = ("The hotspot: plans, vouchers and batches", "\n".join(lines))
    except Exception:                                      # noqa: BLE001 - one part failing keeps the others
        log.exception("facts: hotspot")
    try:
        from apps.billing.models import Sale
        lines = [f"Sales (amounts in {cur or 'the box currency'}):"]
        for label, days in (("Today", 0), ("Last 7 days", 7), ("Last 30 days", 30)):
            since = timezone.localtime(now).replace(hour=0, minute=0, second=0) - datetime.timedelta(days=days)
            agg = Sale.objects.filter(created__gte=since).aggregate(n=Sum("quantity"), v=Sum("amount"))
            lines.append(f"- {label}: {agg['n'] or 0} vouchers sold, {_money(agg['v'] or 0)}")
        lines.append("Last 30 days by plan:")
        since = now - datetime.timedelta(days=30)
        for r in (Sale.objects.filter(created__gte=since).values("plan_name").annotate(n=Sum("quantity"), v=Sum("amount"))
                  .order_by("-v")[:15]):
            lines.append(f"- {r['plan_name'] or 'other'}: {r['n']} sold, {_money(r['v'])}")
        lines.append("Last 30 days by channel:")
        for r in Sale.objects.filter(created__gte=since).values("channel").annotate(v=Sum("amount")).order_by("-v"):
            lines.append(f"- {r['channel']}: {_money(r['v'])}")
        out["facts:money"] = ("Sales and money", "\n".join(lines))
    except Exception:                                      # noqa: BLE001
        log.exception("facts: money")
    try:
        lines = ["Network:"]
        from apps.mikrotik.models import MikroTik
        for m in MikroTik.objects.all()[:30]:
            lines.append(f"- MikroTik {m.name} ({m.host}), {'on' if m.enabled else 'off'}, mode {m.mode}")
        from apps.network.models import Network
        for n in Network.objects.all()[:30]:
            lines.append(f"- Network {n.name}: {n.zone}, {n.cidr} on {n.iface}")
        out["facts:network"] = ("The network: routers and networks", "\n".join(lines))
    except Exception:                                      # noqa: BLE001
        log.exception("facts: network")
    try:
        from apps.security.models import Incident
        open_ = Incident.objects.filter(status__in=("open", "investigating"))
        lines = [f"Shield: {open_.count()} open incident(s)."]
        for i in open_.order_by("-last_seen")[:15]:
            lines.append(f"- {i.title} (severity {i.severity}), last seen {timezone.localtime(i.last_seen):%d %b %H:%M}")
        from apps.security.models import IntegrityItem, MalwareSettings, Quarantine, RansomwareAlarm
        ms = MalwareSettings.get()
        held = Quarantine.objects.filter(status="held")
        lines.append(f"Malware protection: {held.count()} file(s) held in the quarantine (viruses, trojans, risky files).")
        for q in held[:10]:
            lines.append(f"- held: {q.name} — {q.signature} ({q.get_where_display().lower()}, {timezone.localtime(q.created):%d %b})")
        for a in RansomwareAlarm.objects.filter(released_at=None)[:5]:
            lines.append(f"- ransomware signs from {a.who}: {a.hits}{', account frozen' if a.frozen else ''}")
        changed = IntegrityItem.objects.exclude(state="ok")
        lines.append(f"The box itself: {IntegrityItem.objects.count()} things watched, {changed.count()} changed or new"
                     + (f", last checked {timezone.localtime(ms.last_hunt_at):%d %b %H:%M}." if ms.last_hunt_at else "."))
        for it in changed[:8]:
            lines.append(f"- {it.get_state_display().lower()}: {it.kind} {it.path}")
        out["facts:security"] = ("Security: Shield incidents and malware protection", "\n".join(lines))
    except Exception:                                      # noqa: BLE001
        log.exception("facts: security")
    return out


# ------------------------------------------------------------------ what each source has now
def _files_items(s):
    """(ref, title, url, sha, read(), sealed) for every readable file — newest first."""
    from apps.files.models import File
    from apps.files import media
    from apps.office import store
    qs = File.objects.filter(trashed_at=None, blob__isnull=False).exclude(folder__space="chat") \
        .select_related("blob", "blob__drive", "folder").order_by("-updated")
    for f in qs.iterator(chunk_size=200):
        if media.ext_of(f.name) not in READABLE:
            continue
        sealed = bool(getattr(f.blob, "encrypted", False))
        if sealed and not s.index_encrypted:
            continue
        url = store.editor_url(f) or f"/files/f/{f.folder_id}/"
        yield (str(f.pk), f.name, url, f.blob.sha256, (lambda f=f: file_text(f, s.index_max_mb)), sealed)


def _planner_items():
    from apps.office.models import Plan
    for p in Plan.objects.filter(archived=False).prefetch_related("tasks__assignees", "buckets"):
        tasks = list(p.tasks.all())
        lines = [f"Board: {p.name}", p.description or ""]
        for t in tasks:
            who = ", ".join(u.get_full_name() or u.get_username() for u in t.assignees.all())
            state = "done" if t.done_at else (t.bucket.name if t.bucket else "to do")
            lines.append(f"- Task: {t.title} [{state}]" + (f", due {t.due:%d %b %Y}" if t.due else "")
                         + (f", for {who}" if who else "") + (f". {t.notes[:400]}" if t.notes else ""))
        text = "\n".join(x for x in lines if x)
        yield (f"plan:{p.pk}", f"Planner: {p.name}", f"/files/planner/{p.pk}/",
               hashlib.sha256(text.encode()).hexdigest(), (lambda text=text: text), False)


def _form_items():
    from apps.office.models import Form
    for fm in Form.objects.all():
        n = fm.responses_count
        qs = fm.questions or []
        qtext = "\n".join(f"- {q.get('label') or q.get('title') or ''}" for q in qs if isinstance(q, dict))
        text = f"Form: {fm.title}\n{fm.description}\nQuestions:\n{qtext}\nAnswers received: {n}"
        yield (f"form:{fm.pk}", f"Form: {fm.title}", f"/files/forms/{fm.pk}/",
               hashlib.sha256(text.encode()).hexdigest(), (lambda text=text: text), False)


def _fact_items():
    for ref, (title, text) in facts().items():
        sha = hashlib.sha256(re.sub(r"Facts written .*?\.", "", text).encode()).hexdigest()
        yield (ref, title, "/", sha, (lambda text=text: text), False)


# ------------------------------------------------------------------ indexing
def _embedder(s):
    """The embedding model if it can be used now, else None (keyword search only)."""
    from . import local
    if not s.local_embed_model or not local.running():
        return None
    return s.local_embed_model


def _pack(vec):
    import numpy as np
    v = np.asarray(vec, dtype="float32")
    n = float(np.linalg.norm(v)) or 1.0
    return (v / n).tobytes()


def _meeting_items():
    from apps.meetings.learn import items
    return items()


def _seal(text):
    from apps.devices.models import encrypt
    return "sealed:" + encrypt(text)


def unseal(text):
    if text.startswith("sealed:"):
        from apps.devices.models import decrypt
        try:
            return decrypt(text[7:])
        except Exception:                                  # noqa: BLE001
            return ""
    return text


def _store(source, ref, title, url, sha, read, sealed, emb, now):
    from . import local
    from .models import KnowledgeChunk, KnowledgeDoc
    doc = KnowledgeDoc.objects.filter(source=source, ref=ref).first()
    if doc and doc.sha == sha and doc.embed_model == (emb or "") and not doc.error:
        if doc.title != title or doc.url != url:
            KnowledgeDoc.objects.filter(pk=doc.pk).update(title=title[:200], url=url[:300])
        return False
    try:
        text = read() or ""
        err = ""
    except Exception as e:                                 # noqa: BLE001 - one unreadable file is noted, not fatal
        text, err = "", f"could not read it: {e.__class__.__name__}"[:200]
    parts = chunks_of(text)[:400]
    vecs = []
    if emb and parts:
        try:
            for i in range(0, len(parts), 16):
                vecs += local.embed(emb, [f"{title}\n{p}" for p in parts[i:i + 16]])
        except local.LocalError as e:
            vecs, emb, err = [], "", f"search by meaning skipped: {e}"[:200]
    with transaction.atomic():
        doc, _ = KnowledgeDoc.objects.update_or_create(source=source, ref=ref, defaults={
            "title": title[:200], "url": url[:300], "sha": sha, "size": len(text), "chunks": len(parts), "sealed": sealed,
            "embed_model": emb or "", "indexed_at": now, "error": err})
        doc.parts.all().delete()
        KnowledgeChunk.objects.bulk_create([KnowledgeChunk(
            doc=doc, n=i, text=_seal(p) if sealed else p,
            words=" ".join(sorted({token(w) if sealed else w for w in words(title + " " + p)})),
            vec=_pack(vecs[i]) if i < len(vecs) else None) for i, p in enumerate(parts)])
    return True


def index(budget=240, only=None):
    """Bring the index up to date, for at most ``budget`` seconds (the rest at the next run). → summary"""
    from .models import KnowledgeDoc
    s = settings()
    emb = _embedder(s)
    start, now = time.monotonic(), timezone.now()
    done = {"read": 0, "same": 0, "gone": 0, "late": False}
    plan = [("facts", _fact_items)]
    if s.index_files:
        plan.append(("files", lambda: _files_items(s)))
    if s.index_planner:
        plan += [("planner", _planner_items), ("forms", _form_items)]
    plan.append(("meetings", _meeting_items))              # (gives nothing when learning from meetings is off)
    for source, items in plan:
        if only and source not in only:
            continue
        seen = set()
        complete = True
        try:
            for ref, title, url, sha, read, sealed in items():
                seen.add(ref)
                if time.monotonic() - start > budget:
                    done["late"], complete = True, False
                    break
                if _store(source, ref, title, url, sha, read, sealed, emb, now):
                    done["read"] += 1
                else:
                    done["same"] += 1
        except Exception:                                  # noqa: BLE001 - a source failing keeps the others
            log.exception("knowledge: %s", source)
            complete = False
        if complete:
            gone = KnowledgeDoc.objects.filter(source=source).exclude(ref__in=seen)
            done["gone"] += gone.count()
            gone.delete()
        if done["late"]:
            break
    for src in ("files", "planner", "forms", "facts"):    # a source switched off leaves the index
        if (src == "files" and not s.index_files) or (src in ("planner", "forms") and not s.index_planner):
            done["gone"] += KnowledgeDoc.objects.filter(source=src).delete()[0]
    from django.core.cache import cache
    cache.set("ai:knowledge:last", {**done, "at": now.isoformat(), "emb": emb or ""}, None)
    return done


def stats():
    from django.core.cache import cache
    from django.db.models import Count, Sum

    from .models import KnowledgeDoc
    by = {r["source"]: r for r in KnowledgeDoc.objects.values("source").annotate(n=Count("id"), c=Sum("chunks"), t=Sum("size"))}
    return {"by": by, "docs": sum(r["n"] for r in by.values()), "chunks": sum(r["c"] or 0 for r in by.values()),
            "last": cache.get("ai:knowledge:last"),
            "with_vectors": KnowledgeDoc.objects.exclude(embed_model="").count(),
            "errors": list(KnowledgeDoc.objects.exclude(error="").values("title", "error")[:10])}


# ------------------------------------------------------------------ who may see what
def allowed(user):
    """The KnowledgeDoc queryset this person may read."""
    from django.db.models import Q

    from apps.core.models import role_of

    from .models import KnowledgeDoc
    role = role_of(user)
    q = Q(pk__in=[])
    facts_ok = [ref for ref, roles in ROLE_FACTS.items() if role in roles]
    if facts_ok:
        q |= Q(source="facts", ref__in=facts_ok)
    try:
        from apps.files import access
        if access.can_use(user):
            ids = [str(i) for i in access.visible_files(user).values_list("pk", flat=True)]
            q |= Q(source="files", ref__in=ids)
    except Exception:                                      # noqa: BLE001 - no file server: no files
        pass
    try:
        from apps.office.models import Form, Plan
        admin = role in ("superadmin", "admin")
        plans = Plan.objects.all() if admin else Plan.objects.filter(Q(owner=user) | Q(members=user))
        q |= Q(source="planner", ref__in=[f"plan:{p}" for p in plans.values_list("pk", flat=True)])
        forms = Form.objects.all() if admin else Form.objects.filter(Q(owner=user) | Q(editors=user))
        q |= Q(source="forms", ref__in=[f"form:{p}" for p in forms.values_list("pk", flat=True)])
    except Exception:                                      # noqa: BLE001
        pass
    try:
        from apps.files import access, parts
        if access.can_use(user) and parts.open_to("meetings", user):
            from apps.meetings.learn import may_read
            q |= may_read(user)
    except Exception:                                      # noqa: BLE001
        pass
    return KnowledgeDoc.objects.filter(q)


# ------------------------------------------------------------------ search
def search(user, query, k=6, sources=None, per_doc=2):
    """[{title, url, source, text, score, ref}] best first — only what this person may see."""
    from .models import KnowledgeChunk
    s = settings()
    docs = allowed(user)
    if sources:
        docs = docs.filter(source__in=sources)
    qwords = words(query)
    cand = KnowledgeChunk.objects.filter(doc__in=docs).select_related("doc")
    scores = {}
    if qwords:                                             # words: chunks holding the rarer query words first
        from django.db.models import Q
        wq, hashed = Q(), {w: token(w) for w in qwords}
        for w in qwords[:8]:
            wq |= Q(words__contains=w) | Q(words__contains=hashed[w])
        for c in cand.filter(wq)[:3000]:
            have = set(c.words.split())
            hit = sum(1 for w in qwords if w in have or hashed[w] in have
                      or (len(w) > 4 and not c.doc.sealed and any(h.startswith(w) for h in have)))
            if hit:
                scores[c.pk] = [c, 0.6 * hit / len(qwords), 0.0]
    emb = _embedder(s)
    if emb:
        try:
            import numpy as np

            from . import local
            qv = np.frombuffer(_pack(local.embed(emb, [query])[0]), dtype="float32")
            vecs = list(cand.filter(doc__embed_model=emb).exclude(vec=None).values_list("pk", "vec"))
            if vecs:
                mat = np.vstack([np.frombuffer(bytes(v), dtype="float32") for _, v in vecs
                                 if len(bytes(v)) == qv.nbytes]) if vecs else None
                ids = [pk for pk, v in vecs if len(bytes(v)) == qv.nbytes]
                if mat is not None and len(ids):
                    sims = mat @ qv
                    top = np.argsort(-sims)[:max(40, k * 6)]
                    want = {ids[i]: float(sims[i]) for i in top if sims[i] > 0.25}
                    for c in KnowledgeChunk.objects.filter(pk__in=want).select_related("doc"):
                        row = scores.setdefault(c.pk, [c, 0.0, 0.0])
                        row[2] = want[c.pk]
        except Exception:                                  # noqa: BLE001 - meaning search is a bonus
            log.info("knowledge: vector search skipped", exc_info=True)
    ranked = sorted(scores.values(), key=lambda r: -(r[1] + r[2]))
    out, per = [], {}
    for c, kw, vec in ranked:
        if per.get(c.doc_id, 0) >= per_doc:
            continue
        per[c.doc_id] = per.get(c.doc_id, 0) + 1
        out.append({"title": c.doc.title, "url": c.doc.url, "source": c.doc.source, "ref": c.doc.ref,
                    "text": unseal(c.text), "score": round(kw + vec, 3), "doc": str(c.doc_id)})
        if len(out) >= k:
            break
    if len(out) < k and (not sources or "manual" in sources):
        try:
            from apps.help.search import search as help_search
            for h in help_search(query, limit=k - len(out)):
                sec = h.section
                out.append({"title": f"Manual: {sec.title}", "url": sec.url, "source": "manual", "ref": sec.id,
                            "text": sec.text[:CHUNK], "score": 0.2, "doc": ""})
        except Exception:                                  # noqa: BLE001
            pass
    return out


def read(user, doc_id, limit=12000):
    """The whole text of one indexed thing this person may see (for the document assistant and the tool)."""
    d = allowed(user).filter(pk=doc_id).first()
    if d is None:
        return None, ""
    text = "\n".join(unseal(t) for t in d.parts.order_by("n").values_list("text", flat=True))
    return d, text[:limit]
