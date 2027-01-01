"""Who gets the processor, the disk and the memory first — the root side of System › Resources (apps/core/resources.py).

Shares, not walls: systemd and Docker weights only matter while something waits. A quiet box gives the AI or a build
every core; the moment customers need it, the hotspot's own services go first, within milliseconds, without anybody
switching anything. Set at run time only (``--runtime``): a restart of the box starts from the units as they are.

Also here: the small service that keeps the apps' public address open (ehs-share)."""
import os
import re

UNITS = {"ehs-web.service", "ehs-worker.service", "ehs-worker-fast.service", "ehs-ai-worker.service", "ehs-beat.service",
         "ehs-radius.service", "ehs-secd.service", "ehs-agent.service", "ehs-rosapi.service", "ehs-ollama.service", "ehs-nvr.service",
         "ehs-cdn.service", "ehs-proxy.service", "ehs-share.service", "ehs-line.service", "ehs-scribe.service", "ehs-printd.service", "ehs-suricata.service",
         "nginx.service", "redis-server.service", "dnsmasq.service", "asterisk.service", "docker.service", "postgresql",
         "system-ehsvm.slice"}
CTR = re.compile(r"^ehs-[a-z0-9][a-z0-9_.-]{0,120}$")
SHARE = "ehs-share.service"
LOCK_FREE = {"res_state"}
OWN = {"res_apply": "resources", "share_service": "resources"}
PSI = re.compile(r"^(some|full) avg10=([\d.]+) avg60=([\d.]+)", re.M)


def _postgres(self):
    """postgresql@16-main.service … (postgresql.service itself is only an umbrella)."""
    rc, out, _ = self.runner.run(["systemctl", "list-units", "--plain", "--no-legend", "--type=service", "postgresql@*"], timeout=10)
    return [ln.split()[0] for ln in (out or "").splitlines() if re.match(r"^postgresql@[\w-]+\.service\b", ln.strip())]


def pressure(root=""):
    """How long work waits for the processor, memory and disk, in % of the last 10 / 60 seconds (kernel PSI)."""
    out = {}
    for k in ("cpu", "memory", "io"):
        try:
            with open(f"{root}/proc/pressure/{k}") as fh:
                m = {a: (float(b), float(c)) for a, b, c in PSI.findall(fh.read())}
        except (OSError, ValueError):
            m = {}
        out[k] = {"now": m.get("some", (0, 0))[0], "minute": m.get("some", (0, 0))[1]}
    return out


def cmd_res_state(self):
    units = sorted(UNITS - {"postgresql"}) + _postgres(self)
    rc, out, _ = self.runner.run(["systemctl", "show", "--property=Id,ActiveState,CPUWeight,CPUQuotaPerSecUSec,MemoryCurrent,"
                                  "MemoryHigh,CPUUsageNSec", *units], timeout=20)
    rows, cur = {}, {}
    for line in (out or "").splitlines() + [""]:
        if line.strip():
            k, _, v = line.partition("=")
            cur[k] = v
            continue
        if cur.get("Id") and cur.get("ActiveState") == "active":
            def num(k):
                v = cur.get(k, "")
                return int(v) if v.isdigit() and int(v) < 2 ** 63 else 0
            rows[cur["Id"]] = {"weight": num("CPUWeight") or 100, "memory": num("MemoryCurrent"), "cpu_ns": num("CPUUsageNSec"),
                               "quota": cur.get("CPUQuotaPerSecUSec", "infinity"), "high": num("MemoryHigh")}
        cur = {}
    return {"units": rows, "pressure": pressure()}


def cmd_res_apply(self, units=None, containers=None):
    """units: {"ehs-ollama.service": {"weight": 1..10000, "quota": percent of one core or 0 (none), "high_mb": 0 = none}};
    containers: {"ehs-shop-web": {"weight": 1..10000, "cap_mb": 0 = leave}}. Only the box's own, only these settings."""
    done, errors = 0, []
    pg = _postgres(self)
    for unit, v in (units or {}).items():
        if unit not in UNITS:
            raise ValueError(f"not a unit of the box: {str(unit)[:40]}")
        w = max(1, min(int(v.get("weight") or 100), 10000))
        props = [f"CPUWeight={w}", f"IOWeight={w}"]
        if "quota" in v:
            q = int(v["quota"] or 0)
            props.append(f"CPUQuota={max(20, q)}%" if q else "CPUQuota=")
        if "high_mb" in v:
            h = int(v["high_mb"] or 0)
            props.append(f"MemoryHigh={max(64, h)}M" if h else "MemoryHigh=infinity")
        for u in (pg if unit == "postgresql" else [unit]):
            rc, _o, err = self.runner.run(["systemctl", "set-property", "--runtime", u, *props], timeout=15)
            if rc == 0:
                done += 1
            elif "not found" not in (err or "") and "not loaded" not in (err or ""):
                errors.append(f"{u}: {(err or '').strip()[-120:]}")
    for name, v in (containers or {}).items():
        if not CTR.match(name or ""):
            raise ValueError("not a container of the box")
        w = max(1, min(int(v.get("weight") or 100), 10000))
        argv = ["docker", "update", "--cpu-shares", str(max(2, min(round(w * 10.24), 262144)))]     # 100 ↔ 1024
        cap = int(v.get("cap_mb") or 0)
        if cap:
            argv += ["--memory", f"{max(64, cap)}m", "--memory-swap", f"{max(64, cap) * 2}m"]
        rc, _o, err = self.runner.run([*argv, name], timeout=20)
        if rc == 0:
            done += 1
        else:
            errors.append(f"{name}: {(err or '').strip()[-120:]}")
    return {"done": done, "errors": errors[:10]}


def cmd_share_service(self, on=True):
    """The service that keeps the apps' public address open runs only while one is public."""
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "systemd", SHARE)
    if not on:
        self.runner.run(["systemctl", "disable", "--now", SHARE], timeout=40)
        return {"on": False}
    with open(src) as fh:
        text = fh.read()
    if self.runner.read(f"/etc/systemd/system/{SHARE}") != text:
        self.runner.write(f"/etc/systemd/system/{SHARE}", text, 0o644)
        self.runner.run(["systemctl", "daemon-reload"], timeout=30)
    rc, _o, err = self.runner.run(["systemctl", "enable", "--now", SHARE], timeout=40)
    if rc != 0:
        raise RuntimeError(f"the public-address service did not start: {(err or '').strip()[-200:]}")
    return {"on": True}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
