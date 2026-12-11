"""ffmpeg and ffprobe command lines for the recorder, the analyser, snapshots and exports — built in one place,
always as argument lists (never a shell)."""
import json
import shutil
import subprocess

AUDIO_COPY = {"aac"}
BROWSER_VIDEO = {"h264", "hevc"}


def ffmpeg():
    return shutil.which("ffmpeg") or "ffmpeg"


def ffprobe():
    return shutil.which("ffprobe") or "ffprobe"


def input_args(url, realtime=True):
    """Options before -i that suit the kind of address."""
    u = (url or "").lower()
    if u.startswith(("rtsp://", "rtsps://")):
        return ["-rtsp_transport", "tcp", "-timeout", "10000000", "-fflags", "+genpts+discardcorrupt",
                "-use_wallclock_as_timestamps", "0"]
    if u.startswith("/dev/video"):
        return ["-f", "v4l2", "-input_format", "mjpeg"] if realtime else ["-f", "v4l2"]
    if u.startswith(("http://", "https://")):
        args = ["-rw_timeout", "10000000", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        if "mjpg" in u or "mjpeg" in u or "video.cgi" in u or u.endswith((".jpg", ".jpeg")):
            args += ["-f", "mjpeg", "-use_wallclock_as_timestamps", "1"]
        return args
    if u.startswith("rtmp"):
        return ["-rw_timeout", "10000000"]
    return []


def probe(url, timeout=12):
    """Codecs, size, frame rate and audio of a stream, or {"error": …}."""
    cmd = [ffprobe(), "-v", "error", *input_args(url, realtime=False), "-show_entries",
           "stream=codec_type,codec_name,profile,width,height,avg_frame_rate,r_frame_rate,sample_rate,channels",
           "-of", "json", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"error": "no answer (timeout)"}
    except OSError as e:
        return {"error": f"ffprobe missing: {e}"}
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        msg = err[-1] if err else "cannot open"
        if "401" in msg or "Unauthorized" in msg:
            msg = "wrong user name or password"
        elif "404" in msg or "Not Found" in msg:
            msg = "no stream at this address"
        elif "Connection refused" in msg:
            msg = "the camera refuses connections on this port"
        return {"error": msg[:200]}
    try:
        streams = json.loads(p.stdout or "{}").get("streams", [])
    except json.JSONDecodeError:
        return {"error": "unreadable answer"}
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v:
        return {"error": "no video in this stream"}

    def fps(s):
        for k in ("avg_frame_rate", "r_frame_rate"):
            n, _, d = str(s.get(k) or "0/1").partition("/")
            try:
                f = float(n) / float(d or 1)
                if 0 < f < 121:
                    return round(f, 2)
            except (ValueError, ZeroDivisionError):
                pass
        return 0
    return {"codec": v.get("codec_name", ""), "profile": v.get("profile", ""), "width": v.get("width") or 0,
            "height": v.get("height") or 0, "fps": fps(v), "audio": (a or {}).get("codec_name", ""),
            "sample_rate": int((a or {}).get("sample_rate") or 0)}


def recorder(url, seg_dir, seg_seconds=60, audio=True, audio_codec="", video_codec="", burn_boxes=None):
    """Short MP4 segments straight from the camera's stream (no re-encoding unless privacy masks are burned in).
    Each finished segment is printed on stdout as "name,start,end" (segment list, csv)."""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", *input_args(url), "-i", url, "-map", "0:v:0"]
    if audio and audio_codec:
        cmd += ["-map", "0:a:0?"]
    if burn_boxes:
        vf = ",".join(f"drawbox=x=iw*{x:.4f}:y=ih*{y:.4f}:w=iw*{w:.4f}:h=ih*{h:.4f}:color=black:t=fill"
                      for x, y, w, h in burn_boxes)
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "50"]
    else:
        cmd += ["-c:v", "copy"]
        if video_codec == "hevc":
            cmd += ["-tag:v", "hvc1"]          # Safari and Chrome play H.265 in MP4 only with this tag
    if audio and audio_codec:
        cmd += ["-c:a", "copy"] if audio_codec in AUDIO_COPY else ["-c:a", "aac", "-b:a", "64k", "-ar", "16000"]
    else:
        cmd += ["-an"]
    cmd += ["-f", "segment", "-segment_time", str(int(seg_seconds)), "-segment_atclocktime", "1",
            "-reset_timestamps", "1", "-strftime", "1", "-segment_format", "mp4",
            "-segment_format_options", "movflags=+faststart", "-segment_list", "pipe:1", "-segment_list_type", "csv",
            "-avoid_negative_ts", "make_zero", f"{seg_dir}/%s.mp4"]
    return cmd


def analyser(url, width, height, fps=4, sound_fd=None):
    """Small RGB frames on stdout (and, for sound detection, 8 kHz mono PCM on the pipe `sound_fd`)."""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", *input_args(url), "-i", url,
           "-map", "0:v:0", "-vf", f"fps={fps},scale={width}:{height}", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    if sound_fd is not None:
        cmd += ["-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", f"pipe:{int(sound_fd)}"]
    return cmd


def grab(url, out_path=None, width=None, timeout=15):
    """One picture from a stream (JPEG bytes, or written to out_path)."""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *input_args(url, realtime=False), "-i", url,
           "-frames:v", "1"]
    if width:
        cmd += ["-vf", f"scale={int(width)}:-2"]
    cmd += ["-q:v", "3", "-f", "image2", out_path or "pipe:1"]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or b"").decode(errors="replace").strip()[-200:] or "no picture")
    return p.stdout if not out_path else out_path


def thumb_at(path, offset, width=480, timeout=20):
    """A JPEG from a recorded file at `offset` seconds."""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{max(0, offset):.3f}", "-i", str(path),
           "-frames:v", "1", "-vf", f"scale={int(width)}:-2", "-q:v", "4", "-f", "image2", "pipe:1"]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("no picture at that time")
    return p.stdout


def transcode_h264(path, start=0.0):
    """Arguments for a browser-playable stream of a recorded file (H.265 → H.264), started at `start` seconds."""
    return [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{max(0, start):.3f}", "-i", str(path),
            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
