"""Local AI: Ollama on the box itself (apps/ai/local.py drives it).

* Installed from ollama.com's official Linux bundle into /opt/ollama (``.tar.zst``, or ``.tgz`` for older releases).
* Runs as its own system user ``ehs-ollama`` in the unit ``ehs-ollama.service``:
    - listens on 127.0.0.1 only;
    - its models live in /var/lib/easyhotspot/ollama;
    - the system is read-only to it, it has no home and no new privileges;
    - limits on memory and CPU, and a low priority, so the hotspot always comes first.
* **Sealed**: systemd lets it talk to 127.0.0.1 and nothing else (IPAddressDeny=any). It cannot send a word of your
  documents anywhere. The network opens only while an admin downloads a model (``localai_net``), and closes after.
"""
import os
import platform
import re

BASE = "/opt/ollama"
BIN = f"{BASE}/bin/ollama"
MODELS = "/var/lib/easyhotspot/ollama"
UNIT = "/etc/systemd/system/ehs-ollama.service"
USER = "ehs-ollama"
PORT = 11434
ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
URLS = ("https://ollama.com/download/ollama-linux-{arch}.tar.zst", "https://ollama.com/download/ollama-linux-{arch}.tgz")
LOCK_FREE = {"localai_status"}
OWN = {k: "localai" for k in ("localai_install", "localai_service", "localai_net", "localai_remove", "localai_tune")}
# How the engine runs. CONTEXT: tokens it can hold — Ollama's default (4096) is less than the assistant's question with
# its tools, and it silently drops the start (the instructions). KEEP_ALIVE: the model stays loaded between questions
# (loading it again costs a minute on a small box). Flash attention with an 8-bit cache keeps the bigger context small.
CONTEXT = 8192
KEEP_ALIVE = "30m"


def has_card():
    """An NVIDIA card whose driver runs."""
    return os.path.exists("/dev/nvidiactl") or os.path.exists("/proc/driver/nvidia/version")


# PrivateDevices hides the graphics card too, and the AI would quietly run on the processor. With a card the service
# sees that card and nothing else of the box.
CARD = ("PrivateDevices=no\nDevicePolicy=closed\n"
        + "".join(f"DeviceAllow=/dev/{d} rw\n" for d in ("nvidiactl", "nvidia-uvm", "nvidia-uvm-tools", "nvidia-modeset",
                                                         "nvidia0", "nvidia1"))
        + "ExecStartPre=-+/usr/bin/nvidia-modprobe -u -c=0\n")


def unit_text(threads=0, memory_mb=0, net=False, card=None):
    """The service, sealed (net=False) or open for a download (net=True). card: a graphics card is there (None: look)."""
    devices = CARD if (has_card() if card is None else card) else "PrivateDevices=yes\n"
    mem = f"MemoryMax={int(memory_mb)}M\n" if memory_mb else ""
    cpu = f"CPUQuota={max(50, int(threads) * 100)}%\n" if threads else ""
    seal = "" if net else "IPAddressAllow=localhost\nIPAddressDeny=any\n"
    return (
        "[Unit]\nDescription=EasyHotSpot local AI (Ollama) — your documents never leave the box\n"
        "After=network.target\n\n[Service]\n"
        f"User={USER}\nGroup={USER}\nExecStart={BIN} serve\n"
        f"Environment=OLLAMA_HOST=127.0.0.1:{PORT}\nEnvironment=OLLAMA_MODELS={MODELS}\n"
        "Environment=OLLAMA_NUM_PARALLEL=1\nEnvironment=OLLAMA_MAX_LOADED_MODELS=2\n"
        f"Environment=OLLAMA_KEEP_ALIVE={KEEP_ALIVE}\nEnvironment=OLLAMA_CONTEXT_LENGTH={CONTEXT}\n"
        "Environment=OLLAMA_FLASH_ATTENTION=1\nEnvironment=OLLAMA_KV_CACHE_TYPE=q8_0\n"
        "Environment=OLLAMA_NOHISTORY=1\nEnvironment=HOME=/var/lib/easyhotspot/ollama\n"
        + "Nice=10\nIOSchedulingClass=idle\n" + mem + cpu + seal
        + "NoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\n" + devices
        + "ProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\nRestrictSUIDSGID=yes\n"
          "LockPersonality=yes\nRestrictNamespaces=yes\n"
        f"ReadWritePaths={MODELS}\nRestart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=multi-user.target\n")


def _settings(self):
    p = f"{MODELS}/.ehs-limits"
    try:
        with open(p) as fh:
            a, _, b = fh.read().strip().partition(" ")
            return int(a or 0), int(b or 0)
    except (OSError, ValueError):
        return 0, 0


def _write_unit(self, threads, memory_mb, net):
    self.runner.write(UNIT, unit_text(threads, memory_mb, net), 0o644)
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)


