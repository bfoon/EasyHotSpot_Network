"""Virtual machines on the box — the root side.  The web app never talks to QEMU or KVM: it asks here, and everything
it asks for is checked first.

  * vm_check: can this box run virtual machines at all (processor, KVM, memory, disk) — asked before the module is on;
  * vm_install / vm_settings: QEMU and its tools, the user the machines run as (never root), their folder;
  * a machine is one systemd service, ehs-vm-<name>, in a slice of its own (System › Resources gives that slice its
    share): it starts with the box, shuts down cleanly before the box does, and is started again when it crashes;
  * vm_create / vm_define / vm_power / vm_state / vm_screen: the machine itself;
  * vm_snap: moments to go back to, of a running machine with its memory, or of its disks;
  * vm_backup / vm_restore / vm_drill: full copies made while it runs, and the proof that a copy starts;
  * vm_rescue: a fresh small Linux starts in the machine and looks after its broken disks;
  * vm_delete / vm_trash: a removed machine waits in the bin.

Machines listen on nothing but 127.0.0.1 (their screen, with a password of its own; nginx asks the box who may see it)
and reach only the networks their owner gave them (engine/nft.py)."""
import base64
import json
import os
import re
import secrets
import shutil
import socket
import time
import urllib.parse

CONF = "/etc/easyhotspot/vm.json"
ROOT = "/var/lib/ehs-vm"
RUN = "/run/ehs-vm"
USER = "ehs-vm"
SLICE = "system-ehsvm.slice"                                  # beside the box's own services, so shares count
UNITS = "/etc/systemd/system"
HERE = os.path.dirname(os.path.abspath(__file__))
STOPPER = os.path.join(HERE, "vmstop.py")

NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
FILE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,90}\.(iso|qcow2)$")
STAMP = re.compile(r"^\d{8}-\d{6}$")
TAG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
MAC = re.compile(r"^52:54:00(:[0-9a-f]{2}){3}$")
BRIDGE = re.compile(r"^[a-zA-Z0-9_.-]{1,15}$")
FOLDER = re.compile(r"^/(srv|mnt|media|data|home|var/lib)/[A-Za-z0-9_./-]{1,120}$")
UPLOAD = re.compile(r"^/[A-Za-z0-9_./-]+/vm-uploads/[a-f0-9]{16,40}\.part$")
LOGIN = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
FIRMWARE = ("bios", "uefi", "secure")
ACTIONS = ("start", "stop", "kill", "restart", "reset", "pause", "resume")
CODE = {"uefi": ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
        "secure": ("/usr/share/OVMF/OVMF_CODE_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd")}
PACKAGES = ("qemu-system-x86", "qemu-utils", "ovmf", "swtpm", "genisoimage")
VNC, WS = 5900, 5700                                          # + the machine's number (1–98; 99: the start test)
DRILL = "drill"

LOCK_FREE = {"vm_check", "vm_state", "vm_screen", "vm_log", "vm_files", "vm_fetch_state", "vm_agent"}
OWN = {**{k: "vm-engine" for k in ("vm_install", "vm_settings")}, "vm_fetch": "vm-fetch", "vm_drill": "vm-drill",
       **{k: "vm-files" for k in ("vm_import", "vm_file_rm", "vm_trash")},
       **dict.fromkeys(("vm_create", "vm_define", "vm_power", "vm_snap", "vm_backup", "vm_backup_rm", "vm_restore", "vm_rescue",
                        "vm_password", "vm_disk", "vm_delete"), lambda args: f"vm:{args.get('name', '')}")}
# the emergency buttons never wait behind a slow shutdown or a long copy
OWN["vm_power"] = lambda args: f"vm{'-now' if args.get('action') in ('kill', 'reset', 'pause', 'resume') else ''}:{args.get('name', '')}"


def _dry(self):
    from .core import RecordingRunner
    return isinstance(self.runner, RecordingRunner)


def emulate():
    """Machines without the processor's help: far too slow to work with, for the box's own tests only."""
    return os.environ.get("EHS_VM_EMULATE") == "1"


def conf(self):
    try:
        c = json.loads(self.runner.read(CONF) or "{}")
    except ValueError:
        c = {}
    root = c.get("root") or ROOT
    return {"root": root, "backups": c.get("backups") or f"{root}/backups"}


def _name(name):
    if not NAME.match(name or "") or name in (DRILL, "new"):
        raise ValueError("bad machine name")
    return name


def _home(self, name):
    return f"{conf(self)['root']}/m/{name}"


def unit(name):
    return f"ehs-vm-{name}.service"


def _ok(self, argv, timeout=60, why=""):
    rc, out, err = self.runner.run(argv, timeout=timeout)
    if rc != 0:
        raise RuntimeError(f"{why or argv[0]}: {(err or out or '').strip()[-260:]}")
    return out


def _own(self, *paths):
    self.runner.run(["chown", "-R", f"{USER}:{USER}", *paths], timeout=60)


# ─────────────────────────────── can this box do it ───────────────────────────────
def _read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return ""


def _mem():
    kv = {ln.split(":")[0]: int(ln.split()[1]) // 1024 for ln in _read("/proc/meminfo").splitlines() if ln.count(" ") and ":" in ln}
    return kv.get("MemTotal", 0), kv.get("MemAvailable", 0)


def cmd_vm_check(self):
    """Facts only; apps/vm/services/host.py says what they mean."""
    c = conf(self)
    cpu = _read("/proc/cpuinfo")
    flags = set((re.search(r"^flags\s*:\s*(.*)$", cpu, re.M) or [None, ""])[1].split())
    model = (re.search(r"^model name\s*:\s*(.*)$", cpu, re.M) or [None, ""])[1]
    total, free = _mem()
    where = c["root"]
    while where != "/" and not os.path.isdir(where):
        where = os.path.dirname(where)
    du = shutil.disk_usage(where)
    rc, out, _ = self.runner.run(["qemu-system-x86_64", "--version"], timeout=15)
    ver = (re.search(r"version (\d+\.\d+(?:\.\d+)?)", out or "") or [None, ""])[1]
    virt = self.runner.run(["systemd-detect-virt"], timeout=10)[1].strip()
    return {"arch": os.uname().machine, "cpu": model[:80], "cores": os.cpu_count() or 1,
            "virt_flag": bool(flags & {"vmx", "svm"}), "vendor": "amd" if "AuthenticAMD" in cpu else "intel",
            "kvm": os.path.exists("/dev/kvm"), "emulate": emulate(), "inside": "" if virt in ("", "none") else virt[:30],
            "mem_mb": total, "mem_free_mb": free, "disk_free": du.free, "disk_total": du.total, "root": c["root"],
            "backups": c["backups"], "qemu": ver, "installed": bool(ver) and rc == 0 and os.path.isdir(f"{c['root']}/m"),
            "vhost": os.path.exists("/dev/vhost-net"), "uefi": os.path.exists(CODE["uefi"][0]),
            "secure": os.path.exists(CODE["secure"][0]), "tpm": self.runner.run(["sh", "-c", "command -v swtpm"], timeout=10)[0] == 0}


def _folders(self):
    c = conf(self)
    self.runner.run(["mkdir", "-p", *(f"{c['root']}/{d}" for d in ("m", "iso", "images", "trash")), c["backups"]], timeout=20)
    self.runner.run(["chown", f"{USER}:{USER}", c["root"], c["backups"], *(f"{c['root']}/{d}" for d in ("m", "iso", "images", "trash"))],
                    timeout=20)
    self.runner.run(["chmod", "0711", c["root"]], timeout=10)
    self.runner.run(["chmod", "0700", f"{c['root']}/m", f"{c['root']}/trash", c["backups"]], timeout=10)


def cmd_vm_install(self):
    """QEMU, UEFI, a software TPM and the tool that makes first-boot discs; the user machines run as."""
    if not _dry(self) and not os.path.exists("/dev/kvm"):
        self.runner.run(["sh", "-c", "modprobe kvm_intel 2>/dev/null || modprobe kvm_amd 2>/dev/null; true"], timeout=20)
        if not os.path.exists("/dev/kvm") and not emulate():
            raise RuntimeError("this box's processor does not offer virtualization (no /dev/kvm)")
    if self.runner.run(["sh", "-c", "command -v qemu-system-x86_64 && command -v genisoimage"], timeout=10)[0] != 0 or _dry(self):
        self.runner.run(["apt-get", "update", "-q"], timeout=600)
        _ok(self, ["apt-get", "install", "-y", "-q", "--no-install-recommends", *PACKAGES], 1800, "could not install QEMU")
    if self.runner.run(["id", USER], timeout=10)[0] != 0 or _dry(self):
        self.runner.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", ROOT, "--shell", "/usr/sbin/nologin", USER],
                        timeout=20)
    self.runner.write(f"{UNITS}/{SLICE}", "# EasyHotSpot: every virtual machine runs in here\n[Slice]\nCPUWeight=100\nIOWeight=100\n", 0o644)
    self.runner.write("/etc/modules-load.d/ehs-vm.conf", "vhost_net\ntun\n", 0o644)
    self.runner.run(["sh", "-c", "modprobe vhost_net; modprobe tun; true"], timeout=20)
    _folders(self)
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    return cmd_vm_check(self)


