"""One camera, run by ehs-nvr: its recorder (ffmpeg → MP4 segments), its analyser (ffmpeg → small frames → numpy),
the events they make, which segments are kept, and the camera's health.

Threads per camera: this loop (twice a second), the recorder's segment list, the analyser's frames, and — for
sound detection — the analyser's audio.  Pictures for events are fetched in a shared pool so a slow camera never
holds up the frames."""
import collections
import datetime
import io
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from .. import integrity, storage
from . import engine as eng
from . import ffmpeg as ff
from .motion import Analyzer, SoundMeter

log = logging.getLogger("ehs.cctv")
IMPORTANT = {"person", "vehicle", "animal", "line", "loiter", "zone", "tamper", "sound", "manual", "bookmark"}
OFFLINE_AFTER = 30


def live_dir():
    d = Path(settings.DATA_DIR) / "cctv" / "live"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Proc:
    """A child ffmpeg, restarted with growing pauses when it stops."""

    def __init__(self, name):
        self.name, self.p, self.backoff, self.next_try, self.started, self.err = name, None, 2, 0.0, 0.0, ""
        self.tail = collections.deque(maxlen=6)

    def alive(self):
        return self.p is not None and self.p.poll() is None

    def start(self, cmd, **kw):
        self.p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True, **kw)
        self.started = time.monotonic()
        threading.Thread(target=self._drain, args=(self.p,), daemon=True, name=f"{self.name}-err").start()

    def _drain(self, p):
        for line in iter(p.stderr.readline, b""):
            s = line.decode(errors="replace").strip()
            if s:
                self.tail.append(s[:300])

    def stopped(self):
        """Called when the process ended: when to try again."""
        rc = self.p.poll() if self.p else None
        self.err = (self.tail[-1] if self.tail else f"stopped ({rc})")[:200]
        ran = time.monotonic() - self.started
        self.backoff = 2 if ran > 60 else min(60, self.backoff * 2)
        self.next_try = time.monotonic() + self.backoff
        self.p = None

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(4)
            except subprocess.TimeoutExpired:
                self.p.kill()
        self.p = None


