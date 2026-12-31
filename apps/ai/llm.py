"""
Minimal LLM client with tool calling for the providers EasyHotSpot supports.

Internal message format (provider-neutral):
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Tools: [{"name", "description", "parameters": <JSON schema>}]
chat() returns {"text", "tool_calls": [...], "usage": {"in", "out"}, "stop"}.
"""
import hashlib
import json
import logging
import re
import threading
import time

import requests

log = logging.getLogger("ehs.ai")


class LLMError(Exception):
    pass


def _unwrap(data):
    """Some providers (e.g. Gemini's OpenAI-compatible endpoint) wrap replies and errors in a list."""
    while isinstance(data, list) and len(data) == 1:
        data = data[0]
    return data


def _error_text(data, fallback):
    """Pull a readable message out of any error shape: {"error": {...}}, {"error": "..."}, [{...}], "..."."""
    data = _unwrap(data)
    if isinstance(data, list):
        parts = [_error_text(x, "") for x in data]
        return "; ".join(p for p in parts if p) or fallback
    if isinstance(data, dict):
        e = data.get("error", data.get("detail", data.get("message")))
        if isinstance(e, (dict, list)):
            return _error_text(e, fallback) if e is not data else fallback
        if e:
            status = data.get("status") or data.get("code")
            return f"{e}{f' ({status})' if status and str(status) not in str(e) else ''}"
        return str(data.get("message") or data.get("status") or fallback)
    if isinstance(data, str) and data.strip():
        return data.strip()[:300]
    return fallback


LOCAL_TIMEOUT = 900          # seconds the box's own engine may think about one answer (a CPU reads long prompts slowly)


def is_local(cfg):
    """The box's own engine (Local AI), or another model server on this machine: no GPU, minutes not seconds."""
    from urllib.parse import urlparse
    if cfg.get("provider") == "ollama":
        return True
    try:
        return (urlparse(cfg.get("base_url") or "").hostname or "") in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


class LLMTimeout(LLMError):
    pass


_local = threading.local()


def _session():
    """One kept-open connection per thread: the next question skips the TCP and TLS handshakes (0.2–0.6 s from a box
    on a slow line)."""
    if getattr(_local, "s", None) is None:
        _local.s = requests.Session()
    return _local.s


def _send(url, headers, body, timeout, stream=False):
    """The request itself. A kept connection that the other side closed meanwhile is replaced once."""
    if not stream:
        return requests.post(url, headers=headers, json=body, timeout=timeout)
    try:
        return _session().post(url, headers=headers, json=body, timeout=timeout, stream=True)
    except requests.ConnectionError:
        _local.s = None
        return _session().post(url, headers=headers, json=body, timeout=timeout, stream=True)


def _post(url, headers, body, timeout, stream=False):
    """→ the answer as a dict; with stream=True → the open response when the provider streams, else the dict."""
    try:
        r = _send(url, headers, body, timeout, stream)
    except requests.Timeout as e:
        secs = timeout[1] if isinstance(timeout, tuple) else timeout
        local = any(h in url for h in ("127.0.0.1", "localhost", "[::1]"))
        raise LLMTimeout(
            f"the AI {'engine on this box' if local else 'provider'} did not answer within "
            f"{round(secs / 60) if secs >= 60 else secs} {'minutes' if secs >= 60 else 'seconds'}"
            + (" — this computer reads long questions slowly. A smaller model (AI › Local AI), a shorter question, "
               "or a cloud provider for the long jobs helps." if local else "") ) from e
    except requests.RequestException as e:
        raise LLMError(f"cannot reach the AI provider: {e}") from e
    if r.status_code >= 400:
        raw = r.text if isinstance(r.text, str) else ""
        try:
            msg = _error_text(r.json(), raw[:300])
        except ValueError:
            msg = raw[:300]
        hint = {400: " (check the model name and that it supports tool calling)", 401: " (check the API key)",
                403: " (key not allowed for this model)", 404: " (check the model name / URL)",
                429: " (rate limit or no credit)"}.get(r.status_code, "")
        err = LLMError(f"provider said {r.status_code}: {str(msg)[:400]}{hint}")
        err.status = r.status_code
        try:
            err.after = min(int(float(r.headers.get("Retry-After") or 0)), 3600)
        except (TypeError, ValueError, AttributeError):
            err.after = 0
        raise err
    if stream and "json" not in (r.headers.get("Content-Type") or "").split(";")[0].replace("x-ndjson", ""):
        return r
    try:
        data = _unwrap(r.json())
    except ValueError as e:
        raise LLMError("the provider returned something that is not JSON") from e
    if not isinstance(data, dict):
        raise LLMError(f"unexpected reply from the provider: {str(data)[:200]}")
    if data.get("error"):                      # some APIs answer 200 with an error body
        raise LLMError(f"provider error: {_error_text(data, 'unknown error')}")
    return data


