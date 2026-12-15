"""System › TapTap CDN: lend disk space, see what the box keeps, delivers and earns."""
import datetime
import re

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import path

from apps.core.models import audit, role_of

from . import core as K
from . import disks as D
from .models import CdnDisk, CdnObject, CdnSettings, CdnTransfer

KINDS = {"taptap": ("TapTap", "bi-cloud"), "release": ("EasyHotSpot update", "bi-arrow-repeat"),
         "app": ("App", "bi-phone"), "partner": ("Partner", "bi-film"), "public": ("Public update", "bi-windows")}


def _admin(request):
    u = request.user
    return u.is_authenticated and role_of(u) in ("admin", "superadmin")


def _gb(b):
    return round((b or 0) / K.GB, 2)


def page(request):
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    s = CdnSettings.get()
    if request.method == "POST":
        return _post(request, s)
    if s.enabled or CdnObject.objects.exists():
        K.pool(s)                                  # the first disk, for a box that took part before disks
    rows = _disks()
    used = sum(r["used"] for r in rows)
    lent = sum(r["d"].space_gb for r in rows if r["d"].status != "draining")
    objs = list(CdnObject.objects.exclude(state="dropped").select_related("disk"))
    for o in objs:
        o.kind_label, o.kind_icon = KINDS.get(o.kind, (o.kind or "File", "bi-file-earmark"))
    m = K.month(s)
    tier, nxt = m.get("tier"), m.get("next")
    progress = 0
    if nxt:
        lo = (tier or {}).get("gb", 0)
        progress = max(0, min(100, int(100 * (m.get("gb", 0) - lo) / max(0.01, nxt["gb"] - lo))))
    totals = CdnObject.objects.aggregate(c=Sum("served_bytes"), p=Sum("peer_bytes"))
    cands, list_error = _candidates() if request.GET.get("add") or not rows else ([], "")
    ctx = {"title": "TapTap CDN", "s": s, "used_gb": _gb(used), "lent_gb": lent,
           "pct": min(100, int(100 * used / (lent * K.GB))) if lent else 0, "objects": objs,
           "disks": rows, "candidates": cands, "list_error": list_error, "adding": bool(request.GET.get("add")), "kinds": KINDS, "month": m, "tier": tier, "next": nxt,
           "progress": progress, "quiet": K.quiet(s), "busy": K.busy_percent(), "line_mbps": K.line_kbps() // 1000,
           "fill_mbps": K.fill_limit_mbps(s), "serve_mbps": K.serve_limit_mbps(s),
           "transfers": CdnTransfer.objects.all()[:12], "status": s.status or {}, "reach": s.reach or {},
           "customers_gb": _gb(totals["c"]), "boxes_gb": _gb(totals["p"]),
           "ready": sum(1 for o in objs if o.state == "ready"), "keys_in_memory": K.keys_dir().startswith("/dev/shm"),
           "synced": datetime.datetime.fromtimestamp((s.status or {})["last_sync"], tz=datetime.timezone.utc)
           if (s.status or {}).get("last_sync") else None,
           "disk_gb": _disk_gb(s), "box_free_gb": _box_free_gb(),
           "payouts": [{**p, "label": _month_label(p.get("month"))} for p in (s.status or {}).get("payouts") or []
                       if isinstance(p, dict)]}
    return render(request, "cdn/index.html", ctx)


