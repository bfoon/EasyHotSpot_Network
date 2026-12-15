"""
Keep the box awake and steady.

A hotspot box is a router: it must never sleep, never blank into something that looks switched off, never let a
power-saving feature drop a network link, and when something does go badly wrong it should come back by itself
instead of sitting frozen until somebody pulls the plug.  Everything here is a small, well-known setting; the
agent (root) applies them at start and the Box health page shows each one.

    facts(runner, root)      what this box has and how it is set (sysfs, /proc, ethtool, systemctl)
    status(facts)            one line per protection: on / off / not needed, and whether it needs a restart
    plan(keys, facts)        (files, cmds) that switch those protections on
    undo(key, facts)         (files, removed files, cmds) for the protections that can be switched off again
    cpu_note(model)          a processor family known to freeze with deep sleep states, or None
"""
import json
import os
import re
import time
from pathlib import Path

SLEEP_UNITS = ("sleep.target", "suspend.target", "hibernate.target", "hybrid-sleep.target",
               "suspend-then-hibernate.target")

LOGIND = "/etc/systemd/logind.conf.d/90-easyhotspot.conf"
LOGIND_TEXT = """# EasyHotSpot: a hotspot box never sleeps — not when a laptop lid closes, a sleep key is pressed or nobody
# has typed anything for a while.  (The power button still shuts down cleanly.)
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
"""
SLEEPCONF = "/etc/systemd/sleep.conf.d/90-easyhotspot.conf"
SLEEPCONF_TEXT = """# EasyHotSpot: no suspend or hibernate on this box, whoever asks
[Sleep]
AllowSuspend=no
AllowHibernation=no
AllowSuspendThenHibernate=no
AllowHybridSleep=no
"""
JOURNALD = "/etc/systemd/journald.conf.d/90-easyhotspot.conf"
JOURNALD_TEXT = """# EasyHotSpot: keep the log across restarts (Box health reads how the last start ended), capped in size
[Journal]
Storage=persistent
SystemMaxUse=200M
MaxRetentionSec=2month
"""
SYSCTL = "/etc/sysctl.d/91-easyhotspot-steady.conf"
SYSCTL_TEXT = """# EasyHotSpot: restart 10 s after a kernel crash instead of sitting frozen; keep the hotspot in memory
kernel.panic = 10
vm.swappiness = 10
"""
USB_MODPROBE = "/etc/modprobe.d/ehs-usb-power.conf"
USB_MODPROBE_TEXT = "# EasyHotSpot: USB network adapters and disks stay powered\noptions usbcore autosuspend=-1\n"
UDEV = "/etc/udev/rules.d/90-ehs-power.rules"
UDEV_TEXT = """# EasyHotSpot: devices stay at full power.  USB autosuspend drops USB network adapters and freezes USB disks;
# runtime power management on some network cards stops the link until the cable is pulled.
ACTION=="add", SUBSYSTEM=="usb", TEST=="power/control", ATTR{power/control}="on"
ACTION=="add", SUBSYSTEM=="net", KERNEL!="lo", TEST=="device/power/control", ATTR{device/power/control}="on"
"""
WATCHDOG = "/etc/systemd/system.conf.d/90-easyhotspot-watchdog.conf"
WATCHDOG_TEXT = """# EasyHotSpot: if the whole box freezes, the watchdog restarts it within a minute (paid customers are let back
# in automatically after the restart)
[Manager]
RuntimeWatchdogSec=60s
RebootWatchdogSec=5min
"""
SOFTDOG = "/etc/modules-load.d/ehs-softdog.conf"
GRUB = "/etc/default/grub.d/90-easyhotspot.cfg"

