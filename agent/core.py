"""
The EasyHotSpot root agent.

The web app runs unprivileged; anything that touches the kernel goes through
this small, whitelisted command set.  The Agent class is transport-agnostic and
takes a `runner` so it can be exercised in tests / dry-run mode without root.
"""
import contextlib
import json
import logging
import os
import re
import shlex
import subprocess
import threading
import shutil
import time
from pathlib import Path

from engine import tc
from engine.util import ConfigError, ifname, ip4, mac

log = logging.getLogger("ehs.agent")

STATE_DIR = Path(os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot"))
SAFE_PATH_PREFIXES = ("/etc/easyhotspot/", "/etc/systemd/network/50-ehs-", "/etc/dnsmasq.d/easyhotspot",
                      "/etc/ppp/peers/ehs-", "/etc/ppp/chap-secrets.d/", "/var/lib/easyhotspot/",
                      "/etc/wireguard/taptap-wg.conf", "/etc/systemd/network/10-ehs-bootstrap.network",
                      "/etc/systemd/resolved.conf.d/easyhotspot.conf", "/etc/ssh/sshd_config.d/50-easyhotspot.conf",
                      "/etc/cups/cupsd.conf",
                      # EHS Talk: only the call server files Talk writes (agent/talk.py OWNED), never the rest
                      "/etc/asterisk/pjsip.conf", "/etc/asterisk/extensions.conf", "/etc/asterisk/http.conf",
                      "/etc/asterisk/rtp.conf", "/etc/asterisk/cdr.conf", "/etc/asterisk/cdr_custom.conf")
ALLOWED_SERVICES = {"dnsmasq", "systemd-networkd", "nginx", "ehs-web", "ehs-worker", "ehs-beat",
                    "lldpd", "ssh", "wg-quick@ehs0", "wg-quick@taptap-wg", "chrony", "ehs-rosapi",
                    "systemd-resolved", "ehs-suricata", "ehs-secd", "ehs-lab", "cups", "avahi-daemon", "ehs-printd",
                    "wg-quick@ehs-link", "ehs-radius", "ehs-honeypot", "ehs-worker-fast", "ehs-ai-worker",
                    "ehs-iot", "ehs-fleet", "mosquitto", "ehs-team", "ehs-proxy", "ehs-line", "ehs-scribe", "asterisk"}
# Every hotspot login, logout, speed change and usage reading takes the agent's main lock.  Nothing slow may hold
# it: found in the field — the nightly IDS rule download (minutes), a traceroute (up to a minute) or a service
# restart held it, every login waited, the web workers filled up waiting for the agent, and the box looked frozen.
#   LOCK_FREE   read-only, or only asks the network: never waits, never makes anyone wait
#   OWN_LOCK    slow and changes something that is not the hotspot's: one at a time, but in its own queue
LOCK_FREE = {"ping", "neighbor", "neighbors", "lldp", "conntrack_top", "flows_take", "diag", "net_status",
             "lease_info", "addr_in_use", "dhcp_servers", "ids_status", "wg_status", "wan_state",
             "appliance_identity", "console_facts", "security_probe", "health"}
OWN_LOCK = {"ids_update_rules": "ids-rules", "update": "update", "console_lockdown": "console",
            "release_lease": "lab", "lab_release_leases": "lab", "service": "service", "security_fix": "security",
            "link_partner_up": "link-partner", "link_partner_down": "link-partner",   # restarts a WireGuard interface
            "disk_clean": "disk"}            # walks /var/log: never holds up logins or an apply
SELF_LOCKED = {"power_harden", "power_undo"}     # the health watch's protections: they serialise themselves
SLOW_HOLD = 3.0          # a main-lock hold longer than this is remembered (System › Box health shows it)
SURICATA_CONF = "/etc/easyhotspot/suricata/suricata.yaml"
SURICATA_SOCKET = "/run/ehs-suricata/suricata.socket"
SURICATA_RULES = "/var/lib/easyhotspot/suricata/rules"


class ShellRunner:
    def run(self, cmd, input_text=None, timeout=60, check=False):
        try:
            res = subprocess.run(cmd, shell=isinstance(cmd, str), input=input_text, capture_output=True,
                                 text=True, timeout=timeout)
        except FileNotFoundError:
            # the program is not installed (docker before Docker is): answer the way a shell does, 127, so every
            # "is it there?" check reads it as missing instead of the whole command failing
            name = (cmd[0] if cmd else "") if isinstance(cmd, (list, tuple)) else str(cmd).split(" ", 1)[0]
            if check:
                raise RuntimeError(f"{name}: not installed")
            return 127, "", f"{name}: command not found"
        if check and res.returncode != 0:
            raise RuntimeError(f"{cmd!r} failed: {res.stderr.strip()}")
        return res.returncode, res.stdout, res.stderr

    def write(self, path, content, mode=0o644):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".ehs-tmp")
        tmp.write_text(content)
        os.chmod(tmp, mode)
        os.replace(tmp, p)

    def read(self, path):
        p = Path(path)
        return p.read_text() if p.exists() else None

    def remove(self, path):
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass

    def listdir(self, path, prefix=""):
        p = Path(path)
        return [str(x) for x in p.glob(prefix + "*")] if p.exists() else []


class RecordingRunner(ShellRunner):
    """Dry-run runner: records everything, touches nothing."""

    def __init__(self):
        self.commands, self.files = [], {}

    def run(self, cmd, input_text=None, timeout=60, check=False):
        self.commands.append(cmd if input_text is None else f"{cmd} <<< [{len(input_text)} bytes]")
        if isinstance(cmd, str) and cmd.startswith("nft -j list set"):
            return 0, json.dumps({"nftables": []}), ""
        return 0, "", ""

    def write(self, path, content, mode=0o644):
        self.files[str(path)] = content

    def read(self, path):
        return self.files.get(str(path))

    def remove(self, path):
        self.files.pop(str(path), None)

    def listdir(self, path, prefix=""):
        return [k for k in self.files if k.startswith(str(Path(path) / prefix))]


