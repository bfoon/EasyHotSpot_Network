"""What the pages and the clock do with machines: every step goes to the root agent and leaves a line in the machine's
own history. Long work runs in the background (apps/vm/tasks.py) one step at a time per machine."""
import logging
import re
import time
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from ..models import Vm, VmBackup, VmEvent, VmFile, VmSettings, VmSnapshot
from . import catalog, host, net
from .host import VmError, call

log = logging.getLogger("ehs.vm")
STATE, OLD, HISTORY = "vm:state", "vm:old", "vm:history"
BUSY_LIMIT = timedelta(hours=7)
SILENT_MINUTES = 5


def say(vm, text, level="info", by=""):
    VmEvent.objects.create(vm=vm, text=text[:300], level=level, by=(by or "")[:150])
    for e in vm.events.all()[300:]:
        e.delete()


def spec(vm):
    nics = [{"mac": n.mac, "bridge": n.network.bridge if n.network_id else n.bridge} for n in vm.nics.select_related("network")]
    return {"name": vm.name, "slot": vm.slot, "os": vm.os, "memory_mb": vm.memory_mb, "cores": vm.cores, "firmware": vm.firmware, "tpm": vm.tpm,
            "fast": vm.fast, "disks": vm.disks, "isos": vm.isos, "boot_cd": vm.boot_cd, "nics": nics, "autostart": vm.autostart}


# ─────────────────────────────── how they are ───────────────────────────────
def state(fresh=False):
    """{"machines": {name: {power, cpu %, mem, disk, io, net …}}, "mem_mb" …}; at most every 3 s."""
    st = None if fresh else cache.get(STATE)
    if st is not None:
        return st
    names = list(Vm.objects.filter(made=True).values_list("name", flat=True))
    try:
        st = call("vm_state", timeout=40, names=names)
    except VmError as e:
        return {"machines": {}, "error": str(e), "mem_mb": 0, "mem_free_mb": 0}
    now, old = time.time(), cache.get(OLD) or {}
    keep = {"t": now, "m": {}}
    dt = now - old.get("t", now)
    for n, m in st["machines"].items():
        keep["m"][n] = [m.get("cpu_ns", 0), *(m.get("io") or [0, 0]), *(m.get("net") or [0, 0])]
        o = (old.get("m") or {}).get(n)
        d = [max(0, a - b) / dt if o and dt > 0.5 else 0 for a, b in zip(keep["m"][n], o or keep["m"][n])]
        m["cpu"] = round(d[0] / 1e7, 1)                          # % of one core
        m["rate"] = {"read": int(d[1]), "write": int(d[2]), "down": int(d[3]), "up": int(d[4])}
    if dt > 2 or not old:
        cache.set(OLD, keep, 600)
    cache.set(STATE, st, 3)
    return st


def forget():
    cache.delete(STATE)


def power(vm, st=None):
    m = ((st or state()).get("machines") or {}).get(vm.name) or {}
    return m.get("power", "off")


def running(vm):
    return power(vm, state(fresh=True)) in ("running", "starting", "paused", "disk-full")


# ─────────────────────────────── one step at a time ───────────────────────────────
def begin(vm, what):
    """Mark the machine busy — or say that it is."""
    now = timezone.now()
    with transaction.atomic():
        v = Vm.objects.select_for_update().get(pk=vm.pk)
        if v.busy and v.busy_since and now - v.busy_since < BUSY_LIMIT:
            raise VmError(f"{v} is busy: {v.busy.lower()}. Wait until that is done.")
        Vm.objects.filter(pk=vm.pk).update(busy=what[:80], busy_since=now)
    vm.busy = what


def end(vm, error=""):
    Vm.objects.filter(pk=vm.pk).update(busy="", busy_since=None, last_error=error[:400])
    forget()


# ─────────────────────────────── making ───────────────────────────────
def free_name(title):
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:26] or "machine"
    if not base[0].isalpha():
        base = f"m-{base}"
    if len(base) < 2 or base in ("drill", "new"):
        base += "-1"
    name, i = base, 2
    while Vm.objects.filter(name=name).exists() or VmBackup.objects.filter(vm_name=name).exists():
        name, i = f"{base}-{i}", i + 1
    return name


def free_slot():
    used = set(Vm.objects.values_list("slot", flat=True))
    for i in range(1, 99):
        if i not in used:
            return i
    raise VmError("98 machines is the most this box keeps.")


