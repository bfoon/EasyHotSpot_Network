"""
Console menu shown on the box's own screen (tty1) — like pfSense/OPNsense.
Lets someone with a keyboard and monitor recover the box without the web UI.
"""
import getpass
import os
import select
import signal
import subprocess
import sys
import threading
import time

import psutil

BANNER = r"""
  ███████╗ █████╗ ███████╗██╗   ██╗    ██╗  ██╗ ██████╗ ████████╗███████╗██████╗  ██████╗ ████████╗
  ██╔════╝██╔══██╗██╔════╝╚██╗ ██╔╝    ██║  ██║██╔═══██╗╚══██╔══╝██╔════╝██╔══██╗██╔═══██╗╚══██╔══╝
  █████╗  ███████║███████╗ ╚████╔╝     ███████║██║   ██║   ██║   ███████╗██████╔╝██║   ██║   ██║
  ██╔══╝  ██╔══██║╚════██║  ╚██╔╝      ██╔══██║██║   ██║   ██║   ╚════██║██╔═══╝ ██║   ██║   ██║
  ███████╗██║  ██║███████║   ██║       ██║  ██║╚██████╔╝   ██║   ███████║██║     ╚██████╔╝   ██║
  ╚══════╝╚═╝  ╚═╝╚══════╝   ╚═╝       ╚═╝  ╚═╝ ╚═════╝    ╚═╝   ╚══════╝╚═╝      ╚═════╝    ╚═╝
"""

OPTIONS = [
    ("1", "Status overview", lambda c: c.c_status({})),
    ("2", "Quick setup (assign ports, networks)", lambda c: c.c_setup({})),
    ("3", "Apply configuration now", lambda c: c.c_apply({"no_safe": True})),
    ("4", "Roll back last configuration", lambda c: c.c_rollback({})),
    ("5", "Reset admin password", lambda c: c.c_passwd({"user": "admin"})),
    ("6", "Live sessions (top)", lambda c: c.c_top({"interval": 3})),
    ("7", "Ping / traceroute", None),
    ("8", "Show network topology", lambda c: c.c_topology({})),
    ("9", "Create backup", lambda c: c.c_backup({"sub": "create"})),
    ("10", "Allow web UI from WAN (remote rescue) on/off", None),
    ("11", "Shell", None),
    ("12", "Reboot", None),
    ("13", "Power off", None),
    ("14", "Check internet connection", lambda c: c._net_check()),
    ("15", "RouterOS terminal (MikroTik commands)", lambda c: c.c_ros({})),
    ("16", "Security status (Shield)", lambda c: c.c_security({"sub": "status", "hours": 24})),
    ("17", "Ask the AI", lambda c: c.c_ai({"sub": "ask", "arg": []})),
    ("18", "Update EasyHotSpot", None),
    ("19", "Help: search the manual", lambda c: c.c_help({"query": [], "ask": True})),
    ("20", "The box's address (fixed IP — recommended — or DHCP)", lambda c: __import__(
        "apps.core.console_net", fromlist=["x"]).menu_address()),
    ("21", "Be the main DHCP server / DNS forwarder", lambda c: __import__(
        "apps.core.console_net", fromlist=["x"]).menu_services()),
    ("22", "Box health: sleeps, freezes, sudden stops — and the fixes", lambda c: __import__(
        "apps.core.console_health", fromlist=["x"]).menu()),
    ("23", "Restart the hotspot service (when pages say it doesn't answer)", lambda c: restart_service()),
    ("24", "The admin page: check it, repair it, where it opens from", lambda c: web_page()),
    ("25", "Appliance mode: only this console on the screen (remove the desktop)", lambda c: appliance_menu()),
]


