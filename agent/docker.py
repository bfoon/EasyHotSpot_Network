"""Docker on the box — the root side.  The web app never touches /var/run/docker.sock (that is root on the box): it
asks here, and everything it asks for is checked first.

  * docker_install / docker_engine / docker_settings / docker_status: the engine (Docker's own packages, or the
    distribution's), its settings (address pool that never overlaps the box's networks, log rotation, data folder),
    and a guard so Docker never sets the FORWARD policy to DROP (that would cut every routed customer);
  * docker_app_*: a web app is a compose project the box writes from a checked spec: no privileged containers,
    no host network, no devices, no extra capabilities, folders only under the app's own folder, ports only on
    127.0.0.1 (the box's nginx is the only way in);
    The one thing of the box an app may see is its Django kit (agent/kits/django), read-only, at /ehs;
  * docker_app_hosts / docker_app_rescue / docker_django: that kit — the app's addresses, the data of a version that
    ran before it, and a fixed list of things the app's page may ask;
  * docker_build / docker_job_*: pipeline steps in a tool image (Android, .NET, Electron, Go…) and image builds, in
    transient systemd units with time limits, the step's folder as the only mount, its caches in named volumes;
  * docker_proxy: the nginx sites of the web apps (staff networks; one port on the internet per app that asks);
  * docker_ps / docker_stats / docker_logs / docker_images / docker_pull / docker_prune: what the pages show.
"""
import json
import os
import re

ROOT = "/var/lib/easyhotspot/docker"
APPS = f"{ROOT}/apps"
DAEMON = "/etc/docker/daemon.json"
DROPIN = "/etc/systemd/system/docker.service.d/easyhotspot.conf"
PROXY = "/etc/nginx/conf.d/ehs-apps.conf"
KEYRING = "/etc/apt/keyrings/docker.asc"
APT_LIST = "/etc/apt/sources.list.d/docker.list"
BRIDGES = ("docker0", "dk-*")                               # the box's firewall lets these out to the internet