def sizes_ok(memory_mb, cores, gbs):
    st = host.check()
    can, _ = host.room(st)
    if memory_mb < 256 or memory_mb > max(can, 256):
        raise VmError(f"This box can give one machine up to {host.gb(can)} of memory: the rest stays the hotspot's.")
    if not 1 <= cores <= (st.get("cores") or 1):
        raise VmError(f"This box has {st.get('cores')} processor cores.")
    if gbs is not None and not 1 <= gbs <= 16384:
        raise VmError("A disk is 1 GB or more.")


def new(title, system, memory_mb, cores, gb, where, by, *, person="", fast=None, firmware="", tpm=None, autostart=True, isos=(), image=None):
    """The machine's row and cable. Its disks are made in the background (create)."""
    title = (title or "").strip()[:80]
    if not title:
        raise VmError("Give the machine a name.")
    sizes_ok(memory_mb, cores, gb)
    win = system == "windows"
    kind = "windows" if win else ("linux" if system in catalog.BY_KEY else "other")
    with transaction.atomic():
        vm = Vm.objects.create(
            name=free_name(title), title=title, system=system, os=kind, slot=free_slot(), memory_mb=memory_mb, cores=cores, disks=[{"gb": gb}],
            firmware=firmware or ("secure" if win else "bios"), tpm=win if tpm is None else tpm, fast=(not win and system in catalog.BY_KEY) if fast is None else fast,
            isos=[x for x in isos if x], boot_cd=bool(isos), autostart=autostart, person=person, created_by=by,
            backup_days=7, snap_hours=0)
        net.plug(vm, where)
    return vm


def create(vm, login=None, image="", copy_of="", settled=True, start=True):
    """(background) Make its disks, and start it."""
    r = call("vm_create", timeout=4000, name=vm.name, spec=spec(vm), image=image, copy_of=copy_of, login=login)
    vm.disks = r["spec"]["disks"]
    vm.made = True
    vm.save(update_fields=["disks", "made", "updated"])
    say(vm, "Made.", "ok", vm.created_by)
    if not start:
        return "It is ready to start."
    if not settled:
        return "It is made. Press Apply so its network works, then start it."
    turn(vm, "start")
    return "It is starting: open its screen."


def define(vm):
    if vm.made:
        call("vm_define", timeout=60, name=vm.name, spec=spec(vm))


def turn(vm, action, by=""):
    if vm.rescue.get("open") and action in ("start", "restart", "stop"):
        raise VmError("End the rescue first.")
    if action in ("start", "restart"):
        define(vm)
    call("vm_power", timeout=280, name=vm.name, action=action)
    now = {"start": True, "restart": True, "resume": True, "stop": False, "kill": False}.get(action)
    if now is not None:
        Vm.objects.filter(pk=vm.pk).update(wanted=now, quiet=0, restarts=0, last_error="")
        vm.wanted = now
    say(vm, {"start": "Started.", "stop": "Shut down.", "kill": "Switched off at once.", "restart": "Restarted.", "reset": "Reset.",
             "pause": "Paused.", "resume": "Goes on."}[action], by=by)
    forget()


# ─────────────────────────────── moments ───────────────────────────────
def snap(vm, label="", auto=False, by=""):
    tag = f"{timezone.now():%Y%m%d-%H%M%S}"
    r = call("vm_snap", timeout=2000, name=vm.name, action="make", tag=tag)
    s = VmSnapshot.objects.create(vm=vm, tag=tag, label=(label or ("Automatic" if auto else "By hand"))[:100], auto=auto, memory=bool(r.get("memory")),
                                  ndisks=len(vm.disks))
    if not auto:
        say(vm, f"Moment kept: {s.label}", "ok", by)
    olds = list(vm.snapshots.filter(auto=True)[max(1, vm.snap_keep):])
    for o in olds:
        drop_snap(o)
    return s


def drop_snap(s):
    call("vm_snap", timeout=2000, name=s.vm.name, action="delete", tag=s.tag)
    s.delete()


