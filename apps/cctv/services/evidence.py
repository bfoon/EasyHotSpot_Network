"""Evidence: cases, exhibits, the chain of custody, the report and the package.

An **exhibit** is made from the original recordings — never changes them:
  * the originals between the chosen times are checked first (hash chain + file hashes) and listed with their
    hashes, so anyone can see the exhibit comes from untouched recordings;
  * edits are applied to a copy only: digital zoom, brightness / contrast / colour / sharpen / denoise, blurred,
    pixelated or blacked-out areas (faces, number plates, bystanders) that can follow someone with keyframes, notes
    and highlight boxes shown at chosen moments, and the date and time, camera and case number burned in;
  * the result gets its own SHA-256.
The **chain of custody** records who made, viewed, downloaded or verified what, each line hash-linked to the one
before it.  The **report** (PDF) and the **package** (ZIP: report, exhibits, optional originals, manifest,
SHA256SUMS, how to verify, and an offline player page) are made on request."""
import datetime
import hashlib
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from django.db.models import Max
from django.utils import timezone

from .. import integrity, storage
from ..nvr import ffmpeg as ff

log = logging.getLogger("ehs.cctv")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


class EvidenceError(RuntimeError):
    pass


# ------------------------------------------------------------------ custody
def custody(case, who, action, detail="", ip="", exhibit=None):
    from ..models import Custody
    last = Custody.objects.filter(case=case).order_by("-at", "-id").first()
    prev = last.hash if last else hashlib.sha256(f"case:{case.pk}:{case.number}".encode()).hexdigest()
    at = timezone.now()
    who = str(who or "system")[:120]
    h = hashlib.sha256(f"{prev}|{at.isoformat()}|{who}|{action}|{detail}|{exhibit.pk if exhibit else ''}".encode()).hexdigest()
    row = Custody.objects.create(case=case, exhibit=exhibit, at=at, who=who, action=action[:40], detail=detail[:500],
                                 ip=(ip or "")[:45], prev=prev, hash=h)
    type(case).objects.filter(pk=case.pk).update(custody_head=h)
    case.custody_head = h
    return row


def custody_verify(case):
    rows = list(case.custody.all().order_by("at", "id"))
    prev = hashlib.sha256(f"case:{case.pk}:{case.number}".encode()).hexdigest()
    bad = []
    for r in rows:
        h = hashlib.sha256(f"{prev}|{r.at.isoformat()}|{r.who}|{r.action}|{r.detail}|{r.exhibit_id or ''}".encode()).hexdigest()
        if r.prev != prev or r.hash != h:
            bad.append(r.id)
        prev = r.hash
    return {"ok": not bad and (not rows or rows[-1].hash == case.custody_head), "lines": len(rows), "bad": bad}


# ------------------------------------------------------------------ helpers
def sha256_file(p):
    return integrity.file_sha256(p)


def _txt(s):
    """Text safe inside an ffmpeg drawtext option."""
    s = re.sub(r"[\\'%\n\r]", "", str(s or ""))
    return s.replace(":", "\\:").replace(",", "\\,")[:120]


def export_dir(case):
    st = storage.default_storage()
    d = st.root / "exports" / case.number
    d.mkdir(parents=True, exist_ok=True)
    return d


def sources_for(cam, start, end):
    from ..models import Recording
    return list(Recording.objects.filter(camera=cam, deleted_at=None, end__gt=start, start__lt=end)
                .select_related("storage").order_by("start"))


def _boxes_over_time(r, step=0.5):
    """A redaction with keyframes → still boxes, one per half second (ffmpeg cannot move a blur by itself)."""
    keys = sorted(r.get("keys") or [], key=lambda k: k["t"])
    if len(keys) < 2:
        k = keys[0] if keys else r
        return [(k["x"], k["y"], k["w"], k["h"], float(r.get("from", 0)), float(r.get("to", 1e9)))]
    out = []
    for a, b in zip(keys, keys[1:]):
        t = a["t"]
        while t < b["t"]:
            f = (t - a["t"]) / max(1e-6, b["t"] - a["t"])
            out.append(tuple(a[k] + (b[k] - a[k]) * f for k in ("x", "y", "w", "h")) + (t, min(b["t"], t + step)))
            t += step
    return out


