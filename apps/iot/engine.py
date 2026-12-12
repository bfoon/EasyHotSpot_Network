"""ehs-iot: keeps one connection per gateway (MQTT, Hikvision, Dahua, Shelly, Tuya, Modbus), restarts a gateway when
its settings change, and runs the automations that waited ("wait 2 minutes", "door open for 60 s") the moment
they are due.  Push gateways (ZKTeco, webhooks) come through the web server and need nothing here."""
import logging
import signal
import time

from django.core.cache import cache
from django.db import close_old_connections

from .gateways import worker_for

log = logging.getLogger("ehs.iot")
LISTEN = ("mqtt", "hikvision", "dahua", "shelly", "tuya", "modbus", "zklan")


class Engine:
    def __init__(self):
        self.workers = {}
        self.running = True

    def stop(self, *a):
        self.running = False

    def supervise(self):
        from apps.core.modules import is_enabled

        from .models import Gateway
        wanted = {}
        if is_enabled("iot"):
            wanted = {g.pk: g for g in Gateway.objects.filter(enabled=True, kind__in=LISTEN)}
        for gid, w in list(self.workers.items()):
            g = wanted.get(gid)
            if g is None or g.updated != w.version or not w.is_alive():
                w.stop()
                del self.workers[gid]
                if g is None:
                    Gateway.objects.filter(pk=gid, enabled=False).update(status="off", status_note="")
        for gid, g in wanted.items():
            if gid not in self.workers:
                w = worker_for(g)
                if w:
                    w.start()
                    self.workers[gid] = w
                    log.info("gateway %s (%s) started", g.name, g.kind)

    def run(self):
        from .services import rules
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        log.info("ehs-iot started")
        last_sup = 0
        while self.running:
            try:
                if time.time() - last_sup > 5:
                    last_sup = time.time()
                    self.supervise()
                    cache.set("iot:engine", {"at": time.time(), "gateways": len(self.workers)}, 120)
                rules.run_due()
            except Exception:
                log.exception("ehs-iot loop")
            finally:
                close_old_connections()
            time.sleep(1)
        for w in self.workers.values():
            w.stop()
        log.info("ehs-iot stopped")
