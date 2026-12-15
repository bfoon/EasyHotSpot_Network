"""
The box's own health watch (a thread of the root agent).

It answers "did the box sleep, freeze or restart — and why?" with evidence instead of guesses:

* every 10 s a beat compares two clocks.  CLOCK_BOOTTIME keeps counting while the machine is suspended,
  CLOCK_MONOTONIC does not: if the gap between them grows, the box was asleep, and for how long.  If both jump
  far past 10 s, the box stood still (frozen, or so short of memory that nothing could run) — the pressure
  numbers of that moment are kept with the event.
* at start it reads how the previous run ended: a clean shutdown or restart, or an abrupt end (power cut, hard
  freeze, kernel crash) — and what the system log said in its last minutes.
* it follows the kernel log for the messages that come before freezes and lost connections: a network card that
  hung and was reset, memory running out, a disk or SD card failing, overheating, under-voltage, a lid or a
  sleep key.
* while the agent can still serve logins it pings systemd's watchdog; if the agent's main lock is stuck for
  minutes, it stops, and systemd restarts the agent.
* it keeps the "never sleep" protections on (engine.power), and switches off TCP offloads on a network card
  the moment the kernel reports it hung (the standard fix for e1000e "Hardware Unit Hang").

Events go to /var/lib/easyhotspot/health-events.jsonl (the newest 300) and to the "health" command.
"""
import json
import logging
import os
import re
import socket
import threading
import time
from pathlib import Path

from engine import power

log = logging.getLogger("ehs.health")

