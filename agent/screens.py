"""The box's screens, made ready each time the agent starts (so an update brings them to boxes that exist already):

* the console user may draw on the monitor (group video), else it shows letters;
* the udev rules of the Box Pro's front screen: it starts by itself when such a screen is in the box;
* the text console stays off that front screen when the box has another one (packaging/ehs-screen-console.py).
"""
import grp
import logging
import os
import pwd
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger("ehs.screens")
HERE = Path(__file__).resolve().parent.parent
RULES, USER = "71-ehs-screen.rules", "ehsconsole"


def _run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60).returncode == 0


def bar(root="/sys/class/graphics"):
    """True when a 400 x 1280 screen is in the box."""
    for p in Path(root).glob("fb[0-9]*/virtual_size"):
        try:
            if set(p.read_text().strip().split(",")) == {"400", "1280"}:
                return True
        except OSError:
            continue
    return False


def allow(user=USER, run=_run):
    """Puts the console user in group video. True when it was not there before."""
    try:
        pwd.getpwnam(user)
        if user in grp.getgrnam("video").gr_mem:
            return False
    except KeyError:                           # no console user on this box, or no such group
        return False
    return run("usermod", "-a", "-G", "video", user)


def rules(src=None, to=f"/etc/udev/rules.d/{RULES}", run=_run):
    src = Path(src or HERE / "packaging" / "udev" / RULES)
    if not src.exists() or not os.path.isdir(os.path.dirname(to)):
        return False
    if os.path.exists(to) and Path(to).read_bytes() == src.read_bytes():
        return False
    shutil.copyfile(src, to + ".new")
    os.chmod(to + ".new", 0o644)
    os.replace(to + ".new", to)
    run("udevadm", "control", "--reload-rules")
    run("udevadm", "trigger", "--action=change", "--subsystem-match=input")
    return True


def install(run=_run, root="/sys/class/graphics"):
    new = allow(run=run)
    rules(run=run)
    if bar(root):
        run("systemctl", "start", "--no-block", "ehs-screen.service")
    if new:                                    # a login keeps the groups it began with: the console begins again
        run("systemctl", "try-restart", "--no-block", "getty@tty1.service")
        log.info("the console may draw on the monitor now")
    return new
