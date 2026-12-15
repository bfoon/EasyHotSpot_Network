"""File server drives — the root side: find disks, prepare and mount one, mount a network share, unmount.

Everything a drive needs as root lives here, behind strict checks: only whole disks or partitions the box sees,
never the disk the system runs from, never anything already mounted elsewhere, and only under /srv/ehs-drives.
Mounts go to /etc/fstab with `nofail`, so a missing disk never stops the box from booting.
"""
import json
import os
import re

BASE = "/srv/ehs-drives"
CRED_DIR = "/etc/easyhotspot/drives"
FSTAB = "/etc/fstab"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
DEV = re.compile(r"^/dev/(sd[a-z]{1,2}\d*|nvme\d+n\d+(p\d+)?|mmcblk\d+(p\d+)?|vd[a-z]\d*|xvd[a-z]\d*|md\d+)$")
SMB = re.compile(r"^//[A-Za-z0-9._-]{1,253}/[^\s'\"\\;|&$`<>]{1,200}$")
NFS = re.compile(r"^[A-Za-z0-9._-]{1,253}:/[^\s'\"\\;|&$`<>]{0,200}$")
SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/var", "/usr", "/home", "[SWAP]", "/opt", "/srv")
FS_OPTS = {"ext4": "defaults,noatime", "xfs": "defaults,noatime", "btrfs": "defaults,noatime,compress=zstd",
           "ntfs": "uid={uid},gid={gid},umask=007,nofail", "ntfs3": "uid={uid},gid={gid},umask=007",
           "exfat": "uid={uid},gid={gid},umask=007", "vfat": "uid={uid},gid={gid},umask=007"}
LOCK_FREE = {"files_disks", "files_smart"}
# formatting a big disk takes minutes: it has its own lock, so customers keep logging in meanwhile
OWN = {k: "files" for k in ("files_prepare", "files_mount_share", "files_unmount", "files_remount", "files_local_dir")}


def _ids():
    try:
        import pwd
        p = pwd.getpwnam("ehs")
        return p.pw_uid, p.pw_gid
    except (KeyError, ImportError):
        return 0, 0


def _run(self, argv, timeout=120, input_text=None):
    rc, out, err = self.runner.run(argv, input_text=input_text, timeout=timeout)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-400:] or f"{argv[0]} failed")
    return out


def _lsblk(self):
    rc, out, _ = self.runner.run(["lsblk", "-J", "-b", "-o",
                                  "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINT,MODEL,SERIAL,TRAN,RM,RO,PKNAME,ROTA"],
                                 timeout=20)
    try:
        return json.loads(out or "{}").get("blockdevices", []) if rc == 0 else []
    except json.JSONDecodeError:
        return []


def _mounts(node):
    out = [node.get("mountpoint")] if node.get("mountpoint") else []
    for c in node.get("children") or []:
        out += _mounts(c)
    return out


def _flat(nodes, parent=None):
    for n in nodes:
        yield n, parent
        yield from _flat(n.get("children") or [], n)


def cmd_files_disks(self):
    """Disks and partitions, with what each is used for. `usable` marks the ones a drive can be made from."""
    disks = []
    for d in _lsblk(self):
        if d.get("type") not in ("disk",) or (d.get("name") or "").startswith(("loop", "zram", "sr", "ram")):
            continue
        mounts = _mounts(d)
        system = any(m in SYSTEM_MOUNTS or (m or "").startswith(("/boot",)) for m in mounts)
        parts = []
        for c in d.get("children") or []:
            cm = _mounts(c)
            parts.append({"path": c.get("path"), "size": int(c.get("size") or 0), "fstype": c.get("fstype") or "",
                          "label": c.get("label") or "", "uuid": c.get("uuid") or "", "mounts": cm,
                          "ours": any((m or "").startswith(BASE + "/") for m in cm),
                          "usable": not system and (not cm or all((m or "").startswith(BASE + "/") for m in cm))})
        disks.append({"path": d.get("path"), "size": int(d.get("size") or 0), "model": (d.get("model") or "").strip(),
                      "serial": (d.get("serial") or "").strip(), "bus": d.get("tran") or "",
                      "removable": bool(int(d.get("rm") or 0)), "readonly": bool(int(d.get("ro") or 0)),
                      "ssd": None if d.get("rota") is None else not bool(int(d.get("rota") or 0)),
                      "fstype": d.get("fstype") or "", "system": system, "mounts": mounts, "parts": parts,
                      "usable": not system and not bool(int(d.get("ro") or 0)) and not mounts})
    return disks