def filtergraph(edits, W, H, start_epoch, case_no="", label="", exhibit_no=None):
    """The ffmpeg filter graph of an exhibit's edits ([0:v] → [vout])."""
    chains, cur, n = [], "[0:v]", 0

    def nxt():
        nonlocal n
        n += 1
        return f"[v{n}]"
    # redactions work on the original picture (before any zoom)
    for r in edits.get("redact") or []:
        style = r.get("style", "blur")
        for (x, y, w, h, t0, t1) in _boxes_over_time(r):
            px, py = max(0, int(x * W)) // 2 * 2, max(0, int(y * H)) // 2 * 2
            pw, ph = max(8, int(w * W)) // 2 * 2, max(8, int(h * H)) // 2 * 2
            pw, ph = min(pw, W - px), min(ph, H - py)
            if pw < 4 or ph < 4:
                continue
            en = f"enable='between(t,{t0:.2f},{t1:.2f})'"
            if style == "black":
                o = nxt()
                chains.append(f"{cur}drawbox=x={px}:y={py}:w={pw}:h={ph}:color=black:t=fill:{en}{o}")
            else:
                a, b, bb, o = nxt(), nxt(), nxt(), nxt()
                eff = (f"boxblur={max(4, min(pw, ph) // 6)}:3" if style == "blur"
                       else f"scale={max(2, pw // 14)}:{max(2, ph // 14)},scale={pw}:{ph}:flags=neighbor")
                chains.append(f"{cur}split=2{a}{b}")
                chains.append(f"{b}crop={pw}:{ph}:{px}:{py},{eff}{bb}")
                chains.append(f"{a}{bb}overlay={px}:{py}:{en}{o}")
            cur = o
    f = []
    z = edits.get("zoom")
    if z and z.get("w", 1) < 0.999:
        zw, zh = max(16, int(z["w"] * W)) // 2 * 2, max(16, int(z["h"] * H)) // 2 * 2
        f.append(f"crop={zw}:{zh}:{int(z['x'] * W)}:{int(z['y'] * H)}")
        f.append(f"scale={W}:-2:flags=lanczos")
    e = edits.get("enhance") or {}
    if any(e.get(k) not in (None, 0, 1, "") for k in ("brightness", "contrast", "saturation", "gamma")):
        f.append(f"eq=brightness={float(e.get('brightness') or 0):.2f}:contrast={float(e.get('contrast') or 1):.2f}"
                 f":saturation={float(e.get('saturation') or 1):.2f}:gamma={float(e.get('gamma') or 1):.2f}")
    if e.get("denoise"):
        f.append("hqdn3d=4:3:6:4")
    if e.get("sharpen"):
        f.append(f"unsharp=5:5:{min(2.5, float(e['sharpen'])):.2f}")
    if e.get("gray"):
        f.append("hue=s=0")
    font = f"fontfile={FONT}:" if os.path.exists(FONT) else ""
    fontb = f"fontfile={FONT_B}:" if os.path.exists(FONT_B) else font
    for nt in edits.get("notes") or []:
        x, y = float(nt.get("x", 0.05)), float(nt.get("y", 0.1))
        en = f"enable='between(t,{float(nt.get('from', 0)):.2f},{float(nt.get('to', 1e9)):.2f})'"
        if nt.get("box"):
            bx = nt["box"]
            f.append(f"drawbox=x=iw*{bx['x']:.4f}:y=ih*{bx['y']:.4f}:w=iw*{bx['w']:.4f}:h=ih*{bx['h']:.4f}"
                     f":color=0xFFC400:t=4:{en}")
        if nt.get("text"):
            f.append(f"drawtext={fontb}text='{_txt(nt['text'])}':x=w*{x:.3f}:y=h*{y:.3f}:fontsize=h/24:"
                     f"fontcolor=0xFFC400:box=1:boxcolor=black@0.6:boxborderw=8:{en}")
    if edits.get("stamp", True):
        f.append(f"drawtext={font}text='%{{pts\\:localtime\\:{int(start_epoch)}\\:%F %T}}':x=w-tw-14:y=h-th-14:"
                 "fontsize=h/26:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=8")
    head = " · ".join(x for x in (case_no, f"Exhibit {exhibit_no}" if exhibit_no else "", label) if x)
    if head and edits.get("watermark", True):
        f.append(f"drawtext={font}text='{_txt(head)}':x=14:y=14:fontsize=h/30:fontcolor=white:box=1:"
                 "boxcolor=black@0.55:boxborderw=8")
    if f:
        o = "[vout]"
        chains.append(f"{cur}{','.join(f)}{o}")
    else:
        chains.append(f"{cur}null[vout]")
    return ";\n".join(chains)