APP = re.compile(r"^[a-z][a-z0-9-]{1,30}$")                    # an app's name (also its project: ehs-<name>)
SVC = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
IMAGE = re.compile(r"^(?:[a-z0-9.-]+(?::[0-9]{2,5})?/)?[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*){0,3}"
                   r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$")
ENVK = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")
CPATH = re.compile(r"^/[A-Za-z0-9_./-]{0,200}$")               # a path inside a container
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$")
CIDR = re.compile(r"^\d{1,3}(\.\d{1,3}){3}/\d{1,2}$")
WORK = re.compile(r"^/[A-Za-z0-9_./-]+/forge/work/[a-z0-9-]{1,90}$")   # p<pipeline uuid>-j<step uuid>: 75
UNIT = re.compile(r"^ehs-ci-[a-z0-9-]{1,40}$")
CTR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")      # a container's name or id
CACHE = re.compile(r"^[a-z0-9-]{1,30}$")
VOL = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")
UPLOADS = re.compile(r"^/[A-Za-z0-9_./-]+/docker/uploads/[a-z0-9-]{1,40}\.zip$")
LOCAL_PORTS = range(20000, 30000)                             # 127.0.0.1:<port> → the app's container
FAR_PORTS = range(30000, 31000)                               # 127.0.0.1:<port> → the same app on another box of the team
PUBLIC_PORTS = range(8100, 8200)                              # WAN:<port> → nginx → the app
ACTIONS = ("start", "stop", "restart")
LOCK_FREE = {"docker_status", "docker_ps", "docker_stats", "docker_logs", "docker_images", "docker_job_status",
             "docker_app_state", "docker_image_id", "docker_services", "docker_ip", "docker_hits", "docker_app_hosts",
             "docker_django", "docker_app_pulse", "docker_app_reach"}
# separate locks: an hour-long tool download never holds up starting an app, an engine install holds up the rest
OWN = {**{k: "docker-engine" for k in ("docker_install", "docker_engine", "docker_settings")},
       **{k: "docker" for k in ("docker_app_up", "docker_app_down", "docker_app_action", "docker_container", "docker_app_files",
                                "docker_app_rescue", "docker_app_renet", "docker_app_layer", "docker_app_patch", "docker_app_patch_back",
                                "docker_image_rm", "docker_prune", "docker_proxy", "docker_volume_rm")},
       **{k: "docker-pull" for k in ("docker_pull",)},
       **{k: "docker-jobs" for k in ("docker_build", "docker_job_start", "docker_job_stop")}}
CAPS = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL")   # what a build step may keep


def _ok_image(ref):
    if not ref or len(ref) > 255 or not IMAGE.match(ref) or ".." in ref:
        raise ValueError(f"bad image name: {str(ref)[:80]}")
    return ref


def _ok_app(name):
    if not APP.match(name or ""):
        raise ValueError("bad app name")
    return name


def _j(out):
    rows = []
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _dry(self):
    return self.runner.__class__.__name__.startswith("Recording")


# ─────────────────────────────── the engine ───────────────────────────────

def daemon_config(pool="", data_root="", mirror=""):
    """Docker's daemon.json as the box writes it. Only keys every Docker since 20.10 knows: an unknown key and
    dockerd does not start."""
    cfg = {"log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "3"}, "live-restore": True}
    if pool:
        if not CIDR.match(pool):
            raise ValueError("bad address pool")
        cfg["default-address-pools"] = [{"base": pool, "size": 24}]
    if data_root:
        if not re.match(r"^/[A-Za-z0-9_./-]{1,120}$", data_root) or ".." in data_root or data_root in ("/", "/etc", "/boot"):
            raise ValueError("bad data folder")
        cfg["data-root"] = data_root
    if mirror:
        if not re.match(r"^https://[A-Za-z0-9.-]+(:\d{2,5})?/?$", mirror):
            raise ValueError("bad registry mirror")
        cfg["registry-mirrors"] = [mirror]
    return cfg


DROPIN_TEXT = (
    "# EasyHotSpot: Docker must never stop the box from routing its customers. Docker sets the FORWARD policy of\n"
    "# iptables to DROP when it starts; the box's own firewall (nftables, table inet ehs) decides instead.\n"
    "[Service]\n"
    "ExecStartPost=-/bin/sh -c 'iptables -P FORWARD ACCEPT 2>/dev/null; ip6tables -P FORWARD ACCEPT 2>/dev/null; true'\n"
    "Nice=5\n")


def _os(self):
    text = self.runner.read("/etc/os-release") or ""
    kv = dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln)
    clean = {k: v.strip().strip('"') for k, v in kv.items()}
    distro = clean.get("ID", "debian")
    if distro not in ("debian", "ubuntu"):
        distro = "ubuntu" if "ubuntu" in clean.get("ID_LIKE", "") else "debian"
    return distro, clean.get("VERSION_CODENAME") or clean.get("UBUNTU_CODENAME") or "bookworm"


def cmd_docker_install(self, pool="", data_root="", mirror="", source="docker"):
    """Install the engine with compose: Docker's own packages (the newest, updated apart from the box), or the
    distribution's when Docker's site can't be reached. Then the box's settings, the FORWARD guard, the apps' network."""
    steps = []
    rc, out, _ = self.runner.run(["docker", "compose", "version"], timeout=20)     # 127: not installed yet
    have = rc == 0 and "version" in (out or "").lower() and not _dry(self)
    if not have and source == "docker":
        distro, code = _os(self)
        if not re.match(r"^[a-z]{3,20}$", code):
            raise ValueError("unknown distribution release")
        if self.runner.run(["sh", "-c", "command -v curl"], timeout=10)[0] != 0:
            # a minimal install has no curl: Docker's own steps start with it (and with ca-certificates)
            self.runner.run(["apt-get", "update", "-q"], timeout=600)
            rc, _o, err = self.runner.run(["apt-get", "install", "-y", "-q", "ca-certificates", "curl"], timeout=600)
            steps.append({"step": "curl and certificates", "ok": rc == 0, "note": (err or "").strip()[-200:]})
        self.runner.run(["install", "-m", "0755", "-d", "/etc/apt/keyrings"], timeout=10)
        rc, _o, err = self.runner.run(["curl", "-fsSL", "--max-time", "60", "-o", KEYRING,
                                       f"https://download.docker.com/linux/{distro}/gpg"], timeout=90)
        if rc == 0:
            self.runner.run(["chmod", "a+r", KEYRING], timeout=10)
            arch = (self.runner.run(["dpkg", "--print-architecture"], timeout=10)[1] or "amd64").strip() or "amd64"
            self.runner.write(APT_LIST, f"deb [arch={arch} signed-by={KEYRING}] https://download.docker.com/linux/{distro} "
                                        f"{code} stable\n", 0o644)
            rc, _o, err = self.runner.run(["apt-get", "update", "-q"], timeout=600)
        if rc == 0:
            rc, _o, err = self.runner.run(["apt-get", "install", "-y", "-q", "docker-ce", "docker-ce-cli", "containerd.io",
                                           "docker-buildx-plugin", "docker-compose-plugin"], timeout=1800)
        steps.append({"step": "Docker's packages", "ok": rc == 0, "note": (err or "").strip()[-200:]})
        if rc != 0:
            self.runner.remove(APT_LIST)                     # a half-set source would break every later apt-get
            source = "distribution"
    if not have and source == "distribution":
        self.runner.run(["apt-get", "update", "-q"], timeout=600)
        rc, _o, err = self.runner.run(["apt-get", "install", "-y", "-q", "docker.io"], timeout=1800)
        if rc != 0:
            raise RuntimeError(f"could not install Docker: {(err or '').strip()[-240:]}")
        for pkg in ("docker-compose-v2", "docker-compose-plugin"):
            if self.runner.run(["apt-get", "install", "-y", "-q", pkg], timeout=900)[0] == 0:
                break
        steps.append({"step": "The distribution's packages", "ok": True, "note": ""})
    _write_settings(self, pool, data_root, mirror)
    self.runner.run(["systemctl", "enable", "--now", "docker"], timeout=120)
    rc, _o, err = self.runner.run(["systemctl", "restart", "docker"], timeout=120)
    self.runner.run(["mkdir", "-p", APPS], timeout=10)
    self.runner.run(["chmod", "0711", ROOT], timeout=10)
    st = cmd_docker_status(self)
    if not st.get("installed") and not _dry(self):
        done = "; ".join(f"{x['step']}: {'done' if x['ok'] else 'failed ' + x['note']}" for x in steps) or "nothing ran"
        raise RuntimeError(f"the packages were installed but the docker command is still missing ({done})"[:300])
    if st.get("installed") and not st.get("running") and not _dry(self):
        _rc, log, _e = self.runner.run(["journalctl", "-u", "docker", "-n", "8", "--no-pager", "-o", "cat"], timeout=20)
        raise RuntimeError(f"Docker is installed but does not start: {(log or err or '').strip()[-240:]}")
    return {**st, "steps": steps}


def _write_settings(self, pool, data_root, mirror):
    self.runner.run(["mkdir", "-p", "/etc/docker", os.path.dirname(DROPIN)], timeout=10)
    self.runner.write(DAEMON, json.dumps(daemon_config(pool, data_root, mirror), indent=2) + "\n", 0o644)
    self.runner.write(DROPIN, DROPIN_TEXT, 0o644)
    self.runner.run(["systemctl", "daemon-reload"], timeout=30)


def cmd_docker_settings(self, pool="", data_root="", mirror="", restart=True):
    _write_settings(self, pool, data_root, mirror)
    if restart:
        self.runner.run(["systemctl", "restart", "docker"], timeout=180)
        self.runner.run(["sh", "-c", "iptables -P FORWARD ACCEPT 2>/dev/null; true"], timeout=10)
    return cmd_docker_status(self)


def cmd_docker_engine(self, action):
    """start / stop / restart the engine (apps with restart: unless-stopped come back by themselves), or update it —
    the engine's own packages only, never the box's."""
    if action in ACTIONS:
        self.runner.run(["systemctl", "enable" if action != "stop" else "disable", "docker"], timeout=30)
        rc, _o, err = self.runner.run(["systemctl", action, "docker"], timeout=180)
    elif action == "update":
        self.runner.run(["apt-get", "update", "-q"], timeout=600)
        pk = ["docker-ce", "docker-ce-cli", "containerd.io", "docker-buildx-plugin", "docker-compose-plugin"]
        if not self.runner.read(APT_LIST):
            pk = ["docker.io"]
        rc, _o, err = self.runner.run(["apt-get", "install", "-y", "-q", "--only-upgrade"] + pk, timeout=1800)
    else:
        raise ValueError("bad action")
    if rc != 0:
        raise RuntimeError((err or "").strip()[-240:] or f"could not {action} Docker")
    self.runner.run(["sh", "-c", "iptables -P FORWARD ACCEPT 2>/dev/null; true"], timeout=10)
    return cmd_docker_status(self)


def cmd_docker_status(self):
    rc, out, _ = self.runner.run(["docker", "version", "--format", "{{json .}}"], timeout=20)
    installed = rc == 0 and bool((out or "").strip()) or (_dry(self) and bool(self.runner.read(DAEMON)))
    if not installed:
        rc2, _o, _e = self.runner.run(["sh", "-c", "command -v docker"], timeout=10)
        return {"installed": rc2 == 0 and not _dry(self), "running": False}
    try:
        v = json.loads(out or "{}")
    except ValueError:
        v = {}
    server = v.get("Server") or {}
    rc, info, _ = self.runner.run(["docker", "info", "--format", "{{json .}}"], timeout=30)
    try:
        inf = json.loads(info or "{}")
    except ValueError:
        inf = {}
    crc, cout, _ = self.runner.run(["docker", "compose", "version", "--short"], timeout=20)
    frc, fout, _ = self.runner.run(["sh", "-c", "iptables -S FORWARD 2>/dev/null | head -1"], timeout=10)
    try:
        cfg = json.loads(self.runner.read(DAEMON) or "{}")
    except ValueError:
        cfg = {}
    return {"installed": True, "running": bool(server) or _dry(self), "version": server.get("Version") or (v.get("Client") or {}).get("Version", ""),
            "api": server.get("ApiVersion", ""), "compose": (cout or "").strip() if crc == 0 else "",
            "containers": inf.get("Containers", 0), "running_containers": inf.get("ContainersRunning", 0),
            "images": inf.get("Images", 0), "driver": inf.get("Driver", ""), "data_root": inf.get("DockerRootDir", ""),
            "cpus": inf.get("NCPU", 0), "memory": inf.get("MemTotal", 0), "kernel": inf.get("KernelVersion", ""),
            "forward_ok": "DROP" not in (fout or ""), "source": "docker" if self.runner.read(APT_LIST) else "distribution",
            "pool": ((cfg.get("default-address-pools") or [{}])[0]).get("base", ""), "mirror": (cfg.get("registry-mirrors") or [""])[0]}


# ─────────────────────────────── web apps (compose projects) ───────────────────────────────

def compose(name, spec):
    """The compose file of one app, from a spec the web app made. Raises ValueError on anything not allowed."""
    _ok_app(name)
    services = spec.get("services") or {}
    if not services or len(services) > 10:
        raise ValueError("an app has 1 to 10 parts")
    out, ports, named, outside = {}, 0, set(), set()
    for sname, s in services.items():
        if not SVC.match(sname):
            raise ValueError(f"bad part name: {sname[:30]}")
        image = _ok_image(s.get("image", ""))
        c = {"image": image, "restart": "unless-stopped", "container_name": f"ehs-{name}-{sname}",
             "labels": {"ehs.app": name, "ehs.part": sname}, "security_opt": ["no-new-privileges:true"],
             "networks": ["default"]}
        env = s.get("env") or {}
        if len(env) > 80:
            raise ValueError("too many settings")
        c["environment"] = {}
        for k, v in env.items():
            if not ENVK.match(k) or len(str(v)) > 4000 or "\x00" in str(v):
                raise ValueError(f"bad setting: {str(k)[:40]}")
            c["environment"][k] = str(v)
        if s.get("command"):
            cmd = s["command"]
            if not isinstance(cmd, list) or len(cmd) > 40 or any(len(str(x)) > 500 for x in cmd):
                raise ValueError("bad command")
            c["command"] = [str(x) for x in cmd]
        vols = []
        for vol in s.get("volumes") or []:
            vn, vp = str(vol.get("name", "")), str(vol.get("path", ""))
            if not VOL.match(vn) or not CPATH.match(vp) or ".." in vp or vp == "/":
                raise ValueError(f"bad folder: {vn[:30]}")
            # a named volume (ehs-<app>-<name>): it takes the image's owner, so apps that run as their own user can
            # write; the box never mounts one of its own folders into an app
            vols.append(f"{volume(name, vn)}:{vp}" + (":ro" if vol.get("read_only") else ""))
            named.add(volume(name, vn))
        if s.get("kit"):
            if s["kit"] != "django":
                raise ValueError("bad kit")
            vols += [f"{APPS}/{name}/kit:/ehs:ro", f"{volume(name, 'django')}:/ehs-data"]
            named.add(volume(name, "django"))
            outside.add(volume(name, "django"))
            c["labels"]["ehs.kit"] = kit_rev()             # a newer kit: the next start makes the container again
        if vols:
            c["volumes"] = vols
        if s.get("port"):
            cport, hport = int(s["port"]), int(s.get("host_port") or 0)
            if not (1 <= cport <= 65535) or hport not in LOCAL_PORTS:
                raise ValueError("bad port")
            c["ports"] = [f"127.0.0.1:{hport}:{cport}"]
            ports += 1
        mem, cpus = int(s.get("memory_mb") or 0), float(s.get("cpus") or 0)
        if mem:
            if not 32 <= mem <= 262144:
                raise ValueError("bad memory limit")
            c["mem_limit"] = f"{mem}m"
        if cpus:
            if not 0.1 <= cpus <= 64:
                raise ValueError("bad CPU limit")
            c["cpus"] = round(cpus, 2)
        deps = [d for d in (s.get("depends_on") or []) if d in services and d != sname]
        if deps:
            c["depends_on"] = deps
        for k in ("privileged", "network_mode", "pid", "ipc", "devices", "cap_add", "userns_mode", "cgroup_parent"):
            if s.get(k):
                raise ValueError(f"not allowed on the box: {k}")
        out[sname] = c
    if ports > 1:
        raise ValueError("one part of an app answers the web")
    doc = {"name": f"ehs-{name}", "services": out,
           "networks": {"default": {"name": f"ehs-{name}", "driver_opts": {"com.docker.network.bridge.name": bridge(name)}}}}
    if named:
        doc["volumes"] = {v: {"name": v, **({"external": True} if v in outside else {})} for v in sorted(named)}
    return doc


KIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kits", "django")
KIT_FILES = ("ehs_django.py", "ehs_settings.py")


def _kit():
    out = {}
    for f in KIT_FILES:
        with open(os.path.join(KIT, f), encoding="utf-8") as h:
            out[f] = h.read()
    return out


def kit_rev():
    import hashlib
    return hashlib.sha256("".join(_kit().values()).encode()).hexdigest()[:12]


def _hosts_json(hosts):
    """The app's addresses, for Django's ALLOWED_HOSTS: names and IPv4 addresses only."""
    out = {}
    for k in ("names", "local", "https"):
        rows = [str(h).lower() for h in (hosts or {}).get(k) or []][:60]
        out[k] = [h for h in rows if HOST.match(h) or re.match(r"^\d{1,3}(\.\d{1,3}){3}$", h)]
    return json.dumps(out) + "\n"


def _put_kit(self, name, hosts):
    """The kit's files for one app, and the volume it keeps a SQLite database and uploads in. The app may run as any
    user, so that volume (only this app has it) is open to all users inside."""
    at = f"{APPS}/{name}/kit"
    self.runner.run(["mkdir", "-p", at], timeout=20)
    self.runner.run(["chmod", "0755", at], timeout=10)
    for f, text in {**_kit(), "hosts.json": _hosts_json(hosts)}.items():
        if self.runner.read(f"{at}/{f}") != text:
            self.runner.write(f"{at}/{f}", text, 0o644)
    vol = volume(name, "django")
    rc, out, _e = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", vol], timeout=30)
    if rc != 0:
        self.runner.run(["docker", "volume", "create", "--label", f"ehs.app={name}", vol], timeout=60)
        rc, out, _e = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", vol], timeout=30)
    dest = (out or "").strip()
    if dest.startswith("/") and "/volumes/" in dest:
        self.runner.run(["chmod", "1777", dest], timeout=10)
    return dest


def _uses_kit(spec):
    return next((s for s in (spec.get("services") or {}).values() if s.get("kit") == "django"), None)


def cmd_docker_app_hosts(self, name, hosts):
    """The app got or lost an address: Django reads the new list within seconds, without a restart."""
    at = f"{APPS}/{_ok_app(name)}/kit/hosts.json"
    old, text = self.runner.read(at), _hosts_json(hosts)
    if old is None or old == text:
        return {"changed": False}
    self.runner.write(at, text, 0o644)
    return {"changed": True}


KIT_MARK = "@@ehs-django@@"
DJANGO_ASKS = {"report": ["report"], "person": ["person"],
               **{k: ["manage", k] for k in ("migrate", "showmigrations", "check", "clearsessions", "collectstatic")}}
DJANGO_PY = 'P=python; command -v python >/dev/null 2>&1 || P=python3; exec "$P" "$@"'


def _kit_answer(rc, out, err):
    line = next((ln for ln in reversed((out or "").splitlines()) if ln.startswith(KIT_MARK)), "")
    if line:
        try:
            return json.loads(line[len(KIT_MARK):])
        except ValueError:
            pass
    return {"error": ((err or "") + (out or "")).strip()[-400:] or f"no answer (exit {rc})"}


def cmd_docker_django(self, name, part, what, data=None):
    """One of a fixed list of questions to the app's own Django, inside its container. `data` goes in on stdin, so a
    password is never on a command line."""
    _ok_app(name)
    if not SVC.match(part or "") or what not in DJANGO_ASKS:
        raise ValueError("bad question")
    rc, out, err = self.runner.run(["docker", "exec", "-i", f"ehs-{name}-{part}", "sh", "-c", DJANGO_PY, "ehs",
                                    "/ehs/ehs_django.py"] + DJANGO_ASKS[what], input_text=json.dumps(data or {}), timeout=280)
    return _kit_answer(rc, out, err)


def cmd_docker_app_rescue(self, name, part):
    """Before an app first runs with its kit: the SQLite database and the uploads that are only inside the container
    that runs now go into the kept volume. Never over data that is there already."""
    _ok_app(name)
    if not SVC.match(part or ""):
        raise ValueError("bad part")
    ctr = f"ehs-{name}-{part}"
    rc, out, _e = self.runner.run(["docker", "inspect", "--format", "{{.State.Running}}", ctr], timeout=30)
    if rc != 0:
        return {"got": [], "note": "nothing ran before"}
    was_running = "true" in (out or "")
    dest = _put_kit(self, name, {})
    if _dry(self):
        return {"got": []}
    if not dest or os.listdir(dest):
        return {"got": [], "note": "its data is kept already"}
    if not was_running:                                     # its files can only be read by its own Python
        self.runner.run(["docker", "start", ctr], timeout=60)
    got = {}
    for argv in (["docker", "exec", "-u", "0", ctr, "mkdir", "-p", "/tmp/ehs-kit"],
                 ["docker", "cp", f"{APPS}/{name}/kit/.", f"{ctr}:/tmp/ehs-kit"],
                 ["docker", "exec", "-u", "0", ctr, "chmod", "-R", "a+rX", "/tmp/ehs-kit"]):
        rc, out, err = self.runner.run(argv, timeout=120)
        if rc != 0:
            got = {"error": (err or out or "").strip()[-200:] or "it does not run"}
            break
    if not got:
        rc, out, err = self.runner.run(["docker", "exec", "-u", "0", ctr, "sh", "-c", DJANGO_PY, "ehs", "/tmp/ehs-kit/ehs_django.py",
                                        "pack"], timeout=900)
        got = _kit_answer(rc, out, err)
    if got.get("error"):
        return _rescue_files(self, name, ctr, dest, got["error"])
    if got.get("got"):
        rc, out, err = self.runner.run(["docker", "cp", f"{ctr}:{got['at']}/.", dest], timeout=1800)
        if rc != 0:
            raise RuntimeError(f"the data of the version before could not be kept: {(err or '').strip()[-200:]}")
        self.runner.run(["chmod", "-R", "a+rwX", dest], timeout=300)
        self.runner.run(["chmod", "1777", dest], timeout=10)
    return {"got": got.get("got") or []}


def _rescue_files(self, name, ctr, dest, why):
    """A version that can't answer (it stops at once, say): the SQLite files it wrote, straight from its container. All
    of them are saved next to the app; when there is one, the next version uses it."""
    rc, out, err = self.runner.run(["docker", "diff", ctr], timeout=120)
    if rc != 0:
        raise RuntimeError(f"the data of the version before could not be read: {why[:200]}")
    files = [ln[2:].strip() for ln in (out or "").splitlines()
             if ln[:2] in ("A ", "C ") and re.search(r"\.(sqlite3?|db3?)$", ln.strip()) and not ln[2:].startswith(("/tmp/", "/proc/"))]
    files = [f for f in files if CPATH.match(f) and ".." not in f][:20]
    saved = f"{APPS}/{name}/saved"
    if files:
        self.runner.run(["mkdir", "-p", saved], timeout=20)
        self.runner.run(["chmod", "0700", saved], timeout=10)
    for i, f in enumerate(files):
        to = f"{saved}/{i}-{os.path.basename(f)}"
        rc, _o, err = self.runner.run(["docker", "cp", f"{ctr}:{f}", to], timeout=600)
        if rc != 0:
            raise RuntimeError(f"{f} of the version before could not be saved: {(err or '').strip()[-200:]}")
        if len(files) == 1:
            self.runner.run(["mkdir", "-p", f"{dest}/db"], timeout=20)
            self.runner.run(["cp", to, f"{dest}/db/default.sqlite3"], timeout=600)
            for tail in ("-wal", "-journal"):               # what it had not written into the file itself yet
                self.runner.run(["docker", "cp", f"{ctr}:{f}{tail}", f"{dest}/db/default.sqlite3{tail}"], timeout=600)
            self.runner.run(["chmod", "-R", "a+rwX", f"{dest}/db"], timeout=60)
    return {"got": [os.path.basename(f) for f in files], "note": why[:200]}


def volume(app, vol):
    return f"ehs-{app}-{vol}"


def bridge(name):
    """The app's own bridge: dk-<10 hex>. Docker's random br-<id> names could be taken for the box's bridges."""
    import hashlib
    return "dk-" + hashlib.sha1(name.encode()).hexdigest()[:10]


def _project(name):
    return ["docker", "compose", "-p", f"ehs-{name}", "-f", f"{APPS}/{name}/compose.json"]


def _literal(doc, before):
    """Compose fills $NAME in from its own surroundings: a "$" of a command or a password must be written "$$". A
    setting that an app already runs with stays as it was written then (its database was made with that value)."""
    old = {}
    try:
        old = (json.loads(before) if before else {}).get("services") or {}
    except ValueError:
        pass
    for part, c in doc["services"].items():
        had = (old.get(part) or {}).get("environment") or {}
        c["environment"] = {k: v if "$" in v and had.get(k) == v else v.replace("$", "$$") for k, v in c["environment"].items()}
        if c.get("command"):
            c["command"] = [x.replace("$", "$$") for x in c["command"]]
        if c.get("entrypoint"):
            c["entrypoint"] = [x.replace("$", "$$") for x in c["entrypoint"]]
    return doc


def _before_entrypoint(self, c):
    """An image with an ENTRYPOINT runs that first (often: migrate, then the server). The kit goes in front of it, so what
    it does happens with the app's real settings and database. command: sh -c <start> ehs <the app's own command>"""
    rc, out, _e = self.runner.run(["docker", "image", "inspect", "--format", "{{json .Config.Entrypoint}}", c["image"]], timeout=30)
    try:
        ep = json.loads(out) if rc == 0 and out else None
    except ValueError:
        ep = None
    cmd = c.get("command") or []
    if isinstance(ep, list) and ep and cmd[:2] == ["sh", "-c"] and len(cmd) > 4:
        c["entrypoint"], c["command"] = cmd[:4], [str(x) for x in ep] + cmd[4:]


def _open_volumes(self, doc):
    """A new, empty folder for data belongs to root; an image that runs as its own user could not write in it."""
    for c in doc["services"].values():
        vols = [v.split(":")[0] for v in c.get("volumes") or [] if not v.startswith("/") and ":ro" not in v]
        if not vols:
            continue
        rc, out, _e = self.runner.run(["docker", "image", "inspect", "--format", "{{.Config.User}}", c["image"]], timeout=30)
        if rc != 0 or (out or "").strip().split(":")[0] in ("", "0", "root"):
            continue
        for v in vols:
            rc, out, _e = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", v], timeout=30)
            at = (out or "").strip()
            try:
                if rc == 0 and at.startswith("/") and os.stat(at).st_uid == 0 and not os.stat(at).st_mode & 0o022 and not os.listdir(at):
                    self.runner.run(["chmod", "1777", at], timeout=10)
            except OSError:
                pass


def cmd_docker_app_pulse(self, name, part):
    """Is this part alive and working? Running, how often it started again, processor time so far, its last log line."""
    _ok_app(name)
    if not SVC.match(part or ""):
        raise ValueError("bad part")
    ctr = f"ehs-{name}-{part}"
    rc, out, _e = self.runner.run(["docker", "inspect", "--format",
                                   "{{.Id}} {{.State.Running}} {{.RestartCount}} {{.State.ExitCode}} {{.State.OOMKilled}} {{.State.Restarting}}", ctr], timeout=20)
    f = (out or "").split()
    if rc != 0 or len(f) != 6:
        return {"there": False}
    cpu = 0
    for p in (f"/sys/fs/cgroup/system.slice/docker-{f[0]}.scope/cpu.stat", f"/sys/fs/cgroup/docker/{f[0]}/cpu.stat",
              f"/sys/fs/cgroup/cpu,cpuacct/docker/{f[0]}/cpuacct.usage"):
        m = re.search(r"usage_usec (\d+)", self.runner.read(p) or "")
        if m:
            cpu = int(m.group(1)) // 1000
            break
        if p.endswith("cpuacct.usage") and (self.runner.read(p) or "").strip().isdigit():
            cpu = int(self.runner.read(p)) // 1000000
    _rc, o, e = self.runner.run(["docker", "logs", "--timestamps", "--tail", "1", ctr], timeout=20)
    return {"there": True, "running": f[1] == "true", "restarts": int(f[2]) if f[2].isdigit() else 0, "exit": int(f[3]) if f[3].lstrip("-").isdigit() else 0,
            "oom": f[4] == "true", "restarting": f[5] == "true", "cpu_ms": cpu, "last": ((o or "") + (e or "")).strip()[-300:]}


def _listening(text, v6=False):
    """{(port, reach)} of a /proc/net/tcp table: "any" (every address), "loop" (only the machine itself), "one"."""
    out = set()
    for ln in (text or "").splitlines()[1:]:
        f = ln.split()
        if len(f) < 4 or f[3] != "0A" or ":" not in f[1]:
            continue
        addr, port = f[1].rsplit(":", 1)
        if v6:
            how = "any" if set(addr) == {"0"} else "loop" if addr == "0" * 24 + "01000000" or addr.startswith("0" * 16 + "FFFF0000") and addr.endswith("7F") else "one"
        else:
            how = "any" if addr == "00000000" else "loop" if addr.endswith("7F") else "one"
        out.add((int(port, 16), how))
    return out


def _knock(addr, port, host, timeout=4):
    """Ask for a page with nothing but a socket. → an HTTP status, or "refused", "no way", "silent", "closed", "https", "other"."""
    import socket
    try:
        s = socket.create_connection((addr, port), timeout=timeout)
    except ConnectionRefusedError:
        return "refused"
    except OSError:
        return "no way"
    got = b""
    try:
        s.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\nUser-Agent: EasyHotSpot health check\r\nAccept: */*\r\nConnection: close\r\n\r\n".encode())
        while len(got) < 600:
            part = s.recv(600)
            if not part:
                break
            got += part
            if b"\r\n\r\n" in got:
                break
    except TimeoutError:
        return "silent" if not got else "other"
    except OSError:
        return "closed"
    finally:
        s.close()
    if got[:1] == b"\x15" or b"HTTP request to an HTTPS" in got or b"plain HTTP request was sent to HTTPS" in got:
        return "https"
    m = re.match(rb"HTTP/1\.[01] (\d{3})", got)
    return int(m.group(1)) if m else ("other" if got else "closed")


def cmd_docker_app_reach(self, name, part, port, host_port, host=""):
    """Why does an app not answer? Seen from both sides: which ports its program opened (inside, from /proc), whether it
    answers at its own address, whether the box's port leads there, and whether the way to its network is really Docker's."""
    _ok_app(name)
    port, host_port = int(port), int(host_port)
    if not SVC.match(part or "") or host_port not in LOCAL_PORTS or not 1 <= port <= 65535 or (host and not HOST.match(host)):
        raise ValueError("bad app")
    host = host or "localhost"
    rc, out, _e = self.runner.run(["docker", "inspect", f"ehs-{name}-{part}"], timeout=20)
    try:
        c = json.loads(out or "[]")[0]
    except (ValueError, IndexError):
        return {"there": False}
    st, nets = c.get("State") or {}, (c.get("NetworkSettings") or {}).get("Networks") or {}
    ip = next((n.get("IPAddress") for n in nets.values() if n.get("IPAddress")), "")
    pid = int(st.get("Pid") or 0)
    r = {"there": True, "running": bool(st.get("Running")), "ip": ip, "command": [str(x)[:300] for x in (c.get("Config") or {}).get("Cmd") or []][:40]}
    if not (r["running"] and pid):
        return r
    seen = _listening(self.runner.read(f"/proc/{pid}/net/tcp")) | _listening(self.runner.read(f"/proc/{pid}/net/tcp6"), True)
    seen = {(p, h) for p, h in seen if not (h == "loop" and p >= 32768)}          # (Docker's own name server listens on one of these)
    r["listens"] = [{"port": p, "reach": h} for p, h in sorted(seen)][:20]
    opened = sorted({p for p, h in seen if h != "loop"}, key=lambda p: (p != port, p))[:6]
    r["direct"] = {str(p): _knock(ip, p, host) for p in opened} if ip else {}
    r["box"] = _knock("127.0.0.1", host_port, host)
    if ip:
        _rc, route, _e = self.runner.run(["ip", "-j", "route", "get", ip], timeout=10)
        m = re.search(r'"dev":\s*"([^"]+)"', route or "")
        r["route"], r["bridge"] = m.group(1) if m else "", bridge(name)
    return r


def cmd_docker_app_renet(self, name):
    """Give the app a new network and new containers (its data stays): the way between it and the box is made again, on
    addresses that are free now."""
    _ok_app(name)
    self.runner.run(_project(name) + ["down", "--remove-orphans"], timeout=300)
    rc, out, err = self.runner.run(_project(name) + ["up", "-d", "--remove-orphans"], timeout=900)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-300:] or "the app did not start")
    return cmd_docker_app_state(self, name)


def cmd_docker_app_up(self, name, spec, pull=False):
    doc = compose(name, spec)
    for part, s in spec["services"].items():
        if s.get("kit"):
            _before_entrypoint(self, doc["services"][part])
    doc = _literal(doc, self.runner.read(f"{APPS}/{name}/compose.json"))
    self.runner.run(["mkdir", "-p", f"{APPS}/{name}"], timeout=20)
    self.runner.run(["chmod", "0750", f"{APPS}/{name}"], timeout=10)
    kit = _uses_kit(spec)
    if kit:
        _put_kit(self, name, kit.get("hosts"))
    self.runner.write(f"{APPS}/{name}/compose.json", json.dumps(doc, indent=2) + "\n", 0o640)
    if pull:
        rc, _o, err = self.runner.run(_project(name) + ["pull", "--quiet"], timeout=1800)
        if rc != 0:
            raise RuntimeError(f"could not download the images: {(err or '').strip()[-240:]}")
    # its files were changed while it ran (docker_app_patch): Compose does not see that, and would leave it as it is
    patched = f"{APPS}/{name}/patched"
    again = ["--force-recreate"] if self.runner.read(patched) else []
    rc, out, err = self.runner.run(_project(name) + ["up", "-d", "--remove-orphans"] + again, timeout=900)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-300:] or "the app did not start")
    if again:
        self.runner.remove(patched)
    if not _dry(self):
        _open_volumes(self, doc)
    return cmd_docker_app_state(self, name)


def cmd_docker_app_state(self, name):
    _ok_app(name)
    rc, out, _ = self.runner.run(_project(name) + ["ps", "-a", "--format", "json"], timeout=30)
    rows = _j(out)
    if not rows and (out or "").strip().startswith("["):
        try:
            rows = json.loads(out)
        except ValueError:
            rows = []
    parts = [{"part": r.get("Service", ""), "name": r.get("Name", ""), "state": r.get("State", ""),
              "status": r.get("Status", ""), "health": r.get("Health", ""), "image": r.get("Image", "")} for r in rows]
    return {"app": name, "parts": parts, "running": bool(parts) and all(p["state"] == "running" for p in parts)}


def cmd_docker_app_action(self, name, action):
    _ok_app(name)
    if action not in ACTIONS:
        raise ValueError("bad action")
    rc, _o, err = self.runner.run(_project(name) + [action], timeout=300)
    if rc != 0:
        raise RuntimeError((err or "").strip()[-240:] or f"could not {action} the app")
    return cmd_docker_app_state(self, name)


def cmd_docker_app_down(self, name, remove_data=False):
    """Stop and remove the app's containers; with remove_data also its volumes (its data) and its folder."""
    _ok_app(name)
    self.runner.run(_project(name) + ["down", "--remove-orphans"] + (["--volumes"] if remove_data else []), timeout=300)
    if remove_data:
        self.runner.run(["docker", "volume", "rm", "-f", volume(name, "django")], timeout=60)
        self.runner.run(["rm", "-rf", "--one-file-system", f"{APPS}/{name}"], timeout=300)
    return {"ok": True}


def cmd_docker_app_files(self, name, vol, archive, replace=True):
    """Put a .zip (a website) into one of the app's volumes: every path checked, nothing outside the volume, no links."""
    import shutil
    import zipfile
    _ok_app(name)
    if not VOL.match(vol or "") or not UPLOADS.match(archive or "") or ".." in archive:
        raise ValueError("bad upload")
    rc, out, err = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", volume(name, vol)], timeout=30)
    dest = (out or "").strip()
    if _dry(self):
        return {"files": 0, "dest": dest}
    if rc != 0 or not dest.startswith("/") or "/volumes/" not in dest:
        raise RuntimeError("the app's folder is not there yet: start the app once")
    real = os.path.realpath(dest)
    with zipfile.ZipFile(archive) as z:
        names = [i for i in z.infolist() if not i.is_dir()]
        if len(names) > 20000 or sum(i.file_size for i in names) > 4 * 1024 ** 3:
            raise ValueError("the archive is too big")
        # a site zipped with its folder (mysite/index.html): take what is inside that folder
        tops = {i.filename.split("/", 1)[0] for i in names}
        strip = (tops.pop() + "/") if len(tops) == 1 and all("/" in i.filename for i in names) else ""
        if replace:
            for entry in os.listdir(real):
                p = os.path.join(real, entry)
                shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)
        count = 0
        for i in names:
            rel = i.filename[len(strip):] if strip else i.filename
            target = os.path.realpath(os.path.join(real, rel))
            if not rel or rel.startswith("/") or not target.startswith(real + os.sep) or (i.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(i) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(target, 0o644)
            count += 1
    for root, dirs, _files in os.walk(real):
        for d in dirs:
            os.chmod(os.path.join(root, d), 0o755)
    return {"files": count}


# ─────────────────────────────── containers, images, logs, stats ───────────────────────────────

def cmd_docker_ps(self):
    rc, out, _ = self.runner.run(["docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"], timeout=30)
    rows = []
    for r in _j(out):
        labels = dict(kv.split("=", 1) for kv in (r.get("Labels") or "").split(",") if "=" in kv)
        rows.append({"id": r.get("ID", "")[:12], "name": r.get("Names", ""), "image": r.get("Image", ""),
                     "state": r.get("State", ""), "status": r.get("Status", ""), "created": r.get("CreatedAt", ""),
                     "ports": r.get("Ports", ""), "app": labels.get("ehs.app", ""), "part": labels.get("ehs.part", ""),
                     "job": labels.get("ehs.job", ""), "size": r.get("Size", "")})
    return {"containers": rows}


UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3,
         "tib": 1024 ** 4}


def _bytes(text):
    """Docker's sizes ("12.5MiB", "1.2kB", "3GB") in bytes."""
    m = re.match(r"^\s*([\d.]+)\s*([kKMGT]?i?B)?", text or "")
    if not m:
        return 0
    try:
        return int(float(m.group(1)) * UNITS.get((m.group(2) or "B").lower(), 1))
    except ValueError:
        return 0


def _pair(text):
    a, _, b = (text or "").partition("/")
    return _bytes(a), _bytes(b)


def cmd_docker_stats(self):
    rc, out, _ = self.runner.run(["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"], timeout=40)
    rows = []
    for r in _j(out):
        used, limit = _pair(r.get("MemUsage", ""))
        rx, tx = _pair(r.get("NetIO", ""))
        rd, wr = _pair(r.get("BlockIO", ""))
        try:
            cpu = float((r.get("CPUPerc") or "0").rstrip("%") or 0)
            memp = float((r.get("MemPerc") or "0").rstrip("%") or 0)
        except ValueError:
            cpu = memp = 0.0
        rows.append({"id": (r.get("ID") or r.get("Container") or "")[:12], "name": r.get("Name", ""), "cpu": cpu,
                     "mem": used, "mem_limit": limit, "mem_pct": memp, "rx": rx, "tx": tx, "read": rd, "write": wr,
                     "pids": int(r.get("PIDs") or 0) if str(r.get("PIDs") or "0").isdigit() else 0})
    return {"stats": rows}


def cmd_docker_logs(self, name, tail=200, since=""):
    if not CTR.match(name or ""):
        raise ValueError("bad container")
    tail = max(1, min(int(tail or 200), 5000))
    argv = ["docker", "logs", "--timestamps", "--tail", str(tail)]
    if since:
        if not re.match(r"^\d{4}-\d\d-\d\dT[\d:.]+Z?$|^\d{1,6}[smh]$", since):
            raise ValueError("bad since")
        argv += ["--since", since]
    rc, out, err = self.runner.run(argv + [name], timeout=30)
    return {"text": ((out or "") + (err or ""))[-400000:], "ok": rc == 0}


def cmd_docker_container(self, name, action):
    if not CTR.match(name or ""):
        raise ValueError("bad container")
    if action == "remove":
        argv = ["docker", "rm", "-f", name]
    elif action in ACTIONS:
        argv = ["docker", action, name]
    else:
        raise ValueError("bad action")
    rc, _o, err = self.runner.run(argv, timeout=120)
    if rc != 0:
        raise RuntimeError((err or "").strip()[-240:] or f"could not {action} {name}")
    return {"ok": True}


def cmd_docker_images(self):
    rc, out, _ = self.runner.run(["docker", "images", "--no-trunc", "--format", "{{json .}}"], timeout=30)
    rows = [{"repo": r.get("Repository", ""), "tag": r.get("Tag", ""), "id": (r.get("ID") or "").replace("sha256:", "")[:12],
             "size": r.get("Size", ""), "bytes": _bytes(r.get("Size", "")), "created": r.get("CreatedSince", ""),
             "digest": r.get("Digest", "")} for r in _j(out)]
    rc, df, _ = self.runner.run(["docker", "system", "df", "--format", "{{json .}}"], timeout=60)
    usage = [{"type": r.get("Type", ""), "total": r.get("TotalCount", ""), "active": r.get("Active", ""),
              "size": r.get("Size", ""), "bytes": _bytes(r.get("Size", "")), "reclaimable": r.get("Reclaimable", "")}
             for r in _j(df)]
    rc, vol, _ = self.runner.run(["docker", "volume", "ls", "--format", "{{json .}}"], timeout=30)
    return {"images": rows, "usage": usage, "volumes": [v.get("Name", "") for v in _j(vol)]}


def cmd_docker_image_id(self, ref):
    """The local id of an image (the digest that changes when an update was downloaded), or ""."""
    _ok_image(ref)
    rc, out, _ = self.runner.run(["docker", "image", "inspect", "--format", "{{.Id}} {{.Size}}", ref], timeout=30)
    iid, _, size = (out or "").strip().partition(" ")
    return {"id": iid if rc == 0 else "", "bytes": int(size) if size.isdigit() else 0}


def cmd_docker_ip(self, name):
    """The address of a running container on its own app network (the box asks the app's database there)."""
    if not CTR.match(name or "") or not name.startswith("ehs-"):
        raise ValueError("bad container")
    rc, out, _ = self.runner.run(["docker", "inspect", "--format",
                                  "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", name], timeout=20)
    m = re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", out or "") if rc == 0 else None
    return {"ip": m.group(0) if m else ""}


def cmd_docker_hits(self):
    """When each app was last opened through the box's web server: {app: unix time} (its access log's last change)."""
    out = {}
    try:
        names = os.listdir("/var/log/nginx")
    except OSError:
        names = []
    for n in names:
        m = re.match(r"^ehs-app-([a-z][a-z0-9-]{1,30})\.log$", n)
        if m:
            try:
                st = os.stat(f"/var/log/nginx/{n}")
            except OSError:
                continue
            if st.st_size:
                out[m.group(1)] = int(st.st_mtime)
    return {"hits": out}


def cmd_docker_pull(self, ref):
    _ok_image(ref)
    before = cmd_docker_image_id(self, ref)["id"]
    rc, out, err = self.runner.run(["docker", "pull", "--quiet", ref], timeout=3600)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-300:] or f"could not download {ref}")
    after = cmd_docker_image_id(self, ref)
    return {"ref": ref, "id": after["id"], "bytes": after["bytes"], "changed": bool(after["id"]) and after["id"] != before}


def cmd_docker_image_rm(self, ref):
    if not (IMAGE.match(ref or "") or re.match(r"^[a-f0-9]{12,64}$", ref or "")):
        raise ValueError("bad image")
    rc, _o, err = self.runner.run(["docker", "image", "rm", ref], timeout=120)
    if rc != 0:
        raise RuntimeError((err or "").strip()[-240:])
    return {"ok": True}


def cmd_docker_volume_rm(self, name):
    if not re.match(r"^ehs-cache-[a-z0-9-]{1,30}$", name or ""):
        raise ValueError("only the build caches can be removed here")
    self.runner.run(["docker", "volume", "rm", "-f", name], timeout=120)
    return {"ok": True}


def cmd_docker_prune(self, what="safe"):
    """safe: stopped build containers, dangling images, build cache older than a week. images: also unused images."""
    out = []
    for argv in (["docker", "container", "prune", "-f", "--filter", "label=ehs.job"],
                 ["docker", "image", "prune", "-f"] + (["-a"] if what == "images" else []),
                 ["docker", "builder", "prune", "-f", "--filter", "until=168h"]):
        rc, o, _e = self.runner.run(argv, timeout=900)
        m = re.search(r"Total reclaimed space:\s*(.+)", o or "")
        out.append(m.group(1).strip() if m else "0B")
    return {"reclaimed": out}


# ─────────────────────────────── pipeline steps and image builds ───────────────────────────────

def _job_paths(unit, workdir, log):
    if not UNIT.match(unit or "") or not WORK.match(workdir or "") or ".." in workdir:
        raise ValueError("bad job")
    if os.path.dirname(log) != os.path.dirname(os.path.dirname(workdir)) + "/logs" or ".." in log:
        raise ValueError("bad paths")


def _unit(unit, workdir, log, timeout):
    return ["systemd-run", "--unit", unit, "--collect", "--quiet", "--no-block", "-p", f"RuntimeMaxSec={int(timeout)}",
            "-p", f"StandardOutput=append:{log}", "-p", f"StandardError=append:{log}",
            # the step's files go back to the pipeline user, so the web app can keep its artifacts and clean up
            "-p", f"ExecStopPost=/bin/sh -c 'docker rm -f {unit} >/dev/null 2>&1; chown -R ehs-ci:ehs {workdir}; "
                  f"chmod -R u+rwX,g+rwX {workdir}'"]


def cmd_docker_job_start(self, unit, workdir, log, image, script=".ehs-step.sh", limit=3600, memory_mb=4096, cpu=200,
                         network=True, cache="", env_file=""):
    """One pipeline step in a tool image: the step's folder at /work (the only mount), its caches (Gradle, pub, npm,
    NuGet, Go) in the volume ehs-cache-<pack>, no new privileges, few capabilities, memory / CPU / process / time
    limits. The image's own user and tools; the files go back to the pipeline user afterwards."""
    _job_paths(unit, workdir, log)
    _ok_image(image)
    if not re.match(r"^\.?[A-Za-z0-9_.-]{1,60}$", script) or (env_file and not re.match(r"^\.?[A-Za-z0-9_.-]{1,60}$", env_file)):
        raise ValueError("bad file")
    if cache and not CACHE.match(cache):
        raise ValueError("bad cache")
    mem, cpus = max(256, min(int(memory_mb), 262144)), max(0.1, min(int(cpu) / 100, 64))
    argv = ["docker", "run", "--rm", "--name", unit, "--init", "--label", f"ehs.job={unit}",
            "-v", f"{workdir}:/work", "-w", "/work", "--memory", f"{mem}m", "--cpus", f"{cpus:.2f}",
            "--pids-limit", "4096", "--security-opt", "no-new-privileges:true", "--cap-drop", "ALL",
            "--network", "bridge" if network else "none", "-e", "CI=true", "-e", "HOME=/work/.home"]
    for c in CAPS:
        argv += ["--cap-add", c]
    if cache:
        argv += ["-v", f"ehs-cache-{cache}:/cache", "-e", "GRADLE_USER_HOME=/cache/gradle", "-e", "PUB_CACHE=/cache/pub",
                 "-e", "npm_config_cache=/cache/npm", "-e", "NUGET_PACKAGES=/cache/nuget", "-e", "GOMODCACHE=/cache/go",
                 "-e", "GOCACHE=/cache/go-build", "-e", "PIP_CACHE_DIR=/cache/pip", "-e", "ELECTRON_CACHE=/cache/electron",
                 "-e", "ELECTRON_BUILDER_CACHE=/cache/electron-builder"]
    if env_file:
        argv += ["--env-file", f"{workdir}/{env_file}"]
    argv += ["--entrypoint", "/bin/sh", image, "-c",
             f"mkdir -p /work/.home; if command -v bash >/dev/null; then exec bash -e /work/{script}; "
             f"else exec sh -e /work/{script}; fi"]
    wrapped = ["/bin/sh", "-c", " ".join(_q(a) for a in argv) + f"; echo $? > {workdir}/.exit"]
    rc, out, err = self.runner.run(_unit(unit, workdir, log, int(limit) + 60) + wrapped, timeout=30)
    if rc != 0:
        raise RuntimeError((err or out or "could not start the step").strip()[-300:])
    return {"unit": unit}


def cmd_docker_build(self, unit, workdir, log, tag, dockerfile="Dockerfile", context=".", limit=3600, network=True, pull=True):
    """Build an app's image from a commit (its Dockerfile), in a transient unit; status with docker_job_status."""
    _job_paths(unit, workdir, log)
    if not re.match(r"^ehs-app-[a-z][a-z0-9-]{1,30}:[A-Za-z0-9_.-]{1,64}$", tag or ""):
        raise ValueError("bad tag")
    for p in (dockerfile, context):
        if not re.match(r"^[A-Za-z0-9_./-]{1,200}$", p) or ".." in p or p.startswith("/"):
            raise ValueError("bad path")
    argv = ["docker", "build", *(["--pull"] if pull else []), "--label", f"ehs.job={unit}", "-t", tag, "-f", f"{workdir}/{dockerfile}",
            "--network", "default" if network else "none", f"{workdir}/{context}"]
    wrapped = ["/bin/sh", "-c", "DOCKER_BUILDKIT=1 " + " ".join(_q(a) for a in argv) + f"; echo $? > {workdir}/.exit"]
    rc, out, err = self.runner.run(_unit(unit, workdir, log, int(limit)) + wrapped, timeout=30)
    if rc != 0:
        raise RuntimeError((err or out or "could not start the build").strip()[-300:])
    return {"unit": unit, "tag": tag}


# ─────────────────────────────── the fast lane: a few changed files, no new image to wait for ───────────────────────────────
# A commit that changes a page or some code needs neither its packages again nor a new container. Its files go
#   * into a thin layer on the image that runs (docker_app_layer): what the next start, a copy and a roll back use, and
#   * into the container that runs (docker_app_patch), whose server then reads them: nobody notices a break.
# Before the server reads them they are tried inside the container; what does not pass is put back.
QPATH = re.compile(r"^/[^\x00-\x1f\x7f]{1,400}$")
QDO = """set -e
here=${0%/*}
owner() { set -- $(ls -ldn "$1"); echo "$3:$4"; }
put() {
  if [ -e "$2" ]; then cat "$here/$1" > "$2"
  else
    d=${2%/*}; t=$d; up=${d:-/}
    while [ ! -e "$up" ]; do t=$up; up=${up%/*}; up=${up:-/}; done
    own=$(owner "$up"); new=; [ -e "$d" ] || new=$t
    [ -z "$new" ] || mkdir -p "$d"; cat "$here/$1" > "$2"; chmod 644 "$2"; chown "$own" "$2"
    [ -z "$new" ] || chown -R "$own" "$new"
  fi
  [ "$3" != x ] || chmod a+x "$2"
}
"""
QTRY = r"""
import json, os, re, sys, traceback
ask = json.loads(os.environ["EHS_Q"])
def end(**k):
    print("\n@@q" + json.dumps(k)); sys.stdout.flush(); os._exit(0)
for p in ask:
    if p.endswith(".py"):
        try:
            compile(open(p, "rb").read(), p, "exec")
        except SyntaxError as e:
            end(bad="%s, line %s: %s" % (p, e.lineno, e.msg))
if not os.path.isfile("manage.py"):
    end(ok=1)
kit = os.path.isfile("/ehs/ehs_django.py")
sys.path.insert(0, os.getcwd())
try:
    if kit:
        sys.path.insert(0, "/ehs")
        import ehs_django
        ehs_django.enter()
        if all("/static" in p and re.search(r"\.(css|js|mjs|map|json|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|mp[34]|webm)$", p) for p in ask):
            import ehs_settings
            if not ehs_django.needs_collect(vars(ehs_settings)):
                end(ok=1)
    elif not os.environ.get("DJANGO_SETTINGS_MODULE"):
        m = re.search(r"DJANGO_SETTINGS_MODULE['\"]\s*,\s*['\"]([\w.]+)", open("manage.py").read())
        os.environ["DJANGO_SETTINGS_MODULE"] = m.group(1)
    import django
    django.setup()
    from django.urls import get_resolver
    get_resolver().url_patterns
except BaseException as e:
    at = [f for f, _l, _n, _t in traceback.extract_tb(sys.exc_info()[2])]
    text = "%s: %s" % (type(e).__name__, str(e)[:300])
    mine = [p for p in ask if any(os.path.realpath(p) == os.path.realpath(f) for f in at)]
    end(**({"bad": mine[-1] + ": " + text} if mine else {"unsure": text}))
from django.conf import settings
from django.template import TemplateSyntaxError, engines
for b in engines.all():
    if type(b).__name__ != "DjangoTemplates":
        continue
    for d in b.template_dirs:
        for p in ask:
            if p.startswith(str(d).rstrip("/") + "/") and os.path.isfile(p):
                try:
                    b.get_template(os.path.relpath(p, str(d)))
                except TemplateSyntaxError as e:
                    line = getattr(getattr(e, "token", None), "lineno", None)
                    end(bad="%s%s: %s" % (os.path.relpath(p, os.getcwd()), ", line %s" % line if line else "", e))
                except Exception:
                    pass
root = str(getattr(settings, "STATIC_ROOT", None) or "")
if any("/static" in p and not p.endswith(".py") for p in ask) and root and os.path.isdir(root) and os.listdir(root):
    ns = {k: getattr(settings, k, None) for k in ("STORAGES", "STATICFILES_STORAGE")}
    if not kit or ehs_django.needs_collect(ns):
        try:
            from django.core.management import call_command
            call_command("collectstatic", interactive=False, verbosity=0)
        except Exception as e:
            end(unsure="collectstatic: %s" % str(e)[:200])
end(ok=1)
"""


def _quick(name, workdir, put, drop):
    _ok_app(name)
    if not WORK.match(workdir or "") or ".." in workdir:
        raise ValueError("bad folder")
    if len(put) + len(drop) > 400 or any(not re.match(r"^[no]/\d{1,4}$", str(n)) or x not in ("", "x") for n, _p, x in put):
        raise ValueError("bad files")
    for p in [p for _n, p, _x in put] + list(drop):
        if not QPATH.match(p) or ".." in p.split("/") or p.startswith(("/proc/", "/sys/", "/dev/", "/ehs")):
            raise ValueError("bad path")
    return QDO + "".join(f"put {n} {_q(p)} {x or '-'}\n" for n, p, x in put) + "".join(f"rm -f {_q(p)}\n" for p in drop)


def cmd_docker_app_layer(self, name, tag, base, workdir, put, drop, after=()):
    """The changed files (workdir/q/n/0, 1…) as one layer on the image that runs. `after`: the project's own RUN lines that
    collect its static files."""
    script = _quick(name, workdir, put, drop)
    for t in (tag, base):
        if not re.match(rf"^ehs-app-{re.escape(name)}:[A-Za-z0-9_.-]{{1,64}}$", t or ""):
            raise ValueError("bad tag")
    if len(after) > 5 or any(not re.match(r"^RUN [^\x00-\x1f]{1,600}$", a) or "collectstatic" not in a for a in after):
        raise ValueError("bad step")
    rc, user, err = self.runner.run(["docker", "image", "inspect", "--format", "{{.Config.User}}", base], timeout=30)
    if rc != 0:
        raise RuntimeError("the image that runs is not there any more")
    user = (user or "").strip()
    if user and not re.match(r"^[A-Za-z0-9_.:-]{1,80}$", user):
        raise RuntimeError("the image runs as an unusual user")
    self.runner.write(f"{workdir}/q/do.sh", script, 0o644)
    self.runner.write(f"{workdir}/q/Dockerfile", "\n".join([f"FROM {base}", "USER 0", "RUN --mount=type=bind,source=.,target=/ehs-q sh /ehs-q/do.sh",
                                                         *([f"USER {user}"] if user else []), *after, ""]), 0o644)
    rc, out, err = self.runner.run(["env", "DOCKER_BUILDKIT=1", "docker", "build", "-q", "--network", "none", "-t", tag, f"{workdir}/q"], timeout=300)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-300:] or "the layer could not be made")
    return {"tag": tag}


WEB_ONLY = re.compile(r"(^|/)(nginx|apache2|httpd|php-fpm\S*|caddy)\b")
PROGRAM = re.compile(r"(^|[/ ])(python[\d.]*|node|npm|uvicorn|daphne|hypercorn|gunicorn|ruby|puma|java|bun|deno)\b")


def _top(self, ctr):
    rc, out, _e = self.runner.run(["docker", "top", ctr, "-eo", "pid,ppid,args"], timeout=20)
    rows = [ln.split(None, 2) for ln in (out or "").splitlines()[1:]] if rc == 0 else []
    return [(int(a), int(b), c) for a, b, c in (r for r in rows if len(r) == 3) if a.isdigit() and b.isdigit()]


def _gunicorn(rows):
    """→ (its first process, its workers)"""
    g = {p: pp for p, pp, a in rows if "gunicorn" in a and not re.match(r"^(\S*/)?(ba|da|a)?sh\b", a)}
    first = [p for p, pp in g.items() if pp not in g]
    return (first[0], {p for p, pp in g.items() if pp == first[0]}) if len(first) == 1 else (0, set())


