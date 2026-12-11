"""ehs-nvr: the CCTV service.  Starts the streaming engine and one worker per camera, follows every change made on
the web pages within a few seconds (no restart needed), keeps the disks from filling, and stops everything cleanly
when the module is turned off or the box shuts down."""
import concurrent.futures
import logging
import signal
import threading
import time

from django.core.cache import cache
from django.db import close_old_connections
from django.db.models import Max

from .engine import Engine
from .worker import CameraWorker

log = logging.getLogger("ehs.cctv")


class Supervisor:
    def __init__(self):
        self.workers = {}
        self.sigs = {}
        self.engine = Engine()
        self.engine_ok = False
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="cctv-pool")
        self.stopping = threading.Event()
        self.need_room = False
        self._clf, self._clf_key = None, None
        self._last_room = 0.0

    def classifier(self, cfg):
        key = (cfg.detector, cfg.min_confidence)
        if self._clf_key != key:
            from .objects import Classifier
            self._clf, self._clf_key = Classifier(cfg.detector, cfg.min_confidence), key
            log.info("object naming: %s", self._clf.name)
        return self._clf if (self._clf.net is not None or self._clf.hog is not None) else None

    def run(self):
        try:
            signal.signal(signal.SIGTERM, lambda *a: self.stopping.set())
            signal.signal(signal.SIGINT, lambda *a: self.stopping.set())
        except ValueError:                     # not the main thread (tests, an embedding process)
            pass
        log.info("ehs-nvr started")
        while not self.stopping.is_set():
            try:
                close_old_connections()
                self.tick()
            except Exception:
                log.exception("supervisor")
            self.stopping.wait(3)
        self.shutdown()

    def tick(self):
        from apps.core.modules import is_enabled

        from .. import storage
        from ..models import Camera, CctvSettings, Zone
        if not is_enabled("cctv"):
            if self.workers or self.engine.running():
                log.info("CCTV module is off: stopping the cameras")
                self.stop_all()
            cache.set("cctv:nvr", {"at": time.time(), "module": False}, 60)
            return
        cfg = CctvSettings.get()
        cams = list(Camera.objects.filter(enabled=True).select_related("storage"))
        zone_stamp = dict(Zone.objects.values("camera_id").annotate(m=Max("updated")).values_list("camera_id", "m"))
        want_engine = cfg.engine in ("auto", "go2rtc") and self.engine.available
        if want_engine:
            ok = self.engine.apply(cams, cfg.webrtc)
            self.engine.check()
            ok = ok and self.engine.healthy()
        else:
            if self.engine.running():
                self.engine.stop()
            ok = False
        engine_changed = ok != self.engine_ok
        self.engine_ok = ok
        seen = set()
        for cam in cams:
            seen.add(cam.pk)
            st = storage.for_camera(cam)
            sig = (cam.updated, zone_stamp.get(cam.pk), cfg.updated, ok, st.pk, st.status)
            w = self.workers.get(cam.pk)
            zones = list(Zone.objects.filter(camera=cam))
            if w is None or not w.is_alive():
                w = CameraWorker(self, cam, zones, cfg, ok)
                self.workers[cam.pk] = w
                w.start()
            elif sig != self.sigs.get(cam.pk) or engine_changed:
                w.configure(cam, zones, cfg, ok)
            self.sigs[cam.pk] = sig
        for pk in [k for k in self.workers if k not in seen]:
            self.workers.pop(pk).stop()
            self.sigs.pop(pk, None)
            Camera.objects.filter(pk=pk).update(status="disabled", status_note="")
        Camera.objects.filter(enabled=False).exclude(status="disabled").update(status="disabled", status_note="")
        now = time.monotonic()
        if self.need_room or now - self._last_room > 60:
            self._last_room, self.need_room = now, False
            if any(storage.bytes_to_free(s) > 0 for s in {storage.for_camera(c) for c in cams}):
                self.pool.submit(_room)
        cache.set("cctv:nvr", {"at": time.time(), "module": True, "cameras": len(self.workers),
                               "engine": {"available": self.engine.available, "running": ok,
                                          "path": self.engine.bin or "", "webrtc": cfg.webrtc}}, 60)

    def stop_all(self):
        for w in self.workers.values():
            w.stop()
        for w in self.workers.values():
            w.join(6)
        self.workers.clear()
        self.sigs.clear()
        self.engine.stop()
        self.engine_ok = False

    def shutdown(self):
        log.info("ehs-nvr stopping")
        self.stop_all()
        self.pool.shutdown(wait=False, cancel_futures=True)


def _room():
    from .. import storage
    try:
        n = storage.retention()
        if n["full"]:
            log.info("made room: %s segments overwritten", n["full"])
    finally:
        close_old_connections()
