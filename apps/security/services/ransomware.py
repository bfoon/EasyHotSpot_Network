"""Ransomware shield for the file server (Shield › Malware protection).

Ransomware on a PC encrypts the files it can reach — also the ones the EasyHotSpot app syncs or backs up to the box,
or a mapped folder. On the box that looks like this: within minutes, one person's files come back as noise (high
entropy where a document should start with its own signature), renamed to .locked/.encrypted…, and a note
"HOW_TO_DECRYPT.txt" appears. The shield watches every write (``observe``), and when one person passes the threshold:

* **freezes** that account on the file server — every write stops, reading keeps working (an outsider dropping
  files through a shared link: the link stops taking files instead);
* alerts the admins and records a critical Shield event;
* keeps every older version (the version limit can't push out anything younger than ``safe_days``);
* and offers **Roll back**: each file the account changed since the first sign goes back to the version before it,
  files it deleted come back from the trash, and the encrypted copies and ransom notes go to the trash.
"""
import datetime
import logging
import re

from django.core.cache import cache
from django.utils import timezone

from .antimalware import entropy

log = logging.getLogger("ehs.security.ransomware")
RANSOM_EXT = {"locked", "encrypted", "enc", "crypt", "crypted", "crypto", "cry", "crinf", "lockbit", "lockbit3", "ryk",
              "wnry", "wncry", "wcry", "locky", "zepto", "odin", "cerber", "cerber3", "djvu", "stop", "phobos", "eking",
              "makop", "dharma", "wallet", "arena", "conti", "hive", "babyk", "blackcat", "akira", "royal", "medusa",
              "rhysida", "play", "abcd", "kraken", "xtbl", "vault", "micro", "ecc", "ezz", "exx", "aaa", "ttt", "zzz",
              "xyz", "r5a", "rdm", "rrk", "pays", "pay", "crab", "gdcb", "krab", "sage", "spora", "globe", "purge",
              "nochance", "lechiffre", "kkk", "btc", "id", "osiris", "aesir", "thor", "shit", "zzzzz", "magic", "bart"}
NOTE = re.compile(
    r"how[\W_]*to[\W_]*decrypt|decrypt[\W_]*(my|your|the|all)?[\W_]*(files|data|instructions?|info)|ransom|"
    r"unlock[\W_]*(my|your|the)?[\W_]*files|(restore|recover|return)[\W_]*(my|your|the)?[\W_]*files|"
    r"(get|bring)[\W_]*back[\W_]*(my|your|the|all)?[\W_]*files|your[\W_]*files[\W_]*(are|have|were)|"
    r"^_readme$|^!+.*read.?me", re.I)
NOTE_EXT = {"txt", "html", "htm", "hta", "url", "rtf"}
MAGIC = {
    "pdf": (b"%PDF",), "docx": (b"PK\x03\x04",), "xlsx": (b"PK\x03\x04",), "pptx": (b"PK\x03\x04",),
    "odt": (b"PK\x03\x04",), "ods": (b"PK\x03\x04",), "zip": (b"PK\x03\x04", b"PK\x05\x06"), "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG",), "gif": (b"GIF8",), "doc": (b"\xd0\xcf\x11\xe0",),
    "xls": (b"\xd0\xcf\x11\xe0",), "ppt": (b"\xd0\xcf\x11\xe0",), "rtf": (b"{\\rtf",), "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3"),
    "bmp": (b"BM",), "tif": (b"II*\x00", b"MM\x00*"), "tiff": (b"II*\x00", b"MM\x00*"), "psd": (b"8BPS",),
    "rar": (b"Rar!",), "7z": (b"7z\xbc\xaf",), "sqlite": (b"SQLite format 3",), "mp4": (), "mov": (),
}
TEXT_EXT = {"txt", "csv", "md", "html", "htm", "xml", "json", "log", "ini", "conf", "py", "js", "css", "sql", "tex"}
WEIGHT = {"note": 3, "ext": 1, "noise": 1}
FROZEN_KEY = "ehs:ransom:frozen:{}"


def settings():
    from .antimalware import settings as s
    return s()


