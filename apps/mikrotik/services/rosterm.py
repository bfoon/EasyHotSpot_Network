"""The MikroTik's own terminal, in the browser: RouterOS's console over SSH, bridged to the box's web terminal.

The page (MikroTik › Terminal) starts a web-terminal session (apps/core/webterm) whose program is
`manage.py ehs_rosterm ROUTER --user NAME`: this module. It opens an interactive SSH shell on the router with a real
pseudo-terminal of the same size, and passes keystrokes and screen output straight through, so everything WinBox's
terminal does works the same: Tab completion, ? and F1 help, colours, the command history, Ctrl+X safe mode,
/system/resource/monitor, /tool/torch…

While it is open, the box knows who is typing: changes recorded by the version watch are put under that person's
name (not "the box"), and when the terminal closes, what changed is recorded as a version at once.
"""
import contextlib
import fcntl
import os
import select
import signal
import struct
import sys
import termios
import time
import tty

from django.core.cache import cache

KEY = "mt:terminal:{}"


def _size(fd):
    with contextlib.suppress(OSError):
        rows, cols, _x, _y = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
        if cols and rows:
            return cols, rows
    return 100, 30


def who(mt):
    """Who has a terminal open on this router now (or closed it in the last five minutes)."""
    return cache.get(KEY.format(mt.pk)) or ""


def connect(mt, timeout=15):
    import paramiko
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(mt.host, port=mt.ssh_port or 22, username=mt.username, password=mt.password, timeout=timeout,
                banner_timeout=timeout, auth_timeout=timeout, allow_agent=False, look_for_keys=False)
    return cli


def run(mt, user, stdin=0, stdout=1, client=None):
    """Bridge stdin/stdout (the web terminal's pty) and an SSH shell on the router. Returns an exit status."""
    def out(text):
        os.write(stdout, text.encode() if isinstance(text, str) else text)

    import logging
    logging.getLogger("paramiko").setLevel(logging.WARNING)          # its "Connected…" lines would land on the screen
    out(f"\x1b[2mConnecting to {mt.name} ({mt.host}:{mt.ssh_port}) as {mt.username} over SSH…\x1b[0m\r\n")
    try:
        cli = client or connect(mt)
    except Exception as e:                                   # noqa: BLE001
        msg = str(e) or type(e).__name__
        hint = ("switch on IP › Services › ssh on the router" if "refused" in msg.lower() or "Unable to connect" in msg
                else "the router refused the box's user name or password" if "uthentication" in msg else msg[:160])
        out(f"\x1b[31mCannot open {mt.name}'s terminal: {hint}.\x1b[0m\r\n")
        return 1
    cols, rows = _size(stdin)
    chan = cli.get_transport().open_session()
    chan.get_pty(term="xterm-256color", width=cols, height=rows)
    chan.invoke_shell()
    out(f"\x1b[2mThis is {mt.name}'s own console, as in WinBox › New Terminal. Ctrl+X: safe mode · Ctrl+D or /quit: "
        f"leave. What you change becomes a version under your name.\x1b[0m\r\n")
    cache.set(KEY.format(mt.pk), user, 300)
    resized = {"now": False}
    old = None
    if os.isatty(stdin):
        old = termios.tcgetattr(stdin)
        tty.setraw(stdin)
    prev = signal.signal(signal.SIGWINCH, lambda *_: resized.update(now=True)) if os.isatty(stdin) else None
    marked = time.time()
    try:
        while True:
            if resized["now"]:
                resized["now"] = False
                with contextlib.suppress(Exception):
                    chan.resize_pty(*_size(stdin))
            try:
                r, _w, _x = select.select([stdin, chan], [], [], 1.0)
            except InterruptedError:
                continue
            if chan in r or chan.recv_ready():
                data = chan.recv(65536)
                if not data:
                    break
                out(data)
            if stdin in r:
                data = os.read(stdin, 4096)
                if not data:
                    break
                chan.sendall(data)
            if chan.exit_status_ready() and not chan.recv_ready():
                break
            if time.time() - marked > 60:
                cache.set(KEY.format(mt.pk), user, 300)
                marked = time.time()
    finally:
        if old is not None:
            with contextlib.suppress(Exception):
                termios.tcsetattr(stdin, termios.TCSADRAIN, old)
        if prev is not None:
            signal.signal(signal.SIGWINCH, prev)
        with contextlib.suppress(Exception):
            chan.close()
        with contextlib.suppress(Exception):
            cli.close()
    out(f"\r\n\x1b[2m[left {mt.name}]\x1b[0m\r\n")
    cache.set(KEY.format(mt.pk), user, 300)                  # the version watch still knows who it was, a while
    if mt.versions_on:
        out("\x1b[2mRecording what changed…\x1b[0m")
        try:
            from . import versions
            res = versions.capture(mt, reason=f"Changed in the box's terminal by {user}", by=user)
            out(f"\r\x1b[2mRecorded as version {res['sha'][:8]}.\x1b[0m\x1b[K\r\n" if res.get("sha")
                else "\r\x1b[2mNothing changed in the configuration.\x1b[0m\x1b[K\r\n" if not res.get("busy")
                else "\r\x1b[2mThe version watch records it in a minute.\x1b[0m\x1b[K\r\n")
        except Exception as e:                                # noqa: BLE001
            out(f"\r\x1b[2mThe version watch records it later ({str(e)[:80]}).\x1b[0m\x1b[K\r\n")
    return 0


def main(router, user):
    from ..models import MikroTik
    mt = MikroTik.objects.filter(pk=router).first() if len(router) == 36 else None
    mt = mt or MikroTik.objects.filter(name__iexact=router).first()
    if not mt:
        sys.stdout.write(f"No MikroTik {router!r}.\n")
        return 1
    return run(mt, user or "terminal")
