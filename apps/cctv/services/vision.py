"""Describe an event's picture in words with the box's AI assistant (your own provider and key: OpenAI, Claude,
Gemini, a local Ollama vision model…).  The words make events searchable by anything ("a man with a backpack",
"white pickup truck", "someone climbing the fence").  Counted against the AI's daily token budget and the CCTV
daily limit; off unless switched on in CCTV settings."""
import base64
import logging

from django.utils import timezone

log = logging.getLogger("ehs.cctv")
PROMPT = ("You are describing one frame from a security camera for a search index. In one or two plain sentences "
          "say who or what is visible and doing what: people (approximate age group, clothing colours and type, "
          "items carried), vehicles (type, colour, make if obvious), animals, and anything unusual (climbing, "
          "running, carrying, a weapon, fire, a fall). No guesses about identity. If nothing notable is visible, "
          "answer 'Nothing notable'.")


def _budget_ok(cfg):
    today = timezone.localdate()
    from ..models import CctvSettings
    if cfg.ai_day != today:
        CctvSettings.objects.filter(pk=cfg.pk).update(ai_day=today, ai_used_today=0)
        cfg.ai_day, cfg.ai_used_today = today, 0
    return cfg.ai_used_today < cfg.ai_daily_limit


def ask(image_bytes, prompt=PROMPT, timeout=60):
    """Send one picture to the configured provider; returns (text, tokens)."""
    from apps.ai import team
    from apps.ai.llm import LLMError, config_from_settings, is_local
    from apps.ai.models import AiSettings
    s = AiSettings.get()
    if not s.ready:
        raise LLMError("the AI assistant is not set up (AI assistant › AI settings)")
    if s.over_budget():
        raise LLMError("the AI's daily token budget is used up")
    cfg = config_from_settings(s, "eyes")
    b64 = base64.b64encode(image_bytes).decode()
    crew = [cfg] + [x for x in cfg.get("relay") or [] if not is_local(cfg) or is_local(x)]
    for i, c in enumerate(crew):                       # the AI team: one that cannot look at pictures passes them on
        try:
            text, tokens = _look(c, b64, prompt, timeout)
            break
        except LLMError as e:
            if c.get("id") and getattr(e, "status", 0) not in (400, 404, 415, 422):
                team.note_bad(c["id"], e)
            if i == len(crew) - 1:
                raise
    s.charge(tokens or 800)
    return text.strip(), tokens


def _look(cfg, b64, prompt, timeout):
    from apps.ai.llm import _fit, _post
    if cfg["provider"] == "anthropic":
        body = {"model": cfg["model"], "max_tokens": 200, "temperature": 0.1,
                "messages": [{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                    {"type": "text", "text": prompt}]}]}
        data = _post(f"{cfg['base_url']}/messages", {"Content-Type": "application/json", "x-api-key": cfg["api_key"],
                                                     "anthropic-version": "2023-06-01"}, body, timeout)
        text = " ".join(b.get("text", "") for b in data.get("content") or [] if isinstance(b, dict))
        u = data.get("usage") or {}
        tokens = (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)
    else:
        body = _fit(cfg, {"model": cfg["model"], "max_tokens": 200, "temperature": 0.1,
                          "messages": [{"role": "user", "content": [
                              {"type": "text", "text": prompt},
                              {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}]})
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        data = _post(f"{cfg['base_url']}/chat/completions", headers, body, timeout)
        ch = (data.get("choices") or [{}])[0]
        text = ((ch.get("message") or {}).get("content") or "") if isinstance(ch, dict) else ""
        if isinstance(text, list):
            text = " ".join(p.get("text", "") for p in text if isinstance(p, dict))
        u = data.get("usage") or {}
        tokens = (u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0)
    return text, tokens


def describe(e, force=False):
    """Add an AI description to an event (once)."""
    from ..models import CctvSettings, Event
    from .alarms import picture
    if e.caption and not force:
        return e.caption
    cfg = CctvSettings.get()
    if not force and (cfg.ai_captions == "off" or not _budget_ok(cfg)):
        return ""
    img = picture(e)
    if not img:
        return ""
    try:
        text, _ = ask(img)
    except Exception as ex:
        log.info("AI description of event %s: %s", e.pk, ex)
        return ""
    CctvSettings.objects.filter(pk=cfg.pk).update(ai_used_today=cfg.ai_used_today + 1)
    e.caption = text[:1000]
    e.index_text()
    Event.objects.filter(pk=e.pk).update(caption=e.caption, search_text=e.search_text)
    return e.caption