# systemd drop-ins: who restarts by itself, who is protected when memory runs out, who gives way
DROPIN_NAME = "90-easyhotspot-steady.conf"
DROPINS = {
    # the agent pings systemd every 10 s while it can still serve logins; stuck for 5 minutes → restarted
    "ehs-agent.service": "[Service]\nOOMScoreAdjust=-900\nWatchdogSec=300\nNotifyAccess=main\n",
    "dnsmasq.service": "[Unit]\nStartLimitIntervalSec=0\n[Service]\nRestart=on-failure\nRestartSec=2\n"
                       "OOMScoreAdjust=-800\n",
    "ehs-radius.service": "[Service]\nOOMScoreAdjust=-500\n",
    "ehs-web.service": "[Service]\nOOMScoreAdjust=-300\n",
    "ehs-worker-fast.service": "[Service]\nOOMScoreAdjust=-300\n",
    "nginx.service": "[Unit]\nStartLimitIntervalSec=0\n[Service]\nRestart=on-failure\nRestartSec=2\n"
                     "OOMScoreAdjust=-300\n",
    "redis-server.service": "[Service]\nOOMScoreAdjust=-300\n",
    "postgresql@.service": "[Service]\nOOMScoreAdjust=-300\n",
    # the IDS gives way first: capped memory, lower CPU and disk share (in IPS mode it fails open)
    "ehs-suricata.service": "[Service]\nMemoryHigh=40%\nMemoryMax=55%\nOOMScoreAdjust=600\nCPUWeight=40\n"
                            "IOWeight=40\n",
    "ehs-ai-worker.service": "[Service]\nOOMScoreAdjust=400\nCPUWeight=40\n",
    # the call server (EHS Talk) comes back by itself after a crash, like the DNS and web servers
    "asterisk.service": "[Unit]\nStartLimitIntervalSec=0\n[Service]\nRestart=on-failure\nRestartSec=5\n",
}

# the protections, in the order the page shows them; AUTO ones the agent keeps on by itself
KEYS = ("sleep", "screen", "usb", "nic", "services", "panic", "journal", "watchdog", "cstate", "aspm")
AUTO = ("sleep", "screen", "usb", "nic", "services", "panic", "journal", "watchdog")
REBOOT = ("cstate", "aspm")
UNDO = ("watchdog", "cstate", "aspm")

# processor families that freeze with deep C-states under Linux (Bay Trail, Braswell / Cherry Trail)
FREEZY_CPU = re.compile(
    r"\b(J1800|J1850|J1900|J2850|J2900|N28\d\d|N29[1-4]0|N35[1-4]0|Z3[67]\d\d|"
    r"N3000|N3010|N3050|N3060|N3150|N3160|N3700|N3710|J3060|J3160|J3710|x[57]-Z8\d{3})\b")
FLAKY_ASPM = ("r8169", "r8168", "r8125", "igc", "alx", "atl1c")     # cards with known link drops on ASPM


def cpu_note(model):
    m = FREEZY_CPU.search(model or "")
    if not m:
        return None
    return (f"The {m.group(1)} processor family is known to freeze under Linux when it goes into deep sleep states "
            "between jobs. Limiting them (intel_idle.max_cstate=1) is the standard fix; it takes effect after a "
            "restart.")