class CameraWorker(threading.Thread):
    def __init__(self, sup, cam, zones, cfg, engine_ok):
        super().__init__(daemon=True, name=f"cam-{cam.slug}")
        self.sup = sup
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.rec, self.det = Proc(f"rec-{cam.slug}"), Proc(f"det-{cam.slug}")
        self.segments = collections.deque()
        self.pending = []
        self.windows = []                                    # [start, end or None, important]
        self.motion_log = collections.deque(maxlen=4000)     # (wall time, level)
        self.track_events = {}                               # track id → Event id
        self.motion_ev, self.motion_quiet = None, 0.0
        self.last_frame, self.last_frame_at, self.last_seg_at, self.frames = None, 0.0, 0.0, 0
        self.fps_mark = (time.monotonic(), 0)
        self.status, self.status_since, self.reported = "starting", time.monotonic(), None
        self.info = {}
        self.analyzer = None
        self.configure(cam, zones, cfg, engine_ok)

    # ------------------------------------------------------------------ configuration
    def configure(self, cam, zones, cfg, engine_ok):
        with self.lock:
            old = getattr(self, "proc_sig", None)
            self.cam, self.cfg, self.engine_ok = cam, cfg, engine_ok
            self.zones = [{"id": str(z.pk), "kind": z.kind, "points": z.points, "objects": z.only or [],
                           "direction": z.direction, "loiter_seconds": z.loiter_seconds, "enabled": z.enabled,
                           "alarm": z.alarm, "name": z.name} for z in zones]
            self.storage = storage.for_camera(cam)
            privacy = [z for z in self.zones if z["kind"] == "privacy" and z["enabled"]]
            self.burn = _boxes(privacy) if cfg.privacy_burn and privacy else None
            self.proc_sig = (cam.main_url, cam.sub_url, cam.record_mode, cam.record_audio, cam.detect, cam.detect_sound,
                             engine_ok, str(self.storage.pk), cfg.segment_seconds, cfg.detect_fps, cfg.detect_width,
                             tuple(map(tuple, self.burn or [])))
            if self.analyzer is not None:
                self.analyzer.set_zones(self.zones)
                self.analyzer.sens, self.analyzer.min_area = cam.sensitivity, max(0.0005, cam.min_area)
                self.analyzer.want = set(cam.look_for or [])
            if old is not None and old != self.proc_sig:
                self.rec.stop()
                self.det.stop()
                self.rec.next_try = self.det.next_try = 0
                self.analyzer = None

    # ------------------------------------------------------------------ main loop
    def run(self):
        while not self.stop_flag.is_set():
            try:
                close_old_connections()
                self.tick()
            except Exception:
                log.exception("camera %s: loop error", self.cam.slug)
            self.stop_flag.wait(0.5)
        self.rec.stop()
        self.det.stop()
        self._flush_segments(final=True)
        close_old_connections()

    def stop(self):
        self.stop_flag.set()

    def urls(self):
        cam = self.cam
        if self.engine_ok and cam.main_url:
            return eng.Engine.restream(cam), eng.Engine.restream(cam, sub=True)
        return cam.main_url, cam.sub_url or cam.main_url

    def tick(self):
        cam, now = self.cam, time.monotonic()
        rec_url, det_url = self.urls()
        if not self.info.get("probed") and rec_url and now >= getattr(self, "next_probe", 0):
            self.info = {"main": ff.probe(rec_url), "sub": ff.probe(det_url) if det_url != rec_url else None,
                         "probed": True}
            self.info["sub"] = self.info["sub"] or self.info["main"]
            if "error" not in self.info["main"]:
                info = dict(cam.info or {}, codec=self.info["main"].get("codec"), width=self.info["main"].get("width"),
                            height=self.info["main"].get("height"), fps=self.info["main"].get("fps"),
                            audio=self.info["main"].get("audio", ""))
                type(cam).objects.filter(pk=cam.pk).update(info=info)
                cam.info = info
            else:
                self.info["probed"] = False
                self.rec.err = self.info["main"]["error"]
                self.next_probe = time.monotonic() + self.rec.backoff
                self.rec.backoff = min(60, self.rec.backoff * 2)
        wants_rec = cam.record_mode != "off" and bool(rec_url) and self.storage.status in ("ok", "full")
        wants_det = cam.detect and bool(det_url) and not (det_url.startswith("/dev/") and not self.engine_ok)
        if wants_rec and not self.rec.alive():
            if self.rec.p is not None:
                self.rec.stopped()
            elif now >= self.rec.next_try and self.info.get("probed"):
                self._start_recorder(rec_url)
        elif not wants_rec and self.rec.alive():
            self.rec.stop()
        if wants_det and not self.det.alive():
            if self.det.p is not None:
                self.det.stopped()
            elif now >= self.det.next_try and self.info.get("probed"):
                self._start_analyser(det_url)
        elif not wants_det and self.det.alive():
            self.det.stop()
        self._flush_segments()
        self._close_motion_if_quiet()
        self._health(wants_rec, wants_det)
        cmd = cache.get(f"cctv:cmd:{cam.slug}")
        if cmd:
            cache.delete(f"cctv:cmd:{cam.slug}")
            if cmd == "restart":
                self.rec.stop()
                self.det.stop()
                self.info = {}
                self.rec.next_try = self.det.next_try = 0

    # ------------------------------------------------------------------ recorder
    def _start_recorder(self, url):
        tmp = storage.tmp_dir(self.storage, self.cam)
        for stale in tmp.glob("*.mp4"):               # left by a crash: index what is complete
            self.segments.append((stale.name, None, None))
        m = self.info.get("main") or {}
        cmd = ff.recorder(url, tmp, self.cfg.segment_seconds, audio=self.cam.record_audio,
                          audio_codec=m.get("audio", ""), video_codec=m.get("codec", ""), burn_boxes=self.burn)
        self.rec.start(cmd, stdout=subprocess.PIPE, cwd=str(tmp))
        threading.Thread(target=self._read_segments, args=(self.rec.p,), daemon=True,
                         name=f"rec-{self.cam.slug}-list").start()

    def _read_segments(self, p):
        for line in iter(p.stdout.readline, b""):
            parts = line.decode(errors="replace").strip().split(",")
            if len(parts) >= 3:
                try:
                    self.segments.append((os.path.basename(parts[0]), float(parts[1]), float(parts[2])))
                except ValueError:
                    pass

    def _flush_segments(self, final=False):
        while self.segments:
            name, s, e = self.segments.popleft()
            try:
                self._index(name, s, e)
            except Exception:
                log.exception("camera %s: segment %s", self.cam.slug, name)
        keep_until = time.time() - (self.cfg.post_seconds + 3)
        for seg in list(self.pending):
            decision = self._decide(seg["start"], seg["end"])
            if decision is True or (decision is False and (seg["end"] < keep_until or final)):
                self.pending.remove(seg)
                if decision:
                    self._store(seg)
                else:
                    try:
                        seg["path"].unlink(missing_ok=True)
                    except OSError:
                        pass

    def _index(self, name, rel_start, rel_end):
        path = storage.tmp_dir(self.storage, self.cam) / name
        if not path.exists() or path.stat().st_size < 1024:
            path.unlink(missing_ok=True)
            return
        try:
            start_ts = float(name.split(".")[0])
        except ValueError:
            start_ts = path.stat().st_mtime - self.cfg.segment_seconds
        if rel_start is not None and rel_end is not None and rel_end > rel_start:
            dur = rel_end - rel_start
        else:
            dur = max(1.0, min(self.cfg.segment_seconds * 1.5, path.stat().st_mtime - start_ts))
        self.last_seg_at = time.monotonic()
        self.pending.append({"path": path, "start": start_ts, "end": start_ts + dur})

    def _decide(self, start, end):
        """True keep, False drop, None not yet known (an event may still come)."""
        mode = self.cam.record_mode
        if mode == "continuous":
            return True
        if mode == "schedule" and _in_hours(self.cam.record_hours, start, end):
            return True
        pre, post = self.cfg.pre_seconds, self.cfg.post_seconds
        for w in list(self.windows):
            ws, we, important = w[0], w[1], w[2]
            if mode == "events" and not important:
                continue
            if ws - pre <= end and (we is None or we + post >= start):
                return True
        return False if mode != "off" else False

    def _store(self, seg):
        from ..models import Event, Recording
        cam, st = self.cam, self.storage
        start = datetime.datetime.fromtimestamp(seg["start"], tz=datetime.timezone.utc)
        end = datetime.datetime.fromtimestamp(seg["end"], tz=datetime.timezone.utc)
        rel = storage.rec_rel(cam, start)
        dest = st.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(seg["path"]), dest)
        size = dest.stat().st_size
        levels = [lv for ts, lv in self.motion_log if seg["start"] <= ts <= seg["end"]]
        m = self.info.get("main") or {}
        r = Recording(camera=cam, storage=st, start=start, end=end, size=size, path=rel, codec=m.get("codec", "")[:12],
                      width=m.get("width") or 0, height=m.get("height") or 0,
                      has_audio=bool(cam.record_audio and m.get("audio")), motion=round(max(levels or [0]), 4),
                      events=Event.objects.filter(camera=cam, start__lt=end).filter(
                          models_q_end(start)).exclude(kind__in=("online", "offline")).count(),
                      sha256=integrity.file_sha256(dest))
        integrity.seal(r)
        r.save()
        if st.status == "full" or storage.bytes_to_free(st) > 0:
            self.sup.need_room = True

    # ------------------------------------------------------------------ analyser
    def _start_analyser(self, url):
        s = self.info.get("sub") or {}
        W = int(self.cfg.detect_width or 480)
        w, h = s.get("width") or 16, s.get("height") or 9
        H = max(90, int(round(W * h / w / 2)) * 2)
        sound = self.cam.detect_sound and bool(s.get("audio"))
        if self.analyzer is None or (self.analyzer.W, self.analyzer.H) != (W, H):
            clf = self.sup.classifier(self.cfg)
            self.analyzer = Analyzer(W, H, self.zones, self.cam.sensitivity, self.cam.min_area, self.cam.look_for,
                                     classifier=clf, min_conf=self.cfg.min_confidence, fps=self.cfg.detect_fps)
        rfd = wfd = None
        kw = {"stdout": subprocess.PIPE, "bufsize": 0}
        if sound:
            rfd, wfd = os.pipe()                           # ffmpeg writes the sound to "pipe:<fd>"
            kw["pass_fds"] = (wfd,)
        cmd = ff.analyser(url, W, H, fps=self.cfg.detect_fps, sound_fd=wfd)
        self.det.start(cmd, **kw)
        if wfd is not None:
            os.close(wfd)
            self.sound = SoundMeter(self.cam.sound_db)
            threading.Thread(target=self._read_audio, args=(rfd,), daemon=True, name=f"det-{self.cam.slug}-audio").start()
        threading.Thread(target=self._read_frames, args=(self.det.p, W, H), daemon=True,
                         name=f"det-{self.cam.slug}-frames").start()

    def _read_frames(self, p, W, H):
        import numpy as np
        n = W * H * 3
        last_live = 0.0
        while True:
            buf = _read_exact(p.stdout, n)
            if buf is None:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 3)
            now = time.monotonic()
            an = self.analyzer
            if an is None:
                continue
            self.last_frame, self.last_frame_at = frame, now
            self.frames += 1
            try:
                res = an.feed(frame, now)
                self.motion_log.append((time.time(), res["motion"]))
                self._on_result(res, frame)
            except Exception:
                log.exception("camera %s: analysis", self.cam.slug)
            if now - last_live >= 1.0:
                last_live = now
                cache.set(f"cctv:live:{self.cam.slug}:m", {"motion": round(an.motion, 3), "tracks": len(an.tracks),
                                                            "boxes": [t.box for t in an.tracks.values()][:8]}, 10)
                if not self.engine_ok:
                    _write_live_jpeg(self.cam.slug, frame)
        close_old_connections()

    def _read_audio(self, fd):
        with os.fdopen(fd, "rb", buffering=0) as f:
            while True:
                data = f.read(4000)
                if not data:
                    break
                ev = self.sound.feed(data)
                if ev:
                    self._event(ev, self.last_frame)
        close_old_connections()

    # ------------------------------------------------------------------ events
    def _on_result(self, res, frame):
        now = time.time()
        if res["motion"] > 0 and not res["global"]:
            self.motion_quiet = now
            if self.motion_ev is None:
                self.motion_ev = self._event({"kind": "motion", "score": res["motion"],
                                              "box": _union([b["box"] for b in res["blobs"]])}, frame)
            elif res["motion"] > (self.motion_ev.get("score") or 0):
                self.motion_ev["score"] = res["motion"]
        for ev in res["events"]:
            ev_id = self._event(ev, frame)
            if ev.get("track") and ev["kind"] in ("person", "vehicle", "animal") and ev_id:
                self.track_events[ev["track"]] = ev_id
        for tr in res["ended"]:
            eid = self.track_events.pop(tr.id, None)
            if eid:
                self._end_track_event(eid, tr)

    def _close_motion_if_quiet(self):
        if self.motion_ev and time.time() - self.motion_quiet > max(2, self.cfg.post_seconds):
            from ..models import Event
            m, self.motion_ev = self.motion_ev, None
            end = timezone.now()
            Event.objects.filter(pk=m["id"]).update(end=end, score=round(m.get("score") or 0, 3))
            for w in self.windows:
                if w[3] == m["id"]:
                    w[1] = time.time()

    def _event(self, ev, frame):
        from ..models import Event, Zone
        from ..services import alarms
        cam = self.cam
        kind = ev["kind"]
        zone = None
        if ev.get("zone"):
            zone = Zone.objects.filter(pk=ev["zone"]).first()
        attrs = dict(ev.get("attrs") or {})
        if ev.get("box"):
            attrs["box"] = [round(float(v), 4) for v in ev["box"]]
        if ev.get("guess"):
            attrs["guess"] = True
        label = ev.get("label") or _label(kind, attrs, zone)
        e = Event(camera=cam, kind=kind, zone=zone, score=round(float(ev.get("score") or 0), 3), label=label[:200],
                  attrs=attrs, storage=self.storage, end=timezone.now() if kind not in ("motion", "person", "vehicle",
                                                                                         "animal") else None)
        e.armed = cam.armed()
        e.index_text()
        e.save()
        important = kind in IMPORTANT
        self.windows.append([time.time(), None if e.end is None else time.time(), important, str(e.pk)])
        cut = time.time() - 1800
        self.windows = [w for w in self.windows if w[1] is None or w[1] > cut]
        if frame is not None:
            self.sup.pool.submit(_save_pictures, str(e.pk), frame.copy(), attrs.get("box"), self.engine_ok,
                                 cam.stream, self.storage.pk)
        alarm_ok = (zone.alarm if zone else True)
        if e.armed and alarm_ok and kind in cam.alarm_kinds():
            self.sup.pool.submit(alarms.raise_alarm, str(e.pk))
        else:
            self.sup.pool.submit(alarms.after_event, str(e.pk))
        if kind == "motion":
            return {"id": str(e.pk), "score": e.score}
        return str(e.pk)

    def _end_track_event(self, eid, tr):
        from ..models import Event
        e = Event.objects.filter(pk=eid).first()
        if not e:
            return
        attrs = dict(e.attrs or {}, **(tr.attrs or {}), direction=tr.direction(),
                     seconds=round(tr.last - tr.first, 1))
        e.end, e.attrs = timezone.now(), attrs
        e.label = _label(e.kind, attrs, e.zone)[:200]
        e.index_text()
        e.save(update_fields=["end", "attrs", "label", "search_text", "updated"])
        for w in self.windows:
            if len(w) > 3 and w[3] == eid:
                w[1] = time.time()

    # ------------------------------------------------------------------ health
    def _health(self, wants_rec, wants_det):
        now = time.monotonic()
        seg_ok = wants_rec and self.rec.alive() and (now - self.rec.started < self.cfg.segment_seconds * 2 + 20
                                                     or now - self.last_seg_at < self.cfg.segment_seconds * 2 + 20)
        det_ok = wants_det and self.det.alive() and now - self.last_frame_at < 15
        if not wants_rec and not wants_det:
            ok = bool(self.info.get("probed"))
        else:
            ok = seg_ok or det_ok
        if ok:
            status = "online"
        elif self.status == "starting" and now - self.status_since < OFFLINE_AFTER:
            status = "starting"
        elif self.status == "online" and now - max(self.last_frame_at, self.last_seg_at, self.status_since) < OFFLINE_AFTER:
            status = "online"                               # a short break: give it its 30 s
        else:
            status = "offline"
        changed = status != self.status
        if changed:
            prev = self.status
            self.status, self.status_since = status, now
            if status == "offline" and prev == "online":
                self._event({"kind": "offline", "score": 1.0, "label": f"{self.cam.name} stopped sending video"}, None)
            elif status == "online" and prev == "offline":
                self._event({"kind": "online", "score": 1.0, "label": f"{self.cam.name} is back"}, None)
        f0, n0 = self.fps_mark
        fps = (self.frames - n0) / max(0.5, now - f0)
        if now - f0 > 5:
            self.fps_mark = (now, self.frames)
        m = self.info.get("main") or {}
        stats = {"recording": bool(wants_rec and self.rec.alive()), "analysing": bool(det_ok), "fps": round(fps, 1),
                 "codec": m.get("codec", ""), "width": m.get("width"), "height": m.get("height"),
                 "audio": m.get("audio", ""), "engine": self.engine_ok, "storage": self.storage.name,
                 "rec_error": "" if self.rec.alive() else self.rec.err, "det_error": "" if self.det.alive() else self.det.err,
                 "motion": round(self.analyzer.motion, 3) if self.analyzer else 0,
                 "night": self.cam.night_state or "", "pending": len(self.pending)}
        cache.set(f"cctv:live:{self.cam.slug}", dict(stats, status=status), 30)
        if changed or self.reported is None or now - self.reported > 15:
            self.reported = now
            note = "" if ok else (self.rec.err or self.det.err or (self.info.get("main") or {}).get("error") or "")
            type(self.cam).objects.filter(pk=self.cam.pk).update(
                status=status, status_note=note[:200], stats=stats,
                **({"last_seen": timezone.now()} if ok else {}))