def _lines(r, timeout=None):
    """The JSON events of a streamed answer (server-sent events or one JSON per line). A cut or silent line raises."""
    end = time.monotonic() + timeout if timeout else None
    try:
        for raw in r.iter_lines():
            if end and time.monotonic() > end:
                raise LLMTimeout("the AI did not finish its answer in time")
            line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else (raw or "").strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if not line or line == "[DONE]" or not line.startswith(("{", "[")):
                continue
            try:
                ev = _unwrap(json.loads(line))
            except ValueError:
                continue
            if isinstance(ev, dict):
                if ev.get("error"):
                    raise LLMError(f"provider error: {_error_text(ev, 'unknown error')}")
                yield ev
    except requests.RequestException as e:
        raise LLMError(f"the connection to the AI was cut ({e.__class__.__name__})") from e
    finally:
        r.close()


class _Think:
    """Text on its way to the page: what a small model thinks out loud (<think>…</think>) is not shown."""

    def __init__(self, on_text):
        self.on_text, self.text = on_text, ""

    def add(self, piece):
        if piece:
            self.text += piece
            self.on_text(self.shown())

    def shown(self):
        import re
        t = re.sub(r"<think>.*?</think>\s*", "", self.text, flags=re.S)
        return t.split("<think>")[0]


def _args(raw):
    """Tool-call arguments: a JSON string (OpenAI), already an object (Ollama, some gateways), or empty."""
    if isinstance(raw, dict):
        return raw
    if raw in (None, ""):
        return {}
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
        except ValueError:
            return {"_unparsed": raw}
        return v if isinstance(v, dict) else {"_value": v}
    return {"_value": raw}


# ----------------------------------------------------------------- OpenAI style
SKIP_SIGNATURE = "skip_thought_signature_validator"


# --------------------------------------------------------------- what each maker wants
def _maker(cfg):
    """Who runs this address (their rules differ, also behind the same OpenAI-style door)."""
    host = (cfg.get("base_url") or "").split("//")[-1].split("/")[0].lower()
    return next((k for k, h in (("moonshot", ("moonshot.ai", "moonshot.cn", "kimi.ai", "kimi.com")), ("deepseek", ("api.deepseek.com",)), ("zai", ("z.ai", "bigmodel.cn")))
                 if any(host == x or host.endswith("." + x) for x in h)), "")


