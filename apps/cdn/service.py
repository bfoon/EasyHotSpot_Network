"""The CDN service (systemd ehs-cdn): its two listeners (apps/cdn/server.py), the sync every 5 minutes, the port
opened on the internet router, and filling while the line is quiet."""
import logging
import time

from . import core as K
from . import fill as Fill
from . import server

log = logging.getLogger("ehs.cdn")
LOCAL = ("127.0.0.1", 7481)
REACH_EVERY = 6 * 3600
TICK = 20
DISKS_EVERY = 60                    # unplugged or back: noticed within a minute
TIDY_EVERY = 600


class Service:
    def __init__(self, peer_host="0.0.0.0", local=LOCAL):
        self.peer_host, self.local = peer_host, local
        self.peer = self.cust = None
        self.next_sync = self.next_reach = self.next_disks = self.next_tidy = 0.0
        self.port = None

    def listen(self, s):
        if self.cust is None:
            self.cust = server.start(self.local[0], self.local[1], peer=False)
        if self.peer is None or self.port != s.port:
            if self.peer is not None:
                self.peer.shutdown()
                self.peer.server_close()
            self.peer = server.start(self.peer_host, s.port, peer=True, mbps=K.serve_limit_mbps(s))
            self.port = s.port
        else:
            self.peer.bucket.rate = K.serve_limit_mbps(s) * 1e6 / 8

    def tick(self, now=None):
        now = now or time.time()
        s = K.CdnSettings.get()
        self.listen(s)
        if s.enabled and now >= self.next_reach:
            s.reach = K.check_reach(s)
            K.CdnSettings.objects.filter(pk=s.pk).update(reach=s.reach)
            self.next_reach = now + REACH_EVERY
        if s.enabled and now >= self.next_disks:        # unplugged, back, failing?
            from . import disks
            K.pool(s)
            disks.check_all()
            self.next_disks = now + DISKS_EVERY
        if now >= self.next_sync:
            try:
                K.sync(s)
                self.next_sync = now + K.SYNC_EVERY
            except K.CdnError as e:
                log.info("cdn: sync: %s", e)
                self.next_sync = now + 60
            s = K.CdnSettings.get()
        if s.enabled and K.quiet(s):
            done = Fill.fill_some(s, budget_s=240)
            if any(o.state == "ready" for o in done):
                self.next_sync = 0                 # tell TapTap at once: other boxes may fetch from here now
            if now >= self.next_tidy:             # empty disks being removed, popular files to the fast disk
                from . import disks
                did = disks.tidy(budget_s=120)
                for d in did:
                    log.info("cdn: %s", d)
                self.next_tidy = now + (TICK if did else TIDY_EVERY)
                if did:
                    self.next_sync = 0

    def run(self, once=False):
        while True:
            try:
                self.tick()
            except Exception:                      # noqa: BLE001 — the service keeps going
                log.exception("cdn: tick")
            if once:
                return
            time.sleep(TICK)
