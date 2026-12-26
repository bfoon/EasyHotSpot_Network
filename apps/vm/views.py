"""Virtual machines: the pages. Only administrators; every change is a POST with ``a`` naming it, and is in the audit log."""
import base64
import os
import re
import secrets

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from apps.core.models import audit, role_of

from . import tasks
from .models import Vm, VmBackup, VmFile, VmNetwork, VmSettings, VmSnapshot
from .services import catalog, host, machines, net
from .services.host import VmError

ADMINS = ("superadmin", "admin")
TABS = [("machines", "Machines", "bi-pc-display", "/vm/"), ("media", "Systems & discs", "bi-disc", "/vm/media/"),
        ("networks", "Their networks", "bi-diagram-2", "/vm/networks/"), ("backups", "Backups & bin", "bi-safe2", "/vm/backups/"),
        ("settings", "Machine settings", "bi-sliders", "/vm/settings/")]
POWER = {"running": ("On", "ok"), "starting": ("Starting", "busy"), "stopping": ("Shutting down", "busy"), "paused": ("Paused", "warn"),
         "crashed": ("Crashed", "bad"), "disk-full": ("Waiting: disk full", "bad"), "off": ("Off", "")}
UPLOAD_ID = re.compile(r"^[a-f0-9]{32}$")
CHUNK = 32 * 1024 * 1024


def admin_only(view):
    def inner(request, *a, **kw):
        if not request.user.is_authenticated or role_of(request.user) not in ADMINS:
            return HttpResponseForbidden("Only administrators manage virtual machines.")
        return view(request, *a, **kw)
    return never_cache(inner)


def _ctx(request, tab, **kw):
    s = VmSettings.get()
    return {"tabs": TABS, "tab": tab, "vs": s, "ready": s.installed, "progress": cache.get("vm:install") or {}, **kw}


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _views(vms, st):
    for v in vms:
        m = (st.get("machines") or {}).get(v.name) or {}
        v.m = m
        v.power = m.get("power", "off")
        v.power_text, v.tone = POWER.get(v.power, ("Off", ""))
        v.on = v.power in ("running", "paused", "disk-full")
        v.cpu_pct = min(100, round(m.get("cpu", 0) / max(1, v.cores)))
        v.mem_pct = min(100, round(100 * m.get("mem", 0) / 1048576 / max(1, v.memory_mb)))
    return vms


# ─────────────────────────────── all machines ───────────────────────────────
@admin_only
def index(request):
    s = VmSettings.get()
    chk = host.check()
    if request.method == "POST" and request.POST.get("a") == "install":
        v = host.verdict(host.check(fresh=True))
        if not v["ok"]:
            messages.error(request, v["why"])
        else:
            cache.set("vm:install", {"state": "running", "text": "Installing QEMU and its tools (a few minutes)…"}, 4000)
            tasks.install.delay(uid=request.user.pk)
            audit(request, "vm_install", None)
        return redirect("/vm/")
    st = machines.state() if s.installed else {"machines": {}}
    vms = _views(list(Vm.objects.prefetch_related("nics__network", "ports")), st)
    can, now = host.room(chk, st if st.get("mem_mb") else None)
    given = sum(v.memory_mb for v in vms if v.on)
    return render(request, "vm/index.html", _ctx(
        request, "machines", vms=vms, check=chk, verdict=host.verdict(chk), can=host.gb(can), given=host.gb(given), given_pct=min(100, round(100 * given / max(1, can))),
        free=host.gb(now), disk_free=(chk.get("disk_free") or 0), on=sum(v.on for v in vms), error=st.get("error", ""),
        disk_pct=round(100 * (1 - (chk.get("disk_free") or 0) / max(1, chk.get("disk_total") or 1)))))


@admin_only
def live(request):
    st = machines.state()
    vms = _views(list(Vm.objects.filter(name=request.GET["m"]) if request.GET.get("m") else Vm.objects.all()), st)
    hist = cache.get(machines.HISTORY) or {}
    return JsonResponse({"progress": cache.get("vm:install") or {}, "machines": [{
        "name": v.name, "power": v.power, "text": v.busy or v.power_text, "tone": "busy" if v.busy else v.tone, "busy": bool(v.busy), "on": v.on,
        "cpu": v.cpu_pct, "mem": v.mem_pct, "mem_mb": v.m.get("mem", 0) // 1048576, "disk": v.m.get("disk", 0), "rate": v.m.get("rate") or {},
        "since": max(0, st.get("uptime", 0) - v.m.get("since", 0)) if v.on else 0, "ip": v.address if v.nics.all() else "",
        "agent": bool(v.agent_seen and not v.quiet), **({"history": hist.get(v.name) or []} if request.GET.get("m") else {})} for v in vms]})