# ------------------------------------------------------------------ making exhibits
def render(exhibit_id):
    from ..models import Exhibit
    ex = Exhibit.objects.select_related("case", "camera").get(pk=exhibit_id)
    ex.status, ex.progress, ex.error = "rendering", 1, ""
    ex.save(update_fields=["status", "progress", "error", "updated"])
    try:
        _render(ex)
        ex.status, ex.progress = "ready", 100
        ex.save(update_fields=["status", "progress", "file", "size", "sha256", "sources", "integrity", "updated"])
        custody(ex.case, "system", "exhibit made", f"#{ex.no} {ex.title} — SHA-256 {ex.sha256}", exhibit=ex)
    except Exception as e:
        log.exception("exhibit %s", exhibit_id)
        Exhibit.objects.filter(pk=ex.pk).update(status="failed", error=str(e)[:500])


def _render(ex):
    cam = ex.camera
    if cam is None:
        raise EvidenceError("the camera was removed")
    segs = sources_for(cam, ex.start, ex.end)
    if not segs:
        raise EvidenceError("there are no recordings of this camera at that time")
    ex.integrity = integrity.verify(cam, ex.start, ex.end, files=True)
    ex.sources = [{"id": r.id, "start": r.start.isoformat(), "end": r.end.isoformat(), "size": r.size,
                   "sha256": r.sha256, "chain": r.chain, "file": f"{cam.slug}/{Path(r.path).name}"} for r in segs]
    out_dir = export_dir(ex.case)
    W, H = segs[0].width or 1280, segs[0].height or 720
    from .privacy import redactions
    priv = redactions(cam)
    if priv and ex.kind != "original":                     # privacy areas are always hidden in exhibits
        ex.edits = dict(ex.edits or {}, redact=[r for r in (ex.edits or {}).get("redact") or [] if not r.get("privacy")] + priv)
    if ex.kind == "original":
        zp = out_dir / f"exhibit-{ex.no:02d}-originals.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
            for r in segs:
                z.write(r.file(), f"{cam.slug}/{Path(r.path).name}")
            z.writestr("SHA256SUMS.txt", "".join(f"{s['sha256']}  {s['file']}\n" for s in ex.sources))
        out = zp
    elif ex.kind == "snapshot":
        t = ex.start
        seg = next((r for r in segs if r.start <= t < r.end), segs[0])
        offset = max(0.0, (t - seg.start).total_seconds())
        fg = filtergraph(ex.edits or {}, W, H, t.timestamp(), ex.case.number, cam.name, ex.no)
        out = out_dir / f"exhibit-{ex.no:02d}.png"
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fgf:
            fgf.write(fg)
        try:
            _run([ff.ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{offset:.3f}", "-i",
                  str(seg.file()), "-filter_complex_script", fgf.name, "-map", "[vout]", "-frames:v", "1", str(out)],
                 timeout=120)
        finally:
            os.unlink(fgf.name)
    else:
        lst = out_dir / f".exhibit-{ex.no:02d}.concat"
        lines = ["ffconcat version 1.0"]
        for i, r in enumerate(segs):
            lines.append(f"file '{str(r.file()).replace(chr(39), '')}'")
            if i == 0 and ex.start > r.start:
                lines.append(f"inpoint {(ex.start - r.start).total_seconds():.3f}")
            if i == len(segs) - 1 and ex.end < r.end:
                lines.append(f"outpoint {(ex.end - r.start).total_seconds():.3f}")
        lst.write_text("\n".join(lines) + "\n")
        begin = max(ex.start, segs[0].start)
        fg = filtergraph(ex.edits or {}, W, H, begin.timestamp(), ex.case.number, cam.name, ex.no)
        fgp = out_dir / f".exhibit-{ex.no:02d}.filters"
        fgp.write_text(fg)
        out = out_dir / f"exhibit-{ex.no:02d}.mp4"
        audio = (ex.edits or {}).get("audio", True) and any(r.has_audio for r in segs)
        cmd = [ff.ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0",
               "-i", str(lst), "-filter_complex_script", str(fgp), "-map", "[vout]"]
        cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "96k"] if audio else ["-an"]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                "-metadata", f"title={ex.case.number} exhibit {ex.no}: {ex.title}"[:200],
                "-metadata", f"comment=EasyHotSpot CCTV {cam.name} {ex.start.isoformat()} to {ex.end.isoformat()}",
                str(out)]
        try:
            _run(cmd, timeout=3600)
        finally:
            for p in (lst, fgp):
                p.unlink(missing_ok=True)
    ex.file = str(out.relative_to(storage.default_storage().root))
    ex.size = out.stat().st_size
    ex.sha256 = sha256_file(out)


