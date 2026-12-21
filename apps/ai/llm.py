"""
Minimal LLM client with tool calling for the providers EasyHotSpot supports.

Internal message format (provider-neutral):
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Tools: [{"name", "description", "parameters": <JSON schema>}]
chat() returns {"text", "tool_calls": [...], "usage": {"in", "out"}, "stop"}.
"""
import json
import logging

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


def _post(url, headers, body, timeout):
    try:
        r = requests.post(url, headers=headers, json=body, timeout=timeout)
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
        raise LLMError(f"provider said {r.status_code}: {str(msg)[:400]}{hint}")
    try:
        data = _unwrap(r.json())
    except ValueError as e:
        raise LLMError("the provider returned something that is not JSON") from e
    if not isinstance(data, dict):
        raise LLMError(f"unexpected reply from the provider: {str(data)[:200]}")
    if data.get("error"):                      # some APIs answer 200 with an error body
        raise LLMError(f"provider error: {_error_text(data, 'unknown error')}")
    return data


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


def _signature(tc):
    ec = tc.get("extra_content") if isinstance(tc, dict) else None
    return ((ec or {}).get("google") or {}).get("thought_signature") if isinstance(ec, dict) else None


def _to_openai(system, messages, gemini=False):
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                calls = []
                for c in m["tool_calls"]:
                    tc = {"id": c["id"], "type": "function",
                          "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {})}}
                    if c.get("extra_content"):              # Gemini thought signature: must go back unchanged
                        tc["extra_content"] = c["extra_content"]
                    calls.append(tc)
                if gemini and calls and not _signature(calls[0]):
                    # A step without a signature (e.g. from an older model): Google's documented bypass value.
                    calls[0]["extra_content"] = {"google": {"thought_signature": SKIP_SIGNATURE}}
                msg["tool_calls"] = calls
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content", "")})
        else:
            out.append({"role": "user", "content": m.get("content", "")})
    return out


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
    body = {"model": cfg["model"], "messages": _to_openai(system, messages, gemini),
            "temperature": cfg.get("temperature", 0.2), "max_tokens": cfg.get("max_tokens", 1800)}
    if tools:
        body["tools"] = [{"type": "function", "function": _fn_schema(t)} for t in tools]
        body["tool_choice"] = cfg.get("tool_choice", "auto")
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    if cfg.get("provider") == "openrouter":
        headers.update({"HTTP-Referer": "https://easyhotspot.local", "X-Title": "EasyHotSpot"})
    data = _post(f"{cfg['base_url']}/chat/completions", headers, body, timeout)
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
    return {"text": content or "", "tool_calls": calls, "stop": choice.get("finish_reason"),
            "usage": {"in": u.get("prompt_tokens") or 0, "out": u.get("completion_tokens") or 0}}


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
    data = _post(f"{cfg['base_url']}/messages", headers, body, timeout)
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
            "usage": {"in": u.get("input_tokens") or 0, "out": u.get("output_tokens") or 0}}


def chat(cfg, system, messages, tools=None, timeout=None):
    """``timeout``: seconds to wait for the answer — 120 for a cloud provider, LOCAL_TIMEOUT for the box's own engine
    (it reads the whole question before the first word, and on a CPU that takes minutes)."""
    if not cfg.get("model"):
        raise LLMError("no model is set (AI settings)")
    if not cfg.get("base_url"):
        raise LLMError("no API URL is set (AI settings)")
    if timeout is None:
        timeout = LOCAL_TIMEOUT if is_local(cfg) else 120
    fn = chat_anthropic if cfg.get("provider") == "anthropic" else chat_openai
    return fn(cfg, system, messages, tools or [], (10, timeout))


def config_from_settings(s):
    if getattr(s, "local_only", False):
        # "Keep everything in the box": the assistant, its tools and the missions talk only to the box's own engine
        return {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": s.local_chat_model, "api_key": "",
                "temperature": s.temperature, "max_tokens": s.max_tokens}
    return {"provider": s.provider, "base_url": s.endpoint, "model": s.model, "api_key": s.get_key(),
            "temperature": s.temperature, "max_tokens": s.max_tokens}