class Agent:
    def __init__(self, runner=None, state_file=None):
        self.runner = runner or ShellRunner()
        self.state_file = Path(state_file or STATE_DIR / "agent-state.json")
        self.lock = threading.RLock()
        self.state = {"clients": {}, "last_bundle": None, "prev_bundle": None, "wan": {}, "ids": {}}
        self._rollback_timer = None
        self.pending_confirm = None
        self._own_locks = {}
        self.slow = []                       # main-lock holds/waits longer than SLOW_HOLD
        self.holder = None                   # who holds the main lock now: {"cmd", "since", "at", "tid"}
        self.health = None                   # agent.health.Health, started by the server
        self.socket_path = None              # set by the server: the health watch asks the agent there, too
        self.restoring = False               # the last configuration is being put back (start)
        self._save_seq = self._saved_seq = 0
        self._save_lock = threading.Lock()
        self._save_event = threading.Event()
        self._save_data = None
        self._saver = None
        self._load()

    # ------------------------------------------------------------ state
    def _load(self):
        try:
            if isinstance(self.runner, RecordingRunner):
                return
            if self.state_file.exists():
                self.state.update(json.loads(self.state_file.read_text()))
        except Exception:  # corrupted state must never stop the agent
            log.exception("could not load agent state")

    def _save(self):
        if isinstance(self.runner, RecordingRunner):
            return
        # Background threads (WAN monitor, route refresh, rollback timer) save too.  Found with EasyHotSpot Lab:
        # two saves sharing one temp file made a login fail ("No such file … agent-state.tmp").  Serialise,
        # and give every writer its own temp file.
        # The picture is taken under the lock (quick); the disk write is not: a slow or worn SD card, or a disk
        # busy with IDS logs, once held every login behind one state write.  In the agent the saver thread
        # writes, at most a few times a second, always the newest picture.
        with self.lock:
            data = json.dumps(self.state)
            self._save_seq += 1
            seq = self._save_seq
        if self._saver is not None:
            self._save_data = (seq, data)
            self._save_event.set()
            return
        self._write_state(seq, data)

    def _write_state(self, seq, data):
        with self._save_lock:
            if seq <= self._saved_seq:         # a newer picture is already on disk
                return
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_name(f".{self.state_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(data)
            os.replace(tmp, self.state_file)
            self._saved_seq = seq

    def start_saver(self):
        def loop():
            while True:
                self._save_event.wait()
                self._save_event.clear()
                try:
                    self.flush()
                except Exception:
                    log.exception("could not save agent state")
                time.sleep(0.3)               # a burst of logins becomes one write
        self._saver = threading.Thread(target=loop, daemon=True, name="state-saver")
        self._saver.start()

    def flush(self):
        item = self._save_data
        if item:
            self._write_state(*item)

    # ---------------------------------------------------------- dispatch
    def handle(self, request):
        cmd = request.get("cmd")
        args = request.get("args") or {}
        fn = getattr(self, f"cmd_{cmd}", None)
        if not fn or not re.match(r"^[a-z_]+$", cmd or ""):
            return {"ok": False, "error": f"unknown command {cmd!r}"}
        try:
            if cmd in LOCK_FREE or cmd in SELF_LOCKED:     # never queue behind a burst of logins or an apply
                return {"ok": True, "result": fn(**args)}
            if cmd in OWN_LOCK:
                key = OWN_LOCK[cmd]                         # a function: one queue for each thing it names (each web app)
                with self._own_locks.setdefault(key(args) if callable(key) else key, threading.Lock()):
                    return {"ok": True, "result": fn(**args)}
            with self.held(cmd):
                return {"ok": True, "result": fn(**args)}
        except (ConfigError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # pragma: no cover
            log.exception("command %s failed", cmd)
            # which command and where: the page shows this line, and the full trace is in `journalctl -u ehs-agent`
            tb = exc.__traceback__
            while tb is not None and tb.tb_next is not None:
                tb = tb.tb_next
            where = f" ({os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno})" if tb is not None else ""
            return {"ok": False, "error": f"internal error in {cmd}: {exc.__class__.__name__}: {exc}{where}"}

    @contextlib.contextmanager
    def held(self, who):
        """The main lock, remembering who holds it and since when (the health watch sees a stuck holder) and
        any hold or wait longer than SLOW_HOLD (System › Box health lists them)."""
        asked = time.monotonic()
        with self.lock:
            got = time.monotonic()
            outer = self.holder
            if outer is None:
                self.holder = {"cmd": who, "since": got, "at": time.time(), "tid": threading.get_ident()}
            try:
                yield
            finally:
                if outer is None:
                    self.holder = None
                held, waited = time.monotonic() - got, got - asked
                if held > SLOW_HOLD or waited > SLOW_HOLD:
                    self.slow.append({"at": time.time(), "cmd": who, "held": round(held, 1), "waited": round(waited, 1)})
                    del self.slow[:-50]
                    log.warning("agent: %s held the lock %.1f s (waited %.1f s)", who, held, waited)

    # -------------------------------------------------------------- basic
    def cmd_ping(self):
        return {"pong": True, "time": time.time(), "pending_confirm": self.pending_confirm,
                "restoring": self.restoring}

    def restore(self):
        """At start: the last configuration back and every paid client re-admitted — a reboot or power cut never kicks
        customers whose time is not finished.  The server already answers meanwhile (pages say "starting", the health
        watch's self-test passes); logins and changes wait for the main lock instead of finding nobody there."""
        if not self.state.get("last_bundle"):
            return False
        self.restoring = True
        try:
            with self.held("restore at start"):
                self._apply_bundle(self.state["last_bundle"])
                self._restore_geo()             # country blocks: their own table (agent/geoblock.py)
            log.info("restored last configuration and %d clients", len(self.state.get("clients") or {}))
            return True
        except Exception:
            log.exception("restore at start failed")
            return False
        finally:
            self.restoring = False

    # ------------------------------------------------------- apply / safe
    def cmd_apply(self, bundle, confirm_timeout=0):
        """
        bundle = {files:{path:content}, nft:str, cmds:[...], restart:[svc], reload:[svc],
                  remove_glob:[(dir,prefix)]}
        With confirm_timeout>0 the previous config is restored automatically unless
        `confirm` arrives in time ("commit confirmed" — never lock yourself out).
        """
        for path in bundle.get("files", {}):
            if not path.startswith(SAFE_PATH_PREFIXES):
                raise ValueError(f"refusing to write {path}")
        # validate the firewall before touching anything
        if bundle.get("nft"):
            rc, _, err = self.runner.run("nft -c -f -", input_text=bundle["nft"])
            if rc != 0:
                raise ValueError(f"firewall validation failed: {err.strip()}")
        snapshot = self._snapshot(bundle)
        self._apply_bundle(bundle)
        self.state["prev_bundle"] = snapshot
        self.state["last_bundle"] = bundle
        self._save()
        if confirm_timeout and int(confirm_timeout) > 0:
            self._arm_rollback(int(confirm_timeout))
        return {"applied": True, "confirm_required": bool(confirm_timeout), "commands": len(bundle.get("cmds", []))}

    def _snapshot(self, bundle):
        files = {}
        for path in bundle.get("files", {}):
            files[path] = self.runner.read(path)
        rc, out, _ = self.runner.run("nft list table inet ehs")
        nft = None
        if rc == 0 and out.strip():
            nft = "table inet ehs\ndelete table inet ehs\n" + out
        last = self.state.get("last_bundle") or {}
        return {"files": files, "nft": nft, "cmds": last.get("cmds", []),
                "restart": bundle.get("restart", []), "reload": bundle.get("reload", []),
                "networkd_ifaces": sorted(set(bundle.get("networkd_ifaces", [])) | set(last.get("networkd_ifaces", []))),
                "route_refresh": last.get("route_refresh", []), "meta": last.get("meta")}

    def _apply_bundle(self, bundle):
        net_changed = False
        self._changed = set()
        for d, prefix in bundle.get("remove_glob", []):
            for existing in self.runner.listdir(d, prefix):
                if existing not in bundle.get("files", {}):
                    self.runner.remove(existing)
                    net_changed = net_changed or existing.startswith("/etc/systemd/network/")
        for path, content in bundle.get("files", {}).items():
            before = self.runner.read(path)
            if content is None:
                if before is not None:
                    self._changed.add(path)
                    self.runner.remove(path)
                    net_changed = net_changed or path.startswith("/etc/systemd/network/")
            elif before != content:
                self._changed.add(path)
                mode = 0o600 if "secret" in path or "chap" in path or "wireguard" in path else \
                    0o640 if path.startswith("/etc/asterisk/") else 0o644          # the call server's passwords
                self.runner.write(path, content, mode)
                net_changed = net_changed or path.startswith("/etc/systemd/network/")
        if any(p.startswith("/etc/asterisk/") for p in bundle.get("files", {})) and \
                not isinstance(self.runner, RecordingRunner):
            try:                                # the agent's own modules.conf, before this Apply starts the call server
                from . import talk
                talk.ensure_modules()
            except OSError as e:
                log.warning("talk: modules.conf not written: %s", e)
        if net_changed:
            # links keep their old .network until reconfigured (e.g. the boot-time DHCP file)
            self.runner.run("networkctl reload || true")
            for dev in bundle.get("networkd_ifaces", []):
                self.runner.run(f"networkctl reconfigure {ifname(dev)} 2>/dev/null || true")
        for svc in bundle.get("restart", []):
            if svc in ALLOWED_SERVICES:
                self.runner.run(f"systemctl restart {svc}")
        if bundle.get("nft"):
            rc, _, err = self.runner.run("nft -f -", input_text=bundle["nft"])
            if rc != 0:
                raise RuntimeError(f"nft apply failed: {err.strip()}")
            self._restore_clients()  # sets were recreated → re-add logged-in users
        for c in bundle.get("cmds", []):
            self.runner.run(c)
        for svc in bundle.get("reload", []):
            if svc in ALLOWED_SERVICES:
                self.runner.run(f"systemctl reload-or-restart {svc}")
        for svc, paths in (bundle.get("restart_if_changed") or {}).items():
            if svc in ALLOWED_SERVICES and any(p in self._changed for p in paths):
                self.runner.run(f"systemctl restart {svc}")
        self._schedule_route_refresh(bundle)

    def _schedule_route_refresh(self, bundle):
        """DHCP leases arrive seconds after (re)configuration: re-derive routes a few times."""
        cmds = bundle.get("route_refresh") or []
        if not cmds or isinstance(self.runner, RecordingRunner):
            return

        def worker():
            for delay in (3, 6, 10, 20, 30):
                time.sleep(delay)
                with self.lock:
                    for c in cmds:
                        self.runner.run(c)
        threading.Thread(target=worker, daemon=True, name="route-refresh").start()

    def cmd_refresh_routes(self):
        bundle = self.state.get("last_bundle") or {}
        for c in bundle.get("route_refresh") or []:
            self.runner.run(c)
        return {"refreshed": len(bundle.get("route_refresh") or [])}

    def cmd_net_status(self):
        out = {}
        for key, cmd in (("routes", "ip -4 route show"), ("rules", "ip rule show"), ("dns", "resolvectl dns"),
                         ("links", "networkctl list --no-pager")):
            rc, o, e = self.runner.run(cmd, timeout=10)
            out[key] = (o or e).strip()
        return out

    def _arm_rollback(self, seconds):
        if self._rollback_timer:
            self._rollback_timer.cancel()
        self.pending_confirm = {"deadline": time.time() + seconds}
        self._rollback_timer = threading.Timer(seconds, self._auto_rollback)
        self._rollback_timer.daemon = True
        self._rollback_timer.start()

    def _auto_rollback(self):
        with self.lock:
            if self.pending_confirm:
                log.warning("configuration not confirmed in time — rolling back")
                self.cmd_rollback()

    def cmd_confirm(self):
        if self._rollback_timer:
            self._rollback_timer.cancel()
        was = bool(self.pending_confirm)
        self.pending_confirm = None
        return {"confirmed": was}

    def cmd_rollback(self):
        prev = self.state.get("prev_bundle")
        if self._rollback_timer:
            self._rollback_timer.cancel()
        self.pending_confirm = None
        if not prev:
            return {"rolled_back": False, "reason": "no previous configuration"}
        self._apply_bundle(prev)
        self.state["last_bundle"], self.state["prev_bundle"] = prev, None
        self._save()
        return {"rolled_back": True}

    # ------------------------------------------------------- hotspot auth
    def _alloc_minor(self):
        used = {c["minor"] for c in self.state["clients"].values() if c.get("minor")}
        for m in range(0x10, 0x9998):
            if m not in used:
                return m
        raise RuntimeError("shaper class pool exhausted")

    def cmd_hs_login(self, ip, iface, mac_addr=None, timeout=0, down_kbps=0, up_kbps=0,
                     burst_down_kbps=0, burst_up_kbps=0, session_id=None):
        ip, iface = ip4(ip), ifname(iface)
        if mac_addr:
            mac_addr = mac(mac_addr)
        existing = self.state["clients"].get(ip)
        if existing:
            # nft add does not refresh an existing element's timeout or MAC.
            self.cmd_hs_logout(ip)
        minor = existing["minor"] if existing else self._alloc_minor()
        t = f" timeout {int(timeout)}s" if timeout else ""
        self.runner.run(f"nft add element inet ehs hs_metered {{ {ip} }}")
        self.runner.run(f"nft add element inet ehs hs_auth {{ {ip}{t} }}")
        self.runner.run(f"nft add element inet ehs hs_acct_dl {{ {ip}{t} }}")
        self._bind(ip, mac_addr, t, existing)
        for c in tc.client_add_cmds(iface, minor, ip, int(down_kbps), int(up_kbps),
                                     int(burst_down_kbps), int(burst_up_kbps)):
            self.runner.run(c)
        # drop pre-login conntrack entries so the redirect does not "stick"
        self.runner.run(f"conntrack -D -s {ip} -p tcp --dport 80 2>/dev/null || true")
        self.state["clients"][ip] = {"iface": iface, "mac": mac_addr, "minor": minor, "down": int(down_kbps),
                                     "up": int(up_kbps), "bd": int(burst_down_kbps), "bu": int(burst_up_kbps),
                                     "session": session_id, "since": time.time(),
                                     "expires": time.time() + int(timeout) if timeout else 0}
        self._save()
        return {"ip": ip, "minor": minor}

    def _bind(self, ip, mac_addr, t="", existing=None):
        """Remember which device owns a logged-in IP (nft: hs_bind / hs_bind_ip)."""
        old = (existing or {}).get("mac")
        if old and old != mac_addr:
            self._unbind(ip, old)
        if mac_addr:
            self.runner.run(f"nft add element inet ehs hs_bind {{ {ip} . {mac_addr}{t} }} 2>/dev/null || true")
            self.runner.run(f"nft add element inet ehs hs_bind_ip {{ {ip}{t} }} 2>/dev/null || true")

    def _unbind(self, ip, mac_addr):
        self.runner.run(f"nft delete element inet ehs hs_bind_ip {{ {ip} }} 2>/dev/null || true")
        if mac_addr:
            self.runner.run(f"nft delete element inet ehs hs_bind {{ {ip} . {mac_addr} }} 2>/dev/null || true")

    def cmd_neighbor(self, ip):
        """MAC of one IP (cheap: the portal asks on every page)."""
        ip = ip4(ip)
        rc, out, _ = self.runner.run(f"ip -j neigh show to {ip}")
        try:
            rows = json.loads(out or "[]")
        except json.JSONDecodeError:
            rows = []
        for r in rows:
            if r.get("lladdr") and r.get("dst") == ip and r.get("state") != ["FAILED"]:
                return {"ip": ip, "mac": r["lladdr"].lower(), "iface": r.get("dev")}
        return {"ip": ip, "mac": None}

    def cmd_update(self, action, sha=None, repo=None, reboot=False, trigger="manual", token=None, to=None):
        """Start the root updater in its own transient service (so restarting the agent cannot kill it).

        Updates come from one place only (engine/update_source.py, or EHS_UPDATE_* in root's ehs.env on a developer's
        box): another repository is refused, and the GitHub token is root's own — `token` from the web app is
        ignored (kept in the signature for older web apps during an update)."""
        from engine.update_source import same_repo, source
        if action not in ("stage", "install", "rollback", "verify", "refresh"):
            raise ValueError("bad action")
        if sha is not None and not re.match(r"^[0-9a-f]{7,40}$", str(sha)):
            raise ValueError("bad commit id")
        if repo is not None and not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", str(repo)):
            raise ValueError("bad repository name")
        src = source()
        if repo is not None and not same_repo(repo, src["repo"]):
            raise ValueError("updates only come from this box's own update source")
        if action == "stage":
            repo = src["repo"]
        if isinstance(self.runner, RecordingRunner):          # dry-run / tests: show what would run
            self.runner.run(f"systemd-run ehs-updater {action} {sha or ''}")
            return {"unit": f"ehs-update-{action}-dry", "action": action}
        upd = "/var/lib/easyhotspot-updates"
        os.makedirs(upd, exist_ok=True)
        os.chmod(upd, 0o755)
        tok = os.path.join(upd, "token")          # only root can read it: root's EHS_UPDATE_TOKEN, or none
        if src["token"]:
            fd = os.open(tok, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(src["token"])
        elif os.path.exists(tok):
            os.remove(tok)
        # the updater runs from a copy: the install replaces the original under its feet. (Its own name, not `src`:
        # reusing `src` here made every install fail with "string indices must be integers, not 'str'".)
        script = "/opt/easyhotspot/packaging/ehs-updater.py"
        dst = "/run/ehs-updater.py"
        shutil.copy2(script, dst)
        os.chmod(dst, 0o700)
        args = [action]
        if action == "stage":
            args += ["--repo", repo, "--sha", sha]
        elif action == "install":
            args += ["--sha", sha, "--trigger", re.sub(r"[^a-z]", "", str(trigger))[:20] or "manual",
                     "--repo", src["repo"]]
            if reboot:
                args.append("--reboot")
        elif action == "rollback" and to:
            if not re.match(r"^[0-9a-f]{7,40}$", str(to)):
                raise ValueError("bad commit id")
            args += ["--to", to]
        unit = f"ehs-update-{action}-{int(time.time())}"
        rc, out, err = self.runner.run(
            "systemd-run --collect --no-block --unit=" + unit + " --property=TimeoutStopSec=1800 "
            "/usr/bin/python3 " + dst + " " + " ".join(shlex.quote(a) for a in args))
        if rc != 0:
            raise RuntimeError(f"could not start the updater: {(err or out).strip()[:200]}")
        return {"unit": unit, "action": action}

    PYTHON_EXTRAS = {"tplinkrouterc6u": "tplinkrouterc6u>=5.40,<6", "sherpa-onnx": "sherpa-onnx>=1.12,<3"}   # what the owner may add (Devices › TP-Link; the ears of Meeting Notes)

    def cmd_python_extra(self, name, action="install"):
        """A Python package the box does not ship, added to (or taken from) the app on the owner's word: only the
        ones listed in PYTHON_EXTRAS (the TP-Link login library, GPLv3; sherpa-onnx, speech to text, Apache-2.0)."""
        spec = self.PYTHON_EXTRAS.get(name)
        if not spec:
            raise ValueError(f"{name!r} is not a package the box adds")
        pip = os.path.join("/opt/easyhotspot", "venv", "bin", "pip")
        if not os.path.exists(pip):
            raise RuntimeError("the app's Python is not at /opt/easyhotspot/venv")
        cmd = [pip, "install", "-q", "--disable-pip-version-check", spec] if action == "install" else \
            [pip, "uninstall", "-y", "-q", name]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=840)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "pip failed").strip()[-400:])
        return {"name": name, "action": action}

    def cmd_disk_clean(self, what, dry_run=True):
        """Space only root can clear (agent/disk.py): a fixed list, previewed first. what="sizes": how big those
        places are. On a dry-run agent (tests, DRY_RUN) only EHS_DISK_ROOT is looked at — never the real disk."""
        from agent import disk
        root = os.environ.get("EHS_DISK_ROOT", "")
        if isinstance(self.runner, RecordingRunner) and not root:
            return {"what": what, "dry_run": True, "items": [], "count": 0, "size": 0, "freed": 0, "errors": [],
                    "note": "dry run: the real disk is not looked at"} if what != "sizes" else {}
        if what == "sizes":
            return disk.sizes(root)
        if what not in disk.ALL:
            raise ValueError(f"{what!r} is not a clean-up the agent does")
        return disk.clean(what, dry_run=bool(dry_run), root=root)

    def cmd_release_lease(self, ip, address, iface):
        """Ask local dnsmasq to release one exact dynamic lease. No daemon restart."""
        ip, address, iface = ip4(ip), mac(address), ifname(iface)
        if iface.startswith("-"):
            raise ValueError("Invalid interface")
        lines = self.runner.read("/var/lib/misc/easyhotspot.leases") or ""
        for line in lines.splitlines():
            fields = line.split()
            if len(fields) < 4 or fields[1].lower() != address or fields[2] != ip or fields[0] == "0":
                continue
            args = ["/usr/bin/dhcp_release", iface, ip, address]
            if len(fields) >= 5 and fields[4] != "*":
                if not re.fullmatch(r"[0-9a-fA-F:]{2,768}", fields[4]):
                    raise ValueError("Unsupported DHCP client ID")
                args.append(fields[4])
            self.runner.run(args, timeout=5, check=True)
            return {"requested": ip}
        raise ValueError("Dynamic lease changed. Refresh and try again.")

    def cmd_lab_release_leases(self, prefix="02:1a:b0"):
        """EasyHotSpot Lab clean-up: forget DHCP leases of simulated devices so the pool is free again."""
        if not re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){1,5}$", prefix):
            raise ValueError("bad prefix")
        path = "/var/lib/misc/easyhotspot.leases"
        try:
            with open(path) as f:
                lines = f.readlines()
        except FileNotFoundError:
            return {"removed": 0}
        keep = [ln for ln in lines if not (len(ln.split()) > 2 and ln.split()[1].lower().startswith(prefix))]
        removed = len(lines) - len(keep)
        if removed:
            self.runner.run("systemctl stop dnsmasq")
            with open(path, "w") as f:
                f.writelines(keep)
            self.runner.run("systemctl start dnsmasq")
        return {"removed": removed}

    def cmd_hs_set_rate(self, ip, down_kbps, up_kbps):
        ip = ip4(ip)
        c = self.state["clients"].get(ip)
        if not c:
            raise ValueError(f"{ip} is not logged in")
        for cmd in tc.client_add_cmds(c["iface"], c["minor"], ip, int(down_kbps), int(up_kbps)):
            self.runner.run(cmd)
        c.update(down=int(down_kbps), up=int(up_kbps))
        self._save()
        return {"ip": ip}

    def cmd_hs_logout(self, ip):
        ip = ip4(ip)
        c = self.state["clients"].pop(ip, None)
        self._unbind(ip, (c or {}).get("mac"))
        self.runner.run(f"nft delete element inet ehs hs_metered {{ {ip} }} 2>/dev/null || true")
        self.runner.run(f"nft delete element inet ehs hs_auth {{ {ip} }} 2>/dev/null || true")
        self.runner.run(f"nft delete element inet ehs hs_acct_dl {{ {ip} }} 2>/dev/null || true")
        if c:
            for cmd in tc.client_del_cmds(c["iface"], c["minor"]):
                self.runner.run(cmd)
        self.runner.run(f"conntrack -D -s {ip} 2>/dev/null || true")
        self.runner.run(f"conntrack -D -d {ip} 2>/dev/null || true")
        self._save()
        return {"ip": ip, "was_logged_in": bool(c)}

    def _restore_clients(self):
        self._restore_ids()
        now = time.time()
        for ip, c in list(self.state["clients"].items()):
            if c.get("expires") and c["expires"] <= now:
                self.state["clients"].pop(ip)
                continue
            remaining = max(1, int(c["expires"] - now)) if c.get("expires") else 0
            t = f" timeout {remaining}s" if remaining else ""
            self.runner.run(f"nft add element inet ehs hs_metered {{ {ip} }}")
            self.runner.run(f"nft add element inet ehs hs_auth {{ {ip}{t} }}")
            self.runner.run(f"nft add element inet ehs hs_acct_dl {{ {ip}{t} }}")
            self._bind(ip, c.get("mac"), t)
            for cmd in tc.client_add_cmds(c["iface"], c["minor"], ip, c["down"], c["up"], c.get("bd", 0), c.get("bu", 0)):
                self.runner.run(cmd)

    def cmd_hs_sync(self, clients):
        """Make the kernel match the DB exactly (DB is the source of truth)."""
        want = {c["ip"]: c for c in clients}
        removed = [ip for ip in list(self.state["clients"]) if ip not in want]
        for ip in removed:
            self.cmd_hs_logout(ip)
        added = 0
        for ip, c in want.items():
            cur = self.state["clients"].get(ip)
            ttl = int(c.get("timeout") or 0)
            expires = (cur or {}).get("expires") or 0
            if (not cur or cur.get("down") != c.get("down_kbps") or cur.get("up") != c.get("up_kbps")
                    or cur.get("session") != c.get("session") or cur.get("mac") != (c.get("mac") or None)
                    or cur.get("iface") != c["iface"] or bool(ttl) != bool(expires)
                    or (ttl and (expires <= time.time() or expires > time.time() + ttl + 2))):
                self.cmd_hs_login(ip=ip, iface=c["iface"], mac_addr=c.get("mac"), timeout=c.get("timeout", 0),
                                  down_kbps=c.get("down_kbps", 0), up_kbps=c.get("up_kbps", 0),
                                  session_id=c.get("session"))
                added += 1
        return {"removed": removed, "added": added}

    def cmd_hs_counters(self):
        """{ip: {"up": bytes, "down": bytes}} from nft set element counters."""
        out = {}
        for setname, key in (("hs_auth", "up"), ("hs_acct_dl", "down")):
            rc, js, _ = self.runner.run(f"nft -j list set inet ehs {setname}")
            if rc != 0:
                continue
            for item in json.loads(js or "{}").get("nftables", []):
                for el in (item.get("set") or {}).get("elem", []):
                    e = el.get("elem", el) if isinstance(el, dict) else el
                    if isinstance(e, dict):
                        ip = e.get("val")
                        nbytes = ((e.get("counter") or {}).get("bytes")) or 0
                    else:
                        ip, nbytes = e, 0
                    if isinstance(ip, str):
                        out.setdefault(ip, {"up": 0, "down": 0})[key] = nbytes
        return out

    def cmd_hs_clients(self):
        return self.state["clients"]

    def cmd_mac_block(self, mac_addr, block=True):
        m = mac(mac_addr)
        verb = "add" if block else "delete"
        self.runner.run(f"nft {verb} element inet ehs hs_blocked_mac {{ {m} }} 2>/dev/null || true")
        return {"mac": m, "blocked": block}

    def cmd_mac_bypass(self, mac_addr, bypass=True):
        """An IP binding on this box's hotspot starts or ends now (the MAC rule keeps it over the next Apply)."""
        m = mac(mac_addr)
        verb = "add" if bypass else "delete"
        self.runner.run(f"nft {verb} element inet ehs hs_bypass_mac {{ {m} }} 2>/dev/null || true")
        return {"mac": m, "bypass": bypass}

    # ---------------------------------------------------------- discovery
    def cmd_neighbors(self):
        rc, out, _ = self.runner.run("ip -j neigh show")
        try:
            rows = json.loads(out or "[]")
        except json.JSONDecodeError:
            rows = []
        return [{"ip": r.get("dst"), "mac": r.get("lladdr"), "iface": r.get("dev"), "state": r.get("state")}
                for r in rows if r.get("lladdr") and "." in (r.get("dst") or "")]

    def cmd_lldp(self):
        rc, out, _ = self.runner.run("lldpctl -f json0", timeout=10)
        return json.loads(out) if rc == 0 and out.strip() else {}

    def cmd_flows_take(self):
        """Traffic analytics: the box's own traffic since the last call, per device / address / port
        (agent/flows.py). The meter starts on the first call and stops when nobody asks any more."""
        if getattr(self, "_flows", None) is None:
            from agent.flows import FlowMeter
            self._flows = FlowMeter(self.runner)
        return self._flows.take()

    def cmd_conntrack_top(self, limit=20):
        rc, out, _ = self.runner.run("conntrack -L -o extended 2>/dev/null | awk '{print $7}' | sort | uniq -c | sort -rn | head -n %d" % int(limit))
        res = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].startswith("src="):
                res.append({"ip": parts[1][4:], "connections": int(parts[0])})
        return res

    # ------------------------------------------------------- diagnostics
    def cmd_diag(self, kind, target, iface=None, count=4):
        target = str(target)
        if not re.match(r"^[a-zA-Z0-9.\-:]{1,253}$", target):
            raise ValueError("bad target")
        dev = f"-I {ifname(iface)} " if iface else ""
        count = max(1, min(int(count), 20))
        cmds = {
            "ping": f"ping -c {count} -W 2 {dev}{shlex.quote(target)}",
            "traceroute": f"traceroute -n -w 2 -q 1 -m 20 {('-i ' + ifname(iface) + ' ') if iface else ''}{shlex.quote(target)}",
            "dns": f"dig +short {shlex.quote(target)} @127.0.0.1",
            "mtr": f"mtr -n -r -c {count} {shlex.quote(target)}",
            "arping": f"arping -c {count} {('-I ' + ifname(iface) + ' ') if iface else ''}{shlex.quote(target)}",
        }
        if kind not in cmds:
            raise ValueError("unknown diagnostic")
        rc, out, err = self.runner.run(cmds[kind], timeout=60)
        return {"rc": rc, "output": out + err}

    def cmd_service(self, name, action):
        if name not in ALLOWED_SERVICES or action not in ("restart", "reload", "status", "start", "stop", "enable", "disable"):
            raise ValueError("service/action not allowed")
        rc, out, err = self.runner.run(f"systemctl {action} {name} --no-pager")
        return {"rc": rc, "output": out + err}

    def cmd_power(self, action):
        if action not in ("reboot", "poweroff"):
            raise ValueError("bad power action")
        self.runner.run(f"systemd-run --on-active=3 systemctl {action}")
        return {"scheduled": action}

    # ------------------------------------------------------------- box health
    def _health(self):
        if self.health is None:
            from agent.health import Health
            self.health = Health(self)        # not started: the server starts the watch; here it only answers
        return self.health

    def cmd_health(self, history=True):
        """Box health: sleeps, stalls, abrupt ends and their likely cause; live pressure; the protections."""
        return self._health().report(history=bool(history))

    def cmd_power_harden(self, keys=None, force=False):
        """Switch protections on (None: every automatic one that is off)."""
        from engine import power
        if keys is not None and (not isinstance(keys, list) or any(k not in power.KEYS for k in keys)):
            raise ValueError("unknown protection")
        return self._health().keep(keys=keys, force=bool(force))

    def cmd_power_undo(self, key):
        from engine import power
        if key not in power.UNDO:
            raise ValueError("this protection can't be switched off here")
        return self._health().undo(key)

    def cmd_wan_state(self):
        for _ in range(5):                   # the WAN monitor updates it as we read: take a clean copy
            try:
                return json.loads(json.dumps(self.state.get("wan", {})))
            except RuntimeError:
                time.sleep(0.01)
        return {}

    def cmd_write_file(self, path, content):
        if not path.startswith(SAFE_PATH_PREFIXES):
            raise ValueError(f"refusing to write {path}")
        self.runner.write(path, content, 0o600 if "wireguard" in path else 0o644)
        return {"written": path}

    def cmd_wg_status(self, iface="taptap-wg"):
        iface = ifname(iface)
        rc, out, _ = self.runner.run(f"wg show {iface} dump")
        lines = out.strip().splitlines()
        if rc != 0 or len(lines) < 2:
            return {"up": False}
        peer = lines[1].split("\t")
        return {"up": True, "endpoint": peer[2] if len(peer) > 2 else "", "latest_handshake": int(peer[4]) if len(peer) > 4 and peer[4].isdigit() else 0,
                "rx": int(peer[5]) if len(peer) > 5 and peer[5].isdigit() else 0, "tx": int(peer[6]) if len(peer) > 6 and peer[6].isdigit() else 0}