def _check_device(self, device):
    if not DEV.match(device or ""):
        raise ValueError("That is not a disk the box can use.")
    for d in cmd_files_disks(self):
        if d["path"] == device:
            if not d["usable"]:
                raise ValueError("That disk is in use by the system or already mounted.")
            return d, None
        for p in d["parts"]:
            if p["path"] == device:
                if d["system"] or not p["usable"]:
                    raise ValueError("That partition is in use by the system or already mounted.")
                return d, p
    raise ValueError("The box does not see that disk (unplugged?).")


def _part_path(disk):
    return disk + ("p1" if re.search(r"\d$", disk) else "1")


def _fstab_set(self, slug, line):
    cur = self.runner.read(FSTAB) or ""
    keep = [ln for ln in cur.splitlines() if not ln.rstrip().endswith(f"# ehs-drive:{slug}")]
    if line:
        keep.append(f"{line}  # ehs-drive:{slug}")
    self.runner.write(FSTAB, "\n".join(keep).rstrip("\n") + "\n", 0o644)


FOLDERS = ("ehs-files", "ehs-cctv", "ehs-vault", "ehs-cdn", "")   # "": a share the box only reads (backup source)          # the file server's, and the CCTV recorder's (apps/cctv)


def _finish(self, mnt, folder="ehs-files"):
    if folder not in FOLDERS:
        raise ValueError("bad folder")
    if not folder:
        return {"path": mnt}
    uid, gid = _ids()
    root = os.path.join(mnt, folder)
    _run(self, ["mkdir", "-p", root])
    _run(self, ["chown", f"{uid}:{gid}", root])
    _run(self, ["chmod", "0770", root])
    return {"path": mnt}


def cmd_files_prepare(self, device, slug, format=False, fstype="ext4", label="", folder="ehs-files"):
    """Make a disk (or one partition) a file-server drive. format=True erases it — the web page asks for the
    disk's size to be typed back before it sends this."""
    if not SLUG.match(slug or ""):
        raise ValueError("bad drive name")
    disk, part = _check_device(self, device)
    mnt = f"{BASE}/{slug}"
    label = re.sub(r"[^A-Za-z0-9_-]", "", label or slug)[:16] or "EHS"
    uid, gid = _ids()
    if format:
        if fstype not in ("ext4", "xfs", "exfat"):
            raise ValueError("format as ext4, xfs or exfat")
        target = device
        if part is None:                                     # a whole disk: one partition over all of it
            _run(self, ["wipefs", "-a", device])
            _run(self, ["parted", "-s", device, "mklabel", "gpt", "mkpart", "ehs", "0%", "100%"])
            _run(self, ["partprobe", device], timeout=30)
            _run(self, ["udevadm", "settle"], timeout=30)
            target = _part_path(device)
        mk = {"ext4": ["mkfs.ext4", "-F", "-L", label, "-m", "0", target],
              "xfs": ["mkfs.xfs", "-f", "-L", label, target],
              "exfat": ["mkfs.exfat", "-n", label, target]}[fstype]
        _run(self, mk, timeout=1800)
        fs = fstype
    else:
        target = part["path"] if part else device
        fs = (part or disk).get("fstype") or ""
        if not fs:
            raise ValueError("That disk has no file system. Choose “Erase and prepare” instead.")
        if fs == "ntfs":
            fs = "ntfs3"
    rc, out, _ = self.runner.run(["blkid", "-s", "UUID", "-o", "value", target], timeout=20)
    uuid = (out or "").strip()
    src = f"UUID={uuid}" if uuid else target
    opts = FS_OPTS.get(fs, "defaults").format(uid=uid, gid=gid)
    _run(self, ["mkdir", "-p", mnt])
    _fstab_set(self, slug, f"{src} {mnt} {fs} {opts},nofail,x-systemd.device-timeout=10s 0 {2 if fs in ('ext4', 'xfs') else 0}")
    _run(self, ["systemctl", "daemon-reload"], timeout=30)
    _run(self, ["mount", mnt], timeout=120)
    res = _finish(self, mnt, folder)
    res.update({"source": src, "fstype": fs, "device": target})
    return res


