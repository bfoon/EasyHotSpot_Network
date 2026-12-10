"""A pretend BusyBox shell for the Telnet/SSH decoys.

It answers the way a cheap router or camera would, so a bot carries on and shows what it came for. Nothing is
ever executed, written or downloaded: wget/curl/tftp only *say* they worked, and the addresses become indicators
(IOCs) for the analysis.
"""
import random
import re
import shlex

HOST = "router"
UNAME = "Linux router 4.14.180 #1 SMP PREEMPT Tue Mar 2 12:14:09 CST 2021 armv7l GNU/Linux"
CPUINFO = ("processor\t: 0\nmodel name\t: ARMv7 Processor rev 5 (v7l)\nBogoMIPS\t: 38.40\nFeatures\t: half thumb fastmult vfp "
           "edsp neon vfpv3 tls vfpv4 idiva idivt vfpd32 lpae evtstrm\nCPU implementer\t: 0x41\nCPU architecture: 7\n"
           "CPU variant\t: 0x0\nCPU part\t: 0xc07\nHardware\t: Generic DT based system\n")
MOUNTS = ("rootfs / rootfs rw 0 0\n/dev/root / squashfs ro,relatime 0 0\nproc /proc proc rw,relatime 0 0\n"
          "sysfs /sys sysfs rw,relatime 0 0\ntmpfs /tmp tmpfs rw,relatime 0 0\ntmpfs /var tmpfs rw,relatime 0 0\n"
          "/dev/mtdblock5 /overlay jffs2 rw,relatime 0 0\n")
FILES = {"/": ["bin", "dev", "etc", "lib", "mnt", "overlay", "proc", "root", "sbin", "sys", "tmp", "usr", "var", "www"],
         "/tmp": [".sock", "run"], "/etc": ["passwd", "shadow", "hosts", "config", "init.d", "resolv.conf"],
         "/root": [], "/var": ["log", "run", "lock"], "/bin": ["busybox", "sh", "ash", "ls", "cat", "echo"]}
PASSWD = "root:x:0:0:root:/root:/bin/ash\ndaemon:*:1:1:daemon:/var:/bin/false\nadmin:x:1000:1000:admin:/home/admin:/bin/sh\n"
URL = re.compile(r"\b((?:https?|ftp|tftp)://[^\s'\";|&<>`]+)", re.I)
HOSTPORT = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?\b")
SPLIT = re.compile(r"\s*(?:;|&&|\|\||\n)\s*")