# ====================================================================== Shield (IDS/IPS)
def _ids_methods():
    """Security commands, attached to Agent below (kept together for readability)."""

    def _restore_ids(self):
        now = time.time()
        for ip, b in list(self.state.setdefault("ids", {}).items()):
            left = int(b["until"] - now) if b.get("until") else 0
            if b.get("until") and left <= 0:
                self.state["ids"].pop(ip)
                continue
            t = f" timeout {left}s" if left else ""
            self.runner.run(f"nft add element inet ehs {b['set']} {{ {ip}{t} }} 2>/dev/null || true")

    def cmd_ids_block(self, ip, seconds=3600, quarantine=False):
        ip = ip4(ip)
        st = "ids_quarantine" if quarantine else "ids_block"
        seconds = int(seconds or 0)
        t = f" timeout {seconds}s" if seconds else ""
        self.runner.run(f"nft delete element inet ehs {st} {{ {ip} }} 2>/dev/null || true")
        self.runner.run(f"nft add element inet ehs {st} {{ {ip}{t} }}")
        self.runner.run(f"conntrack -D -s {ip} 2>/dev/null || true")
        if not quarantine:
            self.runner.run(f"conntrack -D -d {ip} 2>/dev/null || true")
        self.state.setdefault("ids", {})[ip] = {"set": st, "until": time.time() + seconds if seconds else None}
        self._save()
        return {"ip": ip, "set": st, "seconds": seconds}

    def cmd_mt_sets(self, nas=(), flows=(), cache=None, customers=None, routes=None):
        """Refresh the MikroTik routers' addresses in the firewall now (a router got a new address by DHCP):
        RADIUS and Traffic Flow from them keep coming in without a full Apply. customers: the routers' hotspot
        networks (phones with their own address reach the portal and the emergency app); routes: replies to them go
        back through their router (engine/routing.py router_route_cmds)."""
        from engine.routing import router_route_cmds
        from engine.util import net4
        nas = sorted({net4(x).removesuffix("/32") for x in nas or ()})
        flows = sorted({net4(x).removesuffix("/32") for x in flows or ()})
        script = ""
        sets = [("mt_nas", nas), ("mt_flows", flows)]
        if cache is not None:                          # customers of routers whose web goes through the cache
            sets.append(("mt_cache", sorted({net4(x).removesuffix("/32") for x in cache or ()})))
        if customers is not None:
            sets.append(("mt_hs", sorted({net4(x).removesuffix("/32") for x in customers or ()})))
        for name, els in sets:
            script += f"flush set inet ehs {name}\n"
            if els:
                script += f"add element inet ehs {name} {{ {', '.join(els)} }}\n"
        rc, _, err = self.runner.run("nft -f -", input_text=script)
        if rc != 0:
            raise RuntimeError(f"firewall not updated: {(err or '').strip()[:200]}")
        if routes is not None:
            for cmd in router_route_cmds(routes):
                self.runner.run(cmd, timeout=10)
        return {"nas": nas, "flows": flows}

    def cmd_lease_info(self, iface):
        """What DHCP gave the box on this port: address, gateway, DNS, the server, time left."""
        dev = ifname(iface)
        out = {"iface": dev}
        idx = (self.runner.read(f"/sys/class/net/{dev}/ifindex") or "").strip()
        text = self.runner.read(f"/run/systemd/netif/leases/{idx}") if idx else None
        for line in (text or "").splitlines():
            k, _, v = line.partition("=")
            out[k.strip().lower()] = v.strip()
        rc, o, _ = self.runner.run(f"ip -j -4 addr show dev {dev}", timeout=10)
        try:
            info = json.loads(o or "[]")
            out["addresses"] = [f"{a['local']}/{a['prefixlen']}" for i in info for a in i.get("addr_info", [])
                                if a.get("family") == "inet"]
            out["dynamic"] = any(a.get("dynamic") for i in info for a in i.get("addr_info", []))
        except (json.JSONDecodeError, KeyError, TypeError):
            out["addresses"] = []
        rc, o, _ = self.runner.run(f"ip -4 route show default dev {dev}; ip -4 route show table all default dev {dev}",
                                   timeout=10)
        m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", o or "")
        if m:
            out.setdefault("router", m.group(1))
        return out

    def cmd_addr_in_use(self, iface, ip=None, ips=None):
        """Does anything answer for this address on the port?  → {"in_use": bool, "mac": "..."}
        With ips=[...]: all at once → {"used": {ip: mac}}."""
        from engine import l2probe
        dev = ifname(iface)
        if ips is not None:
            ips = [ip4(x) for x in ips][:64]
            if isinstance(self.runner, RecordingRunner):
                return {"used": {}, "dry": True}
            return {"used": l2probe.arp_scan(dev, ips)}
        ip = ip4(ip)
        if isinstance(self.runner, RecordingRunner):
            return {"in_use": False, "mac": "", "dry": True}
        mac = l2probe.arp_probe(dev, ip)
        return {"in_use": bool(mac), "mac": mac}

    def cmd_dhcp_servers(self, iface, wait=4.5):
        """Which DHCP servers answer on this port (a DISCOVER only — nothing is leased)."""
        from engine import l2probe
        dev = ifname(iface)
        if isinstance(self.runner, RecordingRunner):
            return {"servers": [], "dry": True}
        return {"servers": l2probe.dhcp_probe(dev, wait=max(1.0, min(float(wait), 8.0)))}

    def cmd_ids_unblock(self, ip):
        ip = ip4(ip)
        for st in ("ids_block", "ids_quarantine"):
            self.runner.run(f"nft delete element inet ehs {st} {{ {ip} }} 2>/dev/null || true")
        self.state.setdefault("ids", {}).pop(ip, None)
        self._save()
        return {"ip": ip, "unblocked": True}

    def cmd_ids_sync(self, items):
        """items: [{ip, seconds, quarantine}] — the database's active blocks; anything else is removed."""
        want = {ip4(i["ip"]): i for i in items}
        for ip in list(self.state.setdefault("ids", {})):
            if ip not in want:
                self.cmd_ids_unblock(ip)
        for ip, i in want.items():
            self.cmd_ids_block(ip, i.get("seconds", 0), i.get("quarantine", False))
        return {"blocked": len(want)}

    def cmd_ids_status(self):
        rc, out, _ = self.runner.run("systemctl show ehs-suricata -p ActiveState -p SubState -p NRestarts", timeout=5)
        props = dict(line.split("=", 1) for line in (out or "").splitlines() if "=" in line)
        state = props.get("ActiveState") or "unknown"
        info = {"service": state, "sub": props.get("SubState", ""), "rules_file": False, "rules": 0}
        try:
            info["restarts"] = int(props.get("NRestarts") or 0)
        except ValueError:
            info["restarts"] = 0
        if state != "active" or info["restarts"]:
            rc, out, _ = self.runner.run("journalctl -u ehs-suricata -n 6 -o cat --no-pager 2>/dev/null; "
                                         "tail -n 6 /var/log/easyhotspot/suricata/suricata.log 2>/dev/null", timeout=10)
            info["log"] = (out or "")[-1500:]
        rc, out, _ = self.runner.run("grep -m1 -o -w ssse3 /proc/cpuinfo", timeout=5)
        info["cpu_ok"] = isinstance(self.runner, RecordingRunner) or "ssse3" in (out or "")
        rc, out, _ = self.runner.run(f"grep -c '^[^#]' {SURICATA_RULES}/suricata.rules 2>/dev/null", timeout=10)
        try:
            info["rules"] = int((out or "0").strip() or 0)
            info["rules_file"] = info["rules"] > 0
        except ValueError:
            pass
        if state == "active":
            rc, out, _ = self.runner.run(f"suricatasc -c uptime {SURICATA_SOCKET} 2>/dev/null", timeout=5)
            try:
                info["uptime"] = json.loads(out).get("message")
            except (ValueError, AttributeError):
                pass
        info["blocked"] = len(self.state.get("ids", {}))
        return info

    def cmd_ids_update_rules(self):
        """Fetch ET Open (and apply EasyHotSpot's drop/disable policy), then hot-reload Suricata."""
        self.runner.run(f"mkdir -p {SURICATA_RULES}")
        rc, out, err = self.runner.run(
            f"nice -n 10 ionice -c 3 suricata-update -c /etc/easyhotspot/suricata/update.yaml --suricata-conf {SURICATA_CONF} "
            f"-o {SURICATA_RULES} --no-test --no-reload 2>&1 | tail -n 15", timeout=600)
        ok = "Writing rules to" in (out or "") or "Done." in (out or "")
        rc2, cnt, _ = self.runner.run(f"grep -c '^[^#]' {SURICATA_RULES}/suricata.rules 2>/dev/null", timeout=10)
        self.runner.run(f"suricatasc -c reload-rules {SURICATA_SOCKET} >/dev/null 2>&1 || true", timeout=120)
        try:
            n = int((cnt or "0").strip() or 0)
        except ValueError:
            n = 0
        return {"ok": ok and n > 0, "rules": n, "log": (out or err or "")[-2500:]}

    def cmd_security_probe(self):
        """Facts about the box for the posture check (read-only)."""
        facts = {}
        rc, out, _ = self.runner.run("sshd -T 2>/dev/null | egrep -i '^(permitrootlogin|passwordauthentication|port|maxauthtries) '",
                                     timeout=10)
        for line in (out or "").splitlines():
            k, _, v = line.partition(" ")
            facts["ssh_" + k.lower()] = v.strip().lower()
        rc, out, _ = self.runner.run("timedatectl show -p NTPSynchronized --value 2>/dev/null", timeout=5)
        facts["ntp_synced"] = (out or "").strip() == "yes"
        rc, out, _ = self.runner.run("df -P /var/lib | tail -1", timeout=5)
        try:
            facts["disk_used_pct"] = int(out.split()[4].rstrip("%"))
        except (IndexError, ValueError, AttributeError):
            pass
        facts["initial_password_file"] = Path("/etc/easyhotspot/initial-admin-password").exists() \
            if not isinstance(self.runner, RecordingRunner) else False
        rc, out, _ = self.runner.run("apt-config dump 2>/dev/null | grep -c 'APT::Periodic::Unattended-Upgrade \"1\"'",
                                     timeout=10)
        facts["unattended_upgrades"] = (out or "0").strip() not in ("", "0")
        rc, out, _ = self.runner.run("systemctl is-active ehs-suricata", timeout=5)
        facts["ids_service"] = (out or "").strip()
        return facts

    def cmd_security_fix(self, action):
        if action == "remove_initial_password":
            self.runner.run("rm -f /etc/easyhotspot/initial-admin-password")
        elif action == "ssh_harden":
            conf = ("# EasyHotSpot Shield: SSH hardening\nPermitRootLogin prohibit-password\nMaxAuthTries 4\n"
                    "LoginGraceTime 30\nX11Forwarding no\n")
            self.runner.write("/etc/ssh/sshd_config.d/50-easyhotspot.conf", conf, 0o644)
            rc, _, err = self.runner.run("sshd -t", timeout=10)
            if rc != 0:
                self.runner.remove("/etc/ssh/sshd_config.d/50-easyhotspot.conf")
                raise ValueError(f"sshd rejected the hardening: {err.strip()}")
            self.runner.run("systemctl reload ssh || systemctl reload sshd || true")
        elif action == "enable_unattended_upgrades":
            self.runner.write("/etc/apt/apt.conf.d/20auto-upgrades",
                              'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n', 0o644)
        else:
            raise ValueError(f"unknown fix {action}")
        return {"fixed": action}

    for name, fn in list(locals().items()):
        if callable(fn):
            setattr(Agent, name, fn)


