"""The box's own AI: Ollama on 127.0.0.1, sealed from the internet (agent/localai.py runs it).

* ``hardware()``: what this box can carry (memory, cores, disk) → ``recommend()`` a model that fits.
* ``CATALOGUE``: light models known to run on a CPU, with what each is good at. Any other Ollama name works too.
* ``pull()``: the only time the engine may reach the internet — the network opens for the download and seals again.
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
    return {"ram_gb": round(mem.total / GB, 1), "free_ram_gb": round(mem.available / GB, 1),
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
    """Threads and memory for the engine: half the cores and at most half the memory — the hotspot comes first."""
    hw = hw or hardware()
    return max(1, int(hw["cores"]) // 2), max(1536, int(hw["ram_gb"] * 1024 * 0.5))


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
    st["version_live"] = running()
    st["models"] = models() if st["version_live"] else []
    st["loaded"] = loaded() if st["version_live"] else []
    st["pull"] = cache.get(PULL_KEY)
    return st


# ------------------------------------------------------------------ downloads (the only time it goes online)
def pull(name):
    """Download one model: open the engine's network, pull with live progress in the cache, seal again."""
    from agent import client as agent
    name = (name or "").strip()
    if not re.match(r"^[a-z0-9][a-z0-9._/-]{0,80}(:[a-z0-9._-]{1,40})?$", name, re.I):
        raise LocalError("That is not a model name (e.g. qwen3:1.7b).")
    cache.set(PULL_KEY, {"name": name, "state": "opening", "pct": 0, "at": time.time()}, 6 * 3600)
    agent.call("localai_net", open_=True, timeout=90)
    try:
        for _ in range(30):                                  # the engine restarts with its network open
            if running():
                break
            time.sleep(1)
        r = _post("/api/pull", {"model": name, "stream": True}, timeout=6 * 3600, stream=True)
        last = 0.0
        for line in r.iter_lines():
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise LocalError(ev["error"])
            total, done = ev.get("total") or 0, ev.get("completed") or 0
            pct = int(done * 100 / total) if total else None
            if time.time() - last > 1 or ev.get("status") == "success":
                cache.set(PULL_KEY, {"name": name, "state": ev.get("status", ""), "pct": pct, "done": done, "total": total,
                                     "at": time.time()}, 6 * 3600)
                last = time.time()
        cache.set(PULL_KEY, {"name": name, "state": "success", "pct": 100, "at": time.time()}, 3600)
    except Exception as e:
        cache.set(PULL_KEY, {"name": name, "state": "failed", "error": str(e)[:300], "at": time.time()}, 3600)
        raise
    finally:
        try:
            agent.call("localai_net", open_=False, timeout=90)      # sealed again, whatever happened
        except Exception:                                            # noqa: BLE001
            log.exception("could not seal the local AI engine again")
    return True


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
                            "options": {"temperature": 0.3, **(options or {})}}, timeout=timeout)
    data = r.json()
    return clean((data.get("message") or {}).get("content", "")), int(data.get("eval_count") or 0) + \
        int(data.get("prompt_eval_count") or 0)


def stream(model, messages, system="", options=None, on_text=None, timeout=1800):
    """Stream an answer; on_text(text_so_far) is called as it grows. → (text, tokens)"""
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    r = _post("/api/chat", {"model": model, "messages": msgs, "stream": True, "think": False,
                            "options": {"temperature": 0.3, **(options or {})}}, timeout=timeout, stream=True)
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
        if on_text and (time.time() - last > 0.4 or ev.get("done")):
            on_text(clean(text) if "</think>" in text or "<think>" not in text else "")
            last = time.time()
    return clean(text), tokens


def embed(model, texts, timeout=300):
    """Vectors for a list of texts (one call)."""
    if not texts:
        return []
    r = _post("/api/embed", {"model": model, "input": list(texts), "truncate": True}, timeout=timeout)
    vecs = r.json().get("embeddings") or []
    if len(vecs) != len(texts):
        raise LocalError("the engine returned the wrong number of vectors")
    return vecs
