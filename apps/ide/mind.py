"""The AI in EasyCode: which model answers, what it may see, and the short jobs (the grey text while you type, a change to
the chosen lines, a commit message). The long ones, where it builds by itself, are in build.py.

What it never sees: files that hold secrets, and the passwords in them wherever they turn up (a command's output too)."""
import re
import uuid

import requests
from django.core.cache import cache

from apps.ai import llm, way
from apps.ai.models import AiSettings

from . import files as F
from .models import IdeSettings

HOLE = "•••"
SECRET = re.compile(r"(^|/)(\.env(?!\.(example|sample|template|dist)$)[^/]*|[^/]*\.(pem|key|p12|pfx|jks|keystore|kdbx)|id_(rsa|dsa|ecdsa|ed25519)|\.netrc|\.pgpass|\.npmrc|\.pypirc|credentials(\.json)?|secrets?\.(json|ya?ml|toml|ini)|service[-_]?account[^/]*\.json)$", re.I)
FIM = re.compile(r"coder|code(llama|gemma|stral|qwen)|starcoder|granite-code|stable-code", re.I)
RULES = ("AGENTS.md", "CLAUDE.md", ".cursorrules", ".github/copilot-instructions.md")


COMMIT = ("Write the message of a Git commit for these changes: a first line of at most 70 characters in the imperative that says what it is good for, then, only if it helps, an empty line and up to four short lines starting with '- '. "
          "Plain text, no fence, nothing else.")


