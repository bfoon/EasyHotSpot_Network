"""The streaming engine: go2rtc (https://github.com/AlexxIT/go2rtc), one small program that connects to each camera
once and serves that one connection to everyone — the recorder, the analyser, browsers (MSE over WebSocket, WebRTC)
and phones (HLS, MJPEG, snapshots).  It also speaks the cameras' own protocols (Tapo, Dahua DVRIP, Hikvision ISAPI,
HomeKit, Ring, Nest…), two-way audio and transcoding on demand.

It runs as a child of ehs-nvr, as the same unprivileged user, listening only on the box itself (127.0.0.1:1984 for its
API, 127.0.0.1:8554 for RTSP); nginx lets signed-in people through to the few viewing addresses (/cctv/rtc/…).  WebRTC
media uses UDP 8555 (opened in the firewall from the management networks and the phone tunnel)."""
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

import requests
from django.conf import settings

log = logging.getLogger("ehs.cctv")
API = "http://127.0.0.1:1984"
RTSP = "rtsp://127.0.0.1:8554"
CANDIDATES = ("/usr/local/lib/easyhotspot/go2rtc", "/usr/local/bin/go2rtc", "/usr/bin/go2rtc")
BROWSER_AUDIO = {"aac", "opus", "mp3"}


def binary():
    for p in CANDIDATES + (str(Path(settings.DATA_DIR) / "cctv" / "bin" / "go2rtc"),):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which("go2rtc")


def config_path():
    return Path(settings.DATA_DIR) / "cctv" / "go2rtc.yaml"


def stream_sources(cam, password=None):
    """go2rtc sources for a camera's main and small streams."""
    main, sub = cam.main_url, cam.sub_url
    if main.startswith("/dev/video"):
        main = f"ffmpeg:device?video={main}#video=h264"
    elif main.startswith(("http://", "https://")) and not main.split("?")[0].endswith((".m3u8", ".flv", ".mp4")):
        main = f"ffmpeg:{main}#video=h264"              # MJPEG / HTTP: browsers and MP4 want H.264
    srcs = [main]
    audio = (cam.info or {}).get("audio", "")
    if audio and audio not in BROWSER_AUDIO and cam.record_audio:
        srcs.append(f"ffmpeg:{cam.stream}#audio=aac")   # G.711 & co: an AAC copy for browsers and MP4
    out = {cam.stream: srcs}
    if sub:
        out[cam.stream_sub] = [sub]
    return out


def build_config(cameras, webrtc=True, candidates=()):
    streams = {}
    for cam in cameras:
        if cam.main_url:
            streams.update(stream_sources(cam))
    cfg = {"api": {"listen": "127.0.0.1:1984", "origin": "*", "base_path": ""},
           "rtsp": {"listen": "127.0.0.1:8554"},
           "rtmp": {"listen": ""}, "srtp": {"listen": ""},
           "log": {"level": "warn", "format": "text"},
           "ffmpeg": {"bin": shutil.which("ffmpeg") or "ffmpeg"},
           "streams": streams}
    cfg["webrtc"] = {"listen": ":8555", "candidates": list(candidates) + ["stun:8555"]} if webrtc else {"listen": ""}
    return cfg


class Engine:
    def __init__(self):
        self.proc, self.sig, self.started, self.fails = None, None, 0.0, 0
        self.bin = binary()

    @property
    def available(self):
        return bool(self.bin)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def healthy(self):
        if not self.running():
            return False
        try:
            return requests.get(f"{API}/api", timeout=1.5).status_code == 200
        except requests.RequestException:
            return False

    def apply(self, cameras, webrtc=True):
        """Write the configuration; (re)start when it changed or the engine stopped."""
        self.bin = self.bin or binary()
        if not self.bin:
            return False
        cfg = build_config(cameras, webrtc, _candidates())
        text = json.dumps(cfg, indent=1, sort_keys=True)          # JSON is YAML too
        sig = hash(text)
        if sig != self.sig or not self.running():
            p = config_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(text)
            os.chmod(tmp, 0o600)                                   # camera passwords are in it
            os.replace(tmp, p)
            self.sig = sig
            self.restart()
        return self.running()

    def restart(self):
        self.stop()
        if time.monotonic() - self.started < 5 and self.fails > 3:
            time.sleep(min(30, self.fails * 2))
        try:
            self.proc = subprocess.Popen([self.bin, "-config", str(config_path())], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, start_new_session=True)
            self.started = time.monotonic()
        except OSError as e:
            log.error("go2rtc could not start: %s", e)
            self.proc, self.fails = None, self.fails + 1
            return
        for _ in range(30):
            if self.healthy():
                self.fails = 0
                log.info("go2rtc started (%s)", self.bin)
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.2)
        self.fails += 1
        err = b""
        try:
            if self.proc and self.proc.poll() is not None:
                err = self.proc.stderr.read()[-400:]
        except Exception:
            pass
        log.warning("go2rtc did not answer: %s", err.decode(errors="replace"))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def check(self):
        """Called every few seconds: bring a stopped engine back."""
        if self.bin and self.sig is not None and not self.running():
            log.warning("go2rtc stopped — starting it again")
            self.restart()
        return self.running()

    @staticmethod
    def restream(cam, sub=False):
        return f"{RTSP}/{cam.stream_sub if sub else cam.stream}"


def _candidates():
    """Addresses browsers can reach the box on, for WebRTC (the LAN addresses and the phone tunnel)."""
    out = []
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo" or name.startswith(("docker", "veth", "ehslab", "lb")):
                continue
            for a in addrs:
                if a.family == 2 and not a.address.startswith(("127.", "169.254.")):
                    out.append(f"{a.address}:8555")
    except Exception:
        pass
    return out[:12]


def frame_jpeg(stream, timeout=4):
    """A full-size picture from the engine (None when it is not running)."""
    try:
        r = requests.get(f"{API}/api/frame.jpeg", params={"src": stream}, timeout=timeout)
        if r.status_code == 200 and r.content.startswith(b"\xff\xd8"):
            return r.content
    except requests.RequestException:
        pass
    return None


def is_up():
    try:
        return requests.get(f"{API}/api", timeout=1).status_code == 200
    except requests.RequestException:
        return False