def appliance_menu():
    """The box shows nothing but this console and serves the web UI: the desktop, its login screen and its programs
    go (the list is kept — they can come back). Runs in the root agent; at the next start when a desktop is in use."""
    from agent.client import call
    st = call("appliance_status", timeout=10) or {}
    state = st.get("state") or "not yet"
    rep = st.get("report") or {}
    print(f"\n  Appliance mode: {st.get('policy', 'full')}   ·   desktop removal: {state}")
    if rep:
        print(f"  Removed {rep.get('removed', '?')} packages, freed {rep.get('freed_mb', '?')} MB.")
    if st.get("login_screens"):
        print(f"  A login screen still runs: {', '.join(st['login_screens'])} (it goes at the next start).")
    if st.get("pending"):
        print("  The desktop goes at the next start — option 12 restarts the box now.")
    if state.startswith("done"):
        ans = input("\n  Put the desktop back? It returns at the next start (y/N) ").strip().lower()
        if ans.startswith("y"):
            call("appliance", action="restore", timeout=40)
            print("  Putting it back in the background — restart the box when it is done (a few minutes).")
        return
    ans = input("\n  Remove the desktop and show only this console? (Y/n) ").strip().lower()
    if ans in ("", "y", "yes"):
        r = call("appliance", action="remove", timeout=40) or {}
        print("  Started: the desktop is being removed in the background (or at the next start, if someone is "
              "using it). This console stays." if r.get("started") or r.get("running") else f"  {r}")