def cmd_vm_settings(self, root="", backups=""):
    """Where machines and their copies live. Machines already made are not moved: only an empty folder set changes."""
    for p in (root, backups):
        if p and (not FOLDER.match(p) or ".." in p):
            raise ValueError("choose a folder under /srv, /mnt, /media, /data, /home or /var/lib")
    old = conf(self)
    root = (root or ROOT).rstrip("/")
    if root != old["root"] and self.runner.listdir(f"{old['root']}/m"):
        raise ValueError("there are machines in the folder of now: it can only change while there are none")
    self.runner.write(CONF, json.dumps({"root": root, "backups": (backups or f"{root}/backups").rstrip("/")}) + "\n", 0o644)
    _folders(self)
    return conf(self)


# ─────────────────────────────── talking to a running machine ───────────────────────────────
class Qmp:
    """One conversation with a machine's monitor. Two sockets: ``qmp`` for looks, ``ops`` for work, so a page never waits
    behind a long job (QEMU talks to one visitor per socket)."""

    def __init__(self, name, sock="qmp", timeout=4):
        self.path, self.timeout = f"{RUN}/{name}/{sock}", timeout

    def __enter__(self):
        self.s = socket.socket(socket.AF_UNIX)
        self.f = None
        try:
            self.s.settimeout(self.timeout)
            self.s.connect(self.path)
            self.f = self.s.makefile("rw")
            self._line()
            self("qmp_capabilities")
        except BaseException:
            self.__exit__()                # QEMU serves its visitors in turn: one who gave up must hang up
            raise
        return self

    def __exit__(self, *a):
        for x in (self.f, self.s):
            try:
                if x is not None:
                    x.close()
            except (OSError, ValueError):
                pass

    def _line(self):
        line = self.f.readline()
        if not line:
            raise OSError("the machine closed its monitor")
        return json.loads(line)

    def __call__(self, cmd, **args):
        self.f.write(json.dumps({"execute": cmd, "arguments": args} if args else {"execute": cmd}) + "\n")
        self.f.flush()
        while True:
            r = self._line()
            if "error" in r:
                raise RuntimeError(r["error"].get("desc", "refused")[:300])
            if "return" in r:
                return r["return"]


def _job(name, job, start, limit):
    """Run a QEMU job to its end; its own error if it fails. QEMU may not answer for a while in the middle of one (it writes
    the machine's memory): then it is asked again. The monitor is free between looks."""
    end = time.monotonic() + limit
    with Qmp(name, "ops", 60) as q:
        start(q)
    while True:
        try:
            with Qmp(name, "ops", 60) as q:
                j = next((x for x in q("query-jobs") if x["id"] == job), None)
                if j is None:
                    return
                if j["status"] == "concluded":
                    q("job-dismiss", id=job)
                    if j.get("error"):
                        raise RuntimeError(j["error"][:300])
                    return
                if time.monotonic() > end:
                    q("job-cancel", id=job)
                    raise RuntimeError("it took too long and was stopped")
        except TimeoutError:
            if time.monotonic() > end:
                raise RuntimeError("the machine does not answer any more") from None
        time.sleep(0.5)


class Guest:
    """The guest agent inside the machine (qemu-guest-agent): its addresses, quiet disks for a copy, passwords."""

    def __init__(self, name, timeout=2):
        self.path, self.timeout = f"{RUN}/{name}/qga", timeout

    def __call__(self, cmd, **args):
        s, f = socket.socket(socket.AF_UNIX), None
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
            n = secrets.randbelow(10 ** 9)
            # 0xFF: throw away what an earlier visitor left half-said
            s.sendall(b"\xff" + json.dumps({"execute": "guest-sync-delimited", "arguments": {"id": n}}).encode() + b"\n")
            f = s.makefile("rb")
            while True:
                line = f.readline()
                if not line:
                    raise OSError("no answer")
                try:
                    if json.loads(line.split(b"\xff")[-1]).get("return") == n:
                        break
                except ValueError:
                    continue
            s.sendall(json.dumps({"execute": cmd, "arguments": args}).encode() + b"\n")
            r = json.loads(f.readline() or b"{}")
        finally:
            if f is not None:
                f.close()
            s.close()
        if "error" in r:
            raise RuntimeError(r["error"].get("desc", "refused")[:200])
        return r.get("return")


def _running(self, name):
    return self.runner.run(["systemctl", "is-active", unit(name)], timeout=10)[1].strip() in ("active", "activating")


# ─────────────────────────────── a machine's command line ───────────────────────────────
def clean(spec):
    """The web side's wishes, checked. Everything on the command line comes from here."""
    s = {"name": spec.get("name"), "os": spec.get("os") if spec.get("os") in ("linux", "windows", "other") else "other"}
    if s["name"] != DRILL:
        _name(s["name"])
    s["slot"] = int(spec.get("slot") or 0)
    if not 1 <= s["slot"] <= 99:
        raise ValueError("bad machine number")
    s["memory_mb"] = int(spec.get("memory_mb") or 0)
    s["cores"] = int(spec.get("cores") or 1)
    if not 128 <= s["memory_mb"] <= 1048576 or not 1 <= s["cores"] <= 128:
        raise ValueError("bad size")
    s["firmware"] = spec.get("firmware") if spec.get("firmware") in FIRMWARE else "bios"
    s["tpm"], s["fast"] = bool(spec.get("tpm")), bool(spec.get("fast", True))
    s["autostart"], s["watchdog"] = bool(spec.get("autostart")), bool(spec.get("watchdog", True))
    s["disks"] = []
    for i, d in enumerate(spec.get("disks") or []):
        gb = int(d.get("gb") or 0)
        if not 1 <= gb <= 16384 or i > 7:
            raise ValueError("bad disk")
        s["disks"].append({"gb": gb})
    if not s["disks"]:
        raise ValueError("a machine needs a disk")
    s["isos"] = [x for x in spec.get("isos") or []][:2]
    if any(not FILE.match(x or "") for x in s["isos"]):
        raise ValueError("bad disc name")
    s["boot_cd"] = bool(spec.get("boot_cd") and s["isos"])
    s["nics"] = []
    for n in (spec.get("nics") or [])[:4]:
        if not MAC.match(n.get("mac") or "") or not BRIDGE.match(n.get("bridge") or ""):
            raise ValueError("bad network card")
        s["nics"].append({"mac": n["mac"], "bridge": n["bridge"]})
    s["seed"] = bool(spec.get("seed"))
    s["rescue"] = bool(spec.get("rescue"))
    return s


def tap(slot, i):
    return f"vmt{slot}n{i}"


