import logging
import threading
import time

from django.core.management.base import BaseCommand

from apps.taptap.ros.server import serve

log = logging.getLogger("ehs.taptap")
BEAT = 20


def heartbeat_lane():
    """TapTap Link check-ins from this always-running service, every 20 s — never waiting behind other work in the
    task queue (a busy queue left the box silent long enough for TapTap to call it offline). The queue's own
    check-in stays as a spare; the two never run at once (link.poll's lock)."""
    from django.db import connection

    from django.core.cache import cache

    from apps.taptap import link
    from apps.taptap.tasks import _here
    link.RUNNER_HERE = True                             # big replies run in this process, behind the check-ins
    while True:
        try:
            cache.set(link.LANE_KEY, 1, BEAT * 3)
            if _here():
                link.poll()
        except Exception:                               # noqa: BLE001 — the next beat tries again
            log.exception("TapTap Link check-in")
        finally:
            connection.close()
        time.sleep(BEAT)


class Command(BaseCommand):
    help = "Run the RouterOS-compatible API (TCP 8728) used by TapTap Network, and the TapTap Link check-ins."

    def add_arguments(self, p):
        p.add_argument("--host", default="0.0.0.0")
        p.add_argument("--port", type=int, default=8728)
        p.add_argument("--no-heartbeat", action="store_true")

    def handle(self, *a, **o):
        if not o["no_heartbeat"]:
            threading.Thread(target=heartbeat_lane, name="taptap-heartbeat", daemon=True).start()
        srv = serve(o["host"], o["port"])
        self.stdout.write(f"ehs-rosapi listening on {o['host']}:{o['port']} (TapTap Link check-ins every {BEAT} s)")
        srv.serve_forever()