_ids_methods()


# ====================================================================== appliance identity
APPLIANCE_ID_FILE = "/etc/easyhotspot/appliance-id"
_PLACEHOLDER_UUIDS = {"03000200-0400-0500-0006-000700080009", "00000000-0000-0000-0000-000000000000",
                      "ffffffff-ffff-ffff-ffff-ffffffffffff", "00020003-0004-0005-0006-000700080009"}


def appliance_id_from(uuid="", serial="", mac=""):
    """EHS-XXXX-XXXX-XXXX-XXXX from the hardware: the same box keeps its id across reinstalls; each VM
    (own DMI UUID and MACs) gets its own."""
    import base64
    import hashlib
    uuid = (uuid or "").strip().lower()
    if uuid in _PLACEHOLDER_UUIDS:
        uuid = ""
    serial = (serial or "").strip()
    if serial.lower() in ("", "none", "default string", "to be filled by o.e.m.", "system serial number", "0", "123456789"):
        serial = ""
    raw = f"ehs|{uuid}|{serial}|{(mac or '').lower()}".encode()
    b32 = base64.b32encode(hashlib.sha256(raw).digest()).decode()[:16]
    return "EHS-" + "-".join(b32[i:i + 4] for i in range(0, 16, 4))


def _attach_identity():
    def cmd_appliance_identity(self):
        """Read-only hardware identity (root needed for the DMI UUID); stored once in /etc/easyhotspot."""
        if isinstance(self.runner, RecordingRunner):
            return {"appliance_id": appliance_id_from("dry-run-uuid", "", "02:00:00:00:00:01"), "source": "dry-run"}
        p = Path(APPLIANCE_ID_FILE)
        if p.exists():
            v = p.read_text().strip()
            if v.startswith("EHS-") and len(v) == 23:
                return {"appliance_id": v, "source": "stored"}

        def rd(path):
            try:
                return Path(path).read_text().strip()
            except OSError:
                return ""
        uuid = rd("/sys/class/dmi/id/product_uuid")
        serial = rd("/sys/class/dmi/id/product_serial") or rd("/sys/class/dmi/id/board_serial")
        mac = ""
        for dev in sorted(Path("/sys/class/net").iterdir(), key=lambda d: int(rd(d / "ifindex") or 9999)):
            if (dev / "device").exists() and rd(dev / "address") not in ("", "00:00:00:00:00:00"):
                mac = rd(dev / "address")
                break
        aid = appliance_id_from(uuid, serial, mac)
        self.runner.write(APPLIANCE_ID_FILE, aid + "\n", 0o644)
        return {"appliance_id": aid, "source": "hardware"}

    Agent.cmd_appliance_identity = cmd_appliance_identity