def looks_encrypted(name, head):
    """→ (kind, reason) or None. kind: note (a ransom note), ext (renamed by a ransomware), noise (a document that
    starts as random data)."""
    base = name.rsplit("/", 1)[-1]
    parts = base.lower().split(".")
    ext = parts[-1] if len(parts) > 1 else ""
    if ext in NOTE_EXT and NOTE.search(base.rsplit(".", 1)[0]):
        return "note", f"a ransom note ({base})"
    if re.search(r"\[[^\]@]+@[^\]]+\]", base) or re.search(r"\.id[-_][0-9a-f]{6,}\b", base.lower()):
        return "ext", f"renamed by a ransomware ({base[-40:]})"        # name.id-1a2b3c.[mail@evil.com].ext — Dharma…
    if ext in RANSOM_EXT and len(parts) >= 3:
        return "ext", f"renamed to .{ext} (was .{parts[-2]})"
    if not head or len(head) < 512:
        return None
    if ext in MAGIC and MAGIC[ext] and not head.startswith(MAGIC[ext]) and entropy(head[:65536]) > 7.6:
        return "noise", f"a .{ext} that is random data inside"
    if ext in TEXT_EXT and entropy(head[:65536]) > 7.2:
        return "noise", f"a .{ext} that is not text any more"
    return None


# ------------------------------------------------------------------ the freeze
def frozen(user):
    """True when this account's writes on the file server are stopped (cached a few seconds)."""
    if user is None or not getattr(user, "pk", None):
        return False
    key = FROZEN_KEY.format(user.pk)
    v = cache.get(key)
    if v is None:
        from ..models import RansomwareAlarm
        v = RansomwareAlarm.objects.filter(user=user, frozen=True, released_at=None).exists()
        cache.set(key, v, 10)
    return bool(v)


FROZEN_MSG = ("Your files on this box are protected: what you saved in the last minutes looked like ransomware "
              "encrypting them, so saving is paused until an administrator checks (Shield › Malware protection). "
              "You can still open and download everything.")


def observe(f, up, scan):
    """After an upload or a new version is stored. ``scan`` is check_upload's result (it carries the first bytes)."""
    if not scan:
        return None
    s = settings()
    if not s.ransomware:
        return None
    hit = looks_encrypted(f.name, scan.get("head") or b"")
    if not hit:
        return None
    kind, why = hit
    return _count(up.user if up.via != "link" else None, up.via, f, why, WEIGHT[kind], link=up.link if up.via == "link" else None)


def _count(user, via, f, why, weight, link=None):
    from ..models import RansomwareAlarm
    s = settings()
    now = timezone.now()
    since = now - datetime.timedelta(minutes=s.ransom_window_min)
    who = user.get_username() if user else (f"a shared link of {link.created_by.get_username() if link.created_by_id else '?'}"
                                            f" ({str(link.pk)[:8]})" if link else "someone")
    qs = RansomwareAlarm.objects.filter(released_at=None, last_at__gte=since)
    qs = qs.filter(user=user) if user else qs.filter(user=None, who=who)
    a = qs.first() or RansomwareAlarm.objects.create(user=user, who=who[:150], via=via[:20], first_at=now)
    a.hits += weight
    a.last_at = now
    a.reasons = (list(a.reasons or []) + [{"at": now.isoformat(), "file": str(f.pk), "name": f.name[:200], "why": why}])[-50:]
    fields = ["hits", "last_at", "reasons", "updated"]
    if a.hits >= s.ransom_threshold and not a.frozen:
        a.frozen, a.frozen_at = bool(s.auto_freeze and user), now
        fields += ["frozen", "frozen_at"]
        a.save(update_fields=fields)
        if user:
            cache.delete(FROZEN_KEY.format(user.pk))
        if link is not None and s.auto_freeze:
            type(link).objects.filter(pk=link.pk).update(allow_upload=False)
        _alarm(a, link)
        return a
    a.save(update_fields=fields)
    return a