def _disk_gb(s):
    """How big the disk the CDN folder is on: the slider goes that far."""
    import os
    import shutil
    path = K.folder(s)
    while path and not os.path.isdir(path):
        path = os.path.dirname(path)
    try:
        return max(10, shutil.disk_usage(path or "/").total // K.GB)
    except OSError:
        return 2000


ROLE_WORDS = {"hot": ("Popular files", "bi-lightning-charge-fill"), "bulk": ("Big, quiet files", "bi-archive"),
              "any": ("Any file", "bi-shuffle")}


def _disks():
    """The disks lent, with what the page shows about each."""
    roles = D.roles()
    out = []
    for d in CdnDisk.objects.all():
        u = D.disk_usage(d)
        used = D.used_bytes(d)
        keep = D.keep_bytes(d, u) if u["total"] else d.keep_free_gb * K.GB
        role = roles.get(d.pk, "")
        out.append({"d": d, "used": used, "used_gb": _gb(used), "pct": min(100, int(100 * used / (d.space_gb * K.GB)))
                    if d.space_gb else 0, "total_gb": _gb(u["total"]), "free_gb": _gb(u["free"]),
                    "room_gb": _gb(D.room(d, u)), "max_gb": max(d.space_gb, int((u["total"] - keep) // K.GB)),
                    "files": CdnObject.objects.filter(disk=d).exclude(state="dropped").count(),
                    "role": ROLE_WORDS.get(role, ("", "")), "role_key": role,
                    "icon": "bi-usb-drive" if d.removable else "bi-device-ssd" if d.ssd else "bi-device-hdd",
                    "type": "SSD" if d.ssd else "HDD" if d.ssd is False else "",
                    "system": D.system_disk(d)})
    return out


def _box_free_gb():
    try:
        import shutil
        return _gb(shutil.disk_usage(K.settings.DATA_DIR).free)
    except OSError:
        return 0


def _candidates():
    """What could be added: the box's own disk, its File-server drives, the disks the box sees."""
    import os
    out, err = [], ""
    have = set(CdnDisk.objects.values_list("path", flat=True))
    if not CdnDisk.objects.filter(kind="box").exists():
        out.append({"how": "box", "key": "box", "title": "The box's own disk", "icon": "bi-pc-display",
                    "detail": f"{_box_free_gb()} GB free — shared with the hotspot, which always keeps a tenth",
                    "default_gb": 50})
    try:
        from apps.files.models import Drive
        for dr in Drive.objects.filter(kind__in=("disk", "local")).exclude(status="retired"):
            if os.path.join(dr.path, "ehs-cdn") in have:
                continue
            out.append({"how": "drive", "key": f"drive-{dr.pk}", "id": dr.pk, "title": dr.name, "icon": "bi-hdd-stack",
                        "detail": "File-server drive — its files stay; the CDN gets a folder of its own",
                        "default_gb": 100})
    except Exception:                              # noqa: BLE001 — no file server: no drives to offer
        pass
    try:
        listing = D.system_disks()
    except D.DiskError as e:
        listing, err = [], f"The box could not list its disks: {e}"
    for dk in listing:
        if dk.get("system") or dk.get("readonly"):
            continue
        what = " ".join(x for x in (dk.get("model") or "Disk", f"{round((dk.get('size') or 0) / 1e9)} GB") if x)
        kind = "USB" if dk.get("bus") == "usb" or dk.get("removable") else (dk.get("bus") or "").upper()
        icon = "bi-usb-drive" if kind == "USB" else "bi-device-ssd" if dk.get("ssd") else "bi-device-hdd"
        items = dk.get("parts") or [dk]
        for it in items:
            mounts = [m for m in it.get("mounts") or [] if m]
            label = what if it is dk else f"{what} — partition {it['path']} ({round(it['size'] / 1e9)} GB" \
                                            f"{', ' + it['fstype'] if it.get('fstype') else ''})"
            base = {"title": label, "icon": icon, "bus": kind, "ssd": dk.get("ssd"), "device": it["path"],
                    "size_gb": round((it.get("size") or 0) / 1e9), "default_gb": max(5, int((it.get("size") or 0)
                                                                                           * 0.8 / K.GB))}
            if mounts and it.get("ours"):
                continue                           # mounted by the box already: a File-server drive or a CDN disk
            if mounts:
                if os.path.join(mounts[0], "ehs-cdn") in have:
                    continue
                out.append({**base, "how": "folder", "key": f"folder-{it['path']}", "path": mounts[0],
                            "detail": f"Mounted at {mounts[0]} — its files stay; the CDN gets a folder of its own"})
            elif it.get("usable"):
                out.append({**base, "how": "device", "key": f"dev-{it['path']}", "fstype": it.get("fstype") or "",
                            "detail": (f"Has {it['fstype']} — use it as it is, or erase it for the CDN"
                                       if it.get("fstype") else "Empty — the box prepares it (erases it)")})
    return out, err


def _month_label(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10]).strftime("%b %Y")
    except ValueError:
        return str(v or "")[:7]


def _post(request, s):
    a = request.POST.get("action")
    if a == "save":
        was = s.enabled
        s.enabled = request.POST.get("enabled") == "on"
        if s.enabled and not CdnDisk.objects.exists():  # joining: the box's own disk first; more can be added
            try:
                D.add_box(max(5, min(100000, int(request.POST.get("space_gb") or 50))))
            except D.DiskError as e:
                messages.error(request, str(e))
                return redirect("/cdn/")
        s.space_gb = D.total_gb() or s.space_gb
        s.quiet_mode = request.POST.get("quiet_mode") if request.POST.get("quiet_mode") in dict(s.QUIET) else "auto"
        s.quiet_from = max(0, min(23, int(request.POST.get("quiet_from") or 0)))
        s.quiet_to = max(0, min(23, int(request.POST.get("quiet_to") or 6)))
        s.busy_percent = max(5, min(90, int(request.POST.get("busy_percent") or 30)))
        s.fill_mbps = max(0, int(request.POST.get("fill_mbps") or 0))
        s.serve_peers = request.POST.get("serve_peers") == "on"
        s.serve_mbps = max(0, int(request.POST.get("serve_mbps") or 0))
        s.open_router = request.POST.get("open_router") == "on"
        s.payout = "wave" if request.POST.get("payout") == "wave" else "credit"
        wave = re.sub(r"[^\d+]", "", request.POST.get("wave_number") or "")
        if s.payout == "wave" and not re.match(r"^\+\d{8,15}$", wave):
            messages.error(request, "Give the Wave number with its country code, e.g. +2207001234.")
            return redirect("/cdn/")
        s.wave_number, s.wave_name = wave[:20], (request.POST.get("wave_name") or "")[:120]
        s.save()
        audit(request, "cdn-settings", None, enabled=s.enabled, space_gb=s.space_gb, payout=s.payout)
        if s.enabled and not was:
            messages.success(request, "Welcome to the TapTap CDN. Press Apply to start its service and open its port; "
                                      "the box fills at its first quiet moment.")
        elif was and not s.enabled:
            messages.success(request, "The box left the CDN: it drops what it kept at the next sync.")
        else:
            messages.success(request, "Saved.")
    elif a and a.startswith("disk_"):
        return _disk_post(request, a)
    elif a == "sync":
        try:
            K.sync(s)
            messages.success(request, "TapTap has the box's news, and the box has its plan.")
        except K.CdnError as e:
            messages.error(request, str(e))
    elif a == "reach":
        s.reach = K.check_reach(s)
        CdnSettings.objects.filter(pk=s.pk).update(reach=s.reach)
        messages.success(request, "Other boxes can reach this one." if s.reach.get("reachable") else
                         "Other boxes can't reach this one: it still serves its own customers and is paid for that.")
    return redirect("/cdn/")


def _num(request, name, default, lo=0, hi=1000000):
    try:
        return max(lo, min(hi, int(request.POST.get(name) or default)))
    except (TypeError, ValueError):
        return default


def _disk_post(request, a):
    d = CdnDisk.objects.filter(pk=request.POST.get("id")).first() if request.POST.get("id") else None
    try:
        if a == "disk_add":
            how = request.POST.get("how")
            gb, keep = _num(request, "space_gb", 50, 1), _num(request, "keep_free_gb", 5)
            name = (request.POST.get("name") or "").strip()
            if how == "box":
                d = D.add_box(gb, keep)
            elif how == "drive":
                d = D.add_drive(request.POST.get("drive"), gb, keep)
            elif how == "device":
                d = D.add_device(name, request.POST.get("device"), gb, keep, erase=request.POST.get("erase") == "on",
                                 confirm_size=request.POST.get("confirm_size"))
            elif how == "folder":
                d = D.add_folder(name, request.POST.get("path"), gb, keep)
            else:
                raise D.DiskError("Choose a disk.")
            audit(request, "cdn-disk-add", d, how=how, path=d.path, space_gb=d.space_gb)
            speed = f" It reads at {d.read_mbps} MB/s." if d.read_mbps else ""
            messages.success(request, f"{d.name} is in the CDN with {d.space_gb} GB.{speed}")
        elif d is None:
            raise D.DiskError("That disk is gone.")
        elif a == "disk_save":
            d.name = (request.POST.get("name") or d.name).strip()[:60]
            d.space_gb = _num(request, "space_gb", d.space_gb, 1)
            d.keep_free_gb = _num(request, "keep_free_gb", d.keep_free_gb)
            d.role = request.POST.get("role") if request.POST.get("role") in dict(CdnDisk.ROLE) else "auto"
            d.save(update_fields=["name", "space_gb", "keep_free_gb", "role", "updated"])
            D._sync_total()
            audit(request, "cdn-disk", d, space_gb=d.space_gb, keep_free_gb=d.keep_free_gb, role=d.role)
            over = D.used_bytes(d) - d.space_gb * K.GB
            messages.success(request, "Saved." + (" It keeps more than that now: what is over moves to the other "
                                                  "disks or is dropped when the line is quiet." if over > 0 else ""))
        elif a == "disk_bench":
            D.bench(d)
            messages.success(request, f"{d.name}: reads {d.read_mbps} MB/s, writes {d.write_mbps} MB/s.")
        elif a == "disk_remove":
            if not CdnDisk.objects.exclude(pk=d.pk).exclude(status="draining").exists() and \
                    CdnObject.objects.filter(disk=d).exclude(state="dropped").exists():
                messages.info(request, "It is the only disk: its files have nowhere to go, so they are dropped "
                                       "when the line is quiet.")
            audit(request, "cdn-disk-remove", d)
            messages.success(request, D.remove(d) + ". The box moves its files to the other disks when the line is "
                                                    "quiet, then releases it.")
        elif a == "disk_drop":
            audit(request, "cdn-disk-drop", d)
            messages.success(request, D.remove(d, now_drop=True) + ". TapTap hears its files are gone at the next "
                                                                   "sync.")
        elif a == "disk_keep":
            D.keep(d)
            messages.success(request, f"{d.name} stays in the CDN.")
        elif a == "disk_check":
            D.check(d)
            messages.success(request, f"{d.name}: {d.get_status_display().lower()}.")
    except D.DiskError as e:
        messages.error(request, str(e))
    return redirect("/cdn/")


urlpatterns = [path("", page)]