_attach_identity()


def _attach_printing():
    from . import link, printing
    printing.attach(Agent)
    LOCK_FREE.update(printing.LOCK_FREE)   # the print server never waits behind an Apply or a login burst
    link.attach(Agent)
    LOCK_FREE.update(link.LOCK_FREE)
    from . import files
    files.attach(Agent)
    LOCK_FREE.update(files.LOCK_FREE)
    OWN_LOCK.update(files.OWN)
    from . import cctv
    cctv.attach(Agent)
    LOCK_FREE.update(cctv.LOCK_FREE)
    OWN_LOCK.update(cctv.OWN)
    from . import vault
    vault.attach(Agent)
    LOCK_FREE.update(vault.LOCK_FREE)
    OWN_LOCK.update(vault.OWN)
    from . import talk
    talk.attach(Agent)
    LOCK_FREE.update(talk.LOCK_FREE)
    OWN_LOCK.update(talk.OWN)
    from . import heal                     # self-healing: services first, the box only when it must (agent/heal.py)
    heal.attach(Agent)
    LOCK_FREE.update(heal.LOCK_FREE)
    OWN_LOCK.update(heal.OWN)
    from . import webguard                 # the box's own pages always answer (agent/webguard.py)
    webguard.attach(Agent)
    LOCK_FREE.update(webguard.LOCK_FREE)   # its own lock: a repair never waits behind an Apply, nor holds one up
    from . import shell                    # the terminal's Linux tools and recorded root shell (agent/shell.py)
    from . import workspace
    workspace.attach(Agent)
    LOCK_FREE.update(workspace.LOCK_FREE)   # a project's terminal opens while an Apply runs
    OWN_LOCK.update(workspace.OWN)
    shell.attach(Agent)
    LOCK_FREE.update(shell.LOCK_FREE)
    OWN_LOCK.update(shell.OWN)
    from . import boxops                   # packages & TapTap hotfixes, Net Guard, reaching a MikroTik (agent/boxops.py)
    boxops.attach(Agent)
    LOCK_FREE.update(boxops.LOCK_FREE)
    OWN_LOCK.update(boxops.OWN)
    from . import nettools                 # network doctor & tools: speed tests, line watch, MTU, capture (agent/nettools.py)
    nettools.attach(Agent)
    LOCK_FREE.update(nettools.LOCK_FREE)
    from . import localai                  # the box's own AI: Ollama, sealed from the internet (agent/localai.py)
    localai.attach(Agent)
    LOCK_FREE.update(localai.LOCK_FREE)
    OWN_LOCK.update(localai.OWN)
    from . import antimalware              # virus engine, the box's own folders, the trojan & tamper hunt
    antimalware.attach(Agent)
    LOCK_FREE.update(antimalware.LOCK_FREE)
    OWN_LOCK.update(antimalware.OWN)
    from . import gitssh                   # Git over SSH: the git user, its keys, sshd's Match block
    gitssh.attach(Agent)
    LOCK_FREE.update(gitssh.LOCK_FREE)
    OWN_LOCK.update(gitssh.OWN)
    from . import geoblock                 # country blocking: its own firewall table, loaded at once
    geoblock.attach(Agent)
    LOCK_FREE.update(geoblock.LOCK_FREE)
    OWN_LOCK.update(geoblock.OWN)
    from . import team                     # boxes together: the team's own address (agent/team.py)
    team.attach(Agent)
    LOCK_FREE.update(team.LOCK_FREE)
    OWN_LOCK.update(team.OWN)
    from . import docker                   # Docker: the engine, web apps, build steps in tool images (agent/docker.py)
    docker.attach(Agent)
    LOCK_FREE.update(docker.LOCK_FREE)
    OWN_LOCK.update(docker.OWN)
    from . import vm                       # virtual machines: QEMU/KVM, snapshots, copies, rescue (agent/vm.py)
    vm.attach(Agent)
    LOCK_FREE.update(vm.LOCK_FREE)
    OWN_LOCK.update(vm.OWN)
    from . import resources                # who gets the processor and the memory first (agent/resources.py)
    resources.attach(Agent)
    LOCK_FREE.update(resources.LOCK_FREE)
    OWN_LOCK.update(resources.OWN)


