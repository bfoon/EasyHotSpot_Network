"""ehs-printd — the print server's job loop (count → cost → decide → release → follow up), every 2 seconds."""
import logging
import signal
import time

from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.db import close_old_connections

log = logging.getLogger("ehs.printd")


class Command(BaseCommand):
    help = "Run the EasyHotSpot print job loop (systemd: ehs-printd)"

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=2.0)
        parser.add_argument("--once", action="store_true", help="one pass, then exit (tests)")

    def handle(self, *args, **opts):
        from apps.core.modules import is_enabled
        from apps.printing.services import pipeline, printers
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *a: stop.update(now=True))
        last_sync = 0.0
        while not stop["now"]:
            close_old_connections()
            try:
                if not is_enabled("printing"):
                    if opts["once"]:
                        self.stdout.write("printing module is off")
                        return
                    time.sleep(15)
                    continue
                res = pipeline.tick()
                if time.monotonic() - last_sync > 30:
                    printers.sync_state()
                    last_sync = time.monotonic()
                try:
                    cache.set("ehs:printd:beat", {"at": time.time(), **(res or {})}, 60)
                except Exception:
                    pass
                if opts["once"]:
                    self.stdout.write(str(res))
                    return
            except Exception:                         # keep printing even if one pass fails
                log.exception("printd pass failed")
                if opts["once"]:
                    raise
            time.sleep(opts["interval"])
