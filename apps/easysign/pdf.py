"""EasySign PDFs: reading what comes in, and making the signed copy.

The signed copy is the original with
  * what each person filled in, where the sender put it (signatures in an "EasySigned by" frame that carries the
    short id of their ledger entry),
  * a thin line at the foot of every page: the envelope's ref, the original's fingerprint, page n of N,
  * a certificate page: who signed, when, from where, how, the events, the ledger block that seals them, a QR code
    to check it,
  * and a digital signature over the whole file (adbe.pkcs7.detached, the box's own certificate). PDF readers show it:
    change one byte, and they say the document was altered after it was signed.
"""
import base64
import datetime
import hashlib
import io
import os
import re
from pathlib import Path

from django.conf import settings

MAX_BYTES = 40 * 1024 * 1024
MAX_PAGES = 300
SIG_SPACE = 8192                 # bytes kept for the signature (CMS) inside the file
BYTE_RANGE_MARK = [1234567890] * 4


class PdfProblem(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


# ─────────────────────────── what comes in ───────────────────────────
def inspect(data):
    """→ {"pages": [[w, h], …]} as the page is shown (rotation applied), or PdfProblem."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    if len(data) > MAX_BYTES:
        raise PdfProblem(f"That PDF is larger than {MAX_BYTES // 1024 // 1024} MB.")
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise PdfProblem("That is not a PDF.")
    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            if not r.decrypt(""):
                raise PdfProblem("That PDF is locked with a password. Open it, save it without the password, and try "
                                 "again.")
        n = len(r.pages)
        if not n:
            raise PdfProblem("That PDF has no pages.")
        if n > MAX_PAGES:
            raise PdfProblem(f"That PDF has {n} pages; EasySign takes up to {MAX_PAGES}.")
        pages = []
        for p in r.pages:
            b = p.cropbox
            w, h = float(b.width), float(b.height)
            if (p.rotation or 0) % 180:
                w, h = h, w
            pages.append([round(w, 2), round(h, 2)])
        return {"pages": pages}
    except PdfProblem:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise PdfProblem(f"That PDF could not be read ({e}).")


# ─────────────────────────── fonts, images ───────────────────────────
FONT, BOLD, MONO = "Helvetica", "Helvetica-Bold", "Courier"
_fonts = None


def fonts():
    """DejaVu when the box has it (every alphabet), else the PDF's own Helvetica."""
    global _fonts, FONT, BOLD, MONO
    if _fonts is None:
        _fonts = False
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            d = Path("/usr/share/fonts/truetype/dejavu")
            if (d / "DejaVuSans.ttf").exists():
                pdfmetrics.registerFont(TTFont("ES-Sans", str(d / "DejaVuSans.ttf")))
                pdfmetrics.registerFont(TTFont("ES-Bold", str(d / "DejaVuSans-Bold.ttf")))
                pdfmetrics.registerFont(TTFont("ES-Mono", str(d / "DejaVuSansMono.ttf")))
                FONT, BOLD, MONO = "ES-Sans", "ES-Bold", "ES-Mono"
                _fonts = True
        except Exception:                                # noqa: BLE001 — fall back to Helvetica
            pass
    return FONT, BOLD, MONO


def png_of(data_url):
    """data:image/png;base64,… → PNG bytes (checked, at most 1200×600), or None."""
    m = re.match(r"^data:image/png;base64,([A-Za-z0-9+/=\s]+)$", data_url or "")
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except ValueError:
        return None
    if len(raw) > 600 * 1024 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        if im.width < 4 or im.height < 4:
            return None
        im = im.convert("RGBA")
        im.thumbnail((1200, 600))
        box = im.getchannel("A").getbbox()               # trim the empty space around the ink
        if not box:
            return None
        im = im.crop(box)
        out = io.BytesIO()
        im.save(out, "PNG")
        return out.getvalue()
    except Exception:                                    # noqa: BLE001 — not an image we can use
        return None


def clean_data_url(data_url):
    png = png_of(data_url)
    return ("data:image/png;base64," + base64.b64encode(png).decode()) if png else ""


def _img(png):
    from reportlab.lib.utils import ImageReader
    return ImageReader(io.BytesIO(png))


def _fit(iw, ih, w, h):
    s = min(w / iw, h / ih)
    return iw * s, ih * s


def _hex(color):
    from reportlab.lib.colors import HexColor
    return HexColor(color)


def when(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%d %b %Y, %H:%M:%S UTC") if dt else "—"


def day(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%d %b %Y") if dt else ""


def device(ua):
    """A few words for a browser's user agent: "Chrome on Android"."""
    ua = ua or ""
    os_ = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                ("Mac OS", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if k in ua), "")
    br = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                               ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "")
    return " on ".join(x for x in (br, os_) if x) or (ua[:40] if ua else "—")


# ─────────────────────────── the signed copy ───────────────────────────
def _overlay(page_w, page_h, ox, oy, items, footer, line=0):
    """One transparent page drawn over an original page: the fields and the footer. (ox, oy) is the page's
    lower-left corner, (page_w, page_h) its visible size; line > 0 lifts the footer above an earlier EasySign's."""
    from reportlab.pdfgen import canvas
    F, B, M = fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(ox + page_w, oy + page_h))
    for it in items:
        x, w, h = ox + it["x"] * page_w, it["w"] * page_w, it["h"] * page_h
        y = oy + page_h - it["y"] * page_h - h                  # its lower-left corner
        color = _hex(it["color"])
        if it["kind"] in ("signature", "initials") and it.get("png"):
            png = it["png"]
            if it["kind"] == "signature":
                c.setStrokeColor(color)
                c.setLineWidth(0.9)
                r = min(6, h * 0.25)
                c.line(x, y + r, x, y + h - r)                  # a bracket: ⌈ the ink ⌋
                c.arc(x, y + h - 2 * r, x + 2 * r, y + h, 90, 90)
                c.arc(x, y, x + 2 * r, y + 2 * r, 180, 90)
                c.line(x + r, y + h, x + min(w * 0.35, 60), y + h)
                c.line(x + r, y, x + min(w * 0.35, 60), y)
                cap = max(4.2, min(6.0, h * 0.13))
                c.setFillColor(color)
                c.setFont(F, cap)
                c.drawString(x + r + 2, y + h - cap - 1, "EasySigned by")
                c.setFont(M, cap * 0.95)
                c.drawString(x + r + 2, y + 1.6, it.get("tag", ""))
                ix, iy, iw, ih = x + r + 2, y + cap + 3, w - r - 4, h - 2 * cap - 6
            else:
                ix, iy, iw, ih = x + 1, y + 1, w - 2, h - 2
            im = _img(png)
            pw, ph = im.getSize()
            dw, dh = _fit(pw, ph, max(iw, 4), max(ih, 4))
            c.drawImage(im, ix + (iw - dw) / 2, iy + (ih - dh) / 2, dw, dh, mask="auto")
        elif it["kind"] == "check":
            if it.get("value"):
                c.setFillColor(_hex("#111827"))
                size = min(w, h) * 0.9
                c.setFont("ZapfDingbats", size)
                c.drawCentredString(x + w / 2, y + (h - size * 0.7) / 2, "4")
        elif it.get("value"):
            text = str(it["value"])
            size = max(5, min(h * 0.62, 12))
            while size > 5 and c.stringWidth(text, F, size) > w - 2:
                size -= 0.5
            c.setFillColor(_hex("#111827"))
            c.setFont(F, size)
            c.drawString(x + 1, y + (h - size) / 2 + size * 0.18, text)
    c.setFillColor(_hex("#9ca3af"))
    c.setFont(F, 5.6)
    c.drawString(ox + 14, oy + 7 + 8 * line, footer)
    c.showPage()
    c.save()
    return buf.getvalue()