EVENTS = os.path.join(os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot"), "health-events.jsonl")
IDLE_LOCKUP = re.compile(r"(soft lockup|stuck for \d+s).*\[swapper/\d+|rcu.*\bidle\b.*stall", re.I)


def evidence(root="/", now=None, days=30):
    """What this box went through lately (Box health's events). A box that freezes needs the deep-sleep limit
    whatever its processor's name — the list of known families is only where it starts."""
    now = now or time.time()
    out = {"lockups": 0, "stalls": 0, "disk": 0, "last": 0, "week_lockups": 0, "idle_lockups": 0, "sudden": 0}
    for line in _read(root, EVENTS).splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        at = e.get("at") or 0
        if not isinstance(at, (int, float)) or at < now - days * 86400:
            continue
        k = e.get("kind")
        if k == "lockup":
            out["lockups"] += 1
            out["week_lockups"] += at >= now - 7 * 86400
            # stuck in the idle task ("[swapper/1:0]"): the processor froze asleep — the deep-sleep freeze itself
            out["idle_lockups"] += bool(IDLE_LOCKUP.search(str(e.get("line") or "")))
        elif k == "boot" and e.get("severity") == "critical" and e.get("cause") not in ("clean", "power_key"):
            out["sudden"] += 1                                         # stopped suddenly: off, or frozen hard
        elif k == "stall" and e.get("severity") == "critical":       # stood still for over a minute
            out["stalls"] += 1
        elif k in ("io", "disk"):
            out["disk"] += 1
        else:
            continue
        out["last"] = max(out["last"], at)
    return out


def freezes(f):
    """Why this box needs the deep-sleep limit from what it went through, or "" (never in a virtual machine: there
    the host decides, and a paused VM looks like a freeze)."""
    ev = f.get("evidence") or {}
    if f.get("virt", "none") != "none":
        return ""
    if ev.get("lockups") or ev.get("stalls", 0) >= 2:
        when = time.strftime("%d %b %H:%M", time.localtime(ev["last"])) if ev.get("last") else ""
        bits = [f"the processor locked up {ev['lockups']} time{'s' if ev['lockups'] != 1 else ''}"
                + (" — stuck while idle, the deep-sleep freeze itself" if ev.get("idle_lockups") else "")
                if ev.get("lockups") else "",
                f"it stood still {ev['stalls']} time{'s' if ev['stalls'] != 1 else ''}" if ev.get("stalls") else "",
                f"it stopped suddenly {ev['sudden']} time{'s' if ev['sudden'] != 1 else ''}" if ev.get("sudden") else ""]
        return ("This box froze in the last 30 days — " + " and ".join(b for b in bits if b)
                + (f" (last: {when})" if when else "") + ". Limiting the processor's deep sleep states "
                "(intel_idle.max_cstate=1 processor.max_cstate=1) ends most such freezes; it takes effect after a "
                "restart.")
    return ""


def _read(root, path, default=""):
    try:
        return (Path(root) / path.lstrip("/")).read_text().strip()
    except OSError:
        return default


def _exists(root, path):
    return (Path(root) / path.lstrip("/")).exists()


def _masked(root, unit):
    p = Path(root) / "etc/systemd/system" / unit
    try:
        return os.path.realpath(p) == "/dev/null" or (p.is_symlink() and os.readlink(p) == "/dev/null")
    except OSError:
        return False


def nics(root="/"):
    """Physical network cards: [{name, driver, usb, wireless, pci_power, aspm}]"""
    out = []
    base = Path(root) / "sys/class/net"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        dev = base / name / "device"
        if name == "lo" or not dev.exists():
            continue
        try:
            driver = os.path.basename(os.readlink(dev / "driver"))
        except OSError:
            driver = ""
        try:
            real = os.path.realpath(dev)
        except OSError:
            real = ""
        aspm = {}
        for f in ("l0s_aspm", "l1_aspm", "l1_1_aspm", "l1_2_aspm"):
            try:
                aspm[f] = (dev / "link" / f).read_text().strip()
            except OSError:
                pass
        out.append({"name": name, "driver": driver, "usb": "/usb" in real,
                    "wireless": (base / name / "wireless").exists() or (base / name / "phy80211").exists(),
                    "pci_power": _read(root, f"/sys/class/net/{name}/device/power/control"),
                    "aspm": aspm})
    return out


def _eee(runner, name):
    rc, out, _ = runner.run(f"ethtool --show-eee {name} 2>/dev/null", timeout=5)
    m = re.search(r"EEE status:\s*(\w+)", out or "")
    return (m.group(1).lower() if m else "n/a")      # enabled / disabled / not (supported) / n/a


def facts(runner, root="/"):
    f = {"root": root}
    f["logind"] = _read(root, LOGIND) == LOGIND_TEXT.strip()
    f["sleep_masked"] = all(_masked(root, u) for u in SLEEP_UNITS[1:4])
    f["sleepconf"] = _exists(root, SLEEPCONF)
    f["consoleblank"] = _read(root, "/sys/module/kernel/parameters/consoleblank", "0")
    f["usb_autosuspend"] = _read(root, "/sys/module/usbcore/parameters/autosuspend", "-1")
    f["usb_rules"] = _exists(root, UDEV) and _exists(root, USB_MODPROBE)
    f["nics"] = nics(root)
    for n in f["nics"]:
        n["eee"] = _eee(runner, n["name"]) if not n["wireless"] else "n/a"
        if n["wireless"]:
            rc, out, _ = runner.run(f"iw dev {n['name']} get power_save 2>/dev/null", timeout=5)
            n["power_save"] = "on" if "Power save: on" in (out or "") else "off"
    f["dropins"] = {u: _read(root, f"/etc/systemd/system/{u}.d/{DROPIN_NAME}") == t.strip()
                    for u, t in DROPINS.items()}
    f["panic"] = _read(root, "/proc/sys/kernel/panic", "0")
    f["journal_persistent"] = _exists(root, "/var/log/journal") and _exists(root, JOURNALD)
    f["watchdog_dev"] = _exists(root, "/dev/watchdog0") or _exists(root, "/dev/watchdog")
    f["watchdog_name"] = _read(root, "/sys/class/watchdog/watchdog0/identity")
    f["watchdog_conf"] = _exists(root, WATCHDOG)
    rc, out, _ = runner.run("systemctl show -p RuntimeWatchdogUSec --value 2>/dev/null", timeout=5)
    f["watchdog_live"] = (out or "").strip() not in ("", "0", "infinity")
    f["cmdline"] = _read(root, "/proc/cmdline")
    f["grub"] = _read(root, GRUB)
    f["has_grub"] = _exists(root, "/usr/sbin/update-grub") or _exists(root, "/sbin/update-grub")
    model = re.search(r"^model name\s*:\s*(.+)$", _read(root, "/proc/cpuinfo"), re.M)
    f["cpu"] = model.group(1).strip() if model else ""
    f["cpu_note"] = cpu_note(f["cpu"])
    mem = re.search(r"^MemTotal:\s+(\d+)", _read(root, "/proc/meminfo"), re.M)
    f["ram_mb"] = int(mem.group(1)) // 1024 if mem else 0
    swap = re.search(r"^SwapTotal:\s+(\d+)", _read(root, "/proc/meminfo"), re.M)
    f["swap_mb"] = int(swap.group(1)) // 1024 if swap else 0
    f["virt"] = (runner.run("systemd-detect-virt 2>/dev/null", timeout=5)[1] or "none").strip() or "none"
    f["evidence"] = evidence(root)
    return f


def _grub_has(f, word):
    return word in (f.get("grub") or "")


def status(f):
    """[{key, title, ok, detail, reboot, auto, can_undo}] — ok None means not needed on this box."""
    rows = []

    def row(key, title, ok, detail, pending=False):
        rows.append({"key": key, "title": title, "ok": ok, "detail": detail, "pending_reboot": pending,
                     "reboot": key in REBOOT, "auto": key in AUTO, "can_undo": key in UNDO})

    row("sleep", "Never sleeps", f["logind"] and f["sleep_masked"],
        "Suspend and hibernate are switched off; a closing lid, a sleep key or idleness are ignored."
        if f["logind"] and f["sleep_masked"] else
        "The box may still suspend (a lid, a sleep key, idleness or a desktop power setting).")
    row("screen", "Screen stays on", f["consoleblank"] == "0" or bool(f.get("screen_done")),
        "The console screen never goes black, so a working box never looks switched off."
        if f["consoleblank"] == "0" or f.get("screen_done") else
        f"The console goes black after {int(f['consoleblank'] or 0) // 60 or f['consoleblank']} minute(s) — the "
        "box looks asleep while it works.")
    usb_ok = f["usb_autosuspend"] in ("-1", "") and f["usb_rules"]
    row("usb", "USB stays powered", usb_ok,
        "USB network adapters and disks are never put to sleep." if usb_ok else
        "Linux may power down idle USB devices — a USB network adapter then drops its link.")
    bad = []
    for n in f["nics"]:
        if n["eee"] == "enabled":
            bad.append(f"{n['name']}: energy-saving Ethernet (EEE) is on")
        if n["pci_power"] == "auto":
            bad.append(f"{n['name']}: the card may power down")
        if n.get("power_save") == "on":
            bad.append(f"{n['name']}: Wi-Fi power saving is on")
        if any(v == "1" for v in n["aspm"].values()):
            bad.append(f"{n['name']}: PCIe link power saving (ASPM) is on")
    row("nic", "Network cards at full power", not bad if f["nics"] else None,
        "; ".join(bad) if bad else ("Energy-saving Ethernet, card power-down and link power saving are off on "
                                    + ", ".join(n["name"] for n in f["nics"]) + "." if f["nics"] else
                                    "No physical network card found."))
    svc_ok = all(f["dropins"].values())
    row("services", "Services restart and are protected", svc_ok,
        "The DNS/DHCP server and web server restart by themselves; when memory runs out Linux stops the IDS "
        "first and the hotspot last." if svc_ok else
        "Some services do not restart by themselves, and the hotspot is not protected when memory runs out.")
    row("panic", "Restarts after a crash", f["panic"] not in ("0", ""),
        "After a kernel crash the box restarts within 10 s instead of sitting frozen."
        if f["panic"] not in ("0", "") else "After a kernel crash the box would stay frozen until somebody "
                                            "pulls the plug.")
    row("journal", "Keeps its log across restarts", f["journal_persistent"],
        "The system log survives a restart, so Box health can tell how the last run ended."
        if f["journal_persistent"] else "The system log is lost on every restart: the cause of a freeze can't "
                                        "be found afterwards.")
    if f["watchdog_conf"]:
        live = f["watchdog_live"]
        wd_detail = (f"The watchdog ({f['watchdog_name'] or 'kernel software watchdog'}) restarts the box within a "
                     "minute if it freezes completely." if live else
                     "Set; it takes effect when systemd reloads (now, or at the next start).")
    else:
        wd_detail = ("A frozen box stays frozen until somebody pulls the plug. "
                     + (f"This box has a hardware watchdog ({f['watchdog_name']}) ready to use."
                        if f["watchdog_dev"] else "The kernel's software watchdog can be used."))
    row("watchdog", "Restarts itself if it freezes", f["watchdog_conf"], wd_detail)
    froze = freezes(f)
    if f["cpu_note"] or froze or _grub_has(f, "intel_idle.max_cstate"):
        on = _grub_has(f, "intel_idle.max_cstate")
        row("cstate", "Processor deep sleep limited", on, f["cpu_note"] or froze or "Deep C-states are limited.",
            pending=on and "intel_idle.max_cstate" not in f["cmdline"])
    elif f.get("virt", "none") != "none" and (f.get("evidence") or {}).get("lockups"):
        row("cstate", "Processor deep sleep limited", None,
            f"Not for a virtual machine ({f['virt']}): when it stands still or its processor \"locks up\", the host "
            "paused it or gave it too little processor time — look at the host.")
    else:
        row("cstate", "Processor deep sleep limited", None,
            f"Not needed: {f['cpu'] or 'this processor'} is not a family known to freeze, and this box has not "
            "frozen.")
    flaky = [n for n in f["nics"] if n["driver"] in FLAKY_ASPM]
    ev = f.get("evidence") or {}
    froze_pci = f.get("virt", "none") == "none" and (ev.get("lockups", 0) >= 2 or (ev.get("lockups") and ev.get("disk"))
                                                     or (ev.get("lockups") and ev.get("sudden")))
    if froze_pci and not flaky and not _grub_has(f, "pcie_aspm=off"):
        on = False
        row("aspm", "PCIe power saving off for good", on,
            "This box froze more than once (or froze and its disk stopped answering): PCIe power saving is a common "
            "cause on small boxes. Off from the first second (pcie_aspm=off); it takes effect after a restart.")
    elif _grub_has(f, "pcie_aspm=off") or flaky:
        on = _grub_has(f, "pcie_aspm=off")
        row("aspm", "PCIe power saving off for good", on,
            ("Switched off from the start (kernel option pcie_aspm=off)." if on else
             "Cards with drivers known for link drops with PCIe power saving: "
             + ", ".join(f"{n['name']} ({n['driver']})" for n in flaky)
             + ". It is switched off at runtime already; this makes it permanent from the first second."),
            pending=on and "pcie_aspm=off" not in f["cmdline"])
    else:
        row("aspm", "PCIe power saving off for good", None, "Not needed for these network cards.")
    return rows


def _grub_text(words):
    words = [w for w in words if w]
    if not words:
        return None
    return ("# EasyHotSpot: kernel options for a box that never freezes (Box health)\n"
            f'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT {" ".join(words)}"\n')


def _grub_words(f, add=(), remove=()):
    have = re.findall(r"(intel_idle\.max_cstate=\d|processor\.max_cstate=\d|pcie_aspm=off)", f.get("grub") or "")
    words = [w for w in have if not any(w.startswith(r) for r in remove)]
    for w in add:
        if w not in words:
            words.append(w)
    return words


def plan(keys, f):
    """(files {path: text}, cmds [shell]) that switch on the given protections."""
    files, cmds = {}, []
    keys = [k for k in keys if k in KEYS]
    if "sleep" in keys:
        files[LOGIND] = LOGIND_TEXT
        files[SLEEPCONF] = SLEEPCONF_TEXT
        if not f.get("sleep_masked"):
            cmds.append("systemctl mask " + " ".join(SLEEP_UNITS) + " >/dev/null 2>&1 || true")
        if not f.get("logind"):
            # logind reads its settings again on reload; restarting it is not needed (and would end logins)
            cmds.append("systemctl kill -s HUP systemd-logind 2>/dev/null || true")
    if "screen" in keys:
        # the console's own escape codes: blank after 0 minutes (never), power down after 0 minutes (never)
        cmds.append("for t in /dev/tty1 /dev/tty2; do [ -w $t ] && printf '\\033[9;0]\\033[14;0]' > $t; done; "
                    "[ -w /sys/module/kernel/parameters/consoleblank ] && "
                    "echo 0 > /sys/module/kernel/parameters/consoleblank; true")
    if "usb" in keys:
        files[USB_MODPROBE] = USB_MODPROBE_TEXT
        files[UDEV] = UDEV_TEXT
        cmds.append("[ -w /sys/module/usbcore/parameters/autosuspend ] && "
                    "echo -1 > /sys/module/usbcore/parameters/autosuspend; "
                    "for p in /sys/bus/usb/devices/*/power/control; do echo on > $p 2>/dev/null; done; true")
    if "nic" in keys:
        for n in f.get("nics", []):
            name = n["name"]
            if not re.match(r"^[A-Za-z0-9_.:-]{1,15}$", name):
                continue
            if n.get("pci_power") == "auto":
                cmds.append(f"echo on > /sys/class/net/{name}/device/power/control 2>/dev/null || true")
            if n.get("eee") == "enabled":
                cmds.append(f"ethtool --set-eee {name} eee off 2>/dev/null || true")
            if n.get("power_save") == "on":
                cmds.append(f"iw dev {name} set power_save off 2>/dev/null || true")
            for a, v in (n.get("aspm") or {}).items():
                if v == "1":
                    cmds.append(f"echo 0 > /sys/class/net/{name}/device/link/{a} 2>/dev/null || true")
        if not f.get("usb_rules"):
            files[UDEV] = UDEV_TEXT
    if "services" in keys:
        for unit, text in DROPINS.items():
            if not f.get("dropins", {}).get(unit):
                files[f"/etc/systemd/system/{unit}.d/{DROPIN_NAME}"] = text
        if any(p.endswith(DROPIN_NAME) for p in files):
            cmds.append("systemctl daemon-reload")
    if "panic" in keys:
        files[SYSCTL] = SYSCTL_TEXT
        cmds.append(f"sysctl -q -p {SYSCTL} || true")
    if "journal" in keys:
        files[JOURNALD] = JOURNALD_TEXT
        if not f.get("journal_persistent"):
            cmds.append("mkdir -p /var/log/journal && systemd-tmpfiles --create --prefix /var/log/journal "
                        ">/dev/null 2>&1; systemctl restart systemd-journald; journalctl --flush >/dev/null 2>&1; "
                        "true")
    if "watchdog" in keys:
        files[WATCHDOG] = WATCHDOG_TEXT
        if not f.get("watchdog_dev"):
            files[SOFTDOG] = "# EasyHotSpot: the kernel's software watchdog (this box has no hardware one)\nsoftdog\n"
            cmds.append("modprobe softdog 2>/dev/null || true")
        if not f.get("watchdog_live"):
            cmds.append("systemctl daemon-reexec")
    grub_add = [w for k, ws in (("cstate", ("intel_idle.max_cstate=1", "processor.max_cstate=1")),
                                ("aspm", ("pcie_aspm=off",))) if k in keys for w in ws]
    if grub_add and f.get("has_grub"):
        files[GRUB] = _grub_text(_grub_words(f, add=grub_add))
        cmds.append("update-grub >/dev/null 2>&1 || true")
    return files, cmds


def undo(key, f):
    """(files to write, paths to remove, cmds) — only for the protections someone may want off again."""
    if key == "watchdog":
        return {}, [WATCHDOG, SOFTDOG], ["systemctl daemon-reexec"]
    if key in ("cstate", "aspm") and f.get("has_grub"):
        text = _grub_text(_grub_words(f, remove=("intel_idle.max_cstate", "processor.max_cstate") if key == "cstate"
                                      else ("pcie_aspm",)))
        cmds = ["update-grub >/dev/null 2>&1 || true"]
        return ({GRUB: text}, [], cmds) if text else ({}, [GRUB], cmds)
    return {}, [], []