def _reads(self, ctr, rows):
    """How this server takes changed files while it runs → {"code": how, "pages": how}; "" = not at all.
    hup: gunicorn's own way · again: the kit starts the same process again · pages: the kit forgets its pages · none: it
    reads its files at every request (nginx, Apache)"""
    first, _w = _gunicorn(rows)
    if first:
        rc, out, _e = self.runner.run(["docker", "exec", ctr, "sh", "-c", "cat /proc/1/cmdline | tr '\\0' ' '; echo $GUNICORN_CMD_ARGS; cat gunicorn.conf.py 2>/dev/null; true"], timeout=20)
        no = "preload" in (out or "") or any("--preload" in a for _p, _pp, a in rows)
        return {"code": "" if no else "hup", "pages": "" if no else "hup"}
    if any(PROGRAM.search(a) for _p, _pp, a in rows):
        rc, out, _e = self.runner.run(["docker", "exec", ctr, "sh", "-c", f"cd {KIT_TMP} && ls pages-ok code-ok 2>/dev/null; true"], timeout=20)
        have = (out or "").split()
        return {"code": "again" if "code-ok" in have else "", "pages": "pages" if "pages-ok" in have else ""}
    web = "none" if any(WEB_ONLY.search(a) for _p, _pp, a in rows) else ""
    return {"code": web, "pages": web}


