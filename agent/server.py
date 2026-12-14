#!/usr/bin/env python3
"""
ehs-agent — root daemon. Listens on a unix socket (0660 root:ehs) and speaks a
newline-delimited JSON protocol:  {"cmd": "...", "args": {...}}\n  ->  {"ok":..}\n
"""
import json
import logging
import os
import signal
import socketserver
import sys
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


def main():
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
    AGENT.start_saver()                 # state is written in the background, never under the login lock
    try:                                # the root shell's helper and sudoers rule (agent/shell.py) — never fatal
        from agent import shell
        shell.install()
    except Exception as e:
        log.warning("root shell helper not installed: %s", e)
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
    # Re-apply last known config at boot, then re-admit every paid client:
    # a reboot or power cut never kicks customers whose time is not finished.
    if AGENT.state.get("last_bundle"):
        try:
            AGENT._apply_bundle(AGENT.state["last_bundle"])
            log.info("restored last configuration and %d clients", len(AGENT.state["clients"]))
        except Exception:
            log.exception("restore at boot failed")
    WanMonitor(AGENT).start()
    log.info("ehs-agent listening on %s", path)
    srv.serve_forever()


if __name__ == "__main__":
    main()