def argv(s, home, facts):
    """QEMU's command line. facts: kvm, vhost, direct (the folder's disk takes direct writes), iso folder."""
    kvm, win = facts.get("kvm"), s["os"] == "windows"
    run = f"{RUN}/{s['name']}"
    machine = "q35,vmport=off,accel=" + ("kvm" if kvm else "tcg")
    a = ["/usr/bin/qemu-system-x86_64", "-name", f"guest={s['name']},debug-threads=on", "-nodefaults", "-no-user-config"]
    if s["firmware"] != "bios":
        code = CODE[s["firmware"]][0]
        machine += ",pflash0=code,pflash1=vars" + (",smm=on" if s["firmware"] == "secure" else "")
        a += ["-blockdev", f"driver=raw,node-name=code,read-only=on,file.driver=file,file.filename={code}",
              "-blockdev", f"driver=qcow2,node-name=vars,file.driver=file,file.filename={home}/vars.qcow2"]
        if s["firmware"] == "secure":
            a += ["-global", "driver=cfi.pflash01,property=secure,value=on"]
    cpu = "host" if kvm else "max"
    if kvm and win:
        cpu += ",hv_relaxed,hv_vapic,hv_spinlocks=0x1fff,hv_time"
    a += ["-machine", machine, "-cpu", cpu, "-smp", str(s["cores"]), "-m", f"{s['memory_mb']}M",
          "-rtc", f"base={'localtime' if win else 'utc'},driftfix=slew", "-boot", "menu=on,splash-time=1500,strict=on",
          "-object", "rng-random,id=rng0,filename=/dev/urandom", "-device", "virtio-rng-pci,rng=rng0",
          # memory the machine does not use goes back to the box by itself
          "-device", "virtio-balloon-pci,id=balloon0,free-page-reporting=on",
          "-device", "qemu-xhci,id=usb", "-device", "usb-tablet,bus=usb.0"]
    direct = "on" if facts.get("direct") else "off"
    tail = f"cache.direct={direct},cache.no-flush=off,discard=unmap,detect-zeroes=unmap"
    ide = 0
    if s["rescue"]:
        # the small Linux boots alone; the machine's own disks are plugged in once it runs (two disks made from the same
        # image have the same ids, and it could start from the broken one)
        a += ["-blockdev", f"driver=qcow2,node-name=rescue,file.driver=file,file.filename={home}/rescue.qcow2,{tail}",
              "-device", "virtio-blk-pci,drive=rescue,id=dev-rescue,bootindex=1", "-device", "virtio-scsi-pci,id=rs0",
              "-blockdev", f"driver=raw,node-name=rseed,read-only=on,file.driver=file,file.filename={home}/rescue.iso",
              "-device", "ide-cd,bus=ide.0,drive=rseed"]
    else:
        for i, _d in enumerate(s["disks"]):
            a += ["-blockdev", f"driver=qcow2,node-name=disk{i},file.driver=file,file.filename={home}/disk{i}.qcow2,{tail}"]
            boot = f",bootindex={2 + i}"
            if s["fast"]:
                a += ["-device", f"virtio-blk-pci,drive=disk{i},id=dev-disk{i}{boot}"]
            else:
                a += ["-device", f"ide-hd,bus=ide.{ide},drive=disk{i},id=dev-disk{i}{boot}"]
                ide += 1
        discs = [f"{facts['iso']}/{x}" for x in s["isos"]] + ([f"{home}/seed.iso"] if s["seed"] else [])
        for i, path in enumerate(discs[:max(0, 6 - ide)]):
            boot = f",bootindex={1 if s['boot_cd'] else 20}" if i == 0 and s["isos"] else ""
            a += ["-blockdev", f"driver=raw,node-name=cd{i},read-only=on,file.driver=file,file.filename={path}",
                  "-device", f"ide-cd,bus=ide.{ide},drive=cd{i}{boot}"]
            ide += 1
    for i, n in enumerate(s["nics"]):
        a += ["-netdev", f"tap,id=net{i},ifname={tap(s['slot'], i)},script=no,downscript=no{',vhost=on' if facts.get('vhost') and s['fast'] else ''}",
              "-device", f"{'virtio-net-pci' if s['fast'] else 'e1000e'},netdev=net{i},mac={n['mac']},romfile="]
    a += ["-device", "VGA,vgamem_mb=32",
          "-object", f"secret,id=vnc0,file={home}/vnc.pw",
          "-vnc", f"127.0.0.1:{s['slot']},websocket={WS + s['slot']},password-secret=vnc0",
          "-chardev", f"socket,id=qmp,path={run}/qmp,server=on,wait=off", "-mon", "chardev=qmp,mode=control",
          "-chardev", f"socket,id=ops,path={run}/ops,server=on,wait=off", "-mon", "chardev=ops,mode=control",
          "-device", "virtio-serial-pci", "-chardev", f"socket,id=qga,path={run}/qga,server=on,wait=off",
          "-device", "virtserialport,chardev=qga,name=org.qemu.guest_agent.0",
          "-chardev", f"file,id=log,path={home}/serial.log,append=on", "-serial", "chardev:log"]
    if s["watchdog"]:
        a += ["-device", "i6300esb", "-action", "watchdog=reset"]
    if s["tpm"]:
        a += ["-chardev", f"socket,id=tpm,path={RUN}-tpm/{s['name']}/sock", "-tpmdev", "emulator,id=tpm0,chardev=tpm",
              "-device", "tpm-crb,tpmdev=tpm0"]
    return a + ["-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny", "-msg", "timestamp=on"]


def _q(x):
    return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def unit_text(s, home, facts, writes):
    pre, post = [], []
    for i, n in enumerate(s["nics"]):
        t = tap(s["slot"], i)
        pre += [f"ExecStartPre=-+/usr/sbin/ip link del {t}",
                f"ExecStartPre=+/usr/sbin/ip tuntap add dev {t} mode tap user {USER} vnet_hdr",
                f"ExecStartPre=+/usr/sbin/ip link set {t} master {n['bridge']} up"]
        post.append(f"ExecStopPost=-+/usr/sbin/ip link del {t}")
    tpm = f"ehs-vm-tpm-{s['name']}.service"
    lines = [f"# EasyHotSpot: the virtual machine {s['name']} (written by the box; change it on its page)", "[Unit]",
             f"Description=EasyHotSpot virtual machine {s['name']}", "After=network.target nss-lookup.target",
             *([f"Requires={tpm}", f"After={tpm}"] if s["tpm"] else []),
             # a machine that crashes over and over is left alone: its page offers the way back
             "StartLimitIntervalSec=600", "StartLimitBurst=4", "", "[Service]", "Type=exec", f"User={USER}", f"Group={USER}",
             "SupplementaryGroups=kvm", f"Slice={SLICE}", f"RuntimeDirectory=ehs-vm/{s['name']}", "RuntimeDirectoryMode=0750",
             *pre, "ExecStart=" + " ".join(_q(x) for x in argv(s, home, facts)),
             f"ExecStop=-+/usr/bin/python3 {STOPPER} {RUN}/{s['name']}/ops 100", *post,
             "Restart=on-failure", "RestartSec=5", "TimeoutStopSec=120", "KillMode=mixed", "OOMScoreAdjust=300",
             "LimitMEMLOCK=infinity", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=read-only" if home.startswith("/home/")
             else "ProtectHome=yes", "PrivateTmp=yes", "ProtectKernelTunables=yes", "ProtectControlGroups=yes",
             "RestrictAddressFamilies=AF_UNIX AF_INET AF_NETLINK", "DevicePolicy=closed", "DeviceAllow=/dev/kvm rw",
             "DeviceAllow=/dev/net/tun rw", "DeviceAllow=/dev/vhost-net rw", "DeviceAllow=/dev/urandom r",
             "ReadWritePaths=" + " ".join(writes), "", "[Install]", "WantedBy=multi-user.target", ""]
    return "\n".join(lines)


def tpm_text(name, home):
    return "\n".join([f"# EasyHotSpot: the security chip (TPM 2.0) of the virtual machine {name}", "[Unit]", f"PartOf={unit(name)}", "", "[Service]",
                      f"User={USER}", f"Slice={SLICE}", f"RuntimeDirectory=ehs-vm-tpm/{name}", "ExecStart=/usr/bin/swtpm socket --tpm2 --tpmstate "
                      f"dir={home}/tpm --ctrl type=unixio,path={RUN}-tpm/{name}/sock --terminate", "Restart=on-failure",
                      "NoNewPrivileges=yes", "ProtectSystem=strict", f"ReadWritePaths={home}", ""])


def _direct(folder):
    """Does the folder's disk take direct writes? (Some network folders don't.)"""
    p = os.path.join(folder, f".direct-{secrets.token_hex(4)}")
    try:
        fd = os.open(p, os.O_CREAT | os.O_WRONLY | getattr(os, "O_DIRECT", 0), 0o600)
        os.close(fd)
        return True
    except OSError:
        return False
    finally:
        try:
            os.unlink(p)
        except OSError:
            pass


def _facts(self):
    c = conf(self)
    if _dry(self):
        return {"kvm": True, "vhost": True, "direct": True, "iso": f"{c['root']}/iso"}
    return {"kvm": os.path.exists("/dev/kvm"), "vhost": os.path.exists("/dev/vhost-net"), "direct": _direct(c["root"]),
            "iso": f"{c['root']}/iso"}


def _put(self, s, home=None):
    """The machine's service, as its page says it is now. It counts from the next start."""
    home = home or _home(self, s["name"])
    if not self.runner.read(f"{home}/vnc.pw"):
        self.runner.write(f"{home}/vnc.pw", secrets.token_hex(4), 0o600)          # VNC reads eight characters
    if s["firmware"] != "bios" and not _dry(self) and not os.path.exists(f"{home}/vars.qcow2"):
        src = CODE[s["firmware"]][1]
        _ok(self, ["qemu-img", "convert", "-f", "raw", "-O", "qcow2", src, f"{home}/vars.qcow2"], 60, "UEFI settings")
    if s["tpm"]:
        self.runner.run(["mkdir", "-p", f"{home}/tpm"], timeout=10)
        self.runner.write(f"{UNITS}/ehs-vm-tpm-{s['name']}.service", tpm_text(s["name"], home), 0o644)
    self.runner.write(f"{home}/spec.json", json.dumps(s) + "\n", 0o600)
    self.runner.write(f"{UNITS}/{unit(s['name'])}", unit_text(s, home, _facts(self), [home, conf(self)["backups"]]), 0o644)
    _own(self, home)
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    if s["name"] != DRILL:
        self.runner.run(["systemctl", "enable" if s["autostart"] else "disable", unit(s["name"])], timeout=30)


def spec_of(self, name):
    try:
        return json.loads(self.runner.read(f"{_home(self, _name(name))}/spec.json") or "")
    except ValueError:
        raise ValueError("there is no such machine on the box") from None


# ─────────────────────────────── making one ───────────────────────────────
RECIPES = {
    "docker": (["docker.io"], ["systemctl enable --now docker"]),
    "web": (["nginx"], ["systemctl enable --now nginx"]),
    "postgres": (["postgresql"], ["systemctl enable --now postgresql"]),
    "desktop": (["xfce4", "xfce4-goodies", "lightdm", "firefox-esr|firefox"], ["systemctl set-default graphical.target",
                                                                                 "systemctl restart lightdm"]),
}