KIT_TMP = "/tmp/ehs-django"                              # TMP of agent/kits/django/ehs_django.py


def _take(self, ctr, how):
    """The server reads the changed files. → it did"""
    import time
    if how == "none":
        return True
    if how == "pages":
        return self.runner.run(["docker", "exec", "-u", "0", ctr, "sh", "-c", f"echo 1 > {KIT_TMP}/pages"], timeout=20)[0] == 0
    t0 = time.time()
    if how == "again":
        if self.runner.run(["docker", "kill", "-s", "USR2", ctr], timeout=20)[0] != 0:
            return False
        gone = False
        while time.time() - t0 < 45:
            time.sleep(0.15)
            there = self.runner.run(["docker", "exec", ctr, "sh", "-c", f"[ -e {KIT_TMP}/code-ok ]"], timeout=20)[0] == 0
            gone = gone or not there
            if gone and there:
                return True
        return False
    # gunicorn: new workers first, then the old ones finish what they do
    first, old = _gunicorn(_top(self, ctr))
    if not first or self.runner.run(["kill", "-HUP", str(first)], timeout=10)[0] != 0:
        return False
    while time.time() - t0 < 40:
        time.sleep(0.15)
        now, workers = _gunicorn(_top(self, ctr))
        if now != first:
            return False
        if workers - old and (not workers & old or time.time() - t0 > 3):
            return True
    return False


