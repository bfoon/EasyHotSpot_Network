import logging

from celery import shared_task

log = logging.getLogger("ehs.vm")


def _tell(uid, label, ok, text, vm=None, link=""):
    from apps.core.background import notify
    notify(uid, label, ok=ok, text=text, link=link or (f"/vm/m/{vm.name}/" if vm else "/vm/"), link_label="Open it")


@shared_task(ignore_result=True, soft_time_limit=3000, time_limit=3100)
def install(uid=None):
    from django.core.cache import cache

    from .models import VmSettings
    from .services import host, net
    s = VmSettings.get()
    cache.set("vm:install", {"state": "running", "text": "Installing QEMU and its tools (a few minutes)…"}, 4000)
    try:
        st = host.call("vm_install", timeout=2900)
        cache.delete(host.KEY)
        if not st.get("installed") and st.get("qemu") != "":
            raise host.VmError("the tools are there but the machines' folder is not")
        s.installed, s.version, s.root, s.backups = True, st.get("qemu", "")[:20], st.get("root", ""), st.get("backups", "")
        s.save()
        clean = net.clean_before()
        net.first_networks()
        done = net.settle(clean)
        cache.set("vm:install", {"state": "done", "text": "Ready for your first machine." + ("" if done else " Press Apply once so their networks work.")}, 600)
        _tell(uid, "Virtual machines", True, "Ready for your first machine.")
    except host.VmError as e:
        cache.set("vm:install", {"state": "failed", "text": str(e)[:300]}, 86400)
        _tell(uid, "Virtual machines", False, str(e))


def _work(vm, what, kw, by):
    from .models import VmBackup, VmSnapshot
    from .services import machines as M
    if what == "create":
        return M.create(vm, **kw)
    if what == "power":
        M.turn(vm, kw["action"], by)
        return {"start": "It is on.", "restart": "It is on again.", "stop": "It is off."}.get(kw["action"], "Done.")
    if what == "snap":
        M.snap(vm, kw.get("named", ""), kw.get("auto", False), by)
        return "The moment is kept."
    if what == "back":
        M.back_to(VmSnapshot.objects.get(pk=kw["id"], vm=vm), by)
        return "It is back at that moment."
    if what == "snap_rm":
        M.drop_snap(VmSnapshot.objects.get(pk=kw["id"], vm=vm))
        return "The moment is gone."
    if what == "backup":
        M.backup(vm, kw.get("auto", False), by)
        return "The backup is ready."
    if what == "restore":
        was = vm.wanted
        M.restore(VmBackup.objects.get(pk=kw["id"]), vm, by)
        if (was or kw.get("start")) and kw.get("settled", True):
            M.turn(vm, "start", by)
        return "It is restored."
    if what == "rescue":
        r = M.rescue(vm, kw["task"], kw.get("user", ""), kw.get("password", ""), by)
        return ("Its files are open: sign in on its screen." if r["open"] else "Done.") if r["ok"] else "Not solved: " + "; ".join(r["notes"])
    if what == "rescue_end":
        M.rescue_end(vm, by)
        return "It starts normally again."
    raise ValueError(what)


@shared_task(ignore_result=True, soft_time_limit=8 * 3600, time_limit=8 * 3600 + 60)
def work(vm_id, label, what, uid=None, by="", **kw):
    from .models import Vm
    from .services import machines as M
    from .services.host import VmError
    vm = Vm.objects.filter(pk=vm_id).first()
    if vm is None:
        return
    error = ""
    try:
        text = _work(vm, what, kw, by)
        if not kw.get("auto"):
            _tell(uid, f"{vm}: {label.lower()}", True, text, vm)
    except VmError as e:
        error = str(e)
    except Exception:                                    # noqa: BLE001
        log.exception("%s of %s", what, vm.name)
        error = "Something went wrong: see System › Error log."
    finally:
        M.end(vm, error)
    if error:
        if what == "create" and not Vm.objects.filter(pk=vm_id, made=True).exists():
            M.say(vm, f"It could not be made: {error}", "bad", by)
        elif what != "backup":
            M.say(vm, f"{label}: {error}", "bad", by)
        _tell(uid, f"{vm}: {label.lower()}", False, error, vm)