def web_page():
    """The web guardian (agent/webguard.py): looks now, repairs what is wrong, says what it did and where the admin
    page opens from — for the owner who types the box's address and sees nothing."""
    from agent.client import AgentError, call
    from apps.core.models import ApplyRecord
    G, R, Y, B, X = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[0m"
    print("  Looking at the admin page (and repairing what is wrong)…")
    try:
        st = call("web_repair", timeout=200, by="console")
    except AgentError as e:
        print(f"  {R}The hotspot service does not answer ({e}).{X} Option 23 restarts it.")
        return
    last = st.get("last") or {}
    ok = st.get("status") == "ok"
    print(f"  Admin page: {G + 'answering' if ok else (Y + 'being repaired' if st.get('status') in ('repairing', 'checking') else R + 'not answering')}{X}"
          f"   (web app: {last.get('app') or 'no answer'}, through the web server: {last.get('front') or 'no answer'})")
    inc = next((i for i in reversed(st.get("incidents") or []) if i.get("state") == "open"), None) or \
        ((st.get("incidents") or [None])[-1])
    if inc and (inc.get("state") == "open" or time.time() - (inc.get("ended") or 0) < 3600):
        print(f"  {B}{inc.get('title', '')}{X}" + (f" — {inc['cause']}" if inc.get("cause") else ""))
        for x in (inc.get("steps") or [])[-6:]:
            when = time.strftime("%H:%M:%S", time.localtime(x.get("at") or 0))
            print(f"    {G + '✓' if x.get('ok') else R + '✗'}{X} {when}  {x.get('what', '')}")
    rec = ApplyRecord.objects.exclude(status="failed").order_by("-created").first()
    reach = ((rec.summary or {}).get("admin page") if rec else "") or ""
    if reach:
        print(f"  It opens from: {B}{reach}{X}")
    else:
        print("  Where it opens from is shown after the next Apply (option 3).")
    print("  From another network, type the box's address in a browser: http://<the box's address>/ "
          "— option 1 shows its addresses.")


def restart_service():
    """The root agent doesn't answer, so it can't restart itself: systemd through sudo (agent/shell.py's rule)."""
    from apps.core.health import restart_agent
    if not input("  Restart the hotspot service? Paid customers stay logged in. (y/N) ").lower().startswith("y"):
        return
    ok, msg = restart_agent(by="console")
    print(("  \033[32m" if ok else "  \033[31m") + msg + "\033[0m")


def power(action):
    """Reboot / power off: through the agent, or — when it doesn't answer — systemd directly (this console user
    may, sudo rule of install.sh and agent/shell.py).  Before, a hung agent left only the power plug."""
    from agent import client as agent
    try:
        agent.call("power", timeout=15, action=action)
        return True
    except agent.AgentError as e:
        print(f"  The hotspot service doesn't answer ({e}) — asking the system directly.")
    r = subprocess.run(["sudo", "-n", "/usr/bin/systemctl", action], stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        print("  \033[31mNot allowed here.\033[0m Hold the power button, or unplug the box for 10 seconds.")
    return r.returncode == 0

UPDATE_MENU = [
    ("1", "Check for an update and install it", {"sub": "now"}),
    ("2", "What is installed / waiting", {"sub": "status"}),
    ("3", "Finish an update made with git (pull / am)", {"sub": "refresh"}),
    ("4", "Roll back the last update", {"sub": "rollback", "wait": True}),
    ("5", "Last update log", {"sub": "log"}),
    ("6", "Update history", {"sub": "history"}),
    ("7", "Check MikroTik logins (RADIUS), watch 60 s", {"sub": "radius", "arg": "60"}),
]


def update_menu(cmd):
    while True:
        os.system("clear")
        print("\033[32m  Update EasyHotSpot\033[0m\n")
        try:
            cmd.c_update({"sub": "status"})
        except Exception as e:
            print(f"  {e}")
        print()
        for k, label, _ in UPDATE_MENU:
            print(f"   {k}) {label}")
        print("   0) Back")
        choice = input("\n  Enter an option: ").strip()
        if choice in ("0", ""):
            return
        opt = next((o for o in UPDATE_MENU if o[0] == choice), None)
        if not opt:
            continue
        if choice == "4" and not input("  Go back to the version before the last update? (y/N) ").lower().startswith("y"):
            continue
        print()
        try:
            cmd.c_update(dict(opt[2]))
        except Exception as e:
            print(f"\n  \033[31mError:\033[0m {e}")
        input("\n  Press Enter to continue…")


def addresses():
    out = []
    for name, addrs in psutil.net_if_addrs().items():
        if name == "lo":
            continue
        for a in addrs:
            if a.family == 2:
                out.append(f"{name}: {a.address}")
    return out


def _web_line():
    """Where the web UI opens — on the locked screen too: the monitor is the box's label (tunnels and the hotspot's
    own bridge last, so the address someone on the office network types comes first)."""
    try:
        rows = [a.split(": ") for a in addresses()]
    except Exception:                                    # noqa: BLE001
        return ""
    rows.sort(key=lambda r: (r[0].startswith(("wg", "ehs", "tun", "docker", "veth")), r[0].startswith("br"), r[0]))
    return "   ".join(f"http://{ip}/" for _, ip in rows[:3])


# ======================================================================== Console Guard
# The screen starts LOCKED. Unlock with the console PIN, the recovery key or an admin's username + password
# (apps/core/services/console_guard.py). It locks again after a few idle minutes — whatever is open: the menu, a
# shell, live sessions — and when an admin presses "Lock the console now" on the web page.

class Locked(BaseException):
    """Raised in the console's main thread to drop everything and show the lock screen. A BaseException, so the
    menu's own `except Exception` (which keeps the operator in the menu after an error) cannot swallow it."""


_state = {"child": None, "reason": ""}


def _on_lock(signum, frame):
    child = _state.get("child")
    if child is not None and child.poll() is None:       # a shell or tool is open: it goes too
        for sig in (signal.SIGHUP, signal.SIGKILL):
            try:
                os.killpg(child.pid, sig) if _own_group(child) else child.send_signal(sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                child.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue
    _state["child"] = None
    _take_terminal()
    raise Locked(_state.get("reason") or "locked")


def _own_group(child):
    try:
        return os.getpgid(child.pid) == child.pid
    except OSError:
        return False


def _take_terminal():
    """After a killed shell, make the console the terminal's foreground job again (or its reads would stop it)."""
    try:
        if sys.stdin.isatty():
            old = signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            try:
                os.tcsetpgrp(sys.stdin.fileno(), os.getpgrp())
            finally:
                signal.signal(signal.SIGTTOU, old)
    except OSError:
        pass


def _last_input():
    """When the keyboard last delivered input: the terminal's access time (what `w` shows as idle)."""
    try:
        return os.stat(os.ttyname(sys.stdin.fileno())).st_atime
    except OSError:
        return time.time()


class Watchdog(threading.Thread):
    """Locks the console after idle minutes, or when an admin asks for it (checked every few seconds)."""

    def __init__(self, unlocked_at, minutes):
        super().__init__(daemon=True)
        self.unlocked_at, self.minutes, self.stop = unlocked_at, max(1, int(minutes or 3)), threading.Event()

    def run(self):
        from django.db import close_old_connections
        from apps.core.services.console_guard import lock_requested
        start = time.time()
        while not self.stop.wait(5):
            idle = time.time() - max(_last_input(), start)
            reason = ""
            if idle >= self.minutes * 60:
                reason = f"no key pressed for {self.minutes} min"
            else:
                try:
                    if lock_requested(self.unlocked_at):
                        reason = "locked by an admin"
                except Exception:
                    close_old_connections()
            if reason and not self.stop.is_set():
                _state["reason"] = reason
                # aimed at the main thread: a signal sent to the process may land on this thread and leave the
                # main thread asleep in its read() until the next key — the console would not lock
                signal.pthread_kill(threading.main_thread().ident, signal.SIGUSR1)
                return


def _timed_line(prompt, timeout):
    """input() that gives up after ``timeout`` seconds (None) — the lock screen redraws its clock."""
    sys.stdout.write(prompt)
    sys.stdout.flush()
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    if not ready:
        sys.stdout.write("\r\033[K")
        return None
    line = sys.stdin.readline()
    if line == "":
        raise EOFError
    return line.rstrip("\n")


def _status_line():
    try:
        from apps.hotspot.models import Session
        online = Session.objects.filter(status="active").count()
    except Exception:
        online = "?"
    return f"{time.strftime('%a %d %b  %H:%M')}   ·   {online} online"


def lock_screen(reason="", read_line=None, read_secret=None, read_plain=None, clear=True):
    """Blocks until someone unlocks the console. Returns how it was unlocked ("PIN", "admin login boss", …)."""
    from django.db import close_old_connections
    from apps.core.services import console_guard as cg
    read_line = read_line or (lambda prompt: _timed_line(prompt, 30))
    read_secret = read_secret or getpass.getpass
    read_plain = read_plain or input
    for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGUSR1):
        try:
            signal.signal(sig, signal.SIG_IGN)            # no Ctrl+C / Ctrl+\ / Ctrl+Z way out of the lock
        except (ValueError, OSError):
            pass
    message = f"Locked: {reason}." if reason else ""
    said = ""
    while True:
        close_old_connections()
        try:
            g = cg.guard()
            host = __import__("socket").gethostname()
        except Exception as e:
            if _missing_table(e):                         # an update not migrated yet: admins can still get in
                how = _admin_only(read_plain, read_secret)
                if how:
                    return how
                continue
            why = _db_trouble(e)
            if why != said:                               # say it once, not every 5 seconds
                print(why)
                said = why
            time.sleep(5)
            continue
        if clear:
            os.system("clear")
        print("\033[32m" + BANNER + "\033[0m")
        print(f"  {host}   ·   {_status_line()}")
        web = _web_line()
        if web:
            print(f"  \033[1mWeb UI\033[0m  {web}")
        print("\n  \033[1m\U0001F512 This console is locked.\033[0m")
        if g.pin_hash:
            print("  Unlock with the console PIN — or the recovery key, or an EasyHotSpot admin's login (type admin).")
        else:
            print("  No console PIN yet: unlock with an EasyHotSpot admin's username and password, then set a PIN.")
        if message:
            print(f"\n  \033[33m{message}\033[0m")
        wait = cg.wait_seconds(g)
        if wait:
            print(f"\n  \033[31mToo many wrong tries. Next try in {wait} s.\033[0m")
            time.sleep(min(wait, 15))
            message = ""
            continue
        try:
            if read_line("\n  Press Enter to unlock ") is None:
                continue                                  # nobody there: redraw the clock
            secret = username = password = ""
            if g.pin_hash or g.recovery_hash:
                secret = read_secret("  PIN: ").strip()
                if secret.lower() == "admin":
                    secret, username = "", read_plain("  Admin username: ").strip()
                    password = read_secret("  Password: ")
            else:
                username = read_plain("  Admin username: ").strip()
                password = read_secret("  Password: ")
        except (EOFError, KeyboardInterrupt):
            message = ""
            continue
        if not (secret or username):
            continue
        ok, how, msg = cg.try_unlock(secret=secret, username=username, password=password)
        if ok:
            return how
        message = msg
        time.sleep(1)


def _db_trouble(exc):
    """Why the database does not answer, in words — and the one thing to check first."""
    import shutil
    from django.conf import settings
    first = (str(exc).strip().splitlines() or [""])[0][:160]
    lines = [f"\n  The database does not answer ({type(exc).__name__}: {first or 'no details'})."]
    full = []
    for path in ("/", str(settings.DATA_DIR), "/var/lib/postgresql"):
        try:
            u = shutil.disk_usage(path)
        except OSError:
            continue
        if u.free < max(512 * 1024 ** 2, u.total * 0.02) and path not in full:
            full.append(f"{path} ({u.free // 1024 ** 2} MB free of {u.total // 1024 ** 3} GB)")
    if full:
        lines.append("  \033[31mThe disk is full:\033[0m " + ", ".join(full) + ".")
        lines.append("  Free space (e.g. empty the file server's Bin, or delete large files under "
                     f"{settings.DATA_DIR}/files), then: systemctl restart postgresql")
    else:
        lines.append("  It may still be starting. If this stays: systemctl status postgresql ; journalctl -u postgresql -n 30")
    lines.append("  This screen keeps trying every 5 seconds. Another screen (Alt+F2) gives a normal Linux login.")
    return "\n".join(lines)


def _missing_table(exc):
    text = str(exc).lower()
    return "no such table" in text or ("relation" in text and "does not exist" in text)


def _admin_only(read_plain, read_secret):
    """The Console Guard table is not there yet (an update waiting for `migrate`): an admin login still unlocks."""
    from django.contrib.auth import authenticate
    from django.db import connection
    connection.close()
    print("\n  \U0001F512 Locked. Sign in with an EasyHotSpot admin's username and password.")
    try:
        u = authenticate(username=read_plain("  Admin username: ").strip(), password=read_secret("  Password: "))
    except (EOFError, KeyboardInterrupt):
        return ""
    except Exception:
        time.sleep(5)
        return ""
    from apps.core.models import role_of
    if u is not None and u.is_active and role_of(u) in ("superadmin", "admin"):
        return f"admin login {u.username}"
    print("  Wrong.")
    time.sleep(3)
    return ""


def console_pin_menu(cmd=None, read_secret=None, ask=None):
    """Set or change the console PIN; make a recovery key (shown once)."""
    from apps.core.services import console_guard as cg
    read_secret = read_secret or getpass.getpass
    ask = ask or input
    g = cg.guard()
    print("\n  The console PIN unlocks this screen. 6 to 12 digits, not easy to guess.")
    pin = read_secret("  New PIN: ").strip()
    if not pin:
        return
    if read_secret("  Again: ").strip() != pin:
        print("  \033[31mThe two PINs differ — nothing changed.\033[0m")
        return
    try:
        cg.set_pin(pin, by="console")
    except cg.GuardError as e:
        print(f"  \033[31m{e}\033[0m")
        return
    print("  \033[32mConsole PIN saved.\033[0m")
    if not g.recovery_hash or ask("  Make a new recovery key? (y/N) ").strip().lower().startswith("y"):
        key = cg.new_recovery_key(by="console")
        print("\n  \033[1mRecovery key (shown once — write it down and keep it away from the box):\033[0m")
        print(f"\n      \033[1;33m{key}\033[0m\n")
        print("  It unlocks this console if the PIN is forgotten, and it is the boot-menu password")
        print("  (user: ehs, password: the 24 digits without dashes) when the hardware is locked down.")


def _reauth(read_secret=None):
    """The shell is the most powerful thing here: ask for the PIN (or an admin password) once more."""
    from apps.core.services import console_guard as cg
    read_secret = read_secret or getpass.getpass
    g = cg.guard()
    if g.pin_hash:
        ok, how, msg = cg.try_unlock(secret=read_secret("  Console PIN again to open a shell: ").strip())
    else:
        user = input("  Admin username: ").strip()
        ok, how, msg = cg.try_unlock(username=user, password=read_secret("  Password: "))
    if not ok:
        print(f"  \033[31m{msg or 'Wrong.'}\033[0m")
    return ok


def _root_shell(unlocked):
    """On a box whose TapTap subscription includes the root shell, the console's Shell is a recorded root shell."""
    from apps.core import rootshell as RS
    if not RS.allows("root"):
        if RS.allows("tools"):
            print("  Linux tools as root: \033[1mehs linux\033[0m lists them (e.g. ehs linux ping 8.8.8.8).")
        return False
    who = str(unlocked or "console")
    who = who.split()[-1] if who.startswith("admin login") else "console"
    try:
        RS.open_root(who, "console")
    except Exception as e:
        print(f"  \033[31mThe root shell did not open: {e}\033[0m — the ordinary shell instead.")
        return False
    _take_terminal()
    return True


def _shell(idle_minutes):
    env = dict(os.environ, TMOUT=str(max(60, int(idle_minutes) * 60)))    # bash leaves by itself when idle
    child = subprocess.Popen(["/bin/bash", "--login"], env=env)
    _state["child"] = child
    try:
        child.wait()
    finally:
        _state["child"] = None
        _take_terminal()


def _share_files():
    """What the console writes (as user ehsconsole) stays writable by the web pages (user ehs, same group)."""
    os.umask(0o002)


def run_console(cmd):
    """tty1: locked → unlocked menu → locked again (idle, admin, or L), for ever."""
    from apps.core.services import console_guard as cg
    _share_files()
    reason = ""
    while True:
        how = lock_screen(reason)
        signal.signal(signal.SIGUSR1, _on_lock)
        unlocked_at = __import__("django.utils.timezone", fromlist=["now"]).now()
        g = cg.guard()
        dog = Watchdog(unlocked_at, g.idle_minutes)
        if sys.stdin.isatty():
            dog.start()
        try:
            run_menu(cmd, unlocked=how, idle_minutes=g.idle_minutes)
            reason = "locked from the menu"
        except Locked as e:
            reason = str(e) or "locked"
        finally:
            dog.stop.set()
            _state["reason"] = ""
        try:
            cg.note_locked(reason)
        except Exception:
            pass


def run_menu(cmd, unlocked="", idle_minutes=3):
    _share_files()
    for sig in (signal.SIGINT, signal.SIGQUIT):
        try:
            signal.signal(sig, signal.default_int_handler if sig == signal.SIGINT else signal.SIG_IGN)
        except (ValueError, OSError):
            pass
    while True:
        os.system("clear")
        print("\033[32m" + BANNER + "\033[0m")
        if unlocked:
            print(f"  \U0001F513 Unlocked ({unlocked}) · locks after {idle_minutes} idle min · L to lock now")
        print("  Web UI:  " + "   ".join(f"http://{a.split(': ')[1]}/" for a in addresses()[:4]))
        print("  " + " · ".join(addresses()) + "\n")
        for k, label, _ in OPTIONS:
            print(f"   {k:>2}) {label}")
        print("    P) Console PIN & recovery key")
        print("    L) Lock the console")
        try:
            choice = input("\n  Enter an option: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            continue
        if choice.lower() == "l":
            return
        if choice.lower() == "p":
            try:
                console_pin_menu(cmd)
            except (EOFError, KeyboardInterrupt):
                pass
            input("\n  Press Enter to continue…")
            continue
        opt = next((o for o in OPTIONS if o[0] == choice), None)
        if not opt:
            continue
        try:
            if opt[2]:
                opt[2](cmd)
            elif choice == "7":
                t = input("  Target (e.g. 8.8.8.8): ").strip() or "8.8.8.8"
                cmd.c_diag({"kind": "ping", "target": t, "iface": None})
                cmd.c_diag({"kind": "traceroute", "target": t, "iface": None})
            elif choice == "10":
                from apps.firewall.models import FirewallSettings
                fs = FirewallSettings.get()
                fs.wan_access = not fs.wan_access
                fs.save()
                cmd.c_apply({"no_safe": True})
                print(f"  Web UI from WAN is now {'ON — turn it off when done!' if fs.wan_access else 'off'}")
            elif choice == "18":
                update_menu(cmd)
                continue
            elif choice == "11":
                if _reauth():
                    from apps.core.services.console_guard import note_shell
                    note_shell(unlocked)
                    if _root_shell(unlocked):       # the box's subscription includes the root shell
                        continue
                    print(f"  The shell closes by itself after {idle_minutes} idle minutes.")
                    _shell(idle_minutes)
                continue
            elif choice in ("12", "13"):
                if input("  Are you sure? (y/N) ").lower().startswith("y"):
                    power("reboot" if choice == "12" else "poweroff")
        except Exception as e:  # never drop the operator out of the menu
            print(f"\n  \033[31mError:\033[0m {e}")
        except KeyboardInterrupt:
            pass
        input("\n  Press Enter to continue…")