DATA = Path(os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot"))     # as the agent's own state
EVENTS = DATA / "health-events.jsonl"
BEAT_FILE = DATA / "heartbeat.json"
BEAT = 10                    # seconds between beats
STALL = 25                   # a beat this late (beyond BEAT) is a stall
SLEPT = 5                    # this much suspend time between beats is a sleep
STUCK = 240                  # main lock held this long: stop the watchdog pings (systemd restarts the agent)
RESTORE_STUCK = 900          # ... but the configuration and every paid client put back at start may take longer
DEAF = 60                    # the agent's own socket unanswered this long: stop the pings too
KEEP = 600                   # re-assert the protections (cards reset by the kernel lose their settings)
STUCK_FILE = DATA / "agent-stuck.txt"     # every thread's stack when it was found stuck (Box health shows the top)


def dry_run():
    """EHS_DRY_RUN as the web app reads it (settings.env_bool).  Real boxes have EHS_DRY_RUN=0 in ehs.env: the old
    test here, `not os.environ.get("EHS_DRY_RUN")`, took that "0" for "yes", so the health watch — and with it the
    watchdog pings and the box's self-healing — never ran on a real box, and systemd restarted the agent every
    5 minutes once the "Services restart and are protected" protection gave it a watchdog."""
    return os.environ.get("EHS_DRY_RUN", "").strip().lower() in ("1", "true", "yes", "on")


CONTAINERS = ("lxc", "lxc-libvirt", "docker", "podman", "openvz", "systemd-nspawn", "wsl", "rkt", "proot")

# (kind, severity, pattern, title, advice) — the kernel and logind lines that matter for "it froze / it dropped"
PATTERNS = [
    ("nic", "critical",
     re.compile(r"Hardware Unit Hang|NETDEV WATCHDOG|transmit queue \d+ timed out|rtl_rxtx_empty_cond|"
                r"Tx Unit Hang|tx_timeout|Reset adapter unexpectedly|PCIe link lost", re.I),
     "Network card {iface} hung and was reset",
     "Customers lose the connection for a few seconds each time. TCP offloads were switched off on this card "
     "(the standard fix); if it keeps happening, check the cable and switch port, or use another network card."),
    ("oom", "critical", re.compile(r"Out of memory: Kill(?:ed)? process|invoked oom-killer|oom-kill:", re.I),
     "Memory ran out{proc}",
     "Before Linux stops a program the box crawls and seems frozen. Use the IDS 'low' profile (Shield › "
     "Shield settings), switch off modules you don't use, or add memory."),
    ("lockup", "critical",
     re.compile(r"soft lockup|hard LOCKUP|watchdog: BUG|self-detected stall|detected stalls on CPU|"
                r"Kernel panic|general protection fault|BUG: unable to handle", re.I),
     "The processor locked up",
     "The kernel itself got stuck. This usually is hardware (heat, power, memory) or a processor family that "
     "freezes in deep sleep states — see the protections below."),
    ("io", "warning", re.compile(r"blocked for more than \d+ seconds", re.I),
     "The disk stopped answering for a while",
     "Programs waited for the disk (or SD card) and the box seemed frozen. A slow or failing disk does this."),
    ("disk", "critical",
     re.compile(r"I/O error|EXT4-fs error|Buffer I/O error|critical medium error|mmc\d+: (?:Timeout|error)|"
                r"ata\d+.*(?:failed command|exception Emask)|Remounting filesystem read-only", re.I),
     "The disk or SD card reported errors",
     "A failing disk or SD card makes the box freeze and lose settings. Take a backup now and replace it."),
    ("heat", "warning",
     re.compile(r"temperature above threshold|clock throttled|critical temperature reached|thermal.*shutdown",
                re.I),
     "The processor overheated",
     "Hot processors slow down or switch off. Clean the fan and vents and give the box air."),
    ("power", "critical", re.compile(r"[Uu]nder-?voltage detected|[Uu]ndervoltage", re.I),
     "The power supply is too weak",
     "Under-voltage makes a box freeze and corrupts its storage. Use the official or a stronger power supply."),
    ("hardware", "critical", re.compile(r"Machine check|\[Hardware Error\]", re.I),
     "The hardware reported an error",
     "Memory or processor errors. Run a memory test; if it recurs the box needs repair."),
    ("sleep_ask", "warning",
     re.compile(r"Lid closed|Suspending\.\.\.|System is going to suspend|Suspend key pressed|"
                r"Hibernate key pressed|The system will suspend|Entering sleep state|PM: suspend entry", re.I),
     "Something asked the box to sleep",
     "Box health switches suspend off: the request is ignored from now on."),
    ("power_key", "info", re.compile(r"Power key pressed", re.I),
     "The power button was pressed", "The box shut down cleanly because the power button was pressed."),
]
# services whose crash loop or stop the customers feel — and what that means for them
WATCHED = {
    "ehs-worker": "Background jobs (MikroTik polling, monitoring, reports) are not running.",
    "ehs-worker-fast": "Usage counting, time limits, expiry and payments are not running.",
    "ehs-beat": "No background job is started: usage, expiry and payments stop.",
    "ehs-web": "The admin pages and the customers' login page fail.",
    "ehs-radius": "MikroTik customers can't log in.",
    "dnsmasq": "Devices get no address and names don't resolve: customers can't connect.",
    "nginx": "The login page and the admin pages can't be reached.",
    "redis-server": "Background jobs and sign-in sessions stop working.",
    "ehs-suricata": "The IDS restarts again and again (in IPS mode traffic passes uninspected meanwhile).",
    "asterisk": "The call server of EHS Talk: phones and the app can't call or message.",
}
LINK_DOWN = re.compile(r"Link is Down|NIC Link is Down|link down|carrier lost", re.I)
CLEAN_END = re.compile(r"Reached target (?:System )?(?:Shutdown|Power-Off|Reboot|Halt|Final Step)|"
                       r"systemd-shutdown\[|System is (?:rebooting|powering down|halting)|Journal stopped|"
                       r"Stopped target .*Multi-User|Shutting down\.", re.I)


def boottime():
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def pressure():
    """{cpu, memory, io}: the share of the last 10 s that programs waited (PSI 'some'; memory/io also 'full')"""
    out = {}
    for r in ("cpu", "memory", "io"):
        try:
            text = Path(f"/proc/pressure/{r}").read_text()
        except OSError:
            continue
        for line in text.splitlines():
            m = re.match(r"(some|full) avg10=([\d.]+) avg60=([\d.]+)", line)
            if m:
                out[f"{r}_{m.group(1)}"] = float(m.group(2))
                out[f"{r}_{m.group(1)}60"] = float(m.group(3))
    return out


def memory():
    info = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            info[k] = int(v.split()[0]) if v.split() else 0
    except (OSError, ValueError):
        return {}
    total = info.get("MemTotal") or 1
    return {"mem_total_mb": total // 1024, "mem_avail_pct": round(100 * info.get("MemAvailable", 0) / total, 1),
            "swap_used_mb": (info.get("SwapTotal", 0) - info.get("SwapFree", 0)) // 1024}


def temperature():
    best = None
    for z in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            v = int(z.read_text().strip()) / 1000
        except (OSError, ValueError):
            continue
        if 0 < v < 150:
            best = v if best is None else max(best, v)
    return best


def sample():
    s = {"t": time.time(), **pressure(), **memory()}
    try:
        s["load"] = os.getloadavg()[0]
    except OSError:
        pass
    t = temperature()
    if t is not None:
        s["temp"] = round(t, 1)
    return s


def classify(line, ifaces=()):
    """(kind, severity, title, advice, iface) for a log line that matters, else None"""
    for kind, sev, rx, title, advice in PATTERNS:
        if rx.search(line):
            iface = next((w for w in re.findall(r"[A-Za-z0-9_.-]+", line) if w in ifaces), "")
            proc = ""
            m = re.search(r"Kill(?:ed)? process \d+ \(([^)]+)\)|task=([^,\s]+)", line)
            if m:
                proc = f": Linux stopped {m.group(1) or m.group(2)}"
            return kind, sev, title.format(iface=iface or "", proc=proc).replace("  ", " "), advice, iface
    return None


def judge_previous(tail, whole, beat, current_boot):
    """How the previous run ended.  tail: its last log lines; whole: its notable lines; beat: the heartbeat file
    it left.  → event dict or None (no previous run known)."""
    if not tail and not beat:
        return None
    if beat and beat.get("boot_id") == current_boot:
        return None                                   # the agent restarted, the box did not
    clean = bool(beat.get("stopped")) if beat else False
    if tail and any(CLEAN_END.search(x) for x in tail[-80:]):
        clean = True
    last_at = (beat or {}).get("t")
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", (tail or [""])[-1])
    if m:
        try:
            last_at = max(last_at or 0, time.mktime(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")))
        except (ValueError, OverflowError):
            pass
    found = [c for c in (classify(x) for x in whole) if c]
    kinds = {c[0] for c in found}
    if clean:
        key = "power_key" if "power_key" in kinds else "clean"
    elif found and found[-1][0] == "sleep_ask" or any(re.search(r"PM: suspend entry|Entering sleep state", x)
                                                     for x in (tail or [])[-15:]):
        key = "slept"                                 # it went to sleep and was switched off to "wake" it
    else:
        key = next((k for k in ("lockup", "oom", "disk", "power", "heat", "hardware", "io", "nic") if k in kinds),
                   "abrupt")
    texts = {
        "clean": ("The box restarted normally", "info",
                  "It was shut down or restarted on purpose (from the menu, an update or the console)."),
        "power_key": ("The power button shut the box down", "info",
                      "Somebody pressed the power button: the box shut down cleanly."),
        "slept": ("The box went to sleep and was switched off to wake it", "critical",
                  "It suspended (a lid, a sleep key, idleness or a desktop power setting) and looked frozen. "
                  "Suspend is now switched off for good (Never sleeps)."),
        "abrupt": ("The box stopped suddenly", "critical",
                   "No shutdown was recorded: the power went off, or the box froze so hard that nothing could be "
                   "written. If the power did not fail, the watchdog protection restarts a frozen box by itself."),
    }
    if key in texts:
        title, sev, advice = texts[key]
    else:
        c = next(c for c in found if c[0] == key)
        title, sev, advice = f"The box stopped suddenly — {c[2][0].lower()}{c[2][1:]}", "critical", c[3]
    return {"kind": "boot", "cause": key, "severity": sev, "title": title, "advice": advice, "last_seen": last_at,
            "evidence": [x[-220:] for x in (whole[-6:] if key not in ("clean", "power_key") else [])]}


class Health(threading.Thread):
    def __init__(self, agent, interval=BEAT):
        super().__init__(daemon=True, name="health")
        self.agent = agent
        self.interval = interval
        self.events = self._load_events()
        self.history = []                 # samples, newest last (one hour)
        self.cursor = None                # the journal cursor already read
        self.links = {}                   # iface → [times the link went down]
        self.nic_seen = {}                # iface → last hang reset event time
        self.facts = None
        self.facts_at = 0
        self.kept_at = 0
        self.stuck_reported = None
        self.restarts = {}                # unit → [(time, NRestarts)]
        self.svc_reported = {}            # unit → time of the last event
        self.boot = {"id": boot_id(), "at": time.time() - boottime(), "previous": None}
        self.lock = threading.Lock()      # one protections change at a time
        self.notify = os.environ.get("NOTIFY_SOCKET") or "/run/systemd/notify"
        self.enabled = not dry_run()
        self.answered = time.monotonic()  # the agent last answered on its own socket
        self.deaf_reported = False

    @property
    def watchdog(self):
        """Ping systemd's watchdog?  Started with one (WATCHDOG_USEC), or our drop-in just added one: then this
        process is already watched (systemd re-arms it on daemon-reload) without having been told."""
        return int(os.environ.get("WATCHDOG_USEC") or 0) > 0 or \
            Path(f"/etc/systemd/system/ehs-agent.service.d/{power.DROPIN_NAME}").exists()

    # ------------------------------------------------------------------ events
    def _load_events(self):
        try:
            return [json.loads(x) for x in EVENTS.read_text().splitlines()[-300:] if x.strip()]
        except (OSError, ValueError):
            return []

    def add(self, kind, severity, title, advice="", **extra):
        e = {"id": f"{int(time.time() * 1000):x}{len(self.events) % 1000:03d}", "at": time.time(), "kind": kind,
             "severity": severity, "title": title, "advice": advice, **extra}
        self.events.append(e)
        del self.events[:-300]
        log.warning("health: %s — %s", title, advice[:120])
        if kind in ("stall", "lockup", "sleep", "deaf", "io"):    # after a freeze: the web guardian looks at once
            self.agent._web_kick = (time.time(), title)
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            if EVENTS.exists() and EVENTS.stat().st_size > 400_000:
                EVENTS.write_text("".join(json.dumps(x) + "\n" for x in self.events))
            else:
                with EVENTS.open("a") as fh:
                    fh.write(json.dumps(e) + "\n")
        except OSError:
            pass
        return e

    # ------------------------------------------------------------------ the loop
    def run(self):
        if not self.enabled:
            return
        if os.environ.get("NOTIFY_SOCKET"):
            self._sd("READY=1")
        threading.Thread(target=self._previous_safe, daemon=True, name="health-previous").start()
        threading.Thread(target=self._keep_safe, daemon=True, name="health-protect").start()
        try:                                       # the box's own pages always answer (agent/webguard.py)
            from agent import webguard
            webguard.start(self.agent)
        except Exception:
            log.exception("web guardian did not start")
        last_mono, last_boot, last_file = time.monotonic(), boottime(), 0
        while True:
            time.sleep(self.interval)
            mono, boot = time.monotonic(), boottime()
            d_mono, d_boot = mono - last_mono, boot - last_boot
            last_mono, last_boot = mono, boot
            try:
                self.beat(d_mono, d_boot)
                if time.time() - last_file > 60:
                    last_file = time.time()
                    self._write_beat()
                    self.watch_services()
                    self.heal()
                self.read_log()
                if time.time() - self.kept_at > KEEP:
                    threading.Thread(target=self._keep_safe, daemon=True, name="health-protect").start()
            except Exception:
                log.exception("health beat failed")

    def beat(self, d_mono, d_boot):
        s = sample()
        self.history.append(s)
        del self.history[:-360]
        slept = d_boot - d_mono
        if slept > SLEPT:
            self.add("sleep", "critical", f"The box was asleep for {_dur(slept)}",
                     "Customers were cut off while it slept. Suspend is now switched off (Box health › "
                     "Never sleeps); if it happens again, look at what asked for it in the events.",
                     seconds=round(slept), wake=time.time())
            self.kept_at = 0                               # re-check the protections at once
        elif d_mono > self.interval + STALL:
            stood = d_mono - self.interval
            cause = _stall_cause(s)
            self.add("stall", "critical" if stood > 60 else "warning", f"The box stood still for {_dur(stood)}",
                     cause, seconds=round(stood), pressure={k: s.get(k) for k in
                                                           ("memory_full60", "io_full60", "cpu_some60",
                                                            "mem_avail_pct", "swap_used_mb", "load")})
        held = self.agent.holder
        limit = RESTORE_STUCK if held and str(held.get("cmd", "")).startswith("restore") else STUCK
        stuck = held and time.monotonic() - held["since"] > limit
        if stuck and self.stuck_reported != held["since"]:
            self.stuck_reported = held["since"]
            self.add("busy", "critical", f"The hotspot service was stuck on “{held['cmd']}”",
                     "Logins waited behind it. The service is restarted by systemd to free it." if self.watchdog
                     else "Logins waited behind it. Restart the box or the ehs-agent service.",
                     line=self.dump(f"stuck on {held['cmd']}", held.get("tid")))
        # Alive is not enough: this thread can beat while the part that answers logins and pages does not ("agent
        # unreachable: timed out" with the watchdog still pinged).  So ask the agent itself, like the web app does.
        mono = time.monotonic()
        if self.answers():
            self.answered, self.deaf_reported = mono, False
        deaf = mono - self.answered > DEAF
        if deaf and not self.deaf_reported:
            self.deaf_reported = True
            self.add("deaf", "critical", "The hotspot service stopped answering",
                     ("Logins and the admin pages got no answer for a minute. systemd restarts the service by itself "
                      "within 5 minutes; customers whose time is paid are let back in." if self.watchdog else
                      "Logins and the admin pages got no answer. Restart it on this page (Restart the hotspot "
                      "service) or restart the box.") + " Where it was stuck is below — send it to TapTap support.",
                     line=self.dump("not answering"))
        if self.watchdog and not stuck and not deaf:
            self._sd("WATCHDOG=1")

    def answers(self, timeout=5):
        """Does the agent answer a ping on its own socket, within `timeout` seconds?"""
        path = getattr(self.agent, "socket_path", None)
        if not path:
            return True                       # not serving through a socket (tests, the dry-run agent)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(path)
                s.sendall(b'{"cmd": "ping"}\n')
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
            return bool(json.loads(buf or b"{}").get("ok"))
        except (OSError, ValueError):
            return False

    def dump(self, why, tid=None):
        """Every thread's stack, to STUCK_FILE and the journal; returns the most telling part for the event: the
        thread holding the lock, else the one that answers (the main thread), else the start-up restore."""
        import sys
        import traceback
        names = {t.ident: t.name for t in threading.enumerate()}
        frames = sys._current_frames()
        first = tid if tid in frames else next((i for i, n in names.items() if n == "MainThread" and i in frames),
                                               None)
        order = ([first] if first else []) + [i for i in frames if i != first]
        parts = []
        for ident in order:
            stack = "".join(traceback.format_stack(frames[ident])[-8:])
            parts.append(f"--- thread {names.get(ident, ident)}\n{stack}")
        text = f"ehs-agent {why} at {time.strftime('%Y-%m-%d %H:%M:%S')}\n" + "\n".join(parts)
        log.error("health: %s\n%s", why, text)
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            tmp = STUCK_FILE.with_suffix(".tmp")
            tmp.write_text(text)
            os.replace(tmp, STUCK_FILE)
        except OSError:
            pass
        top = parts[0] if parts else ""
        others = []                            # every other thread in one line: where it is right now
        for ident in order[1:]:
            f = traceback.extract_stack(frames[ident])[-1]
            others.append(f"  {names.get(ident, ident)}: {os.path.basename(f.filename)}:{f.lineno} {f.name}")
        if others:
            top += "\n--- the other threads\n" + "\n".join(others[:25])
        return top[:3000]

    def _sd(self, msg):
        addr = "\0" + self.notify[1:] if self.notify.startswith("@") else self.notify
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.connect(addr)
                s.sendall(msg.encode())
        except OSError:
            pass

    def _write_beat(self):
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            tmp = BEAT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"boot_id": self.boot["id"], "t": time.time(), "pid": os.getpid()}))
            os.replace(tmp, BEAT_FILE)
        except OSError:
            pass

    def stopped(self):
        """The agent is being stopped (systemd: a restart, or the box shutting down cleanly)."""
        if not self.enabled:
            return
        try:
            BEAT_FILE.write_text(json.dumps({"boot_id": self.boot["id"], "t": time.time(), "stopped": True}))
        except OSError:
            pass

    # ------------------------------------------------------------------ the previous run
    def _previous_safe(self):
        try:
            self.previous_run()
        except Exception:
            log.exception("health: reading the previous run failed")

    def previous_run(self):
        try:
            beat = json.loads(BEAT_FILE.read_text())
        except (OSError, ValueError):
            beat = None
        run = self.agent.runner.run
        tail, whole = [], []
        rc, out, _ = run("journalctl --list-boots --no-pager -q 2>/dev/null | wc -l", timeout=20)
        if (out or "0").strip().isdigit() and int(out.strip()) > 1:
            rc, out, _ = run("journalctl -b -1 -n 200 -o short-iso --no-pager -q 2>/dev/null", timeout=30)
            tail = (out or "").splitlines()
            rc, out, _ = run("journalctl -b -1 -o short-iso --no-pager -q -p warning _TRANSPORT=kernel "
                             "+ _SYSTEMD_UNIT=systemd-logind.service 2>/dev/null | tail -n 3000", timeout=60)
            whole = [x for x in (out or "").splitlines() if classify(x)]
            rc, out, _ = run("journalctl -b -1 -o short-iso --no-pager -q _SYSTEMD_UNIT=systemd-logind.service "
                             "2>/dev/null | tail -n 200", timeout=30)
            whole += [x for x in (out or "").splitlines() if classify(x)]
        verdict = judge_previous(tail, whole, beat, self.boot["id"])
        if verdict:
            down = max(0, self.boot["at"] - verdict["last_seen"]) if verdict.get("last_seen") else None
            if down is not None:
                verdict["down_seconds"] = round(down)
                if verdict["cause"] not in ("clean", "power_key"):
                    verdict["title"] += f" (off for about {_dur(down)})"
            self.boot["previous"] = verdict
            self.add(**{k: v for k, v in verdict.items() if k not in ("kind", "severity", "title", "advice")},
                     kind="boot", severity=verdict["severity"], title=verdict["title"], advice=verdict["advice"])
        self._write_beat()

    # ------------------------------------------------------------------ services in a crash loop
    def watch_services(self):
        """A service that keeps crashing (systemd restarts it again and again) or stopped for good.  Found in the
        field: workers that could not start at all were restarted every 3 s — the box busy restarting them, and
        no usage counting, expiry or payments."""
        units = [f"{u}.service" for u in WATCHED]
        rc, out, _ = self.agent.runner.run("systemctl show -p Id -p NRestarts -p ActiveState -p LoadState "
                                           + " ".join(units) + " 2>/dev/null", timeout=10)
        now = time.time()
        for block in (out or "").strip().split("\n\n"):
            props = dict(x.split("=", 1) for x in block.splitlines() if "=" in x)
            unit = props.get("Id", "").removesuffix(".service")
            if unit not in WATCHED or props.get("LoadState") != "loaded":
                continue
            try:
                n = int(props.get("NRestarts") or 0)
            except ValueError:
                continue
            seen = [x for x in self.restarts.get(unit, []) if now - x[0] < 600] + [(now, n)]
            self.restarts[unit] = seen
            looping = len(seen) > 1 and seen[-1][1] - seen[0][1] >= 3
            failed = props.get("ActiveState") == "failed"
            if not (looping or failed) or now - self.svc_reported.get(unit, 0) < 3600:
                continue
            self.svc_reported[unit] = now
            rc, log_out, _ = self.agent.runner.run(
                f"journalctl -u {unit}.service -n 60 -o cat --no-pager 2>/dev/null | "
                "grep -E 'Error|error:|Exception|denied|No such|failed' | tail -n 3", timeout=10)
            what = (f"restarted {seen[-1][1] - seen[0][1]} times in {_dur(now - seen[0][0])}" if looping
                    else "has stopped")
            self.add("service", "critical", f"{unit} {what}",
                     WATCHED[unit] + " The last error is below; `ehs errors` and Box health › What the box "
                     "recorded show more.", unit=unit, line=(log_out or "").strip()[-400:] or None)

    def heal(self):
        """Self-healing (agent/heal.py): stopped services back, and the box restarted only when it must."""
        if getattr(self.agent, "restoring", False):      # the start-up restore holds the lock: wait for it
            return
        try:
            from agent import heal
            heal.tick(self.agent, history=list(self.history), events=list(self.events))
        except Exception:
            log.exception("self-healing tick failed")

    # ------------------------------------------------------------------ the kernel log
    def read_log(self):
        run = self.agent.runner.run
        if self.cursor is None:                        # start at the end of this boot's log
            rc, out, _ = run("journalctl -k -n 0 --show-cursor --no-pager -q 2>/dev/null", timeout=10)
            m = re.search(r"-- cursor: (\S+)", out or "")
            self.cursor = m.group(1) if m else ""
            return
        if not self.cursor:
            return
        rc, out, _ = run(f"journalctl --after-cursor='{self.cursor}' --show-cursor -o short-iso --no-pager -q "
                         "_TRANSPORT=kernel + _SYSTEMD_UNIT=systemd-logind.service + SYSLOG_IDENTIFIER=systemd-sleep "
                         "2>/dev/null | tail -n 500", timeout=10)
        lines = (out or "").splitlines()
        m = re.search(r"-- cursor: (\S+)", lines[-1] if lines else "")
        if m:
            self.cursor = m.group(1)
            lines = lines[:-1]
        ifaces = set(os.listdir("/sys/class/net")) if os.path.isdir("/sys/class/net") else set()
        for line in lines:
            self.consider(line, ifaces)

    def consider(self, line, ifaces):
        if LINK_DOWN.search(line):
            iface = next((w for w in re.findall(r"[A-Za-z0-9_.-]+", line) if w in ifaces), None)
            if iface:
                now = time.time()
                downs = [t for t in self.links.get(iface, []) if now - t < 600] + [now]
                self.links[iface] = downs
                if len(downs) == 4:
                    self.add("link", "warning", f"The link on {iface} dropped {len(downs)} times in 10 minutes",
                             "A loose or damaged cable, a bad switch port or energy-saving Ethernet. The box "
                             "switched energy-saving off; check the cable and the port next.", iface=iface)
            return
        c = classify(line, ifaces)
        if not c:
            return
        kind, sev, title, advice, iface = c
        if kind == "nic":
            if iface and time.time() - self.nic_seen.get(iface, 0) < 600:
                return
            self.nic_seen[iface] = time.time()
            if iface:
                self.offloads_off(iface)
        key = (kind, title)
        recent = [e for e in self.events[-30:] if (e["kind"], e["title"]) == key and time.time() - e["at"] < 1800]
        if recent:
            recent[-1]["count"] = recent[-1].get("count", 1) + 1
            return
        self.add(kind, sev, title, advice, line=line[-240:], iface=iface or None)

    def offloads_off(self, iface):
        """The e1000e/igb fix: no TCP segmentation offload on a card that hangs (kept across restarts)."""
        if not re.match(r"^[A-Za-z0-9_.:-]{1,15}$", iface):
            return
        fixed = self.agent.state.setdefault("power", {}).setdefault("offload_off", [])
        if iface not in fixed:
            fixed.append(iface)
            self.agent._save()
        self.agent.runner.run(f"ethtool -K {iface} tso off gso off 2>/dev/null || true", timeout=10)

    # ------------------------------------------------------------------ protections
    def _keep_safe(self):
        try:
            self.keep()
        except Exception:
            log.exception("health: keeping the protections on failed")

    def keep(self, keys=None, force=False):
        """Switch on the protections that are off (all automatic ones, or the given keys)."""
        self.kept_at = time.time()
        with self.lock:
            f = self.current_facts(fresh=True)
            if f["virt"] in CONTAINERS:
                return {"skipped": f"a container ({f['virt']}): the host decides"}
            off = set(self.agent.state.get("power", {}).get("off", []))
            rows = {r["key"]: r for r in power.status(f)}
            if keys is None:
                keys = [k for k in power.AUTO if k not in off and rows[k]["ok"] is False]
                keys += self.freeze_fix(f, rows, off)
            else:
                keys = [k for k in keys if k in power.KEYS and (force or rows[k]["ok"] is not True)]
                if keys:
                    st = self.agent.state.setdefault("power", {})
                    st["off"] = [k for k in st.get("off", []) if k not in keys]
            files, cmds = power.plan(keys, f)
            for path, text in files.items():
                self.agent.runner.write(path, text)
            for c in cmds:
                self.agent.runner.run(c, timeout=120)
            for iface in self.agent.state.get("power", {}).get("offload_off", []):
                if iface in {n["name"] for n in f["nics"]}:
                    self.agent.runner.run(f"ethtool -K {iface} tso off gso off 2>/dev/null || true", timeout=10)
            if "screen" in keys:
                self.agent.state.setdefault("power", {})["screen_boot"] = self.boot["id"]
            if keys:
                log.info("health: protections switched on: %s", ", ".join(keys))
                self.agent._save()
            self.facts = None
            return {"on": keys, "files": sorted(files), "cmds": len(cmds)}

    def freeze_fix(self, f, rows, off):
        """This box freezes on real hardware (its processor stuck while idle — the deep-sleep freeze —, two lockups in
        a week, or one and a long stand-still or a sudden stop): the
        deep-sleep limit and PCIe power saving off are switched on by the box itself — unless its owner switched
        them off, or self-healing is off. Self-healing restarts the box at a quiet moment so they take effect."""
        ev = f.get("evidence") or {}
        strong = f.get("virt", "none") == "none" and (ev.get("idle_lockups", 0) >= 1 or ev.get("week_lockups", 0) >= 2
                                                       or (ev.get("lockups") and (ev.get("stalls") or ev.get("sudden"))))
        mode = ((self.agent.state.get("heal") or {}).get("policy") or {}).get("mode", "auto")
        if not strong or not f.get("has_grub") or mode == "off":
            return []
        keys = [k for k in ("cstate", "aspm") if k not in off and (rows.get(k) or {}).get("ok") is False]
        if keys:
            names = {"cstate": "processor deep sleep limited", "aspm": "PCIe power saving off"}
            self.agent.state.setdefault("power", {})["restart_for"] = {"since": time.time(), "keys": keys}
            self.add("protect", "warning", "Freeze protections switched on: " + ", ".join(names[k] for k in keys),
                     "This box kept freezing. They take effect after a restart — self-healing restarts the box at a "
                     "quiet moment (or the owner does, any time).")
        return keys

    def undo(self, key):
        with self.lock:
            f = self.current_facts(fresh=True)
            files, remove, cmds = power.undo(key, f)
            for path, text in files.items():
                self.agent.runner.write(path, text)
            for path in remove:
                self.agent.runner.remove(path)
            for c in cmds:
                self.agent.runner.run(c, timeout=120)
            st = self.agent.state.setdefault("power", {})
            st["off"] = sorted(set(st.get("off", [])) | {key})
            self.agent._save()
            self.facts = None
            return {"off": key}

    def current_facts(self, fresh=False):
        if fresh or not self.facts or time.time() - self.facts_at > 60:
            self.facts = power.facts(self.agent.runner)
            self.facts["screen_done"] = self.agent.state.get("power", {}).get("screen_boot") == self.boot["id"]
            self.facts_at = time.time()
        return self.facts

    # ------------------------------------------------------------------ the "health" command
    def report(self, history=True):
        if not self.is_alive():               # answering without the watch (dry-run, tests): a sample per question
            self.history.append(sample())
            del self.history[:-360]
        f = self.current_facts()
        held = self.agent.holder
        return {
            "now": self.history[-1] if self.history else sample(),
            "history": self.history[-360:] if history else [],
            "events": self.events[-100:],
            "boot": self.boot, "uptime": round(boottime()),
            "holder": {"cmd": held["cmd"], "for": round(time.monotonic() - held["since"], 1)} if held else None,
            "slow": self.agent.slow[-20:],
            "checks": power.status(f),
            "off": self.agent.state.get("power", {}).get("off", []),
            "offload_off": self.agent.state.get("power", {}).get("offload_off", []),
            "machine": {k: f.get(k) for k in ("cpu", "ram_mb", "swap_mb", "virt", "watchdog_name")},
            "nics": [{k: n.get(k) for k in ("name", "driver", "usb", "wireless", "eee")} for n in f["nics"]],
            "watchdog_pinging": self.watchdog,
        }


def _stall_cause(s):
    if (s.get("memory_full60") or 0) > 5 or (s.get("mem_avail_pct") or 100) < 8:
        return ("Memory was nearly full: Linux spent its time moving memory to disk and nothing else could run. "
                "Use the IDS 'low' profile, switch off unused modules, or add memory.")
    if (s.get("io_full60") or 0) > 10:
        return "Everything waited for the disk. A slow or failing SD card or disk does this — replace it."
    if (s.get("cpu_some60") or 0) > 60:
        return "The processor was overloaded. The Box health page shows what used it."
    return ("Nothing was able to run for a while; the numbers of that moment looked normal. Repeated stalls "
            "with no cause shown point at the hardware (heat, power supply) or deep processor sleep states.")


def _dur(seconds):
    seconds = int(round(seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h".replace(".0 h", " h")
    return f"{round(seconds / 86400)} days"