# ------------------------------------------------------------------ helpers
def models_q_end(start):
    from django.db.models import Q
    return Q(end__isnull=True) | Q(end__gt=start)


def _read_exact(f, n):
    chunks, got = [], 0
    while got < n:
        b = f.read(n - got)
        if not b:
            return None
        chunks.append(b)
        got += len(b)
    return b"".join(chunks)


def _boxes(zones):
    out = []
    for z in zones:
        xs = [p[0] for p in z["points"]]
        ys = [p[1] for p in z["points"]]
        if xs and ys:
            out.append((max(0, min(xs)), max(0, min(ys)), min(1, max(xs)) - max(0, min(xs)), min(1, max(ys)) - max(0, min(ys))))
    return out


def _union(boxes):
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _in_hours(hours, start, end):
    if not hours or len(hours) != 7:
        return False
    t = timezone.localtime(datetime.datetime.fromtimestamp(start, tz=datetime.timezone.utc))
    t2 = timezone.localtime(datetime.datetime.fromtimestamp(end, tz=datetime.timezone.utc))
    for x in (t, t2):
        try:
            if hours[x.weekday()][x.hour]:
                return True
        except (IndexError, TypeError):
            return False
    return False


def _label(kind, attrs, zone):
    cls = attrs.get("cls") or (kind if kind in ("person", "vehicle", "animal") else "")
    look = ""
    if cls == "person" and (attrs.get("upper") or attrs.get("lower")):
        look = " in " + " and ".join(x for x in (f"{attrs['upper']} top" if attrs.get("upper") else "",
                                                 f"{attrs['lower']} bottom" if attrs.get("lower") else "") if x)
    elif cls in ("vehicle", "animal") and attrs.get("color"):
        look = f", {attrs['color']}"
    what = {"person": "Person", "vehicle": "Vehicle", "animal": "Animal"}.get(cls, "Something")
    where = f" · {zone.name}" if zone else ""
    if kind in ("person", "vehicle", "animal"):
        d = attrs.get("direction")
        return f"{what}{look}{f', going {d}' if d and d != 'standing' else ''}{where}"
    if kind == "line":
        return f"{what}{look} crossed {zone.name if zone else 'the line'}"
    if kind == "loiter":
        return f"{what}{look} stayed {attrs.get('seconds', '')} s in {zone.name if zone else 'the area'}"
    if kind == "zone":
        return f"{what}{look} entered {zone.name if zone else 'the area'}"
    return {"motion": "Motion", "tamper": "Camera covered or moved", "sound": "Loud sound"}.get(kind, kind.title()) + where