def back_to(s, by=""):
    """Return to a moment. What is there now is kept as a moment too, so this can be undone."""
    vm = s.vm
    if s.ndisks != len(vm.disks):
        raise VmError("A disk was added since that moment: restore a backup instead.")
    snap(vm, "Before going back", auto=False, by=by)
    call("vm_snap", timeout=2000, name=vm.name, action="restore", tag=s.tag)
    Vm.objects.filter(pk=vm.pk).update(quiet=0)
    say(vm, f"Went back to {timezone.localtime(s.created):%d %b %H:%M} ({s.label}).", "ok", by)


# ─────────────────────────────── copies ───────────────────────────────
def backup(vm, auto=False, by=""):
    stamp = f"{timezone.localtime():%Y%m%d-%H%M%S}"
    b = VmBackup.objects.create(vm=vm, vm_name=vm.name, title=vm.title, stamp=stamp, auto=auto)
    try:
        r = call("vm_backup", timeout=8 * 3600, name=vm.name, stamp=stamp)
    except VmError as e:
        VmBackup.objects.filter(pk=b.pk).update(status="failed", note=str(e)[:300])
        say(vm, f"The backup failed: {e}", "bad", by)
        raise
    b.status, b.bytes, b.quiet = "ready", r.get("bytes", 0), bool(r.get("quiet"))
    b.spec = {**(r.get("spec") or {}), "system": vm.system, "person": vm.person}
    b.save()
    say(vm, "Backed up.", "ok", by)
    good = vm.backups.filter(status="ready", auto=True, keep=False)
    for o in list(good[max(1, vm.backup_keep):]) + list(vm.backups.filter(status="failed")[3:]):
        drop_backup(o)
    return b


def drop_backup(b):
    if b.status != "failed":
        call("vm_backup_rm", timeout=700, name=b.vm_name, stamp=b.stamp)
    b.delete()


def restore(b, vm, by=""):
    """Over ``vm`` — the machine of now waits in the bin."""
    s = spec(vm)
    s["disks"] = b.spec.get("disks") or s["disks"]
    s["firmware"], s["tpm"] = b.spec.get("firmware", s["firmware"]), b.spec.get("tpm", s["tpm"])
    s["fast"] = b.spec.get("fast", s["fast"])
    r = call("vm_restore", timeout=8 * 3600, name=vm.name, source=b.vm_name, stamp=b.stamp, spec=s)
    vm.snapshots.all().delete()                                  # they went to the bin with the disks
    Vm.objects.filter(pk=vm.pk).update(disks=r["spec"]["disks"], firmware=s["firmware"], tpm=s["tpm"], fast=s["fast"], made=True, rescue={}, quiet=0)
    vm.refresh_from_db()
    say(vm, f"Restored from the backup of {timezone.localtime(b.created):%d %b %H:%M}." + (" The machine it replaced waits in the bin." if r.get("old") else ""),
        "ok", by)


def revive(b, title, where, by):
    """A backup becomes a machine of its own."""
    s = b.spec
    vm = new(title or b.title, s.get("system") or "", s.get("memory_mb", 1024), s.get("cores", 1), 1, where, by, person=s.get("person", ""),
             fast=s.get("fast", True), firmware=s.get("firmware", "bios"), tpm=s.get("tpm", False))
    Vm.objects.filter(pk=vm.pk).update(disks=s.get("disks") or [{"gb": 1}], os=s.get("os", "other"))
    vm.refresh_from_db()
    return vm


def drill(b):
    """Prove it: start the copy, without a network, and look."""
    r = call("vm_drill", timeout=1500, name=b.vm_name, stamp=b.stamp, limit=300 if b.spec.get("os") != "windows" else 420)
    b.drill = "ok" if r["ok"] else ("look" if r["how"] == "screen" else "bad")
    b.drill_note = {"ok": f"Started in {r['seconds']} s: its guest agent answered.", "look": f"After {r['seconds']} s this was on its screen.",
                    "bad": "The copy did not start."}[b.drill]
    b.drill_png, b.drill_at = r.get("png") or "", timezone.now()
    b.save(update_fields=["drill", "drill_note", "drill_png", "drill_at", "updated"])
    if b.drill == "bad":
        from apps.monitoring.services import notify
        notify("warning", "vm", f"The backup of {b.title} does not start", "Make a new one: Virtual machines › Backups & bin.", dedupe_minutes=60 * 24)
    return b


# ─────────────────────────────── rescue ───────────────────────────────
TASKS = {"check": "Check and repair its disks", "password": "Set a new password", "boot": "Repair how it starts", "look": "Open its files"}