_attach_printing()


# ====================================================================== console guard: hardware lockdown
GRUB_PASSWORD_FILE = "/etc/easyhotspot/grub-password"
GRUB_ENTRY_SCRIPT = "/etc/grub.d/09_easyhotspot"
GRUB_DEFAULTS_FILE = "/etc/default/grub.d/60-easyhotspot.cfg"
GRUB_CFG = "/boot/grub/grub.cfg"
GRUB_LINE_RE = re.compile(r"^password_pbkdf2 ehs grub\.pbkdf2\.sha512\.\d{4,7}\.[0-9A-F]{32,256}\.[0-9A-F]{32,256}$")
LOCKDOWN_FILES = {
    # Ctrl+Alt+Del pressed 7 times in 2 s reboots even with ctrl-alt-del.target masked: off too
    "/etc/systemd/system.conf.d/60-easyhotspot-console.conf": "[Manager]\nCtrlAltDelBurstAction=none\n",
    "/etc/sysctl.d/60-easyhotspot-console.conf": "# EasyHotSpot Console Guard: no magic SysRq keys\nkernel.sysrq = 0\n",
    # no login prompt on tty2-tty6: the keyboard reaches only the locked EasyHotSpot console on tty1
    "/etc/systemd/logind.conf.d/60-easyhotspot-console.conf": "[Login]\nNAutoVTs=0\nReserveVT=0\n",
    "/etc/udev/rules.d/99-easyhotspot-usb.rules": (
        "# EasyHotSpot Console Guard: every USB device plugged into the box goes to the Shield security log\n"
        'ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", IMPORT{builtin}="usb_id", '
        'RUN+="/usr/bin/logger -t ehs-usb -- usb-add vendor=$env{ID_VENDOR_ID} product=$env{ID_MODEL_ID} '
        'interfaces=$env{ID_USB_INTERFACES} name=$env{ID_VENDOR}/$env{ID_MODEL}"\n'),
}