class FakeShell:
    def __init__(self, user="root"):
        self.user = user
        self.cwd = "/root" if user == "root" else f"/home/{user}"
        self.commands, self.urls, self.files = [], [], []
        self.downloads = []          # (tool, url or host, file name)
        self.closed = False

    @property
    def prompt(self):
        return f"{self.user}@{HOST}:{self.cwd}{'#' if self.user == 'root' else '$'} "

    def run(self, line):
        """One line typed by the attacker → what a box would print.  Records everything; executes nothing."""
        line = line.replace("\r", "").strip()
        if not line:
            return ""
        if len(self.commands) < 300:
            self.commands.append(line[:1000])
        for u in URL.findall(line):
            if u not in self.urls:
                self.urls.append(u[:300])
        out = []
        for part in SPLIT.split(line):
            part = part.strip()
            if not part:
                continue
            for piece in part.split("|")[:1]:            # a pipe: answer for the first command
                out.append(self._one(piece.strip()))
            if self.closed:
                break
        return "".join(x for x in out if x)

    # ------------------------------------------------------------------ one command
    def _one(self, cmd):
        try:
            argv = shlex.split(cmd, posix=True)
        except ValueError:
            argv = cmd.split()
        if not argv:
            return ""
        prog = argv[0].rsplit("/", 1)[-1]
        if prog == "busybox" and len(argv) > 1:
            prog, argv = argv[1], argv[1:]
            if not re.fullmatch(r"[a-z]+", prog) or prog.isupper() or len(prog) > 12:
                return f"{argv[0]}: applet not found\r\n"            # Mirai checks with a random applet name
        handler = getattr(self, f"c_{prog.replace('-', '_')}", None)
        if handler:
            return handler(argv)
        if prog in ("enable", "system", "shell", "sh", "ash", "bash", "linuxshell", "su", "start", "cd..", "true",
                    "export", "ulimit", "sleep", "kill", "killall", "pkill", "history", "unset", "trap", "sync"):
            return ""
        if prog.startswith("./") or argv[0].startswith(("/tmp/", "/var/", "/dev/shm/", "./")):
            self.files.append(argv[0])
            return ""                                                # "ran" quietly
        return f"-sh: {prog}: not found\r\n"

    def c_exit(self, argv):
        self.closed = True
        return ""

    c_logout = c_quit = c_exit

    def c_echo(self, argv):
        args = argv[1:]
        esc = False
        while args and args[0].startswith("-"):
            esc = esc or "e" in args[0]
            args = args[1:]
        text = " ".join(args)
        if ">" in text:
            name = text.split(">")[-1].strip()
            self.files.append(name)
            return ""
        if esc:
            text = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text).replace("\\n", "\n")
        return text + "\r\n"

    def c_uname(self, argv):
        return (UNAME if "-a" in argv else "Linux") + "\r\n"

    def c_cat(self, argv):
        out = []
        for f in argv[1:]:
            if f in ("/proc/cpuinfo",):
                out.append(CPUINFO)
            elif f in ("/proc/mounts", "/etc/mtab"):
                out.append(MOUNTS)
            elif f == "/etc/passwd":
                out.append(PASSWD)
            elif f.startswith(">"):
                continue
            else:
                out.append(f"cat: can't open '{f}': No such file or directory\n")
        return "".join(out).replace("\n", "\r\n")

    def c_ls(self, argv):
        path = next((a for a in argv[1:] if not a.startswith("-")), self.cwd)
        return "  ".join(FILES.get(path.rstrip("/") or "/", [])) + "\r\n"

    def c_cd(self, argv):
        if len(argv) > 1:
            p = argv[1]
            self.cwd = p if p.startswith("/") else (self.cwd.rstrip("/") + "/" + p)
        return ""

    def c_pwd(self, argv):
        return self.cwd + "\r\n"

    def c_id(self, argv):
        return "uid=0(root) gid=0(root)\r\n" if self.user == "root" else f"uid=1000({self.user}) gid=1000({self.user})\r\n"

    def c_whoami(self, argv):
        return self.user + "\r\n"

    def c_nproc(self, argv):
        return "2\r\n"

    def c_free(self, argv):
        return ("              total        used        free      shared  buff/cache   available\r\n"
                "Mem:         124712       41020       53740         888       29952       78544\r\n")

    def c_ps(self, argv):
        return ("  PID USER       VSZ STAT COMMAND\r\n    1 root      1532 S    /sbin/procd\r\n  733 root      1196 S    "
                "/usr/sbin/dropbear\r\n  921 root      1840 S    /usr/sbin/uhttpd\r\n 1204 root      1208 S    /bin/ash\r\n")

    def c_uptime(self, argv):
        return " 03:14:07 up 17 days,  4:02,  load average: 0.08, 0.11, 0.09\r\n"

    def c_chmod(self, argv):
        self.files += [a for a in argv[2:]]
        return ""

    def c_rm(self, argv):
        return ""

    c_mkdir = c_touch = c_cp = c_mv = c_rm

    def _fetch(self, tool, argv, line_urls):
        target = next((a for a in argv[1:] if URL.match(a)), "")
        if not target:
            hp = next((a for a in argv[1:] if HOSTPORT.fullmatch(a)), "")
            target = hp
        name = ""
        if "-O" in argv:
            i = argv.index("-O")
            name = argv[i + 1] if i + 1 < len(argv) else ""
        elif "-g" in argv and "-r" in argv:                       # tftp -g -r file host
            name = argv[argv.index("-r") + 1] if argv.index("-r") + 1 < len(argv) else ""
        name = name or (target.rsplit("/", 1)[-1] if "/" in target else "")
        self.downloads.append((tool, target, name))
        if target and not URL.match(target) and target not in self.urls:
            self.urls.append(f"{tool}://{target}" + (f"/{name}" if name else ""))
        if name:
            self.files.append(name)
        return name

    def c_wget(self, argv):
        name = self._fetch("wget", argv, None) or "index.html"
        if "-q" in argv or "-qO-" in " ".join(argv):
            return ""
        size = random.randint(28000, 96000)
        return (f"Connecting to {argv[-1][:60]}\r\n{name}            100% |*******************************| "
                f"{size // 1024}k  0:00:00 ETA\r\n")

    def c_curl(self, argv):
        self._fetch("curl", argv, None)
        return ""

    def c_tftp(self, argv):
        self._fetch("tftp", argv, None)
        return ""

    c_ftpget = c_tftp

    def c_nc(self, argv):
        self.downloads.append(("nc", " ".join(argv[1:3]), ""))
        return ""

    def c_crontab(self, argv):
        self.files.append("crontab")
        return ""
