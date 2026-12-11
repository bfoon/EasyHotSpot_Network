"""CCTV — the root side.  Only one thing needs root: installing the streaming engine (go2rtc, one static program
from its official GitHub release) where the unprivileged recorder may run it but not change it.  Disks and network
shares for recordings use the file server's drive commands (files_prepare / files_mount_share / files_local_dir
with folder="ehs-cctv")."""
import os
import platform
import re

ENGINE_VERSION = "1.9.15"
ENGINE_DIR = "/usr/local/lib/easyhotspot"
ENGINE = f"{ENGINE_DIR}/go2rtc"
URL = "https://github.com/AlexxIT/go2rtc/releases/download/v{v}/go2rtc_linux_{arch}"
ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "arm", "armv6l": "armv6",
        "i686": "i386", "i386": "i386"}
LOCK_FREE = {"cctv_engine_status"}
OWN = {"cctv_engine_install": "cctv"}


def _version(self, path):
    rc, out, err = self.runner.run([path, "-version"], timeout=15)
    m = re.search(r"(\d+\.\d+\.\d+)", (out or "") + (err or ""))
    return m.group(1) if rc == 0 and m else ""


def cmd_cctv_engine_status(self):
    present = os.path.exists(ENGINE)
    return {"path": ENGINE, "installed": present, "version": _version(self, ENGINE) if present else "",
            "wanted": ENGINE_VERSION, "ffmpeg": any(os.path.exists(p) for p in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg"))}


def cmd_cctv_engine_install(self, version=ENGINE_VERSION):
    """Download go2rtc for this machine from its GitHub release, check it runs, put it in place."""
    if not re.match(r"^\d+\.\d+\.\d+$", version or ""):
        raise ValueError("bad version")
    arch = ARCH.get(platform.machine().lower())
    if not arch:
        raise ValueError(f"no go2rtc build for {platform.machine()}")
    tmp = f"{ENGINE}.download"
    self.runner.run(["mkdir", "-p", ENGINE_DIR], timeout=10)
    rc, out, err = self.runner.run(["curl", "-fsSL", "--max-time", "300", "--retry", "2", "-o", tmp,
                                    URL.format(v=version, arch=arch)], timeout=330)
    if rc != 0:
        self.runner.remove(tmp)
        raise RuntimeError(f"download failed (offline?): {(err or out or '').strip()[-200:]}")
    self.runner.run(["chmod", "0755", tmp], timeout=10)
    got = _version(self, tmp)
    if not got and not self.runner.__class__.__name__.startswith("Recording"):
        self.runner.remove(tmp)
        raise RuntimeError("the downloaded program does not run on this box")
    self.runner.run(["mv", "-f", tmp, ENGINE], timeout=10)
    if not any(os.path.exists(p) for p in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg")):
        self.runner.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "ffmpeg"], timeout=900)
    return {"installed": True, "version": got or version, "path": ENGINE}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_cctv_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