def _fit(cfg, body):
    """The request as this maker accepts it. Models that think before they speak count the thoughts as part of the
    answer: they get room for it, and for a short answer they think little or not at all."""
    who, m, n = _maker(cfg), (cfg.get("model") or "").lower(), body.get("max_tokens") or 1800
    short = n <= 1000
    if who == "moonshot":                                     # Kimi: its own temperature, or an error
        body.pop("temperature", None)
        body.pop("max_tokens", None)
        body["max_completion_tokens"] = n + (3000 if short else 16000)
        if "k3" in m:
            body["reasoning_effort"] = "low" if short else "high"
        elif "k2" in m:
            if short and "k2.6" in m:
                body["thinking"] = {"type": "disabled"}
            if body.get("tool_choice") == "required":
                body["tool_choice"] = "auto"
    elif who == "deepseek":
        if short:
            body["thinking"] = {"type": "disabled"}
        else:
            body["max_tokens"] = n + 8000
    elif who == "zai":
        if short and re.match(r"glm-(4|5(\.[012])?($|-))", m):
            body["thinking"] = {"type": "disabled"}
        else:
            body["max_tokens"] = n + (3000 if short else 8000)
            if short:
                body["reasoning_effort"] = "low"
    elif short and (re.search(r"gemini-(2\.5|[3-9])", m) and "googleapis.com" in (cfg.get("base_url") or "") or re.match(r"(gpt-5|o\d)", m) and "api.openai.com" in (cfg.get("base_url") or "")):
        body["reasoning_effort"] = "low"                      # these think at length unless told; not taken: _learn leaves it out
        if "gemini" in m:
            body["max_tokens"] = n + 2000
    for k, v in (_learned(cfg) or {}).items():
        _apply(body, k, v)
    return body


def _learn_key(cfg):
    return "ai:fit:" + hashlib.sha1(f"{cfg.get('base_url')}|{cfg.get('model')}".encode()).hexdigest()


def _learned(cfg):
    from django.core.cache import cache
    return cache.get(_learn_key(cfg))


def _apply(body, k, v):
    if k == "drop":
        for x in v:
            body.pop(x, None)
    elif k == "rename" and "max_tokens" in body:
        body["max_completion_tokens"] = body.pop("max_tokens")
    elif k == "cap":
        for x in ("max_tokens", "max_completion_tokens"):
            if body.get(x, 0) > v:
                body[x] = v
    elif k == "set":
        body.update(v)


def _relearn(cfg, body, e):
    """A service refused a setting: leave it out from now on (a day), instead of failing. → try again?"""
    if getattr(e, "status", 0) not in (400, 422):
        return False
    from django.core.cache import cache
    t, know = str(e).lower(), dict(_learned(cfg) or {})
    was = json.dumps(know, sort_keys=True)
    n = body.get("max_tokens") or body.get("max_completion_tokens") or 0
    if "max_completion_tokens" in t and "max_tokens" in body:
        know["rename"] = 1
    elif re.search(r"max(_completion|_output)?_tokens|maximum (output|completion)|output tokens", t) and n > 1800:
        cap = max((int(x) for x in re.findall(r"\b\d{4,6}\b", t) if 1000 <= int(x) < n), default=0)
        know["cap"] = cap or (4000 if n > 4000 else 1800)
    elif "enable_thinking" in t:
        know["set"] = {**know.get("set", {}), "enable_thinking": False}
    elif "reasoning_content" in t and "thinking" not in body:
        know["set"] = {**know.get("set", {}), "thinking": {"type": "disabled"}}
    else:
        bad = [x for x in ("temperature", "reasoning_effort", "thinking", "tool_choice", "stream_options") if x in t and x in body]
        if not bad:
            return False
        know["drop"] = sorted(set(know.get("drop", [])) | set(bad))
    if json.dumps(know, sort_keys=True) == was:
        return False
    cache.set(_learn_key(cfg), know, 86400)
    for k, v in know.items():
        _apply(body, k, v)
    return True


def _signature(tc):
    ec = tc.get("extra_content") if isinstance(tc, dict) else None
    return ((ec or {}).get("google") or {}).get("thought_signature") if isinstance(ec, dict) else None


