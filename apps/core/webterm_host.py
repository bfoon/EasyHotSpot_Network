"""One web-terminal session: `ehs shell` in a real pseudo-terminal, kept by a small process of its own so any web
worker can serve the browser (they talk through files in the session folder):

  out      everything the terminal printed (the browser reads it from an offset)
  in       a FIFO: keystrokes from the browser
  ctl      a FIFO: {"cols":…, "rows":…} resizes, {"stop":1}
  seen     touched by every read — no reader for READER_GONE seconds = the tab was closed: the session ends
  pid      this process;   exit   the shell's exit status once it is gone

Run: python -m apps.core.webterm_host SESSION_DIR USERNAME
"""
import fcntl
import json
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

IDLE = 20 * 60              # no keystroke for 20 minutes: closed
READER_GONE = 3 * 60        # nobody reading for 3 minutes: the tab is gone
MAX_OUT = 16 * 1024 * 1024


def _winsize(fd, cols, rows):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(5, rows), max(20, cols), 0, 0))


def main(d, user):
    meta = json.load(open(os.path.join(d, "meta.json")))
    with open(os.path.join(d, "pid"), "w") as f:
        f.write(str(os.getpid()))
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.dirname(base)                                  # the project folder (manage.py)
    idle, gone = max(IDLE, int(meta.get("keep") or 0)), max(READER_GONE, int(meta.get("keep") or 0))
    env = dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor", LANG="C.UTF-8",
               EHS_TERM_SESSION=os.path.basename(d), PYTHONUNBUFFERED="1")
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(base)
        argv = meta.get("cmd") or [sys.executable, "manage.py", "ehs", "shell", "--web-user", user]
        os.execvpe(argv[0], argv, env)
    _winsize(fd, int(meta.get("cols", 100)), int(meta.get("rows", 30)))
    os.kill(pid, signal.SIGWINCH)
    fin = os.open(os.path.join(d, "in"), os.O_RDONLY | os.O_NONBLOCK)
    keep_in = os.open(os.path.join(d, "in"), os.O_WRONLY | os.O_NONBLOCK)      # never EOF while we live
    fctl = os.open(os.path.join(d, "ctl"), os.O_RDONLY | os.O_NONBLOCK)
    keep_ctl = os.open(os.path.join(d, "ctl"), os.O_WRONLY | os.O_NONBLOCK)
    out = open(os.path.join(d, "out"), "ab", buffering=0)
    seen = os.path.join(d, "seen")
    last_key, written, buf = time.time(), 0, b""
    status = None

    def note(text):
        out.write(f"\r\n\x1b[2m[{text}]\x1b[0m\r\n".encode())

    try:
        while True:
            r, _, _ = select.select([fd, fin, fctl], [], [], 1.0)
            if fd in r:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    break
                if written >= MAX_OUT:              # a server's log for days: start the file again, never fall silent
                    out.truncate(0)
                    written = 0
                    note("what came before is no longer kept")
                out.write(data)
                written += len(data)
            if fin in r:
                data = os.read(fin, 65536)
                if data:
                    os.write(fd, data)
                    last_key = time.time()
            if fctl in r:
                buf += os.read(fctl, 4096)
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        c = json.loads(line)
                    except ValueError:
                        continue
                    if c.get("stop"):
                        note("closed")
                        raise SystemExit
                    if c.get("cols"):
                        _winsize(fd, int(c["cols"]), int(c["rows"]))
                        os.kill(pid, signal.SIGWINCH)
            now = time.time()
            if now - last_key > idle:
                note(f"closed after {idle // 60} idle minutes")
                break
            try:
                if now - os.path.getmtime(seen) > gone:
                    break
            except OSError:
                pass
    except SystemExit:
        pass
    finally:
        try:
            os.kill(pid, signal.SIGHUP)
            time.sleep(0.3)
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            _, st = os.waitpid(pid, 0)
            status = os.waitstatus_to_exitcode(st)
        except ChildProcessError:
            pass
        with open(os.path.join(d, "exit"), "w") as f:
            f.write(str(status if status is not None else 0))
        for x in (fin, keep_in, fctl, keep_ctl):
            os.close(x)
        out.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