def cmd_localai_install(self, threads=0, memory_mb=0, force=False):
    """Download Ollama for this machine, make its user and folder, write the sealed service, start it."""
    arch = ARCH.get(platform.machine().lower())
    if not arch:
        raise ValueError(f"Ollama has no build for {platform.machine()}")
    threads, memory_mb = max(0, int(threads or 0)), max(0, int(memory_mb or 0))
    self.runner.run(["mkdir", "-p", BASE, MODELS], timeout=10)
    rc, out, err = 1, "", ""
    if os.path.exists(BIN) and not force:                  # installed before (a second try): not 1–2 GB again
        rc, out, err = self.runner.run([BIN, "--version"], timeout=15)
    for url in URLS if rc != 0 else ():
        url = url.format(arch=arch)
        if url.endswith(".zst"):
            self.runner.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "zstd"], timeout=600)
            cmd = f"set -o pipefail; curl -fsSL --max-time 1800 --retry 2 '{url}' | tar --zstd -x -C {BASE}"
        else:
            cmd = f"set -o pipefail; curl -fsSL --max-time 1800 --retry 2 '{url}' | tar -xz -C {BASE}"
        rc, out, err = self.runner.run(["bash", "-c", cmd], timeout=1900)
        if rc == 0:
            break
    if rc != 0:
        raise RuntimeError(f"download failed (offline?): {(err or out or '').strip()[-200:]}")
    self.runner.run(f"id {USER} >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin {USER}",
                    timeout=20)
    self.runner.run(["chown", "-R", f"{USER}:{USER}", MODELS], timeout=60)
    self.runner.run(["chmod", "0750", MODELS], timeout=10)
    self.runner.write(f"{MODELS}/.ehs-limits", f"{threads} {memory_mb}\n", 0o644)
    _write_unit(self, threads, memory_mb, net=False)
    self.runner.run(["systemctl", "enable", "--now", "ehs-ollama"], timeout=60)
    return cmd_localai_status(self)


def cmd_localai_service(self, on=True, threads=None, memory_mb=None):
    """Switch the engine on or off; new limits rewrite the (sealed) unit."""
    if not os.path.exists(BIN) and not self.runner.__class__.__name__.startswith("Recording"):
        raise ValueError("the local AI engine is not installed yet")
    t0, m0 = _settings(self)
    threads = t0 if threads is None else max(0, int(threads))
    memory_mb = m0 if memory_mb is None else max(0, int(memory_mb))
    if (threads, memory_mb) != (t0, m0) or not os.path.exists(UNIT):
        self.runner.write(f"{MODELS}/.ehs-limits", f"{threads} {memory_mb}\n", 0o644)
        _write_unit(self, threads, memory_mb, net=False)
    if on:
        self.runner.run(["systemctl", "enable", "ehs-ollama"], timeout=30)
        self.runner.run(["systemctl", "restart", "ehs-ollama"], timeout=60)
    else:
        self.runner.run(["systemctl", "disable", "--now", "ehs-ollama"], timeout=60)
    return cmd_localai_status(self)


def cmd_localai_net(self, open_=False):
    """Open the engine's network for a model download, or seal it again (the default). A restart only when that
    changes: restarting the engine cuts a download that is running."""
    unit = self.runner.read(UNIT) or ""
    if unit and ("IPAddressDeny=any" not in unit) == bool(open_):
        return {"sealed": not open_, "changed": False}
    threads, memory_mb = _settings(self)
    _write_unit(self, threads, memory_mb, net=bool(open_))
    self.runner.run(["systemctl", "restart", "ehs-ollama"], timeout=60)
    return {"sealed": not open_, "changed": True}


def cmd_localai_tune(self, threads=0):
    """The service as this version writes it (context, keep-alive …) for an engine an older version installed.
    Leaves an open unit alone (a model download runs) and restarts the engine only when the file changed."""
    unit = self.runner.read(UNIT) or ""
    if not unit or "IPAddressDeny=any" not in unit:
        return {"changed": False}
    want = max(0, int(threads or 0))
    threads, memory_mb = _settings(self)
    if want and threads == max(1, (os.cpu_count() or 1) // 2) != want:        # the old suggestion, not the owner's own number
        threads = want
        self.runner.write(f"{MODELS}/.ehs-limits", f"{threads} {memory_mb}\n", 0o644)
    if unit == unit_text(threads, memory_mb, net=False):
        return {"changed": False, "threads": threads}
    _write_unit(self, threads, memory_mb, net=False)
    self.runner.run(["systemctl", "try-restart", "ehs-ollama"], timeout=60)
    return {"changed": True, "threads": threads}


def cmd_localai_remove(self, keep_models=True):
    self.runner.run(["systemctl", "disable", "--now", "ehs-ollama"], timeout=60)
    self.runner.remove(UNIT)
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    self.runner.run(["rm", "-rf", BASE], timeout=120)
    if not keep_models:
        self.runner.run(["rm", "-rf", MODELS], timeout=300)
    return {"removed": True, "models_kept": bool(keep_models)}


def cmd_localai_status(self):
    installed = os.path.exists(BIN)
    version = ""
    if installed:
        rc, out, _ = self.runner.run([BIN, "--version"], timeout=15)
        m = re.search(r"(\d+\.\d+\.\d+)", out or "")
        version = m.group(1) if m else ""
    rc, out, _ = self.runner.run(["systemctl", "is-active", "ehs-ollama"], timeout=10)
    active = (out or "").strip() == "active"
    sealed = True
    try:
        with open(UNIT) as fh:
            sealed = "IPAddressDeny=any" in fh.read()
    except OSError:
        pass
    used = 0
    if os.path.isdir(MODELS):
        rc, out, _ = self.runner.run(["du", "-sb", MODELS], timeout=60)
        try:
            used = int((out or "0").split()[0])
        except (ValueError, IndexError):
            used = 0
    threads, memory_mb = _settings(self)
    return {"installed": installed, "version": version, "active": active, "sealed": sealed, "models_bytes": used,
            "threads": threads, "memory_mb": memory_mb, "arch": ARCH.get(platform.machine().lower(), platform.machine())}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_localai_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