def _to_openai(system, messages, gemini=False, thoughts=""):
    """``thoughts``: "all" or "tools" — which of its own answers a thinking model wants back with the thoughts that led
    to them. An answer another model of the team gave has none; something has to stand there all the same."""
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                calls = []
                for c in m["tool_calls"]:
                    tc = {"id": c["id"], "type": "function",
                          "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {})}}
                    if gemini and c.get("extra_content"):              # Gemini thought signature: must go back unchanged
                        tc["extra_content"] = c["extra_content"]
                    calls.append(tc)
                if gemini and calls and not _signature(calls[0]):
                    # A step without a signature (e.g. from an older model): Google's documented bypass value.
                    calls[0]["extra_content"] = {"google": {"thought_signature": SKIP_SIGNATURE}}
                msg["tool_calls"] = calls
            if thoughts == "all" or thoughts and m.get("tool_calls"):
                msg["reasoning_content"] = m.get("reasoning") or "(an earlier answer)"
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content", "")})
        elif m.get("images"):                                 # a picture for a model that can see (JPEG bytes)
            out.append({"role": "user", "content": [{"type": "text", "text": m.get("content", "")}] + [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _b64(i)}} for i in m["images"]]})
        else:
            out.append({"role": "user", "content": m.get("content", "")})
    return out


def _b64(data):
    import base64
    return base64.b64encode(data).decode()


def _clean_params(p):
    """Strict providers (Gemini) refuse empty `required` lists and objects without properties."""
    p = dict(p or {})
    if not p.get("required"):
        p.pop("required", None)
    return p


def _fn_schema(t):
    f = {"name": t["name"], "description": t["description"]}
    params = _clean_params(t.get("parameters"))
    if params.get("properties"):
        f["parameters"] = params
    return f


def chat_openai(cfg, system, messages, tools, timeout=120):
    gemini = cfg.get("provider") == "gemini" or "generativelanguage.googleapis.com" in cfg.get("base_url", "") \
        or "aiplatform.googleapis.com" in cfg.get("base_url", "")
    maker = _maker(cfg)
    thoughts = "tools" if maker == "moonshot" else "all" if maker == "deepseek" and tools else ""
    body = {"model": cfg["model"], "messages": _to_openai(system, messages, gemini, thoughts),
            "temperature": cfg.get("temperature", 0.2), "max_tokens": cfg.get("max_tokens", 1800)}
    if tools:
        body["tools"] = [{"type": "function", "function": _fn_schema(t)} for t in tools]
        body["tool_choice"] = cfg.get("tool_choice", "auto")
    body = _fit(cfg, body)
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    if cfg.get("provider") == "openrouter":
        headers.update({"HTTP-Referer": "https://easyhotspot.local", "X-Title": "EasyHotSpot"})
    url = f"{cfg['base_url']}/chat/completions"

    def ask():
        if not cfg.get("on_text"):
            return _post(url, headers, body, timeout)
        extra = {"stream": True}
        if cfg.get("provider") in ("openai", "openrouter", "deepseek", "groq", "gemini", "moonshot", "qwen", "zai"):
            extra["stream_options"] = {"include_usage": True}
        r = _post(url, headers, {**body, **extra}, timeout, stream=True)
        return r if isinstance(r, dict) else _openai_stream(r, cfg["on_text"], timeout, body)
    for go in range(5):
        try:
            data = ask()
            break
        except LLMError as e:
            if go < 4 and _relearn(cfg, body, e):
                continue
            if not cfg.get("on_text") or getattr(e, "status", 0) not in (400, 404, 415, 422):
                raise
            data = _post(url, headers, body, timeout)          # a provider that does not stream: the whole answer
            break
    choices = data.get("choices")
    choice = _unwrap(choices[0] if isinstance(choices, list) and choices else choices)
    msg = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(msg, dict):
        raise LLMError(f"unexpected reply from the provider: {str(data)[:200]}")
    calls = []
    for c in msg.get("tool_calls") or []:
        if not isinstance(c, dict):
            continue
        fn = c.get("function") if isinstance(c.get("function"), dict) else {}
        if not fn.get("name"):
            continue
        call = {"id": c.get("id") or f"call_{len(calls)}", "name": fn["name"], "args": _args(fn.get("arguments"))}
        if isinstance(c.get("extra_content"), dict):
            call["extra_content"] = c["extra_content"]      # keep provider data (Gemini thought signatures)
        calls.append(call)
    content = msg.get("content")
    if isinstance(content, list):              # content given as parts
        content = "\n".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if content and "<think>" in content:                  # small local models (qwen3) may think out loud first
        import re
        content = re.sub(r"<think>.*?</think>\s*", "", content, flags=re.S).strip()
    return {"text": content or "", "tool_calls": calls, "stop": choice.get("finish_reason"), "reasoning": msg.get("reasoning_content") or "",
            "usage": {"in": u.get("prompt_tokens") or 0, "out": u.get("completion_tokens") or 0}}


