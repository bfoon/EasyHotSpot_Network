"""The box's own AI: Ollama on 127.0.0.1, sealed from the internet (agent/localai.py runs it).

* ``hardware()``: what this box can carry (memory, cores, disk) → ``recommend()`` a model that fits.
* ``CATALOGUE``: light models known to run on a CPU, with what each is good at. Any other Ollama name works too.
* ``pull_all()``: the only time the engine may reach the internet — the network opens once for the downloads (one
  at a time, continuing after a cut) and seals again.
* ``chat()`` / ``stream()`` / ``embed()``: Ollama's own API (``think: false`` — no hidden reasoning to wait for on a
  CPU), used by "Ask your box", the document assistant and the knowledge index.
"""
import json
import logging
import os
import re
import time

import requests
from django.core.cache import cache

log = logging.getLogger("ehs.ai.local")
URL = "http://127.0.0.1:11434"
GB = 1024 ** 3
PULL_KEY = "ai:local:pull"

# name, kind, download size (GB), RAM needed (GB), tools, what it is good at
CATALOGUE = [
    {"name": "qwen3:0.6b", "kind": "chat", "size": 0.5, "ram": 2, "tools": True,
     "good": "The lightest: quick answers and summaries on a small box (2–4 GB of memory)."},
    {"name": "llama3.2:1b", "kind": "chat", "size": 1.3, "ram": 3, "tools": True,
     "good": "Light and steady in English; summaries, short drafts."},
    {"name": "qwen3:1.7b", "kind": "chat", "size": 1.4, "ram": 4, "tools": True,
     "good": "The best small all-rounder: many languages (French too), questions about your box, tools."},
    {"name": "gemma3:1b", "kind": "chat", "size": 0.8, "ram": 3, "tools": False,
     "good": "Good writing in a tiny size; for the document assistant (no tools)."},
    {"name": "llama3.2:3b", "kind": "chat", "size": 2.0, "ram": 6, "tools": True,
     "good": "Clearer drafts and longer summaries (8 GB of memory)."},
    {"name": "qwen3:4b", "kind": "chat", "size": 2.5, "ram": 8, "tools": True,
     "good": "Strong reasoning on a mid box: reports, reading spreadsheets, the assistant's tools."},
    {"name": "gemma3:4b", "kind": "chat", "size": 3.3, "ram": 8, "tools": False,
     "good": "The best writer here: letters, policies, translations (no tools)."},
    {"name": "phi4-mini", "kind": "chat", "size": 2.5, "ram": 8, "tools": True,
     "good": "Precise with numbers and step-by-step answers."},
    {"name": "all-minilm", "kind": "embed", "size": 0.05, "ram": 1, "tools": False,
     "good": "Search index, the lightest (English)."},
    {"name": "nomic-embed-text", "kind": "embed", "size": 0.3, "ram": 1, "tools": False,
     "good": "Search index: finds documents by meaning."},
    {"name": "embeddinggemma", "kind": "embed", "size": 0.6, "ram": 2, "tools": False,
     "good": "Search index in many languages (French, Arabic…)."},
]


class LocalError(RuntimeError):
    pass


# ------------------------------------------------------------------ this box
def hardware():
    import psutil
    mem = psutil.virtual_memory()
    try:
        disk = psutil.disk_usage("/var/lib/easyhotspot" if os.path.isdir("/var/lib/easyhotspot") else "/")
        free = disk.free
    except OSError:
        free = 0
    flags = ""
    try:
        with open("/proc/cpuinfo") as fh:
            flags = next((ln for ln in fh if ln.startswith("flags")), "")
    except OSError:
        pass
    return {"real": psutil.cpu_count(logical=False) or 0, "ram_gb": round(mem.total / GB, 1), "free_ram_gb": round(mem.available / GB, 1),
            "cores": psutil.cpu_count(logical=True) or 1, "disk_free_gb": round(free / GB, 1),
            "avx2": " avx2" in flags, "arm": os.uname().machine in ("aarch64", "arm64")}


