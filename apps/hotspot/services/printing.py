"""Voucher slips as PDF — A4 grid with QR auto-login codes (ReportLab)."""
import io

import qrcode
from django.conf import settings
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from ..models import HotspotSettings


def _qr(data):
    img = qrcode.make(data, box_size=4, border=1)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def render_pdf(vouchers, business="My Hotspot", cols=4, rows=10, with_qr=True):
    hs = HotspotSettings.get()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    pw, ph = A4
    margin = 8 * mm
    cw = (pw - 2 * margin) / cols
    rh = (ph - 2 * margin) / rows
    per_page = cols * rows
    for i, v in enumerate(vouchers):
        if i and i % per_page == 0:
            c.showPage()
        k = i % per_page
        x = margin + (k % cols) * cw
        y = ph - margin - (k // cols + 1) * rh
        color = HexColor(v.plan.color or "#0b7a4b")
        c.setDash(2, 2)
        c.setStrokeColor(HexColor("#9a9a9a"))
        c.rect(x + 1, y + 1, cw - 2, rh - 2)
        c.setDash()
        c.setFillColor(color)
        c.rect(x + 1, y + rh - 7 * mm, cw - 2, 6 * mm - 1, fill=1, stroke=0)
        c.setFillColor(HexColor("#ffffff"))
        c.setFont("Helvetica-Bold", 7.5)
        c.drawString(x + 3 * mm, y + rh - 5 * mm, business[:28])
        c.drawRightString(x + cw - 3 * mm, y + rh - 5 * mm, f"{v.price:g} {settings.CURRENCY}")
        c.setFillColor(HexColor("#111111"))
        c.setFont("Courier-Bold", 13)
        c.drawString(x + 3 * mm, y + rh - 13 * mm, v.code)
        c.setFont("Helvetica", 6.5)
        c.drawString(x + 3 * mm, y + rh - 17 * mm, f"{v.plan.name} · {v.plan.duration_label()}")
        c.drawString(x + 3 * mm, y + rh - 20 * mm, f"Connect, open {hs.portal_host}")
        if with_qr and hs.allow_qr_login:
            size = min(rh - 9 * mm, 16 * mm)
            c.drawImage(_qr(f"http://{hs.portal_host}/portal/?code={v.code}"), x + cw - size - 2 * mm,
                        y + 2 * mm, size, size)
    c.save()
    return buf.getvalue()
