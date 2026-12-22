"""Backup & recovery, and the pipeline runner — the root side.

  * vault_secret_set: after a disaster recovery onto a new box, put the old box's secret key back (passwords of
    routers, cameras and shares saved in the database are sealed with it) and restart the services;
  * forge_job_*: run one pipeline step as the unprivileged user "ehs-ci" in a transient, locked-down systemd unit
    (no new privileges, read-only system, its own /tmp, memory / CPU / time limits, only its work folder writable).
"""
import os
import re

ENV = "/etc/easyhotspot/ehs.env"
WORK = re.compile(r"^/[A-Za-z0-9_./-]+/forge/work/[a-z0-9-]{1,90}$")   # p<pipeline uuid>-j<step uuid>: 75
UNIT = re.compile(r"^ehs-ci-[a-z0-9-]{1,40}$")
LOCK_FREE = {"forge_job_start", "forge_job_status", "forge_job_stop"}
OWN = {"vault_secret_set": "vault"}


def cmd_vault_secret_set(self, key, restart=True):
    if not re.match(r"^[A-Za-z0-9_\-+/=!@#%^&*().,:;]{20,200}$", key or ""):
        raise ValueError("bad key")
    text = self.runner.read(ENV) or ""
    lines = [ln for ln in text.splitlines() if not ln.startswith("EHS_SECRET_KEY=")] + [f"EHS_SECRET_KEY={key}"]
    self.runner.write(ENV, "\n".join(lines) + "\n", 0o640)
    self.runner.run(["chown", "root:ehs", ENV], timeout=10)
    if restart:
        self.runner.run(["systemctl", "restart", "--no-block", "ehs-web", "ehs-worker", "ehs-worker-fast", "ehs-beat"],
                        timeout=30)
    return {"ok": True}


def cmd_forge_job_start(self, unit, workdir, script, log, timeout=3600, memory_mb=1024, cpu=150, network=True):
    if not UNIT.match(unit or "") or not WORK.match(workdir or "") or ".." in workdir:
        raise ValueError("bad job")
    if os.path.dirname(script) != workdir or os.path.dirname(log) != os.path.dirname(os.path.dirname(workdir)) + "/logs":
        raise ValueError("bad paths")
    rc, _o, _e = self.runner.run(["id", "ehs-ci"], timeout=10)
    if rc != 0:                              # a box updated from an older version: make the pipeline user now
        self.runner.run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", "--gid", "ehs",
                         "ehs-ci"], timeout=30)
    self.runner.run(["chown", "-R", "ehs-ci:ehs", workdir], timeout=120)
    self.runner.run(["chmod", "-R", "u+rwX,g+rwX", workdir], timeout=120)
    argv = ["systemd-run", "--unit", unit, "--collect", "--quiet", "--no-block", "--uid=ehs-ci", "--gid=ehs",
            "-p", "NoNewPrivileges=yes", "-p", "ProtectSystem=strict", "-p", "ProtectHome=yes", "-p", "PrivateTmp=yes",
            "-p", "PrivateDevices=yes", "-p", "ProtectKernelTunables=yes", "-p", "ProtectControlGroups=yes",
            "-p", "RestrictSUIDSGID=yes", "-p", "InaccessiblePaths=-/etc/easyhotspot", "-p", f"ReadWritePaths={workdir}",
            "-p", f"WorkingDirectory={workdir}", "-p", f"MemoryMax={int(memory_mb)}M", "-p", f"CPUQuota={int(cpu)}%",
            "-p", "TasksMax=512", "-p", f"RuntimeMaxSec={int(timeout)}", "-p", "UMask=0002",
            "-p", f"StandardOutput=append:{log}", "-p", f"StandardError=append:{log}",
            "-p", "Environment=HOME=" + workdir, "-p", "Environment=CI=true"]
    if not network:
        argv += ["-p", "PrivateNetwork=yes"]
    rc, out, err = self.runner.run(argv + ["/bin/bash", "-e", script], timeout=30)
    if rc != 0:
        raise RuntimeError((err or out or "could not start the step").strip()[-300:])
    return {"unit": unit}


def cmd_forge_job_status(self, unit):
    if not UNIT.match(unit or ""):
        raise ValueError("bad job")
    rc, out, _ = self.runner.run(["systemctl", "show", unit, "-p", "ActiveState", "-p", "Result", "-p", "ExecMainStatus",
                                  "-p", "LoadState"], timeout=15)
    kv = dict(ln.split("=", 1) for ln in (out or "").splitlines() if "=" in ln)
    active = kv.get("ActiveState", "inactive")
    done = active in ("inactive", "failed") or kv.get("LoadState") == "not-found"
    return {"running": not done, "result": kv.get("Result", ""), "code": int(kv.get("ExecMainStatus") or 0)}


def cmd_forge_job_stop(self, unit):
    if not UNIT.match(unit or ""):
        raise ValueError("bad job")
    self.runner.run(["systemctl", "stop", unit], timeout=30)
    return {"ok": True}


COMMANDS = {k: v for k, v in globals().items() if k.startswith(("cmd_vault_", "cmd_forge_"))}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