# ─────────────────────────────── a new one ───────────────────────────────
@admin_only
def new(request):
    if not VmSettings.get().installed:
        return redirect("/vm/")
    net.first_networks()
    chk = host.check()
    can, now = host.room(chk, machines.state())
    p = request.POST
    if request.method == "POST":
        try:
            vm = _make(request)
            audit(request, "vm_create", vm, system=vm.system, memory=vm.memory_mb)
            return redirect(f"/vm/m/{vm.name}/")
        except VmError as e:
            messages.error(request, str(e))
    have = set(VmFile.objects.filter(status="ready").values_list("key", flat=True))
    sizes = [(k, t, m, min(c, chk.get("cores") or 1), g, host.gb(m)) for k, t, m, c, g in catalog.SIZES if m <= max(can, 1024)]
    return render(request, "vm/new.html", _ctx(
        request, "machines", systems=[{**s, "have": s["key"] in have} for s in catalog.SYSTEMS], sizes=sizes, recipes=catalog.RECIPES,
        size=p.get("size") or ("medium" if len(sizes) > 1 else "small"), networks=VmNetwork.objects.all(), lans=net.lan_bridges(),
        isos=VmFile.objects.filter(kind="iso", status="ready").exclude(key="virtio"), images=VmFile.objects.filter(kind="disk", status="ready"),
        copies=Vm.objects.filter(made=True), can=can, can_text=host.gb(can), now_text=host.gb(now), cores=chk.get("cores") or 1, p=p,
        have_virtio="virtio" in have, uefi=chk.get("secure") and chk.get("tpm"), system=p.get("system") or request.GET.get("system") or "debian13"))


def _make(request):
    p = request.POST
    what, by = p.get("system", ""), request.user.get_username()
    size = next((s for s in catalog.SIZES if s[0] == p.get("size")), None)
    mem, cores, gb = (size[2], size[3], size[4]) if size else (_int(p.get("memory_mb")), _int(p.get("cores")), _int(p.get("gb")))
    cores = min(cores, host.check().get("cores") or 1) if size else cores
    clean = net.clean_before()
    login, isos, image, copy_of, file, extra = None, [], "", "", None, {}
    if what in catalog.BY_KEY:
        user, pw, pw2 = p.get("user", "").strip() or "admin", p.get("password", ""), p.get("password2", "")
        keys = p.get("ssh_keys", "")
        if pw != pw2:
            raise VmError("The two passwords are not the same.")
        if not pw and not keys.strip():
            raise VmError("Choose a password for the person who signs in, or paste an SSH key.")
        if pw and len(pw) < 8:
            raise VmError("Use a password of 8 signs or more.")
        if not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", user) or user == "root":
            raise VmError("A user name is small letters, digits, - or _ (not root).")
        login = {"user": user, "password": pw, "ssh_keys": keys, "recipe": p.get("recipe", ""), "script": p.get("script", "")}
        file, extra = machines.want_file(what), {"person": user}
    elif what in ("windows", "disc"):
        f = VmFile.objects.filter(kind="iso", status="ready", file=p.get("iso", "")).first()
        if f is None:
            raise VmError("Choose its installation disc. Upload one under Systems & discs first.")
        isos = [f.file]
        if what == "windows":
            v = VmFile.objects.filter(key="virtio", status="ready").first()
            isos += [v.file] if v else []
            gb = max(gb, 64) if size else gb
            chk = host.check()
            if not (chk.get("secure") and chk.get("tpm")):
                extra = {"firmware": "bios", "tpm": False}
        extra["fast"] = False
        what = "windows" if what == "windows" else "disc"
    elif what == "image":
        f = VmFile.objects.filter(kind="disk", status="ready", file=p.get("image", "")).first()
        if f is None:
            raise VmError("Choose the disk image. Upload one under Systems & discs first.")
        image, extra = f.file, {"fast": p.get("fast") == "1", "firmware": "uefi" if p.get("uefi") == "1" else "bios"}
    elif what == "copy":
        src = Vm.objects.filter(name=p.get("copy_of", ""), made=True).first()
        if src is None:
            raise VmError("Choose the machine to copy.")
        if machines.running(src):
            raise VmError(f"Shut {src} down first: a copy is made of a machine that is off.")
        copy_of, mem, cores, gb = src.name, src.memory_mb, src.cores, src.disks[0]["gb"]
        extra = {"fast": src.fast, "firmware": src.firmware, "tpm": src.tpm, "person": src.person}
    else:
        raise VmError("Choose what it starts from.")
    vm = machines.new(p.get("title"), what if not copy_of else src.system, mem, cores, gb, p.get("where", ""), by, autostart=p.get("autostart") == "1", isos=isos, **extra)
    if copy_of:
        vm.os, vm.disks = src.os, src.disks
        vm.save(update_fields=["os", "disks"])
    try:
        settled = net.settle(clean, request.user)
    except VmError as e:
        vm.delete()
        raise e
    if not settled:
        messages.warning(request, "Other changes of the box are waiting, so this one waits too: press Apply, then start the machine.")
    if file is not None:
        machines.begin(vm, "Getting " + file.title if file.status != "ready" else "Making its disk")
        tasks.fetch.delay(str(file.pk), uid=request.user.pk, vm_id=str(vm.pk), login=login, settled=settled, by=by)
    else:
        tasks.queue(vm, "Making its disk", "create", request, image=image, copy_of=copy_of, settled=settled, start=not copy_of)
    return vm


