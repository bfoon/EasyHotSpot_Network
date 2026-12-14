"""
The terminal's Linux tools and root shell — what the box's TapTap subscription allows (apps/taptap/license.py).

  basic   every `ehs` command (always)
  tools   + Linux tools, run as root by the agent with each tool's own rules (agent/shell.py): ping, traceroute, mtr,
          dig, curl, ip, ss, tcpdump, journalctl, dmesg, top, ps, df, du, lsblk, ethtool, iw, nft, conntrack,
          systemctl, wg … — they look, they never change anything
  root    + a full root shell (`root`), after the admin types their password again; every session recorded in
          /var/log/easyhotspot/shell/ and listed on System › Terminal

The same in the browser terminal (System › Terminal), over SSH (`ehs linux …`, `ehs root`) and on the box's own screen
(the console's Shell opens the root shell on a box that has it).
"""
import os
import subprocess

from agent import client as agent

LEVELS = ("basic", "tools", "root")
NAMES = {"basic": "ehs commands", "tools": "Linux tools", "root": "Root shell"}
ROOTSHELL = "/usr/local/sbin/ehs-rootshell"


class NotIncluded(PermissionError):
    pass


def level():
    try:
        from apps.taptap.license import shell_level
        return shell_level()
    except Exception:
        return "basic"


def allows(want):
    return LEVELS.index(level()) >= LEVELS.index(want)


def need(want):
    if allows(want):
        return
    what = "Linux tools in the terminal" if want == "tools" else "The root shell"
    raise NotIncluded(f"{what} come with a TapTap subscription — System › Modules › More from TapTap "
                      f"(this box has: {NAMES[level()]}).")


def tools():
    from agent.shell import TOOLS
    return [(name, spec[0]) for name, spec in TOOLS.items()]


def run_tool(tool, args, user=""):
    """One Linux tool as root → {rc, output}."""
    need("tools")
    from agent.shell import TOOLS, ToolError, check
    try:
        check(tool, args)                 # the same rules as the agent's: a clear word before the round trip
    except ToolError as e:
        raise ValueError(str(e))
    return agent.call("linux_tool", tool=tool, args=list(args), as_user=user, timeout=TOOLS[tool][6] + 20)


def open_root(user, via):
    """The root shell, in this terminal, until the admin types `exit`. The caller checked the password again."""
    need("root")
    t = agent.call("shell_ticket", user=user, via=via, timeout=20)
    if t.get("dry"):
        return 0
    if not t.get("installed"):
        raise ValueError(f"The root shell is not set up on this box yet ({t.get('error') or 'the agent could not install it'}).")
    return subprocess.call(["sudo", "-n", ROOTSHELL, t["ticket"]])


def sessions():
    try:
        return agent.call("shell_sessions", timeout=10).get("sessions") or []
    except agent.AgentError:
        return []


def session(name):
    return agent.call("shell_session", name=name, timeout=15)


def check_admin_password(username, password):
    """The admin types their password again (and must still be an admin) — True or False."""
    from django.contrib.auth import authenticate

    from apps.core.models import role_of
    u = authenticate(username=username, password=password)
    return u is not None and u.is_active and role_of(u) in ("admin", "superadmin"), u


def via():
    """Where the root shell is opened from: the box's own screen, or SSH."""
    try:
        import pwd
        return "console" if pwd.getpwuid(os.getuid()).pw_name == "ehsconsole" else "ssh"
    except (KeyError, ImportError):
        return "ssh"