def cmd_files_mount_share(self, kind, source, slug, username="", password="", domain="", version="", folder="ehs-files"):
    if not SLUG.match(slug or ""):
        raise ValueError("bad drive name")
    mnt = f"{BASE}/{slug}"
    uid, gid = _ids()
    if kind == "smb":
        if not SMB.match(source or ""):
            raise ValueError("Write the share as //server/share")
        cred = f"{CRED_DIR}/{slug}.cred"
        body = f"username={username or 'guest'}\npassword={password}\n" + (f"domain={domain}\n" if domain else "")
        self.runner.write(cred, body, 0o600)
        ver = version if re.match(r"^\d(\.\d{1,2})?$", version or "") else "3.0"
        line = (f"{source} {mnt} cifs credentials={cred},uid={uid},gid={gid},file_mode=0660,dir_mode=0770,"
                f"iocharset=utf8,vers={ver},_netdev,nofail,x-systemd.mount-timeout=20s 0 0")
    elif kind == "nfs":
        if not NFS.match(source or ""):
            raise ValueError("Write the export as server:/path")
        if not os.path.exists("/sbin/mount.nfs") and not os.path.exists("/usr/sbin/mount.nfs"):
            rc, _, err = self.runner.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "nfs-common"],
                                         timeout=600)
            if rc != 0:
                raise RuntimeError(f"NFS support could not be installed (offline?): {(err or '').strip()[-200:]}")
        line = f"{source} {mnt} nfs defaults,_netdev,nofail,soft,timeo=150,x-systemd.mount-timeout=20s 0 0"
    else:
        raise ValueError("kind must be smb or nfs")
    if not folder:                       # a backup source: never written to
        line = line.replace(" cifs credentials=", " cifs ro,credentials=").replace(" nfs defaults,", " nfs ro,")
    _run(self, ["mkdir", "-p", mnt])
    _fstab_set(self, slug, line)
    _run(self, ["systemctl", "daemon-reload"], timeout=30)
    try:
        _run(self, ["mount", mnt], timeout=60)
    except RuntimeError as e:
        _fstab_set(self, slug, "")
        raise RuntimeError(f"The share did not mount: {e}") from None
    return _finish(self, mnt, folder)


def cmd_files_unmount(self, slug, forget=True):
    if not SLUG.match(slug or ""):
        raise ValueError("bad drive name")
    mnt = f"{BASE}/{slug}"
    self.runner.run(["umount", mnt], timeout=60)
    if forget:
        _fstab_set(self, slug, "")
        self.runner.remove(f"{CRED_DIR}/{slug}.cred")
        self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    return {"path": mnt}


def cmd_files_remount(self, slug):
    if not SLUG.match(slug or ""):
        raise ValueError("bad drive name")
    rc, out, err = self.runner.run(["mount", f"{BASE}/{slug}"], timeout=60)
    return {"ok": rc == 0 or "already mounted" in (err or ""), "message": (err or out or "").strip()[-200:]}


def cmd_files_smart(self, device):
    if not DEV.match(device or ""):
        raise ValueError("bad device")
    rc, out, _ = self.runner.run(["smartctl", "-H", "-A", "-j", device], timeout=30)
    try:
        j = json.loads(out or "{}")
    except json.JSONDecodeError:
        return {"available": False}
    if not j:
        return {"available": False}
    attrs = {a.get("name"): a.get("raw", {}).get("value") for a in (j.get("ata_smart_attributes") or {}).get("table", [])}
    nv = j.get("nvme_smart_health_information_log") or {}
    return {"available": True, "passed": (j.get("smart_status") or {}).get("passed"),
            "temp": (j.get("temperature") or {}).get("current"),
            "hours": (j.get("power_on_time") or {}).get("hours"),
            "reallocated": attrs.get("Reallocated_Sector_Ct"), "pending": attrs.get("Current_Pending_Sector"),
            "wear": nv.get("percentage_used")}


def cmd_files_local_dir(self, path, folder="ehs-files"):
    """A folder elsewhere on the box's disks used as a drive (e.g. a big data partition already mounted)."""
    p = os.path.normpath(path or "")
    bad = ("/", "/etc", "/bin", "/sbin", "/usr", "/lib", "/boot", "/proc", "/sys", "/dev", "/run", "/root", "/var",
           "/opt", "/opt/easyhotspot", "/tmp")
    if not p.startswith("/") or p in bad or any(p.startswith(b + "/") for b in ("/etc", "/proc", "/sys", "/dev",
                                                                               "/boot", "/usr", "/opt/easyhotspot",
                                                                               "/run", "/root", "/bin", "/sbin", "/lib")):
        raise ValueError("Choose a folder on a data disk, e.g. /mnt/data/files")
    _run(self, ["mkdir", "-p", p])
    return _finish(self, p, folder)


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_files_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)