def _write_live_jpeg(slug, frame):
    try:
        from PIL import Image
        b = io.BytesIO()
        Image.fromarray(frame).save(b, "JPEG", quality=72)
        p = live_dir() / f"{slug}.jpg"
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(b.getvalue())
        os.replace(tmp, p)
    except Exception:
        pass


def _save_pictures(event_id, frame, box, engine_ok, stream, storage_id):
    """The event's picture (full size from the engine when it runs) and a close-up of what moved."""
    from PIL import Image

    from ..models import Event, Storage
    try:
        e = Event.objects.select_related("camera").get(pk=event_id)
        st = Storage.objects.get(pk=storage_id)
        img = None
        if engine_ok:
            data = eng.frame_jpeg(stream, timeout=4)
            if data:
                img = Image.open(io.BytesIO(data)).convert("RGB")
        if img is None:
            img = Image.fromarray(frame)
        from ..services.privacy import mask_image, polygons
        mask_image(img, polygons(e.camera))                # privacy areas never reach the disk in a picture
        if e.camera.rotate:
            img = img.rotate(-e.camera.rotate, expand=True)
        rel = storage.snap_rel(e.camera, e.start, f"{e.pk}.jpg")
        p = st.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        img.save(p, "JPEG", quality=82)
        upd = {"snapshot": rel}
        if box and not e.camera.rotate:
            W, H = img.size
            x0, y0, x1, y1 = box
            mx, my = (x1 - x0) * 0.15, (y1 - y0) * 0.1
            c = img.crop((max(0, int((x0 - mx) * W)), max(0, int((y0 - my) * H)),
                          min(W, int((x1 + mx) * W)), min(H, int((y1 + my) * H))))
            if c.size[0] >= 8 and c.size[1] >= 8:
                if c.size[1] < 160:
                    c = c.resize((int(c.size[0] * 160 / c.size[1]), 160))
                crel = storage.snap_rel(e.camera, e.start, f"{e.pk}-crop.jpg")
                c.save(st.root / crel, "JPEG", quality=85)
                upd["crop"] = crel
        Event.objects.filter(pk=event_id).update(**upd)
    except Exception:
        log.exception("event %s: pictures", event_id)
    finally:
        close_old_connections()
