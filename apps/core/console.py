"""
Console menu shown on the box's own screen (tty1) — like pfSense/OPNsense.
Lets someone with a keyboard and monitor recover the box without the web UI.
"""
import os
import subprocess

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
]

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


def run_menu(cmd):
    while True:
        os.system("clear")
        print("\033[32m" + BANNER + "\033[0m")
        print("  Web UI:  " + "   ".join(f"http://{a.split(': ')[1]}/" for a in addresses()[:4]))
        print("  " + " · ".join(addresses()) + "\n")
        for k, label, _ in OPTIONS:
            print(f"   {k:>2}) {label}")
        try:
            choice = input("\n  Enter an option: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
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
                subprocess.call(["/bin/bash", "--login"])
                continue
            elif choice in ("12", "13"):
                if input("  Are you sure? (y/N) ").lower().startswith("y"):
                    from agent import client as agent
                    agent.call("power", action="reboot" if choice == "12" else "poweroff")
        except Exception as e:  # never drop the operator out of the menu
            print(f"\n  \033[31mError:\033[0m {e}")
        input("\n  Press Enter to continue…")
