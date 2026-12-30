"""The request on paper: its record as a PDF, and the document that goes to EasySign with the places to sign on it."""
import io
import logging

from django.utils import timezone

from apps.files import access

from .models import Step

log = logging.getLogger("ehs.flows")
A4 = (595.28, 841.89)
BOX_W, BOX_H = 230, 64


def _fonts(text):
    from apps.office.html import _fonts as f
    return f(any(ord(c) > 255 for c in text))


def _esc(t):
    from xml.sax.saxutils import escape
    return escape(str(t if t is not None else "")).replace("\n", "<br/>")


def record(case):
    """The request, what was decided, and every warning. → PDF"""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .engine import show
    from apps.business.docs import _logo  # the house's own logo, when it has one
    everything = case.title + str(case.data) + "".join(e.text for e in case.events.all()) + case.flow.title
    F = _fonts(everything)
    ink, grey, line, color = colors.HexColor("#14231c"), colors.HexColor("#5b6b63"), colors.HexColor("#dfe5e1"), colors.HexColor(case.flow.color)
    st = lambda size=10, bold=False, c=ink, **k: ParagraphStyle("x", fontName=F["b" if bold else "n"], fontSize=size, leading=size * 1.38, textColor=c, **k)   # noqa: E731
    P = lambda t, s=None: Paragraph(_esc(t), s or st())   # noqa: E731
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=52, rightMargin=52, topMargin=46, bottomMargin=54, title=case.title, author=case.flow.title)
    story = []
    try:
        logo = _logo()
        if logo is not None:
            logo.hAlign = "LEFT"
            story += [logo, Spacer(1, 10)]
    except Exception:                                    # noqa: BLE001 — a record without a logo is a record
        pass
    asked = timezone.localtime(case.created)
    story += [P(f"{case.flow.title} · No. {case.number}", st(10.5, True, color)), P(case.title, st(20, True)), Spacer(1, 4),
              P(f"Asked by {case.starter_name} on {asked:%d %B %Y at %H:%M}", st(10, c=grey)), Spacer(1, 14)]
    rows = [[P(q.get("title") or q["id"], st(9.5, c=grey)), P(show(q, case.data.get(q["id"])), st(10.5))] for q in case.version.fields if case.data.get(q["id"]) not in (None, "", [], {})]
    if rows:
        t = Table(rows, colWidths=[165, 326])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), .6, line), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (0, -1), 0)]))
        story.append(t)
    if case.flags:
        story += [Spacer(1, 14), P("Warnings", st(12, True))]
        for f in case.flags:
            story.append(P("! " + f["text"] + (f" — “{f['quote']}”" + (f" (page {f['page']})" if f.get("page") else "") if f.get("quote") else ""), st(10, c=colors.HexColor("#9a3412"), spaceBefore=3)))
    steps = [s for s in case.steps.filter(state="done", kind__in=("approve", "task", "sign", "ai")).select_related("by")]
    if steps:
        story += [Spacer(1, 14), P("Decisions", st(12, True)), Spacer(1, 3)]
        rows = []
        for s in steps:
            word = {"yes": "Signed" if s.kind == "sign" else "Approved", "no": "Declined" if s.kind == "sign" else "Rejected", "back": "Asked for more", "out": "Done", "ok": "Fits", "doubt": "Not sure"}.get(s.port, s.port)
            rows.append([P(s.title, st(10, True)), P(word, st(10)), P(f"{access.display_name(s.by) if s.by_id else 'Easy' if s.kind == 'ai' else 'By itself'}, {timezone.localtime(s.ended):%d %b %Y %H:%M}" + (f"\n{s.note}" if s.note else ""), st(9.5, c=grey))])
        t = Table(rows, colWidths=[165, 80, 246])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), .6, line), ("LEFTPADDING", (0, 0), (0, -1), 0)]))
        story.append(t)
    if case.status not in ("running", "stuck"):
        story += [Spacer(1, 16), P(case.get_status_display() + (f": {case.result}" if case.result else ""), st(13, True, colors.HexColor("#b42318") if case.status == "rejected" else color)),
                  P(f"{timezone.localtime(case.ended):%d %B %Y at %H:%M}", st(9.5, c=grey))]

    def foot(c, d):
        c.setFont(F["n"], 8)
        c.setFillColor(grey)
        c.drawString(52, 30, f"{case.flow.title} · No. {case.number}"[:80])
        c.drawRightString(A4[0] - 52, 30, f"Page {d.page}")
    doc.build(story, onFirstPage=foot, onLaterPages=foot)
    return out.getvalue()