def _guess_tokens(*parts):
    """For providers that do not count a streamed answer: about four characters a token (the daily budget needs it)."""
    return sum(len(p if isinstance(p, str) else json.dumps(p, default=str)) for p in parts) // 4


def _openai_stream(r, on_text, timeout, body):
    """A streamed answer put together again, in the shape of an ordinary one."""
    live, calls, usage, stop, thought = _Think(on_text), {}, {}, None, []
    for ev in _lines(r, timeout[1] if isinstance(timeout, tuple) else timeout):
        if isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
        ch = ev.get("choices")
        ch = ch[0] if isinstance(ch, list) and ch and isinstance(ch[0], dict) else {}
        stop = ch.get("finish_reason") or stop
        d = ch.get("delta") or ch.get("message") or {}
        if d.get("reasoning_content"):                      # it thinks: nothing to read yet, but it is alive (and can be stopped)
            thought.append(str(d["reasoning_content"]))
            on_text(live.shown())
        c = d.get("content")
        live.add("".join(p.get("text", "") for p in c if isinstance(p, dict)) if isinstance(c, list) else c)
        for n, tc in enumerate(d.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            i = tc.get("index")
            if i is None:                                   # some send whole calls without a number
                i = next((k for k, v in calls.items() if tc.get("id") and v["id"] == tc["id"]), len(calls) if tc.get("id") else n)
            cur = calls.setdefault(i, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
            cur["id"] = tc.get("id") or cur["id"]
            fn = tc.get("function") or {}
            cur["function"]["name"] = cur["function"]["name"] or fn.get("name") or ""
            a = fn.get("arguments")
            if isinstance(a, dict):
                cur["function"]["arguments"] = json.dumps(a)
            elif a:
                cur["function"]["arguments"] += a
            if isinstance(tc.get("extra_content"), dict):   # Gemini's thought signature
                cur["extra_content"] = tc["extra_content"]
    tcs = [calls[k] for k in sorted(calls)]
    if not usage:
        usage = {"prompt_tokens": _guess_tokens(body.get("messages"), body.get("tools") or ""),
                 "completion_tokens": _guess_tokens(live.text, tcs or "")}
    return {"choices": [{"message": {"content": live.text, "tool_calls": tcs, "reasoning_content": "".join(thought)}, "finish_reason": stop}], "usage": usage}


# ------------------------------------------------------------------ the box's own engine, in its own words
def _native(cfg):
    """Ollama's address without /v1, when that is what answers there."""
    base = cfg.get("base_url") or ""
    return base[:-3] if cfg.get("provider") == "ollama" and base.endswith("/v1") else ""


def _to_ollama(system, messages):
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"function": {"name": c["name"], "arguments": c.get("args") or {}}} for c in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_name": m.get("name", ""), "content": m.get("content", "")})
        else:
            out.append({"role": "user", "content": m.get("content", ""), **({"images": [_b64(i) for i in m["images"]]} if m.get("images") else {})})
    return out


def chat_ollama(cfg, system, messages, tools, timeout):
    """Ollama's own API: ``think: false`` (through /v1 a model like qwen3 thinks at length before its first word —
    minutes on a CPU), the model kept loaded, and the answer word by word."""
    from . import local
    here = "127.0.0.1" in cfg["base_url"]                     # (another computer knows best how many threads it has)
    more = {"temperature": cfg.get("temperature", 0.2), "num_predict": cfg.get("max_tokens", 1800)}
    body = {"model": cfg["model"], "messages": _to_ollama(system, messages), "stream": True, "think": False,
            "keep_alive": "30m", "options": local.run_options(**more) if here else more}
    if tools:
        body["tools"] = [{"type": "function", "function": _fn_schema(t)} for t in tools]
    r = _post(_native(cfg) + "/api/chat", {"Content-Type": "application/json"}, body, timeout, stream=True)
    live, calls, last = _Think(cfg.get("on_text") or (lambda t: None)), [], {}
    for ev in ([r] if isinstance(r, dict) else _lines(r, timeout[1])):
        msg = ev.get("message") or {}
        live.add(msg.get("content"))
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            if fn.get("name"):
                calls.append({"id": f"call_{len(calls)}", "name": fn["name"], "args": _args(fn.get("arguments"))})
        if ev.get("done"):
            last = ev
    if here:
        local.note_rate({"model": cfg["model"], **last})
    return {"text": live.shown().strip(), "tool_calls": calls, "stop": last.get("done_reason"),
            "usage": {"in": last.get("prompt_eval_count") or 0, "out": last.get("eval_count") or 0}}


# ------------------------------------------------------------------ Anthropic
def _to_anthropic(messages):
    out = []

    def push(role, block):
        if out and out[-1]["role"] == role:
            out[-1]["content"].append(block)
        else:
            out.append({"role": role, "content": [block]})

    for m in messages:
        if m["role"] == "assistant":
            if m.get("content"):
                push("assistant", {"type": "text", "text": m["content"]})
            for c in m.get("tool_calls") or []:
                push("assistant", {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c.get("args") or {}})
            if not m.get("content") and not m.get("tool_calls"):
                push("assistant", {"type": "text", "text": "…"})
        elif m["role"] == "tool":
            push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m.get("content", "")})
        else:
            for i in m.get("images") or []:
                push("user", {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _b64(i)}})
            push("user", {"type": "text", "text": m.get("content", "") or "…"})
    return out