def cmd_docker_app_patch(self, name, part, others, workdir, put, drop, was_put, was_drop):
    """Into the parts that run. → {"ok", "how"} | {"need": why it has to start again instead} | {"refused": what is wrong in it}"""
    do, back = _quick(name, workdir, put, drop), _quick(name, workdir, was_put, was_drop)
    parts = [part, *others]
    if len(parts) > 10 or any(not SVC.match(p or "") for p in parts):
        raise ValueError("bad part")
    ctr = f"ehs-{name}-{part}"
    rows = _top(self, ctr)
    if not rows:
        return {"need": "it does not run"}
    how = _reads(self, ctr, rows)["code" if any(p.endswith(".py") for p in [x[1] for x in put] + list(drop)) else "pages"]
    if not how:
        return {"need": "its server can't read this while it runs"}
    self.runner.write(f"{workdir}/q/do.sh", do, 0o644)
    self.runner.write(f"{workdir}/q/back.sh", back, 0o644)
    done = []
    self.runner.write(f"{APPS}/{name}/patched", how + "\n", 0o640)
    for p in parts:
        c = f"ehs-{name}-{p}"
        self.runner.run(["docker", "exec", "-u", "0", c, "rm", "-rf", "/tmp/ehs-quick"], timeout=30)
        rc, _o, err = self.runner.run(["docker", "cp", "-q", f"{workdir}/q", f"{c}:/tmp/ehs-quick"], timeout=120)
        if rc == 0:
            done.append(p)
            rc, _o, err = self.runner.run(["docker", "exec", "-u", "0", c, "sh", "/tmp/ehs-quick/do.sh"], timeout=120)
        if rc != 0:
            _back(self, name, done)
            return {"need": f"its files can't be changed while it runs ({(err or '').strip()[-120:]})"}
    if how != "none":
        rc, out, err = self.runner.run(["docker", "exec", "-i", "-e", "EHS_Q=" + json.dumps([p for _n, p, _x in put]), ctr, "sh", "-c",
                                        "P=python; command -v python >/dev/null 2>&1 || P=python3; exec \"$P\" -B -"], input_text=QTRY, timeout=90)
        m = re.findall(r"(?m)^@@q(\{.*\})$", out or "")
        got = json.loads(m[-1]) if m else {"unsure": (err or out or "").strip()[-200:]}
        if not got.get("ok"):
            _back(self, name, done)
            return {"refused": got["bad"]} if got.get("bad") else {"need": got.get("unsure") or "it could not be tried"}
    if not _take(self, ctr, how):
        _back(self, name, done)
        _take(self, ctr, how)
        return {"need": "its server did not take the new files while it ran"}
    return {"ok": True, "how": how}


