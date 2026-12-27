"""
The terminal's Linux tools and root shell — the root side (System › Terminal, the box's own screen).

Who may use them is decided before anything reaches here: the box's TapTap subscription (apps/taptap/license.py
shell_level: basic, tools, root) and, for the root shell, the admin's password typed again (apps/core/rootshell.py).

* linux_tool    one tool from TOOLS, run as root with an argument list (never through a shell), each argument checked
                against the tool's own rules — they look, they never change: `ip` shows but never sets, `tcpdump` prints
                but never writes a file, `systemctl` tells the status but starts nothing. Time and output are limited.
* shell_ticket  a one-time ticket, good for 60 seconds, that /usr/local/sbin/ehs-rootshell (run through sudo by the
                web terminal or the console) turns into a root shell. Every session is recorded with script(1) in
                /var/log/easyhotspot/shell/ — who, when, from where, every keystroke shown.
* shell_sessions / shell_session   the recordings, for System › Terminal.
* shell_install puts ehs-rootshell and its sudoers rule in place (also when the agent starts).
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

TICKETS = "/run/ehs-shell"
LOGS = "/var/log/easyhotspot/shell"
ROOTSHELL = "/usr/local/sbin/ehs-rootshell"
SUDOERS = "/etc/sudoers.d/ehs-rootshell"
TICKET_TTL = 60
MAX_OUT = 256 * 1024
WORD = re.compile(r"^[A-Za-z0-9_.:/@=,+%~-]{1,200}$")          # one argument: no spaces, quotes or shell characters
HOST = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
IFACE = re.compile(r"^[A-Za-z0-9_.@:-]{1,15}$")
NUM = re.compile(r"^\d{1,5}$")
UNIT = re.compile(r"^[A-Za-z0-9_.@:\\-]{1,120}$")
WHEN = re.compile(r"^[A-Za-z0-9 :.+-]{1,40}$")
FILTER = re.compile(r"^[A-Za-z0-9_.:/=<>!()&|\[\]-]{1,80}$")   # tcpdump / ss filter words

# tool: help, binary, value-flags {flag: regex}, plain flags, positionals (min, max, regex), extra rule, timeout
TOOLS = {
    "ping": ("Is it reachable? ping 8.8.8.8 · ping -c 10 -I eth1 example.com", "ping",
             {"-c": NUM, "-I": IFACE, "-s": NUM, "-i": re.compile(r"^(0\.[2-9]|[1-9](\.\d)?)$"), "-W": NUM}, {"-4", "-6", "-n"},
             (1, 1, HOST), "ping", 45),
    "traceroute": ("The way packets take: traceroute 8.8.8.8 · traceroute -T -p 443 example.com", "traceroute",
                   {"-m": NUM, "-p": NUM, "-i": IFACE, "-q": NUM, "-w": NUM}, {"-n", "-T", "-U", "-I", "-4", "-6"},
                   (1, 1, HOST), None, 70),
    "tracepath": ("The way packets take, and the MTU: tracepath example.com", "tracepath", {"-m": NUM}, {"-n", "-b"},
                  (1, 1, HOST), None, 70),
    "mtr": ("Loss on every hop: mtr 8.8.8.8 · mtr -c 30 example.com", "mtr", {"-c": NUM, "-P": NUM},
            {"-n", "-T", "-u", "-4", "-6", "-b", "-w"}, (1, 1, HOST), "mtr", 90),
    "dig": ("DNS answers: dig example.com · dig +short MX example.com @1.1.1.1", "dig", {}, set(),
            (1, 6, re.compile(r"^[+@A-Za-z0-9_.:=-]{1,200}$")), None, 25),
    "nslookup": ("DNS answers: nslookup example.com 1.1.1.1", "nslookup", {}, set(), (1, 2, HOST), None, 20),
    "host": ("DNS answers: host example.com", "host", {"-t": re.compile(r"^[A-Za-z]{1,10}$")}, {"-a", "-v"},
             (1, 2, HOST), None, 20),
    "curl": ("Ask a web address: curl -I https://example.com · curl -sv https://example.com", "curl",
             {"--max-time": NUM, "-m": NUM, "--resolve": re.compile(r"^[A-Za-z0-9.-]+:\d+:[0-9a-fA-F.:]+$")},
             {"-I", "-s", "-v", "-sv", "-sI", "-L", "-k", "-4", "-6", "--http1.1", "--http2"},
             (1, 1, re.compile(r"^https?://[A-Za-z0-9.\-:\[\]]+(/[A-Za-z0-9._~%!$&'()*+,;=:@/?-]*)?$")), "curl", 30),
    "ip": ("Addresses, links, routes, neighbours — shown, never changed: ip addr · ip route · ip -s link · ip neigh",
           "ip", {}, set(), (0, 12, re.compile(r"^[A-Za-z0-9_./:-]{1,64}$")), "ip", 15),
    "ss": ("Sockets: ss -tulpn · ss -s · ss -tn state established", "ss", {}, set(), (0, 12, FILTER), "ss", 15),
    "tcpdump": ("Watch packets (at most 500, 30 s): tcpdump -i eth1 -c 50 port 53 · tcpdump -i br0 host 10.5.50.7",
                "tcpdump", {"-i": IFACE, "-c": NUM, "-s": NUM}, {"-n", "-nn", "-e", "-v", "-vv", "-q", "-A", "-X", "-t", "-tttt"},
                (0, 20, FILTER), "tcpdump", 35),
    "journalctl": ("The system log: journalctl -u ehs-web -n 100 · journalctl -p err --since today · journalctl -k",
                   "journalctl", {"-u": UNIT, "-n": NUM, "-p": re.compile(r"^[a-z0-7]{1,8}$"), "--since": WHEN,
                                  "--until": WHEN, "-o": re.compile(r"^(short|short-iso|short-precise|cat|json)$"),
                                  "-t": UNIT, "-b": re.compile(r"^-?\d{1,3}$")},
                   {"-k", "-r", "--no-hostname", "-x", "-q"}, (0, 0, WORD), "journalctl", 30),
    "dmesg": ("Kernel messages: dmesg · dmesg -T --level=err,warn", "dmesg",
              {"--level": re.compile(r"^[a-z,]{1,60}$")}, {"-T", "-H", "-x", "-k"}, (0, 0, WORD), "dmesg", 15),
    "top": ("What uses the processor and memory, right now (one picture)", "top", {"-o": re.compile(r"^%?[A-Z]{2,6}$")},
            set(), (0, 0, WORD), "top", 15),
    "ps": ("Processes: ps aux · ps -ef", "ps", {"--sort": re.compile(r"^[-+]?[%a-z]{2,10}$")}, {"aux", "-ef", "axjf", "-eLf"},
           (0, 0, WORD), None, 15),
    "free": ("Memory: free -h", "free", {}, {"-h", "-m", "-g", "-w", "-t"}, (0, 0, WORD), None, 10),
    "df": ("Disks: df -h · df -i", "df", {}, {"-h", "-T", "-i", "-hT", "-l"}, (0, 3, re.compile(r"^/[A-Za-z0-9_./-]{0,120}$")),
           None, 15),
    "du": ("What fills a folder: du -sh /var/log · du -h --max-depth=1 /var", "du", {"--max-depth": re.compile(r"^[0-3]$")},
           {"-s", "-h", "-sh", "-x", "-c"}, (1, 3, re.compile(r"^/[A-Za-z0-9_./-]{0,120}$")), None, 90),
    "lsblk": ("Disks and partitions: lsblk -f", "lsblk", {"-o": re.compile(r"^[A-Z,-]{1,120}$")}, {"-f", "-a", "-m", "-p", "-S"},
              (0, 2, re.compile(r"^/dev/[A-Za-z0-9]{1,20}$")), None, 15),
    "uptime": ("Up since, and the load", "uptime", {}, {"-p", "-s"}, (0, 0, WORD), None, 5),
    "uname": ("The kernel: uname -a", "uname", {}, {"-a", "-r", "-m"}, (0, 0, WORD), None, 5),
    "lscpu": ("The processor", "lscpu", {}, set(), (0, 0, WORD), None, 10),
    "lsusb": ("USB devices", "lsusb", {}, {"-t", "-v"}, (0, 0, WORD), None, 10),
    "lspci": ("PCI devices (network cards…)", "lspci", {}, {"-k", "-nn", "-v"}, (0, 0, WORD), None, 10),
    "sensors": ("Temperatures and fans", "sensors", {}, set(), (0, 0, WORD), None, 10),
    "ethtool": ("A network card: ethtool eth0 · ethtool -S eth0", "ethtool", {}, {"-i", "-S", "-k", "-a", "-g", "-l", "-m"},
                (1, 1, IFACE), None, 15),
    "iw": ("Wi-Fi: iw dev · iw dev wlan0 link · iw dev wlan0 station dump", "iw", {}, set(),
           (1, 5, re.compile(r"^(dev|list|info|link|station|dump|scan|phy|reg|get|[A-Za-z0-9_.-]{1,15})$")), "iw", 30),
    "nft": ("The firewall as it runs: nft list ruleset · nft list table inet ehs", "nft", {}, set(),
            (1, 5, re.compile(r"^[A-Za-z0-9_.-]{1,64}$")), "nft", 20),
    "conntrack": ("Connections the firewall tracks: conntrack -L · conntrack -S · conntrack -C", "conntrack",
                  {"-p": re.compile(r"^(tcp|udp|icmp)$"), "-s": HOST, "-d": HOST}, {"-L", "-S", "-C", "-n"}, (0, 0, WORD),
                  "conntrack", 20),
    "systemctl": ("Services: systemctl status ehs-web · systemctl --failed · systemctl list-timers", "systemctl", {},
                  {"--failed", "--no-pager", "--all"}, (0, 3, UNIT), "systemctl", 15),
    "wg": ("WireGuard tunnels: wg show", "wg", {}, set(), (0, 3, re.compile(r"^(show|showconf|[A-Za-z0-9_.-]{1,15}|dump|peers|endpoints|latest-handshakes|transfer)$")), "wg", 10),
    "arp": ("Neighbours: arp -n", "arp", {"-i": IFACE}, {"-n", "-a", "-e"}, (0, 1, HOST), None, 10),
    "timedatectl": ("The clock and its time zone", "timedatectl", {}, set(), (0, 1, re.compile(r"^(status|show|timesync-status)$")),
                    None, 10),
    "hostnamectl": ("The box's name and system", "hostnamectl", {}, set(), (0, 1, re.compile(r"^(status)$")), None, 10),
}
SAFE_VERBS = {
    "ip": {"show", "list", "lst", "get"},
    "systemctl": {"status", "is-active", "is-enabled", "is-failed", "list-units", "list-timers", "list-unit-files", "show", "cat"},
    "nft": {"list"}, "iw": {"dev", "list", "info", "link", "station", "dump", "scan", "phy", "reg", "get"},
    "wg": {"show", "showconf"},
}
IP_OBJECTS = {"addr", "address", "a", "link", "l", "route", "r", "ro", "neigh", "neighbour", "n", "rule", "ru", "maddr",
              "tunnel", "netconf", "mroute", "-s", "-br", "-j", "-c", "-4", "-6", "-d", "-p", "-h"}
IP_NEVER = {"add", "del", "delete", "set", "flush", "change", "replace", "append", "exec", "netns", "save", "restore",
            "monitor", "prepend", "test"}


class ToolError(ValueError):
    pass


def check(tool, args):
    """→ the argument list to run (the tool's own rules), or ToolError."""
    if tool not in TOOLS:
        raise ToolError(f"unknown tool {tool!r} — `linux` lists them")
    _help, binary, vflags, flags, (pmin, pmax, prx), rule, _t = TOOLS[tool]
    args = [str(a) for a in (args or [])][:30]
    out, pos, i = [], [], 0
    while i < len(args):
        a = args[i]
        if not WORD.match(a) and not (tool in ("tcpdump", "ss") and FILTER.match(a)):
            raise ToolError(f"{a!r}: not allowed here")
        flag, eq, val = a.partition("=")
        if a in vflags or (eq and flag in vflags):
            if not eq:
                i += 1
                if i >= len(args):
                    raise ToolError(f"{a} needs a value")
                val, flag = args[i], a
            if not vflags[flag].match(val):
                raise ToolError(f"{flag} {val!r}: not allowed")
            out += [flag, val] if not eq else [f"{flag}={val}"]
        elif a in flags:
            out.append(a)
        elif a.startswith("-") and tool not in ("ip", "ss", "dig", "systemctl") and not (tool == "tcpdump" and a in ("-",)):
            raise ToolError(f"{a}: this flag is not allowed for {tool} (see `linux {tool} --help`)")
        else:
            if tool == "dig" and a in ("-f", "-k", "-y"):
                raise ToolError(f"dig {a}: reads files — not here")
            pos.append(a)
            out.append(a)
        i += 1
    if not (pmin <= len(pos) <= pmax) and rule not in ("ip", "ss", "tcpdump", "systemctl", "iw", "nft", "wg"):
        raise ToolError(f"{tool}: {TOOLS[tool][0]}")
    if rule not in ("ip", "ss", "tcpdump", "iw", "nft", "wg", "systemctl", "dig"):
        for p in pos:
            if not prx.match(p):
                raise ToolError(f"{p!r}: not allowed for {tool}")
    return [binary] + _rule(rule, tool, out, pos, vflags)


def _rule(rule, tool, out, pos, vflags):
    if rule == "ping":
        cnt = next((int(out[i + 1]) for i, a in enumerate(out) if a == "-c"), None)
        base = [a for a in out]
        if cnt is None:
            base = ["-c", "4"] + base
        elif cnt > 20:
            raise ToolError("ping: at most 20 (-c 20)")
        return ["-w", "40"] + base
    if rule == "mtr":
        cnt = next((int(out[i + 1]) for i, a in enumerate(out) if a == "-c"), 10)
        if cnt > 60:
            raise ToolError("mtr: at most 60 rounds")
        return ["-r", "-w"] + ([] if "-c" in out else ["-c", "10"]) + [a for a in out if a != "-w"]
    if rule == "curl":                                   # only the flags above get here: no uploads, no files
        return ["--max-time", "20", "--max-filesize", "2000000"] + out
    if rule == "ip":
        if any(w in IP_NEVER for w in pos):
            raise ToolError("ip: shows only — use the Network pages to change addresses and routes")
        words = [w for w in pos if not w.startswith("-")]
        if words and words[0] not in IP_OBJECTS:
            raise ToolError(f"ip {words[0]}: not one of {', '.join(sorted(o for o in IP_OBJECTS if not o.startswith('-')))}")
        if len(words) > 1 and words[1] not in SAFE_VERBS["ip"] and not re.match(r"^[A-Za-z0-9_.:/-]+$", words[1]):
            raise ToolError("ip: shows only")
        if len(words) > 1 and words[1] not in SAFE_VERBS["ip"] and words[1] in IP_NEVER:
            raise ToolError("ip: shows only")
        return out or ["addr"]
    if rule == "ss":
        for a in pos:
            if a.startswith("-") and not re.match(r"^-[tulnpasx46ieomHO]{1,12}$", a):
                raise ToolError(f"ss {a}: not allowed")
            if a in ("-K", "--kill") or a.startswith("-K"):
                raise ToolError("ss: shows only")
        return out
    if rule == "tcpdump":
        for a in pos:
            if a.startswith("-"):
                raise ToolError(f"tcpdump {a}: not allowed — it prints, it never writes files")
        cnt = next((int(out[i + 1]) for i, a in enumerate(out) if a == "-c"), None)
        if cnt is not None and cnt > 500:
            raise ToolError("tcpdump: at most 500 packets (-c 500)")
        base = ([] if cnt is not None else ["-c", "100"]) + ["-l"] + ([] if any(a.startswith("-n") for a in out) else ["-n"])
        return base + out
    if rule == "journalctl":
        n = next((int(out[i + 1]) for i, a in enumerate(out) if a == "-n"), None)
        if n is not None and n > 5000:
            raise ToolError("journalctl: at most 5000 lines (-n 5000)")
        return ["--no-pager"] + ([] if n is not None or "--since" in out else ["-n", "200"]) + out
    if rule == "dmesg":
        return out
    if rule == "top":
        return ["-b", "-n", "1", "-w", "200"] + out
    if rule == "conntrack":
        if not any(a in out for a in ("-L", "-S", "-C")):
            out = ["-L"] + out
        return out
    if rule == "systemctl":
        if pos and pos[0] not in SAFE_VERBS["systemctl"] and not pos[0].startswith("-"):
            if len(pos) == 1 and UNIT.match(pos[0]):
                return ["status", "--no-pager"] + out          # systemctl ehs-web → status
            raise ToolError("systemctl: looks only (status, list-units, list-timers, is-active…) — restart a service from "
                            "System › Self-healing or `ehs heal`")
        return ["--no-pager"] + out
    if rule in ("nft", "iw", "wg"):
        verbs = [p for p in pos if not p.startswith("-")]
        if rule == "nft" and (not verbs or verbs[0] != "list"):
            raise ToolError("nft: list only (nft list ruleset) — the firewall is changed by its pages and Apply")
        if rule == "iw" and any(v in ("set", "connect", "disconnect", "del", "add", "interface") for v in verbs):
            raise ToolError("iw: looks only")
        if rule == "wg" and verbs and verbs[0] not in SAFE_VERBS["wg"]:
            raise ToolError("wg: show only")
        return out
    return out


def cmd_linux_tool(self, tool, args=None, as_user=""):
    """One Linux tool, as root, from System › Terminal or the box's console."""
    argv = check(tool, args or [])
    timeout = TOOLS[tool][6]
    from .core import RecordingRunner
    if isinstance(self.runner, RecordingRunner):
        self.runner.run(argv)
        return {"rc": 0, "output": "", "argv": argv}
    if shutil.which(argv[0]) is None:
        return {"rc": 127, "output": f"{argv[0]} is not installed on this box.", "argv": argv}
    env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "TERM": "dumb",
           "COLUMNS": "200", "SYSTEMD_PAGER": "", "PAGER": "cat"}
    try:
        p = subprocess.run(["timeout", "-s", "INT", "-k", "5", str(timeout)] + argv, capture_output=True, timeout=timeout + 10,
                           env=env, stdin=subprocess.DEVNULL)
        out, rc = (p.stdout or b"") + (p.stderr or b""), p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"") + b"\n(stopped: it took too long)", 124
    text = out[-MAX_OUT:].decode(errors="replace")
    if len(out) > MAX_OUT:
        text = f"(only the last {MAX_OUT // 1024} KB)\n" + text
    return {"rc": rc, "output": text, "argv": argv}


