"""Can this box run virtual machines, and how much of it may they have?"""
from django.core.cache import cache

from agent import client as agent

KEY = "vm:check"
MIN_MEM_MB, MIN_CORES, MIN_DISK = 3600, 2, 15 * 1024 ** 3


class VmError(RuntimeError):
    pass


def call(cmd, timeout=60, **args):
    try:
        return agent.call(cmd, timeout=timeout, **args)
    except agent.AgentError as e:
        raise VmError(str(e).replace("internal error in ", "")) from None


def check(fresh=False):
    st = None if fresh else cache.get(KEY)
    if st is None:
        try:
            st = call("vm_check", timeout=30)
        except VmError as e:
            return {"error": str(e)}
        cache.set(KEY, st, 60)
    return st


def gb(mb):
    return f"{mb / 1024:.1f}".rstrip("0").rstrip(".") + " GB"


def verdict(st):
    """→ {"ok", "tight", "rows": [{ok, what, have, need}], "why"}. ok: machines can run here."""
    if st.get("error") or not st:
        return {"ok": False, "tight": False, "rows": [], "why": "The box's root service does not answer: " + st.get("error", "")}
    rows, why = [], []

    def row(ok, what, have, need, stop=""):
        rows.append({"ok": ok, "what": what, "have": have, "need": need})
        if not ok and stop:
            why.append(stop)

    if st["emulate"]:
        row(True, "Processor", "emulated (for tests, very slow)", "")
    elif st["kvm"]:
        row(True, "Processor", f"{st['cpu'] or st['arch']} — virtualization is on", "KVM")
    elif st["virt_flag"]:
        row(False, "Processor", "can do it, but KVM is off", "KVM", "The processor can do it, but the box's KVM driver is not loaded. Restart the box; "
            "if it stays like this, turn virtualization on in the BIOS / UEFI setup.")
    elif st["inside"]:
        row(False, "Processor", f"this box is itself a virtual machine ({st['inside']})", "nested virtualization",
            "This box is itself a virtual machine. Turn on nested virtualization for it (Proxmox: processor type “host”; VMware: “Expose hardware "
            "assisted virtualization”; Hyper-V: ExposeVirtualizationExtensions), then restart it.")
    else:
        name = "AMD-V (SVM)" if st.get("vendor") == "amd" else "Intel VT-x"
        row(False, "Processor", "virtualization is off", name, f"Virtualization is off. Restart the box, open its BIOS / UEFI setup and turn on “{name}”. "
            "A processor without it cannot run virtual machines.")
    if st["arch"] != "x86_64":
        row(False, "Kind of computer", st["arch"], "x86-64", "Virtual machines need a 64-bit Intel or AMD computer.")
    row(st["mem_mb"] >= MIN_MEM_MB, "Memory", gb(st["mem_mb"]), "4 GB or more", f"The box has {gb(st['mem_mb'])} of memory and needs all of it for the hotspot. "
        "Add memory: 4 GB is the least, 8 GB is comfortable.")
    row(st["cores"] >= MIN_CORES, "Processor cores", str(st["cores"]), "2 or more", "One processor core is not enough for the hotspot and a virtual machine.")
    row(st["disk_free"] >= MIN_DISK, "Free disk space", f"{st['disk_free'] / 1024 ** 3:.0f} GB", "15 GB or more",
        f"Only {st['disk_free'] / 1024 ** 3:.0f} GB of disk space are free. Make space (System › Clean-up) or connect another disk.")
    ok = not why
    return {"ok": ok, "tight": ok and st["mem_mb"] < 7600, "rows": rows, "why": " ".join(why)}


def blocker():
    """Asked by System › Modules before the module goes on: "" or why it can't."""
    v = verdict(check(fresh=True))
    return "" if v["ok"] else v["why"]


def reserve_mb(total):
    return max(1024, min(4096, total // 8))                       # as agent/vm.py: what stays the box's


def room(st, state=None):
    """(memory machines may have together, a good size for a new one)"""
    total = st.get("mem_mb") or 0
    can = max(0, total - reserve_mb(total) - 1024)                # and about 1 GB that the box's own programs use now
    now = max(0, (state or {}).get("mem_free_mb", st.get("mem_free_mb", 0)) - reserve_mb(total))
    return can, now
