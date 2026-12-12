"""
Appliance backup / restore.  A backup is a single file:
    easyhotspot-<host>-<timestamp>.ehsb   = gzip tar { meta.json, data.json, media/... }
optionally encrypted (Fernet, key = PBKDF2(passphrase)).  Restoring onto a new
box (or a freshly imported OVA) brings back everything: networks, plans,
vouchers with remaining time, resellers, devices, topology positions.
"""
import base64
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

from django.conf import settings
from django.core import management
from django.db import transaction
from django.utils import timezone

from .models import BackupFile, BackupSettings

MAGIC = b"EHSB1"
CONFIG_APPS = ["core.appliancesettings", "core.module", "network", "firewall",
               # the designs before the settings that point at them (what customers see, which card prints)
               "hotspot.portaldesign", "hotspot.voucherdesign", "hotspot.voucherkit", "hotspot.hotspotsettings",
               "hotspot.plan", "hotspot.voucherbatch", "hotspot.voucher", "hotspot.member", "hotspot.walledgarden",
               "hotspot.macrule", "hotspot.portaltheme", "billing.reseller", "billing.paymentgateway",
               "devices.site", "devices.device", "devices.link", "monitoring.alertchannel", "backup.backupsettings",
               "auth.user", "core.userprofile", "authtoken.token"]
HISTORY = ["hotspot.session", "billing.sale", "billing.wallettransaction", "billing.payment",
           "monitoring.metrichourly", "monitoring.wanevent", "devices.configbackup", "core.auditlog"]


def backup_dir():
    d = Path(settings.DATA_DIR) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(passphrase, salt):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=390000)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))


def encrypt(data, passphrase):
    from cryptography.fernet import Fernet
    salt = os.urandom(16)
    return MAGIC + salt + Fernet(_key(passphrase, salt)).encrypt(data)


def decrypt(blob, passphrase):
    from cryptography.fernet import Fernet, InvalidToken
    if not blob.startswith(MAGIC):
        return blob
    salt, token = blob[5:21], blob[21:]
    try:
        return Fernet(_key(passphrase or "", salt)).decrypt(token)
    except InvalidToken:
        raise ValueError("Wrong passphrase or corrupted backup")


def build_archive(include_history=True, kind="manual"):
    """The portable picture of the settings (gzip tar: meta.json, data.json, media/) and its meta."""
    labels = CONFIG_APPS + (HISTORY if include_history else [])
    out = io.StringIO()
    management.call_command("dumpdata", *labels, format="json", indent=None, stdout=out, natural_foreign=False)
    from apps.core.models import ApplianceSettings
    meta = {"version": settings.VERSION, "hostname": ApplianceSettings.get().hostname,
            "created": timezone.now().isoformat(), "kind": kind}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, payload in (("meta.json", json.dumps(meta).encode()), ("data.json", out.getvalue().encode())):
            ti = tarfile.TarInfo(name)
            ti.size = len(payload)
            tar.addfile(ti, io.BytesIO(payload))
        media = Path(settings.MEDIA_ROOT)
        if media.exists():
            tar.add(media, arcname="media")
    return buf.getvalue(), meta


def create_backup(kind="manual", note=""):
    bs = BackupSettings.get()
    data, meta = build_archive(bs.include_history, kind)
    if bs.passphrase:
        data = encrypt(data, bs.passphrase)
    name = f"easyhotspot-{meta['hostname']}-{timezone.localtime():%Y%m%d-%H%M%S}-{os.urandom(2).hex()}.ehsb"
    (backup_dir() / name).write_bytes(data)
    bf = BackupFile.objects.create(filename=name, size=len(data), kind=kind, encrypted=bool(bs.passphrase), note=note)
    if bs.remote_kind == "sftp":
        bf.remote_ok = upload_sftp(bs, backup_dir() / name)
        bf.save(update_fields=["remote_ok"])
    prune(bs.keep)
    return bf


def prune(keep):
    for bf in BackupFile.objects.exclude(kind="uploaded").order_by("-created")[keep:]:
        try:
            (backup_dir() / bf.filename).unlink()
        except FileNotFoundError:
            pass
        bf.delete()


def upload_sftp(bs, path):
    import paramiko
    from apps.devices.models import decrypt as dec
    try:
        t = paramiko.Transport((bs.sftp_host, bs.sftp_port))
        t.connect(username=bs.sftp_user, password=dec(bs.sftp_password) or bs.sftp_password)
        sftp = paramiko.SFTPClient.from_transport(t)
        try:
            sftp.mkdir(bs.sftp_path)
        except OSError:
            pass
        sftp.put(str(path), f"{bs.sftp_path}/{path.name}")
        t.close()
        return True
    except Exception:
        return False


def read_backup(path, passphrase=None):
    blob = Path(path).read_bytes()
    data = decrypt(blob, passphrase or BackupSettings.get().passphrase)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        meta = json.loads(tar.extractfile("meta.json").read())
        payload = tar.extractfile("data.json").read()
        media = [m for m in tar.getmembers() if m.name.startswith("media/") and m.isfile()
                 and ".." not in m.name and not m.name.startswith("/")]
        media_files = {m.name[6:]: tar.extractfile(m).read() for m in media}
    return meta, payload, media_files


def restore_backup(path, passphrase=None, apply=True):
    meta, payload, media_files = read_backup(path, passphrase)
    create_backup(kind="pre-restore", note=f"Before restoring {Path(path).name}")
    from django.apps import apps as django_apps
    with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as fh:
        fh.write(payload)
        tmp = fh.name
    from apps.mikrotik.models import MikroTik
    router_designs = dict(MikroTik.objects.exclude(portal_design=None).values_list("pk", "portal_design_id"))
    try:
        with transaction.atomic():
            for label in reversed(CONFIG_APPS + HISTORY):
                if "." in label:
                    app_label, model = label.split(".")
                    try:
                        django_apps.get_model(app_label, model).objects.all().delete()
                    except LookupError:
                        pass
                else:
                    for m in django_apps.get_app_config(label).get_models():
                        m.objects.all().delete()
            management.call_command("loaddata", tmp, verbosity=0)
            # routers are not in the backup: a design one of them shows was deleted and loaded again — point back at it
            from apps.hotspot.models import PortalDesign
            have = set(PortalDesign.objects.filter(pk__in=router_designs.values()).values_list("pk", flat=True))
            for mt_pk, d_pk in router_designs.items():
                if d_pk in have:
                    MikroTik.objects.filter(pk=mt_pk).update(portal_design_id=d_pk)
    finally:
        os.unlink(tmp)
    for rel, content in media_files.items():
        dest = Path(settings.MEDIA_ROOT) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    if apply:
        from apps.core.services.apply import apply_config
        apply_config(safe=False)
    return meta