def cmd_shell_ticket(self, user, via="web"):
    """A one-time ticket for ehs-rootshell (60 seconds)."""
    user = str(user or "")[:150]
    if not re.match(r"^[\w.@+-]{1,150}$", user) or via not in ("web", "console", "ssh"):
        raise ValueError("bad user")
    from .core import RecordingRunner
    if isinstance(self.runner, RecordingRunner):
        return {"ticket": "0" * 32, "dry": True}
    os.makedirs(TICKETS, mode=0o700, exist_ok=True)
    os.chmod(TICKETS, 0o700)
    now = time.time()
    for f in os.listdir(TICKETS):                            # old ones go
        try:
            if os.path.getmtime(os.path.join(TICKETS, f)) < now - TICKET_TTL:
                os.remove(os.path.join(TICKETS, f))
        except OSError:
            pass
    t = secrets.token_hex(16)
    fd = os.open(os.path.join(TICKETS, t + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"user": user, "via": via, "at": now, "exp": now + TICKET_TTL}, f)
    ok = os.path.exists(ROOTSHELL) and os.path.exists(SUDOERS)
    if not ok:
        try:
            install(self)
        except Exception as e:                               # still give the ticket: the caller says what failed
            return {"ticket": t, "installed": False, "error": str(e)[:200]}
    return {"ticket": t, "installed": True}


