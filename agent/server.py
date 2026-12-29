#!/usr/bin/env python3
"""
ehs-agent — root daemon. Listens on a unix socket (0660 root:ehs) and speaks a
newline-delimited JSON protocol:  {"cmd": "...", "args": {...}}\n  ->  {"ok":..}\n
"""
import faulthandler
import json
import logging
import os
import signal
import socketserver
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.core import Agent  # noqa: E402
from agent.wanmon import WanMonitor  # noqa: E402

SOCKET = os.environ.get("EHS_AGENT_SOCKET", "/run/easyhotspot/agent.sock")
GROUP = os.environ.get("EHS_AGENT_GROUP", "ehs")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ehs.agent")
AGENT = Agent()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for raw in self.rfile:
            raw = raw.strip()
            if not raw:
                continue
            try:
                req = json.loads(raw)
                resp = AGENT.handle(req)
            except json.JSONDecodeError:
                resp = {"ok": False, "error": "bad json"}
            self.wfile.write((json.dumps(resp, default=str) + "\n").encode())
            self.wfile.flush()


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64             # (default 5) a burst of logins and page loads never waits to be let in


def main():
    # systemd's watchdog ends a stuck agent with SIGABRT: every thread's stack then goes to `journalctl -u ehs-agent`
    faulthandler.enable()
    path = Path(SOCKET)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    srv = Server(str(path), Handler)
    try:
        import grp
        os.chown(path, 0, grp.getgrnam(GROUP).gr_gid)
    except (KeyError, PermissionError):
        log.warning("group %s missing; socket left root-only", GROUP)
    os.chmod(path, 0o660)
    AGENT.socket_path = str(path)       # the health watch asks here too: alive is not enough, it must answer
    AGENT.start_saver()                 # state is written in the background, never under the login lock
    try:                                # the root shell's helper and sudoers rule (agent/shell.py) — never fatal
        from agent import shell
        shell.install()
    except Exception as e:
        log.warning("root shell helper not installed: %s", e)
    try:                                # the console draws on the monitor; the Box Pro's front screen (agent/screens.py)
        from agent import screens
        screens.install()
    except Exception as e:
        log.warning("screens not made ready: %s", e)
    from agent.health import Health
    AGENT.health = Health(AGENT)        # the health watch (sleep / freeze / abrupt-end detection, watchdog)
    AGENT.health.start()

    def stop(signum, frame):            # systemd stops us: a restart, or the box shutting down cleanly
        AGENT.health.stopped()
        try:
            AGENT.flush()
        finally:
            os._exit(0)
    signal.signal(signal.SIGTERM, stop)

    # The last configuration back and every paid client re-admitted (AGENT.restore), under the main lock — while
    # the socket already answers.  It used to come first: for its whole length (service restarts, minutes on a slow
    # box) every page and login waited on a socket nobody read, and pages said "agent unreachable: timed out".
    def start():
        AGENT.restore()
        WanMonitor(AGENT).start()
    threading.Thread(target=start, daemon=True, name="restore").start()
    log.info("ehs-agent listening on %s", path)
    srv.serve_forever()


if __name__ == "__main__":
    main()