# ─────────────────────────────── one machine ───────────────────────────────
@admin_only
def machine(request, name):
    vm = get_object_or_404(Vm, name=name)
    if request.method == "POST":
        try:
            to = _act(request, vm, request.POST.get("a", ""))
        except VmError as e:
            messages.error(request, str(e))
            to = None
        return redirect(to or f"/vm/m/{vm.name}/{request.POST.get('at', '')[:12] if request.POST.get('at', '').startswith('#') else ''}")
    st = machines.state()
    _views([vm], st)
    f = VmFile.objects.filter(key=vm.system).exclude(status="ready").first() if not vm.made else None
    nic = vm.nics.first()
    chk = host.check()
    return render(request, "vm/machine.html", _ctx(
        request, "machines", vm=vm, nic=nic, snaps=vm.snapshots.all()[:40], backups=vm.backups.all()[:20], events=vm.events.all()[:40], ports=vm.ports.all(),
        networks=VmNetwork.objects.all(), lans=net.lan_bridges(), isos=VmFile.objects.filter(kind="iso", status="ready"), getting=f, rescue_ready=bool(catalog.rescue_file()),
        rescue_pw=cache.get(f"vm:rescue:{vm.pk}") if vm.rescue.get("open") else "", tasks=machines.TASKS.items(), domain=_domain(), cores=range(1, (chk.get("cores") or 1) + 1),
        can=host.room(chk)[0], silent=bool(vm.agent_seen and vm.quiet), snap_choices=[(0, "Only by hand"), (1, "Every hour"), (6, "Every 6 hours"), (24, "Every day")],
        backup_choices=[(0, "Only by hand"), (1, "Every night"), (7, "Every week"), (30, "Every month")]))


def _domain():
    from apps.docker.services.webapps import domain
    return domain()


LONG = {"start": "Starting", "stop": "Shutting down", "restart": "Restarting"}
AT_ONCE = ("kill", "reset", "pause", "resume")


