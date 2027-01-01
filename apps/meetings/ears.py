"""The ears: sound becomes text on the box itself, without internet, or at a service the admin chose. Sound is only ever in memory.

On the box: sherpa-onnx (Apache-2.0) with a model that is loaded once from its releases on GitHub and checked against the sum written here.
  quick   NVIDIA Parakeet TDT 0.6B v3 (CC BY 4.0), 25 European languages, finds the language by itself
  light   OpenAI Whisper base (MIT), for small boxes
  many    OpenAI Whisper small (MIT), about 99 languages, also Arabic and Swahili, slower
Voices are told apart with WeSpeaker ResNet34 (CC BY 4.0), pauses are found with Silero VAD (MIT)."""
import hashlib
import importlib
import importlib.util
import io
import logging
import re
import shutil
import tarfile
import wave
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache

from .models import EarSettings

log = logging.getLogger("ehs.ears")
RATE = 16000
GIT = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
MODELS = {
    "quick": {"name": "Parakeet", "dir": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", "sum": "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d", "mb": 488, "ram": 4, "needs": 1400,
              "files": ("encoder.int8.onnx", "encoder.int8.weights", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"), "line": "English, French and 23 more European languages. Writes the commas and full stops. The best choice for most boxes."},
    "light": {"name": "Whisper base", "dir": "sherpa-onnx-whisper-base", "sum": "911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de", "mb": 208, "ram": 2, "needs": 600,
              "files": ("base-encoder.int8.onnx", "base-decoder.int8.onnx", "base-tokens.txt"), "line": "For a small box with 2 GB of memory. Good for clear English."},
    "many": {"name": "Whisper small", "dir": "sherpa-onnx-whisper-small", "sum": "486a46afbb7ba798507190ffe02fea2dd726049af212e774537efac6afb210a6", "mb": 640, "ram": 4, "needs": 1200,
             "files": ("small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt"), "line": "About 99 languages, also Arabic and Swahili. Choose the language before the meeting. Slower."},
}
EXTRA = {"silero_vad.onnx": ("asr-models/silero_vad.onnx", "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
         "voices.onnx": ("speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx", "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b")}
OUTSIDE = {"openai": ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini-transcribe"), "groq": ("Groq", "https://api.groq.com/openai/v1", "whisper-large-v3-turbo"), "mistral": ("Mistral", "https://api.mistral.ai/v1", "voxtral-mini-latest")}
DOING = "meet:ears:doing"
NOISE = re.compile(r"\s*[\[(](?:[^\])]{0,40})[\])]\s*|[♪♫]+")
GHOSTS = {"thank you", "thanks for watching", "thank you for watching", "you", "bye", "subtitles by the amaraorg community", "merci", "sous-titres réalisés para la communauté damaraorg"}


class EarError(RuntimeError):
    pass


def home():
    p = Path(settings.DATA_DIR) / "ears"
    p.mkdir(parents=True, exist_ok=True)
    return p


def has(model):
    m = MODELS.get(model)
    return bool(m) and all((home() / m["dir"] / f).exists() for f in m["files"]) and all((home() / f).exists() for f in EXTRA)


def tool():
    importlib.invalidate_caches()
    return importlib.util.find_spec("sherpa_onnx") is not None


def recommend():
    from apps.ai.local import hardware
    hw = hardware()
    return "quick" if hw["ram_gb"] >= 3.6 else "light", hw


def state(admin=False):
    """What the screens need to know"""
    s = EarSettings.get()
    ok = s.mode == "box" and has(s.model) and tool() or s.mode == "outside" and bool(s.url and s.name)
    out = {"mode": s.mode if ok else "off", "where": (MODELS[s.model]["name"] if s.mode == "box" else next((n for n, u, _m in OUTSIDE.values() if u == s.url), "an outside service")) if ok else "", "admin": admin}
    if admin:
        best, hw = recommend()
        out.update(chosen=s.mode, model=s.model, voices=s.voices, best=best, ram=hw["ram_gb"], doing=cache.get(DOING) or None, outside=[{"key": k, "name": n, "model": m} for k, (n, _u, m) in OUTSIDE.items()], url=s.url, name=s.name, key=bool(s.key_enc),
                   models=[{"key": k, "name": m["name"], "mb": m["mb"], "ram": m["ram"], "line": m["line"], "here": has(k)} for k, m in MODELS.items()])
    return out


# ─────────────────────────────── put on the box ───────────────────────────────
def _fetch(url, to, want, tell):
    """To a file, going on after a break, and only kept when it is the right one"""
    part = to.with_name(to.name + ".part")
    for turn in range(6):
        have = part.stat().st_size if part.exists() else 0
        try:
            with requests.get(url, headers={"Range": f"bytes={have}-"} if have else {}, stream=True, timeout=(15, 60)) as r:
                if r.status_code == 416:
                    break
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with open(part, "ab" if have else "wb") as f:
                    for c in r.iter_content(1 << 20):
                        f.write(c)
                        have += len(c)
                        tell(have, total)
            break
        except requests.RequestException as e:
            if turn == 5:
                raise EarError(f"The download broke off: {e.__class__.__name__}. Press again: it goes on where it stopped.") from None
    h = hashlib.sha256()
    with open(part, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    if h.hexdigest() != want:
        part.unlink()
        raise EarError("What came is not the right file. It was not kept.")
    part.rename(to)


def install(model):
    from agent import client as agent
    m = MODELS[model]

    def tell(text, p=0, **k):
        cache.set(DOING, {"text": text, "p": round(p), "model": model, **k}, 7200)
    try:
        if shutil.disk_usage(home()).free < (m["mb"] * 2.6 + 600) * 1e6:
            raise EarError(f"The disk needs {m['mb'] * 2.6 / 1000 + .6:.1f} GB free for this.")
        tell("The tool that hears")
        if not tool():
            agent.call("python_extra", timeout=900, name="sherpa-onnx")
            if not tool():
                raise EarError("The tool that hears could not be put in.")
        for n, (url, want) in EXTRA.items():
            if not (home() / n).exists():
                _fetch(GIT + url, home() / n, want, lambda a, b: tell("How voices differ", 2))
        if not has(model):
            z = home() / (m["dir"] + ".tar.bz2")
            _fetch(f"{GIT}asr-models/{m['dir']}.tar.bz2", z, m["sum"], lambda a, b: tell(f"{m['name']}: {a / 1e6:.0f} of {m['mb']} MB", 3 + 82 * a / max(b, 1)))
            tell("Unpacking", 87)
            tmp = home() / ".new"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            with tarfile.open(z, "r|bz2") as t:                        # only the files we want, by our own names for them
                for x in t:
                    n = x.name.rsplit("/", 1)[-1]
                    if x.isfile() and n in m["files"] and x.name == f"{m['dir']}/{n}":
                        with open(tmp / n, "wb") as f:
                            shutil.copyfileobj(t.extractfile(x), f, 1 << 20)
            shutil.rmtree(home() / m["dir"], ignore_errors=True)
            tmp.rename(home() / m["dir"])
            z.unlink()
        s = EarSettings.get()
        s.mode, s.model = "box", model
        s.save()
        for k, o in MODELS.items():                                    # one is enough
            if k != model:
                shutil.rmtree(home() / o["dir"], ignore_errors=True)
        tell("The ears wake up", 95)
        watch(True)
        tell("The box can hear now.", 100, done=True)
    except Exception as e:                                             # noqa: BLE001 — what went wrong belongs on the screen
        log.warning("ears: %s", e, exc_info=not isinstance(e, EarError))
        tell(str(e)[:300], 0, bad=True)


def wanted():
    return EarSettings.objects.filter(mode__in=("box", "outside")).exists()


def watch(again=False):
    """ehs-scribe runs while it is needed, and not when it is not"""
    from agent import client as agent
    from apps.core.modules import is_enabled

    from .server import up
    if settings.DEBUG:
        return
    on = is_enabled("files") and wanted()
    if on and EarSettings.get().mode == "box" and not tool():          # an update made the app's Python anew
        agent.call("python_extra", timeout=900, name="sherpa-onnx")
        again = True
    if on and (again or not up()):
        for a in ("enable", "restart"):
            agent.call("service", name="ehs-scribe", action=a, timeout=60)
    elif not on and up():
        for a in ("disable", "stop"):
            agent.call("service", name="ehs-scribe", action=a, timeout=60)


# ─────────────────────────────── sound ───────────────────────────────
ST = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
      2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
IX = (-1, -1, -1, -1, 2, 4, 6, 8)


def unpack(b):
    """The small form of static/pocket/voice.js (IMA ADPCM, 8 KB a second) → 16-bit numbers"""
    import numpy as np
    if len(b) < 5:
        return np.zeros(0, "int16")
    p, i = int.from_bytes(b[:2], "little", signed=True), min(max(b[2], 0), 88)
    out = np.empty((len(b) - 4) * 2, "int16")
    k = 0
    for byte in b[4:]:
        for c in (byte & 15, byte >> 4):
            s = ST[i]
            e = (s >> 3) + (s if c & 4 else 0) + (s >> 1 if c & 2 else 0) + (s >> 2 if c & 1 else 0)
            p = p - e if c & 8 else p + e
            p = -32768 if p < -32768 else 32767 if p > 32767 else p
            i += IX[c & 7]
            i = 0 if i < 0 else 88 if i > 88 else i
            out[k] = p
            k += 1
    return out


def tidy(t):
    """Without [music] and what these models say into silence"""
    t = " ".join(NOISE.sub(" ", str(t or "")).split())
    flat = re.sub(r"[^\w\s-]", "", t.lower()).strip()
    if not flat or flat in GHOSTS:
        return ""
    w = flat.split()
    if len(w) > 11 and len(set(w)) <= max(2, len(w) // 7):             # the same word again and again: it was noise
        return ""
    return t


class Voices:
    """Who is who in one meeting: 1, 2, 3… in the order they first spoke. Only in memory, and gone when the meeting is."""
    SAME, MAYBE = .46, .36

    def __init__(self):
        self.mean, self.n = [], []

    def who(self, e, dur):
        import numpy as np
        e = np.asarray(e, "float32")
        e = e / (np.linalg.norm(e) or 1)
        like = [float(e @ m) for m in self.mean]
        best = max(range(len(like)), key=like.__getitem__) if like else -1
        if best >= 0 and like[best] >= (self.SAME if dur >= 1.6 else self.MAYBE):
            if dur >= 1.6:
                m = self.mean[best] * min(self.n[best], 12) + e
                self.mean[best], self.n[best] = m / (np.linalg.norm(m) or 1), self.n[best] + 1
            return best + 1
        if dur < 1.6 or len(self.mean) >= 20:                          # too short to be sure of somebody new
            return 0
        self.mean.append(e)
        self.n.append(1)
        return len(self.mean)


class Box:
    """The model in memory"""

    def __init__(self, model, threads=0):
        import sherpa_onnx as S
        from apps.ai.local import limits
        self.S, self.key, self.m = S, model, MODELS[model]
        self.threads, self.d, self.by = threads or max(1, min(4, limits()[0])), home() / self.m["dir"], {}
        c = S.VadModelConfig()
        c.silero_vad.model, c.silero_vad.min_silence_duration, c.silero_vad.min_speech_duration, c.silero_vad.threshold, c.sample_rate = str(home() / "silero_vad.onnx"), .32, .2, .45, RATE
        self.vad = S.VoiceActivityDetector(c, buffer_size_in_seconds=60)
        self.emb = S.SpeakerEmbeddingExtractor(S.SpeakerEmbeddingExtractorConfig(model=str(home() / "voices.onnx"), num_threads=1))
        self.rec("")

    def rec(self, lang):
        if self.key == "quick":
            lang = ""
        if lang not in self.by:
            d, p = self.d, {"quick": ""}.get(self.key, "base-" if self.key == "light" else "small-")
            if self.key == "quick":
                r = self.S.OfflineRecognizer.from_transducer(encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx", joiner=f"{d}/joiner.int8.onnx", tokens=f"{d}/tokens.txt", num_threads=self.threads, model_type="nemo_transducer")
            else:
                r = self.S.OfflineRecognizer.from_whisper(encoder=f"{d}/{p}encoder.int8.onnx", decoder=f"{d}/{p}decoder.int8.onnx", tokens=f"{d}/{p}tokens.txt", language=lang, num_threads=self.threads)
            self.by = {lang: r}                                        # one language at a time: memory
        return self.by[lang]

    def parts(self, x):
        """Where somebody speaks: [(start in samples, sound)]"""
        out, v = [], self.vad
        v.reset()
        for i in range(0, len(x) - 511, 512):
            v.accept_waveform(x[i:i + 512])
        v.flush()
        import numpy as np
        while not v.empty():
            out.append((v.front.start, np.array(v.front.samples, "float32")))
            v.pop()
        return out

    def voice(self, x):
        s = self.emb.create_stream()
        s.accept_waveform(RATE, x)
        s.input_finished()
        return self.emb.compute(s)

    def hear(self, x, lang, voices):
        """x: numbers from -1 to 1 → [(start, seconds, voice, text)]: one for each time the speaker changes"""
        import numpy as np
        runs = []
        for at, s in self.parts(x):
            sec = len(s) / RATE
            v = voices.who(self.voice(s), sec) if voices is not None and sec >= .7 else 0
            if runs and (v == runs[-1][2] or not v or not runs[-1][2]):
                runs[-1][1], runs[-1][2] = at + len(s), runs[-1][2] or v
            else:
                runs.append([at, at + len(s), v])
        out = []
        for a, b, v in runs:
            r, s = self.rec(lang), None
            piece = x[max(0, a - RATE // 8):b + RATE // 5]
            s = r.create_stream()
            s.accept_waveform(RATE, np.ascontiguousarray(piece))
            r.decode_stream(s)
            t = tidy(s.result.text)
            if t:
                out.append((a / RATE, (b - a) / RATE, v, t))
        return out


class Outside:
    """OpenAI's way of asking, which Groq, Mistral and most others understand too"""

    def __init__(self, s):
        self.url, self.name, self.key = s.url.rstrip("/"), s.name, s.get_key()

    def hear(self, x, lang, voices, hint=""):
        import numpy as np
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        try:
            r = requests.post(self.url + "/audio/transcriptions", headers={"Authorization": f"Bearer {self.key}"} if self.key else {}, files={"file": ("said.wav", b.getvalue(), "audio/wav")}, data={"model": self.name, **({"language": lang} if lang else {})}, timeout=(10, 60))
        except requests.RequestException as e:
            raise EarError(f"{self.url.split('/')[2]} does not answer ({e.__class__.__name__}).") from None
        if r.status_code >= 400:
            try:
                e = r.json().get("error")
                e = e.get("message") if isinstance(e, dict) else e
            except (ValueError, AttributeError):
                e = ""
            x = EarError(f"{self.url.split('/')[2]} said {r.status_code}: {str(e or r.text)[:160]}")
            x.again = r.status_code == 429 or r.status_code >= 500
            raise x
        t = tidy(r.json().get("text"))
        return [(0.0, len(x) / RATE, 0, t)] if t else []