def _attach_console():
    here = Path(__file__).resolve().parent.parent

    def _grub_tool(self):
        for tool in ("update-grub", "grub-mkconfig -o " + GRUB_CFG, "grub2-mkconfig -o /boot/grub2/grub.cfg"):
            rc, _, _ = self.runner.run(f"command -v {tool.split()[0]} >/dev/null 2>&1", timeout=10)
            if rc == 0:
                return tool
        return None

    def _update_grub(self, tool, expect_password):
        """Regenerate the boot menu; with the password, prove the box still boots by itself."""
        rc, out, err = self.runner.run(tool, timeout=240)
        if rc != 0:
            return f"{tool} failed: {(err or out).strip()[-300:]}"
        if isinstance(self.runner, RecordingRunner) or not expect_password:
            return ""
        cfg = self.runner.read(GRUB_CFG) or ""
        if "'easyhotspot'" not in cfg or "--unrestricted" not in cfg:
            return "the unrestricted EasyHotSpot boot entry is missing from the new boot menu"
        if 'set superusers="ehs"' not in cfg:
            return "the boot-menu password is missing from the new boot menu"
        return ""

    def cmd_console_lockdown(self, on, grub_line=None):
        """Console Guard 'Lock down the hardware'. On: the boot menu needs the recovery key to edit an entry or start
        another one (the normal entry stays unrestricted, so the box still boots by itself), no recovery entries,
        Ctrl+Alt+Del and SysRq off, no login prompt on tty2-6, USB plug-in alerts. Off: everything back."""
        notes = []
        tool = self._grub_tool()
        if on:
            if not GRUB_LINE_RE.match(grub_line or ""):
                raise ValueError("bad boot-menu password line")
            if tool:
                script = (here / "packaging/console/09_easyhotspot").read_text()
                self.runner.write(GRUB_PASSWORD_FILE, grub_line + "\n", 0o600)
                self.runner.write(GRUB_ENTRY_SCRIPT, script, 0o755)
                self.runner.write(GRUB_DEFAULTS_FILE, "# EasyHotSpot Console Guard\nGRUB_DEFAULT=0\nGRUB_SAVEDEFAULT=false\n"
                                                      "GRUB_DISABLE_RECOVERY=true\n", 0o644)
                problem = self._update_grub(tool, expect_password=True)
                if problem:           # never leave a boot menu we could not prove: put the old one back
                    for f in (GRUB_PASSWORD_FILE, GRUB_ENTRY_SCRIPT, GRUB_DEFAULTS_FILE):
                        self.runner.remove(f)
                    self.runner.run(tool, timeout=240)
                    raise ValueError(f"The boot menu was not changed: {problem}")
                notes.append("Boot menu: editing or other entries need user 'ehs' and the recovery key")
            else:
                notes.append("This box does not start with GRUB: the boot menu could not be protected")
            for path, content in LOCKDOWN_FILES.items():
                self.runner.write(path, content, 0o644)
            self.runner.run("systemctl mask ctrl-alt-del.target", timeout=30)
            self.runner.run("sysctl -q -w kernel.sysrq=0", timeout=10)
            self.runner.run("systemctl daemon-reload && systemctl daemon-reexec", timeout=60)
            self.runner.run("systemctl stop 'getty@tty[2-6].service' 'autovt@tty[2-6].service'", timeout=30)
            self.runner.run("udevadm control --reload-rules", timeout=30)
            notes += ["Ctrl+Alt+Del and SysRq off", "No login prompt on the other screens (tty2-tty6)",
                      "USB devices plugged in are reported"]
        else:
            for f in (GRUB_PASSWORD_FILE, GRUB_ENTRY_SCRIPT, GRUB_DEFAULTS_FILE, *LOCKDOWN_FILES):
                self.runner.remove(f)
            if tool:
                problem = self._update_grub(tool, expect_password=False)
                if problem:
                    notes.append(problem)
            self.runner.run("systemctl unmask ctrl-alt-del.target", timeout=30)
            self.runner.run("sysctl -q -w kernel.sysrq=176", timeout=10)
            self.runner.run("systemctl daemon-reload && systemctl daemon-reexec", timeout=60)
            self.runner.run("udevadm control --reload-rules", timeout=30)
            notes.append("Hardware lockdown off (login prompts on tty2-6 return after the next restart)")
        return {"on": bool(on), "grub": bool(tool), "notes": notes}

    def cmd_console_facts(self):
        """Read-only: is the hardware lockdown in place (for the security posture)?"""
        if isinstance(self.runner, RecordingRunner):
            return {"boot_protected": False, "sysrq_off": False, "grub": True}
        cfg = self.runner.read(GRUB_CFG) or ""
        rc, out, _ = self.runner.run("sysctl -n kernel.sysrq", timeout=5)
        return {"boot_protected": 'set superusers="ehs"' in cfg, "sysrq_off": (out or "").strip() == "0",
                "grub": bool(cfg)}

    for name, fn in list(locals().items()):
        if callable(fn) and name not in ("here",):
            setattr(Agent, name, fn)


_attach_console()