def cloud_config(login):
    """What a cloud image does at its first start: its name, its person, the guest agent, and a recipe."""
    pw, user = login.get("password") or "", login.get("user") or "admin"
    if not LOGIN.match(user) or user == "root":
        raise ValueError("a user name is small letters, digits, - or _")
    keys = [k.strip() for k in (login.get("ssh_keys") or "").splitlines() if k.strip()]
    if any(not re.match(r"^(ssh-(ed25519|rsa)|ecdsa-sha2-[a-z0-9-]+|sk-[a-z0-9@.-]+) [A-Za-z0-9+/=]+( [^\n\"'`$\\]{0,200})?$", k) for k in keys):
        raise ValueError("that is not an SSH public key")
    if not pw and not keys:
        raise ValueError("give the person a password or an SSH key")
    person = {"name": user, "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL" if not pw else "ALL=(ALL) ALL",
              "ssh_authorized_keys": keys, "lock_passwd": not pw}
    if login.get("hash"):
        person["passwd"] = login["hash"]
    packages, cmds = ["qemu-guest-agent"], ["systemctl enable --now qemu-guest-agent || true"]
    pk, cm = RECIPES.get(login.get("recipe") or "", ([], []))
    packages += [p.split("|")[0] for p in pk]
    cmds += cm
    script = (login.get("script") or "").replace("\r\n", "\n")[:20000]
    files = []
    if script.strip():
        files.append({"path": "/var/lib/ehs-first-start.sh", "permissions": "0700",
                      "content": script if script.startswith("#!") else "#!/bin/bash\n" + script})
        cmds.append("/var/lib/ehs-first-start.sh > /var/log/ehs-first-start.log 2>&1")
    doc = {"users": [person], "ssh_pwauth": bool(pw), "package_update": True, "packages": packages, "write_files": files,
           "runcmd": [["sh", "-c", c] for c in cmds], "growpart": {"mode": "auto", "devices": ["/"]}}
    return "#cloud-config\n" + json.dumps(doc, indent=1) + "\n"


def _seed(self, home, host, user_data, out):
    d = f"{home}/seed.d"
    self.runner.run(["mkdir", "-p", d], timeout=10)
    self.runner.write(f"{d}/user-data", user_data, 0o600)
    self.runner.write(f"{d}/meta-data", json.dumps({"instance-id": f"ehs-{secrets.token_hex(6)}", "local-hostname": host}) + "\n", 0o600)
    try:
        _ok(self, ["genisoimage", "-quiet", "-output", f"{home}/{out}", "-volid", "cidata", "-joliet", "-rock", f"{d}/user-data", f"{d}/meta-data"],
            60, "first-start disc")
    finally:
        self.runner.run(["rm", "-rf", d], timeout=10)                              # it held a password


def _hash(self, pw):
    if any(c in pw for c in "\n\r\0") or len(pw) > 200:
        raise ValueError("bad password")
    rc, out, err = self.runner.run(["openssl", "passwd", "-6", "-stdin"], input_text=pw + "\n", timeout=15)
    if rc != 0:
        raise RuntimeError("could not prepare the password")
    return (out or "").strip()


def _space(self, need, path):
    if _dry(self):
        return
    free = shutil.disk_usage(path).free
    if free < need + 3 * 1024 ** 3:
        raise RuntimeError(f"not enough disk space: {free // 1024 ** 3} GB are free, and the box keeps 3 GB for itself")


def _size(self, path):
    """How much an image takes at most when it is copied."""
    rc, out, _ = self.runner.run(["qemu-img", "info", "-U", "--output=json", path], timeout=60)
    try:
        d = json.loads(out)
        return int(d.get("actual-size") or 0), int(d.get("virtual-size") or 0)
    except ValueError:
        return 0, 0