NAME = re.compile(r"^(\d{8}-\d{6})-(web|console|ssh)-([\w.@+-]{1,60})\.log$")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\x1b[=>]")


def cmd_shell_sessions(self):
    out = []
    if not os.path.isdir(LOGS):
        return {"sessions": out}
    for name in sorted(os.listdir(LOGS), reverse=True)[:200]:
        m = NAME.match(name)
        if not m:
            continue
        st = os.stat(os.path.join(LOGS, name))
        out.append({"name": name, "at": m.group(1), "via": m.group(2), "user": m.group(3), "bytes": st.st_size,
                    "ended": st.st_mtime})
    return {"sessions": out}


def cmd_shell_session(self, name):
    if not NAME.match(str(name or "")):
        raise ValueError("bad recording name")
    p = os.path.join(LOGS, name)
    with open(p, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 512 * 1024))
        raw = f.read().decode(errors="replace")
    text = ANSI.sub("", raw)
    lines = []
    for line in text.split("\n"):                           # a carriage return rewrites the line (readline, prompts)
        lines.append(line.split("\r")[-1] if "\r" in line.rstrip("\r") else line.rstrip("\r"))
    return {"name": name, "text": "\n".join(lines), "cut": size > 512 * 1024}


SUDO_RULE = """# EasyHotSpot root shell (System › Terminal, the box's own screen) — written by the EasyHotSpot agent.
# ehs-rootshell opens a shell only with a one-time ticket from the root agent, which gives one only to an admin who
# typed their password again on a box whose TapTap subscription includes the root shell. Every session is recorded
# in /var/log/easyhotspot/shell/.
Defaults!/usr/local/sbin/ehs-rootshell !requiretty, env_keep += "TERM"
ehs ALL=(root) NOPASSWD: /usr/local/sbin/ehs-rootshell
# A project's terminal (Code & pipelines): a shell in a container, never on the box; also only with a one-time ticket.
Defaults!/usr/local/sbin/ehs-projshell !requiretty, env_keep += "TERM"
ehs ALL=(root) NOPASSWD: /usr/local/sbin/ehs-projshell
ehsconsole ALL=(root) NOPASSWD: /usr/local/sbin/ehs-rootshell
# When the root agent itself stops answering it can't restart itself: Box health › Restart the hotspot service,
# self-healing and the console menu do it with exactly these commands (nothing else, no arguments of their own).
ehs ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart ehs-agent.service, /usr/bin/systemctl reset-failed ehs-agent.service
ehsconsole ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart ehs-agent.service, /usr/bin/systemctl reset-failed ehs-agent.service, /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff
"""


