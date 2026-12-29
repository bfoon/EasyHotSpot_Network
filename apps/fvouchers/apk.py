"""The partner app, made ready for one partner.

The box carries one unsigned app (app/partner.apk, built from mobile_partner/). For each partner it adds a small file —
their name, colour, logo, the box's addresses and a setup code — draws the app's icon in their colours, and signs the
result with this box's own key, so the phone opens it already connected. An Android app must be signed; the scheme used
here ("v2", Android 7 and newer) covers the whole file. No Java or Android tools are needed on the box."""
import base64
import datetime
import hashlib
import io
import json
import os
import struct
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

from apps.devices.models import decrypt, encrypt

from .models import FileVoucherSettings

BASE = os.path.join(os.path.dirname(__file__), "app", "partner.apk")
MAGIC = b"APK Sig Block 42"
V2, RSA_SHA256 = 0x7109871A, 0x0103
CHUNK = 1 << 20
ICONS = {"res/mipmap-hdpi-v4/ic.png": 72, "res/mipmap-xhdpi-v4/ic.png": 96, "res/mipmap-xxhdpi-v4/ic.png": 144, "res/mipmap-xxxhdpi-v4/ic.png": 192}


class AppError(RuntimeError):
    pass


def present():
    return os.path.exists(BASE)


def signer():
    """This box's own key: the same for ever, or phones could not install a newer app over the old one."""
    from django.db import transaction
    FileVoucherSettings.get()
    with transaction.atomic():
        s = FileVoucherSettings.objects.select_for_update().first()
        if s.signer:
            d = json.loads(decrypt(s.signer))
            return serialization.load_pem_private_key(d["key"].encode(), None), x509.load_pem_x509_certificate(d["cert"].encode())
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EasyHotSpot partner app")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=365 * 40)).sign(key, hashes.SHA256()))
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        s.signer = encrypt(json.dumps({"key": pem, "cert": cert.public_bytes(serialization.Encoding.PEM).decode()}))
        s.save(update_fields=["signer", "updated"])
        return key, cert


def _lp(*parts):
    """Each part with its length in front."""
    return b"".join(struct.pack("<I", len(p)) + p for p in parts)


def _digest(*sections):
    n, out = 0, b""
    for data in sections:
        for i in range(0, len(data), CHUNK):
            c = data[i:i + CHUNK]
            out += hashlib.sha256(b"\xa5" + struct.pack("<I", len(c)) + c).digest()
            n += 1
    return hashlib.sha256(b"\x5a" + struct.pack("<I", n) + out).digest()


def sign(apk, key, cert):
    """APK Signature Scheme v2: a block of signatures between the files and the table of contents."""
    end = apk.rfind(b"PK\x05\x06")
    size, start = struct.unpack("<II", apk[end + 12:end + 20])
    if end < 0 or start + size != end:
        raise AppError("The partner app's file is damaged.")
    files, table, tail = apk[:start], apk[start:end], apk[end:]
    digest = _digest(files, table, tail)                       # the tail names the table's place *without* the block
    der = cert.public_bytes(serialization.Encoding.DER)
    data = _lp(_lp(struct.pack("<I", RSA_SHA256) + _lp(digest)), _lp(der), b"")
    sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    value = _lp(_lp(_lp(data, _lp(struct.pack("<I", RSA_SHA256) + _lp(sig)), pub)))
    pair = struct.pack("<QI", 4 + len(value), V2) + value
    total = len(pair) + 8 + len(MAGIC)
    block = struct.pack("<Q", total) + pair + struct.pack("<Q", total) + MAGIC
    return files + block + table + tail[:16] + struct.pack("<I", start + len(block)) + tail[20:]


def _pack(entries):
    """A zip whose uncompressed files begin at a multiple of four: Android reads its resources straight from the file."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in entries:
            i = zipfile.ZipInfo(name, (2024, 1, 1, 0, 0, 0))
            stored = name == "resources.arsc" or name.endswith(".png")
            i.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
            i.external_attr = 0o644 << 16
            if stored:
                at = out.tell() + 30 + len(name.encode())
                i.extra = b"\0" * (-at % 4)
            z.writestr(i, data)
    return out.getvalue()


def icon(partner, size):
    """Their logo on white, or their first letters on their colour."""
    from PIL import Image, ImageDraw, ImageFont
    k = size * 4
    im = Image.new("RGBA", (k, k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    color = partner.color if len(partner.color) == 7 else "#0b7a4b"
    box = [k * .04, k * .04, k * .96, k * .96]
    if partner.logo.startswith("data:image/"):
        d.rounded_rectangle(box, k * .22, fill="#ffffff")
        logo = Image.open(io.BytesIO(base64.b64decode(partner.logo.split(",", 1)[1]))).convert("RGBA")
        logo.thumbnail((int(k * .68), int(k * .68)))
        im.alpha_composite(logo, ((k - logo.width) // 2, (k - logo.height) // 2))
    else:
        d.rounded_rectangle(box, k * .22, fill=color)
        t = "".join(w[0] for w in partner.name.split()[:2]).upper() or "V"
        rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
        ink = "#111111" if (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000 > 160 else "#ffffff"
        d.text((k / 2, k / 2), t, fill=ink, anchor="mm", font=ImageFont.load_default(k * (.42 if len(t) > 1 else .56)))
        for y in (.5,):                                        # a ticket's notches
            for x in (.04, .96):
                r = k * .07
                d.ellipse([k * x - r, k * y - r, k * x + r, k * y + r], fill=(0, 0, 0, 0))
    out = io.BytesIO()
    im.resize((size, size), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()


def config(partner, code, bases):
    return {"partner": partner.name, "color": partner.color, "logo": partner.logo, "setup": code, "bases": bases}


def build(partner, code, bases):
    if not present():
        raise AppError("This box has no partner app. Update the box, or use the web version.")
    with zipfile.ZipFile(BASE) as z:
        files = {i.filename: z.read(i) for i in z.infolist() if not i.is_dir() and not i.filename.startswith("META-INF/")}
    files["assets/partner.json"] = json.dumps(config(partner, code, bases)).encode()
    for name, size in ICONS.items():
        if name in files:
            try:
                files[name] = icon(partner, size)
            except Exception:                                  # noqa: BLE001 — an odd logo: the ordinary icon stays
                pass
    key, cert = signer()
    return sign(_pack(sorted(files.items())), key, cert)