def chat_anthropic(cfg, system, messages, tools, timeout=120):
    body = {"model": cfg["model"], "system": system, "messages": _to_anthropic(messages),
            "max_tokens": cfg.get("max_tokens", 1800), "temperature": cfg.get("temperature", 0.2)}
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"],
                          "input_schema": _clean_params(t["parameters"]) or {"type": "object", "properties": {}}}
                         for t in tools]
        if cfg.get("tool_choice") == "required":
            body["tool_choice"] = {"type": "any"}
    headers = {"Content-Type": "application/json", "x-api-key": cfg.get("api_key", ""),
               "anthropic-version": "2023-06-01"}
    # The instructions and the tools are the same for every question: the provider keeps them read for 5 minutes
    # (prompt caching), so the next question starts in a fraction of the time and costs a tenth for that part.
    if system:
        body["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    elif body.get("tools"):
        body["tools"][-1]["cache_control"] = {"type": "ephemeral"}
    url = f"{cfg['base_url']}/messages"
    if cfg.get("on_text"):
        data = _post(url, headers, {**body, "stream": True}, timeout, stream=True)
        if not isinstance(data, dict):
            data = _anthropic_stream(data, cfg["on_text"], timeout)
    else:
        data = _post(url, headers, body, timeout)
    text, calls = [], []
    for b in data.get("content") or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            text.append(b.get("text", ""))
        elif b.get("type") == "tool_use" and b.get("name"):
            calls.append({"id": b.get("id") or f"tu_{len(calls)}", "name": b["name"], "args": _args(b.get("input"))})
    u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {"text": "\n".join(text).strip(), "tool_calls": calls, "stop": data.get("stop_reason"),
            "usage": {"in": (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                      + (u.get("cache_read_input_tokens") or 0) // 10, "out": u.get("output_tokens") or 0}}


def _anthropic_stream(r, on_text, timeout):
    live, blocks, usage, stop = _Think(on_text), {}, {}, None
    for ev in _lines(r, timeout[1] if isinstance(timeout, tuple) else timeout):
        t = ev.get("type")
        if t == "message_start":
            usage.update((ev.get("message") or {}).get("usage") or {})
        elif t == "content_block_start":
            blocks[ev.get("index", 0)] = {**(ev.get("content_block") or {}), "_json": ""}
        elif t == "content_block_delta":
            b, d = blocks.setdefault(ev.get("index", 0), {"type": "text", "text": "", "_json": ""}), ev.get("delta") or {}
            if d.get("type") == "text_delta":
                b["text"] = b.get("text", "") + d.get("text", "")
                live.add(d.get("text"))
            elif d.get("type") == "input_json_delta":
                b["_json"] += d.get("partial_json", "")
        elif t == "message_delta":
            stop = (ev.get("delta") or {}).get("stop_reason") or stop
            usage.update({k: v for k, v in (ev.get("usage") or {}).items() if v is not None})
    out = []
    for i in sorted(blocks):
        b = blocks[i]
        j = b.pop("_json", "")
        if b.get("type") == "tool_use" and j:
            b["input"] = j
        out.append(b)
    return {"content": out, "stop_reason": stop, "usage": usage}


def chat(cfg, system, messages, tools=None, timeout=None):
    """Ask the model in ``cfg``. When it belongs to the AI team and cannot answer, the next one goes on
    (cfg["relay"], see team.py). → {"text", "tool_calls", "usage", "stop", "by": {"id", "name", "local"}, "switched": [...]}"""
    if cfg.get("refuse"):
        raise LLMError(cfg["refuse"])
    if cfg.get("id"):
        from . import team
        return team.relay(cfg, system, messages, tools, timeout)
    r = one(cfg, system, messages, tools, timeout)
    r.setdefault("by", {"id": "", "name": cfg.get("model", ""), "local": is_local(cfg)})
    r.setdefault("switched", [])
    return r


def one(cfg, system, messages, tools=None, timeout=None):
    """``timeout``: seconds to wait for the answer — 120 for a cloud provider, LOCAL_TIMEOUT for the box's own engine
    (it reads the whole question before the first word, and on a CPU that takes minutes)."""
    if not cfg.get("model"):
        raise LLMError("no model is set (AI settings)")
    if not cfg.get("base_url"):
        raise LLMError("no API URL is set (AI settings)")
    if timeout is None:
        timeout = LOCAL_TIMEOUT if is_local(cfg) else 120
    def told(r):
        """A call that came as plain text, in the model's own way of writing it, is a call too."""
        if tools and not r["tool_calls"] and r["text"]:
            from . import dialect
            r["text"], r["tool_calls"] = dialect.take(r["text"], {t["name"] for t in tools})
        return r
    if _native(cfg) and cfg.get("tool_choice") != "required":
        try:
            return told(chat_ollama(cfg, system, messages, tools or [], (10, timeout)))
        except LLMError as e:
            if getattr(e, "status", 0) != 404 or "model" in str(e).lower():
                raise                                         # (404 without a model name: not Ollama, only /v1)
    fn = chat_anthropic if cfg.get("provider") == "anthropic" else chat_openai
    return told(fn(cfg, system, messages, tools or [], (10, timeout)))


def config_from_settings(s, job="chat", who=""):
    """``job``: what it is for (Member.JOBS); ``who``: a member of the team that should go first."""
    if getattr(s, "local_only", False):
        # "Keep everything in the box": the assistant, its tools and the missions talk only to the box's own engine
        return {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": s.local_chat_model, "api_key": "",
                "temperature": s.temperature, "max_tokens": s.max_tokens}
    from . import team
    crew = team.config(s, job, who)
    if crew is not None:
        return crew
    return {"provider": s.provider, "base_url": s.endpoint, "model": s.model, "api_key": s.get_key(),
            "temperature": s.temperature, "max_tokens": s.max_tokens}