def rescue(vm, task, user="", password="", by=""):
    img = catalog.rescue_file()
    if not img:
        raise VmError("The rescue needs a small Linux: get Debian 13 under Systems & discs first.")
    was = running(vm)
    define(vm)
    if task in ("check", "boot", "password") and vm.made and not was:
        try:
            snap(vm, f"Before: {TASKS[task].lower()}", by=by)    # what a repair does can be undone
        except VmError as e:
            log.info("no moment before the rescue of %s: %s", vm.name, e)
    r = call("vm_rescue", timeout=1100, name=vm.name, on=True, task=task, image=img, user=user, password=password)
    data = {"task": task, "ok": r.get("ok"), "open": r.get("open", False), "notes": (r.get("notes") or [])[:20], "at": timezone.now().isoformat()}
    if data["open"]:
        cache.set(f"vm:rescue:{vm.pk}", r.get("password", ""), 86400)
    Vm.objects.filter(pk=vm.pk).update(rescue=data, wanted=data["open"], quiet=0)
    vm.rescue = data
    say(vm, f"Rescue — {TASKS[task].lower()}: {'done' if data['ok'] else 'not solved'}." + (" " + "; ".join(data["notes"]) if data["notes"] else ""),
        "ok" if data["ok"] else "warning", by)
    if was and data["ok"] and not data["open"]:
        turn(vm, "start", by)
    return data


def rescue_end(vm, by=""):
    call("vm_rescue", timeout=200, name=vm.name, on=False)
    cache.delete(f"vm:rescue:{vm.pk}")
    Vm.objects.filter(pk=vm.pk).update(rescue={}, wanted=False)
    vm.rescue = {}
    say(vm, "The rescue is over.", by=by)
    turn(vm, "start", by)


# ─────────────────────────────── files: systems and discs ───────────────────────────────
def want_file(key):
    """The row of a catalog system (made when missing); its download is a task."""
    s = catalog.VIRTIO if key == "virtio" else catalog.BY_KEY.get(key)
    if not s:
        raise VmError("Choose a system.")
    f, _ = VmFile.objects.get_or_create(file=s["file"], defaults={"title": s["title"], "key": key, "url": s["url"], "status": "failed",
                                                                 "kind": "iso" if key == "virtio" else "cloud"})
    return f


def fetch(f):
    s = catalog.BY_KEY.get(f.key) or {}
    VmFile.objects.filter(pk=f.pk).update(status="busy", note="")
    try:
        r = call("vm_fetch", timeout=5 * 3600, file=f.file, url=f.url, sums=s.get("sums", ""))
    except VmError as e:
        VmFile.objects.filter(pk=f.pk).update(status="failed", note=str(e)[:300])
        raise
    VmFile.objects.filter(pk=f.pk).update(status="ready", bytes=r["bytes"], gb=r.get("gb", 0), note="")
    f.refresh_from_db()
    return f


def drop_file(f):
    if f.kind == "iso" and any(f.file in (v.isos or []) for v in Vm.objects.all()):
        raise VmError("A machine has this disc in its drive: take it out there first.")
    call("vm_file_rm", timeout=90, file=f.file)
    f.delete()


# ─────────────────────────────── gone and back ───────────────────────────────
def delete(vm):
    if vm.made:
        call("vm_delete", timeout=200, name=vm.name)
    vm.delete()
    forget()


def undelete(item, by):
    r = call("vm_trash", timeout=120, action="back", item=item)
    s = r["spec"]
    if Vm.objects.filter(name=s["name"]).exists():
        raise VmError("There is a machine with this name now.")
    vm = Vm.objects.create(name=s["name"], title=s["name"], slot=free_slot(), os=s["os"], memory_mb=s["memory_mb"], cores=s["cores"],
                           firmware=s["firmware"], tpm=s["tpm"], fast=s["fast"], disks=s["disks"], autostart=s["autostart"], made=True, created_by=by)
    first = net.VmNetwork.objects.first()
    if first:
        net.plug(vm, str(first.pk))
    VmBackup.objects.filter(vm=None, vm_name=vm.name).update(vm=vm)
    define(vm)
    say(vm, "Back from the bin.", "ok", by)
    return vm