def _cert_pages(info, size):
    """The certificate of completion, as PDF bytes (one page or more)."""
    import qrcode
    from reportlab.lib.colors import HexColor, white
    from reportlab.pdfgen import canvas
    F, B, M = fonts()
    W, H = size
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size)
    c.setTitle(f"EasySign certificate {info['ref']}")
    ink, soft, line, brand = HexColor("#111827"), HexColor("#6b7280"), HexColor("#e5e7eb"), HexColor("#0f766e")
    L, R = 40, W - 40
    page = [1]

    def band(first):
        c.setFillColor(HexColor("#0f172a"))
        c.rect(0, H - (92 if first else 46), W, 92 if first else 46, stroke=0, fill=1)
        c.setFillColor(HexColor("#2dd4bf"))
        c.rect(0, H - (92 if first else 46), W, 3, stroke=0, fill=1)
        c.setFillColor(white)
        if first:
            c.setFont(B, 20)
            c.drawString(L, H - 44, "EasySign")
            c.setFont(F, 11)
            c.setFillColor(HexColor("#cbd5e1"))
            c.drawString(L, H - 64, "Certificate of completion")
            c.setFont(M, 13)
            c.setFillColor(white)
            c.drawRightString(R, H - 44, info["ref"])
            c.setFont(F, 8.5)
            c.setFillColor(HexColor("#cbd5e1"))
            c.drawRightString(R, H - 62, f"Completed {info['completed']}")
            return H - 120
        c.setFont(B, 12)
        c.drawString(L, H - 29, f"EasySign · {info['ref']}")
        c.setFont(F, 8.5)
        c.drawRightString(R, H - 29, "Certificate of completion (continued)")
        return H - 70

    def foot():
        c.setFont(F, 6.8)
        c.setFillColor(soft)
        c.drawString(L, 26, f"{info['ref']} · certificate page {page[0]}")
        c.drawRightString(R, 26, f"Sealed by {info['box']} · EasySign on EasyHotSpot")

    y = band(True)

    def need(h):
        nonlocal y
        if y - h < 60:
            foot()
            c.showPage()
            page[0] += 1
            y = band(False)

    def label_value(lbl, val, x, w, mono=False, size=9.5):
        c.setFont(F, 7.2)
        c.setFillColor(soft)
        c.drawString(x, y, lbl.upper())
        c.setFont(M if mono else F, size)
        c.setFillColor(ink)
        c.drawString(x, y - 13, _clip(c, str(val), M if mono else F, size, w))

    def section(title):
        nonlocal y
        need(40)
        c.setFont(B, 10.5)
        c.setFillColor(brand)
        c.drawString(L, y, title)
        c.setStrokeColor(line)
        c.setLineWidth(0.8)
        c.line(L, y - 5, R, y - 5)
        y -= 22

    # the document
    section("The document")
    col = (R - L) / 2
    label_value("Title", info["title"], L, col * 2 - 10, size=11)
    y -= 32
    label_value("File", info["file"], L, col - 10)
    label_value("Pages", f"{info['pages']} (+ this certificate)", L + col, col - 10)
    y -= 32
    label_value("Sent by", info["sender"], L, col - 10)
    label_value("Sent", info["sent"], L + col, col - 10)
    y -= 32
    label_value("Fingerprint of the original (SHA-256)", info["original_sha"], L, R - L, mono=True, size=8.4)
    y -= 36
    if info.get("earlier"):
        n = info["earlier"]
        c.setFont(F, 7.6)
        c.setFillColor(soft)
        for ln in _para(c, f"The original carried {n} digital signature{'s' if n > 1 else ''} of its own. "
                           f"{'They vouch' if n > 1 else 'It vouches'} for the original — the file with the fingerprint "
                           "above — which is kept unchanged; this signed copy does not repeat them.", F, 7.6, R - L):
            c.drawString(L, y + 8, ln)
            y -= 10
        y -= 8

    # who signed
    section(f"Signed by {len(info['signers'])} {'person' if len(info['signers']) == 1 else 'people'}")
    for s in info["signers"]:
        need(96)
        top = y + 8
        c.setFillColor(HexColor("#f9fafb"))
        c.setStrokeColor(line)
        c.roundRect(L, top - 88, R - L, 88, 6, stroke=1, fill=1)
        c.setFillColor(HexColor(s["color"]))
        c.rect(L, top - 88, 4, 88, stroke=0, fill=1)
        c.setFillColor(ink)
        c.setFont(B, 11)
        c.drawString(L + 16, top - 20, _clip(c, s["name"], B, 11, 220))
        c.setFont(F, 8.2)
        c.setFillColor(soft)
        c.drawString(L + 16, top - 33, _clip(c, s["contact"] or "—", F, 8.2, 220))
        rows = [("Signed", s["signed"]), ("Opened", s["viewed"]), ("From", f"{s['ip'] or '—'} · {s['device']}"),
                ("Ledger entry", s["entry"])]
        yy = top - 48
        for k, v in rows:
            c.setFont(F, 7.2)
            c.setFillColor(soft)
            c.drawString(L + 16, yy, k)
            c.setFont(M if k == "Ledger entry" else F, 7.6)
            c.setFillColor(ink)
            c.drawString(L + 70, yy, _clip(c, v, M if k == "Ledger entry" else F, 7.6, 190))
            yy -= 11
        bx, bw = L + 290, R - L - 300
        c.setStrokeColor(HexColor(s["color"]))
        c.setLineWidth(0.8)
        c.line(bx, top - 70, bx + bw, top - 70)
        if s.get("png"):
            im = _img(s["png"])
            pw, ph = im.getSize()
            dw, dh = _fit(pw, ph, bw - 10, 50)
            c.drawImage(im, bx + 5, top - 68, dw, dh, mask="auto")
        c.setFont(F, 6.8)
        c.setFillColor(soft)
        c.drawString(bx, top - 80, f"{'Drawn' if s['how'] == 'drawn' else 'Typed'} signature · "
                                   f"SHA-256 {s['sig_sha'][:16]}…")
        y -= 96

    # what happened
    section("What happened")
    for ev in info["events"]:
        need(14)
        c.setFont(M, 7.4)
        c.setFillColor(soft)
        c.drawString(L, y, ev["at"])
        c.setFont(F, 8.4)
        c.setFillColor(ink)
        c.drawString(L + 150, y, _clip(c, ev["what"], F, 8.4, R - L - 220))
        c.setFont(M, 7)
        c.setFillColor(soft)
        c.drawRightString(R, y, f"#{ev['seq']} {ev['hash'][:8]}")
        y -= 12
    y -= 6

    # the seal
    need(176)
    section("Sealed in the EasySign ledger")
    top = y + 6
    cx, cy, rad = L + 56, top - 62, 50
    c.setStrokeColor(brand)
    c.setLineWidth(2.2)
    c.circle(cx, cy, rad)
    c.setLineWidth(0.7)
    c.setDash(2, 2)
    c.circle(cx, cy, rad - 6)
    c.setDash()
    c.setFillColor(brand)
    c.setFont(B, 6.4)
    c.drawCentredString(cx, cy + 20, "EASYSIGN LEDGER")
    c.setFont(B, 17)
    c.drawCentredString(cx, cy - 3, f"#{info['block']['height']}")
    c.setFont(F, 6.6)
    c.drawCentredString(cx, cy - 17, "BLOCK")
    c.setFont(M, 6.2)
    c.drawCentredString(cx, cy - 30, info["block"]["hash"][:12])
    tx, tw = L + 125, R - L - 125 - 112
    rows = [("Block hash", info["block"]["hash"]), ("Merkle root", info["block"]["root"]),
            ("Previous block", info["block"]["prev"]), ("Sealed", info["block"]["at"]),
            ("Signing certificate (SHA-256)", info["cert_sha"])]
    yy = top - 6
    for k, v in rows:
        c.setFont(F, 6.4)
        c.setFillColor(soft)
        c.drawString(tx, yy, k.upper())
        c.setFont(M, 6.6)
        c.setFillColor(ink)
        for part in _wrap_hex(v, c, M, 6.6, tw):
            yy -= 8.5
            c.drawString(tx, yy, part)
        yy -= 12
    q = qrcode.QRCode(border=1, box_size=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(info["verify_url"])
    q.make(fit=True)
    qi = io.BytesIO()
    q.make_image(fill_color="black", back_color="white").save(qi, "PNG")
    c.drawImage(_img(qi.getvalue()), R - 100, top - 104, 100, 100)
    c.setFont(F, 6.6)
    c.setFillColor(soft)
    c.drawCentredString(R - 50, top - 114, "Scan to check this document")
    y = min(yy + 6, top - 122) - 8
    note = _para(c, info["note"], F, 7.4, R - L)
    need(len(note) * 10 + 4)
    c.setFont(F, 7.4)
    c.setFillColor(soft)
    for ln in note:
        c.drawString(L, y, ln)
        y -= 10
    foot()
    c.showPage()
    c.save()
    return buf.getvalue()


def _clip(c, text, font, size, w):
    text = text or ""
    if c.stringWidth(text, font, size) <= w:
        return text
    while text and c.stringWidth(text + "…", font, size) > w:
        text = text[:-1]
    return text + "…"


def _wrap_hex(text, c, font, size, w):
    out, cur = [], ""
    for ch in text:
        if c.stringWidth(cur + ch, font, size) > w:
            out.append(cur)
            cur = ""
        cur += ch
    return out + [cur] if cur else out


def _para(c, text, font, size, w):
    lines, cur = [], ""
    for word in text.split():
        t = f"{cur} {word}".strip()
        if c.stringWidth(t, font, size) > w and cur:
            lines.append(cur)
            cur = word
        else:
            cur = t
    return lines + [cur] if cur else lines


def build(original, items_by_page, footer_of, cert, meta, signer_cert=None):
    """The signed copy → bytes.

    items_by_page: {page_no: [field dicts]} (fractions of the page, as placed); footer_of(n, total) → text;
    cert: what the certificate page shows; meta: the PDF's information (ref, fingerprints)."""
    from pypdf import PdfReader, PdfWriter
    r = PdfReader(io.BytesIO(original))
    if r.is_encrypted:
        r.decrypt("")
    rounds = signed_before(r)
    w = PdfWriter(clone_from=r)
    cert["earlier"] = drop_signatures(w)
    total = len(w.pages)
    for n, page in enumerate(w.pages, start=1):
        if (page.rotation or 0) % 360:
            page.transfer_rotation_to_content()
        b = page.cropbox
        ov = _overlay(float(b.width), float(b.height), float(b.left), float(b.bottom), items_by_page.get(n, []),
                      footer_of(n, total), line=min(rounds, 6))
        page.merge_page(PdfReader(io.BytesIO(ov)).pages[0])
    first = w.pages[0].mediabox
    size = (612.0, 792.0) if abs(float(first.width) - 612) < 12 else (595.28, 841.89)
    for p in PdfReader(io.BytesIO(_cert_pages(cert, size))).pages:
        w.add_page(p)
    w.add_metadata({"/Producer": "EasySign on EasyHotSpot", "/EasySignRounds": str(rounds + 1),
                    **{f"/{k}": str(v) for k, v in meta.items()}})
    if cert["earlier"] and hasattr(w, "compress_identical_objects"):
        for kw in ("remove_unreferenced", "remove_orphans"):                         # its name changed in pypdf 7
            try:
                w.compress_identical_objects(**{kw: True})
                break
            except Exception:                            # noqa: BLE001 — not this pypdf's name: the next one
                continue
    if signer_cert is None:
        out = io.BytesIO()
        w.write(out)
        return out.getvalue()
    return _sign(w, signer_cert, cert)


def signed_before(reader):
    """How many times this PDF went through EasySign already (its footers sit one above the other)."""
    meta = reader.metadata or {}
    v = str(meta.get("/EasySignRounds") or "")
    if v.isdigit():
        return int(v)
    return 1 if "/EasySignRef" in meta else 0


def drop_signatures(w):
    """An original that was signed already (EasySign or anything else): its signatures vouch for the original, which
    EasySign keeps unchanged with its fingerprint. Copied into the new document they would only show as "broken"
    in every PDF reader — so the copy leaves them out. → how many were left out."""
    from pypdf.generic import ArrayObject, ByteStringObject, NameObject

    def emptied(ref):
        """Its signature value, left without bytes or range: nothing in the new file claims to be signed by it."""
        o = ref.get_object()
        for f in (o, (o.get("/Parent") or o).get_object()):
            v = f.get("/V")
            if v is not None:
                v = v.get_object()
                if "/ByteRange" in v:
                    del v["/ByteRange"]
                v[NameObject("/Contents")] = ByteStringObject(b"")
        return True

    def is_sig(ref):
        o = ref.get_object()
        if o.get("/FT") == "/Sig":
            return True
        parent = o.get("/Parent")
        return parent is not None and parent.get_object().get("/FT") == "/Sig"

    dropped = 0
    for page in w.pages:
        if "/Annots" in page:
            annots = page["/Annots"].get_object()
            keep = [a for a in annots if not (a.get_object().get("/Subtype") == "/Widget" and is_sig(a) and emptied(a))]
            if len(keep) != len(annots):
                page[NameObject("/Annots")] = ArrayObject(keep)
    root = w._root_object
    if "/AcroForm" in root:
        form = root["/AcroForm"].get_object()
        fields = form.get("/Fields")
        if fields is not None:
            fields = fields.get_object()
            keep = [f for f in fields if not (is_sig(f) and emptied(f))]
            dropped = len(fields) - len(keep)
            form[NameObject("/Fields")] = ArrayObject(keep)
        if "/SigFlags" in form:
            del form["/SigFlags"]
    if "/Perms" in root:                                 # a certification (DocMDP) of the original
        del root["/Perms"]
    return dropped


# ─────────────────────────── the digital signature ───────────────────────────
def _sign(w, signer_cert, cert):
    """Add a signature field to the last page and sign the whole file (PKCS#7 detached, SHA-256)."""
    from pypdf.generic import (ArrayObject, ByteStringObject, DictionaryObject, NameObject, NumberObject,
                               TextStringObject)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("D:%Y%m%d%H%M%S+00'00'")
    sig = DictionaryObject({
        NameObject("/Type"): NameObject("/Sig"),
        NameObject("/Filter"): NameObject("/Adobe.PPKLite"),
        NameObject("/SubFilter"): NameObject("/adbe.pkcs7.detached"),
        NameObject("/ByteRange"): ArrayObject([NumberObject(n) for n in BYTE_RANGE_MARK]),
        NameObject("/Contents"): ByteStringObject(b"\x00" * SIG_SPACE),
        NameObject("/M"): TextStringObject(now),
        NameObject("/Name"): TextStringObject(f"EasySign — {cert['box']}"),
        NameObject("/Reason"): TextStringObject(f"Signed by {', '.join(s['name'] for s in cert['signers'])} "
                                                f"({cert['ref']})"),
        NameObject("/Location"): TextStringObject(cert["box"]),
        NameObject("/ContactInfo"): TextStringObject(cert["verify_url"]),
    })
    sig_ref = w._add_object(sig)
    last = w.pages[-1]
    field = DictionaryObject({
        NameObject("/FT"): NameObject("/Sig"),
        NameObject("/T"): TextStringObject(f"EasySign {cert['ref']}"),
        NameObject("/V"): sig_ref,
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Widget"),
        NameObject("/Rect"): ArrayObject([NumberObject(0)] * 4),
        NameObject("/F"): NumberObject(132),
        NameObject("/P"): last.indirect_reference,
    })
    field_ref = w._add_object(field)
    if "/Annots" in last:
        annots = last["/Annots"].get_object()
        annots.append(field_ref)
    else:
        last[NameObject("/Annots")] = ArrayObject([field_ref])
    root = w._root_object
    if "/AcroForm" not in root:
        root[NameObject("/AcroForm")] = w._add_object(DictionaryObject({NameObject("/Fields"): ArrayObject()}))
    form = root["/AcroForm"].get_object()
    if "/Fields" not in form:
        form[NameObject("/Fields")] = ArrayObject()
    form["/Fields"].get_object().append(field_ref)
    form[NameObject("/SigFlags")] = NumberObject(3)
    out = io.BytesIO()
    w.write(out)
    return sign_placeholder(out.getvalue(), signer_cert)


def sign_placeholder(data, signer_cert):
    """Fill in /ByteRange and /Contents of a file written with the placeholders."""
    m = re.search(rb"/Contents\s*<(0{%d})>" % (SIG_SPACE * 2), data)
    if not m:
        raise PdfProblem("The signature space was not found.")
    start, end = m.start(1) - 1, m.end(1) + 1            # the < … > of the signature
    mark = rb"\[\s*" + rb"\s+".join(str(n).encode() for n in BYTE_RANGE_MARK) + rb"\s*\]"
    br = re.search(rb"/ByteRange\s*(" + mark + rb")", data)
    if not br:
        raise PdfProblem("The byte range was not found.")
    real = f"[0 {start} {end} {len(data) - end}]".encode()
    width = br.end(1) - br.start(1)
    if len(real) > width:
        raise PdfProblem("The byte range does not fit.")
    data = data[:br.start(1)] + real + b" " * (width - len(real)) + data[br.end(1):]
    cms = signer_cert.sign(data[:start] + data[end:])
    if len(cms) > SIG_SPACE:
        raise PdfProblem("The signature is larger than the space kept for it.")
    return data[:start + 1] + cms.hex().encode() + b"0" * (SIG_SPACE * 2 - len(cms) * 2) + data[end - 1:]


def signed_ranges(data):
    """The byte ranges of every PDF signature in the file: [(a, b, c, d), …] — each covers a…a+b and c…c+d."""
    return [tuple(int(x) for x in m.groups())
            for m in re.finditer(rb"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]", data)]


# ─────────────────────────── the box's signing certificate ───────────────────────────
class BoxCertificate:
    """An RSA key and a self-signed X.509 certificate, made once, kept with the box's data (0600). Its fingerprint
    goes in the ledger the moment it is made, so a certificate swapped later shows."""

    def __init__(self, folder=None):
        self.folder = Path(folder or Path(settings.DATA_DIR) / "easysign")
        self._key = self._cert = None

    @property
    def paths(self):
        return self.folder / "signing-key.pem", self.folder / "signing-cert.pem"

    def load(self, name="EasyHotSpot box"):
        """→ (made_now). Makes the pair on first use."""
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        kp, cp = self.paths
        if kp.exists() and cp.exists():
            self._key = serialization.load_pem_private_key(kp.read_bytes(), password=None)
            self._cert = x509.load_pem_x509_certificate(cp.read_bytes())
            return False
        self._make(name)
        return True

    def _make(self, name):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EasySign — {name}"[:64]),
                             x509.NameAttribute(NameOID.ORGANIZATION_NAME, "EasyHotSpot box"),
                             x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "EasySign")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                             crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION,
                                                      x509.ObjectIdentifier("1.2.840.113583.1.1.5")]), critical=False)
                .sign(key, hashes.SHA256()))
        self.folder.mkdir(parents=True, exist_ok=True)
        kp, cp = self.paths
        old = os.umask(0o077)
        try:
            tmp = kp.with_suffix(".tmp")
            tmp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
            os.replace(tmp, kp)
            cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        finally:
            os.umask(old)
        self._key, self._cert = key, cert

    @property
    def fingerprint(self):
        from cryptography.hazmat.primitives import hashes
        return self._cert.fingerprint(hashes.SHA256()).hex()

    @property
    def subject(self):
        return self._cert.subject.rfc4514_string()

    @property
    def not_after(self):
        return self._cert.not_valid_after_utc

    def pem(self):
        from cryptography.hazmat.primitives import serialization
        return self._cert.public_bytes(serialization.Encoding.PEM)

    def sign(self, data):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.serialization import pkcs7
        return (pkcs7.PKCS7SignatureBuilder().set_data(data).add_signer(self._cert, self._key, hashes.SHA256())
                .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary,
                                                   pkcs7.PKCS7Options.NoCapabilities]))