def _run(cmd, timeout):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise EvidenceError((p.stderr or "ffmpeg failed").strip().splitlines()[-1][:300])


def exhibit_path(ex):
    if not ex.file:
        return None
    p = storage.default_storage().root / ex.file
    return p if p.exists() else None


def new_exhibit(case, kind, camera, start, end, title="", edits=None, notes="", user=None):
    from ..models import Exhibit
    if end <= start and kind != "snapshot":
        raise EvidenceError("the end must be after the start")
    if kind != "snapshot" and (end - start).total_seconds() > 6 * 3600:
        raise EvidenceError("an exhibit can be at most 6 hours long — make several")
    no = (case.exhibits.aggregate(m=Max("no"))["m"] or 0) + 1
    ex = Exhibit.objects.create(case=case, no=no, kind=kind, camera=camera, camera_name=camera.name, start=start,
                                end=end if kind != "snapshot" else start, title=(title or f"{camera.name}")[:160],
                                edits=edits or {}, notes=notes, created_by=user)
    from ..models import Recording
    Recording.objects.filter(camera=camera, end__gt=start - datetime.timedelta(minutes=1),
                             start__lt=(end if kind != "snapshot" else start) + datetime.timedelta(minutes=1)).update(protected=True)
    custody(case, user or "system", "exhibit requested", f"#{no} {ex.title} {camera.name} {start.isoformat()} → "
                                                         f"{ex.end.isoformat()}", exhibit=ex)
    return ex


def release_case(case):
    """Recordings kept for a case go back to normal retention when no other open case needs them."""
    from ..models import Exhibit, Recording
    for ex in case.exhibits.all():
        others = Exhibit.objects.filter(camera=ex.camera, case__status__in=("open", "hold")).exclude(case=case) \
            .filter(start__lt=ex.end, end__gt=ex.start).exists()
        if not others:
            Recording.objects.filter(camera=ex.camera, end__gt=ex.start, start__lt=ex.end).update(protected=False)