def queue(vm, label, what, request=None, **kw):
    """Mark it busy and start the work. Raises VmError when it is busy with something else."""
    from .services import machines as M
    M.begin(vm, label)
    try:
        work.delay(str(vm.pk), label, what, uid=request.user.pk if request else None, by=request.user.get_username() if request else "", **kw)
    except Exception:
        M.end(vm, "The box could not start the work.")
        raise


@shared_task(ignore_result=True, soft_time_limit=8 * 3600, time_limit=8 * 3600 + 60)
def fetch(file_id, uid=None, vm_id=None, login=None, settled=True, by=""):
    """Download a system or a disc — and make the machine that waits for it."""
    from .models import Vm, VmFile
    from .services import machines as M
    from .services.host import VmError
    f = VmFile.objects.get(pk=file_id)
    vm = Vm.objects.filter(pk=vm_id).first() if vm_id else None
    try:
        if f.status != "ready":
            f = M.fetch(f)
        if vm is None:
            _tell(uid, f.title, True, "It is on the box.", link="/vm/media/")
    except VmError as e:
        if vm:
            M.end(vm, f"{f.title} could not be downloaded: {e}")
            M.say(vm, f"{f.title} could not be downloaded: {e}", "bad", by)
        _tell(uid, f.title, False, str(e), vm, link="" if vm else "/vm/media/")
        return
    if vm:
        Vm.objects.filter(pk=vm.pk).update(busy="Making its disk")
        work(str(vm.pk), "Making it", "create", uid=uid, by=by, login=login, image=f.file, settled=settled)


@shared_task(ignore_result=True, soft_time_limit=6 * 3600, time_limit=6 * 3600 + 60)
def take_upload(file_id, path, uid=None):
    from .models import VmFile
    from .services.host import VmError, call
    f = VmFile.objects.get(pk=file_id)
    try:
        r = call("vm_import", timeout=6 * 3600, path=path, file=f.file)
        VmFile.objects.filter(pk=f.pk).update(status="ready", bytes=r["bytes"], gb=r.get("gb", 0), note="")
        _tell(uid, f.title, True, "It is ready to use.", link="/vm/media/")
    except VmError as e:
        VmFile.objects.filter(pk=f.pk).update(status="failed", note=str(e)[:300])
        _tell(uid, f.title, False, str(e), link="/vm/media/")


@shared_task(ignore_result=True, soft_time_limit=1600, time_limit=1700)
def drill(backup_id, uid=None):
    from .models import VmBackup
    from .services import machines as M
    from .services.host import VmError
    b = VmBackup.objects.filter(pk=backup_id, status="ready").first()
    if b is None:
        return
    try:
        M.drill(b)
        _tell(uid, f"Start test of {b.title}", b.drill != "bad", b.drill_note, link="/vm/backups/")
    except VmError as e:
        VmBackup.objects.filter(pk=b.pk).update(drill_note=str(e)[:200])
        _tell(uid, f"Start test of {b.title}", False, str(e), link="/vm/backups/")


@shared_task(ignore_result=True, soft_time_limit=280, time_limit=300)
def minute():
    from apps.core.modules import is_enabled

    from .models import VmSettings
    from .services import machines as M
    if not is_enabled("vm") or not VmSettings.get().installed:
        return
    M.tick(queue)


@shared_task(ignore_result=True, soft_time_limit=1700, time_limit=1800)
def nightly():
    """Empty the bin, and start one new copy to prove it."""
    from apps.core.modules import is_enabled

    from .models import VmSettings
    from .services import machines as M
    from .services.host import VmError, call
    s = VmSettings.get()
    if not is_enabled("vm") or not s.installed:
        return
    try:
        call("vm_trash", timeout=700, action="empty", days=s.bin_days)
    except VmError as e:
        log.warning("bin: %s", e)
    b = M.next_drill() if s.drills else None
    if b:
        drill(str(b.pk))