# ─────────────────────────────── every minute ───────────────────────────────
def tick(queue):
    """Look after every machine; ``queue(vm, what, …)`` starts long work."""
    now = timezone.now()
    Vm.objects.exclude(busy="").filter(busy_since__lt=now - BUSY_LIMIT).update(busy="", busy_since=None)
    st = state(fresh=True)
    if st.get("error"):
        return
    hist = cache.get(HISTORY) or {}
    for vm in Vm.objects.filter(made=True, busy=""):
        m = st["machines"].get(vm.name) or {}
        hist[vm.name] = ([*(hist.get(vm.name) or []), [round(m.get("cpu", 0)), m.get("mem", 0) // 1048576]])[-120:]
        try:
            look_after(vm, m)
            due(vm, m, now, queue)
        except VmError as e:
            log.warning("%s: %s", vm.name, e)
        except Exception:                                # noqa: BLE001 — one machine never stops the others
            log.exception("machine %s", vm.name)
    cache.set(HISTORY, hist, 6 * 3600)


def look_after(vm, m):
    from apps.monitoring.services import notify
    p = m.get("power", "off")
    link = f"/vm/m/{vm.name}/"
    if vm.rescue.get("open"):
        return
    if vm.wanted and m.get("restarts", 0) > vm.restarts:
        Vm.objects.filter(pk=vm.pk).update(restarts=m["restarts"])
        say(vm, "It crashed. The box started it again.", "warning")
    if vm.wanted and p == "crashed":
        Vm.objects.filter(pk=vm.pk).update(wanted=False, last_error="It crashed again and again, so the box stopped trying.")
        say(vm, "It crashed again and again: left off.", "bad")
        notify("critical", "vm", f"The virtual machine {vm} does not stay on", f"Go back to a moment or use the rescue: {link}", dedupe_minutes=60)
        return
    if vm.wanted and p == "off":
        Vm.objects.filter(pk=vm.pk).update(wanted=False)
        say(vm, "It was shut down from inside.")
        return
    if not vm.wanted and p == "running":
        Vm.objects.filter(pk=vm.pk).update(wanted=True, restarts=m.get("restarts", 0))     # started with the box
    if p == "disk-full":
        notify("critical", "vm", f"The box's disk is full: {vm} is waiting", "Make space, then press Go on: " + link, dedupe_minutes=60)
        return
    if p != "running":
        return
    a = call("vm_agent", timeout=20, name=vm.name)
    if a["ok"]:
        Vm.objects.filter(pk=vm.pk).update(agent_seen=timezone.now(), quiet=0, ips=a["ips"], **({"os_name": a["os"]} if a.get("os") else {}))
    elif vm.agent_seen:                                          # it answered before: since when not?
        q = vm.quiet + 1
        Vm.objects.filter(pk=vm.pk).update(quiet=q)
        # silent, and either spinning or dead still: a machine that is only slow moves in between
        stuck = m.get("cpu", 0) >= 90 or m.get("cpu", 0) < 0.3
        if vm.heal and q == SILENT_MINUTES and stuck and m.get("since", 0) and time.time():
            call("vm_power", timeout=30, name=vm.name, action="reset")
            Vm.objects.filter(pk=vm.pk).update(agent_seen=None, quiet=0)
            say(vm, f"It was frozen for {SILENT_MINUTES} minutes: the box reset it.", "warning")
            notify("warning", "vm", f"{vm} was frozen and is started again", link, dedupe_minutes=30)


def due(vm, m, now, queue):
    if vm.rescue.get("open"):
        return
    if vm.snap_hours and m.get("power") == "running":
        last = vm.snapshots.filter(auto=True).first()
        if last is None or now - last.created >= timedelta(hours=vm.snap_hours) - timedelta(seconds=30):
            return queue(vm, "Keeping a moment", "snap", auto=True)
    if vm.backup_days and timezone.localtime(now).hour == VmSettings.get().backup_hour:
        last = vm.backups.filter(auto=True).first()              # (a failed one too: not again and again the same night)
        if last is None or now - last.created >= timedelta(days=vm.backup_days) - timedelta(hours=3):
            return queue(vm, "Backing up", "backup", auto=True)
    return None


def next_drill():
    """The newest copy of a machine that was never tried."""
    for vm in Vm.objects.filter(made=True):
        b = vm.backups.filter(status="ready").first()
        if b and not b.drill:
            return b
    return None