def recommend(hw=None):
    """(chat model, embedding model, why) that fit this box — leaving room for the hotspot itself."""
    hw = hw or hardware()
    ram = hw["ram_gb"]
    if ram < 3.5:
        chat, emb = "qwen3:0.6b", "all-minilm"
    elif ram < 7:
        chat, emb = "qwen3:1.7b", "nomic-embed-text"
    elif ram < 14:
        chat, emb = "qwen3:4b", "embeddinggemma"
    else:
        chat, emb = "qwen3:4b", "embeddinggemma"
    why = f"{ram:g} GB of memory and {hw['cores']} cores"
    if not hw.get("avx2") and not hw.get("arm"):
        why += " (no AVX2: answers come slower — a smaller model keeps it quick)"
        chat = {"qwen3:4b": "qwen3:1.7b", "qwen3:1.7b": "qwen3:0.6b"}.get(chat, chat)
    return chat, emb, why


def limits(hw=None):
    """Threads and memory for the engine. Real cores, not their doubles (two threads on one core only wait for each other),
    and one of them stays free for the hotspot; at most half the memory."""
    hw = hw or hardware()
    cores, real = int(hw["cores"]), int(hw.get("real") or 0) or int(hw["cores"])
    return max(1, real if real < cores else cores - 1), max(1536, int(hw["ram_gb"] * 1024 * 0.5))


# ------------------------------------------------------------------ how it runs: the same for every question
THREADS_KEY, RATES_KEY = "ai:local:threads", "ai:local:rates"
CONTEXT = 8192                     # (as in agent/localai.py)


def threads():
    """Threads for the model: what the owner allowed, or limits(). The engine would take every core it sees, whatever its
    ceiling is; then its threads wait for each other most of the time, and that is what made it slow."""
    n = cache.get(THREADS_KEY)
    if not n:
        n = limits()[0]
        cache.set(THREADS_KEY, n, 3600)
    return n


def run_options(**more):
    """For every question the same threads and the same room: when one of them changes the engine loads the model again."""
    return {"num_thread": threads(), "num_ctx": CONTEXT, **{k: v for k, v in more.items() if v is not None}}


def note_rate(ev):
    """The last line of an answer says how long reading and writing took: that is how fast this box is."""
    try:
        name, a, at, b, bt = ev.get("model") or "", ev.get("prompt_eval_count") or 0, (ev.get("prompt_eval_duration") or 0) / 1e9, ev.get("eval_count") or 0, (ev.get("eval_duration") or 0) / 1e9
        if not name:
            return
        all_ = cache.get(RATES_KEY) or {}
        r = dict(all_.get(name) or {})
        for k, n, t in (("read", a, at), ("write", b, bt)):
            if n >= 12 and t > .25:                        # (what it still knew from the last question it reads in no time)
                r[k] = round(r[k] * .7 + n / t * .3, 2) if r.get(k) else round(n / t, 2)
        if r:
            cache.set(RATES_KEY, {**all_, name: r}, 60 * 86400)
    except (TypeError, ValueError, AttributeError):
        pass


def rates(model=""):
    """Tokens a second: {"read", "write", "known"}. Before it was measured: a careful guess from the cores."""
    all_ = cache.get(RATES_KEY) or {}
    r = all_.get(model) if model else next(iter(all_.values()), None)
    n = threads()
    guess = {"read": 9.0 * n, "write": 1.6 * n + 1}
    return {**guess, **(r or {}), "known": bool(r and r.get("write"))}


def quick(cfg, s=None):
    """The same question to the small model of the box, when there is one and this is the box."""
    from . import llm
    from .models import AiSettings
    s = s or AiSettings.get()
    small = s.local_quick_model
    return {**cfg, "model": small, "relay": []} if small and llm.is_local(cfg) and "127.0.0.1" in (cfg.get("base_url") or "") else cfg


def tight():
    """Does the box need its strength for something else now? → why, or \"\""""
    from apps.core.resources import room
    return room()


def info(name):
    base = name.split(":")[0]
    return next((m for m in CATALOGUE if m["name"] == name), None) or \
        next((m for m in CATALOGUE if m["name"].split(":")[0] == base), None)