def install(self=None):
    """ehs-rootshell from the installed code, and its sudoers rule (checked with visudo before it goes live)."""
    src = Path(__file__).resolve().parent.parent / "packaging" / "ehs-rootshell"
    if not src.exists():
        raise FileNotFoundError(str(src))
    tmp = ROOTSHELL + ".new"
    shutil.copyfile(src, tmp)
    os.chmod(tmp, 0o755)
    os.chown(tmp, 0, 0)
    os.replace(tmp, ROOTSHELL)
    from . import workspace
    workspace.install()
    users = [u for u in ("ehs", "ehsconsole") if _user_exists(u)]
    text = "\n".join(line for line in SUDO_RULE.splitlines()
                     if not re.match(r"^(ehs|ehsconsole) ", line) or line.split()[0] in users) + "\n"
    try:
        cur = open(SUDOERS).read()
    except OSError:
        cur = ""
    if cur != text:
        os.makedirs(os.path.dirname(SUDOERS), exist_ok=True)
        tmp = os.path.join(os.path.dirname(SUDOERS), ".ehs-rootshell-new")    # sudo skips files with a dot
        with open(tmp, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o440)
        if shutil.which("visudo"):
            r = subprocess.run(["visudo", "-cf", tmp], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                os.remove(tmp)
                raise RuntimeError(f"sudoers rule refused by visudo: {(r.stdout + r.stderr).strip()[:200]}")
        os.replace(tmp, SUDOERS)
    os.makedirs(LOGS, mode=0o700, exist_ok=True)
    os.chmod(LOGS, 0o700)
    return {"installed": True}


def _user_exists(name):
    import pwd
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


def cmd_shell_install(self):
    from .core import RecordingRunner
    if isinstance(self.runner, RecordingRunner):
        return {"installed": False, "dry": True}
    return install(self)


COMMANDS = {k: v for k, v in dict(globals()).items() if k.startswith("cmd_shell_") or k == "cmd_linux_tool"}
LOCK_FREE = {"linux_tool", "shell_ticket", "shell_sessions", "shell_session"}
OWN = {"shell_install": "shell"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