def _back(self, name, parts):
    for p in parts:
        self.runner.run(["docker", "exec", "-u", "0", f"ehs-{name}-{p}", "sh", "/tmp/ehs-quick/back.sh"], timeout=120)


def cmd_docker_app_patch_back(self, name, part, others=()):
    """The new files did not answer well: the ones of before, at once."""
    _ok_app(name)
    if any(not SVC.match(p or "") for p in [part, *others]):
        raise ValueError("bad part")
    _back(self, name, [part, *others])
    ctr, how = f"ehs-{name}-{part}", (self.runner.read(f"{APPS}/{name}/patched") or "").strip()
    if how and _take(self, ctr, how):
        return {"ok": True}
    return {"ok": self.runner.run(["docker", "restart", ctr], timeout=120)[0] == 0}


def cmd_docker_job_status(self, unit):
    if not UNIT.match(unit or ""):
        raise ValueError("bad job")
    rc, out, _ = self.runner.run(["systemctl", "show", unit, "-p", "ActiveState", "-p", "Result", "-p", "LoadState"], timeout=15)
    kv = dict(ln.split("=", 1) for ln in (out or "").splitlines() if "=" in ln)
    active = kv.get("ActiveState", "inactive")
    return {"running": not (active in ("inactive", "failed") or kv.get("LoadState") == "not-found"), "result": kv.get("Result", "")}