# ------------------------------------------------------------------ the engine
def _get(path, timeout=5):
    try:
        r = requests.get(URL + path, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as e:
        raise LocalError(f"the local AI engine does not answer ({e.__class__.__name__})") from e


def _post(path, body, timeout=600, stream=False):
    try:
        r = requests.post(URL + path, json=body, timeout=timeout, stream=stream)
    except requests.RequestException as e:
        raise LocalError(f"the local AI engine does not answer ({e.__class__.__name__})") from e
    if r.status_code >= 400:
        try:
            msg = r.json().get("error") or r.text
        except ValueError:
            msg = r.text
        raise LocalError(str(msg)[:300])
    return r


def running():
    try:
        return _get("/api/version", timeout=2).get("version") or "?"
    except LocalError:
        return ""


def models():
    """Models on the box: [{name, size, family, params, quant}] — empty when the engine is off."""
    try:
        data = _get("/api/tags")
    except LocalError:
        return []
    out = []
    for m in data.get("models", []):
        d = m.get("details") or {}
        out.append({"name": m.get("name", ""), "size": m.get("size", 0), "family": d.get("family", ""),
                    "params": d.get("parameter_size", ""), "quant": d.get("quantization_level", ""),
                    "embed": "embed" in (m.get("name", "") + d.get("family", "")).lower()
                    or d.get("family", "") in ("bert", "nomic-bert", "gemma3-embedding")})
    return out


def loaded():
    try:
        return [m.get("name") for m in _get("/api/ps").get("models", [])]
    except LocalError:
        return []


def status():
    """Everything the Local AI page shows."""
    from agent import client as agent
    try:
        st = agent.call("localai_status", timeout=30)
    except Exception as e:                                 # noqa: BLE001 - the page says why
        st = {"installed": False, "error": str(e)}
    if st.get("threads"):
        cache.set(THREADS_KEY, int(st["threads"]), 7 * 86400)
    st["version_live"] = running()
    st["models"] = models() if st["version_live"] else []
    st["loaded"] = loaded() if st["version_live"] else []
    st["pull"] = cache.get(PULL_KEY)
    return st


# ------------------------------------------------------------------ the engine's settings
TUNED_KEY = "ai:local:tuned:3"     # bump with agent/localai.py's unit (CONTEXT, KEEP_ALIVE …)


def ensure_tuned(conv=None):
    """An engine installed by an older version gets this version's settings (a bigger context: the assistant's
    question no longer loses its start) — once, at the next answer. Never while a download runs or another answer
    is being written: the engine restarts."""
    if cache.get(TUNED_KEY) or cache.get(LOCK_KEY):
        return False
    try:
        from .models import AiJob, Conversation
        others = Conversation.objects.filter(busy=True)
        if conv is not None:
            others = others.exclude(pk=conv.pk)
        if others.exists() or AiJob.objects.filter(status="running").exists():
            return False
        from agent import client as agent
        out = agent.call("localai_tune", threads=limits()[0], timeout=90) or {}
        if out.get("threads"):
            cache.set(THREADS_KEY, int(out["threads"]), 7 * 86400)
        cache.set(TUNED_KEY, 1, 6 * 3600)
        if out.get("changed"):
            _wait_running(60)
        return bool(out.get("changed"))
    except Exception:                                      # noqa: BLE001 - an answer never fails because of it
        log.debug("local AI tune", exc_info=True)
        return False


# ------------------------------------------------------------------ downloads (the only time it goes online)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,80}(:[a-z0-9._-]{1,40})?$", re.I)
QUEUE_KEY = "ai:local:queue"
LOCK_KEY = "ai:local:pulling"
LOCK_TTL = 300                     # refreshed while a download moves; a crashed worker frees it within 5 minutes
TRIES = 5


def _state(**kw):
    q = cache.get(QUEUE_KEY) or []
    kw.setdefault("at", time.time())
    kw["queue"] = q
    cache.set(PULL_KEY, kw, 6 * 3600)


def pull(name):
    """Download one model (see ``pull_all``)."""
    return pull_all([name])


def pull_all(names):
    """Download models one after the other: the engine's network opens once, every model comes down, it seals again.

    Only one download runs at a time. Opening and sealing restart the engine, so two downloads side by side would cut
    each other off ("Response ended prematurely"); a second request joins the queue of the one running instead. A
    download that is cut (Wi-Fi, the internet, a restart) continues where it stopped — Ollama keeps what it has.
    → "done", or "queued" when another download is already running and took these on."""
    names = [(n or "").strip() for n in names if (n or "").strip()]
    for n in names:
        if not NAME_RE.match(n):
            raise LocalError("That is not a model name (e.g. qwen3:1.7b).")
    q = cache.get(QUEUE_KEY) or []
    q += [n for n in names if n not in q]
    cache.set(QUEUE_KEY, q, 6 * 3600)
    ran, failed = False, []
    while cache.get(QUEUE_KEY):
        if not cache.add(LOCK_KEY, os.getpid(), LOCK_TTL):
            if ran:
                break
            return "queued"                                # the download running takes them
        ran = True
        try:
            failed += _run_queue()
        finally:
            cache.delete(LOCK_KEY)
    if failed:
        raise LocalError(failed[-1])
    return "done"


def _run_queue():
    """(holding the lock) open the network once, download every model in the queue, seal it again. → errors"""
    from agent import client as agent
    errors = []
    first = (cache.get(QUEUE_KEY) or [""])[0]
    _state(name=first, state="opening the engine's network", pct=0)
    try:
        agent.call("localai_net", open_=True, timeout=90)
        _wait_running()
        while True:
            q = cache.get(QUEUE_KEY) or []
            if not q:
                break
            name = q[0]
            try:
                _pull_one(name)
            except LocalError as e:
                errors.append(f"{name}: {e}")
                _state(name=name, state="failed", error=str(e)[:300])
                time.sleep(2)                              # the page shows it before the next model starts
            q = [n for n in (cache.get(QUEUE_KEY) or []) if n != name]
            cache.set(QUEUE_KEY, q, 6 * 3600)
    finally:
        try:
            agent.call("localai_net", open_=False, timeout=90)        # sealed again, whatever happened
        except Exception:                                             # noqa: BLE001
            log.exception("could not seal the local AI engine again")
        if not errors:
            last = cache.get(PULL_KEY) or {}
            _state(name=last.get("name", first), state="success", pct=100)
        else:
            _state(name=errors[-1].split(":")[0], state="failed", error=errors[-1].split(": ", 1)[-1][:300])
    return errors


def _wait_running(seconds=45):
    for _ in range(seconds):
        if running():
            return True
        time.sleep(1)
    raise LocalError("the local AI engine did not start — look at System › Services (ehs-ollama)")


def _pull_one(name):
    """One model, with live progress; a cut connection is retried and continues where it stopped."""
    last_err = ""
    for attempt in range(1, TRIES + 1):
        try:
            r = _post("/api/pull", {"model": name, "stream": True}, timeout=(10, 900), stream=True)   # quiet while it checks a big file
            last = 0.0
            for line in r.iter_lines():
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("error"):
                    raise LocalError(_plain(ev["error"]))
                total, done = ev.get("total") or 0, ev.get("completed") or 0
                if time.time() - last > 1 or ev.get("status") == "success":
                    _state(name=name, state=ev.get("status", ""), pct=int(done * 100 / total) if total else None,
                           done=done, total=total, attempt=attempt)
                    cache.set(LOCK_KEY, os.getpid(), LOCK_TTL)          # still alive
                    last = time.time()
                if ev.get("status") == "success":
                    return True
            last_err = "the download stopped before the end"
        except requests.RequestException as e:                          # cut: Wi-Fi, the internet, a restart
            last_err = f"the connection was cut ({e.__class__.__name__})"
        except LocalError as e:
            if "does not answer" not in str(e):
                raise                                                    # the engine said no: retrying won't help
            last_err = str(e)
        if attempt < TRIES:
            _state(name=name, state=f"cut off — trying again ({attempt + 1} of {TRIES})", pct=None, attempt=attempt + 1)
            time.sleep(min(30, 3 * attempt))
            _wait_running()
    raise LocalError(f"{last_err}; tried {TRIES} times. Check the internet and press Download again — it continues "
                     "where it stopped.")


def _plain(err):
    e = str(err)
    if "operation not permitted" in e or "dial tcp" in e or "no such host" in e:
        return "the engine cannot reach the internet (is the box online?)"
    if "file does not exist" in e or "not found" in e:
        return "Ollama has no model by that name"
    if "no space left" in e:
        return "the disk is full"
    return e[:300]


def remove(name):
    try:
        r = requests.delete(URL + "/api/delete", json={"model": name}, timeout=60)
    except requests.RequestException as e:
        raise LocalError(f"the local AI engine does not answer ({e.__class__.__name__})") from e
    if r.status_code >= 400:
        raise LocalError(r.text[:200])
    return True


# ------------------------------------------------------------------ talking to it
THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def clean(text):
    return THINK_RE.sub("", text or "").strip()


def chat(model, messages, system="", options=None, timeout=900):
    """One answer (no streaming). → (text, tokens)"""
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    r = _post("/api/chat", {"model": model, "messages": msgs, "stream": False, "think": False,
                            "options": run_options(**{"temperature": 0.3, **(options or {})})}, timeout=timeout)
    data = r.json()
    note_rate(data)
    return clean((data.get("message") or {}).get("content", "")), int(data.get("eval_count") or 0) + \
        int(data.get("prompt_eval_count") or 0)


def stream(model, messages, system="", options=None, on_text=None, timeout=1800):
    """Stream an answer; on_text(text_so_far) is called as it grows. → (text, tokens)"""
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    r = _post("/api/chat", {"model": model, "messages": msgs, "stream": True, "think": False,
                            "options": run_options(**{"temperature": 0.3, **(options or {})})}, timeout=timeout, stream=True)
    text, tokens, last = "", 0, 0.0
    for line in r.iter_lines():
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("error"):
            raise LocalError(ev["error"])
        text += (ev.get("message") or {}).get("content", "")
        if ev.get("done"):
            tokens = int(ev.get("eval_count") or 0) + int(ev.get("prompt_eval_count") or 0)
            note_rate(ev)
        if on_text and (time.time() - last > 0.4 or ev.get("done")):
            on_text(clean(text) if "</think>" in text or "<think>" not in text else "")
            last = time.time()
    return clean(text), tokens


WARM_KEY = "ai:local:warm"


def warm():
    """Load the assistant's model and let it read the instructions and everyday tools once: Ollama keeps what it read,
    so the first question starts from there (on a small CPU: a minute saved). Quietly nothing when it can't."""
    from . import llm, services
    from . import tools as T
    from .models import AiSettings
    s = AiSettings.get()
    cfg = llm.config_from_settings(s)
    if not s.ready or not s.is_local or not llm.is_local(cfg) or not cache.add(WARM_KEY, 1, 600):
        return False
    try:
        cfg["max_tokens"] = 1
        core = services.local_tools(T.available(s.action_mode), "")
        llm.chat(cfg, services.system_prompt(s) + services.skills.prompt(None, {t.name for t in core}),
                 [{"role": "user", "content": "hi"}], [t.schema() for t in core], timeout=240)
        return True
    except Exception:                                      # noqa: BLE001 - only a head start
        cache.delete(WARM_KEY)
        return False


def unload():
    """Give the memory of the loaded models back (the next question loads them again)."""
    n = 0
    for name in loaded():
        try:
            _post("/api/generate", {"model": name, "keep_alive": 0}, timeout=20)
            n += 1
        except (LocalError, requests.RequestException):
            pass
    cache.delete(WARM_KEY)
    return n


def embed(model, texts, timeout=300):
    """Vectors for a list of texts (one call)."""
    if not texts:
        return []
    r = _post("/api/embed", {"model": model, "input": list(texts), "truncate": True}, timeout=timeout)
    vecs = r.json().get("embeddings") or []
    if len(vecs) != len(texts):
        raise LocalError("the engine returned the wrong number of vectors")
    return vecs