def sign_page(title, who):
    """A page with one box for each person. → (PDF, [box as fractions])"""
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas
    F, out, boxes = _fonts(title + "".join(who)), io.BytesIO(), []
    c = canvas.Canvas(out, pagesize=A4)
    W, H = A4
    per = 10
    for start in range(0, max(1, len(who)), per):
        c.setFillColor(colors.HexColor("#14231c"))
        c.setFont(F["b"], 20)
        c.drawString(52, H - 72, "Signatures")
        c.setFillColor(colors.HexColor("#5b6b63"))
        c.setFont(F["n"], 10)
        c.drawString(52, H - 90, title[:95])
        for k, name in enumerate(who[start:start + per]):
            x, y = 52 + (k % 2) * 256, H - 200 - (k // 2) * 124
            c.setStrokeColor(colors.HexColor("#9fb0a7"))
            c.line(x, y, x + BOX_W, y)
            c.setFillColor(colors.HexColor("#14231c"))
            c.setFont(F["b"], 10)
            c.drawString(x, y - 14, name[:42])
            c.setFillColor(colors.HexColor("#5b6b63"))
            c.setFont(F["n"], 9)
            c.drawString(x, y - 28, "Date:")
            page = start // per
            boxes.append([{"kind": "signature", "page": page, "x": x / W, "y": (H - y - BOX_H - 3) / H, "w": BOX_W / W, "h": BOX_H / H},
                          {"kind": "date", "page": page, "x": (x + 28) / W, "y": (H - y + 18) / H, "w": 110 / W, "h": 14 / H}])
        c.showPage()
    c.save()
    return out.getvalue(), boxes


def _join(a, b):
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(a)))
    n = len(w.pages)
    for p in PdfReader(io.BytesIO(b)).pages:
        w.add_page(p)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue(), n


def as_pdf(f):
    """A file of the file server as a PDF."""
    from apps.files import media, storage
    from apps.office.pdftools import images_to_pdf, office_to_pdf
    data, ext = storage.read_bytes(f.blob), media.ext_of(f.name)
    if ext == "pdf" or f.mime == "application/pdf":
        return data
    if f.kind == "image":
        return images_to_pdf([data])
    return office_to_pdf(data, ext, f.name)


def write_on(data, boxes, case):
    """What was answered, printed where the drawing says."""
    from apps.office.pdftools import _stamp

    from .engine import show
    qs = {q["id"]: q for q in case.version.fields}
    todo = {}
    for b in boxes:
        if b["kind"] == "data" and (b["f"] in qs or b["f"] in ("number", "name", "today")):
            t = {"number": str(case.number), "name": case.starter_name, "today": timezone.localdate().strftime("%d %b %Y")}.get(b["f"]) or show(qs.get(b["f"], {}), case.data.get(b["f"]))
            todo.setdefault(b["page"], []).append((b, t))
    if not todo:
        return data
    F = _fonts("".join(t for v in todo.values() for _b, t in v))

    def draw(c, n, total, w, h):
        for b, t in todo.get(n, []):
            size = min(12, max(6, b["h"] * h * .72))
            while size > 5 and c.stringWidth(t, F["n"], size) > b["w"] * w:
                size -= .5
            c.setFont(F["n"], size)
            c.setFillColorRGB(.06, .12, .1)
            c.drawString(b["x"] * w, h - (b["y"] + b["h"]) * h + size * .28, t)
    return _stamp(data, draw)


def signers(step, node):
    """[{who: the token in the drawing, user, name, email}]"""
    from . import people
    case, out, seen = step.case, [], set()
    here = {u.pk: u for u in step.people.all()}
    for w in node["cfg"]["who"]:
        if w == "starter" and not case.starter_id:
            out.append({"who": w, "user": None, "name": case.starter_name, "email": case.starter_email})
            continue
        for u in people.resolve([w], case)[0]:
            if u.pk in here and u.pk not in seen:
                seen.add(u.pk)
                out.append({"who": w, "user": u.pk, "name": access.display_name(u), "email": u.email or ""})
    for u in here.values():                              # somebody stands in for a seat nobody sits in
        if u.pk not in seen:
            out.append({"who": "", "user": u.pk, "name": access.display_name(u), "email": u.email or ""})
    return out