def cmd_vm_create(self, name, spec, image="", copy_of="", login=None):
    """image: a downloaded system or an imported disk (…qcow2); copy_of: a stopped machine; neither: empty disks."""
    s = clean({**spec, "name": _name(name)})
    c, home = conf(self), _home(self, name)
    if not _dry(self) and os.path.exists(f"{home}/spec.json"):
        raise ValueError("there is a machine with this name already")
    src = ""
    if copy_of:
        if _running(self, _name(copy_of)) and not _dry(self):
            raise ValueError("shut the machine down first, then copy it")
        src = f"{_home(self, copy_of)}/disk0.qcow2"
    elif image:
        if not FILE.match(image) or not image.endswith(".qcow2"):
            raise ValueError("bad image name")
        src = f"{c['root']}/images/{image}"
    self.runner.run(["mkdir", "-p", home], timeout=10)
    self.runner.run(["chmod", "0700", home], timeout=10)
    try:
        for i, d in enumerate(s["disks"]):
            dst = f"{home}/disk{i}.qcow2"
            one = src if i == 0 else (f"{_home(self, copy_of)}/disk{i}.qcow2" if copy_of else "")
            if one:
                used, size = _size(self, one)
                _space(self, used, c["root"])
                _ok(self, ["qemu-img", "convert", "-O", "qcow2", "-o", "lazy_refcounts=on", one, dst], 3600, "copying the disk")
                if d["gb"] * 1024 ** 3 > size:
                    _ok(self, ["qemu-img", "resize", "-q", dst, f"{d['gb']}G"], 120, "disk size")
                else:
                    d["gb"] = max(1, -(-size // 1024 ** 3)) if size else d["gb"]    # never smaller than what is on it
            else:
                _space(self, 0, c["root"])
                _ok(self, ["qemu-img", "create", "-q", "-f", "qcow2", "-o", "lazy_refcounts=on", dst, f"{d['gb']}G"], 120, "new disk")
        if copy_of and s["firmware"] != "bios" and not _dry(self):
            shutil.copy2(f"{_home(self, copy_of)}/vars.qcow2", f"{home}/vars.qcow2")
        if login:
            login = dict(login)
            if login.get("password"):
                login["hash"] = _hash(self, login["password"])
            _seed(self, home, name, cloud_config(login), "seed.iso")
            s["seed"] = True
        else:
            s["seed"] = False                                    # (a copy has had its first start)
        _put(self, s)
    except Exception:
        self.runner.run(["rm", "-rf", home], timeout=60)
        raise
    return {"spec": s}


def cmd_vm_define(self, name, spec):
    """New settings (memory, processors, discs, networks…). A running machine takes them at its next start."""
    old = spec_of(self, name)
    s = clean({**spec, "name": name, "seed": old.get("seed"), "rescue": old.get("rescue")})
    s["disks"] = old["disks"]
    _put(self, s)
    return {"spec": s, "running": _running(self, name)}


# ─────────────────────────────── power ───────────────────────────────
def reserve_mb(total):
    """Memory that always stays the box's: customers come first."""
    return max(1024, min(4096, total // 8))


def cmd_vm_power(self, name, action):
    if action not in ACTIONS:
        raise ValueError("bad action")
    s = spec_of(self, name) if not _dry(self) else {"memory_mb": 0, "nics": []}
    u = unit(_name(name))
    if action in ("start", "restart"):
        if action == "restart":
            _ok(self, ["systemctl", "stop", u], 150, "shutting down")
        if not _dry(self) and not _running(self, name):
            total, free = _mem()
            if free - s["memory_mb"] < reserve_mb(total):
                raise RuntimeError(f"not enough memory: the machine wants {s['memory_mb']} MB, {free} MB are free and the box keeps "
                                   f"{reserve_mb(total)} MB for the hotspot. Shut another machine down or give this one less.")
            for n in s["nics"]:
                if not os.path.isdir(f"/sys/class/net/{n['bridge']}/bridge"):
                    raise RuntimeError("its network is not on the box yet: press Apply, then start it")
        self.runner.run(["systemctl", "reset-failed", u], timeout=20)
        rc, _o, err = self.runner.run(["systemctl", "start", u], timeout=90)
        if not _dry(self):
            time.sleep(1.2)                                      # a wrong setting ends QEMU at once: say what it said
            if rc != 0 or not _running(self, name):
                _rc, log, _e = self.runner.run(["journalctl", "-u", u, "-n", "12", "--no-pager", "-o", "cat"], timeout=20)
                said = [ln for ln in (log or "").splitlines() if "qemu-system" in ln]
                raise RuntimeError(f"it did not start: {(said[-1] if said else log or err or '').strip()[-280:]}")
    elif action == "stop":
        _ok(self, ["systemctl", "stop", u], 150, "shutting down")
    elif action == "kill":
        self.runner.run(["systemctl", "kill", "--signal=SIGKILL", u], timeout=20)
        self.runner.run(["systemctl", "stop", u], timeout=60)
    elif not _dry(self):
        with Qmp(name, "ops", 15) as q:
            q({"reset": "system_reset", "pause": "stop", "resume": "cont"}[action])
    return {"action": action}


def cmd_vm_state(self, names=None):
    """Every machine at this moment: power, memory, processor time, disk and network counters, its agent's word."""
    c = conf(self)
    names = [n for n in (names or []) if NAME.match(n or "")][:98]
    out = {}
    if names:
        _rc, text, _ = self.runner.run(["systemctl", "show", "--property=Id,ActiveState,SubState,Result,NRestarts,MemoryCurrent,CPUUsageNSec,"
                                        "ExecMainStartTimestampMonotonic", *[unit(n) for n in names]], timeout=20)
        for block in (text or "").strip().split("\n\n"):
            kv = dict(ln.split("=", 1) for ln in block.splitlines() if "=" in ln)
            n = (kv.get("Id") or "")[7:-8]
            if n in names:
                num = lambda k: int(kv[k]) if (kv.get(k) or "").isdigit() and int(kv[k]) < 2 ** 62 else 0       # noqa: E731
                out[n] = {"active": kv.get("ActiveState", ""), "result": kv.get("Result", ""), "restarts": num("NRestarts"),
                          "mem": num("MemoryCurrent"), "cpu_ns": num("CPUUsageNSec"), "since": num("ExecMainStartTimestampMonotonic") // 1000000}
    for n, r in out.items():
        r["power"] = {"active": "running", "activating": "starting", "deactivating": "stopping", "failed": "crashed"}.get(r["active"], "off")
        home = f"{c['root']}/m/{n}"
        try:
            r["disk"] = sum(os.stat(f"{home}/{f}").st_blocks * 512 for f in os.listdir(home) if f.endswith(".qcow2"))
        except OSError:
            r["disk"] = 0
        if r["power"] != "running" or _dry(self):
            continue
        try:
            with Qmp(n, timeout=2) as q:
                st = q("query-status")["status"]
                r["power"] = {"paused": "paused", "guest-panicked": "crashed", "io-error": "disk-full"}.get(st, "running")
                rd = wr = 0
                for b in q("query-blockstats"):
                    rd += b["stats"]["rd_bytes"]
                    wr += b["stats"]["wr_bytes"]
                r["io"] = [rd, wr]
        except (OSError, RuntimeError, ValueError, KeyError):
            pass
        rx = tx = 0
        try:
            slot = json.loads(_read(f"{home}/spec.json") or "{}").get("slot", 0)
        except ValueError:
            slot = 0
        for i in range(4):                                       # the box's side of the cable: what it sends, the machine gets
            base = f"/sys/class/net/{tap(slot, i)}/statistics"
            rx += int(_read(f"{base}/tx_bytes") or 0)
            tx += int(_read(f"{base}/rx_bytes") or 0)
        r["net"] = [rx, tx]
    total, free = _mem()
    up = float((_read("/proc/uptime") or "0").split()[0])
    return {"machines": out, "mem_mb": total, "mem_free_mb": free, "reserve_mb": reserve_mb(total), "uptime": int(up)}


def cmd_vm_agent(self, name):
    """Does the guest agent answer, and which addresses has the machine?"""
    g = Guest(_name(name))
    try:
        g("guest-ping")
    except (OSError, RuntimeError, ValueError):
        return {"ok": False, "ips": []}
    ips, host = [], ""
    try:
        for i in g("guest-network-get-interfaces") or []:
            ips += [x["ip-address"] for x in i.get("ip-addresses") or [] if x.get("ip-address-type") == "ipv4"
                    and not x["ip-address"].startswith(("127.", "169.254."))]
        o = g("guest-get-osinfo") or {}
        host = (o.get("pretty-name") or "")[:80]
    except (OSError, RuntimeError, ValueError, KeyError):
        pass
    return {"ok": True, "ips": ips[:8], "os": host}


def cmd_vm_screen(self, name, secret=False):
    """A picture of its screen (PNG); secret: the password of its screen, for the page that opens it."""
    home = _home(self, _name(name))
    if secret:
        return {"password": (self.runner.read(f"{home}/vnc.pw") or "").strip()}
    path = f"{home}/screen.png"
    try:
        with Qmp(name, timeout=4) as q:
            q("screendump", filename=path, format="png")
        with open(path, "rb") as fh:
            data = fh.read(4_000_000)
        return {"png": base64.b64encode(data).decode()}
    except (OSError, RuntimeError):
        return {"png": ""}


def cmd_vm_log(self, name, lines=200):
    """What the machine wrote on its serial line, and what the box says about it."""
    n = str(max(10, min(int(lines), 1000)))
    home = _home(self, _name(name))
    serial = self.runner.run(["tail", "-n", n, f"{home}/serial.log"], timeout=15)[1] or ""
    box = self.runner.run(["journalctl", "-u", unit(name), "-n", n, "--no-pager", "-o", "short-iso"], timeout=20)[1] or ""
    return {"serial": re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Z0-9]|[\x00-\x08\x0b-\x1f]", "", serial)[-60000:], "box": box[-30000:]}


# ─────────────────────────────── moments (snapshots) ───────────────────────────────
def _nodes(s):
    return [f"disk{i}" for i in range(len(s["disks"]))] + (["vars"] if s["firmware"] != "bios" else [])


def cmd_vm_snap(self, name, action, tag):
    """make / restore / delete a moment. Running: disks and memory, the machine goes on; off: its disks."""
    if action not in ("make", "restore", "delete") or not TAG.match(tag or ""):
        raise ValueError("bad snapshot")
    s = spec_of(self, name) if not _dry(self) else {"disks": [1], "firmware": "bios"}
    if s.get("rescue"):
        raise ValueError("end the rescue first")
    home, nodes = _home(self, name), _nodes(s)
    on = _running(self, name)
    tag = f"ehs-{tag}"
    if on:
        if action == "make":
            _space(self, s["memory_mb"] * 1048576 // 2, home)
            _job(name, "snap", lambda q: q("snapshot-save", **{"job-id": "snap", "tag": tag, "vmstate": nodes[0], "devices": nodes}), 1800)
        elif action == "delete":
            _job(name, "snap", lambda q: q("snapshot-delete", **{"job-id": "snap", "tag": tag, "devices": nodes}), 1800)
        elif self.runner.run(["sh", "-c", f"qemu-img snapshot -U -l {home}/{nodes[0]}.qcow2 | awk '$2 == \"{tag}\" && $3 != 0 {{f=1}} END {{exit !f}}'"],
                             timeout=60)[0] == 0:
            with Qmp(name, "ops", 15) as q:
                q("stop")
            try:
                _job(name, "snap", lambda q: q("snapshot-load", **{"job-id": "snap", "tag": tag, "vmstate": nodes[0], "devices": nodes}), 1800)
            finally:
                with Qmp(name, "ops", 15) as q:
                    q("cont")
        else:                                                    # a moment without memory: off, back, on
            cmd_vm_power(self, name, "kill")
            _offline(self, home, nodes, "restore", tag)
            cmd_vm_power(self, name, "start")
    else:
        _offline(self, home, nodes, action, tag)
    return {"memory": on}


def _offline(self, home, nodes, action, tag):
    flag = {"make": "-c", "restore": "-a", "delete": "-d"}[action]
    done = []
    for n in nodes:
        rc, _o, err = self.runner.run(["qemu-img", "snapshot", flag, tag, f"{home}/{n}.qcow2"], timeout=1800)
        if rc != 0:
            if action == "make":                                 # all disks or none
                for x in done:
                    self.runner.run(["qemu-img", "snapshot", "-d", tag, f"{home}/{x}.qcow2"], timeout=600)
            if action != "delete":
                raise RuntimeError((err or "").strip()[-240:] or "the snapshot failed")
        done.append(n)


# ─────────────────────────────── copies (backups) ───────────────────────────────
def _copy_dir(self, name, stamp):
    if not STAMP.match(stamp or ""):
        raise ValueError("bad backup")
    return f"{conf(self)['backups']}/{_name(name)}/{stamp}"


def cmd_vm_backup(self, name, stamp):
    """A full, compressed copy of every disk at one moment, while the machine runs. Its file systems are asked to be
    quiet for that moment when the guest agent is there."""
    s = spec_of(self, name) if not _dry(self) else {"disks": [{"gb": 1}], "firmware": "bios", "name": name}
    if s.get("rescue"):
        raise ValueError("end the rescue first")
    home, dst = _home(self, name), _copy_dir(self, name, stamp)
    n = len(s["disks"])
    need = 0
    for i in range(n):
        need += _size(self, f"{home}/disk{i}.qcow2")[0]
    self.runner.run(["mkdir", "-p", dst], timeout=10)
    _space(self, need // 2, dst if not _dry(self) else "/")
    _own(self, os.path.dirname(dst))
    quiet = False
    try:
        if _running(self, name):
            for i in range(n):
                size = _size(self, f"{home}/disk{i}.qcow2")[1]
                _ok(self, ["qemu-img", "create", "-q", "-f", "qcow2", f"{dst}/disk{i}.qcow2", str(size)], 60, "backup file")
            _own(self, dst)
            g = Guest(name, 20)
            with Qmp(name, "ops", 60) as q:
                try:
                    for i in range(n):
                        q("blockdev-add", **{"driver": "qcow2", "node-name": f"bk{i}", "file": {"driver": "file", "filename": f"{dst}/disk{i}.qcow2"}})
                    try:
                        g("guest-fsfreeze-freeze")
                        quiet = True
                    except (OSError, RuntimeError, ValueError):
                        pass
                    try:
                        q("transaction", actions=[{"type": "blockdev-backup", "data": {
                            "job-id": f"bk{i}", "device": f"disk{i}", "target": f"bk{i}", "sync": "full", "compress": True,
                            "auto-dismiss": False}} for i in range(n)])
                    finally:
                        if quiet:
                            try:
                                g("guest-fsfreeze-thaw")
                            except (OSError, RuntimeError, ValueError):
                                pass
                except Exception:
                    _drop(q, n)
                    raise
            try:
                for i in range(n):
                    _job(name, f"bk{i}", lambda q: None, 6 * 3600)
            finally:
                with Qmp(name, "ops", 60) as q:
                    _drop(q, n)
        else:
            for i in range(n):
                _ok(self, ["qemu-img", "convert", "-c", "-O", "qcow2", f"{home}/disk{i}.qcow2", f"{dst}/disk{i}.qcow2"], 6 * 3600, "copying")
        if not _dry(self):
            for f in ("vars.qcow2", "seed.iso"):
                if os.path.exists(f"{home}/{f}"):
                    shutil.copy2(f"{home}/{f}", f"{dst}/{f}")
            if os.path.isdir(f"{home}/tpm"):
                shutil.copytree(f"{home}/tpm", f"{dst}/tpm", dirs_exist_ok=True)
        for i in range(n):
            _ok(self, ["qemu-img", "check", "-q", f"{dst}/disk{i}.qcow2"], 3600, "the copy is damaged")
        self.runner.write(f"{dst}/spec.json", json.dumps(s) + "\n", 0o600)
    except Exception:
        self.runner.run(["rm", "-rf", dst], timeout=300)
        raise
    _own(self, dst)
    size = 0 if _dry(self) else sum(os.stat(f"{dst}/{f}").st_blocks * 512 for f in os.listdir(dst))
    return {"bytes": size, "quiet": quiet, "spec": s}


def _drop(q, n):
    for i in range(n):
        for cmd, kw in (("job-cancel", {"id": f"bk{i}"}), ("job-dismiss", {"id": f"bk{i}"}), ("blockdev-del", {"node-name": f"bk{i}"})):
            try:
                q(cmd, **kw)
            except (RuntimeError, OSError):
                pass


def cmd_vm_backup_rm(self, name, stamp):
    self.runner.run(["rm", "-rf", _copy_dir(self, name, stamp)], timeout=600)
    return {}


def cmd_vm_restore(self, name, source, stamp, spec):
    """Put a copy back: over the machine it came from (what is there now waits in the bin), or as a new machine."""
    s = clean({**spec, "name": _name(name)})
    src, home = _copy_dir(self, source, stamp), _home(self, name)
    if not _dry(self) and not os.path.exists(f"{src}/spec.json"):
        raise ValueError("this backup is not on the box any more")
    if _running(self, name) and not _dry(self):
        cmd_vm_power(self, name, "kill")
    new = f"{conf(self)['root']}/m/.new-{name}"
    self.runner.run(["rm", "-rf", new], timeout=300)
    self.runner.run(["mkdir", "-p", new], timeout=10)
    try:
        for i, d in enumerate(s["disks"]):
            used, size = _size(self, f"{src}/disk{i}.qcow2")
            _space(self, used * 2, conf(self)["root"])
            _ok(self, ["qemu-img", "convert", "-O", "qcow2", "-o", "lazy_refcounts=on", f"{src}/disk{i}.qcow2", f"{new}/disk{i}.qcow2"], 6 * 3600,
                "restoring")
            d["gb"] = max(1, -(-size // 1024 ** 3)) if size else d["gb"]
        if not _dry(self):
            for f in ("vars.qcow2", "seed.iso"):
                if os.path.exists(f"{src}/{f}"):
                    shutil.copy2(f"{src}/{f}", f"{new}/{f}")
            if os.path.isdir(f"{src}/tpm"):
                shutil.copytree(f"{src}/tpm", f"{new}/tpm")
            s["seed"] = os.path.exists(f"{new}/seed.iso")
        old = ""
        if not _dry(self) and os.path.isdir(home):
            old = _bin(self, name, "before a restore")
        _ok(self, ["mv", new, home], 60, "restoring")
    except Exception:
        self.runner.run(["rm", "-rf", new], timeout=300)
        raise
    _put(self, s)
    return {"spec": s, "old": old}


def cmd_vm_drill(self, name, stamp, limit=300):
    """Prove that a copy starts: it boots here for a few minutes, without any network, from a throw-away layer. It passes
    when its guest agent answers; otherwise the picture of its screen lets a person judge."""
    src = _copy_dir(self, name, stamp)
    if _dry(self):
        return {"ok": True, "how": "agent", "seconds": 1, "png": ""}
    s = json.loads(_read(f"{src}/spec.json") or "{}")
    if not s:
        raise ValueError("this backup is not on the box any more")
    home = f"{conf(self)['root']}/m/{DRILL}"
    u = unit(DRILL)
    total, free = _mem()
    mem = min(s["memory_mb"], max(512, free - reserve_mb(total)))
    if mem < min(s["memory_mb"], 512) or free - mem < reserve_mb(total) - 64:
        raise RuntimeError("not enough free memory for the start test now: it tries again next night")
    s = clean({**s, "name": DRILL, "slot": 99, "nics": [], "isos": [], "memory_mb": mem, "autostart": False, "watchdog": False, "rescue": False})
    self.runner.run(["systemctl", "stop", u], timeout=60)
    self.runner.run(["rm", "-rf", home], timeout=60)
    self.runner.run(["mkdir", "-p", home], timeout=10)
    try:
        for i, _d in enumerate(s["disks"]):
            _ok(self, ["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", f"{src}/disk{i}.qcow2", f"{home}/disk{i}.qcow2"], 60, "start test")
        for f in ("vars.qcow2", "seed.iso"):
            if os.path.exists(f"{src}/{f}"):
                shutil.copy2(f"{src}/{f}", f"{home}/{f}")
        s["seed"] = os.path.exists(f"{home}/seed.iso")
        if os.path.isdir(f"{src}/tpm"):
            shutil.copytree(f"{src}/tpm", f"{home}/tpm")
        _put(self, s, home)
        t0 = time.monotonic()
        _ok(self, ["systemctl", "start", u], 60, "start test")
        g, ok = Guest(DRILL), False
        while time.monotonic() - t0 < max(20, min(int(limit), 1200)) and _running(self, DRILL):
            time.sleep(4)
            try:
                g("guest-ping")
                ok = True
                break
            except (OSError, RuntimeError, ValueError):
                continue
        took = int(time.monotonic() - t0)
        png = ""
        try:
            with Qmp(DRILL) as q:
                q("screendump", filename=f"{home}/screen.png", format="png")
            with open(f"{home}/screen.png", "rb") as fh:
                png = base64.b64encode(fh.read(4_000_000)).decode()
        except (OSError, RuntimeError):
            pass
        return {"ok": ok, "how": "agent" if ok else ("screen" if png else "died"), "seconds": took, "png": png}
    finally:
        self.runner.run(["systemctl", "kill", "--signal=SIGKILL", u], timeout=20)
        self.runner.run(["systemctl", "stop", u], timeout=60)
        self.runner.run(["rm", "-rf", home], timeout=60)
        for x in (u, f"ehs-vm-tpm-{DRILL}.service"):
            self.runner.remove(f"{UNITS}/{x}")
        self.runner.run(["systemctl", "daemon-reload"], timeout=30)


# ─────────────────────────────── rescue ───────────────────────────────
RESCUE_TASKS = ("look", "check", "password", "boot")
RESCUE_SH = r"""#!/bin/bash
# EasyHotSpot rescue: looks after the disks of a machine that does not start any more
exec 3>/dev/ttyS0
say() { echo "EHS-RESCUE $*" >&3; }
TASK=@TASK@
say READY
for i in $(seq 120); do ls /dev/disk/by-id/ 2>/dev/null | grep -q EHSVM0 && break; sleep 1; done
sleep 2; command -v vgchange >/dev/null && vgchange -ay >/dev/null 2>&1
mapfile -t PARTS < <(lsblk -rnpo NAME,TYPE $(readlink -f /dev/disk/by-id/*EHSVM[0-9] | sort -u) | awk '$2 != "disk" && $2 != "rom" {print $1}')
[ ${#PARTS[@]} -eq 0 ] && mapfile -t PARTS < <(readlink -f /dev/disk/by-id/*EHSVM[0-9] | sort -u)
bad=0
if [ "$TASK" = check ]; then
  for p in "${PARTS[@]}"; do
    t=$(blkid -o value -s TYPE "$p")
    case "$t" in
      ext*) out=$(e2fsck -fy "$p" 2>&1); rc=$?; [ $rc -le 2 ] || bad=1
            [ $rc -eq 0 ] && say "NOTE $p ($t): no errors" || say "NOTE $p ($t): $([ $rc -le 2 ] && echo repaired || echo 'errors are left')";;
      vfat) fsck.vfat -a "$p" >/dev/null 2>&1; say "NOTE $p ($t): looked after";;
      xfs)  if xfs_repair "$p" >/dev/null 2>&1; then say "NOTE $p ($t): good"; else xfs_repair -L "$p" >/dev/null 2>&1 && say "NOTE $p ($t): repaired" || { say "NOTE $p ($t): errors are left"; bad=1; }; fi;;
      btrfs) btrfs check "$p" >/dev/null 2>&1 && say "NOTE $p ($t): no errors" || { say "NOTE $p ($t): has errors"; bad=1; };;
      ntfs) command -v ntfsfix >/dev/null && ntfsfix "$p" >/dev/null 2>&1; say "NOTE $p ($t): Windows checks it at its next start";;
      *) [ -n "$t" ] && say "NOTE $p ($t): left alone";;
    esac
  done
else
  mkdir -p /mnt/broken; root=
  for p in "${PARTS[@]}"; do
    o=rw; [ "$(blkid -o value -s TYPE "$p")" = xfs ] && o=rw,nouuid
    if mount -o $o "$p" /mnt/broken 2>/dev/null; then [ -f /mnt/broken/etc/shadow ] && { root=$p; break; }; umount /mnt/broken; fi
  done
  if [ -z "$root" ]; then say "NOTE no Linux system was found on its disks"; [ "$TASK" = look ] || bad=1
  elif [ "$TASK" = password ]; then
    if chroot /mnt/broken id "$(cut -d: -f1 /run/ehs-pw)" >/dev/null 2>&1 && chroot /mnt/broken chpasswd -e < /run/ehs-pw; then say "NOTE the password is changed"
    else say "NOTE there is no such user on it"; bad=1; fi
  elif [ "$TASK" = boot ]; then
    for d in dev proc sys run; do mount --bind /$d /mnt/broken/$d; done
    while read -r dev dir rest; do case "$dev" in \#*|'') ;; *) case "$dir" in /boot|/boot/efi) chroot /mnt/broken mount "$dir" 2>/dev/null;; esac;; esac; done < /mnt/broken/etc/fstab
    disk=/dev/$(lsblk -rno PKNAME "$root" | head -1)
    if chroot /mnt/broken sh -c 'command -v update-initramfs >/dev/null && update-initramfs -u -k all || dracut -f --regenerate-all' >/dev/null 2>&1; then say "NOTE the start files are new"; else say "NOTE the start files could not be made"; bad=1; fi
    chroot /mnt/broken sh -c "[ -d /sys/firmware/efi ] || grub-install $disk || grub2-install $disk" >/dev/null 2>&1 && say "NOTE the start menu is on the disk"
    chroot /mnt/broken sh -c 'command -v update-grub >/dev/null && update-grub || grub2-mkconfig -o /boot/grub2/grub.cfg' >/dev/null 2>&1 && say "NOTE the start menu is new" || { say "NOTE the start menu could not be made"; bad=1; }
    for d in /mnt/broken/boot/efi /mnt/broken/boot /mnt/broken/run /mnt/broken/sys /mnt/broken/proc /mnt/broken/dev; do umount "$d" 2>/dev/null; done
  else say "NOTE its files are in /mnt/broken"; fi
fi
rm -f /run/ehs-pw; sync
if [ "$TASK" = look ]; then say "OPEN"; else mountpoint -q /mnt/broken && umount /mnt/broken; sync; [ $bad = 0 ] && say "DONE ok" || say "DONE failed"; poweroff; fi
"""


def cmd_vm_rescue(self, name, on=True, task="look", image="", user="", password=""):
    """on: the machine starts from a fresh small Linux with its own disks plugged in; off: back to normal."""
    s = spec_of(self, name)
    home = _home(self, name)
    if not on:
        if _running(self, name):
            cmd_vm_power(self, name, "kill")
        s["rescue"] = False
        for f in ("rescue.qcow2", "rescue.iso"):
            self.runner.remove(f"{home}/{f}")
        _put(self, clean(s))
        return {"on": False}
    if task not in RESCUE_TASKS:
        raise ValueError("bad rescue")
    if not FILE.match(image or "") or not image.endswith(".qcow2") or not (_dry(self) or os.path.exists(f"{conf(self)['root']}/images/{image}")):
        raise ValueError("the small Linux for the rescue is not on the box: download Debian under Systems & discs first")
    if task == "password" and not LOGIN.match(user or ""):
        raise ValueError("whose password?")
    if _running(self, name) and not _dry(self):
        cmd_vm_power(self, name, "kill")
    open_pw = secrets.token_hex(4)
    files = [{"path": "/var/lib/ehs-rescue.sh", "permissions": "0700", "content": RESCUE_SH.replace("@TASK@", task)}]
    if task == "password":
        files.append({"path": "/run/ehs-pw", "permissions": "0600", "content": f"{user}:{_hash(self, password)}\n"})
    doc = {"users": [{"name": "rescue", "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL", "lock_passwd": False, "passwd": _hash(self, open_pw)}],
           "ssh_pwauth": True, "write_files": files, "runcmd": [["sh", "-c", "setsid /var/lib/ehs-rescue.sh </dev/null >/var/log/ehs-rescue.log 2>&1 &"]]}
    self.runner.remove(f"{home}/rescue.qcow2")
    _ok(self, ["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", f"{conf(self)['root']}/images/{image}", f"{home}/rescue.qcow2"], 60, "rescue")
    _seed(self, home, "rescue", "#cloud-config\n" + json.dumps(doc) + "\n", "rescue.iso")
    self.runner.write(f"{home}/serial.log", "", 0o600)
    s["rescue"] = True
    _put(self, clean(s))
    cmd_vm_power(self, name, "start")
    if _dry(self):
        return {"on": True, "ok": True, "notes": [], "password": open_pw}
    return {"on": True, **_rescue_watch(self, name, s, home, task), "password": open_pw}


def _rescue_watch(self, name, s, home, task, limit=900):
    end, plugged = time.monotonic() + limit, False
    while time.monotonic() < end:
        said = [ln.split("EHS-RESCUE ", 1)[1].strip() for ln in _read(f"{home}/serial.log").splitlines() if "EHS-RESCUE " in ln]
        if "READY" in said and not plugged:
            with Qmp(name, "ops", 20) as q:
                for i, _d in enumerate(s["disks"]):
                    q("blockdev-add", **{"driver": "qcow2", "node-name": f"disk{i}", "file": {"driver": "file", "filename": f"{home}/disk{i}.qcow2"}})
                    q("device_add", driver="scsi-hd", bus="rs0.0", drive=f"disk{i}", id=f"broken{i}", serial=f"EHSVM{i}")
            plugged = True
        notes = [x[5:] for x in said if x.startswith("NOTE ")]
        if "OPEN" in said:
            return {"ok": True, "open": True, "notes": notes}
        done = next((x for x in said if x.startswith("DONE ")), "")
        if done:
            for _ in range(60):
                if not _running(self, name):
                    break
                time.sleep(1)
            cmd_vm_rescue(self, name, on=False)
            return {"ok": done == "DONE ok", "open": False, "notes": notes}
        if not _running(self, name):
            cmd_vm_rescue(self, name, on=False)
            return {"ok": False, "open": False, "notes": notes + ["the small Linux stopped before it was done"]}
        time.sleep(2)
    if task != "look":
        cmd_vm_rescue(self, name, on=False)
    return {"ok": False, "open": task == "look", "notes": ["it took longer than 15 minutes"]}


def cmd_vm_password(self, name, user, password):
    """A new password for a person inside a running machine, through its guest agent."""
    if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", user or "") or not password or len(password) > 200:
        raise ValueError("whose password, and which?")
    if _dry(self):
        return {}
    try:
        Guest(_name(name), 10)("guest-set-user-password", username=user, password=base64.b64encode(password.encode()).decode(), crypted=False)
    except OSError:
        raise RuntimeError("the guest agent inside the machine does not answer: use the rescue instead") from None
    return {}


# ─────────────────────────────── disks, the bin ───────────────────────────────
def cmd_vm_disk(self, name, gb, disk=None):
    """disk: make it bigger (also while it runs); None: one more disk (from the next start)."""
    gb = int(gb)
    s = spec_of(self, name) if not _dry(self) else clean({"name": name, "slot": 1, "memory_mb": 512, "disks": [{"gb": 1}]})
    home = _home(self, name)
    if not 1 <= gb <= 16384:
        raise ValueError("bad size")
    if s.get("rescue"):
        raise ValueError("end the rescue first")
    if disk is None:
        if len(s["disks"]) >= 4:
            raise ValueError("four disks at most")
        _ok(self, ["qemu-img", "create", "-q", "-f", "qcow2", "-o", "lazy_refcounts=on", f"{home}/disk{len(s['disks'])}.qcow2", f"{gb}G"], 60, "new disk")
        s["disks"].append({"gb": gb})
    else:
        disk = int(disk)
        if not 0 <= disk < len(s["disks"]) or gb <= s["disks"][disk]["gb"]:
            raise ValueError("a disk can only become bigger")
        if _running(self, name) and not _dry(self):
            with Qmp(name, "ops", 20) as q:
                q("block_resize", **{"node-name": f"disk{disk}", "size": gb * 1024 ** 3})
        else:
            _ok(self, ["qemu-img", "resize", "-q", f"{home}/disk{disk}.qcow2", f"{gb}G"], 60, "disk size")
        s["disks"][disk]["gb"] = gb
    _put(self, clean(s))
    return {"disks": s["disks"]}


def _bin(self, name, why):
    while True:
        dst = f"{conf(self)['root']}/trash/{name}.{time.strftime('%Y%m%d-%H%M%S')}"
        if _dry(self) or not os.path.exists(dst):                # two in one second would end up in each other
            break
        time.sleep(0.3)
    _ok(self, ["mv", _home(self, name), dst], 60, "to the bin")
    self.runner.write(f"{dst}/why", why, 0o600)
    return os.path.basename(dst)


def cmd_vm_delete(self, name):
    """The machine goes, its disks wait in the bin (vm_trash)."""
    u = unit(_name(name))
    self.runner.run(["systemctl", "disable", u], timeout=30)
    if _running(self, name):
        cmd_vm_power(self, name, "kill")
    where = _bin(self, name, "deleted") if _dry(self) or os.path.isdir(_home(self, name)) else ""
    for x in (u, f"ehs-vm-tpm-{name}.service"):
        self.runner.remove(f"{UNITS}/{x}")
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    return {"bin": where}


BINNED = re.compile(r"^[a-z][a-z0-9-]{1,30}\.\d{8}-\d{6}$")


def cmd_vm_trash(self, action="list", item="", days=7):
    """list; back (the machine's folder returns, the web side defines it again); empty (one, or all older than days)."""
    base = f"{conf(self)['root']}/trash"
    if item and not BINNED.match(item):
        raise ValueError("bad item")
    if action == "back":
        name = item.split(".")[0]
        if os.path.exists(_home(self, name)):
            raise ValueError("there is a machine with this name now: delete or rename it first")
        s = json.loads(_read(f"{base}/{item}/spec.json") or "{}")
        if not s:
            raise ValueError("it is not in the bin any more")
        _ok(self, ["mv", f"{base}/{item}", _home(self, name)], 60, "from the bin")
        s = clean({**s, "rescue": False})
        _put(self, s)
        return {"spec": s}
    if action == "empty":
        gone = 0
        for p in self.runner.listdir(base):
            it = os.path.basename(p)
            if BINNED.match(it) and (it == item or (not item and time.time() - time.mktime(time.strptime(it.split(".")[1], "%Y%m%d-%H%M%S")) > days * 86400)):
                self.runner.run(["rm", "-rf", f"{base}/{it}"], timeout=600)
                gone += 1
        return {"gone": gone}
    rows = []
    for p in sorted(self.runner.listdir(base), reverse=True):
        it = os.path.basename(p)
        if BINNED.match(it):
            try:
                size = sum(os.stat(f"{p}/{f}").st_blocks * 512 for f in os.listdir(p))
            except OSError:
                size = 0
            rows.append({"item": it, "name": it.split(".")[0], "at": it.split(".")[1], "bytes": size, "why": _read(f"{p}/why")[:60]})
    return {"items": rows}


# ─────────────────────────────── systems and discs ───────────────────────────────
def _folder(self, file):
    if not FILE.match(file or ""):
        raise ValueError("bad file name")
    return f"{conf(self)['root']}/{'iso' if file.endswith('.iso') else 'images'}"


def _public_url(url):
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("https", "http") or not u.hostname or u.username or re.search(r"[\s\"'\\]", url):
        raise ValueError("a web address starts with https:// or http://")
    return url


def cmd_vm_fetch(self, file, url, sums="", algo="sha256"):
    """Download a system or a disc. sums: the publisher's list of checksums — a file that does not match is thrown away."""
    folder = _folder(self, file)
    _public_url(url)
    part = f"{folder}/{file}.part"
    self.runner.run(["rm", "-f", part], timeout=10)
    _rc, head, _ = self.runner.run(["curl", "-sIL", "--max-time", "40", url], timeout=60)
    sizes = re.findall(r"(?im)^content-length:\s*(\d+)", head or "")
    want = int(sizes[-1]) if sizes else 0
    _space(self, want, folder if not _dry(self) else "/")
    self.runner.write(f"{part}.size", str(want), 0o644)
    try:
        rc, _o, err = self.runner.run(["curl", "-fL", "-sS", "--retry", "3", "-C", "-", "--proto", "=https,http", "-o", part, url], timeout=4 * 3600)
        if rc != 0:
            raise RuntimeError(f"the download stopped: {(err or '').strip()[-200:]}")
        if sums:
            _public_url(sums)
            text = _ok(self, ["curl", "-fsSL", "--max-time", "60", sums], 90, "the publisher's checksums")
            base = os.path.basename(urllib.parse.urlsplit(url).path)
            line = next((ln for ln in text.splitlines() if re.search(rf"(^|[\s*(/]){re.escape(base)}(\)|\s|$)", ln)
                         and re.search(r"\b[a-f0-9]{64,128}\b", ln)), "")
            good = (re.search(r"\b([a-f0-9]{128}|[a-f0-9]{64})\b", line) or [None, ""])[1]
            tool = "sha512sum" if len(good) == 128 else "sha256sum"
            have = (_ok(self, [tool, part], 1800, "checking").split() or [""])[0]
            if not _dry(self) and (not good or good != have):
                raise RuntimeError("the file is not the one its publisher signed for: thrown away" if good else "the publisher's list does not name this file: thrown away")
        return _take(self, part, file)
    finally:
        self.runner.run(["rm", "-f", part, f"{part}.size"], timeout=60)


def _take(self, part, file):
    """A file that arrived becomes a disc, or a disk image of ours whatever program made it (VMware, VirtualBox, Hyper-V, raw)."""
    dst = f"{_folder(self, file)}/{file}"
    if file.endswith(".iso"):
        _ok(self, ["mv", "-f", part, dst], 3600, "saving")
    else:
        rc, out, _ = self.runner.run(["qemu-img", "info", "--output=json", part], timeout=60)
        try:
            d = json.loads(out)
        except ValueError:
            d = {"format": "raw"} if _dry(self) else {}
        fmt = d.get("format", "")
        if fmt not in ("qcow2", "vmdk", "vdi", "vhdx", "vpc", "raw"):
            raise RuntimeError("that is not a disk image the box knows")
        if d.get("backing-filename") or d.get("full-backing-filename") or (fmt == "vmdk" and len((d.get("format-specific") or {}).get("data", {}).get("extents", [0])) > 1) \
                or (d.get("format-specific") or {}).get("data", {}).get("data-file"):
            raise RuntimeError("this image needs other files: export the machine as one complete disk")   # and it could name any file of the box
        tmp = f"{dst}.new"
        try:
            _ok(self, ["qemu-img", "convert", "-f", fmt, "-O", "qcow2", part, tmp], 6 * 3600, "reading the image")
            _ok(self, ["mv", "-f", tmp, dst], 60, "saving")
        finally:
            self.runner.run(["rm", "-f", tmp], timeout=60)
    _own(self, dst)
    return {"bytes": 0 if _dry(self) else os.stat(dst).st_blocks * 512, "gb": -(-_size(self, dst)[1] // 1024 ** 3) if file.endswith(".qcow2") else 0}


def cmd_vm_fetch_state(self, file):
    p = f"{_folder(self, file)}/{file}.part"
    try:
        have = os.path.getsize(p)
    except OSError:
        return {"have": 0, "want": 0}
    return {"have": have, "want": int(_read(f"{p}.size") or 0)}


def cmd_vm_import(self, path, file):
    """A file uploaded in the browser (…/vm-uploads/<random>.part)."""
    if not UPLOAD.match(path or "") or ".." in path or (not _dry(self) and os.path.islink(path)):
        raise ValueError("bad upload")
    try:
        return _take(self, path, file)
    finally:
        self.runner.run(["rm", "-f", path], timeout=60)


def cmd_vm_file_rm(self, file):
    folder = _folder(self, file)
    if file.endswith(".qcow2"):
        for p in self.runner.listdir(f"{conf(self)['root']}/m"):
            if json.loads(_read(f"{p}/spec.json") or "{}").get("rescue"):
                raise ValueError("a rescue is using a system now: end it first")
    self.runner.run(["rm", "-f", f"{folder}/{file}"], timeout=60)
    return {}


def cmd_vm_files(self):
    c = conf(self)
    out = []
    for d in ("iso", "images"):
        for p in self.runner.listdir(f"{c['root']}/{d}"):
            f = os.path.basename(p)
            if FILE.match(f):
                try:
                    out.append({"file": f, "bytes": os.stat(p).st_blocks * 512})
                except OSError:
                    continue
    return {"files": out}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_vm_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)


