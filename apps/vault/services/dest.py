"""Destinations: connect them (disks and shares through the box's drive commands), open their repository."""
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.text import slugify

from apps.devices.models import decrypt, encrypt

from ..engine.backends import BackendError, LocalBackend, PeerBackend, SftpBackend, Throttle
from ..engine.repo import Repo, RepoError
from ..models import Destination, VaultSettings


class VaultError(Exception):
    pass


def data_dir(*parts):
    p = Path(settings.DATA_DIR).joinpath("vault", *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _agent(cmd, timeout=60, **kw):
    from agent.client import AgentError, call
    try:
        return call(cmd, timeout=timeout, **kw)
    except AgentError as e:
        raise VaultError(str(e)) from None


def _slug(name, model=Destination, prefix="vault-"):
    base = prefix + ((slugify(name) or "disk")[:18].strip("-") or "disk")
    s, i = base, 2
    while model.objects.filter(slug=s).exists():
        s, i = f"{base}-{i}", i + 1
    return s


def backend(dest):
    thr = Throttle(VaultSettings.get().upload_kbps * 125)
    if dest.kind == "sftp":
        c = dest.config
        return SftpBackend(c.get("host", ""), c.get("port") or 22, c.get("user", ""), decrypt(dest.secret_enc),
                           c.get("path") or "easyhotspot-vault", thr)
    if dest.kind == "peer":
        c = dest.config
        return PeerBackend(c.get("url", ""), c.get("id", ""), decrypt(dest.secret_enc), thr, verify=bool(c.get("verify")))
    root = Path(dest.root)
    if dest.kind in ("disk", "smb", "nfs", "files") and not (Path(dest.path).is_mount() or root.exists()):
        raise VaultError(f"“{dest.name}” is not connected.")
    return LocalBackend(root)


def open_repo(dest):
    try:
        return Repo.open(backend(dest), password=decrypt(dest.password_enc), cache_dir=data_dir("cache"))
    except (RepoError, BackendError) as e:
        raise VaultError(f"{dest.name}: {e}") from None


def create(name, kind, password="", existing=False, recovery="", offsite=None, mirror_of=None, **kw):
    """Connect a destination and make (or open) its repository.  Returns (destination, recovery key or None)."""
    name = (name or "").strip()[:60] or "Backups"
    if mirror_of is not None:
        password = decrypt(mirror_of.password_enc)
    if len(password or "") < 8 and not (existing and recovery):
        raise VaultError("Choose a password of at least 8 characters — it seals the backups.")
    d = Destination(name=name, kind=kind, config={})
    if kind == "local":
        path = (kw.get("path") or "").strip()
        if path:
            path = _agent("files_local_dir", path=path, folder="ehs-vault")["path"] + "/ehs-vault"
        else:
            path = str(data_dir("repos", slugify(name) or "main"))
        d.path = path
    elif kind == "disk":
        d.slug = _slug(name)
        res = _agent("files_prepare", timeout=1900, device=kw.get("device", ""), slug=d.slug, format=bool(kw.get("erase")),
                     fstype="ext4", label=d.slug[:16], folder="ehs-vault")
        d.path, d.source, d.removable = res["path"], res.get("source") or kw.get("device", ""), True
    elif kind in ("smb", "nfs"):
        d.slug = _slug(name)
        res = _agent("files_mount_share", timeout=90, kind=kind, source=kw.get("source", ""), slug=d.slug,
                     username=kw.get("username", ""), password=kw.get("share_password", ""), domain=kw.get("domain", ""),
                     version=kw.get("version", ""), folder="ehs-vault")
        d.path, d.source = res["path"], kw.get("source", "")
    elif kind == "files":
        from apps.files.models import Drive
        dr = Drive.objects.filter(pk=kw.get("drive") or 0).first()
        if not dr:
            raise VaultError("Choose a File-server drive.")
        d.path, d.source = dr.path, f"File server drive “{dr.name}”"
        try:
            (Path(dr.path) / "ehs-vault").mkdir(exist_ok=True)
        except OSError as e:
            raise VaultError(f"The box cannot write there: {e.strerror or e}") from None
    elif kind == "sftp":
        d.config = {"host": (kw.get("host") or "").strip(), "port": int(kw.get("port") or 22),
                    "user": (kw.get("user") or "").strip(), "path": (kw.get("path") or "easyhotspot-vault").strip()}
        d.secret_enc = encrypt(kw.get("share_password") or "")
        if not d.config["host"] or not d.config["user"]:
            raise VaultError("Type the server and the user name.")
    elif kind == "peer":
        from . import peer
        d.config, secret = peer.read_code(kw.get("code", ""))
        d.secret_enc = encrypt(secret)
    else:
        raise VaultError("Unknown kind of destination.")
    d.offsite = kind in ("sftp", "peer") if offsite is None else bool(offsite)
    rec = None
    if mirror_of is not None:                                  # a second copy: filled by the first copy run
        try:
            b = backend(d)
            if b.exists("config") and b.get("config") != backend(mirror_of).get("config"):
                raise VaultError("Another repository is already there — a second copy needs an empty place.")
            b.put("config", backend(mirror_of).get("config"))
        except BackendError as e:
            _forget_mount(d)
            raise VaultError(str(e)) from None
        d.repo_id, d.password_enc, d.recovery_saved, d.mirror_of = mirror_of.repo_id, mirror_of.password_enc, True, mirror_of
        d.save()
        return refresh(d), None
    try:
        b = backend(d)
        if b.exists("config"):
            if not existing:
                raise VaultError("There are backups there already. Tick “open the backups that are there” and type "
                                 "their password (or the recovery key).")
            r = Repo.open(b, password=password or None, recovery=recovery or None, cache_dir=data_dir("cache"))
            if not password or recovery:                          # opened with the recovery key: set a password
                import secrets as _s
                password = password if len(password or "") >= 8 else _s.token_urlsafe(18)
                r.change_password(password)
        else:
            r, rec = Repo.init(b, password, cache_dir=data_dir("cache"))
    except (RepoError, BackendError) as e:
        _forget_mount(d)
        raise VaultError(str(e)) from None
    except VaultError:
        _forget_mount(d)
        raise
    d.repo_id, d.password_enc = r.id, encrypt(password)
    d.recovery_saved = rec is None
    d.save()
    r.close()
    refresh(d)
    if rec is None:
        from .jobs import sync_catalogue
        sync_catalogue(d)
    return d, rec


def _forget_mount(d):
    if d.slug and d.kind in ("smb", "nfs"):
        try:
            _agent("files_unmount", slug=d.slug, forget=True)
        except VaultError:
            pass


def refresh(dest, repo=None):
    """Is it there, how full is it."""
    try:
        b = repo.b if repo else backend(dest)
        if not b.exists("config"):
            raise VaultError("the repository is not there (wrong disk?)")
        free, total = b.free()
        dest.used_bytes = sum(s for _n, s in b.list("data"))
        dest.free_bytes, dest.total_bytes = free, total
        dest.status, dest.status_note = "ok", ""
    except (VaultError, BackendError, OSError) as e:
        if dest.slug and dest.kind in ("disk", "smb", "nfs") and not getattr(refresh, "_again", False):
            refresh._again = True
            try:
                _agent("files_remount", slug=dest.slug)
                return refresh(dest)
            except VaultError:
                pass
            finally:
                refresh._again = False
        dest.status, dest.status_note = "missing", str(e)[:300]
    dest.last_check = timezone.now()
    dest.save()
    return dest


def remove(dest, forget_mount=True):
    if dest.jobs.exists():
        raise VaultError("Jobs still back up to it — move or delete them first.")
    if forget_mount and dest.slug and dest.kind in ("disk", "smb", "nfs"):
        try:
            _agent("files_unmount", slug=dest.slug, forget=True)
        except VaultError:
            pass
    dest.delete()


def dest_json(d):
    return {"id": d.pk, "name": d.name, "kind": d.kind, "kind_label": d.get_kind_display(), "source": d.source or d.path
            or d.config.get("host") or d.config.get("url", ""), "offsite": d.offsite, "removable": d.removable,
            "status": d.status, "note": d.status_note, "used": d.used_bytes, "free": d.free_bytes, "total": d.total_bytes,
            "repo": d.repo_id[:8], "jobs": d.jobs.count(), "snapshots": d.snaps.count(),
            "checked_ok": d.checked_ok.isoformat() if d.checked_ok else None, "check_note": d.check_note,
            "recovery_saved": d.recovery_saved, "mirror_of": d.mirror_of_id,
            "mirror_name": d.mirror_of.name if d.mirror_of_id else "", "mirrored": d.mirrored.isoformat() if d.mirrored else None, "last_check": d.last_check.isoformat() if d.last_check else None}