# ------------------------------------------------------------------ report
def report_pdf(case, user=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

    from apps.core.models import ApplianceSettings

    from ..models import CctvSettings
    try:
        from apps.help.pdf import _fonts
        _fonts()
        from apps.help import pdf as hp
        base_font, bold_font = ("EHS-r", "EHS-b") if hp.UNICODE else ("Helvetica", "Helvetica-Bold")
    except Exception:
        base_font, bold_font = "Helvetica", "Helvetica-Bold"
    cfg, box = CctvSettings.get(), ApplianceSettings.get()
    ss = getSampleStyleSheet()
    P = ParagraphStyle("p", parent=ss["Normal"], fontName=base_font, fontSize=9.5, leading=13)
    S = ParagraphStyle("s", parent=P, fontSize=7.8, leading=10, textColor=colors.HexColor("#555555"))
    H1 = ParagraphStyle("h1", parent=P, fontName=bold_font, fontSize=18, leading=22, spaceAfter=6)
    H2 = ParagraphStyle("h2", parent=P, fontName=bold_font, fontSize=12.5, leading=16, spaceBefore=10, spaceAfter=4,
                        textColor=colors.HexColor("#0d1f17"))
    M = ParagraphStyle("m", parent=S, fontName="Courier", fontSize=7, leading=9)

    def esc(s):
        return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def lt(d):
        return timezone.localtime(d).strftime("%Y-%m-%d %H:%M:%S %Z") if d else "—"
    story = [Paragraph(esc(cfg.org_name or box.business_name or "EasyHotSpot"), S),
             Paragraph(f"CCTV evidence report — {esc(case.number)}", H1),
             Paragraph(esc(case.title), ParagraphStyle("t", parent=P, fontSize=12, leading=15)), Spacer(1, 6)]
    rows = [["Case", case.number], ["Status", case.get_status_display()], ["Incident time", lt(case.incident_at)],
            ["Location", case.location or "—"], ["Reference", case.reference or "—"],
            ["Requested by", case.requested_by or "—"], ["Opened", f"{lt(case.created)} by {case.created_by or '—'}"],
            ["Report made", f"{lt(timezone.now())} by {user or '—'} on {box.hostname}"]]
    t = Table([[Paragraph(esc(a), S), Paragraph(esc(b), P)] for a, b in rows], colWidths=[38 * mm, 132 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e6e2d8"))]))
    story += [t]
    if case.description:
        story += [Paragraph("Description", H2), Paragraph(esc(case.description).replace("\n", "<br/>"), P)]
    exs = list(case.exhibits.select_related("camera").order_by("no"))
    story += [Paragraph("Exhibits", H2)]
    data = [[Paragraph(f"<b>{h}</b>", S) for h in ("No.", "Exhibit", "Camera", "From — to", "SHA-256")]]
    for ex in exs:
        data.append([Paragraph(str(ex.no), P), Paragraph(f"{esc(ex.title)}<br/><font size=7>{ex.get_kind_display()} · "
                                                         f"{ex.get_status_display()}</font>", P),
                     Paragraph(esc(ex.camera_name), P), Paragraph(f"{lt(ex.start)}<br/>{lt(ex.end)}", S),
                     Paragraph(esc(ex.sha256 or "—"), M)])
    tb = Table(data, colWidths=[10 * mm, 48 * mm, 28 * mm, 38 * mm, 46 * mm], repeatRows=1)
    tb.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f5f3ee")),
                            ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e6e2d8"))]))
    story += [tb]
    for ex in exs:
        story += [PageBreak(), Paragraph(f"Exhibit {ex.no} — {esc(ex.title)}", H2)]
        cam = ex.camera
        info = (cam.info if cam else {}) or {}
        clock = ((cam.onvif or {}).get("clock") or {}) if cam else {}
        meta = [["Camera", f"{ex.camera_name}" + (f" · {cam.location}" if cam and cam.location else "")],
                ["Device", " ".join(x for x in (info.get("maker"), info.get("model"), info.get("firmware") and
                                                f"firmware {info.get('firmware')}", info.get("serial") and
                                                f"serial {info.get('serial')}") if x) or "—"],
                ["Camera clock", f"{clock.get('offset_s')} s from the box when added" if clock else "not known"],
                ["Period", f"{lt(ex.start)} → {lt(ex.end)}"], ["Kind", ex.get_kind_display()],
                ["File", f"{Path(ex.file).name if ex.file else '—'} · {ex.size:,} bytes"],
                ["SHA-256", ex.sha256 or "—"], ["Made by", f"{ex.created_by or '—'} on {lt(ex.created)}"]]
        tm = Table([[Paragraph(esc(a), S), Paragraph(esc(b), M if a == "SHA-256" else P)] for a, b in meta],
                   colWidths=[32 * mm, 138 * mm])
        tm.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e6e2d8"))]))
        story.append(tm)
        thumb = _thumb_for(ex)
        if thumb:
            story += [Spacer(1, 6), Image(io.BytesIO(thumb), width=150 * mm, height=150 * mm * 9 / 16, kind="proportional")]
        edits = ex.edits or {}
        ed = []
        if edits.get("zoom"):
            ed.append("digital zoom")
        if edits.get("enhance"):
            ed.append("picture enhanced (" + ", ".join(f"{k} {v}" for k, v in edits["enhance"].items() if v) + ")")
        if edits.get("redact"):
            ed.append(f"{len(edits['redact'])} area(s) hidden ({', '.join(sorted({r.get('style', 'blur') for r in edits['redact']}))})")
        if edits.get("notes"):
            ed.append(f"{len(edits['notes'])} note(s) / highlight(s)")
        story += [Paragraph("Changes made to this copy", H2),
                  Paragraph(esc("; ".join(ed) or "none — date and time and case number burned in") +
                            ". The original recordings are unchanged.", P)]
        ig = ex.integrity or {}
        verdict = ("<font color='#0b7a4b'><b>Verified</b></font> — every original file matches the hash recorded when "
                   "it was written, and the recordings link to each other without a break."
                   if ig.get("ok") else "<font color='#ce1126'><b>Problems found</b></font>: " +
                   esc("; ".join(f"{p['at']}: {p['what']}" for p in (ig.get("problems") or [])[:8])))
        story += [Paragraph("Integrity of the original recordings", H2), Paragraph(verdict, P),
                  Paragraph(f"{ig.get('checked', 0)} recording(s) checked, {ig.get('files_checked', 0)} file(s) "
                            f"re-hashed; gaps: {len(ig.get('gaps') or [])}.", S)]
        if ex.sources:
            src = [[Paragraph(f"<b>{h}</b>", S) for h in ("Original", "Start", "SHA-256")]]
            for s in ex.sources[:40]:
                src.append([Paragraph(esc(s["file"]), M), Paragraph(esc(s["start"][:19]), S), Paragraph(esc(s["sha256"]), M)])
            ts = Table(src, colWidths=[52 * mm, 32 * mm, 86 * mm], repeatRows=1)
            ts.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e6e2d8"))]))
            story += [Spacer(1, 4), ts]
            if len(ex.sources) > 40:
                story.append(Paragraph(f"… and {len(ex.sources) - 40} more (all in manifest.json of the package).", S))
        if ex.notes:
            story += [Paragraph("Notes", H2), Paragraph(esc(ex.notes).replace("\n", "<br/>"), P)]
    story += [PageBreak(), Paragraph("Chain of custody", H2)]
    cv = custody_verify(case)
    story.append(Paragraph(("Each line is linked to the one before it by a SHA-256 hash: "
                            + ("<font color='#0b7a4b'><b>the log is complete and unchanged</b></font>." if cv["ok"]
                               else "<font color='#ce1126'><b>the log was altered</b></font>.")), P))
    cr = [[Paragraph(f"<b>{h}</b>", S) for h in ("When", "Who", "What", "Hash")]]
    for c in case.custody.all().order_by("at", "id"):
        cr.append([Paragraph(lt(c.at), S), Paragraph(esc(c.who), S),
                   Paragraph(esc(f"{c.action}: {c.detail}"[:240]), S), Paragraph(esc(c.hash[:16] + "…"), M)])
    tc = Table(cr, colWidths=[34 * mm, 28 * mm, 82 * mm, 26 * mm], repeatRows=1)
    tc.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e6e2d8"))]))
    story += [tc, Spacer(1, 10), Paragraph("How to check the files", H2),
              Paragraph("Compute the SHA-256 of an exhibit file (Windows: <font name='Courier'>certutil -hashfile FILE "
                        "SHA256</font>; macOS / Linux: <font name='Courier'>shasum -a 256 FILE</font>) and compare it "
                        "with the value in this report. The package's SHA256SUMS.txt lists every file.", P)]
    if cfg.evidence_note:
        story += [Spacer(1, 10), Paragraph(esc(cfg.evidence_note).replace("\n", "<br/>"), P)]
    buf = io.BytesIO()

    def foot(c, d):
        c.saveState()
        c.setFont(base_font, 7)
        c.setFillColor(colors.HexColor("#6b6f68"))
        c.drawString(15 * mm, 10 * mm, f"{case.number} · CCTV evidence report · page {d.page}")
        c.drawRightString(195 * mm, 10 * mm, f"custody {case.custody_head[:16]}…" if case.custody_head else "")
        c.restoreState()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                            bottomMargin=16 * mm, title=f"{case.number} evidence report", author=str(user or ""))
    doc.build(story, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()


def _thumb_for(ex):
    p = exhibit_path(ex)
    try:
        if p and p.suffix == ".png":
            from PIL import Image
            im = Image.open(p).convert("RGB")
            im.thumbnail((1280, 720))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=80)
            return b.getvalue()
        if p and p.suffix == ".mp4":
            return ff.thumb_at(p, min(2.0, (ex.end - ex.start).total_seconds() / 2), width=960)
    except Exception:
        return None
    return None


# ------------------------------------------------------------------ package
PLAYER = """<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title>
<style>body{{font:15px system-ui,sans-serif;margin:24px;background:#f5f3ee;color:#1b1f1c}}h1{{font-size:22px}}
.ex{{background:#fff;border:1px solid #e6e2d8;border-radius:14px;padding:16px;margin:16px 0}}video,img{{max-width:100%;border-radius:8px;background:#000}}
code{{font-size:12px;word-break:break-all;background:#f1efe9;padding:2px 4px;border-radius:4px}}</style>
<h1>{title}</h1><p>Opened offline from the evidence package. Compare each SHA-256 with the report before relying on a file.</p>
{items}</html>"""


def package(case, include_originals=False, user=""):
    """The whole case in one ZIP: report, exhibits, (originals), manifest, SHA256SUMS, how to verify, player."""
    exs = list(case.exhibits.filter(status="ready").select_related("camera").order_by("no"))
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=str(export_dir(case)))
    sums, manifest = [], {"case": case.number, "title": case.title, "made": timezone.now().isoformat(),
                          "made_by": str(user), "custody_head": case.custody_head, "exhibits": []}
    items = []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        pdf = report_pdf(case, user)
        z.writestr("report.pdf", pdf)
        sums.append((hashlib.sha256(pdf).hexdigest(), "report.pdf"))
        for ex in exs:
            p = exhibit_path(ex)
            if not p:
                continue
            name = f"exhibits/{p.name}"
            z.write(p, name, compress_type=zipfile.ZIP_STORED)
            sums.append((ex.sha256, name))
            entry = {"no": ex.no, "title": ex.title, "kind": ex.kind, "camera": ex.camera_name, "start": ex.start.isoformat(),
                     "end": ex.end.isoformat(), "file": name, "sha256": ex.sha256, "edits": ex.edits,
                     "integrity": {k: ex.integrity.get(k) for k in ("ok", "checked", "files_checked", "problems", "gaps")},
                     "originals": ex.sources}
            manifest["exhibits"].append(entry)
            tag = (f'<video src="{name}" controls preload="metadata"></video>' if p.suffix == ".mp4"
                   else f'<img src="{name}">' if p.suffix == ".png" else f'<a href="{name}">{p.name}</a>')
            items.append(f'<div class="ex"><h2>Exhibit {ex.no}: {_h(ex.title)}</h2><p>{_h(ex.camera_name)} · '
                         f'{timezone.localtime(ex.start):%Y-%m-%d %H:%M:%S} → {timezone.localtime(ex.end):%H:%M:%S}</p>'
                         f'{tag}<p>SHA-256 <code>{ex.sha256}</code></p></div>')
            if include_originals and ex.kind != "original":
                for s in ex.sources:
                    r = next((r for r in sources_for(ex.camera, ex.start, ex.end) if r.id == s["id"]), None) if ex.camera else None
                    if r and r.file() and r.file().exists():
                        on = f"originals/{s['file']}"
                        if on not in z.namelist():
                            z.write(r.file(), on, compress_type=zipfile.ZIP_STORED)
                            sums.append((s["sha256"], on))
        z.writestr("manifest.json", json.dumps(manifest, indent=1, default=str))
        z.writestr("SHA256SUMS.txt", "".join(f"{h}  {n}\n" for h, n in sums))
        z.writestr("HOW-TO-VERIFY.txt",
                   f"Evidence package {case.number}\n\nEvery file in this package is listed with its SHA-256 in "
                   "SHA256SUMS.txt (the exhibits also in report.pdf and manifest.json).\n\n"
                   "Linux / macOS:   cd into this folder, then  sha256sum -c SHA256SUMS.txt   (or shasum -a 256 -c)\n"
                   "Windows:         certutil -hashfile exhibits\\exhibit-01.mp4 SHA256\n\n"
                   "The originals' hashes were recorded by the recorder at the moment each file was written and are "
                   "hash-chained to each other; the report states the result of checking that chain when each "
                   "exhibit was made.\n")
        z.writestr("player.html", PLAYER.format(title=_h(f"{case.number} — {case.title}"), items="".join(items)))
    final = export_dir(case) / f"{case.number}-evidence-{timezone.localtime():%Y%m%d-%H%M%S}.zip"
    os.replace(tmp.name, final)
    return final


def _h(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