def document(case, node):
    """→ (PDF, name, the file it came from)"""
    from apps.files.models import File
    c = node["cfg"]
    if c["doc"] == "field":
        got = case.data.get(c["field"]) or []
        ids = [x["id"] for x in got if isinstance(x, dict) and x.get("id")]
    else:
        ids = [c["file"]] if c["doc"] == "file" else []
    f = File.objects.filter(pk__in=ids, trashed_at=None).select_related("blob", "folder").first() if ids else None
    if c["doc"] == "file" and f is None:
        raise ValueError(f"the document to sign ({c['name'] or 'a file'}) is not in Files any more")
    if f is None:
        return record(case), f"{case.title}.pdf", None
    return as_pdf(f), f.name, f


def send_to_sign(step_id):
    """Make the document for a signature step and send it with EasySign. Tried again by the clock when it fails."""
    from django.core.cache import cache

    from apps.easysign import service

    from . import engine
    if not cache.add(f"flows:sign:{step_id}", 1, 240):
        return None
    try:
        s = Step.objects.select_related("case", "case__flow", "case__flow__owner", "case__version").get(pk=step_id)
        if s.state != "open" or s.envelope_id:
            return s.envelope
        case, node = s.case, engine.node(s.case, s)
        try:
            env = _send(s, case, node, service)
        except Exception as e:                           # noqa: BLE001 — a damaged PDF, a drive that is away, EasySign's own words
            log.warning("flows: document for %s: %s", step_id, e)
            Step.objects.filter(pk=s.pk).update(tries=s.tries + 1, note=f"The document could not be made: {e}"[:500])
            if s.tries + 1 >= 5:
                with engine._locked(case.pk) as c:
                    c.steps.filter(pk=s.pk).update(state="skipped", ended=timezone.now())
                    engine.stuck(c, f"{s.title}: the document to sign could not be made: {e}", s.node)
                    c.save()
            return None
        Step.objects.filter(pk=s.pk).update(envelope=env, note="")
        engine.event(case, "sent", f"{s.title}: the document is with EasySign ({env.ref})", s.node)
        return env
    finally:
        cache.delete(f"flows:sign:{step_id}")


def _send(s, case, node, service):
    who = signers(s, node)
    if not who:
        raise ValueError("there is nobody to sign it")
    data, name, _src = document(case, node)
    boxes = node["cfg"]["boxes"] if node["cfg"]["doc"] != "request" else []
    data = write_on(data, boxes, case)
    pages = len(service.pdf.inspect(data)["pages"])
    fields = [{"signer": str(i), "kind": b["kind"], "page": min(b["page"], pages), **{k: b[k] for k in "xywh"}, "required": True} for b in boxes if b["kind"] != "data" for i, p in enumerate(who) if b["who"] == p["who"]]
    # two people in one seat do not sign on top of each other: the first has the place, the others the page at the end
    seen, keep = {}, []
    for f in fields:
        at = (f["page"], round(f["x"], 3), round(f["y"], 3))
        if seen.setdefault(at, f["signer"]) == f["signer"]:
            keep.append(f)
    fields = keep
    left = [i for i in range(len(who)) if not any(f["signer"] == str(i) and f["kind"] == "signature" for f in fields)]
    if left:
        extra, places = sign_page(case.title, [who[i]["name"] for i in left])
        data, n = _join(data, extra)
        fields = [f for f in fields if int(f["signer"]) not in left]
        for i, bs in zip(left, places):
            fields += [{**b, "signer": str(i), "page": n + 1 + b["page"], "required": True} for b in bs]
    env = service._new(case.flow.owner, data, name if name.lower().endswith(".pdf") else name.rsplit(".", 1)[0] + ".pdf", source=None)
    try:
        say = graph_say(node, case)
        service.prepare(env, {"title": f"{node['title']}: {case.title}"[:200], "message": say, "order": node["cfg"]["order"], "fields": fields,
                              "signers": [{"key": str(i), "name": p["name"], "email": p["email"], "user": p["user"]} for i, p in enumerate(who)]})
        service.send(env, case.base or "http://localhost", case.flow.owner)
    except Exception:
        service.drop(env)
        raise
    return env


def graph_say(node, case):
    from .engine import fill
    return fill(node["cfg"].get("say") or "", case)


__all__ = ["record", "send_to_sign", "sign_page", "as_pdf"]