def _act(request, vm, a):
    p, by = request.POST, request.user.get_username()
    if a in LONG:
        tasks.queue(vm, LONG[a], "power", request, action=a)
    elif a in AT_ONCE:
        machines.turn(vm, a, by)                                 # also while something else runs: it is the emergency button
        messages.success(request, {"kill": "Switched off.", "reset": "Reset.", "pause": "Paused.", "resume": "It goes on."}[a])
    elif a == "snap":
        tasks.queue(vm, "Keeping a moment", "snap", request, named=p.get("label", "").strip())
    elif a in ("back", "snap_rm"):
        s = get_object_or_404(VmSnapshot, pk=p.get("id"), vm=vm)
        tasks.queue(vm, "Going back" if a == "back" else "Removing a moment", a, request, id=str(s.pk))
    elif a == "backup":
        tasks.queue(vm, "Backing up", "backup", request)
    elif a == "restore":
        b = get_object_or_404(VmBackup, pk=p.get("id"), status="ready")
        tasks.queue(vm, "Restoring", "restore", request, id=str(b.pk))
    elif a == "plan":
        vm.snap_hours, vm.snap_keep = min(168, max(0, _int(p.get("snap_hours")))), min(48, max(1, _int(p.get("snap_keep"), 6)))
        vm.backup_days, vm.backup_keep = min(90, max(0, _int(p.get("backup_days")))), min(60, max(1, _int(p.get("backup_keep"), 4)))
        vm.heal = p.get("heal") == "1"
        vm.save(update_fields=["snap_hours", "snap_keep", "backup_days", "backup_keep", "heal", "updated"])
        messages.success(request, "The plan is saved.")
    elif a == "rescue":
        task = p.get("task", "")
        if task not in machines.TASKS:
            raise VmError("Choose what the rescue does.")
        user, pw = p.get("user", "").strip(), p.get("password", "")
        if task == "password" and (not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", user) or len(pw) < 8):
            raise VmError("Give the user name and a new password of 8 signs or more.")
        if not catalog.rescue_file():
            raise VmError("The rescue needs a small Linux: get Debian 13 under Systems & discs first.")
        tasks.queue(vm, "Rescue: " + machines.TASKS[task].lower(), "rescue", request, task=task, user=user, password=pw)
    elif a == "rescue_end":
        tasks.queue(vm, "Ending the rescue", "rescue_end", request)
    elif a == "password":
        host.call("vm_password", timeout=30, name=vm.name, user=p.get("user", "").strip(), password=p.get("password", ""))
        machines.say(vm, f"New password for {p.get('user', '')[:64]}.", "ok", by)
        messages.success(request, "The password is changed.")
    elif a == "hardware":
        mem, cores = _int(p.get("memory_mb")), _int(p.get("cores"))
        machines.sizes_ok(mem, cores, None)
        isos = [x for x in p.getlist("isos") if VmFile.objects.filter(file=x, kind="iso", status="ready").exists()][:2]
        vm.title, vm.note = p.get("title", "").strip()[:80] or vm.title, p.get("note", "").strip()[:300]
        vm.memory_mb, vm.cores, vm.isos, vm.boot_cd = mem, cores, isos, p.get("boot_cd") == "1" and bool(isos)
        vm.fast, vm.autostart = p.get("fast") == "1", p.get("autostart") == "1"
        machines.define(vm)
        vm.save()
        messages.success(request, "Saved." + (" It counts from its next start." if machines.running(vm) else ""))
    elif a == "disk":
        r = host.call("vm_disk", timeout=90, name=vm.name, gb=_int(p.get("gb")), disk=None if p.get("disk") == "new" else _int(p.get("disk")))
        vm.disks = r["disks"]
        vm.save(update_fields=["disks", "updated"])
        machines.say(vm, "One more disk." if p.get("disk") == "new" else f"Disk {_int(p.get('disk')) + 1} has {_int(p.get('gb'))} GB now.", "ok", by)
        messages.success(request, "The new disk is there from the next start." if p.get("disk") == "new" else
                         "The disk is bigger. Linux systems from the box's list use the space after a restart; elsewhere enlarge the partition inside.")
    elif a == "network":
        clean = net.clean_before()
        if vm.ports.exists() and (not p.get("where") or p.get("where", "").startswith("lan:")):
            raise VmError("Close its ports first: they need one of the machines' networks.")
        net.plug(vm, p.get("where", ""))
        machines.define(vm)
        _settled(request, clean, "Its cable is moved." + (" Restart it so it takes the new network." if machines.running(vm) else ""))
    elif a == "port":
        clean = net.clean_before()
        net.open_port(vm, p.get("ext_port"), p.get("to_port"), p.get("proto", "tcp"), p.get("src", ""), p.get("note", ""))
        _settled(request, clean, "The port is open.")
    elif a == "port_rm":
        clean = net.clean_before()
        vm.ports.filter(pk=p.get("id")).delete()
        _settled(request, clean, "The port is closed.")
    elif a == "delete":
        if p.get("name") != vm.name:
            raise VmError("Type the machine's name to delete it.")
        clean = net.clean_before()
        machines.begin(vm, "Deleting it")
        try:
            machines.delete(vm)
        except VmError:
            machines.end(vm)
            raise
        audit(request, "vm_delete", None, name=name_of(vm))
        _settled(request, clean, "Deleted. Its disks wait in the bin, its backups are kept.")
        return "/vm/"
    else:
        raise VmError("Choose what to do.")
    audit(request, f"vm_{a}", vm, **{k: p.get(k, "")[:80] for k in ("label", "task", "user", "ext_port", "where") if p.get(k)})
    return None


def name_of(vm):
    return vm.name


def _settled(request, clean, text):
    try:
        done = net.settle(clean, request.user)
    except VmError as e:
        messages.error(request, str(e))
        return
    if done:
        messages.success(request, text)
    else:
        messages.warning(request, "Saved. Other changes of the box are waiting too: press Apply to make it work.")


@admin_only
def console(request, name):
    vm = get_object_or_404(Vm, name=name, made=True)
    if request.method == "POST":
        try:
            return JsonResponse({"ok": True, **host.call("vm_screen", timeout=15, name=vm.name, secret=True)})
        except VmError as e:
            return JsonResponse({"ok": False, "error": str(e)})
    _views([vm], machines.state())
    return render(request, "vm/console.html", {"vm": vm, "rescue_pw": cache.get(f"vm:rescue:{vm.pk}") if vm.rescue.get("open") else ""})


@never_cache
def ws_auth(request):
    """nginx asks before it opens a machine's screen: an administrator, a machine, and its local port."""
    m = re.match(r"^/vm/ws/([a-z][a-z0-9-]{1,30})(\?|$)", request.META.get("HTTP_X_ORIGINAL_URI", ""))
    if not (m and request.user.is_authenticated and role_of(request.user) in ADMINS):
        return HttpResponse(status=401)
    vm = Vm.objects.filter(name=m.group(1), made=True).first()
    if vm is None:
        return HttpResponse(status=403)
    r = HttpResponse(status=204)
    r["X-VM-Port"] = str(5700 + vm.slot)
    return r


@admin_only
def screen(request, name):
    """Its screen as a small picture, at most every 4 seconds."""
    vm = get_object_or_404(Vm, name=name, made=True)
    key = f"vm:shot:{vm.pk}"
    png = cache.get(key)
    if png is None:
        try:
            png = host.call("vm_screen", timeout=10, name=vm.name).get("png", "")
        except VmError:
            png = ""
        cache.set(key, png, 4)
    if not png:
        return HttpResponse(status=204)
    return HttpResponse(base64.b64decode(png), content_type="image/png")


@admin_only
def logs(request, name):
    vm = get_object_or_404(Vm, name=name, made=True)
    try:
        return JsonResponse({"ok": True, **host.call("vm_log", timeout=40, name=vm.name, lines=300)})
    except VmError as e:
        return JsonResponse({"ok": False, "error": str(e)})


# ─────────────────────────────── systems & discs ───────────────────────────────
@admin_only
def media(request):
    if not VmSettings.get().installed:
        return redirect("/vm/")
    p = request.POST
    if request.method == "POST":
        a = p.get("a")
        try:
            if a == "get":
                f = machines.want_file(p.get("key", ""))
                if f.status != "busy":
                    VmFile.objects.filter(pk=f.pk).update(status="busy", note="")
                    tasks.fetch.delay(str(f.pk), uid=request.user.pk)
            elif a == "url":
                f = _file_row(p.get("title", ""), p.get("kind", "iso"), p.get("url", "").strip())
                if not re.match(r"^https?://[^\s\"'\\@]+$", f.url):
                    f.delete()
                    raise VmError("Give the full web address of the file, starting with https://")
                tasks.fetch.delay(str(f.pk), uid=request.user.pk)
            elif a == "rm":
                f = get_object_or_404(VmFile, pk=p.get("id"))
                if f.status == "busy" and timezone.now() - f.updated < machines.BUSY_LIMIT:
                    raise VmError("It is on its way. Wait until it is here.")
                machines.drop_file(f)
                messages.success(request, "Removed.")
            audit(request, f"vm_media_{a}", None, file=p.get("key") or p.get("url", "")[:120] or p.get("id", ""))
        except VmError as e:
            messages.error(request, str(e))
        return redirect("/vm/media/")
    files = list(VmFile.objects.all())
    by = {f.key: f for f in files if f.key}
    return render(request, "vm/media.html", _ctx(
        request, "media", systems=[{**s, "f": by.get(s["key"])} for s in catalog.SYSTEMS], virtio={**catalog.VIRTIO, "f": by.get("virtio")},
        files=[f for f in files if not f.key], any_busy=any(f.status == "busy" for f in files), chunk=CHUNK))


def _file_row(title, kind, url=""):
    title = (title or "").strip()[:100]
    if not title:
        raise VmError("Give it a name.")
    kind = "disk" if kind == "disk" else "iso"
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "file"
    ext, name, i = "qcow2" if kind == "disk" else "iso", "", 1
    while not name or VmFile.objects.filter(file=name).exists():
        name, i = f"{base}{'' if i == 1 else f'-{i}'}.{ext}", i + 1
    return VmFile.objects.create(file=name, title=title, kind=kind, url=url[:400], status="busy")


@admin_only
def media_live(request):
    out = []
    for f in VmFile.objects.filter(status="busy"):
        try:
            r = host.call("vm_fetch_state", timeout=10, file=f.file)
        except VmError:
            r = {"have": 0, "want": 0}
        out.append({"id": str(f.pk), "key": f.key, **r})
    return JsonResponse({"files": out})


@admin_only
def upload(request):
    """A disc or a disk image in pieces: a slow or broken connection goes on where it was."""
    if request.method != "POST":
        raise Http404
    up = request.POST.get("up", "")
    d = os.path.join(settings.DATA_DIR, "vm-uploads")
    os.makedirs(d, mode=0o750, exist_ok=True)
    if request.POST.get("a") == "begin":
        if _int(request.POST.get("size")) + 3 * 1024 ** 3 > _free(d):
            return JsonResponse({"ok": False, "error": "Not enough disk space for this file."})
        up = secrets.token_hex(16)
        open(os.path.join(d, f"{up}.part"), "wb").close()
        return JsonResponse({"ok": True, "up": up})
    if not UPLOAD_ID.match(up):
        return JsonResponse({"ok": False, "error": "Start again."})
    path = os.path.join(d, f"{up}.part")
    if not os.path.exists(path):
        return JsonResponse({"ok": False, "error": "The upload is gone: start again."})
    have = os.path.getsize(path)
    if request.POST.get("a") == "end":
        if have != _int(request.POST.get("size")) or not have:
            return JsonResponse({"ok": False, "error": "The file is not complete.", "have": have})
        try:
            f = _file_row(request.POST.get("title"), request.POST.get("kind"))
        except VmError as e:
            return JsonResponse({"ok": False, "error": str(e)})
        tasks.take_upload.delay(str(f.pk), path, uid=request.user.pk)
        audit(request, "vm_media_upload", None, file=f.file)
        return JsonResponse({"ok": True})
    piece = request.FILES.get("piece")
    if piece is None or piece.size > CHUNK or _int(request.POST.get("at"), -1) != have:
        return JsonResponse({"ok": piece is None, "have": have})   # it says where to go on
    with open(path, "ab") as fh:
        for c in piece.chunks():
            fh.write(c)
    return JsonResponse({"ok": True, "have": have + piece.size})


def _free(path):
    import shutil
    return shutil.disk_usage(path).free


# ─────────────────────────────── networks ───────────────────────────────
@admin_only
def networks(request):
    if not VmSettings.get().installed:
        return redirect("/vm/")
    net.first_networks()
    p = request.POST
    if request.method == "POST":
        try:
            clean = net.clean_before()
            if p.get("a") == "add":
                n = net.make(p.get("title"), p.get("kind", ""), p.get("cidr", ""), p.get("to_office") == "1")
                audit(request, "vm_network_add", n)
            else:
                n = get_object_or_404(VmNetwork, pk=p.get("id"))
                if p.get("a") == "rm":
                    if n.nics.exists():
                        raise VmError("Machines are on it: move them to another network first.")
                    audit(request, "vm_network_rm", n)
                    n.delete()
                else:
                    kind = p.get("kind") if p.get("kind") in dict(VmNetwork.KINDS) else n.kind
                    if kind == "isolated" and any(m.ports.exists() for m in net.machines_on(n)):
                        raise VmError("A machine on it has open ports: close them first.")
                    n.title, n.kind, n.to_office = p.get("title", "").strip()[:60] or n.title, kind, p.get("to_office") == "1" and kind != "isolated"
                    n.save()
                    audit(request, "vm_network", n, kind=kind)
            _settled(request, clean, "The networks are changed.")
        except VmError as e:
            messages.error(request, str(e))
        return redirect("/vm/networks/")
    rows = [{"n": n, "vms": _views(list(net.machines_on(n)), machines.state())} for n in VmNetwork.objects.all()]
    ports = [{"p": q, "vm": v} for v in Vm.objects.prefetch_related("ports") for q in v.ports.all()]
    loose = [v for v in Vm.objects.filter(nics__bridge__gt="").distinct()]
    return render(request, "vm/networks.html", _ctx(request, "networks", rows=rows, ports=ports, loose=_views(loose, machines.state()), kinds=VmNetwork.KINDS, domain=_domain()))


# ─────────────────────────────── backups & the bin ───────────────────────────────
@admin_only
def backups(request):
    if not VmSettings.get().installed:
        return redirect("/vm/")
    p = request.POST
    if request.method == "POST":
        a, to = p.get("a"), "/vm/backups/"
        try:
            if a in ("rm", "keep", "drill", "revive"):
                b = get_object_or_404(VmBackup, pk=p.get("id"))
                if a == "rm":
                    machines.drop_backup(b)
                    messages.success(request, "The backup is gone.")
                elif a == "keep":
                    VmBackup.objects.filter(pk=b.pk).update(keep=not b.keep)
                elif a == "drill":
                    tasks.drill.delay(str(b.pk), uid=request.user.pk)
                    messages.info(request, "The start test runs now (up to 7 minutes). You are told how it went.")
                else:
                    clean = net.clean_before()
                    first = VmNetwork.objects.first()
                    vm = machines.revive(b, p.get("title", "").strip(), str(first.pk) if first else "", request.user.get_username())
                    settled = net.settle(clean, request.user)
                    tasks.queue(vm, "Restoring", "restore", request, id=str(b.pk), start=True, settled=settled)
                    to = f"/vm/m/{vm.name}/"
            elif a == "back":
                clean = net.clean_before()
                vm = machines.undelete(p.get("item", ""), request.user.get_username())
                _settled(request, clean, f"{vm} is back. Start it when you like.")
                to = f"/vm/m/{vm.name}/"
            elif a == "empty":
                host.call("vm_trash", timeout=700, action="empty", item=p.get("item", "") or "", days=0)
                messages.success(request, "Gone for good.")
            audit(request, f"vm_backups_{a}", None, id=p.get("id") or p.get("item", ""))
        except VmError as e:
            messages.error(request, str(e))
        return redirect(to)
    try:
        trash = host.call("vm_trash", timeout=30).get("items") or []
    except VmError:
        trash = []
    rows = VmBackup.objects.select_related("vm")[:200]
    return render(request, "vm/backups.html", _ctx(request, "backups", rows=rows, trash=trash, total=sum(b.bytes for b in rows)))


@admin_only
def drill_png(request, pk):
    b = get_object_or_404(VmBackup, pk=pk)
    if not b.drill_png:
        raise Http404
    return HttpResponse(base64.b64decode(b.drill_png), content_type="image/png")


# ─────────────────────────────── settings ───────────────────────────────
@admin_only
def settings_page(request):
    s = VmSettings.get()
    p = request.POST
    if request.method == "POST":
        try:
            if s.installed:
                r = host.call("vm_settings", timeout=60, root=p.get("root", "").strip(), backups=p.get("backups", "").strip())
                s.root, s.backups = r["root"], r["backups"]
            s.backup_hour, s.bin_days, s.drills = min(23, max(0, _int(p.get("backup_hour"), 2))), min(90, max(1, _int(p.get("bin_days"), 7))), p.get("drills") == "1"
            s.save()
            cache.delete(host.KEY)
            audit(request, "vm_settings", s, root=s.root, backups=s.backups)
            messages.success(request, "Saved.")
        except VmError as e:
            messages.error(request, str(e))
        return redirect("/vm/settings/")
    chk = host.check(fresh=request.GET.get("look") == "1")
    return render(request, "vm/settings.html", _ctx(request, "settings", s=s, check=chk, verdict=host.verdict(chk), hours=range(24)))