def _alarm(a, link=None):
    try:
        from .ingest import record
        record({"source": "malware", "severity": 1, "category": "Ransomware",
                "signature": f"Ransomware pattern on the file server: {a.who} ({a.hits} signs)"[:255], "who": a.who[:120],
                "raw": {"alarm": str(a.pk), "reasons": a.reasons[-5:]}}, score=False, correlate=False)
    except Exception:                                      # noqa: BLE001
        log.exception("ransomware event")
    try:
        from apps.monitoring.services import notify
        what = ("Their account is frozen on the file server (reading still works)." if a.frozen else
                "The shared link stopped taking files." if link is not None else "Nothing was frozen (auto-freeze is off).")
        notify("critical", "security", f"Ransomware pattern: {a.who}",
               f"{a.hits} signs in a few minutes — e.g. {a.reasons[-1]['why']}. {what} Check the PC it came from, then "
               "Shield › Malware protection › Roll back.", dedupe_minutes=0)
    except Exception:                                      # noqa: BLE001
        log.exception("ransomware alert")


def unfreeze(a, by):
    a.frozen, a.released_at, a.released_by = False, timezone.now(), by[:150]
    a.save(update_fields=["frozen", "released_at", "released_by", "updated"])
    if a.user_id:
        cache.delete(FROZEN_KEY.format(a.user_id))
    return a


def freeze(user, by, why="frozen by an administrator"):
    """Stop someone's writes by hand (a PC known to be infected)."""
    from ..models import RansomwareAlarm
    now = timezone.now()
    a = RansomwareAlarm.objects.create(user=user, who=user.get_username(), via="admin", first_at=now, last_at=now,
                                       frozen=True, frozen_at=now, reasons=[{"at": now.isoformat(), "why": f"{why} ({by})"}])
    cache.delete(FROZEN_KEY.format(user.pk))
    return a


# ------------------------------------------------------------------ roll back
def rollback_plan(a, before_minutes=30):
    """What Roll back would do, without doing it. → {restore: [(file, version)], untrash: [file], trash: [file]}"""
    from apps.files.models import File, FileVersion
    t = a.first_at - datetime.timedelta(minutes=before_minutes)
    if not a.user_id:
        flagged = {r.get("file") for r in a.reasons if r.get("file")}
        return {"since": t, "restore": [], "untrash": [],
                "trash": list(File.objects.filter(pk__in=flagged, trashed_at=None))}
    restore, trash = [], []
    flagged = {r.get("file") for r in a.reasons if r.get("file")}
    changed = FileVersion.objects.filter(by_id=a.user_id, created__gte=t).values_list("file_id", flat=True).distinct()
    for f in File.objects.filter(pk__in=list(changed), trashed_at=None).select_related("folder"):
        before = f.versions.filter(created__lt=t).order_by("-no").first()
        if before is None:
            if str(f.pk) in flagged:                       # new since then and seen encrypted: a copy or a note
                trash.append(f)                            # (other new files are real work: they stay)
        elif before.blob_id != f.blob_id:
            restore.append((f, before))                    # nothing is lost: the newer versions stay in the history
    untrash = list(File.objects.filter(trashed_by_id=a.user_id, trashed_at__gte=t).select_related("folder"))
    return {"since": t, "restore": restore, "untrash": untrash, "trash": trash}


def rollback(a, admin, before_minutes=30):
    from apps.files.services import ops
    plan = rollback_plan(a, before_minutes)
    n = 0
    for f, v in plan["restore"]:
        try:
            ops.restore_version(f, v, admin)
            n += 1
        except Exception:                                  # noqa: BLE001 - one file must not stop the others
            log.exception("rollback restore %s", f.pk)
    for f in plan["untrash"]:
        try:
            ops.restore_file(f)
            n += 1
        except ops.OpError:
            pass
    for f in plan["trash"]:
        ops.trash_file(f, admin)
        n += 1
    a.rolled_back, a.rolled_back_at = a.rolled_back + n, timezone.now()
    a.save(update_fields=["rolled_back", "rolled_back_at", "updated"])
    from .ingest import record
    record({"source": "malware", "severity": 4, "category": "Ransomware",
            "signature": f"Rolled back {n} file(s) of {a.who}"[:255], "who": admin.get_username()[:120]},
           score=False, correlate=False)
    return {"restored": len(plan["restore"]), "untrashed": len(plan["untrash"]), "trashed": len(plan["trash"])}


def protected_until(v):
    """Old versions younger than safe_days stay, whatever the version limit says."""
    return v.created + datetime.timedelta(days=settings().safe_days)