def cmd_docker_job_stop(self, unit):
    if not UNIT.match(unit or ""):
        raise ValueError("bad job")
    self.runner.run(["docker", "rm", "-f", unit], timeout=60)
    self.runner.run(["systemctl", "stop", unit], timeout=60)
    return {"ok": True}


def _q(a):
    import shlex
    return shlex.quote(str(a))


# ─────────────────────────────── the apps' nginx sites ───────────────────────────────

def proxy_text(apps, cert="/etc/easyhotspot/tls/cert.pem", key="/etc/easyhotspot/tls/key.pem"):
    """nginx sites: name.apps.<domain> on 80/443 for the staff networks only; an app with a public port also answers
    there (the box's firewall opens only that port on the internet)."""
    L = ["# EasyHotSpot web apps (Docker) — written by the box; edits are lost at the next change", ""]
    seen_public = set()
    for a in apps:
        name = _ok_app(a.get("name", ""))
        port = int(a.get("port") or 0)
        ports = [int(p) for p in a.get("ports") or [port]]
        if any(p not in LOCAL_PORTS and p not in FAR_PORTS for p in ports) or len(ports) > 9:
            raise ValueError("bad port")
        to, retry, conn = f"http://127.0.0.1:{ports[0]}", [], "$ehs_app_upgrade"
        if a.get("ports"):
            # the app is on more than one box: pages are read from all of them, whatever changes something goes to its home
            # (ports[0]). One that does not answer is skipped; a file a copy does not have yet is asked of the next.
            v = name.replace("-", "_")
            L += [f"upstream ehs_home_{v} {{ server 127.0.0.1:{ports[0]} max_fails=0; keepalive 16; }}"]
            if len(ports) > 1:
                L += [f"upstream ehs_read_{v} {{ least_conn; " + " ".join(f"server 127.0.0.1:{p} max_fails=2 fail_timeout=5s;" for p in ports) + " keepalive 32; }",
                      f"map \"$request_method$http_upgrade\" $ehs_to_{v} {{ default ehs_home_{v}; GET ehs_read_{v}; HEAD ehs_read_{v}; }}"]
                to = f"http://$ehs_to_{v}"
                retry = ["        proxy_next_upstream error timeout http_502 http_503 http_504 http_404;", f"        proxy_next_upstream_tries {len(ports)};",
                         "        proxy_connect_timeout 3s;"]
            else:
                to = f"http://ehs_home_{v}"
            conn = "$ehs_app_keep"
            L += [""]
        hosts = [h for h in (a.get("hosts") or []) if HOST.match(h)]
        allow = [c for c in (a.get("allow") or []) if CIDR.match(c)]
        body = [f"    client_max_body_size {max(1, min(int(a.get('upload_mb') or 64), 2048))}m;",
                "    location / {", f"        proxy_pass {to};", "        proxy_http_version 1.1;", *retry,
                # the name AND port the browser used (http://10.10.10.2:8101): $host drops the port, and the app's
                # same-origin checks (Django's CSRF) and the links it makes then point elsewhere
                "        proxy_set_header Host $ehs_app_host;", "        proxy_set_header X-Real-IP $remote_addr;",
                "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
                "        proxy_set_header X-Forwarded-Proto $scheme;", "        proxy_set_header X-Forwarded-Host $ehs_app_host;",
                "        proxy_set_header X-Forwarded-Port $server_port;", "        proxy_set_header Upgrade $http_upgrade;",
                f"        proxy_set_header Connection {conn};", "        proxy_read_timeout 300s;",
                "        error_page 502 504 = @ehs_wake;", "    }",
                # nothing answers on the app's port: it sleeps (wake it), or it is stopped — the box says which
                "    location @ehs_wake {", f"        rewrite ^ /docker/wake/{name}/ break;",
                "        proxy_pass http://127.0.0.1:8000;", "        proxy_http_version 1.1;",
                "        proxy_set_header Host $ehs_app_host;", "        proxy_set_header X-Real-IP $remote_addr;",
                "        proxy_set_header X-EHS-Wake 1;", "        proxy_set_header Cookie \"\";",
                "        proxy_read_timeout 60s;", "    }"]
        if hosts:
            L += ["server {", "    listen 80;", "    listen 443 ssl;", f"    server_name {' '.join(hosts)};",
                  f"    ssl_certificate {cert};", f"    ssl_certificate_key {key};",
                  f"    access_log /var/log/nginx/ehs-app-{name}.log;"]
            L += [f"    allow {c};" for c in allow] + (["    deny all;"] if allow else [])
            L += body + ["}", ""]
        pub = int(a.get("public_port") or 0)
        if pub:
            if pub not in PUBLIC_PORTS or pub in seen_public:
                raise ValueError("bad public port")
            seen_public.add(pub)
            L += ["server {", f"    listen {pub};", "    server_name _;", f"    access_log /var/log/nginx/ehs-app-{name}.log;"]
            L += [f"    allow {c};" for c in (a.get("public_allow") or []) if CIDR.match(c)]
            L += (["    deny all;"] if any(CIDR.match(c) for c in (a.get("public_allow") or [])) else [])
            L += body + ["}", ""]
    if any(line.startswith("server {") for line in L):
        L.insert(1, "map $http_upgrade $ehs_app_upgrade { default upgrade; '' close; }")
        L.insert(2, "map $http_host $ehs_app_host { default $http_host; '' $host; }")
        if any("$ehs_app_keep" in line for line in L):
            L.insert(3, "map $http_upgrade $ehs_app_keep { default upgrade; '' ''; }")
    return "\n".join(L) + "\n"