def engine(which="build", who=""):
    """→ (cfg | None, "box" | "outside" | "", why not)"""
    from apps.core.modules import is_enabled
    st = IdeSettings.get()
    choice, model = (st.typing, st.typing_model) if which == "typing" else (st.engine, st.model)
    if choice == "none":
        return None, "", "The AI is switched off in EasyCode's settings."
    if not is_enabled("ai"):
        return None, "", "The AI assistant module is off."
    s = AiSettings.get()
    if choice == "box" or s.local_only:
        from apps.ai import local
        m = model if choice == "box" and model else s.local_chat_model
        if not m:
            return None, "", "The box has no AI model yet. Put one on it under Local AI engine." if choice == "box" else "The box is closed to its own AI (AI assistant › The door), and the box has no AI model yet."
        if not cache.get_or_set("ide:local", lambda: bool(local.running()), 30):
            return None, "", "The box's AI engine is not running."
        return {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": m, "api_key": "", "temperature": .2, "max_tokens": 3000}, "box", ""
    if not s.enabled or not s.model or not (s.has_key or s.provider in ("ollama", "custom")):
        return None, "", "No AI service is set up in AI settings yet."
    if s.over_budget():
        return None, "", "Today's AI budget is used up (AI settings)."
    cfg = {**llm.config_from_settings(s, "typing" if which == "typing" else "code", who), "temperature": .2, "max_tokens": 8000}
    if model and not who and cfg.get("provider") == s.provider:
        cfg["model"] = model
    cfg = way.settle(cfg, s, "typing" if which == "typing" else "code", "quick" if which == "typing" else "normal")
    return cfg, "box" if llm.is_local(cfg) else "outside", ""


def chat(cfg, system, msgs, timeout=None):
    """One answer. A model that cannot write as much at once is asked again for less; one that thinks first gets time."""
    if timeout is None and not llm.is_local(cfg):
        timeout = 600
    for most in (cfg["max_tokens"], 4000, 1800):
        if most > cfg["max_tokens"]:
            continue
        try:
            r = llm.chat({**cfg, "max_tokens": most}, system, msgs, timeout=timeout)
            break
        except llm.LLMError as e:
            if getattr(e, "status", 0) != 400 or most == 1800 or "token" not in str(e).lower():
                raise
            cfg["max_tokens"] = min(cfg["max_tokens"], 4000 if most > 4000 else 1800)
    n = r["usage"]["in"] + r["usage"]["out"]
    if not (r.get("by") or {}).get("local", llm.is_local(cfg)):
        AiSettings.get().charge(n)
    r["n"] = n
    return r


# ------------------------------------------------------------------ what it may see
def secret(path):
    return bool(SECRET.search(path or ""))


def hidden(d):
    """The passwords in this project's secret files, longest first."""
    out = set()
    for p in F._index(d) or F._walk(d)["files"]:
        if re.search(r"(^|/)\.env[^/]*$", p) and secret(p):
            try:
                t = F.local(d, p).read_text(errors="replace")[:200_000]
            except (OSError, F.FileError):
                continue
            for k, v in re.findall(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.+?)\s*$", t, re.M):
                v = v.strip("'\"")
                if len(v) >= 6 and not re.fullmatch(r"(?i)true|false|\d{1,5}|localhost|https?://localhost.*|[a-z_.]*settings[a-z_.]*|debug|production|development", v):
                    out.add(v)
    return sorted(out, key=len, reverse=True)


def clean(text, secrets=()):
    from apps.codeintel.services.scan import mask
    for s in secrets:
        text = text.replace(s, HOLE)
    return mask(text)


def rules(d):
    for p in RULES:
        try:
            return p, F.text_of(d, p)[:6000]
        except F.FileError:
            continue
    return "", ""


# ------------------------------------------------------------------ the grey text while you type
def _fence(t):
    m = re.search(r"```[\w+-]*\n(.*?)(?:\n```|$)", t, re.S)
    return m.group(1) if m else t


def _fit(got, before, after):
    """Only what is new: no repeat of the line's start or of what follows."""
    got = got.replace("\r", "")
    line = before.rsplit("\n", 1)[-1]
    if line and got.startswith(line):
        got = got[len(line):]
    elif line.strip() and got.lstrip().startswith(line.strip()) and len(line.strip()) > 3:
        got = got.lstrip()[len(line.strip()):]
    nxt = next((x for x in after.split("\n") if x.strip()), "")
    rows = got.split("\n")
    for i, r in enumerate(rows):
        if i and nxt and r.strip() == nxt.strip() and len(nxt.strip()) > 2:
            rows = rows[:i]
            break
    got = "\n".join(rows)
    rest = after.split("\n", 1)[0]
    if rest.strip() and got.split("\n")[0].endswith(rest):
        first, *more = got.split("\n")
        got = "\n".join([first[:-len(rest)]] + ([] if more else []))
    return got.rstrip()[:2000]


def complete(user, d, path, before, after):
    """→ {"text"} | {"busy"} | {"off": why}. Short, and one at a time for each person: the box has other work."""
    if secret(path):
        return {"text": ""}
    cfg, _where, why = engine("typing")
    if cfg is None:
        return {"off": why}
    mine, slot = f"ide:typing:{user.pk}", None
    if not cache.add(mine, 1, 15):
        return {"busy": True}
    try:
        slot = next((k for k in ("ide:slot:1", "ide:slot:2", "ide:slot:3", "ide:slot:4") if cache.add(k, 1, 15)), None)
        if slot is None:
            return {"busy": True}
        hide = hidden(d)
        before, after = clean(before[-3500:], hide), clean(after[:1200], hide)
        base = llm._native(cfg)
        if base and FIM.search(cfg["model"]):
            from apps.ai import local
            r = requests.post(base + "/api/generate", timeout=(3, 12), json={"model": cfg["model"], "prompt": before, "suffix": after, "stream": False, "keep_alive": "30m",
                                                                             "options": {**(local.run_options() if "127.0.0.1" in base else {}), "temperature": .1, "num_predict": 96, "stop": ["<|endoftext|>", "<|fim", "<|file_sep|>"]}})
            got = r.json().get("response", "") if r.ok else ""
        else:
            r = llm.chat({**cfg, "max_tokens": 200, "temperature": .1, "may_be_empty": True}, "You complete code inside an editor. The user sends a file with <CURSOR> in it. Answer with exactly the text to put at <CURSOR>: usually the rest of the line, or a few lines when a block clearly starts. No explanation, no code fence, nothing that is there already. If nothing sensible is missing, answer with nothing.",
                         [{"role": "user", "content": f"File: {path}\n\n{before}<CURSOR>{after}"}], timeout=12)
            if not llm.is_local(cfg):
                AiSettings.get().charge(r["usage"]["in"] + r["usage"]["out"])
            got = _fence(r["text"]).replace("<CURSOR>", "")
        got = _fit(got, before, after)
        return {"text": "" if HOLE in got else got}
    except (llm.LLMError, requests.RequestException, ValueError) as e:
        return {"text": "", "note": str(e)[:160]}
    finally:
        cache.delete(mine)
        if slot:
            cache.delete(slot)


# ------------------------------------------------------------------ short jobs, in the AI worker
def _key(j):
    return f"ide:job:{j}"


def job(user, d, kind, data):
    from . import tasks
    cfg, _w, why = engine()
    if cfg is None:
        raise F.FileError(why)
    j = uuid.uuid4().hex
    cache.set(_key(j), {"user": user.pk, "state": "run", "text": ""}, 1800)
    tasks.quick.delay(d.pk, j, kind, data)
    return j


def read(user, j):
    r = cache.get(_key(j)) if re.fullmatch(r"[0-9a-f]{32}", j or "") else None
    return r if r and r["user"] == user.pk else None


def _put(j, **kw):
    r = cache.get(_key(j))
    if r:
        cache.set(_key(j), {**r, **kw}, 1800)


def quick(d, j, kind, x):
    from . import gitty
    cfg, _w, why = engine()
    if cfg is None:
        return _put(j, state="failed", text=why)
    hide = hidden(d)
    if kind == "edit":
        if secret(x.get("path", "")):
            return _put(j, state="failed", text="The AI does not touch files that hold passwords.")
        system = ("You change code inside an editor. You get a file with the chosen part between <PART> and </PART>, and what to do. Answer with the new text for that part only, "
                  "in one code fence: complete, with the same indentation as before, ready to stand in its place. No other words.")
        text = f"File: {x['path']}\n\n{clean(x['before'][-8000:], hide)}<PART>{clean(x['part'], hide)}</PART>{clean(x['after'][:4000], hide)}\n\nWhat to do: {x['ask']}"
    elif kind == "commit":
        system = COMMIT
        text = clean(gitty.diff(d, x.get("paths") or (), 24_000), hide) or "(no change)"
    else:
        return _put(j, state="failed", text="Unknown.")
    last = [0.0]

    def live(t):
        import time
        if time.monotonic() - last[0] > .35:
            last[0] = time.monotonic()
            _put(j, text=_open(t) if kind == "edit" else t)
    try:
        r = chat({**cfg, "on_text": live}, system, [{"role": "user", "content": text}])
    except llm.LLMError as e:
        return _put(j, state="failed", text=str(e)[:300])
    got = _fence(r["text"]) if kind == "edit" else r["text"].strip().strip("`").strip()
    if kind == "edit" and HOLE in got and HOLE not in x["part"]:
        return _put(j, state="failed", text="There is a password in this part that the AI may not see, so it cannot write it again. Choose lines without it.")
    if kind == "edit" and x["part"].endswith("\n") and not got.endswith("\n"):
        got += "\n"
    _put(j, state="done", text=got)


def _open(t):
    """An answer that is still being written: only the code."""
    m = re.search(r"```[\w+-]*\n(.*)", t, re.S)
    return re.sub(r"\n?`{1,3}$", "", m.group(1)) if m else ""