def cmd_docker_proxy(self, apps):
    text = proxy_text(apps or [])
    old = self.runner.read(PROXY)
    if old == text:
        return {"changed": False}
    self.runner.write(PROXY, text, 0o644)
    rc, _o, err = self.runner.run(["nginx", "-t", "-q"], timeout=30)
    if rc != 0:
        if old is None:
            self.runner.remove(PROXY)
        else:
            self.runner.write(PROXY, old, 0o644)
        raise RuntimeError(f"nginx refused the sites: {(err or '').strip()[-240:]}")
    self.runner.run(["systemctl", "reload", "nginx"], timeout=30)
    return {"changed": True}


SERVICES = ("docker", "containerd", "nginx", "ehs-web", "ehs-worker", "ehs-worker-fast", "ehs-beat", "ehs-agent",
            "postgresql", "redis-server", "dnsmasq", "ehs-radius")


def cmd_docker_services(self):
    """The services the monitor shows, from a fixed list: active / inactive / failed, and since when."""
    rc, out, _ = self.runner.run(["systemctl", "show", *[f"{n}.service" for n in SERVICES], "-p", "Id", "-p", "ActiveState",
                                  "-p", "SubState", "-p", "ActiveEnterTimestamp", "-p", "NRestarts", "-p", "MemoryCurrent"],
                                 timeout=20)
    rows, cur = [], {}
    for line in (out or "").splitlines() + [""]:
        if not line.strip():
            if cur.get("Id"):
                mem = cur.get("MemoryCurrent", "")
                rows.append({"name": cur["Id"].removesuffix(".service"), "state": cur.get("ActiveState", ""),
                             "sub": cur.get("SubState", ""), "since": cur.get("ActiveEnterTimestamp", ""),
                             "restarts": int(cur.get("NRestarts") or 0) if str(cur.get("NRestarts", "0")).isdigit() else 0,
                             "memory": int(mem) if mem.isdigit() else 0})
            cur = {}
            continue
        k, _, v = line.partition("=")
        cur[k] = v
    return {"services": rows}


# each web app has a queue of its own: one that downloads a big image never keeps another from starting
OWN.update(dict.fromkeys(("docker_app_up", "docker_app_renet", "docker_app_action", "docker_app_down", "docker_app_files", "docker_app_rescue",
                          "docker_app_layer", "docker_app_patch", "docker_app_patch_back"),
                         lambda args: f"docker-app:{args.get('name', '')}"))
COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_docker_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
